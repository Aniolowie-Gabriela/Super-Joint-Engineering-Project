"""Wspólne klocki UI: okno nakładki, pieczęć, przyciski, przełącznik, pola tekstowe."""

from __future__ import annotations

import logging
from collections import deque
from urllib.parse import urlparse

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor, QCursor, QDesktopServices, QFont, QFontMetrics, QKeySequence, QPainter, QPainterPath, QPen,
    QTextBlockFormat, QTextCharFormat, QTextCursor,
)
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QCheckBox, QHBoxLayout, QLabel, QLayout, QLineEdit, QPlainTextEdit, QPushButton,
    QSizePolicy, QStyle, QStyleOptionButton, QStylePainter, QTextBrowser, QTextEdit, QWidget, QWidgetItem,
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
        # Flagi zostają stałe: ``setWindowFlags`` chowa okno, zabiera fokus polu i oddaje miejsce nad grą.
        # Kolejności pilnuje ``MainWindow._keep_on_top``.
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        if not accept_focus:
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.radius = 4
        self.stripe: str | None = None   # kolor paska 3 px z lewej (karta naprawy)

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
    """Złoty „Zapytaj” z podpisem w drugiej linijce. Z głosem: mikrofon, a w czasie słuchania fala i kwadrat."""

    BARS = 17

    def __init__(self, text: str, hint: str, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self.setObjectName("gold")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._main = text
        self._hint = hint
        self._microphone = False
        self._levels: deque[float] | None = None   # None: nie słucham
        self.setAccessibleName(text)

    def set_hint(self, hint: str) -> None:
        self._hint = hint
        self.update()

    def set_microphone(self, on: bool) -> None:
        self._microphone = on
        self.update()

    def set_listening(self, on: bool) -> None:
        self._levels = deque([0.0] * self.BARS, maxlen=self.BARS) if on else None
        self.update()

    @property
    def listening(self) -> bool:
        return self._levels is not None

    def push_level(self, level: float) -> None:
        if self._levels is not None:
            self._levels.append(level)
            self.update()

    def _paint_listening(self) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setBrush(QColor(theme.BUBBLE))
        p.setPen(QPen(QColor(theme.WORKING), 1))
        p.drawRoundedRect(r, 3, 3)
        square = QRectF(r.right() - 32, r.center().y() - 12, 24, 24)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.GOLD))
        p.drawRoundedRect(square, 6, 6)
        p.setBrush(QColor(theme.ON_GOLD))
        p.drawRoundedRect(square.adjusted(7, 7, -7, -7), 2, 2)
        p.setBrush(QColor(theme.TEXT))
        left, step = r.left() + 10, (square.left() - 8 - r.left() - 10) / self.BARS
        for i, level in enumerate(self._levels or ()):
            height = 3 + level * (r.height() - 15)
            p.drawRoundedRect(QRectF(left + i * step, r.center().y() - height / 2, 3, height), 1.5, 1.5)

    def _paint_microphone(self, p: QPainter, color: QColor, x: float) -> None:
        y = self.height() / 2 - 9
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x + 4, y, 6, 11), 3, 3)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(x + 1, y + 2, 12, 12), 180 * 16, 180 * 16)
        p.drawLine(QPointF(x + 7, y + 14), QPointF(x + 7, y + 17))

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._levels is not None:
            self._paint_listening()
            return
        p = QStylePainter(self)
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.text = ""
        p.drawControl(QStyle.ControlElement.CE_PushButton, opt)
        outlined = bool(self.property("outlined"))
        p.setPen(QColor(theme.GOLD if outlined else theme.ON_GOLD))
        main = theme.font(14, QFont.Weight.DemiBold)
        r = self.rect()
        if self._microphone:
            # mikrofon tuż przed napisem, razem na środku przycisku
            words = max(QFontMetrics(main).horizontalAdvance(self._main),
                        QFontMetrics(theme.font(12)).horizontalAdvance(self._hint)) + 4
            left = max(8, (r.width() - words - 24) // 2)
            self._paint_microphone(p, QColor(theme.GOLD if outlined else theme.ON_GOLD), left)
            p.setPen(QColor(theme.GOLD if outlined else theme.ON_GOLD))
            r = QRect(left + 24, 0, words, r.height())
        if self._hint:
            p.setFont(main)
            p.drawText(QRect(r.x(), 3, r.width(), 20), Qt.AlignmentFlag.AlignCenter, self._main)
            p.setFont(theme.font(12))
            c = QColor(theme.GOLD if outlined else theme.ON_GOLD)
            c.setAlphaF(0.72)
            p.setPen(c)
            p.drawText(QRect(r.x(), 21, r.width(), 16), Qt.AlignmentFlag.AlignCenter, self._hint)
        else:
            p.setFont(main)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._main)


class Seal(QAbstractButton):
    """Pieczęć 36×36 z pierścieniem stanu i pulsem w czasie pracy. Trzy kropki obok: tu można złapać i przesunąć."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(42, 42)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.ring = theme.GOLD
        self.pulse = False
        self.unread = False   # odpowiedź czeka w rozmowie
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

    def set_unread(self, unread: bool) -> None:
        self.unread = unread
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
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.FRAME))
        for y in (15, 21, 27):
            p.drawEllipse(QPointF(40, y), 1.5, 1.5)
        if self.unread:
            p.setPen(QPen(QColor(theme.BG), 2))
            p.setBrush(QColor(theme.FLASH))
            p.drawEllipse(QRectF(26, 2, 12, 12))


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
    height_changed = Signal()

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
        self.document().setIndentWidth(16)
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
        gap = QTextBlockFormat()
        gap.setBottomMargin(8)   # bez odstępów akapity i punkty zlewały się w jedną ścianę tekstu
        block = self.document().begin()
        while block.next().isValid():
            QTextCursor(block).mergeBlockFormat(gap)
            block = block.next()
        self._fit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def height_at(self, width: int) -> int:
        """Wysokość tekstu przy innej szerokości; to, co widać, się nie rusza."""
        return self._height(self.document().clone(), width)

    @staticmethod
    def _height(doc, width: int) -> int:
        doc.setTextWidth(max(50, width))
        return int(doc.size().height()) + 4

    def _fit(self) -> None:
        h = self._height(self.document(), self.viewport().width())
        if self.height() != h:
            self.setFixedHeight(h)
            self.updateGeometry()
            self.height_changed.emit()


# --------------------------------------------------------------------------- pola tekstowe

class AskField(QPlainTextEdit):
    """Pole pytania: Enter wysyła, Shift+Enter nowa linijka, Esc zwija. Rośnie do 3 linijek."""

    submitted = Signal(str)
    escaped = Signal()
    ONE_LINE = 40   # wysokość pustego pola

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
        self.setFixedHeight(self.ONE_LINE)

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
        self.setFixedHeight(min(self.ONE_LINE + (lines - 1) * 22, 84))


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


class NoteRow(QWidget):
    """Zawinięty tekst i link z prawej: „Zapamiętałem: …” i „Cofnij”, wpis pamięci i „Usuń”."""

    link_clicked = Signal()

    def __init__(self, text: str = "", link: str = "", *, muted: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.label = label(text, "muted" if muted else "", wrap=True, parent=self)
        self.label.setContentsMargins(0, 5, 0, 5)
        lay.addWidget(self.label, 1, Qt.AlignmentFlag.AlignTop)
        self.link = link_button(link, parent=self)
        self.link.setFixedHeight(28)
        self.link.clicked.connect(self.link_clicked)
        self.link.setVisible(bool(link))
        lay.addWidget(self.link, 0, Qt.AlignmentFlag.AlignTop)

