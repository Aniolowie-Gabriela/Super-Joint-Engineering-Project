"""Poprawki z przeglądu technicznego UI: start rdzenia, ui.json wspólny z rdzeniem, okno gry,
klucz w polu pytania, DPI, Alt+F4 (offscreen, bez pytest-qt)."""

from __future__ import annotations

import json
import os
import sys

import pytest

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

if QApplication.instance() is None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from eu4_supporter.contracts import StatusChanged  # noqa: E402
from eu4_supporter.game import input_guard  # noqa: E402
from eu4_supporter.ui import geometry, texts, theme, win32  # noqa: E402
from eu4_supporter.ui.keys import key_in_question  # noqa: E402
from eu4_supporter.ui.main_window import MainWindow  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION  # noqa: E402
from eu4_supporter.ui.settings import MOUSE_LOCK_KEY, UiSettings  # noqa: E402

ANTHROPIC = "sk-ant-api03-" + "Ab1_" * 20
OPENAI = "sk-proj-" + "Zx9" * 12
GEMINI = "AIza" + "Qw8_" * 9
READY = StatusChanged("ready", "Gotowy.")


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        if name in ("ask", "stop", "new_conversation", "set_auto_events", "save_api_key", "retry_connection",
                    "shutdown"):
            return lambda *args: self.calls.append((name, *args))
        raise AttributeError(name)

    def names(self) -> list[str]:
        return [c[0] for c in self.calls]


def make_window(control) -> MainWindow:
    w = MainWindow(control, tray=False, track_game=False)
    w.game_client = (0, 0, 1920, 1080)
    w.start()
    return w


def dispose(w: MainWindow) -> None:
    w.shutdown()
    for window in w.windows().values():
        window.deleteLater()
    w.deleteLater()
    QCoreApplication.processEvents()


@pytest.fixture
def control():
    return Recorder()


@pytest.fixture
def win(qapp, control):
    w = make_window(control)
    w.handle_event(READY)
    yield w
    dispose(w)


# --------------------------------------------------------------------------- ui.json = ten sam plik co rdzeń

def test_mouse_lock_written_under_the_key_the_core_reads(tmp_path):
    path = tmp_path / "ui.json"
    assert MOUSE_LOCK_KEY == input_guard.SETTING_KEY
    assert UiSettings(lock_mouse=False).save(path)
    assert input_guard.mouse_lock_setting(path) is False      # rdzeń widzi wyłączenie
    assert UiSettings(lock_mouse=True).save(path)
    assert input_guard.mouse_lock_setting(path) is True


def test_ui_settings_reads_legacy_key_and_keeps_other_keys(tmp_path):
    path = tmp_path / "ui.json"
    path.write_text(json.dumps({"lock_mouse": False, "inne": 7}), encoding="utf-8")
    settings = UiSettings.load(path)
    assert settings.lock_mouse is False                       # stary zapis pierwszej wersji UI
    assert settings.save(path)
    assert json.loads(path.read_text(encoding="utf-8")) == {"inne": 7, "mouse_lock": False}


def test_lock_mouse_checkbox_reaches_core_setting(win):
    win.scroll.settings_view.lock_mouse.setChecked(False)
    assert input_guard.mouse_lock_setting() is False


# --------------------------------------------------------------------------- okno gry

def test_browser_tab_titled_like_the_game_is_not_the_game():
    browser = (11, "chrome.exe", "Europa Universalis IV Wiki - Google Chrome", 1800)
    game = (22, "eu4.exe", "Europa Universalis IV", 1920)
    assert win32.pick_game_window([browser, game]) == 22      # przeglądarka wyżej w kolejności Z
    assert win32.pick_game_window([browser]) is None


def test_game_window_prefers_real_client_and_title_only_when_process_unknown():
    splash = (5, "eu4.exe", "", 0)
    game = (6, "eu4.exe", "Europa Universalis IV", 1920)
    assert win32.pick_game_window([splash, game]) == 6
    assert win32.pick_game_window([splash]) == 5
    assert win32.pick_game_window([(7, "", "Europa Universalis IV", 1920)]) == 7


# --------------------------------------------------------------------------- DPI

