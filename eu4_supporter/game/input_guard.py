"""Blocks the player's real mouse for the length of one click sequence of a procedure.

Why: Tongs drives the game's own pointer (``tongs_move`` / ``tongs_click_point``), and the moment
the real mouse moves the game takes the pointer back (docs/ui-map-1.37.md, "Wskaźnik"). Between a
verified ``point_at`` and the click a nudge of the real mouse can send the click somewhere else.

How: a low-level mouse hook (``WH_MOUSE_LL``, no admin rights) on its own daemon thread with its
own message loop. While the guard is engaged the hook swallows real mouse moves, button presses
and wheel turns; button releases always pass (a button held before the engagement must not stay
"down"), and so does every event Windows marks as injected (other tools: remote desktop helpers,
accessibility). Tongs never shows up here: its input goes into the game process (the pointer
through the plugin, keys through the game's SDL queue; "the real cursor does not move", tongs_mcp
``tongs_move``), so nothing of ours is ever filtered by the hook.

The player's hand is not lost: the real cursor stands still while the guard is engaged, but the hook
adds up the swallowed moves and puts the cursor where the hand went as soon as the guard ends.
Swallowed button presses are not replayed (the window under them may have changed).

Limits that make it safe:

- engaged only inside ``hold()`` around one click sequence, re-entrant (nested holds keep one
  engagement); the hook is installed only while engaged, never for the whole agent turn;
- a hard cap of ``CAP_S`` per engagement: the hook callback itself stops swallowing at the
  deadline, and a watchdog timer removes the hook even if our code hangs; after the cap the mouse
  is free for ``COOLDOWN_S`` before the next engagement;
- the keyboard is never blocked. A ``WH_KEYBOARD_LL`` hook only observes: Esc while engaged frees
  the mouse at once and keeps the guard off for ``ESC_PAUSE_S`` (the player wants the mouse back);
- release is guaranteed on exception, cancellation (``with`` exits), ``shutdown()``, process exit
  (atexit) and on the hook thread's death (Windows removes hooks of a thread that ended);
- the callbacks only read and write plain attributes: no IO, no logging, no locks (Windows drops
  a low-level hook that keeps it waiting longer than LowLevelHooksTimeout);
- the setting "Blokuj mysz, gdy Supporter klika" is ``data_dir()/ui.json`` key ``mouse_lock``
  (missing or invalid: on), read on each engagement; ``set_enabled()`` overrides it;
- off Windows, or when the hook or its watchdog cannot be started: the hook is removed and the
  guard is a no-op from then on, with one log line, never an error (never a hook without a watchdog).
"""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger(__name__)

CAP_S = 5.0          # longest single engagement
COOLDOWN_S = 1.0     # free mouse after an engagement the watchdog had to end
ESC_PAUSE_S = 10.0   # no engagement this long after the player pressed Esc
ACK_TIMEOUT_S = 0.25 # how long hold() waits for the hook thread to install the hooks
SETTINGS_FILE = "ui.json"
SETTING_KEY = "mouse_lock"

# Windows messages and flags (winuser.h)
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_MOUSEHWHEEL = 0x020E
VK_ESCAPE = 0x1B
LLMHF_INJECTED = 0x01
LLMHF_LOWER_IL_INJECTED = 0x02

BLOCKED_MOUSE = frozenset({WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN,
                           WM_MOUSEWHEEL, WM_MOUSEHWHEEL})
INJECTED = LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED

MouseCallback = Callable[[int, int], bool]       # (message, flags) -> swallow
KeyCallback = Callable[[int, int, int], None]    # (message, vk, flags), observe only
Timer = Callable[[float, Callable[[], None]], Any]  # (seconds, fn) -> handle with cancel()


class HookBackend(Protocol):
    """The OS layer (ctypes on Windows, a fake in tests)."""

    def hook(self, on_mouse: MouseCallback, on_key: KeyCallback) -> bool:
        """Installs the mouse (and keyboard) hooks; True when the mouse hook is in."""

    def unhook(self) -> None:
        """Removes the hooks (may finish a moment later on the hook thread)."""

    def close(self) -> None:
        """Removes the hooks and ends the hook thread."""


