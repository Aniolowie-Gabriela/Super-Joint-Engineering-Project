"""Wspólne klocki UI: okno nakładki, pieczęć, przyciski, przełącznik, pola tekstowe."""

from __future__ import annotations

import logging
from urllib.parse import urlparse

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QCursor, QDesktopServices, QFont, QFontMetrics, QKeySequence, QPainter, QPainterPath, QPen,
    QTextBlockFormat, QTextCharFormat, QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QLabel, QLayout, QLineEdit, QPlainTextEdit, QPushButton, QSizePolicy,
    QStyle, QStyleOptionButton, QStylePainter, QTextBrowser, QTextEdit, QWidget, QWidgetItem,
)

from eu4_supporter.ui import theme, win32
from eu4_supporter.ui.keys import clean_key

log = logging.getLogger("eu4_supporter.ui")


# --------------------------------------------------------------------------- okno nakładki

class OverlayWindow(QWidget):
    """Okno bez ramki, zawsze na wierzchu, bez przycisku na pasku zadań.

    ``accept_focus=False``: klik nigdy nie zabiera fokusu grze. ``accept_focus=True`` (zwój, karta
    klucza): okno aktywuje się tylko przy kliknięciu w pole tekstowe (WM_MOUSEACTIVATE).
    """

    def __init__(self, accept_focus: bool = False) -> None:
        self._accept_focus = accept_focus
        self._on_top = True
        super().__init__(None, self._flags())
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.radius = 4
        self.stripe: str | None = None   # kolor paska 3 px z lewej (karta naprawy)

    def _flags(self) -> Qt.WindowType:
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
        if self._on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if not self._accept_focus:
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        return flags

    def set_on_top(self, on_top: bool) -> None:
        if on_top == self._on_top:
            return
        self._on_top = on_top
        visible = self.isVisible()
        self.setWindowFlags(self._flags())
        if visible:
            self.show()

    close_requested = Signal()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        win32.make_tool_noactivate(int(self.winId()), noactivate=not self._accept_focus)

    def closeEvent(self, event) -> None:  # noqa: N802
        """Alt+F4 / WM_CLOSE od systemu (zdarzenie spontaniczne) nie chowa okna za plecami koordynatora —
        inaczej ``scroll_open`` zostaje True przy schowanym zwoju i „Zapytaj Supportera” nic nie pokazuje.
        Koordynator dostaje ``close_requested`` i zamyka po swojemu. Zamknięcie przez aplikację (wyjście)
        przechodzi normalnie."""
        if event.spontaneous():
            event.ignore()
            self.close_requested.emit()
            return
        super().closeEvent(event)

    def nativeEvent(self, event_type, message):  # noqa: N802
        if self._accept_focus and win32.native():
            try:
                msg, _ = win32.message_id(message)
                if msg == win32.WM_MOUSEACTIVATE:
                    target = QApplication.widgetAt(QCursor.pos())
                    if not _is_editable(target):
                        return True, win32.MA_NOACTIVATE
            except Exception:  # noqa: BLE001
                log.exception("WM_MOUSEACTIVATE")
        return super().nativeEvent(event_type, message)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)
        p.fillPath(path, theme.color(theme.BG, 0.95))
        if self.stripe:
            p.save()
            p.setClipPath(path)
            p.fillRect(QRectF(0, 0, 3, self.height()), QColor(self.stripe))
            p.restore()
        p.setPen(QPen(QColor(theme.FRAME), 1))
        p.drawPath(path)


def _is_editable(widget: QWidget | None) -> bool:
    while widget is not None:
        if isinstance(widget, (QLineEdit, QPlainTextEdit)):
            return True
        if isinstance(widget, QTextEdit) and not widget.isReadOnly():
            return True
        widget = widget.parentWidget()
    return False


# --------------------------------------------------------------------------- przyciski

def link_button(text: str, tooltip: str = "", parent: QWidget | None = None) -> QPushButton:
    """Link 13 px z polem trafienia min. 44×28."""
    b = QPushButton(text, parent)
    b.setObjectName("link")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setFlat(True)
    if tooltip:
        b.setToolTip(tooltip)
    return b


