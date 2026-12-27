"""Windows przez ctypes: okno EU4, pierwszy plan, fokus, skróty globalne, okna bez aktywacji.

Wszystko jest „najlepszym wysiłkiem”: poza Windows albo przy platformie Qt innej niż ``windows``
(np. ``offscreen`` w testach) funkcje nic nie robią i zwracają wartości neutralne. Żadna
nie rzuca wyjątku do UI.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtGui import QGuiApplication

log = logging.getLogger("eu4_supporter.ui.win32")

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = [_EnumWindowsProc, wintypes.LPARAM]
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    _user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, wintypes.UINT]
    _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user32.MonitorFromWindow.restype = wintypes.HMONITOR
    _user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD

MOD_SHIFT = 0x0004
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SPI_GETCLIENTAREAANIMATION = 0x1042
GA_ROOT = 2
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_ORDER_ONLY = 0x0001 | 0x0002 | 0x0010 | 0x0200   # NOSIZE | NOMOVE | NOACTIVATE | NOOWNERZORDER
MONITOR_DEFAULTTONULL = 0

GAME_EXE = "eu4.exe"
GAME_TITLE = "Europa Universalis IV"


def native() -> bool:
    """Czy działa prawdziwy Windows z platformą Qt ``windows`` (nie offscreen/minimal)."""
    if not IS_WINDOWS:
        return False
    app = QGuiApplication.instance()
    return app is not None and QGuiApplication.platformName() == "windows"


def window_pid(hwnd: int) -> int:
    if not native() or not hwnd:
        return 0
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def game_running(pid: int) -> bool:
    """Czy proces gry jeszcze działa, także gdy przez chwilę nie ma okna."""
    return bool(native() and pid and _process_name(pid) == GAME_EXE)


def _process_name(pid: int) -> str:
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def _title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


MIN_GAME_CLIENT_W = 200


def pick_game_window(candidates: list[tuple[int, str, str, int]]) -> int | None:
    """Wybór okna gry z (hwnd, nazwa procesu, tytuł, szerokość klienta) w kolejności Z.

    Proces ``eu4.exe`` wygrywa zawsze, a z jego okien największe (nie mały splash ani okienko z błędem).
    Sam tytuł liczy się tylko wtedy, gdy nazwy procesu nie da się odczytać — inaczej karta przeglądarki
    „Europa Universalis IV Wiki – Google Chrome” stałaby się „grą” i nakładka jeździłaby za przeglądarką."""
    game = [c for c in candidates if c[1] == GAME_EXE]
    if game:
        return max(game, key=lambda c: c[3])[0]
    for hwnd, name, title, _width in candidates:
        if not name and title.startswith(GAME_TITLE):
            return hwnd
    return None


def find_game_window() -> int | None:
    """Główne okno EU4: proces ``eu4.exe`` (tytuł tylko, gdy procesu nie da się odczytać)."""
    if not native():
        return None
    candidates: list[tuple[int, str, str, int]] = []

    def visit(hwnd, _lparam):  # noqa: ANN001 - sygnatura WinAPI
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            name = _process_name(window_pid(hwnd))
            title = _title(hwnd)
            if name == GAME_EXE or (not name and title.startswith(GAME_TITLE)):
                rect = wintypes.RECT()
                width = rect.right if _user32.GetClientRect(hwnd, ctypes.byref(rect)) else 0
                candidates.append((int(hwnd), name, title, int(width)))
        except Exception:  # noqa: BLE001
            pass
        return True

    try:
        _user32.EnumWindows(_EnumWindowsProc(visit), 0)
    except Exception:  # noqa: BLE001
        log.exception("EnumWindows nie powiodło się")
    return pick_game_window(candidates)


def client_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """(L, T, R, B) obszaru klienta w pikselach fizycznych ekranu."""
    if not native() or not hwnd or not _user32.IsWindow(hwnd):
        return None
    rect = wintypes.RECT()
    if not _user32.GetClientRect(hwnd, ctypes.byref(rect)):
        return None
    origin = wintypes.POINT(0, 0)
    if not _user32.ClientToScreen(hwnd, ctypes.byref(origin)):
        return None
    return origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom


def is_minimized(hwnd: int) -> bool:
    return bool(native() and hwnd and _user32.IsIconic(hwnd))


def foreground_window() -> int:
    if not native():
        return 0
    return int(_user32.GetForegroundWindow() or 0)


def is_own_window(hwnd: int) -> bool:
    return window_pid(hwnd) == os.getpid()


def same_window(a: int, b: int) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if not native():
        return False
    return int(_user32.GetAncestor(a, GA_ROOT) or 0) == int(_user32.GetAncestor(b, GA_ROOT) or 0)


def same_monitor(a: int, b: int) -> bool:
    if not native():
        return True
    return _user32.MonitorFromWindow(a, MONITOR_DEFAULTTONULL) == _user32.MonitorFromWindow(b, MONITOR_DEFAULTTONULL)


# --------------------------------------------------------------------------- kolejność okien

def is_topmost(hwnd: int) -> bool:
    return bool(native() and _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)


def game_is_above(game: int, ours: list[int]) -> bool:
    """Czy gra leży nad którymś z naszych okien (``EnumWindows`` idzie od góry)."""
    if not native() or not game:
        return False
    left, above = set(ours), False

    def visit(hwnd, _lparam):  # noqa: ANN001 - sygnatura WinAPI
        nonlocal above
        left.discard(int(hwnd))
        above = bool(left) and int(hwnd) == game
        return bool(left) and not above

    _user32.EnumWindows(_EnumWindowsProc(visit), 0)
    return above


def _order(hwnd: int, after: int) -> None:
    if not _user32.SetWindowPos(hwnd, after, 0, 0, 0, 0, SWP_ORDER_ONLY):
        log.warning("SetWindowPos nie powiodło się (błąd %s)", ctypes.get_last_error())


def put_on_top(hwnd: int) -> None:
    """Nad wszystkie okna, bez zabierania fokusu."""
    if not native():
        return
    if is_topmost(hwnd):   # dokumentacja nie obiecuje, że drugi HWND_TOPMOST przesunie okno nad inne „na wierzchu”
        _order(hwnd, HWND_NOTOPMOST)
    _order(hwnd, HWND_TOPMOST)


def put_among_others(hwnd: int) -> None:
    """Zwykłe okno, na razie nad innymi zwykłymi."""
    if native():
        _order(hwnd, HWND_NOTOPMOST)


def set_foreground(hwnd: int) -> None:
    """Fokus na okno (z AttachThreadInput, żeby Windows nie odmówił)."""
    if not native() or not hwnd:
        return
    try:
        fg = _user32.GetForegroundWindow()
        fg_thread = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
        own = _kernel32.GetCurrentThreadId()
        attached = bool(fg_thread and fg_thread != own and _user32.AttachThreadInput(own, fg_thread, True))
        try:
            _user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                _user32.AttachThreadInput(own, fg_thread, False)
    except Exception:  # noqa: BLE001
        log.exception("SetForegroundWindow nie powiodło się")


def make_tool_noactivate(hwnd: int, noactivate: bool = True) -> None:
    """WS_EX_TOOLWINDOW (bez paska zadań) i opcjonalnie WS_EX_NOACTIVATE (klik nie zabiera fokusu)."""
    if not native() or not hwnd:
        return
    try:
        style = _user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_TOOLWINDOW
        if noactivate:
            style |= WS_EX_NOACTIVATE
        _user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, style)
    except Exception:  # noqa: BLE001
        log.exception("Nie można ustawić stylu okna")


def animations_enabled() -> bool:
    if not native():
        return True
    value = wintypes.BOOL(True)
    try:
        if _user32.SystemParametersInfoW(SPI_GETCLIENTAREAANIMATION, 0, ctypes.byref(value), 0):
            return bool(value.value)
    except Exception:  # noqa: BLE001
        pass
    return True


def message_id(message: object) -> tuple[int, int]:
    """(message, wParam) z ``MSG*`` przekazanego przez Qt do ``nativeEvent``/filtra."""
    msg = wintypes.MSG.from_address(int(message))
    return int(msg.message), int(msg.wParam or 0)


# --------------------------------------------------------------------------- skróty globalne

def key_code(key: str) -> int:
    """Kod klawisza Windows: litera albo F1–F12."""
    if len(key) > 1 and key[0].upper() == "F" and key[1:].isdigit():
        return 0x70 + int(key[1:]) - 1
    return ord(key.upper())


def key_down(key: str) -> bool:
    """Czy klawisz jest teraz wciśnięty (RegisterHotKey mówi tylko o wciśnięciu, nie o puszczeniu)."""
    return native() and bool(_user32.GetAsyncKeyState(key_code(key)) & 0x8000)


class HotkeyFilter(QAbstractNativeEventFilter):
    """Odbiera WM_HOTKEY z kolejki wątku GUI (RegisterHotKey z hwnd=NULL)."""

    def __init__(self, on_hotkey: Callable[[int], None]) -> None:
        super().__init__()
        self._on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type, message):  # noqa: N802 - API Qt
        try:
            if bytes(event_type) == b"windows_generic_MSG":
                msg, wparam = message_id(message)
                if msg == WM_HOTKEY:
                    self._on_hotkey(wparam)
                    return True, 0
        except Exception:  # noqa: BLE001
            log.exception("Błąd obsługi skrótu")
        return False, 0


class GlobalHotkeys:
    """Rejestracja Ctrl+Shift+<litera> albo samego klawisza (``bare``, np. F8). ``register`` zwraca False, gdy skrót zajął inny program."""

    def __init__(self, on_hotkey: Callable[[int], None]) -> None:
        self._registered: set[int] = set()
        self._filter: HotkeyFilter | None = None
        if native():
            self._filter = HotkeyFilter(on_hotkey)
            QGuiApplication.instance().installNativeEventFilter(self._filter)

    @property
    def available(self) -> bool:
        return self._filter is not None

    def is_registered(self, hotkey_id: int) -> bool:
        return hotkey_id in self._registered

    def register(self, hotkey_id: int, key: str, *, bare: bool = False) -> bool:
        if not self.available:
            return False
        if hotkey_id in self._registered:
            return True
        modifiers = MOD_NOREPEAT if bare else MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT
        ok = bool(_user32.RegisterHotKey(None, hotkey_id, modifiers, key_code(key)))
        if ok:
            self._registered.add(hotkey_id)
        else:
            log.warning("Skrót %s%s zajęty (błąd %s)", "" if bare else "Ctrl+Shift+", key, ctypes.get_last_error())
        return ok

    def unregister(self, hotkey_id: int) -> None:
        if hotkey_id in self._registered:
            _user32.UnregisterHotKey(None, hotkey_id)
            self._registered.discard(hotkey_id)

    def unregister_all(self) -> None:
        for hotkey_id in list(self._registered):
            self.unregister(hotkey_id)


# --------------------------------------------------------------------------- pełny ekran EU4

def eu4_settings_path() -> Path | None:
    if not IS_WINDOWS:
        return None
    try:
        import ctypes.wintypes as wt
        buf = ctypes.create_unicode_buffer(wt.MAX_PATH)
        # CSIDL_PERSONAL = 5 (Dokumenty, także przeniesione przez OneDrive)
        ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)
        docs = Path(buf.value)
    except Exception:  # noqa: BLE001
        docs = Path.home() / "Documents"
    return docs / "Paradox Interactive" / "Europa Universalis IV" / "settings.txt"


def exclusive_fullscreen(settings_text: str) -> bool:
    """True, gdy ``settings.txt`` EU4 mówi fullScreen=yes i borderless=no (nakładka niewidoczna).
    Nazwy kluczy do sprawdzenia na EU4 1.37.5; brak kluczy → False."""
    full = re.search(r"\bfullScreen\s*=\s*(yes|no)\b", settings_text, re.IGNORECASE)
    borderless = re.search(r"\bborderless\s*=\s*(yes|no)\b", settings_text, re.IGNORECASE)
    if not full or not borderless:
        return False
    return full.group(1).lower() == "yes" and borderless.group(1).lower() == "no"


def game_is_exclusive_fullscreen() -> bool:
    path = eu4_settings_path()
    if path is None:
        return False
    try:
        return exclusive_fullscreen(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return False
