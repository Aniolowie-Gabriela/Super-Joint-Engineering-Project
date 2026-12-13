"""Wstęga: linia zmian (32 px) nad paskiem głównym (52 px) — docs/ux-spec.md, p. 2."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from eu4_supporter.ui import geometry, texts, theme
from eu4_supporter.ui.line import LineMessage
from eu4_supporter.ui.widgets import (
    AskButton, Divider, ElidedLabel, EventsToggle, OverlayWindow, Seal, link_button,
)

_NO_LIMIT = 16777215   # QWIDGETSIZE_MAX


class LineRow(QWidget):
    """Linia zmian: tekst (klik), opcjonalny link i przycisk „Zatrzymaj”."""

    text_clicked = Signal()
    link_clicked = Signal()
    stop_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(geometry.LINE_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 6, 0)   # „Zatrzymaj” równo z prawą krawędzią przełącznika
        lay.setSpacing(2)
        self.label = ElidedLabel(self)
        self.label.setFont(theme.font(14))
        self.label.clicked.connect(self.text_clicked)
        lay.addWidget(self.label, 1)
        self.link = link_button("", parent=self)
        self.link.setMinimumWidth(64)
        self.link.setFixedHeight(geometry.LINE_H)
        self.link.clicked.connect(self.link_clicked)
        self.link.hide()
        lay.addWidget(self.link)
        self.stop = QPushButton(texts.STOP, self)
        self.stop.setObjectName("stop")
        self.stop.setToolTip(texts.STOP_TIP)
        self.stop.setFixedSize(96, 28)
        self.stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stop.clicked.connect(self.stop_clicked)
        self.stop.hide()
        lay.addWidget(self.stop)
        self._flash = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(600)
        self._anim.setStartValue(0.35)
        self._anim.setEndValue(0.0)
        self._anim.valueChanged.connect(self._on_flash)
        self.message: LineMessage | None = None

    def show_message(self, message: LineMessage | None, flash_allowed: bool = True) -> None:
        previous = self.message
        self.message = message
        if message is None:
            self.label.set_text("")
            self.label.setToolTip("")
            self.link.hide()
            return
        self.label.set_text(message.text, message.suffix)
        self.label.setToolTip(message.tooltip or message.text + message.suffix)
        # Link („Cofnij”) stoi tuż za tekstem, a nie przy prawej krawędzi za pustą dziurą po „·”.
        fm = QFontMetrics(self.label.font())
        self.label.setMaximumWidth(fm.horizontalAdvance(message.text + message.suffix) + 6
                                   if message.link else _NO_LIMIT)
        self.link.setVisible(bool(message.link))
        self.link.setText(message.link)
        if message.flash and flash_allowed and message is not previous:
            self._anim.stop()
            self._anim.start()

    def set_working(self, working: bool) -> None:
        self.stop.setVisible(working)

    def _on_flash(self, value) -> None:
        self._flash = float(value)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._flash > 0:
            p = QPainter(self)
            c = QColor(theme.FLASH)
            c.setAlphaF(self._flash)
            p.fillRect(QRectF(self.rect()).adjusted(1, 1, -1, 0), c)


class Ribbon(OverlayWindow):
    """Okno wstęgi. Linia zmian może się zwinąć; dół okna zostaje w miejscu."""

    ask_clicked = Signal()
    seal_clicked = Signal()
    toggle_clicked = Signal(bool)
    hovered = Signal()

    def __init__(self) -> None:
        super().__init__(accept_focus=False)
        self.setWindowTitle(texts.APP_NAME)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.line = LineRow(self)
        lay.addWidget(self.line)
        self.divider = Divider(self)
        lay.addWidget(self.divider)
        bar = QWidget(self)
        bar.setFixedHeight(geometry.BAR_H - 1)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(5, 5, 6, 5)
        bl.setSpacing(4)
        self.seal = Seal(bar)
        self.seal.setToolTip(texts.SEAL_TIP)
        self.seal.setAccessibleName(texts.SEAL_TIP)
        self.seal.clicked.connect(self.seal_clicked)
        bl.addWidget(self.seal)
        self.ask = AskButton(texts.ASK, texts.ASK_HINT, bar)
        self.ask.setFixedHeight(40)
        self.ask.setMinimumWidth(160)
        self.ask.clicked.connect(self.ask_clicked)
        bl.addWidget(self.ask, 1)
        self.toggle = EventsToggle(texts.EVENTS_LABEL, texts.EVENTS_YOU, texts.EVENTS_SUPPORTER, bar)
        self.toggle.setFixedSize(122, 40)
        self.toggle.clicked.connect(lambda: self.toggle_clicked.emit(self.toggle.isChecked()))
        bl.addWidget(self.toggle)
        lay.addWidget(bar)
        self.line_visible = True

    def set_line_visible(self, visible: bool) -> None:
        self.line_visible = visible
        self.line.setVisible(visible)
        self.divider.setVisible(visible)

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        self.hovered.emit()

