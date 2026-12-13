"""Zwój: rozmowa, „Zmiany w grze” i „Ustawienia” w jednym oknie (docs/ux-spec.md, p. 2)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from eu4_supporter.quick_actions import QuickAction
from eu4_supporter.ui import texts, theme
from eu4_supporter.ui.turn import TurnCard
from eu4_supporter.ui.views import JournalView, SettingsView
from eu4_supporter.ui.widgets import (
    discard,
    AskField, Divider, FlowLayout, OverlayWindow, label, link_button, set_prop,
)

CONVERSATION, JOURNAL, SETTINGS = "conversation", "journal", "settings"
HEADER_H = 36
MAX_TURNS = 50


class ScrollPage(QScrollArea):
    """Przewijana strona zwoju; ``content_height`` = wysokość treści przy bieżącej szerokości."""

    def __init__(self, inner: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.inner = inner
        self.setWidget(inner)
        self.setMinimumHeight(24)   # inaczej minimumSizeHint (~62 px) rozpycha okno w dół
        self._stick = True          # przyklejony do dołu, dopóki gracz sam nie przewinie w górę
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(lambda v: setattr(self, "_stick", v >= bar.maximum() - 4))
        bar.rangeChanged.connect(lambda _lo, hi: bar.setValue(hi) if self._stick else None)

    def content_height(self, width: int) -> int:
        lay = self.inner.layout()
        if lay is not None and lay.hasHeightForWidth():
            return lay.totalHeightForWidth(width)
        return self.inner.sizeHint().height()

    def scroll_to_bottom(self) -> None:
        self._stick = True
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))

    def scroll_to_top(self) -> None:
        self._stick = False
        self.verticalScrollBar().setValue(0)


class ScrollWindow(OverlayWindow):
    new_conversation_clicked = Signal()
    settings_clicked = Signal()
    hide_clicked = Signal()
    back_clicked = Signal()
    submitted = Signal(str)
    quick_clicked = Signal(object)        # QuickAction
    escaped = Signal()
    height_wanted = Signal(int)

    def __init__(self) -> None:
        super().__init__(accept_focus=True)
        self.setWindowTitle(texts.APP_NAME)
        self.view = CONVERSATION
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 0, 8, 8)
        outer.setSpacing(6)

        # nagłówek
        header = QWidget(self)
        header.setFixedHeight(HEADER_H)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(0)
        self.left_link = link_button(texts.NEW_CONVERSATION, parent=header)
        self.left_link.clicked.connect(self._left_clicked)
        hl.addWidget(self.left_link)
        self.title = label("", "title", parent=header)
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hl.addWidget(self.title, 1)
        self.settings_link = link_button(texts.SETTINGS, parent=header)
        self.settings_link.clicked.connect(self.settings_clicked)
        hl.addWidget(self.settings_link)
        self.dot = label("·", "muted", parent=header)
        hl.addWidget(self.dot)
        self.hide_link = link_button(texts.HIDE, parent=header)
        self.hide_link.clicked.connect(self.hide_clicked)
        hl.addWidget(self.hide_link)
        outer.addWidget(header)
        outer.addWidget(Divider(self))

        # strony
        self.stack = QStackedWidget(self)
        conv_inner = QWidget()
        self.turns_lay = QVBoxLayout(conv_inner)
        self.turns_lay.setContentsMargins(0, 4, 6, 4)
        self.turns_lay.setSpacing(14)
        self.intro = label(texts.EMPTY_CONVERSATION, wrap=True, parent=conv_inner)
        self.intro.setFont(theme.font(15))
        self.turns_lay.addWidget(self.intro)
        self.turns_lay.addStretch(1)
        self.conversation = ScrollPage(conv_inner)
        self.stack.addWidget(self.conversation)

        self.journal_view = JournalView()
        self.journal = ScrollPage(self._padded(self.journal_view))
        self.stack.addWidget(self.journal)
        self.settings_view = SettingsView()
        self.settings = ScrollPage(self._padded(self.settings_view))
        self.stack.addWidget(self.settings)
        outer.addWidget(self.stack, 1)

        # szybkie akcje
        self.quick_bar = QWidget(self)
        self.quick_flow = FlowLayout(self.quick_bar, spacing=6)
        outer.addWidget(self.quick_bar)

        # stopka
        self.footer = QWidget(self)
        fl = QVBoxLayout(self.footer)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(2)
        self.field = AskField(self.footer)
        self.field.setPlaceholderText(texts.INPUT_PLACEHOLDER)
        self.field.submitted.connect(self.submitted)
        self.field.escaped.connect(self.escaped)
        fl.addWidget(self.field)
        self.hint = label("", "hint", wrap=True, parent=self.footer)
        self.hint.hide()
        fl.addWidget(self.hint)
        self.advisor = label("", "hint", wrap=True, parent=self.footer)
        self.advisor.hide()
        fl.addWidget(self.advisor)
        outer.addWidget(self.footer)

        self.cards: list[TurnCard] = []
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self._clear_hint)
        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.timeout.connect(lambda: set_prop(self.field, "flash", False))
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self._emit_height)
        self.journal_view.resized.connect(self.request_fit)
        self.settings_view.resized.connect(self.request_fit)
        self.show_view(CONVERSATION)

    @staticmethod
    def _padded(inner: QWidget) -> QWidget:
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 6, 6, 6)
        lay.addWidget(inner)
        lay.addStretch(1)
        return holder

    # ------------------------------------------------------------------ widoki

    def show_view(self, view: str) -> None:
        self.view = view
        conv = view == CONVERSATION
        self.stack.setCurrentWidget({CONVERSATION: self.conversation, JOURNAL: self.journal,
                                     SETTINGS: self.settings}[view])
        self.left_link.setText(texts.NEW_CONVERSATION if conv else texts.BACK)
        self.title.setText({CONVERSATION: "", JOURNAL: texts.JOURNAL_TITLE, SETTINGS: texts.SETTINGS_TITLE}[view])
        self.settings_link.setVisible(conv)
        self.dot.setVisible(conv)
        self.quick_bar.setVisible(conv and self.quick_flow.count() > 0)
        self.footer.setVisible(conv)
        if view == JOURNAL:
            self.journal.scroll_to_top()
        if view == SETTINGS:
            self.settings.scroll_to_top()
        self.request_fit()

    def _left_clicked(self) -> None:
        if self.view == CONVERSATION:
            self.new_conversation_clicked.emit()
        else:
            self.back_clicked.emit()

    # ------------------------------------------------------------------ tury

    def add_card(self, card: TurnCard) -> None:
        self.intro.hide()
        self.turns_lay.insertWidget(self.turns_lay.count() - 1, card)
        self.cards.append(card)
        card.resized.connect(self.request_fit)
        while len(self.cards) > MAX_TURNS:
            old = self.cards.pop(0)
            self.turns_lay.removeWidget(old)
            discard(old)
        self.request_fit()
        self.conversation.scroll_to_bottom()

    def add_separator(self, text: str) -> None:
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(Divider(holder))
        lay.addWidget(label(text, "muted", wrap=True, parent=holder))
        self.turns_lay.insertWidget(self.turns_lay.count() - 1, holder)
        self.request_fit()
        self.conversation.scroll_to_bottom()

    def scroll_to_card(self, card: TurnCard) -> None:
        self.conversation._stick = card is (self.cards[-1] if self.cards else None)
        QTimer.singleShot(0, lambda: self.conversation.ensureWidgetVisible(card, 0, 0))

    # ------------------------------------------------------------------ szybkie akcje

    def set_quick_actions(self, items: list[QuickAction]) -> None:
        while self.quick_flow.count():
            item = self.quick_flow.takeAt(0)
            if item.widget():
                discard(item.widget())
        for action in items:
            b = QPushButton(action.label, self.quick_bar)
            b.setObjectName("quick")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setFixedHeight(32)
            b.setMaximumWidth(self.width() - 32 if self.width() > 100 else 308)
            b.setToolTip(action.prompt)
            b.clicked.connect(lambda _=False, a=action: self.quick_clicked.emit(a))
            self.quick_flow.addWidget(b)
            b.show()
        self.quick_bar.setVisible(self.view == CONVERSATION and bool(items))
        self.request_fit()

    # ------------------------------------------------------------------ stopka

    def show_hint(self, text: str, ms: int = 3000, flash: bool = False) -> None:
        self.hint.setText(text)
        self.hint.show()
        self._hint_timer.start(ms)
        if flash:
            set_prop(self.field, "flash", True)
            self._flash_timer.start(600)
        self.request_fit()

    def _clear_hint(self) -> None:
        self.hint.hide()
        self.request_fit()

    def set_advisor_note(self, text: str) -> None:
        self.advisor.setText(text)
        self.advisor.setVisible(bool(text))
        self.request_fit()

    # ------------------------------------------------------------------ wysokość

    def request_fit(self) -> None:
        self._fit_timer.start()

    def desired_height(self) -> int:
        """Wysokość okna dla bieżącej treści (przed przycięciem do maks. wysokości zwoju)."""
        inner_w = max(200, self.width() - 16)
        page = self.stack.currentWidget()
        parts = [HEADER_H, 1, page.content_height(inner_w) if isinstance(page, ScrollPage) else 200]
        if self.view == CONVERSATION:
            if self.quick_flow.count():
                parts.append(self.quick_flow.heightForWidth(inner_w))
            footer = self.field.height()
            for extra in (self.hint, self.advisor):
                if not extra.isHidden():
                    footer += 2 + extra.heightForWidth(inner_w)
            parts.append(footer)
        h = sum(parts) + 6 * (len(parts) - 1) + 8
        return max(h, self.layout().totalMinimumSize().height())

    def set_fits(self, fits: bool) -> None:
        """Treść mieści się w zwoju → bez paska przewijania. Inaczej pasek raz pokazany zwęża treść,
        tekst zawija się o linijkę więcej i pasek zostaje na stałe przy pustym miejscu nad zwojem."""
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOff if fits else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        for page in (self.conversation, self.journal, self.settings):
            if page.verticalScrollBarPolicy() != policy:
                page.setVerticalScrollBarPolicy(policy)

    def _emit_height(self) -> None:
        self.height_wanted.emit(self.desired_height())
