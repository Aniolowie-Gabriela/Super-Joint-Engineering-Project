"""Pasek nie może zniknąć pod grą: kolejność okien na atrapie pulpitu Windows (offscreen, bez prawdziwych okien)."""

from __future__ import annotations

import os
import sys

import pytest

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

if QApplication.instance() is None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
if sys.platform != "win32":
    pytest.skip("tylko Windows (ctypes)", allow_module_level=True)
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from tests.supporter.fake_desktop import (  # noqa: E402
    EU4, NOTOPMOST, OTHER, TOPMOST, Desktop, FakeKernel32, FakeUser32, Win, attach_qt,
)

from eu4_supporter.contracts import StatusChanged  # noqa: E402
from eu4_supporter.ui import theme, widgets, win32  # noqa: E402
from eu4_supporter.ui.main_window import MainWindow  # noqa: E402

FIRST, SECOND = (0, 0, 1920, 1080), (1920, 0, 3840, 1200)
GAME, BROWSER, DISCORD = 1001, 1002, 1003


class Core:
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *args: None


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


# Dokumentacja nie rozstrzyga, czy pokazanie okna i powtórzony HWND_TOPMOST zmieniają kolejność: sprawdzamy oba światy.
@pytest.fixture(params=[True, False], ids=["windows-podnosi", "windows-nie-podnosi"])
def desk(qapp, monkeypatch, request):
    d = Desktop(show_raises=request.param, topmost_again_raises=request.param)
    monkeypatch.setattr(win32, "native", lambda: True)
    monkeypatch.setattr(win32, "_user32", FakeUser32(d))
    monkeypatch.setattr(win32, "_kernel32", FakeKernel32(d))
    attach_qt(monkeypatch, d, widgets.OverlayWindow)
    d.add(Win(BROWSER, OTHER, FIRST))
    d.add(Win(DISCORD, OTHER, SECOND))
    d.activate(BROWSER)
    return d


def open_game(d: Desktop) -> None:
    d.add(Win(GAME, EU4, FIRST, title="Europa Universalis IV"))
    d.activate(GAME)


@pytest.fixture
def make(desk):
    made = []

    def start(game: bool = True) -> MainWindow:
        if game:
            open_game(desk)
        w = MainWindow(Core(), tray=False, track_game=True)
        w.window_timer.stop()          # czas idzie tylko przez _poll_game_window()
        made.append(w)
        w.start()
        w.handle_event(StatusChanged("ready", "Gotowy."))
        w._poll_game_window()
        desk.calls.clear()
        return w

    yield start
    for w in made:
        w.shutdown()
        for window in w.windows().values():
            window.deleteLater()
        w.deleteLater()
    QCoreApplication.processEvents()


def hwnd(window) -> int:
    return int(window.winId())


def over_the_game(d: Desktop, *windows) -> bool:
    return all(w.isVisible() and GAME not in d.covered_by(hwnd(w)) for w in windows)


# --------------------------------------------------------------------------- pod grą

def test_unknown_game_size_never_drops_the_bar_under_the_game(desk, make):
    w = make()
    w.open_scroll(focus=True)
    desk.calls.clear()
    desk.get(GAME).rect = (0, 0, 0, 0)          # wczytywanie albo zmiana trybu
    w._poll_game_window()
    assert desk.foreground == hwnd(w.scroll)    # pole do pisania nie traci fokusu
    desk.get(GAME).rect = FIRST
    desk.activate(GAME)                         # klik w grę, zanim znowu sprawdzimy
    assert over_the_game(desk, w.ribbon, w.scroll)
    assert not [c for c in desk.calls if c[0] in ("show", "hide")]   # nic nie mignęło


def test_minimised_game_comes_back_with_the_bar_over_it(desk, make):
    w = make()
    place = w.ribbon.geometry()
    desk.minimize(GAME, BROWSER)
    w._poll_game_window()
    assert not w.ribbon.isVisible()
    desk.activate(GAME)
    w._poll_game_window()
    assert over_the_game(desk, w.ribbon) and w.ribbon.geometry() == place


def test_game_window_created_again_does_not_move_or_cover_the_bar(desk, make):
    w = make()
    place = w.ribbon.geometry()
    desk.destroy(GAME)
    w._poll_game_window()                       # proces działa, okna chwilowo nie ma
    assert w.ribbon.isVisible() and w.ribbon.geometry() == place
    open_game(desk)
    assert over_the_game(desk, w.ribbon)


