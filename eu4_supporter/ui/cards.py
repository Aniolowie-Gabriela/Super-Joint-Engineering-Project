"""Karta naprawy (stany 2 i 13) i karta klucza (stan 1)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QVBoxLayout

from eu4_supporter.ui import texts, theme
from eu4_supporter.ui.keys import clean_key
from eu4_supporter.ui.widgets import KeyField, OverlayWindow, gold_button, label, link_button, outline_button, set_prop


class FixCard(OverlayWindow):
    """Jedna linijka + jeden przycisk + „Schowaj”. Nie zabiera fokusu."""

    action_clicked = Signal(str)      # kod stanu, dla którego kliknięto przycisk
    hide_clicked = Signal(str)

    def __init__(self) -> None:
        super().__init__(accept_focus=False)
        self.setWindowTitle(texts.APP_NAME)
        self.code = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 6, 6, 10)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(4)
        self.text = label("", wrap=True, parent=self)
        self.text.setFont(theme.font(14))
        self.text.setContentsMargins(0, 6, 0, 0)
        top.addWidget(self.text, 1, Qt.AlignmentFlag.AlignTop)
        self.hide_link = link_button(texts.HIDE_CARD, parent=self)
        self.hide_link.setFixedSize(64, 28)
        self.hide_link.clicked.connect(lambda: self.hide_clicked.emit(self.code))
        top.addWidget(self.hide_link, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(top)
        row = QHBoxLayout()
        row.addStretch(1)
        self.button = gold_button("", self)
        self.button.setFixedHeight(32)
        self.button.setMinimumWidth(150)
        self.button.clicked.connect(lambda: self.action_clicked.emit(self.code))
        row.addWidget(self.button)
        row.addSpacing(8)
        lay.addLayout(row)
        self._message = ""
        self._busy_timer = QTimer(self)
        self._busy_timer.setSingleShot(True)
        self._busy_timer.timeout.connect(self._end_busy)

    def show_problem(self, code: str, message: str, button: str, stripe: str) -> None:
        self.code = code
        self._message = message
        self.stripe = stripe
        if not self._busy_timer.isActive():
            self.text.setText(message)
        self.button.setText(button)
        self.button.setVisible(bool(button))
        self.update()

    def set_busy(self, text: str, ms: int = 600) -> None:
        self.text.setText(text)
        self.button.setEnabled(False)
        self._busy_timer.start(ms)

    def _end_busy(self) -> None:
        self.text.setText(self._message)
        self.button.setEnabled(True)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide_clicked.emit(self.code)
            return
        super().keyPressEvent(event)


class KeyCard(OverlayWindow):
    """Pierwsze uruchomienie: zdobyć klucz i wkleić go bez klikania (docs/ux-spec.md, stan 1)."""

    open_page_clicked = Signal()
    key_entered = Signal(str, str)     # (klucz po clean_key, źródło: paste/typed/clipboard/auto)
    later_clicked = Signal()

    def __init__(self) -> None:
        super().__init__(accept_focus=True)
        self.setWindowTitle(texts.APP_NAME)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 10, 8, 8)
        lay.setSpacing(6)
        title = label(texts.KEY_TITLE, "keyTitle", wrap=True, parent=self)
        lay.addWidget(title)
        lay.addWidget(label(texts.KEY_LINE, wrap=True, parent=self))
        self.open_page = gold_button(texts.KEY_OPEN_PAGE, self)
        self.open_page.setFixedHeight(40)
        self.open_page.clicked.connect(self.open_page_clicked)
        lay.addWidget(self.open_page)
        self.field = KeyField(self)
        self.field.setPlaceholderText(texts.KEY_PLACEHOLDER)
        self.field.setFixedHeight(36)
        self.field.key_entered.connect(self.key_entered)
        self.field.escaped.connect(self.later_clicked)
        lay.addWidget(self.field)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.paste = outline_button(texts.PASTE, self)
        self.paste.setFixedSize(160, 32)
        self.paste.clicked.connect(self._paste)
        row.addWidget(self.paste)
        row.addStretch(1)
        self.later = link_button(texts.LATER, parent=self)
        self.later.setMinimumWidth(64)
        self.later.clicked.connect(self.later_clicked)
        row.addWidget(self.later)
        lay.addLayout(row)
        self.status = label("", "hint", wrap=True, parent=self)
        self.status.hide()
        lay.addWidget(self.status)
        self._watching = False

    # ------------------------------------------------------------------ schowek

    def start_watching(self) -> None:
        """Przy pokazaniu: raz sprawdź schowek, potem słuchaj zmian (tylko gdy karta widoczna)."""
        if not self._watching:
            QApplication.clipboard().dataChanged.connect(self._clipboard_changed)
            self._watching = True
        self._clipboard_changed()

    def stop_watching(self) -> None:
        if self._watching:
            try:
                QApplication.clipboard().dataChanged.disconnect(self._clipboard_changed)
            except (RuntimeError, TypeError):
                pass
            self._watching = False

    def _clipboard_changed(self) -> None:
        key = clean_key(QApplication.clipboard().text())
        if key.startswith("sk-ant-"):
            self.key_entered.emit(key, "auto")

    def _paste(self) -> None:
        self.key_entered.emit(clean_key(QApplication.clipboard().text()), "clipboard")

    # ------------------------------------------------------------------ komunikaty

    def show_status(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        set_prop(self.status, "warn", error)
        self.status.setVisible(bool(text))
        self.adjustSize()

    def hideEvent(self, event) -> None:  # noqa: N802
        self.stop_watching()
        super().hideEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.later_clicked.emit()
            return
        super().keyPressEvent(event)