class MouseGuard(Protocol):
    def hold(self) -> contextlib.AbstractContextManager[Any]: ...


def mouse_lock_setting(path: Path | None = None) -> bool:
    """"Blokuj mysz, gdy Supporter klika": ``mouse_lock`` in ui.json; missing or invalid means on."""
    try:
        if path is None:
            from eu4_supporter.config import data_dir

            path = data_dir() / SETTINGS_FILE
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return True
    value = data.get(SETTING_KEY) if isinstance(data, dict) else None
    return value if isinstance(value, bool) else True


def _thread_timer(seconds: float, fn: Callable[[], None]) -> threading.Timer:
    timer = threading.Timer(seconds, fn)
    timer.name = "mouse-guard-watchdog"
    timer.daemon = True
    timer.start()
    return timer


def default_backend() -> HookBackend | None:
    if sys.platform != "win32":
        return None
    return WindowsHookBackend()


class InputGuard:
    """Re-entrant mouse block for click sequences. Off until ``enable()`` (the runtime turns it on
    for the real game), so tests and tools that build procedures never touch the real mouse."""

    def __init__(self, backend_factory: Callable[[], HookBackend | None] | None = None, *,
                 clock: Callable[[], float] = time.monotonic, timer: Timer = _thread_timer,
                 setting: Callable[[], bool] = mouse_lock_setting, cap_s: float = CAP_S) -> None:
        self._backend_factory = backend_factory or default_backend
        self._clock = clock
        self._timer = timer
        self._setting = setting
        self._cap = cap_s
        self._lock = threading.RLock()
        self._backend: HookBackend | None = None
        self._unusable = False       # no backend or the hook failed: a no-op from now on
        self._active = False         # enable() was called and shutdown() was not
        self._override: bool | None = None
        self._atexit = False
        self._depth = 0
        self._serial = 0             # engagement number, so a late watchdog cannot end a newer one
        self._hooked = False
        self._watchdog: Any = None
        self._paused_until = float("-inf")
        # Read and written by the hook callbacks: plain attributes only (atomic under the GIL).
        self._blocking = False
        self._deadline = 0.0
        self._esc_at: float | None = None

    # ---- control (runtime, UI)

    def enable(self) -> None:
        with self._lock:
            self._active = True
            if not self._atexit:
                self._atexit = True
                atexit.register(self.shutdown)

    def set_enabled(self, value: bool | None) -> None:
        """Overrides the ui.json setting (None: read the file again on each engagement)."""
        self._override = value

    def shutdown(self) -> None:
        """Frees the mouse and ends the hook thread. Safe to call more than once and from any thread."""
        with self._lock:
            self._active = False
            self._stop()
            backend, self._backend = self._backend, None
        if backend is not None:
            try:
                backend.close()
            except Exception as e:  # noqa: BLE001 - shutdown must never fail
                log.debug("Mouse guard close failed: %s", e)

    @property
    def engaged(self) -> bool:
        """Whether real mouse input is being swallowed right now."""
        return self._blocking and self._clock() < self._deadline

    # ---- engagement

    @contextlib.contextmanager
    def hold(self) -> Iterator[None]:
        """Blocks the real mouse for the block's length (at most ``CAP_S``). Nested holds share one
        engagement. Leaving the block by any path (exception, cancellation) frees the mouse."""
        self._begin()
        try:
            yield
        finally:
            self._end()

    def _wanted(self) -> bool:
        if self._override is not None:
            return self._override
        try:
            return bool(self._setting())
        except Exception:  # noqa: BLE001 - a broken setting reader means the default (on)
            return True

    def _get_backend(self) -> HookBackend | None:
        if self._backend is None and not self._unusable:
            try:
                self._backend = self._backend_factory()
            except Exception as e:  # noqa: BLE001
                log.warning("Mouse guard unavailable: %s", e)
                self._backend = None
            if self._backend is None:
                self._unusable = True
                log.info("Mouse guard off: no low-level mouse hook on this system")
        return self._backend

    def _begin(self) -> None:
        """Never raises an ``Exception`` and never leaves the hook in without a running watchdog:
        any failure frees the mouse and turns the guard off (the procedure goes on unguarded)."""
        with self._lock:
            self._depth += 1
            if self._depth > 1:
                return  # nested: the outer hold decides (an expired engagement stays expired)
            self._serial += 1
            self._esc_at = None
            try:
                self._engage()
            except Exception as e:  # noqa: BLE001 - e.g. no thread for the watchdog at interpreter exit
                self._stop()
                self._unusable = True
                log.warning("Mouse guard off: %s: %s", type(e).__name__, e)
            except BaseException:  # KeyboardInterrupt and the like: free the mouse, keep the depth even
                self._stop()
                self._depth -= 1
                raise

    def _engage(self) -> None:
        """Starts one engagement (lock held, depth 1)."""
        if not self._active or self._unusable:
            return
        now = self._clock()
        if now < self._paused_until or not self._wanted():
            return
        backend = self._get_backend()
        if backend is None:
            return
        self._deadline = now + self._cap
        self._blocking = True
        self._hooked = True  # before hook(): whatever happens next, _stop() posts the unhook
        try:
            ok = backend.hook(self._on_mouse, self._on_key)
        except Exception as e:  # noqa: BLE001
            ok = False
            log.debug("Mouse hook raised: %s", e)
        if not ok:
            self._stop()
            self._unusable = True
            log.warning("Mouse guard off: the low-level mouse hook could not be installed")
            return
        serial = self._serial
        self._watchdog = self._timer(self._cap, lambda: self._expire(serial))

    def _end(self) -> None:
        with self._lock:
            self._depth = max(0, self._depth - 1)
            if self._depth > 0:
                return
            esc_at = self._esc_at
            self._stop()
            if esc_at is not None:
                self._paused_until = max(self._paused_until, esc_at + ESC_PAUSE_S)

    def _stop(self) -> None:
        """Frees the mouse now (lock held)."""
        self._blocking = False
        watchdog, self._watchdog = self._watchdog, None
        if watchdog is not None:
            try:
                watchdog.cancel()
            except Exception:  # noqa: BLE001
                pass
        if self._hooked:
            self._hooked = False
            if self._backend is not None:
                try:
                    self._backend.unhook()
                except Exception as e:  # noqa: BLE001
                    log.debug("Mouse unhook failed: %s", e)

    def _expire(self, serial: int) -> None:
        """The watchdog: the cap passed and the hold is still open (our code is slow or hangs)."""
        with self._lock:
            if serial != self._serial or not self._hooked:
                return
            self._stop()
            self._paused_until = max(self._paused_until, self._clock() + COOLDOWN_S)
        log.info("Mouse guard released by the %.0f s watchdog", self._cap)

    # ---- hook callbacks (hook thread: trivial, no IO, no locks)

    def _on_mouse(self, message: int, flags: int) -> bool:
        """True: swallow this mouse event."""
        if not self._blocking or flags & INJECTED or message not in BLOCKED_MOUSE:
            return False
        if self._clock() >= self._deadline:
            self._blocking = False
            return False
        return True

    def _on_key(self, message: int, vk: int, flags: int) -> None:
        """Observes only: Esc pressed while engaged frees the mouse at once."""
        if vk == VK_ESCAPE and self._blocking and (message == WM_KEYDOWN or message == WM_SYSKEYDOWN):
            self._blocking = False
            self._esc_at = self._clock()


