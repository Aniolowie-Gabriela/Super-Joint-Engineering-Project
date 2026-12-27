"""Blokada prawdziwej myszy (eu4_supporter.game.input_guard) na atrapach warstwy ctypes, zegara i timera.
Żaden test poza jednym (tylko Windows, wszystko przepuszcza) nie zakłada prawdziwego haka."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import Callable
from typing import Any

import pytest

from eu4_supporter import runtime as runtime_mod
from eu4_supporter.config import Settings, data_dir
from eu4_supporter.game import input_guard as ig
from eu4_supporter.game.input_guard import InputGuard, mouse_lock_setting
from eu4_supporter.game.procedures import GameProcedures, _Run
from tests.supporter.test_procedures import KRAKOW, SANDOMIERZ, FakeTongs, alerts_bar, armies, topbar
from tests.supporter.test_procedures import text as outcome_text
from tests.supporter.test_procedures_setup import Game, SetupTongs


class FakeBackend:
    """The OS layer: remembers the callbacks so a test can feed it mouse and key events."""

    def __init__(self, ok: bool = True, raises: bool = False) -> None:
        self.ok = ok
        self.raises = raises
        self.hooks = 0
        self.unhooks = 0
        self.closed = 0
        self.on_mouse: Callable[[int, int], bool] | None = None
        self.on_key: Callable[[int, int, int], None] | None = None

    def hook(self, on_mouse, on_key) -> bool:
        self.hooks += 1
        if self.raises:
            raise OSError("no hooks here")
        self.on_mouse, self.on_key = on_mouse, on_key
        return self.ok

    def unhook(self) -> None:
        self.unhooks += 1

    def close(self) -> None:
        self.closed += 1

    def move(self, flags: int = 0) -> bool:
        assert self.on_mouse is not None
        return self.on_mouse(ig.WM_MOUSEMOVE, flags)

    def key(self, vk: int, message: int = ig.WM_KEYDOWN, flags: int = 0) -> None:
        assert self.on_key is not None
        self.on_key(message, vk, flags)


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Timers:
    """threading.Timer stand-in: a test fires the watchdog by hand."""

    class Handle:
        def __init__(self, seconds: float, fn: Callable[[], None]) -> None:
            self.seconds, self.fn, self.cancelled = seconds, fn, False

        def cancel(self) -> None:
            self.cancelled = True

    def __init__(self) -> None:
        self.started: list[Timers.Handle] = []

    def __call__(self, seconds: float, fn: Callable[[], None]) -> Timers.Handle:
        handle = Timers.Handle(seconds, fn)
        self.started.append(handle)
        return handle

    def fire_last(self) -> None:
        self.started[-1].fn()


def make(setting: Callable[[], bool] = lambda: True, backend: FakeBackend | None = None,
         enabled: bool = True) -> tuple[InputGuard, FakeBackend, Clock, Timers]:
    backend = backend or FakeBackend()
    clock, timers = Clock(), Timers()
    guard = InputGuard(lambda: backend, clock=clock, timer=timers, setting=setting)
    if enabled:
        guard.enable()
    return guard, backend, clock, timers


# --------------------------------------------------------------------------- engagement

def test_off_until_the_runtime_enables_it() -> None:
    made: list[int] = []
    guard = InputGuard(lambda: made.append(1) or FakeBackend(), setting=lambda: True)
    with guard.hold():
        assert not guard.engaged
    assert made == []  # no backend, no hook thread, nothing touched


def test_hold_blocks_and_releases() -> None:
    guard, backend, _, timers = make()
    with guard.hold():
        assert guard.engaged and backend.hooks == 1
        assert backend.move() is True
        assert timers.started[0].seconds == ig.CAP_S
    assert not guard.engaged
    assert backend.unhooks == 1 and timers.started[0].cancelled
    assert backend.move() is False  # the hook (if Windows has not removed it yet) passes everything


def test_nested_holds_keep_one_engagement() -> None:
    guard, backend, _, timers = make()
    with guard.hold():
        with guard.hold():
            with guard.hold():
                assert guard.engaged
            assert guard.engaged  # an inner exit does not free the mouse
        assert guard.engaged and backend.hooks == 1 and len(timers.started) == 1
    assert not guard.engaged and backend.unhooks == 1


def test_watchdog_caps_one_engagement_at_five_seconds() -> None:
    guard, backend, clock, timers = make()
    with guard.hold():
        clock.now += 4.9
        assert backend.move() is True
        clock.now += 0.2  # past the cap: the callback itself stops swallowing, even before the watchdog
        assert backend.move() is False and not guard.engaged
        timers.fire_last()  # the watchdog removes the hook while our code still "hangs" in the block
        assert backend.unhooks == 1
        with guard.hold():  # a nested hold does not start a new engagement
            assert not guard.engaged and backend.hooks == 1
    clock.now += 0.5
    with guard.hold():  # cooldown after the cap: the player gets the mouse for a moment
        assert not guard.engaged
    clock.now += ig.COOLDOWN_S
    with guard.hold():
        assert guard.engaged and backend.hooks == 2


def test_a_late_watchdog_does_not_end_a_newer_engagement() -> None:
    guard, backend, _, timers = make()
    with guard.hold():
        pass
    old = timers.started[0]
    with guard.hold():
        old.fn()  # the first engagement's timer, fired late
        assert guard.engaged and backend.unhooks == 1


def test_released_on_exception() -> None:
    guard, backend, _, _ = make()
    with pytest.raises(RuntimeError):
        with guard.hold():
            with guard.hold():
                raise RuntimeError("boom")
    assert not guard.engaged and backend.unhooks == 1
    with guard.hold():  # the depth went back to zero: the next hold engages again
        assert guard.engaged


async def test_released_on_cancellation() -> None:
    guard, backend, _, _ = make()
    started = asyncio.Event()

    async def procedure() -> None:
        with guard.hold():
            started.set()
            await asyncio.sleep(30)

    task = asyncio.create_task(procedure())
    await started.wait()
    assert guard.engaged
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not guard.engaged and backend.unhooks == 1


def test_shutdown_frees_the_mouse_and_ends_the_hook_thread() -> None:
    guard, backend, _, timers = make()
    with guard.hold():
        guard.shutdown()
        assert not guard.engaged and backend.unhooks == 1 and backend.closed == 1
        assert timers.started[0].cancelled
    with guard.hold():  # off after shutdown
        assert not guard.engaged
    guard.shutdown()  # twice is fine


# --------------------------------------------------------------------------- callback decision table

@pytest.mark.parametrize(("engaged", "message", "flags", "swallow"), [
    (True, ig.WM_MOUSEMOVE, 0, True),
    (True, ig.WM_LBUTTONDOWN, 0, True),
    (True, ig.WM_RBUTTONDOWN, 0, True),
    (True, ig.WM_MBUTTONDOWN, 0, True),
    (True, ig.WM_XBUTTONDOWN, 0, True),
    (True, ig.WM_MOUSEWHEEL, 0, True),
    (True, ig.WM_MOUSEHWHEEL, 0, True),
    (True, ig.WM_LBUTTONUP, 0, False),   # a release always passes: no button stuck "down"
    (True, ig.WM_RBUTTONUP, 0, False),
    (True, ig.WM_XBUTTONUP, 0, False),
    (True, ig.WM_MOUSEMOVE, ig.LLMHF_INJECTED, False),            # other tools' input passes
    (True, ig.WM_LBUTTONDOWN, ig.LLMHF_LOWER_IL_INJECTED, False),
    (False, ig.WM_MOUSEMOVE, 0, False),
    (False, ig.WM_LBUTTONDOWN, 0, False),
])
def test_mouse_decision(engaged: bool, message: int, flags: int, swallow: bool) -> None:
    guard, backend, _, _ = make()
    if engaged:
        with guard.hold():
            assert backend.on_mouse is not None and backend.on_mouse(message, flags) is swallow
    else:
        with guard.hold():
            pass
        assert backend.on_mouse is not None and backend.on_mouse(message, flags) is swallow


def test_escape_frees_the_mouse_at_once_and_pauses_the_guard() -> None:
    guard, backend, clock, _ = make()
    with guard.hold():
        backend.key(ord("A"))
        backend.key(ig.VK_ESCAPE, 0x0101)  # WM_KEYUP
        assert guard.engaged  # other keys and Esc's release change nothing
        assert backend.on_key is not None and backend.on_key(ig.WM_KEYDOWN, ig.VK_ESCAPE, 0) is None  # observe only
        assert not guard.engaged and backend.move() is False
    with guard.hold():  # the player wants the mouse: no engagement for a while
        assert not guard.engaged
    clock.now += ig.ESC_PAUSE_S
    with guard.hold():
        assert guard.engaged


def test_escape_while_not_engaged_changes_nothing() -> None:
    guard, backend, _, _ = make()
    with guard.hold():
        pass
    backend.key(ig.VK_ESCAPE, ig.WM_SYSKEYDOWN)
    with guard.hold():
        assert guard.engaged


# --------------------------------------------------------------------------- the setting

def test_setting_off_means_no_hook_and_is_read_again_each_time() -> None:
    path = data_dir() / ig.SETTINGS_FILE  # SUPPORTER_DATA_DIR from conftest: a temp folder
    path.write_text(json.dumps({"mouse_lock": False, "other": 1}), encoding="utf-8")
    guard, backend, _, _ = make(setting=mouse_lock_setting)
    with guard.hold():
        assert not guard.engaged and backend.hooks == 0
    path.write_text(json.dumps({"mouse_lock": True}), encoding="utf-8")
    with guard.hold():
        assert guard.engaged


@pytest.mark.parametrize("content", [None, "", "{not json", "[]", '"x"', '{"mouse_lock": "no"}',
                                     '{"mouse_lock": 0}', '{"mouse_lock": null}', '{"other": false}'])
def test_missing_or_invalid_setting_means_on(content: str | None) -> None:
    path = data_dir() / ig.SETTINGS_FILE
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert mouse_lock_setting() is True


def test_setting_with_a_bom_is_read() -> None:
    path = data_dir() / ig.SETTINGS_FILE
    path.write_text('{"mouse_lock": false}', encoding="utf-8-sig")
    assert mouse_lock_setting() is False


def test_set_enabled_overrides_the_file() -> None:
    guard, backend, _, _ = make(setting=lambda: True)
    guard.set_enabled(False)
    with guard.hold():
        assert not guard.engaged
    guard.set_enabled(None)
    with guard.hold():
        assert guard.engaged


def test_a_broken_setting_reader_means_on() -> None:
    def broken() -> bool:
        raise ValueError("bad")

    guard, _, _, _ = make(setting=broken)
    with guard.hold():
        assert guard.engaged


# --------------------------------------------------------------------------- no hook: a no-op

def test_hook_install_failure_is_a_no_op_with_one_log_line(caplog) -> None:
    caplog.set_level(logging.INFO, logger=ig.__name__)
    for backend in (FakeBackend(ok=False), FakeBackend(raises=True)):
        caplog.clear()
        guard, _, _, timers = make(backend=backend)
        for _ in range(3):
            with guard.hold():
                assert not guard.engaged
        assert backend.hooks == 1 and timers.started == []
        assert len([r for r in caplog.records if "Mouse guard off" in r.message]) == 1


def test_a_failed_install_still_removes_a_hook_that_comes_in_late() -> None:
    backend = FakeBackend(ok=False)  # e.g. the ack timed out: the hook thread may install it a moment later
    guard, _, _, _ = make(backend=backend)
    with guard.hold():
        assert not guard.engaged
    assert backend.unhooks == 1


def test_a_watchdog_that_cannot_start_frees_the_mouse_and_turns_the_guard_off(caplog) -> None:
    caplog.set_level(logging.INFO, logger=ig.__name__)
    backend = FakeBackend()

    def no_timer(seconds: float, fn: Callable[[], None]) -> Any:
        raise RuntimeError("can't create new thread at interpreter shutdown")

    guard = InputGuard(lambda: backend, clock=Clock(), timer=no_timer, setting=lambda: True)
    guard.enable()
    with guard.hold():  # no error for the procedure, and never a hook without its watchdog
        assert not guard.engaged
        assert backend.hooks == 1 and backend.unhooks == 1
    for _ in range(2):
        with guard.hold():
            assert not guard.engaged
    assert backend.hooks == 1 and guard._depth == 0
    assert len([r for r in caplog.records if "Mouse guard off" in r.message]) == 1


def test_an_interrupt_while_hooking_frees_the_mouse_and_keeps_the_depth_even() -> None:
    class Interrupting(FakeBackend):
        def hook(self, on_mouse, on_key) -> bool:
            super().hook(on_mouse, on_key)
            raise KeyboardInterrupt

    backend = Interrupting()
    guard, _, _, timers = make(backend=backend)
    with pytest.raises(KeyboardInterrupt):
        with guard.hold():
            pass
    assert not guard.engaged and backend.unhooks == 1 and timers.started == []
    assert guard._depth == 0
    assert backend.on_mouse is not None and backend.move() is False


def test_no_backend_off_windows_is_a_no_op_with_one_log_line(caplog) -> None:
    caplog.set_level(logging.INFO, logger=ig.__name__)
    guard = InputGuard(lambda: None, setting=lambda: True)
    guard.enable()
    for _ in range(3):
        with guard.hold():
            assert not guard.engaged
    assert len([r for r in caplog.records if "Mouse guard off" in r.message]) == 1


def test_default_backend_only_on_windows(monkeypatch) -> None:
    monkeypatch.setattr(ig.sys, "platform", "linux")
    assert ig.default_backend() is None


@pytest.mark.skipif(sys.platform != "win32", reason="the real hook exists only on Windows")
def test_windows_backend_installs_and_removes_its_hooks() -> None:
    """The real ctypes layer with callbacks that let everything through (no input is blocked)."""
    backend = ig.WindowsHookBackend()
    try:
        assert backend.hook(lambda message, flags: False, lambda message, vk, flags: None) is True
        assert backend._mouse_hook and backend._key_hook
        assert backend.hook(lambda message, flags: False, lambda message, vk, flags: None) is True
    finally:
        backend.close()
    assert not backend._mouse_hook and not backend._key_hook
    assert backend._thread is not None and not backend._thread.is_alive()
    assert backend.hook(lambda message, flags: False, lambda message, vk, flags: None) is False  # closed


@pytest.mark.skipif(sys.platform != "win32", reason="the real hook exists only on Windows")
def test_windows_callbacks_pass_the_event_on_whatever_fails() -> None:
    """Through the real WINFUNCTYPE thunks, no hook installed: a failing callback or a failing
    CallNextHookEx must give "pass it on", never an undefined value that swallows the event."""
    import ctypes

    class User32:
        def __init__(self) -> None:
            self.raises = False
            self.calls = 0

        def CallNextHookEx(self, hook: Any, code: int, wparam: int, lparam: int) -> int:  # noqa: N802
            self.calls += 1
            if self.raises:
                raise OSError("gone")
            return 0

    backend = ig.WindowsHookBackend()
    user32 = User32()
    backend._user32 = user32
    data = (ctypes.c_uint32 * 6)()  # MSLLHOOKSTRUCT / KBDLLHOOKSTRUCT sized
    data[0] = ig.VK_ESCAPE
    lparam = ctypes.addressof(data)
    seen: list[tuple[int, int]] = []

    def swallow(message: int, flags: int) -> bool:
        seen.append((message, flags))
        return True

    def broken(*_: Any) -> Any:
        raise RuntimeError("bug in the decision")

    data[3] = ig.LLMHF_INJECTED  # flags at offset 12
    backend._on_mouse = swallow
    assert backend._mouse_proc(ig.HC_ACTION, ig.WM_MOUSEMOVE, lparam) == 1
    assert seen == [(ig.WM_MOUSEMOVE, ig.LLMHF_INJECTED)] and user32.calls == 0
    backend._on_mouse = broken
    assert backend._mouse_proc(ig.HC_ACTION, ig.WM_MOUSEMOVE, lparam) == 0 and user32.calls == 1
    backend._on_key = broken
    assert backend._key_proc(ig.HC_ACTION, ig.WM_KEYDOWN, lparam) == 0 and user32.calls == 2
    user32.raises = True
    backend._on_mouse = lambda message, flags: False
    assert backend._mouse_proc(ig.HC_ACTION, ig.WM_MOUSEMOVE, lparam) == 0
    assert backend._key_proc(ig.HC_ACTION, ig.WM_KEYDOWN, lparam) == 0
    keys: list[tuple[int, int, int]] = []
    user32.raises = False
    data[2] = 0x10  # KBDLLHOOKSTRUCT.flags at offset 8
    backend._on_key = lambda message, vk, flags: keys.append((message, vk, flags))
    assert backend._key_proc(ig.HC_ACTION, ig.WM_KEYDOWN, lparam) == 0
    assert keys == [(ig.WM_KEYDOWN, ig.VK_ESCAPE, 0x10)]


# --------------------------------------------------------------------------- procedures and runtime

class Recording:
    """Wraps a FakeTongs: notes whether the guard was engaged at every call."""

    def __init__(self, fake: FakeTongs, guard: InputGuard) -> None:
        self.fake, self.guard = fake, guard
        self.seen: list[tuple[str, bool]] = []

    async def __call__(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.seen.append((name, self.guard.engaged))
        return await self.fake(name, args)

    def during(self, name: str) -> list[bool]:
        return [engaged for n, engaged in self.seen if n == name]


async def no_sleep(_: float) -> None:
    return None


async def test_default_procedures_use_the_shared_guard_which_is_off() -> None:
    procs = GameProcedures(FakeTongs(), sleep=no_sleep)
    assert procs.guard is ig.shared()
    assert not ig.shared()._active  # only the real runtime enables it


async def test_army_move_on_the_map_clicks_with_the_mouse_blocked() -> None:
    guard, backend, _, _ = make()
    fake = FakeTongs()
    orders = armies(fake, in_outliner=False)
    raw = Recording(fake, guard)
    outcome = await GameProcedures(raw, sleep=no_sleep, guard=guard).call(
        "game_army_move", {"army": "12", "province_id": KRAKOW})
    assert not outcome.is_error, outcome_text(outcome)
    assert orders
    clicks = raw.during("tongs_click_point")
    assert len(clicks) == 2 and all(clicks)  # the left click on the army and the right click on the target
    assert all(raw.during("tongs_move")) and all(raw.during("tongs_province_goto"))
    assert raw.during("tongs_units") == [False]  # reads outside the click sequences: the mouse is free
    assert raw.during("tongs_release") == [False]
    assert not guard.engaged and backend.hooks == backend.unhooks >= 2


class Pointer:
    """A game whose widget clicks are refused (``error``) while the player's mouse is free and moving."""

    def __init__(self, guard: InputGuard, error: dict[str, Any] | None) -> None:
        self.guard, self.error = guard, error
        self.held: list[bool] = []

    async def __call__(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        assert name == "tongs_ui_click"
        self.held.append(self.guard.engaged)
        if self.error is not None and not self.guard.engaged:
            return {"ok": False, **self.error}
        return {"ok": True}


async def test_a_click_leaves_the_mouse_free_when_nobody_moves_it() -> None:
    guard, backend, _, _ = make()
    game = Pointer(guard, None)
    run = _Run(game, no_sleep, 20, guard)
    for _ in range(3):
        assert (await run.click("a/b", "x"))["ok"] is True
    assert game.held == [False] * 3 and backend.hooks == 0


@pytest.mark.parametrize("retry", [True, False])
@pytest.mark.parametrize("covered_by", [None, "minimap_panel/custom_mapmode_2"])
async def test_a_moving_mouse_is_blocked_only_after_a_refusal(retry: bool, covered_by: str | None) -> None:
    guard, backend, _, _ = make()
    game = Pointer(guard, {"error": "covered", "covered_by": covered_by})
    run = _Run(game, no_sleep, 20, guard)
    assert (await run.click("a/b", "x", retry=retry))["ok"] is True
    assert game.held == [False, True]
    assert (await run.click("a/c", "y", retry=retry))["ok"] is True
    assert game.held == [False, True, True]  # the mouse is known to move: no second refusal
    assert not guard.engaged and backend.hooks == backend.unhooks == 2


async def test_clicks_the_model_sends_directly_survive_a_moving_mouse() -> None:
    from tests.supporter.test_game_bridge import FakeServer
    from tests.supporter.test_game_bridge import make as make_bridge

    guard, _, _, _ = make()
    held: list[tuple[str, bool, dict[str, Any]]] = []

    def answer(name: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def on(args: dict[str, Any]) -> dict[str, Any]:
            held.append((name, guard.engaged, args))
            return {"ok": True} if guard.engaged else {"ok": False, "error": "covered"}
        return on

    names = ("tongs_ui_click", "tongs_event_choose", "tongs_click_point")
    bridge = make_bridge(FakeServer({n: answer(n) for n in names}), None)
    bridge._procedures.guard = guard
    assert not (await bridge.call("tongs_ui_click", {"selector": "a", "wait": 30})).is_error
    assert not (await bridge.call("tongs_event_choose", {"event": 1, "option": 2})).is_error
    assert not (await bridge.call("tongs_click_point", {"x": 1, "y": 2})).is_error
    assert [(n, h) for n, h, _ in held] == [
        ("tongs_ui_click", False), ("tongs_ui_click", True),
        ("tongs_event_choose", False), ("tongs_event_choose", True),
        ("tongs_click_point", True),  # clicks whatever is there: never with a free mouse
    ]
    assert "wait" not in held[1][2]  # never a long wait with the mouse blocked
    assert not guard.engaged


async def test_a_refusal_that_is_not_about_the_pointer_is_not_repeated() -> None:
    from tests.supporter.test_game_bridge import FakeServer
    from tests.supporter.test_game_bridge import make as make_bridge

    server = FakeServer({"tongs_event_choose": {"ok": False, "error": "disabled"}})
    assert (await make_bridge(server, None).call("tongs_event_choose", {"option": 2})).is_error
    assert server.names() == ["tongs_event_choose"]


@pytest.mark.skipif(sys.platform != "win32", reason="ctypes.WinDLL exists only on Windows")
def test_the_cursor_catches_up_with_the_hand_after_the_block() -> None:
    """The real callback with a fake cursor: swallowed moves add up, stay on screen, and end once."""
    import ctypes

    class User32:
        def __init__(self) -> None:
            self.set: list[tuple[int, int]] = []

        def SetCursorPos(self, x: int, y: int) -> int:  # noqa: N802
            self.set.append((x, y))
            return 1

        def CallNextHookEx(self, *_: Any) -> int:  # noqa: N802
            return 0

    backend = ig.WindowsHookBackend()
    backend._user32 = user32 = User32()
    data = (ctypes.c_int32 * 8)()

    def move(x: int, y: int) -> int:
        data[0], data[1] = x, y
        return backend._mouse_proc(ig.HC_ACTION, ig.WM_MOUSEMOVE, ctypes.addressof(data))

    def freeze() -> None:
        backend._frozen, backend._hand, backend._bounds = (100, 100), None, (0, 0, 1919, 1079)

    backend._on_mouse = lambda message, flags: True
    freeze()
    assert move(110, 95) == 1 and move(105, 100) == 1  # +10,-5 then +5,0, each from the frozen point
    backend._remove()
    assert user32.set == [(115, 95)]
    backend._remove()
    assert user32.set == [(115, 95)]  # only once

    freeze()
    move(-900, 100)
    move(130, 100)
    backend._remove()
    assert user32.set[-1] == (30, 100)  # held at the edge of the screen, then +30

    freeze()
    backend._remove()
    assert len(user32.set) == 2  # the hand did not move: the cursor is left alone

    freeze()
    move(150, 100)
    backend._on_mouse = lambda message, flags: False  # Esc or the cap: the player has the cursor back
    move(101, 100)
    backend._remove()
    assert len(user32.set) == 2


async def test_outliner_click_is_free_and_alert_click_is_held() -> None:
    guard, _, _, _ = make()
    fake = FakeTongs()
    armies(fake)
    raw = Recording(fake, guard)
    outcome = await GameProcedures(raw, sleep=no_sleep, guard=guard).call(
        "game_army_move", {"army": "armia z kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, outcome_text(outcome)
    assert raw.during("tongs_ui_click") == [False]  # a checked click: the mouse stays free unless refused

    fake = FakeTongs()
    topbar(fake)
    alerts_bar(fake, [("", "GFX_alerticons", 43, None)])
    raw = Recording(fake, guard)
    await GameProcedures(raw, sleep=no_sleep, guard=guard).call("game_alert_dismiss", {"index": 1})
    assert raw.during("tongs_click_point") == [True]
    assert not guard.engaged


async def test_budget_slider_clicks_are_held() -> None:
    guard, _, _, _ = make()
    fake = SetupTongs()
    game = Game(fake)
    fake.on_point_click = game.slider_click
    raw = Recording(fake, guard)
    outcome = await GameProcedures(raw, sleep=no_sleep, guard=guard).call(
        "game_budget_set", {"slider": "root_out_corruption", "percent": 0})
    assert not outcome.is_error, outcome_text(outcome)
    assert raw.during("tongs_click_point") == [True]
    assert not guard.engaged


async def test_a_disabled_guard_changes_nothing_in_a_procedure() -> None:
    guard, backend, _, _ = make(setting=lambda: False)
    fake = FakeTongs()
    armies(fake, in_outliner=False)
    raw = Recording(fake, guard)
    outcome = await GameProcedures(raw, sleep=no_sleep, guard=guard).call(
        "game_army_move", {"army": "12", "province_id": KRAKOW})
    assert not outcome.is_error and backend.hooks == 0
    assert not any(engaged for _, engaged in raw.seen)


def test_runtime_enables_the_guard_and_shuts_it_down() -> None:
    from tests.supporter.test_runtime import Bridge, Model

    guard, backend, _, _ = make(enabled=False)
    rt = runtime_mod.SupporterRuntime(lambda e: None, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings(), input_guard=guard)
    rt.start()
    try:
        assert guard._active
    finally:
        rt.shutdown()
    assert not guard._active and backend.closed == 0  # never engaged: no backend was made


def test_runtime_with_a_fake_bridge_has_no_guard() -> None:
    from tests.supporter.test_runtime import Bridge, Model

    rt = runtime_mod.SupporterRuntime(lambda e: None, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings())
    assert rt.input_guard is None