def test_game_margins_follow_windows_scaling():
    # 1920×1080 przy 150 %: klient gry to 1280×720 logicznie, panele gry też 1,5× mniejsze logicznie
    lay = geometry.compute((0, 0, 1280, 720), (0, 0, 1280, 690), game_scale=1 / 1.5)
    assert lay.bar.right == 1280 - round(geometry.RIGHT_MARGIN / 1.5)
    assert lay.bar.bottom == 720 - round(geometry.BOTTOM_MARGIN / 1.5)
    assert lay.width == geometry.WIDTH
    # 100 %: bez zmian
    assert geometry.compute((0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0) == \
        geometry.compute((0, 0, 1920, 1080), (0, 0, 1920, 1040))


# --------------------------------------------------------------------------- klucz w polu pytania

@pytest.mark.parametrize("text", [ANTHROPIC, f"  {ANTHROPIC}\n", ANTHROPIC[:30] + "\n" + ANTHROPIC[30:], OPENAI,
                                  GEMINI])
def test_key_alone_in_question_is_recognised(text):
    kind, key = key_in_question(text)
    assert kind == "key" and key == text.replace("\n", "").strip()


@pytest.mark.parametrize("text", [f"Czemu {ANTHROPIC} nie działa?", f"mój klucz: {OPENAI}"])
def test_key_inside_sentence_is_caught(text):
    assert key_in_question(text) == ("contains", "")


@pytest.mark.parametrize("text", ["Co teraz?", "What should I do next in this campaign as Poland?",
                                  "Ustaw rywali", "Whatshouldidonextinthiscampaign", "sk- co to jest?"])
def test_normal_questions_pass(text):
    assert key_in_question(text) == ("none", "")


def test_key_pasted_into_question_is_saved_not_sent(win, control):
    win.open_scroll(CONVERSATION)
    win._on_field_submitted(ANTHROPIC[:30] + "\n" + ANTHROPIC[30:])
    assert ("save_api_key", ANTHROPIC) in control.calls
    assert "ask" not in control.names()
    assert win.scroll.cards == []                              # klucz nie trafił do karty rozmowy
    assert win.scroll.field.toPlainText() == ""
    assert win.scroll.hint.text() == texts.MAIN_KEY_SAVED_MSG


def test_question_with_key_inside_is_not_sent(win, control):
    win.open_scroll(CONVERSATION)
    win._on_field_submitted(f"Czemu {ANTHROPIC} nie działa?")
    assert "ask" not in control.names() and "save_api_key" not in control.names()
    assert win.scroll.cards == []
    assert win.scroll.field.toPlainText() == ""
    assert win.scroll.hint.text() == texts.KEY_IN_QUESTION


def test_plain_question_still_sent(win, control):
    win._on_field_submitted("What should I do next in this campaign as Poland?")
    assert ("ask", "What should I do next in this campaign as Poland?") in control.calls


# --------------------------------------------------------------------------- rdzeń wczytywany w tle

def test_actions_during_loading_reach_core_on_attach(qapp):
    w = make_window(None)
    try:
        w.set_auto_events(True)                                # przełącznik ruszony przed rdzeniem
        w._handle_key(ANTHROPIC, "paste", "settings")          # klucz wklejony przed rdzeniem
        assert w.submit("Pytanie")
        runtime = Recorder()
        w.attach_control(runtime, auto_events=False)           # zapamiętane w rdzeniu: False
        assert runtime.calls == [("save_api_key", ANTHROPIC), ("set_auto_events", True), ("ask", "Pytanie")]
        assert w.ribbon.toggle.isChecked()                     # wybór gracza nie został nadpisany
        assert w._pending_key is None
    finally:
        dispose(w)


def test_shutdown_while_core_starting_closes_it_once(qapp):
    w = make_window(None)
    runtime = Recorder()
    w.loading_control = runtime
    w.shutdown()
    w.shutdown()
    assert runtime.names() == ["shutdown"]
    dispose(w)


# --------------------------------------------------------------------------- Alt+F4

class SpontaneousClose:
    def __init__(self) -> None:
        self.ignored = False

    def spontaneous(self) -> bool:
        return True

    def ignore(self) -> None:
        self.ignored = True


def test_alt_f4_on_scroll_closes_it_through_the_coordinator(win):
    win.open_scroll(CONVERSATION)
    event = SpontaneousClose()
    win.scroll.closeEvent(event)
    assert event.ignored
    assert win.scroll_open is False
    win.on_ask_clicked()                                       # przycisk znowu otwiera zwój
    assert win.scroll_open is True


def test_app_initiated_close_is_not_blocked(win):
    event = QCloseEvent()                                      # nie-spontaniczne (np. wyjście z aplikacji)
    win.ribbon.closeEvent(event)
    assert event.isAccepted()