def outline_button(text: str, parent: QWidget | None = None) -> QPushButton:
    b = QPushButton(text, parent)
    b.setObjectName("outline")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setMinimumHeight(32)
    return b


def gold_button(text: str, parent: QWidget | None = None) -> QPushButton:
    b = QPushButton(text, parent)
    b.setObjectName("gold")
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    b.setMinimumHeight(36)
    return b


def set_outlined(button: QPushButton, outlined: bool) -> None:
    if button.property("outlined") != outlined:
        button.setProperty("outlined", outlined)
        button.style().unpolish(button)
        button.style().polish(button)
        button.update()


def set_prop(widget: QWidget, name: str, value: object) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


class AskButton(QPushButton):
    """Złoty „Zapytaj Supportera” z podpisem skrótu w drugiej linijce."""

    def __init__(self, text: str, hint: str, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setObjectName("gold")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._main = text
        self._hint = hint
        self.setAccessibleName(text)

    def set_hint(self, hint: str) -> None:
        self._hint = hint
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QStylePainter(self)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        p.drawControl(QStyle.ControlElement.CE_PushButton, opt)
        outlined = bool(self.property("outlined"))
        p.setPen(QColor(theme.GOLD if outlined else theme.ON_GOLD))
        main = theme.font(14, QFont.Weight.DemiBold)
        r = self.rect()
        if self._hint:
            p.setFont(main)
            p.drawText(QRect(0, 3, r.width(), 20), Qt.AlignmentFlag.AlignCenter, self._main)
            p.setFont(theme.font(12))
            c = QColor(theme.GOLD if outlined else theme.ON_GOLD)
            c.setAlphaF(0.72)
            p.setPen(c)
            p.drawText(QRect(0, 21, r.width(), 16), Qt.AlignmentFlag.AlignCenter, self._hint)
        else:
            p.setFont(main)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._main)


class EventsToggle(QAbstractButton):
    """Przełącznik „Wydarzenia: wybierasz Ty / wybiera Supporter” — wygląda jak przełącznik."""

    def __init__(self, label: str, off_text: str, on_text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._label, self._off, self._on = label, off_text, on_text
        self.setMinimumHeight(40)
        self.toggled.connect(lambda _v: self._sync_name())
        self._sync_name()

    def _sync_name(self) -> None:
        self.setAccessibleName(f"{self._label} {self.value_text()}")

    def value_text(self) -> str:
        return self._on if self.isChecked() else self._off

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, 40)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isChecked()
        hover = self.underMouse()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(theme.GOLD if (on or hover) else theme.FRAME), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 3, 3)
        # suwak 22×12 w pierwszej linijce
        track = QRectF(8, 7, 22, 12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.GOLD_PRESS if on else theme.DIVIDER))
        p.drawRoundedRect(track, 6, 6)
        knob_x = track.right() - 11 if on else track.left() + 1
        p.setBrush(QColor(theme.GOLD_HOVER if on else theme.TEXT2))
        p.drawEllipse(QRectF(knob_x, track.top() + 1, 10, 10))
        f = theme.font(13)
        p.setFont(f)
        fm = QFontMetrics(f)
        p.setPen(QColor(theme.TEXT2))
        p.drawText(QRect(36, 3, self.width() - 40, 18), Qt.AlignmentFlag.AlignVCenter, self._label)
        p.setPen(QColor(theme.GOLD if on else theme.TEXT))
        value = fm.elidedText(self.value_text(), Qt.TextElideMode.ElideRight, self.width() - 14)
        p.drawText(QRect(8, 20, self.width() - 12, 18), Qt.AlignmentFlag.AlignVCenter, value)


