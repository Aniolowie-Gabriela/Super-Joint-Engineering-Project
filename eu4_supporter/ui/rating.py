"""Wersja dla testera: punkty i notatka pod odpowiedzią. Zapisują się same i nie idą do modelu."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from eu4_supporter.ui import texts
from eu4_supporter.ui.widgets import label, link_button, outline_button, set_prop

SAVE_AFTER_MS = 500


class NoteBox(QWidget):
    """Pole notatki: pisane albo podyktowane, zapisywane samo."""

    changed = Signal(str)
    dictate_requested = Signal(object)

    def __init__(self, placeholder: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.field = QPlainTextEdit(self)
        self.field.setObjectName("noteField")
        self.field.setPlaceholderText(placeholder)
        self.field.setAccessibleName(placeholder)
        self.field.setTabChangesFocus(True)
        self.field.setFixedHeight(64)
        lay.addWidget(self.field)
        row = QHBoxLayout()
        self.record_button = link_button(texts.NOTE_RECORD, parent=self)
        self.record_button.setStyleSheet("padding-left: 0;")
        self.record_button.clicked.connect(lambda: self.dictate_requested.emit(self))
        row.addWidget(self.record_button)
        row.addStretch(1)
        self.saved = label("", "muted", parent=self)
        row.addWidget(self.saved)
        lay.addLayout(row)
        self._last = ""
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SAVE_AFTER_MS)
        self._timer.timeout.connect(self.save)
        self.field.textChanged.connect(self._typed)

    def _typed(self) -> None:
        self.saved.setText("")
        self._timer.start()

    def save(self) -> None:
        self._timer.stop()
        text = self.field.toPlainText().strip()
        if text != self._last:
            self._last = text
            self.changed.emit(text)

    def show_saved(self, ok: bool) -> None:
        self.saved.setText(texts.NOTE_SAVED if ok else texts.NOTE_NOT_SAVED)

    def add(self, text: str) -> None:
        """Podyktowany kawałek dopisujemy, żeby drugi nie skasował pierwszego."""
        old = self.field.toPlainText().rstrip()
        self.field.setPlainText(f"{old} {text}" if old else text)
        self.save()


class RateRow(QWidget):
    rated = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 6, 0, 0)
        lay.setSpacing(6)
        self.title = label(texts.RATE_TITLE, wrap=True, parent=self)
        lay.addWidget(self.title)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.buttons = []
        for score in range(1, 6):
            b = outline_button(str(score), self)
            b.setFixedSize(40, 32)
            b.setAccessibleName(texts.RATE_ONE.format(score=score))
            b.clicked.connect(lambda _=False, s=score: self.rated.emit(s))
            self.buttons.append(b)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.note = NoteBox(texts.NOTE_PLACEHOLDER, self)
        lay.addWidget(self.note)

    def show_score(self, score: int, ok: bool = True) -> None:
        self.title.setText(texts.RATED.format(score=score) if ok else texts.NOTE_NOT_SAVED)
        for n, b in enumerate(self.buttons, 1):
            set_prop(b, "chosen", ok and n == score)