# --------------------------------------------------------------------------- the shared guard

_shared: InputGuard | None = None
_shared_lock = threading.Lock()


def shared() -> InputGuard:
    """The process-wide guard the procedures use by default (off until ``enable()``)."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = InputGuard()
        return _shared


# --------------------------------------------------------------------------- Windows (ctypes)

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
HC_ACTION = 0
WM_QUIT = 0x0012
WM_USER = 0x0400
WM_APP = 0x8000
MSG_HOOK = WM_APP + 1
MSG_UNHOOK = WM_APP + 2
PM_NOREMOVE = 0x0000
MSLL_FLAGS_OFFSET = 12   # MSLLHOOKSTRUCT: POINT pt (8), DWORD mouseData (4), DWORD flags
KBDLL_FLAGS_OFFSET = 8   # KBDLLHOOKSTRUCT: DWORD vkCode, DWORD scanCode, DWORD flags
DPI_PER_MONITOR_V2 = -4  # DPI_AWARENESS_CONTEXT: hook points and cursor positions in the same pixels
VIRTUAL_SCREEN = (76, 77, 78, 79)  # GetSystemMetrics: left, top, width, height of all monitors


class WindowsHookBackend:
    """WH_MOUSE_LL + WH_KEYBOARD_LL on a daemon thread with its own GetMessage loop. Hooks are
    installed and removed on that thread (posted messages); the callbacks run there too."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ct = ctypes
        lresult = ctypes.c_ssize_t
        self._HOOKPROC = ctypes.WINFUNCTYPE(lresult, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        # Own DLL objects: argtypes set here never clash with other modules' ctypes.windll use.
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, self._HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = lresult
        user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
        user32.UnhookWindowsHookEx.restype = wintypes.BOOL
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.restype = wintypes.BOOL
        user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                        wintypes.UINT, wintypes.UINT]
        user32.PeekMessageW.restype = wintypes.BOOL
        user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.PostThreadMessageW.restype = wintypes.BOOL
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        user32.SetCursorPos.restype = wintypes.BOOL
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        kernel32.GetCurrentThreadId.argtypes = []
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self._user32 = user32
        self._kernel32 = kernel32
        self._MSG = wintypes.MSG
        self._POINT = wintypes.POINT
        self._flags_at = ctypes.c_uint32.from_address
        self._point_at = wintypes.POINT.from_address
        self._frozen: tuple[int, int] | None = None  # where the real cursor stands while engaged
        self._hand: tuple[int, int] | None = None    # where the player's hand has taken it since
        self._bounds = (0, 0, 0, 0)
        self._mouse_proc = self._HOOKPROC(self._mouse_cb)  # kept alive as long as the hooks
        self._key_proc = self._HOOKPROC(self._key_cb)
        self._on_mouse: MouseCallback | None = None
        self._on_key: KeyCallback | None = None
        self._mouse_hook: int | None = None
        self._key_hook: int | None = None
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._ack = threading.Event()
        self._closed = False

    # ---- callbacks (hook thread)

    # Nothing may leave a hook callback: ctypes would print the error (IO in the callback) and hand
    # Windows an undefined return value, which can swallow the event. Any failure means "pass it on".

    def _mouse_cb(self, code: int, wparam: int, lparam: int) -> int:
        try:
            on_mouse = self._on_mouse
            if code == HC_ACTION and on_mouse is not None and lparam:
                swallowed = on_mouse(wparam, self._flags_at(lparam + MSLL_FLAGS_OFFSET).value)
                if wparam == WM_MOUSEMOVE and self._frozen is not None:
                    self._follow_hand(lparam, swallowed)
                if swallowed:
                    return 1
        except BaseException:  # noqa: BLE001
            pass
        return self._next(code, wparam, lparam)

    def _follow_hand(self, lparam: int, swallowed: bool) -> None:
        """Adds up a swallowed move. The hook gets the point the cursor would go to, and the cursor
        stands still, so the move is that point minus the frozen one. A move that passes (Esc, the
        cap, another tool) puts the cursor back in use: nothing to catch up with any more."""
        frozen = self._frozen
        if not swallowed or frozen is None:
            self._frozen = self._hand = None
            return
        point = self._point_at(lparam)
        x, y = self._hand or frozen
        left, top, right, bottom = self._bounds
        self._hand = (min(max(x + point.x - frozen[0], left), right),
                      min(max(y + point.y - frozen[1], top), bottom))

    def _key_cb(self, code: int, wparam: int, lparam: int) -> int:
        try:
            on_key = self._on_key
            if code == HC_ACTION and on_key is not None and lparam:
                on_key(wparam, self._flags_at(lparam).value, self._flags_at(lparam + KBDLL_FLAGS_OFFSET).value)
        except BaseException:  # noqa: BLE001
            pass
        return self._next(code, wparam, lparam)  # the keyboard is never swallowed

    def _next(self, code: int, wparam: int, lparam: int) -> int:
        try:
            return int(self._user32.CallNextHookEx(None, code, wparam, lparam))
        except BaseException:  # noqa: BLE001 - 0: the event goes on (only later hooks are skipped)
            return 0

    # ---- the hook thread

    def _run(self) -> None:
        msg = self._MSG()
        try:
            self._tid = self._kernel32.GetCurrentThreadId()
            self._use_real_pixels()
            self._user32.PeekMessageW(self._ct.byref(msg), None, WM_USER, WM_USER, PM_NOREMOVE)  # makes the queue
        finally:
            self._ready.set()
        try:
            while True:
                got = self._user32.GetMessageW(self._ct.byref(msg), None, 0, 0)
                if got == 0 or got == -1:
                    break
                if msg.message == MSG_HOOK:
                    self._install()
                    self._ack.set()
                elif msg.message == MSG_UNHOOK:
                    self._remove()
        finally:
            self._remove()
            self._ack.set()

    def _use_real_pixels(self) -> None:
        """This thread only: without it a process that is not DPI aware (dev tools without Qt) gets
        scaled cursor positions but unscaled hook points."""
        try:
            set_context = self._user32.SetThreadDpiAwarenessContext
            set_context.argtypes = [self._ct.c_void_p]
            set_context.restype = self._ct.c_void_p
            set_context(DPI_PER_MONITOR_V2)
        except (AttributeError, OSError):  # before Windows 10 1703
            pass

    def _freeze(self) -> None:
        point = self._POINT()
        self._hand = None
        self._frozen = (point.x, point.y) if self._user32.GetCursorPos(self._ct.byref(point)) else None
        left, top, width, height = (self._user32.GetSystemMetrics(i) for i in VIRTUAL_SCREEN)
        self._bounds = (left, top, left + width - 1, top + height - 1)

    def _catch_up(self) -> None:
        """After the unhook: the cursor goes where the hand went (nothing when it did not move)."""
        hand, self._hand, self._frozen = self._hand, None, None
        if hand is not None:
            self._user32.SetCursorPos(*hand)

    def _install(self) -> None:
        module = self._kernel32.GetModuleHandleW(None)
        if not self._mouse_hook:
            self._freeze()
            self._mouse_hook = self._user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_proc, module, 0) or None
        if self._mouse_hook and not self._key_hook:
            self._key_hook = self._user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._key_proc, module, 0) or None

    def _remove(self) -> None:
        for name in ("_mouse_hook", "_key_hook"):
            handle = getattr(self, name)
            setattr(self, name, None)
            if handle:
                self._user32.UnhookWindowsHookEx(handle)
        self._catch_up()

    def _start(self) -> bool:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="mouse-guard", daemon=True)
            self._thread.start()
            self._ready.wait(1.0)
        return self._thread.is_alive() and bool(self._tid)

    # ---- HookBackend

    def hook(self, on_mouse: MouseCallback, on_key: KeyCallback) -> bool:
        if self._closed:
            return False
        self._on_mouse, self._on_key = on_mouse, on_key
        if not self._start():
            return False
        # Always through the queue: an unhook posted by the previous engagement is handled first.
        self._ack.clear()
        if not self._user32.PostThreadMessageW(self._tid, MSG_HOOK, 0, 0):
            return False
        self._ack.wait(ACK_TIMEOUT_S)
        return bool(self._mouse_hook)

    def unhook(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._user32.PostThreadMessageW(self._tid, MSG_UNHOOK, 0, 0)

    def close(self) -> None:
        self._closed = True
        self._on_mouse = self._on_key = None  # pass everything through from now on
        thread = self._thread
        if thread is not None and thread.is_alive():
            self._user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            thread.join(1.0)
        if self._mouse_hook or self._key_hook:
            self._remove()  # last resort from this thread (the hook thread did not end in time)