class Seal(QAbstractButton):
    """Pieczęć 36×36 z pierścieniem stanu i plakietką niewidzianych decyzji."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(42, 42)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ring = theme.GOLD
        self.badge = 0
        self.pulse = False
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)

    def set_state(self, ring: str, pulse: bool, animate: bool = True) -> None:
        self.ring = ring
        self.pulse = pulse
        if pulse and animate:
            self._timer.start()
        else:
            self._timer.stop()
            self._phase = 0.0
        self.update()

    def set_badge(self, count: int) -> None:
        self.badge = max(0, count)
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 60 / 1200) % 1.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        import math
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        circle = QRectF(1.5, 4.5, 33, 33)
        p.setBrush(QColor(theme.BUBBLE))
        ring = QColor(self.ring)
        if self.pulse:
            ring.setAlphaF(0.45 + 0.55 * (0.5 + 0.5 * math.cos(self._phase * 2 * math.pi)))
        p.setPen(QPen(ring, 3))
        p.drawEllipse(circle)
        p.setPen(QColor(theme.GOLD))
        p.setFont(theme.font(18, QFont.Weight.Bold, theme.SERIF))
        p.drawText(circle, Qt.AlignmentFlag.AlignCenter, "S")
        if self.badge:
            badge = QRectF(23, 0, 18, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.FLASH))
            p.drawEllipse(badge)
            p.setPen(QColor(theme.ON_GOLD))
            p.setFont(theme.font(11, QFont.Weight.Bold))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(min(self.badge, 9)) + ("+" if self.badge > 9 else ""))


# --------------------------------------------------------------------------- etykiety i tekst

class ElidedLabel(QLabel):
    """Jedna linijka ucinana „…”, z końcówką (np. „ ›”), która zawsze zostaje widoczna."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self._suffix = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def set_text(self, text: str, suffix: str = "") -> None:
        self._full, self._suffix = text, suffix
        self.setAccessibleName(text + suffix)
        self._refresh()

    def full_text(self) -> str:
        return self._full + self._suffix

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh()

    def _refresh(self) -> None:
        fm = QFontMetrics(self.font())
        room = max(10, self.width() - fm.horizontalAdvance(self._suffix) - 2)
        super().setText(fm.elidedText(self._full, Qt.TextElideMode.ElideRight, room) + self._suffix)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def open_external(url: str) -> bool:
    """Otwiera tylko http/https w domyślnej przeglądarce."""
    if urlparse(url).scheme.lower() not in ("http", "https"):
        log.warning("Pominięto link spoza http/https")
        return False
    return QDesktopServices.openUrl(QUrl(url))


