"""Poprawki z przeglądu zrzutów „testem Zbyszka” (offscreen, bez pytest-qt)."""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime

import pytest

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

if QApplication.instance() is None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from eu4_supporter.contracts import EventDecisionFailed, JournalEntry, StatusChanged  # noqa: E402
from eu4_supporter.ui import geometry, texts, theme  # noqa: E402
from eu4_supporter.ui.main_window import MainWindow  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION  # noqa: E402
from eu4_supporter.ui.suggestions import SuggestionsView  # noqa: E402
from eu4_supporter.ui.views import JournalItem  # noqa: E402


class Control:
    def __getattr__(self, name):
        if name in ("ask", "stop", "new_conversation", "set_auto_events", "save_api_key", "retry_connection",
                    "shutdown"):
            return lambda *a: None
        raise AttributeError(name)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    w = MainWindow(Control(), tray=False, track_game=False)
    w.animations = False
    w.game_client = (0, 0, 1920, 1080)
    w.start()
    w.handle_event(StatusChanged("ready", "Gotowy."))
    yield w
    w.shutdown()
    for window in w.windows().values():
        window.deleteLater()
    w.deleteLater()
    QCoreApplication.processEvents()


def settle(w: MainWindow) -> None:
    for _ in range(4):
        QCoreApplication.processEvents()
        w.scroll._emit_height()
        w._place()


def test_recent_line_has_no_prefix_and_keeps_time(win):
    win._journal(JournalItem(JournalEntry(at=datetime.now(), who="supporter",
                                          text_pl="Otworzyłem prowincję Kraków", game_date="1444.11.11")))
    win.last_entry_at = time.monotonic() - 125
    win._refresh_recent()
    msg = win.line.get("recent")
    assert msg.text == "Otworzyłem prowincję Kraków"
    assert msg.suffix == " · 2 min temu ›"


def test_failed_event_keeps_the_instruction_visible(win):
    win.handle_event(EventDecisionFailed("Sejm walny", "Nie udało się wybrać opcji. Zdecyduj sam w grze."))
    msg = win.line.get("events")
    assert msg.text == "Nie udało się wybrać opcji. Zdecyduj sam w grze."   # tytuł zjadał „Zdecyduj sam”
    assert "Sejm walny" in msg.tooltip
    win.handle_event(EventDecisionFailed("Bunt", "Zdecyduj sam."))
    assert win.line.get("events").text == "Bunt: Zdecyduj sam."            # krótki: z tytułem


def test_fix_card_sits_on_the_ribbon_when_line_is_hidden(win):
    win.handle_event(StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."))
    settle(win)
    assert win.fix.isVisible()
    assert not win.ribbon.line_visible
    assert win.fix.geometry().bottom() + 1 == win.ribbon.geometry().top() - geometry.SCROLL_GAP


def test_scrollbar_only_when_content_overflows(win):
    win.open_scroll(CONVERSATION)
    settle(win)
    assert win.scroll.conversation.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    for i in range(5):
        win.submit(f"Pytanie numer {i + 1} o coś dłuższego, żeby zwój musiał urosnąć")
    settle(win)
    assert win.scroll.desired_height() > win.layout.scroll_max
    assert win.scroll.conversation.verticalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded


def test_line_link_sits_right_after_text(win):
    win.set_auto_events(True)
    settle(win)
    label, link = win.ribbon.line.label, win.ribbon.line.link
    assert link.isVisible()
    assert link.text() == texts.UNDO
    assert label.maximumWidth() < win.layout.width // 2 + 120   # nie rozpycha się na całą linię
    win.set_auto_events(False, undo=False)
    settle(win)
    assert not link.isVisible()
    assert label.maximumWidth() > 10_000


def test_buttons_full_link_fits_in_turn_card(qapp):
    fm = QFontMetrics(theme.font(13))
    # karta tury: 340 − 16 (marginesy zwoju) − 6 (margines tur) − 8 (pasek przewijania) = 310, link ma padding 12
    assert fm.horizontalAdvance(texts.BUTTONS_FULL) + 12 <= 310


def test_google_fallback_separates_chips(qapp):
    view = SuggestionsView(use_webengine=False)
    view.set_html(['<div><a href="https://www.google.com/search?q=a">eu4 guide 1.37</a>'
                   '<a href="https://www.google.com/search?q=b">eu4 union</a></div>'])
    browser = view.layout().itemAt(0).widget()
    assert "1.37eu4" not in browser.toPlainText()
    assert "eu4 guide 1.37" in browser.toPlainText() and "eu4 union" in browser.toPlainText()
