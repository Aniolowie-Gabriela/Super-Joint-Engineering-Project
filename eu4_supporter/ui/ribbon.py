"""Wstęga: linia zmian (32 px) nad paskiem głównym (52 px) — docs/ux-spec.md, p. 2a.

Nad linią stoi podyktowane pytanie, odpowiedź albo karta zgody. „Zwiń” zostawia sam mały pasek, „S” przywraca resztę.
Złapany gdziekolwiek daje się przeciągnąć."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from eu4_supporter.contracts import ProposalShown
from eu4_supporter.ui import geometry, texts, theme
from eu4_supporter.ui.line import LineMessage
from eu4_supporter.ui.widgets import (
    AskButton, Divider, ElidedLabel, OverlayWindow, Seal, discard, gold_button, label, link_button, outline_button,
    set_prop,
)

_NO_LIMIT = 16777215   # QWIDGETSIZE_MAX
DRAG_FROM = 8          # tyle px ruchu z wciśniętym przyciskiem to już przeciąganie, a nie drżąca ręka przy kliku
CONSENT_WAIT_MS = 700  # karta zgody wyskakuje pod kursorem: klik wymierzony w coś innego nie może być zgodą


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
        lay.setContentsMargins(10, 0, 6, 0)   # „Zatrzymaj” równo z prawą krawędzią przycisku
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
        self.stop.setToolTip(texts.STOP_TIP.format(key="X"))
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


class HeardRow(QWidget):
    """Tekst zawinięty w tyle linijek, ile trzeba, i ewentualny link: pytanie z „Popraw”, odpowiedź,
    pamięć z „Cofnij”."""

    clicked = Signal()
    link_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setSpacing(4)
        self.label = QLabel(self)
        self.label.setFont(theme.font(14))
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.label, 1)
        self.link = link_button("", parent=self)
        self.link.setFixedSize(64, 28)
        self.link.clicked.connect(self.link_clicked)
        lay.addWidget(self.link, 0, Qt.AlignmentFlag.AlignBottom)
        self.hide()

    def show_text(self, text: str, width: int, link: str = "", tip: str = "") -> None:
        self.label.setText(text)
        self.link.setText(link)
        self.link.setToolTip(tip)
        self.link.setVisible(bool(link))
        self.setVisible(bool(text))
        if not text:
            return
        lay = self.layout()
        lay.setContentsMargins(10, 7, 6 if link else 10, 5)   # link ma własny odstęp od krawędzi
        m = lay.contentsMargins()
        room = width - m.left() - m.right() - (lay.spacing() + self.link.width() if link else 0)
        needed = 2 + QFontMetrics(self.label.font()).boundingRect(
            QRect(0, 0, room, 100_000), Qt.TextFlag.TextWordWrap, text).height()
        self.setFixedHeight(max(self.link.height() if link else 0, needed) + m.top() + m.bottom())

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class ProposalRow(QWidget):
    """Karta zgody: co dokładnie zmienię w grze, „Zrób to” i „Nie”. Sygnały niosą numer pokazanej propozycji."""

    approved = Signal(int)
    declined = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.shown: ProposalShown | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)
        lay.addWidget(label(texts.CONSENT_TITLE, "title", parent=self))
        self.changes = QVBoxLayout()
        self.changes.setSpacing(6)
        lay.addLayout(self.changes)
        self.note = label("", "hint", wrap=True, parent=self)
        set_prop(self.note, "warn", True)
        lay.addWidget(self.note)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.do = gold_button(texts.DO_IT, self)
        self.do.setFixedHeight(36)
        self.do.clicked.connect(lambda: self.approved.emit(self.shown.id))
        buttons.addWidget(self.do, 1)
        self.dont = outline_button(texts.DONT, self)
        self.dont.setFixedSize(100, 36)
        self.dont.clicked.connect(lambda: self.declined.emit(self.shown.id))
        buttons.addWidget(self.dont)
        lay.addLayout(buttons)
        self._wait = QTimer(self)
        self._wait.setSingleShot(True)
        self._wait.setInterval(CONSENT_WAIT_MS)
        self._wait.timeout.connect(lambda: self._enable(True))
        self.hide()

    def show_proposal(self, proposal: ProposalShown | None, width: int) -> None:
        if proposal is None:
            self.hide()
            return
        if proposal != self.shown:
            while self.changes.count():
                discard(self.changes.takeAt(0).widget())
            for number, text in enumerate(proposal.lines, 1):
                line = label(f"{number}. {text}" if len(proposal.lines) > 1 else text, wrap=True, parent=self)
                self.changes.addWidget(line)
                line.show()   # inaczej układ liczy wysokość bez niej
            self.note.setText(proposal.note)
            self.note.setVisible(bool(proposal.note))
            self.shown = proposal
            self._hold()
        self.setFixedHeight(self.layout().totalHeightForWidth(width))
        self.show()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._hold()

    def _hold(self) -> None:
        self._enable(False)
        self._wait.start()

    def _enable(self, on: bool) -> None:
        self.do.setEnabled(on)
        self.dont.setEnabled(on)


class Ribbon(OverlayWindow):
    """Okno wstęgi. Linia zmian może się zwinąć; dół okna zostaje w miejscu."""

    ask_clicked = Signal()
    fold_clicked = Signal()
    seal_clicked = Signal()
    drag_started = Signal()
    dragged = Signal(QPoint)      # o ile od miejsca złapania
    drag_ended = Signal()

    def __init__(self) -> None:
        super().__init__(accept_focus=False)
        self.setWindowTitle(texts.APP_NAME)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.proposal = ProposalRow(self)
        lay.addWidget(self.proposal)
        self.heard = HeardRow(self)      # podyktowane pytanie albo odpowiedź
        lay.addWidget(self.heard)
        self.memory = HeardRow(self)     # „Zapamiętałem: …” pod odpowiedzią
        lay.addWidget(self.memory)
        self.line = LineRow(self)
        lay.addWidget(self.line)
        self.divider = Divider(self)
        lay.addWidget(self.divider)
        bar = QWidget(self)
        bar.setFixedHeight(geometry.BAR_H - 1)
        bl = self._bar = QHBoxLayout(bar)
        bl.setContentsMargins(5, 5, 6, 5)
        bl.setSpacing(4)
        self.fold = outline_button(texts.FOLD, bar)
        self.fold.setStyleSheet("padding: 0;")
        self.fold.setFixedSize(60, 40)
        self.fold.setToolTip(texts.FOLD_TIP)
        self.fold.clicked.connect(self.fold_clicked)
        bl.addWidget(self.fold)
        self.seal = Seal(bar)
        self.seal.setAccessibleName(texts.SEAL_TIP)
        self.seal.setToolTip(texts.SEAL_TIP)
        self.seal.clicked.connect(self.seal_clicked)
        bl.addWidget(self.seal)
        self.ask = AskButton(texts.ASK, texts.ASK_HINT, bar)
        self.ask.setFixedHeight(40)
        self.ask.setMinimumWidth(110)
        self.ask.clicked.connect(self.ask_clicked)
        bl.addWidget(self.ask, 1)
        lay.addWidget(bar)
        self.line_visible = True
        self._pressed_at: QPoint | None = None
        self._dragging = False
        for widget in (self.seal, self.ask, self.fold, self.line, self.line.label, self.heard, self.heard.label,
                       self.memory, self.memory.label, self.proposal, self.proposal.do, self.proposal.dont, bar):
            widget.installEventFilter(self)

    @property
    def rows_height(self) -> int:
        return sum(row.height() for row in (self.proposal, self.heard, self.memory) if not row.isHidden())

    def set_line_visible(self, visible: bool) -> None:
        self.line_visible = visible
        self.line.setVisible(visible)
        self.divider.setVisible(visible)
        self.fold.setVisible(visible)
        # piksel po linii podziału: bez niego złoty przycisk podskakiwał przy każdym rozwinięciu
        self.layout().setContentsMargins(0, 0 if visible else 1, 0, 0)
        self.layout().activate()   # bez tego okno trzyma starą minimalną wysokość i zostaje puste miejsce

    def set_fold_first(self, first: bool) -> None:
        """„Zwiń” stoi na tym końcu, w który pasek urósł, więc drugi klik w mikrofon nigdy w nie nie trafia."""
        at = 0 if first else self._bar.count() - 1
        if self._bar.indexOf(self.fold) != at:
            self._bar.removeWidget(self.fold)
            self._bar.insertWidget(at, self.fold)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._pressed_at, self._dragging = event.globalPosition().toPoint(), False
        elif kind == QEvent.Type.MouseMove and self._pressed_at is not None:
            moved = event.globalPosition().toPoint() - self._pressed_at
            if not self._dragging and moved.manhattanLength() >= DRAG_FROM:
                self._dragging = True
                self.drag_started.emit()
            if self._dragging:
                if isinstance(watched, QAbstractButton):
                    watched.setDown(False)
                self.dragged.emit(moved)
                return True
        elif kind in (QEvent.Type.MouseButtonRelease, QEvent.Type.Hide) and self._pressed_at is not None:
            self._pressed_at = None
            if self._dragging:   # okno schowane w trakcie (np. Alt+Tab) nie dostanie już puszczenia
                self._dragging = False
                self.drag_ended.emit()
                return kind == QEvent.Type.MouseButtonRelease   # puszczenie po przeciągnięciu to nie klik
        return super().eventFilter(watched, event)

