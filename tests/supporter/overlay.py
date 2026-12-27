"""Nakładka do testów: prawdziwe okna offscreen, rdzeń, który tylko zapisuje wywołania, mikrofon i głośnik bez sprzętu."""

from __future__ import annotations

import os
import sys

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

if QApplication.instance() is None:   # testy bez okien na ekranie
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from eu4_supporter.contracts import (  # noqa: E402
    ProposalShown, Spoken, StatusChanged, TurnFinished, TurnStarted,
)
from eu4_supporter.ui import theme  # noqa: E402
from eu4_supporter.ui.main_window import MainWindow  # noqa: E402
from eu4_supporter.ui.speech import Speaker  # noqa: E402
from eu4_supporter.ui.voice import VoiceInput  # noqa: E402

READY = StatusChanged("ready", "Gotowy.")
ORDERS = ("ask", "stop", "new_conversation", "save_api_key", "retry_connection", "approve", "decline", "undo_memory",
          "forget", "remember", "shutdown")


class Core:
    """``AgentControl``, który tylko zapisuje wywołania."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        if name in ORDERS:
            return lambda *args: self.calls.append((name, *args))
        raise AttributeError(name)

    def sent(self) -> list[tuple]:
        return [c for c in self.calls if c[0] in ("ask", "approve", "decline")]


class Microphone(VoiceInput):
    """Nagranie bez sterownika dźwięku: usłyszany tekst podaje ``hear``."""

    def __init__(self) -> None:
        super().__init__(key=lambda: "sk-atrapa")
        self.start = self.stop = self.cancel = lambda: None


class Loudspeaker(Speaker):
    def __init__(self) -> None:
        super().__init__(key=lambda: "sk-atrapa")
        self.said: list[str] = []

    def prepare(self) -> None:
        pass

    def _connect(self) -> None:
        self.said.append(self._text)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


@pytest.fixture
def make(qapp):
    made = []

    def build(status: StatusChanged | None = READY, *, voice: bool = True) -> MainWindow:
        w = MainWindow(Core(), tray=False, track_game=False, voice=Microphone() if voice else None,
                       speaker=Loudspeaker() if voice else None)
        w.animations = False
        w.game_client = (0, 0, 1920, 1080)
        w.start()
        if status is not None:
            w.handle_event(status)
        made.append(w)
        return w

    yield build
    for w in made:
        w.shutdown()
        for window in w.windows().values():
            window.deleteLater()
        w.deleteLater()
    QCoreApplication.processEvents()


def settle(w: MainWindow, ms: int = 0) -> None:
    if ms:
        QTest.qWait(ms)
    for _ in range(4):
        QCoreApplication.processEvents()
        w.scroll._emit_height()


def started(w: MainWindow, turn_id: int = 1, text: str = "Co wybrać?") -> None:
    w.submit(text)
    w.handle_event(TurnStarted(turn_id, text))


def answered(w: MainWindow, turn_id: int = 1, text: str = "Co wybrać?", *, answer: str = "**Bierz doradcę.**\n\nBo tak.",
             said: str = "Bierz doradcę, bo tak.", lines: tuple[str, ...] = (), plain_yes: bool = True) -> None:
    """Cała tura; z ``lines`` kończy się kartą zgody."""
    started(w, turn_id, text)
    w.handle_event(Spoken(turn_id, said))
    if lines:
        w.handle_event(ProposalShown(turn_id, lines, plain_yes))
    w.handle_event(TurnFinished(turn_id, answer))
    if w.speaker is not None:
        w.speaker.stop()     # test nie czeka na koniec mówienia
        w.hush()
    settle(w)


def hear(w: MainWindow, text: str) -> None:
    """Gracz klika mikrofon, mówi i kończy."""
    w.talk()
    finish_talking(w, text)


def finish_talking(w: MainWindow, text: str) -> None:
    w.talk()
    w.voice.heard.emit(text)


def line_text(w: MainWindow) -> str:
    message = w.line.current()
    return message.text + message.suffix if message else ""


def mouse(widget, kind: QEvent.Type, at: QPoint, pressed: bool = True) -> None:
    event = QMouseEvent(kind, QPointF(widget.mapFromGlobal(at)), QPointF(at), Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton if pressed else Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)