class AutoHeightBrowser(QTextBrowser):
    """QTextBrowser bez przewijania, wysokość = treść. Linki otwiera przez ``on_link``."""

    link_opened = Signal(str)

    def __init__(self, parent: QWidget | None = None, px: int = 15) -> None:
        super().__init__(parent)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.setFont(theme.font(px))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.document().setDocumentMargin(0)
        pal = self.palette()
        pal.setColor(pal.ColorRole.Link, QColor(theme.LINK))
        pal.setColor(pal.ColorRole.Text, QColor(theme.TEXT))
        self.setPalette(pal)
        self.anchorClicked.connect(self._open)
        self.document().contentsChanged.connect(self._fit)
        self._line_height = 22 if px >= 15 else 0

    def _open(self, url: QUrl) -> None:
        if open_external(url.toString()):
            self.link_opened.emit(url.toString())

    def set_markdown(self, text: str) -> None:
        self.setMarkdown(text)
        # linki w kolorze Supportera (import markdown bierze domyślny niebieski)
        cursor = QTextCursor(self.document())
        block = self.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid() and frag.charFormat().isAnchor():
                    cursor.setPosition(frag.position())
                    cursor.setPosition(frag.position() + frag.length(), QTextCursor.MoveMode.KeepAnchor)
                    fmt = QTextCharFormat()
                    fmt.setForeground(QColor(theme.LINK))
                    cursor.mergeCharFormat(fmt)
                it += 1
            block = block.next()
        if self._line_height:
            cursor = QTextCursor(self.document())
            cursor.select(QTextCursor.SelectionType.Document)
            fmt = QTextBlockFormat()
            fmt.setLineHeight(self._line_height, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
            cursor.mergeBlockFormat(fmt)
        self._fit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        doc = self.document()
        doc.setTextWidth(max(50, self.viewport().width()))
        h = int(doc.size().height()) + 4
        if self.height() != h:
            self.setFixedHeight(h)
            self.updateGeometry()


# --------------------------------------------------------------------------- pola tekstowe

class AskField(QPlainTextEdit):
    """Pole pytania: Enter wysyła, Shift+Enter nowa linijka, Esc zwija. Rośnie do 3 linijek."""

    submitted = Signal(str)
    escaped = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ask")
        self.setFont(theme.font(15))
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.document().setDocumentMargin(2)
        self.textChanged.connect(self._grow)
        self.setFixedHeight(40)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
            else:
                self.submitted.emit(self.toPlainText())
            return
        if event.key() == Qt.Key.Key_Escape:
            self.escaped.emit()
            return
        super().keyPressEvent(event)

    def _grow(self) -> None:
        lines = max(1, min(3, int(self.document().size().height())))
        self.setFixedHeight(40 if lines <= 1 else min(40 + (lines - 1) * 22, 84))


class KeyField(QLineEdit):
    """Pole klucza: maskowane, bez menu kontekstowego i kopiowania. Ctrl+V czyści wklejany klucz
    (``clean_key``) i od razu go oddaje przez ``key_entered``; pole nigdy go nie pokazuje."""

    key_entered = Signal(str, str)   # (klucz po clean_key, źródło: "paste" | "typed")
    escaped = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("keyField")
        self.setEchoMode(QLineEdit.EchoMode.Password)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.setDragEnabled(False)
        self.setAcceptDrops(False)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, False)
        self.setMinimumHeight(32)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.matches(QKeySequence.StandardKey.Paste):
            text = QApplication.clipboard().text()
            self.clear()
            self.key_entered.emit(clean_key(text), "paste")
            return
        if event.matches(QKeySequence.StandardKey.Copy) or event.matches(QKeySequence.StandardKey.Cut):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            text = self.text()
            self.clear()
            if text:
                self.key_entered.emit(clean_key(text), "typed")
            return
        if event.key() == Qt.Key.Key_Escape:
            self.escaped.emit()
            return
        super().keyPressEvent(event)

    def take_clean(self) -> str:
        text = clean_key(self.text())
        self.clear()
        return text


# --------------------------------------------------------------------------- układ „płynący”

class FlowLayout(QLayout):
    """Przyciski w rzędach, zawijane (pasek szybkich akcji)."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:  # noqa: N802
        self._items.append(item)

    def addWidget(self, widget: QWidget) -> None:  # noqa: N802
        self.addChildWidget(widget)
        self.addItem(QWidgetItem(widget))

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):  # noqa: N802
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):  # noqa: N802
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, apply=True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _do_layout(self, rect: QRect, apply: bool) -> int:
        x, y, line_h = rect.x(), rect.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            w = min(hint.width(), rect.width())
            if x + w > rect.right() + 1 and line_h > 0:
                x = rect.x()
                y += line_h + self._spacing
                line_h = 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), QSize(w, hint.height())))
            x += w + self._spacing
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y()


class CheckBox(QCheckBox):
    """Pole wyboru z wyraźnym „✓” (sam złoty kwadrat nie mówi Zbyszkowi „włączone”)."""

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.isChecked():
            opt = QStyleOptionButton()
            self.initStyleOption(opt)
            rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
            p = QPainter(self)
            p.setPen(QColor(theme.ON_GOLD))
            p.setFont(theme.font(14, QFont.Weight.Bold))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "✓")


class Divider(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(1)
        self.setAutoFillBackground(False)

    def paintEvent(self, event) -> None:  # noqa: N802
        QPainter(self).fillRect(self.rect(), QColor(theme.DIVIDER))


def discard(widget: QWidget | None) -> None:
    """Usuwa widżet od razu z ekranu (deleteLater sam w sobie czeka na pętlę zdarzeń)."""
    if widget is not None:
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()


def label(text: str = "", name: str = "", wrap: bool = False, parent: QWidget | None = None) -> QLabel:
    lab = QLabel(text, parent)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    return lab

