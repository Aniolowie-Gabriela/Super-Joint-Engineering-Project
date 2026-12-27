"""Poprawki z przeglądu zrzutów „testem Zbyszka” (offscreen, bez pytest-qt)."""

from __future__ import annotations

import os
import sys

import pytest

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

if QApplication.instance() is None:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from eu4_supporter.contracts import StatusChanged  # noqa: E402
from eu4_supporter.ui import geometry, texts, theme  # noqa: E402
from eu4_supporter.ui.line import LineMessage  # noqa: E402
from eu4_supporter.ui.main_window import MainWindow  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION  # noqa: E402
from eu4_supporter.ui.suggestions import SuggestionsView  # noqa: E402


class Control:
    def __getattr__(self, name):
        if name in ("ask", "stop", "new_conversation", "save_api_key", "retry_connection", "approve", "decline",
                    "undo_memory", "forget", "remember", "shutdown"):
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
    win.line.set("confirm", LineMessage("Klucz zapisany ·", link=texts.UNDO))
    settle(win)
    label, link = win.ribbon.line.label, win.ribbon.line.link
    assert link.isVisible()
    assert link.text() == texts.UNDO
    assert label.maximumWidth() < win.layout.width // 2 + 120   # nie rozpycha się na całą linię
    win.line.set("confirm", LineMessage("Klucz zapisany"))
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
