"""Zwój: rozmowa i „Ustawienia” w jednym oknie (docs/ux-spec.md, p. 2)."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)
from shiboken6 import isValid

from eu4_supporter.config import tester_mode
from eu4_supporter.quick_actions import QuickAction
from eu4_supporter.ui import texts, theme
from eu4_supporter.ui.turn import UNSENT, TurnCard
from eu4_supporter.ui.views import SettingsView
from eu4_supporter.ui.widgets import (
    discard,
    AskField, Divider, FlowLayout, OverlayWindow, label, link_button, set_prop,
)

CONVERSATION, SETTINGS = "conversation", "settings"
HEADER_H = 36
MAX_TURNS = 50


class ScrollPage(QScrollArea):
    """Przewijana strona zwoju; ``content_height`` = wysokość treści przy bieżącej szerokości."""

    scrolled = Signal()   # gracz sam przewinął

    def __init__(self, inner: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.inner = inner
        self.setWidget(inner)
        self.setMinimumHeight(24)   # inaczej minimumSizeHint (~62 px) rozpycha okno w dół
        self._first: QWidget | None = None   # co trzymamy na górze strony, dopóki gracz sam nie przewinie
        self._below = 0                      # ile pikseli pod jego początkiem
        self._holding = False
        bar = self.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        bar.rangeChanged.connect(self._hold)

    def content_height(self, width: int) -> int:
        lay = self.inner.layout()
        if lay is not None and lay.hasHeightForWidth():
            return lay.totalHeightForWidth(width)
        return self.inner.sizeHint().height()

    def show_from(self, widget: QWidget, below: int = 0) -> None:
        """Pokazuje stronę od ``widget``: długą odpowiedź czyta się od początku, także gdy dopiero powstaje."""
        self._first, self._below = widget, below
        self._hold()
        QTimer.singleShot(0, self, self._hold)   # świeżo dodany widżet nie ma jeszcze swojego miejsca

    def _hold(self) -> None:
        if self._first is None:
            return
        if not isValid(self._first) or not self.inner.isAncestorOf(self._first):   # karta zdjęta z rozmowy
            self._first = None
            return
        self._holding = True
        self.verticalScrollBar().setValue(self._first.mapTo(self.inner, QPoint(0, self._below)).y())
        self._holding = False

    def _scrolled(self) -> None:
        if not self._holding:
            self._first = None
            self.scrolled.emit()

    def scroll_to_top(self) -> None:
        self._first = None
        self.verticalScrollBar().setValue(0)


class ScrollWindow(OverlayWindow):
    new_conversation_clicked = Signal()
    settings_clicked = Signal()
    back_clicked = Signal()
    submitted = Signal(str)
    quick_clicked = Signal(object)        # QuickAction
    escaped = Signal()
    height_wanted = Signal(int)
    size_clicked = Signal(int)            # -1 albo 1

    def __init__(self) -> None:
        super().__init__(accept_focus=True)
        self.setWindowTitle(texts.APP_NAME)
        self.view = CONVERSATION
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 0, 8, 8)
        outer.setSpacing(6)

        # nagłówek
        header = self.header = QWidget(self)
        header.setFixedHeight(HEADER_H)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(0)
        self.left_link = link_button(texts.NEW_CONVERSATION, parent=header)
        self.left_link.clicked.connect(self._left_clicked)
        hl.addWidget(self.left_link)
        self.title = label("", "title", parent=header)
        self.title.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.title.setContentsMargins(0, 0, 6, 0)   # równo z „Ustawienia” w nagłówku rozmowy
        hl.addWidget(self.title, 1)
        self.smaller = link_button("−", texts.SMALLER, parent=header)
        self.bigger = link_button("+", texts.BIGGER, parent=header)
        for button, step, name in ((self.smaller, -1, texts.SMALLER), (self.bigger, 1, texts.BIGGER)):
            button.setStyleSheet("font-size: 20px; padding: 0; min-width: 0;")
            button.setFixedSize(30, 32)
            button.setAccessibleName(name)
            button.clicked.connect(lambda _=False, s=step: self.size_clicked.emit(s))
            hl.addWidget(button)
        self.settings_link = link_button(texts.SETTINGS, parent=header)
        self.settings_link.clicked.connect(self.settings_clicked)
        hl.addWidget(self.settings_link)
        outer.addWidget(header)
        outer.addWidget(Divider(self))

        # strony
        self.stack = QStackedWidget(self)
        conv_inner = QWidget()
        self.turns_lay = QVBoxLayout(conv_inner)
        self.turns_lay.setContentsMargins(0, 4, 6, 4)
        self.turns_lay.setSpacing(14)
        self.intro = label(f"{texts.TEST_INTRO}\n\n{texts.EMPTY_CONVERSATION}" if tester_mode() else texts.EMPTY_CONVERSATION,
                           wrap=True, parent=conv_inner)
        self.intro.setFont(theme.font(15))
        self.turns_lay.addWidget(self.intro)
        self.turns_lay.addStretch(1)
        self.conversation = ScrollPage(conv_inner)
        self.stack.addWidget(self.conversation)

        self.settings_view = SettingsView()
        self.settings = ScrollPage(self._padded(self.settings_view))
        self.stack.addWidget(self.settings)
        outer.addWidget(self.stack, 1)

        # szybkie akcje
        self.quick_bar = QWidget(self)
        self.quick_flow = FlowLayout(self.quick_bar, spacing=6)
        self.compact = False            # najmniejsze okno: przyciski zabrałyby pół odpowiedzi
        self.quick_allowed = True       # False: widać kartę zgody i miejsce należy się odpowiedzi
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
        self.shown: QWidget | None = None   # od czego zaczyna się widok: karta albo linijka między rozmowami
        self.away = False                   # gracz czyta wcześniejszą turę: okno poczeka, aż wróci do ``shown``
        self.conversation.scrolled.connect(self._on_scrolled)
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
        self.stack.setCurrentWidget(self.conversation if conv else self.settings)
        self.left_link.setText(texts.NEW_CONVERSATION if conv else texts.BACK)
        self.title.setText("" if conv else texts.SETTINGS_TITLE)
        for button in (self.settings_link, self.smaller, self.bigger):
            button.setVisible(conv)
        self._sync_quick_bar()
        self.footer.setVisible(conv)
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
            for box in (old.own_view, old.rating and old.rating.note):   # wersja dla testera: ostatnie słowa
                if box is not None:
                    box.save()
            self.turns_lay.removeWidget(old)
            discard(old)
        self.scroll_to_card(card)

    def add_separator(self, text: str, before: TurnCard | None = None, *, follow: bool = True) -> QWidget:
        """``follow=False``: rozmowa zostaje tam, gdzie gracz właśnie czyta."""
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(Divider(holder))
        lay.addWidget(label(text, "muted", wrap=True, parent=holder))
        at = self.turns_lay.count() - 1 if before is None else self.turns_lay.indexOf(before)
        self.turns_lay.insertWidget(at, holder)
        if follow:
            self.scroll_to_card(holder)
        self.request_fit()
        return holder

    def scroll_to_card(self, card: QWidget) -> None:
        """Pokazuje rozmowę od ``card``. Od linijki (przypomnienie, nowa rozmowa) okno i tak dopasowuje się do
        odpowiedzi stojącej zaraz pod nią."""
        self.shown, self.away = card, False
        if not isinstance(card, TurnCard):
            below = self.turns_lay.itemAt(self.turns_lay.indexOf(card) + 1)
            if below is not None and isinstance(below.widget(), TurnCard):
                self.shown = below.widget()
        self.conversation.show_from(card)
        self.request_fit()

    def reading(self) -> TurnCard | None:
        """Najnowsza gotowa odpowiedź, której początek jest najwyżej w połowie widoku."""
        view = self.conversation.viewport()
        return next((card for card in reversed(self.cards)
                     if card.ready() and card.mapTo(view, QPoint(0, 0)).y() <= view.height() // 2), None)

    def keep_place(self, card: TurnCard, width: int) -> None:
        """Zaraz zmieni się szerokość i tekst zawinie się od nowa: kto sam przewinął, zostaje przy tym samym zdaniu."""
        page, body = self.conversation, card.body
        if page._first is not None:
            return
        read = -body.mapTo(page.viewport(), QPoint(0, 0)).y()
        if not body.isHidden() and read > 0:   # od treści, bo blok „pracuję” nad nią właśnie znika z karty
            now, then = body.height_at(body.width()), body.height_at(body.width() + width - self.width())
            page.show_from(body, round(read * then / max(1, now)))
        else:
            page.show_from(card)

    def wait_for_note(self) -> None:
        """Tester przewinął i pisze notatkę przy wcześniejszej odpowiedzi: okno poczeka, aż wróci do nowej."""
        field, view = self.focusWidget(), self.conversation.viewport()
        if field is not None and self.conversation._first is None and any(
                card is not self.shown and card.isAncestorOf(field) for card in self.cards):
            self.away = self.away or 0 <= field.mapTo(view, QPoint(0, 0)).y() < view.height()

    def follow(self, card: TurnCard) -> None:
        """Od teraz liczy się ``card``; gracza, który czyta coś wyżej, to nie przesuwa."""
        if self.away:
            self.shown = card
        else:
            self.scroll_to_card(card)

    def _on_scrolled(self) -> None:
        """Inna szerokość zawija wszystkie tury od nowa, więc okno nie rośnie, gdy gracz czyta wcześniejszą."""
        card, view, bar = self.shown, self.conversation.viewport(), self.conversation.verticalScrollBar()
        read = self.reading()
        if read is not None and read is not card and (
                not isinstance(card, TurnCard) or not isValid(card) or card.state == UNSENT
                or card.ready() and card in self.cards and self.cards.index(read) > self.cards.index(card)):
            self.scroll_to_card(read)   # gracz dojechał do odpowiedzi, do której okno się jeszcze nie dopasowało
            return
        if not isinstance(card, TurnCard) or not isValid(card) or card.ready() and not self.away:
            return   # raz dopasowanego okna przewijanie nie zmniejsza
        top = card.mapTo(view, QPoint(0, 0)).y()
        self.away = top > view.height() // 2 and bar.value() < bar.maximum()
        if not self.away and (card.ready() or top >= 0 and bar.value() == bar.maximum()):
            self.scroll_to_card(card)

    def answer_shown(self) -> TurnCard | None:
        """Gotowa odpowiedź, którą gracz właśnie czyta: do niej dopasowuje się okno."""
        card = self.shown
        if self.view != CONVERSATION or self.away or not isinstance(card, TurnCard) or not isValid(card):
            return None
        return card if card.ready() else None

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
        self._sync_quick_bar()
        self.request_fit()

    def allow_quick(self, allowed: bool) -> None:
        if allowed != self.quick_allowed:
            self.quick_allowed = allowed
            self._sync_quick_bar()

    def set_compact(self, compact: bool) -> None:
        self.compact = compact
        self._sync_quick_bar()

    def _sync_quick_bar(self) -> None:
        self.quick_bar.setVisible(self.view == CONVERSATION and self.quick_allowed and not self.compact
                                  and self.quick_flow.count() > 0)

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
        h = self._height_around(page.content_height(inner_w) if isinstance(page, ScrollPage) else 200, inner_w)
        return max(h, self.layout().totalMinimumSize().height())

    def answer_height(self, card: TurnCard, width: int, resting: bool = False) -> int:
        """Wysokość okna szerokiego na ``width``, w którym ``card`` widać całą (obok może stać pasek przewijania).
        ``resting``: bez podpowiedzi i dłuższego pytania w polu, żeby od nich okno nie zmieniało szerokości."""
        inner_w = max(200, width - 16)
        m, bar = self.turns_lay.contentsMargins(), self.conversation.verticalScrollBar().sizeHint().width()
        page = m.top() + card.height_at(inner_w - m.left() - m.right() - bar) + m.bottom()
        return self._height_around(page, inner_w, resting)

    def _height_around(self, page: int, inner_w: int, resting: bool = False) -> int:
        """Wysokość okna wokół strony wysokiej na ``page``."""
        parts = [HEADER_H, 1, page]
        if self.view == CONVERSATION:
            if not self.quick_bar.isHidden():
                parts.append(self.quick_flow.heightForWidth(inner_w))
            footer = AskField.ONE_LINE if resting else self.field.height()
            for extra in (self.advisor,) if resting else (self.hint, self.advisor):
                if not extra.isHidden():
                    footer += 2 + extra.heightForWidth(inner_w)
            parts.append(footer)
        return sum(parts) + 6 * (len(parts) - 1) + 8

    def set_fits(self, fits: bool) -> None:
        """Treść mieści się w zwoju → bez paska przewijania. Inaczej pasek raz pokazany zwęża treść,
        tekst zawija się o linijkę więcej i pasek zostaje na stałe przy pustym miejscu nad zwojem."""
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOff if fits else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        for page in (self.conversation, self.settings):
            if page.verticalScrollBarPolicy() != policy:
                page.setVerticalScrollBarPolicy(policy)

    def _emit_height(self) -> None:
        self.height_wanted.emit(self.desired_height())