def test_game_that_makes_itself_topmost_is_covered_again(desk, make):
    w = make()
    desk.order(GAME, TOPMOST)                   # SDL przy fullScreen=yes robi to po każdym powrocie fokusu
    assert not over_the_game(desk, w.ribbon)
    w._poll_game_window()
    assert over_the_game(desk, w.ribbon) and desk.foreground == GAME


def test_lost_topmost_is_restored(desk, make):
    w = make()
    desk.order(hwnd(w.ribbon), NOTOPMOST)       # inny program albo sam Windows
    desk.activate(GAME)
    assert not over_the_game(desk, w.ribbon)
    w._poll_game_window()
    assert over_the_game(desk, w.ribbon) and desk.foreground == GAME


def test_right_order_is_left_alone(desk, make):
    w = make()
    desk.add(Win(1005, OTHER, (1300, 880, 1900, 1070), topmost=True))   # powiadomienie Windows nad paskiem
    desk.calls.clear()
    for _ in range(10):
        w._poll_game_window()
    assert desk.calls == []                     # nie walczymy z powiadomieniami, menu ani podpowiedziami


def test_window_opened_later_is_over_the_game_at_once(desk, make):
    w = make(game=False)
    w.open_scroll()                             # rozmowa pokazana bez gry: zwykłe okno
    w.close_scroll()
    open_game(desk)
    w._poll_game_window()
    w.open_scroll()
    assert over_the_game(desk, w.ribbon, w.scroll)


def test_new_game_window_replaces_the_hidden_startup_one(desk, make):
    w = make(game=False)
    desk.add(Win(1010, EU4, (600, 300, 1200, 700)))
    desk.activate(1010)
    w._poll_game_window()
    desk.get(1010).visible = False              # schowane, ale uchwyt dalej ważny
    open_game(desk)
    w._poll_game_window()
    assert w.game_hwnd == GAME and over_the_game(desk, w.ribbon)


# --------------------------------------------------------------------------- „zniknął”, a gra dalej widoczna

def test_click_on_second_monitor_keeps_the_bar_over_the_game(desk, make):
    w = make()
    desk.activate(DISCORD)
    w._poll_game_window()
    assert over_the_game(desk, w.ribbon) and not w.foreground_ok   # skróty oddane, pasek zostaje


def test_program_over_the_game_hides_the_bar_until_the_game_is_back(desk, make):
    w = make()
    desk.activate(BROWSER)
    w._poll_game_window()
    assert not w.ribbon.isVisible()
    desk.activate(DISCORD)                      # drugi monitor: grę dalej zasłania przeglądarka
    w._poll_game_window()
    assert not w.ribbon.isVisible()
    desk.activate(GAME)
    w._poll_game_window()
    assert over_the_game(desk, w.ribbon)


def test_moment_without_active_window_changes_nothing(desk, make, monkeypatch):
    w = make()
    stopped = []
    monkeypatch.setattr(w, "voice_cancel", lambda: stopped.append(1))
    desk.foreground = 0
    w._poll_game_window()
    assert w.ribbon.isVisible() and not stopped


# --------------------------------------------------------------------------- bez gry

def test_without_the_game_the_bar_is_an_ordinary_window_and_tray_brings_it_up(desk, make):
    w = make(game=False)
    assert not desk.get(hwnd(w.ribbon)).topmost
    desk.activate(BROWSER)
    assert BROWSER in desk.covered_by(hwnd(w.ribbon))
    w.show_overlay()                            # ikona w zasobniku albo drugie uruchomienie
    assert not desk.covered_by(hwnd(w.ribbon)) and not desk.get(hwnd(w.ribbon)).topmost
    assert desk.foreground == BROWSER


def test_after_leaving_the_game_the_bar_stops_covering_other_programs(desk, make):
    w = make()
    desk.destroy(GAME)
    desk.exe.pop(EU4)
    desk.activate(BROWSER)
    w._poll_game_window()
    desk.activate(BROWSER)
    assert BROWSER in desk.covered_by(hwnd(w.ribbon))


def test_tray_brings_the_game_and_the_bar_back_from_under_a_browser(desk, make):
    w = make()
    desk.activate(BROWSER)
    w._poll_game_window()
    assert not w.ribbon.isVisible()
    w.show_overlay()                            # „Pokaż Supportera”
    w._poll_game_window()
    assert desk.foreground == GAME and over_the_game(desk, w.ribbon)
