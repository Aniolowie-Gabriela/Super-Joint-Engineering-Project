"""Koordynator UI: okna, stany 1–15, kolejka pytań, skróty, zasobnik (docs/ux-spec.md).

UI rozmawia z rdzeniem wyłącznie przez ``AgentControl`` (ask, stop, new_conversation,
set_auto_events, save_api_key, retry_connection, shutdown), a zdarzenia dostaje przez
``EventBridge.sink`` — zawsze w wątku Qt.
"""

from __future__ import annotations

import logging
import sys
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QPropertyAnimation, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from eu4_supporter.community import credentials as community_credentials
from eu4_supporter.contracts import (
    ActionDone, AgentControl, AnswerDelta, EventDecided, EventDecisionFailed, GameStatus, Progress, StatusChanged,
    TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)
from eu4_supporter.quick_actions import DEFAULT_ACTIONS, MAX_ACTIONS, QuickAction, QuickActions
from eu4_supporter.ui import geometry, texts, theme, win32
from eu4_supporter.ui.bridge import EventBridge
from eu4_supporter.ui.cards import FixCard, KeyCard
from eu4_supporter.ui.keys import classify_key, key_in_question
from eu4_supporter.ui.line import ChangeLine, LineMessage
from eu4_supporter.ui.ribbon import Ribbon
from eu4_supporter.ui.scroll import CONVERSATION, JOURNAL, SETTINGS, ScrollWindow
from eu4_supporter.ui.settings import UiSettings
from eu4_supporter.ui.turn import FINISHED, PENDING, QUEUED, RUNNING, UNSENT, TurnCard
from eu4_supporter.ui.views import JournalItem
from eu4_supporter.ui.widgets import discard, open_external, set_outlined

log = logging.getLogger("eu4_supporter.ui")

MAX_QUEUE = 5
DISPATCH_DELAY_MS = 800
BOUNCE_RETRY_MS = 1000
COLLAPSE_MS = 60_000
THINKING_MS = 2000
RECENT_REFRESH_MS = 30_000
NO_INPUT_CARD_MS = 15_000
CONFIRM_MS = 8000
EVENT_BURST_S = 10.0
KEY_GRACE_S = 5.0
PENDING_STOP_MS = 2000
WINDOW_POLL_MS = 500

HOTKEY_ASK = 0xA51
HOTKEY_STOP = 0xA52

FALLBACK_BUSY_TEXT = "Supporter jeszcze pracuje. Poczekaj albo go zatrzymaj."


def busy_text() -> str:
    """``runtime.BUSY_TEXT``, jeśli rdzeń jest już wczytany. UI nigdy sam go nie importuje: import
    rdzenia (anthropic) trwa kilka sekund i zamroziłby okna."""
    runtime = sys.modules.get("eu4_supporter.runtime")
    return getattr(runtime, "BUSY_TEXT", FALLBACK_BUSY_TEXT)


# Domyślne szybkie akcje UI (docs/ux-spec.md, stan 14). „Co teraz?” bierzemy z rdzenia.
UI_DEFAULT_ACTIONS = (
    QuickAction(
        "Ustaw kraj",
        "Ustaw mój kraj na start gry: alerty, rywale, doradcy, Sejm, stany, budżet i generałowie. "
        "Działaj sam, bez pytania. Na koniec napisz krótko, co ustawiłeś i dlaczego, najwyżej 6 punktów.",
    ),
    next((a for a in DEFAULT_ACTIONS if a.label == "Co teraz?"), DEFAULT_ACTIONS[0]),
    QuickAction(
        "Co byś wybrał?",
        "W grze jest otwarte wydarzenie. Przeczytaj je i napisz krótko, którą opcję byś wybrał i dlaczego. "
        "Nie wybieraj jej sam.",
    ),
)

GAME_CODES = ("no_game", "menu", "no_input", "suspended", "unsupported")
ERROR_CODES = ("offline", "api_error")
FIX_CARDS = {   # kod → (przycisk, kolor paska)
    "no_game": (texts.RECONNECT, theme.NOGAME),
    "no_input": (texts.RECONNECT, theme.AMBER),
    "suspended": (texts.RECONNECT, theme.AMBER),
    "unsupported": ("", theme.AMBER),
    "offline": (texts.RETRY, theme.ERROR),
    "api_error": (texts.RETRY, theme.ERROR),
}


def load_quick_actions(path: Path | None = None) -> QuickActions:
    """Szybkie akcje; przy pierwszym uruchomieniu (brak pliku) UI dosiewa swoje domyślne raz."""
    store = QuickActions(path)
    if not store.path.exists():
        try:
            for action in list(store.items):
                store.remove(action.label)
            for action in UI_DEFAULT_ACTIONS:
                store.add(action.label, action.prompt)
        except OSError:
            log.exception("Nie można zapisać domyślnych szybkich akcji")
            store.items = list(UI_DEFAULT_ACTIONS)
    return store


def seal_icon(size: int = 64) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(theme.BG))
    p.setPen(QColor(theme.GOLD))
    p.drawEllipse(2, 2, size - 4, size - 4)
    p.setFont(theme.font(int(size * 0.55), QFont.Weight.Bold, theme.SERIF))
    p.drawText(pix.rect(), 0x84, "S")   # AlignCenter
    p.end()
    return QIcon(pix)


class MainWindow(QObject):
    """Całe UI Supportera. ``sink`` przekaż do ``SupporterRuntime(sink)``."""

    quit_requested = Signal()

    def __init__(
        self,
        control: AgentControl | None = None,
        *,
        quick_actions: QuickActions | None = None,
        ui_settings_path: Path | None = None,
        auto_events: bool = False,
        tray: bool = True,
        track_game: bool = True,
    ) -> None:
        super().__init__()
        self.control = control
        self.bridge = EventBridge(self)
        self.bridge.connect_to(self.handle_event, self._apply_suggestions)
        self.line = ChangeLine(self)
        self.line.changed.connect(self._render_line)
        self.ui_settings_path = ui_settings_path
        self.ui_settings = UiSettings.load(ui_settings_path)
        self.quick = quick_actions or load_quick_actions()
        self.animations = win32.animations_enabled()

        # stan
        self.status_code: str | None = None
        self.status_message = ""
        self.game: GameStatus | None = None
        self.current: TurnCard | None = None
        self.queue: list[TurnCard] = []
        self.cards_by_id: dict[int, TurnCard] = {}
        self.auto_events = auto_events
        self.unseen_events = 0
        self.event_times: deque[float] = deque()
        self.away_events = 0
        self.last_entry_text = ""
        self.last_entry_at = 0.0
        self.turn_failed = False
        self.event_failed = False
        self.stopping = False
        self.scroll_open = False
        self.key_later = False
        self.key_saved_at = 0.0
        self.hidden_codes: set[str] = set()
        self.no_input_card_done = False
        self.overlay_visible = True       # zasobnik „Ukryj” albo gra w tle → False
        self.user_hidden = False
        self.foreground_ok = True
        self.awaiting_dispatch = False
        self.failed_for_key: TurnCard | None = None
        # rdzeń wczytywany w tle: utworzony, ale jeszcze nie po ``start`` (zamknięcie musi go też zamknąć)
        self.loading_control: AgentControl | None = None
        self._pending_key: str | None = None        # klucz wklejony w czasie wczytywania (tylko w pamięci)
        self._auto_events_pending = False           # przełącznik ruszony w czasie wczytywania
        self.hotkey_ask_taken = False
        self.hotkey_stop_taken = False
        self.game_hwnd = 0
        self.game_client: tuple[int, int, int, int] | None = None
        self.removed_quick: tuple[QuickAction, int] | None = None
        self.last_saved: tuple[TurnCard, str] | None = None
        self.line_collapsed = False
        self._last_line_key: tuple[str | None, str] = (None, "")

        # okna
        self.ribbon = Ribbon()
        self.scroll = ScrollWindow()
        self.fix = FixCard()
        self.key = KeyCard()
        self.layout = geometry.compute(None, self._work_area())
        for w in (self.ribbon, self.scroll, self.fix, self.key):
            w.setFixedWidth(self.layout.width)
        self._wire()
        self._refresh_quick()
        self._set_toggles(auto_events)

        # zegary
        self.dispatch_timer = self._timer(DISPATCH_DELAY_MS, self._dispatch_next)
        self.bounce_timer = self._timer(BOUNCE_RETRY_MS, self._dispatch_next)
        self.collapse_timer = self._timer(COLLAPSE_MS, self._collapse_line)
        self.thinking_timer = self._timer(THINKING_MS, self._thinking)
        self.no_input_timer = self._timer(NO_INPUT_CARD_MS, self._no_input_card_expired)
        self.pending_stop_timer = self._timer(PENDING_STOP_MS, self._pending_stop_expired)
        self.recent_timer = QTimer(self)
        self.recent_timer.setInterval(RECENT_REFRESH_MS)
        self.recent_timer.timeout.connect(self._refresh_recent)
        self.recent_timer.start()
        self.line.set("recent", LineMessage(texts.STARTING, on_click=self.open_journal))

        # gra, skróty, zasobnik
        self.hotkeys = win32.GlobalHotkeys(self._on_hotkey)
        self.track_game = track_game and win32.native()
        self.window_timer = QTimer(self)
        self.window_timer.setInterval(WINDOW_POLL_MS)
        self.window_timer.timeout.connect(self._poll_game_window)
        if self.track_game:
            self.window_timer.start()
        self.tray: QSystemTrayIcon | None = None
        if tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._make_tray()
        self._fade: QPropertyAnimation | None = None

    # ================================================================== podłączenie

    @property
    def sink(self):
        return self.bridge.sink

    def _timer(self, ms: int, fn) -> QTimer:
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(ms)
        t.timeout.connect(fn)
        return t

    def _wire(self) -> None:
        r = self.ribbon
        r.ask_clicked.connect(self.on_ask_clicked)
        r.seal_clicked.connect(self.open_journal)
        r.toggle_clicked.connect(lambda checked: self.set_auto_events(checked))
        r.hovered.connect(self._on_ribbon_hover)
        r.line.text_clicked.connect(self._on_line_clicked)
        r.line.link_clicked.connect(self._on_line_link)
        r.line.stop_clicked.connect(self.stop)

        s = self.scroll
        s.new_conversation_clicked.connect(self.new_conversation)
        s.settings_clicked.connect(self.open_settings)
        s.hide_clicked.connect(self.close_scroll)
        s.back_clicked.connect(lambda: self.open_scroll(CONVERSATION))
        s.submitted.connect(self._on_field_submitted)
        s.quick_clicked.connect(self._on_quick)
        s.escaped.connect(self.close_scroll)
        s.height_wanted.connect(lambda _h: self._place())
        s.journal_view.toggle_clicked.connect(lambda checked: self.set_auto_events(checked))

        sv = s.settings_view
        sv.toggle_clicked.connect(lambda checked: self.set_auto_events(checked))
        sv.lock_mouse.setChecked(self.ui_settings.lock_mouse)
        sv.lock_mouse_changed.connect(self._on_lock_mouse)
        sv.key_entered.connect(lambda key, source: self._handle_key(key, source, "settings"))
        sv.key_page_requested.connect(lambda: self._open_link(texts.KEY_PAGE_URL))
        sv.delete_key_requested.connect(self._delete_community_key)
        sv.quick_remove_requested.connect(self._remove_quick)
        sv.quick_undo_requested.connect(self._undo_remove_quick)
        sv.quick_restore_requested.connect(self._restore_quick)

        self.fix.action_clicked.connect(self._on_fix_action)
        self.fix.hide_clicked.connect(self._hide_fix_card)

        k = self.key
        k.open_page_clicked.connect(self._open_key_page)
        k.key_entered.connect(lambda key, source: self._handle_key(key, source, "card"))
        k.later_clicked.connect(self._key_later)

        # Alt+F4 na oknie z fokusem = to samo, co jego „Schowaj”/„Później”
        s.close_requested.connect(self.close_scroll)
        k.close_requested.connect(self._key_later)
        self.fix.close_requested.connect(lambda: self._hide_fix_card(self.fix.code))

    # ================================================================== zdarzenia rdzenia

    def handle_event(self, event: object) -> None:
        """Wołane w wątku GUI (przez ``EventBridge``)."""
        try:
            if isinstance(event, TurnStarted):
                self._on_turn_started(event)
            elif isinstance(event, Progress):
                self._on_progress(event)
            elif isinstance(event, ActionDone):
                self._on_action(event)
            elif isinstance(event, AnswerDelta):
                card = self.cards_by_id.get(event.turn_id)
                if card is not None:
                    card.add_delta(event.text)
            elif isinstance(event, TurnFinished):
                self._on_turn_finished(event)
            elif isinstance(event, TurnFailed):
                self._on_turn_failed(event)
            elif isinstance(event, TurnStopped):
                self._on_turn_stopped(event)
            elif isinstance(event, EventDecided):
                self._on_event_decided(event)
            elif isinstance(event, EventDecisionFailed):
                self._on_event_failed(event)
            elif isinstance(event, StatusChanged):
                self._on_status(event)
        except Exception:  # noqa: BLE001 - jedno złe zdarzenie nie może zabić UI
            log.exception("Błąd obsługi zdarzenia %s", type(event).__name__)

    @property
    def busy(self) -> bool:
        return self.current is not None

    def _bind_card(self, turn_id: int, question: str | None) -> TurnCard | None:
        card = self.cards_by_id.get(turn_id)
        if card is not None:
            return card
        if self.current is not None and self.current.turn_id is None and (
                question is None or self.current.prompt.strip() == question.strip()):
            card = self.current
        elif question is not None:
            # pytanie spoza UI (np. z poprzedniej sesji) → nowa tura
            card = self._new_card(question, question)
            self.scroll.add_card(card)
        else:
            return None
        card.turn_id = turn_id
        self.cards_by_id[turn_id] = card
        return card

    def _on_turn_started(self, e: TurnStarted) -> None:
        card = self._bind_card(e.turn_id, e.question)
        if card is None:
            return
        self.pending_stop_timer.stop()
        self.bounce_timer.stop()
        self.current = card
        card.start(e.turn_id)
        card.set_stop_hint(not self.hotkey_stop_taken)
        self.line.clear("answer")
        self.line.set("progress", LineMessage(texts.READING, on_click=lambda: self.open_scroll(CONVERSATION)))
        self.thinking_timer.start()
        self._sync_busy()

    def _on_progress(self, e: Progress) -> None:
        card = self.cards_by_id.get(e.turn_id)
        if card is not None:
            card.set_progress(e.text_pl)
        if card is not None and card is self.current and not self.stopping:
            self.line.set("progress", LineMessage(e.text_pl, on_click=lambda: self.open_scroll(CONVERSATION)))
            self.thinking_timer.start()

    def _on_action(self, e: ActionDone) -> None:
        card = self.cards_by_id.get(e.turn_id)
        if card is not None:
            card.add_action(e.entry)
        self._journal(JournalItem(e.entry))
        if card is not None and card is self.current and not self.stopping:
            self.line.set("progress", LineMessage(e.entry.text_pl, flash=self.animations,
                                                  on_click=lambda: self.open_scroll(CONVERSATION)))
            self.thinking_timer.start()

    def _on_turn_finished(self, e: TurnFinished) -> None:
        card = self._bind_card(e.turn_id, None)
        if card is None:
            return
        card.finish(e.answer_markdown, e.sources, e.actions)
        self._turn_ended(card)
        if not self.scroll_open or self.scroll.view != CONVERSATION:
            verdict = texts.shorten(card.verdict or e.answer_markdown, 60)
            self.line.set("answer", LineMessage(texts.ANSWER_READY.format(verdict=verdict).removesuffix(" ›"),
                                                suffix=" ›", pinned=True,
                                                on_click=lambda c=card: self.open_scroll(CONVERSATION, card=c)))
        fetch = getattr(self.control, "search_suggestions", None)
        if callable(fetch):
            try:
                html = fetch(e.turn_id)
            except Exception:  # noqa: BLE001
                log.exception("Nie udało się pobrać sugestii Google")
                html = []
            if html:
                self._apply_suggestions(e.turn_id, list(html))

    def _on_turn_failed(self, e: TurnFailed) -> None:
        if e.detail:
            log.warning("Tura %s nieudana: %s", e.turn_id, e.detail)
        card = self._bind_card(e.turn_id, None)
        self.turn_failed = True
        if card is None:
            self.line.set("error", LineMessage(e.message_pl, pinned=True))
            self._sync_busy()
            return
        card.fail(e.message_pl)
        if card.is_key_error():
            self.failed_for_key = card
        self._turn_ended(card)
        if not self.scroll_open:
            self.line.set("error", LineMessage(e.message_pl, suffix=" ›", pinned=True,
                                               on_click=lambda c=card: self.open_scroll(CONVERSATION, card=c)))

    def _on_turn_stopped(self, e: TurnStopped) -> None:
        card = self._bind_card(e.turn_id, None)
        if card is None:
            return
        card.stopped(e.actions)
        self._turn_ended(card)
        n = len(e.actions)
        if n:
            msg = LineMessage(texts.STOPPED_CHANGES.format(n=n).removesuffix(" ›"), suffix=" ›", pinned=True,
                              on_click=self._clear_stopped_and_open_journal)
        else:
            msg = LineMessage(texts.STOPPED_NOTHING, pinned=True, on_click=lambda: self.line.clear("answer"))
        self.line.set("answer", msg)

    def _clear_stopped_and_open_journal(self) -> None:
        self.line.clear("answer")
        self.open_journal()

    def _turn_ended(self, card: TurnCard) -> None:
        if card is self.current:
            self.current = None
        self.stopping = False
        self.thinking_timer.stop()
        self.pending_stop_timer.stop()
        self.line.clear("progress")
        self.line.clear("stopping")
        self._update_save_links()
        self._sync_busy()
        if self.queue:
            self.awaiting_dispatch = True
            self.dispatch_timer.start()

    def _on_event_decided(self, e: EventDecided) -> None:
        self.event_failed = False
        self._journal(JournalItem(e.entry, e.event_title, e.option_text, e.reason_pl))
        self.unseen_events += 1
        self.ribbon.seal.set_badge(self.unseen_events)
        now = time.monotonic()
        self.event_times.append(now)
        while self.event_times and now - self.event_times[0] > EVENT_BURST_S:
            self.event_times.popleft()
        if not self.foreground_ok:
            self.away_events += 1
        n = len(self.event_times)
        if n >= 2:
            text = texts.EVENT_MANY.format(n=n)
        else:
            text = texts.EVENT_ONE.format(title=e.event_title, option=e.option_text)
        self.line.set("events", LineMessage(text.removesuffix(" ›"), suffix=" ›", pinned=True,
                                            flash=self.animations, tooltip=e.reason_pl, on_click=self.open_journal))
        self._sync_seal()

    def _on_event_failed(self, e: EventDecisionFailed) -> None:
        self.event_failed = True
        text = f"{e.event_title}: {e.message_pl}"
        if not self._fits_line(text) and self._fits_line(e.message_pl):
            text = e.message_pl   # „Zdecyduj sam w grze” jest ważniejsze niż tytuł (okno wydarzenia go pokazuje)
        self.line.set("events", LineMessage(text, pinned=True, tooltip=f"{e.event_title}: {e.message_pl}",
                                            on_click=lambda: self.line.clear("events")))
        self._sync_seal()

    def _fits_line(self, text: str) -> bool:
        """Czy tekst mieści się w linii zmian bez „…” (lewy margines 10, prawy 6)."""
        return QFontMetrics(theme.font(14)).horizontalAdvance(text) <= self.layout.width - 20

    # ------------------------------------------------------------------ stan aplikacji

    def _on_status(self, e: StatusChanged) -> None:
        if e.code == "working":
            if e.message_pl == busy_text():
                self._bounced()
            if e.game is not None:
                self.game = e.game
            self._sync_busy()
            return
        prev = self.status_code
        self.status_code = e.code
        if not self.last_entry_text and self.line.get("recent") and self.line.get("recent").text == texts.STARTING:
            self.line.set("recent", LineMessage(texts.READY, on_click=self.open_journal))
        self.status_message = e.message_pl
        if e.game is not None:
            self.game = e.game
        if self.awaiting_dispatch:
            self.dispatch_timer.stop()
            self._dispatch_next()
        if e.code == "no_key" and time.monotonic() - self.key_saved_at < KEY_GRACE_S:
            return   # stary stan sprzed zapisu klucza
        if e.code == "ready" and prev in GAME_CODES + ERROR_CODES:
            self.line.set("confirm", LineMessage(texts.CONNECTED), timeout_ms=3000)
        if e.code != "no_input":
            self.no_input_timer.stop()
        self._sync_status_views()

    def _sync_status_views(self) -> None:
        code = self.status_code
        # karta klucza / linia „Bez klucza nie pomogę”
        if code == "no_key" and self.key_later:
            self.line.set("game", LineMessage(texts.NO_KEY_LATER, pinned=True, on_click=self.show_key_card))
        elif code in GAME_CODES + ERROR_CODES:
            pass   # niżej, razem z kartą naprawy
        elif code is None or code == "ready" or code == "no_key":
            self.line.clear("game")
        else:   # nieznany kod
            self.line.set("game", LineMessage(self.status_message))
        # pole pytania w trybie doradcy
        if code in ("no_game", "menu"):
            self.scroll.set_advisor_note(texts.ADVISOR_NO_GAME)
        elif code in ("no_input", "suspended"):
            self.scroll.set_advisor_note(texts.ADVISOR_NO_INPUT)
        else:
            self.scroll.set_advisor_note("")
        self._sync_fix_card()
        self._sync_seal()
        self._apply_visibility()

    def fix_card_wanted(self) -> bool:
        code = self.status_code
        if code not in FIX_CARDS or code in self.hidden_codes:
            return False
        if code == "no_input" and self.no_input_card_done:
            return False
        return True

    def _sync_fix_card(self) -> None:
        code = self.status_code
        if code not in FIX_CARDS and code != "menu":
            return
        if code == "menu":
            self.line.set("game", LineMessage(self.status_message, pinned=True))
            return
        button, stripe = FIX_CARDS[code]
        self.fix.show_problem(code, self.status_message, button, stripe)
        if code == "no_input" and not self.no_input_card_done and not self.no_input_timer.isActive():
            self.no_input_timer.start()
        if self.fix_card_wanted() and not self.scroll_open:
            self.line.clear("game")
        else:
            # karta schowana albo zakryta zwojem: tekst w linii, klik przywraca kartę (z przyciskiem)
            self.line.set("game", LineMessage(self.status_message, suffix=" ›", pinned=True,
                                              on_click=lambda c=code: self._unhide_fix_card(c)))

    def _no_input_card_expired(self) -> None:
        self.no_input_card_done = True
        self._sync_status_views()

    def _hide_fix_card(self, code: str) -> None:
        self.hidden_codes.add(code)
        self._sync_status_views()

    def _unhide_fix_card(self, code: str) -> None:
        self.hidden_codes.discard(code)
        if code == "no_input":
            self.no_input_card_done = False
            self.no_input_timer.start()
        if self.scroll_open:
            self.close_scroll()
        self._sync_status_views()

    def _on_fix_action(self, code: str) -> None:
        if self.control is not None:
            self.control.retry_connection()
        if code in GAME_CODES:
            self.fix.set_busy(texts.SEARCHING_GAME, 600)

    def _sync_seal(self) -> None:
        code = self.status_code
        if self.busy:
            ring, pulse = theme.WORKING, True
        elif self.turn_failed or code in ("no_key",) + ERROR_CODES:
            ring, pulse = theme.ERROR, False
        elif self.event_failed:
            ring, pulse = theme.AMBER, False
        elif code in ("no_game", "menu"):
            ring, pulse = theme.NOGAME, False
        elif code in ("no_input", "suspended", "unsupported"):
            ring, pulse = theme.AMBER, False
        else:
            ring, pulse = theme.GOLD, False
        self.ribbon.seal.set_state(ring, pulse, animate=self.animations)

    def _sync_busy(self) -> None:
        self.ribbon.line.set_working(self.busy)
        self._sync_seal()
        self._sync_hotkeys()
        if self.busy and self.line.get("progress") is None and not self.stopping:
            self.line.set("progress", LineMessage(texts.WORKING, on_click=lambda: self.open_scroll(CONVERSATION)))

    def _thinking(self) -> None:
        if self.busy and not self.stopping:
            self.line.set("progress", LineMessage(texts.THINKING, on_click=lambda: self.open_scroll(CONVERSATION)))

    # ================================================================== pytania i kolejka

    def _new_card(self, prompt: str, display: str, quick: bool = False) -> TurnCard:
        card = TurnCard(prompt, display, quick=quick)
        card.remove_requested.connect(self._remove_from_queue)
        card.resend_requested.connect(self.resend)
        card.stop_requested.connect(self.stop)
        card.save_link_clicked.connect(self._on_save_link)
        card.save_requested.connect(self._save_as_button)
        card.undo_save_requested.connect(self._undo_save)
        card.settings_requested.connect(lambda: self.open_settings(section="quick"))
        card.paste_key_requested.connect(lambda _c: self.open_settings(section="keys", focus_key=True))
        card.link_opened.connect(self._link_opened)
        return card

    def submit(self, text: str, display: str | None = None, quick: bool = False) -> bool:
        """Wysyła pytanie albo wkłada je do kolejki. False = nie przyjęte (pusta treść, pełna kolejka)."""
        text = text.strip()
        if not text:
            return False
        if self.busy and len(self.queue) >= MAX_QUEUE:
            self.scroll.show_hint(texts.QUEUE_FULL, ms=4000)
            return False
        card = self._new_card(text, (display or text).strip(), quick=quick)
        self.turn_failed = False
        self.event_failed = False
        self.line.clear("error")
        self.line.clear("answer")
        if self.status_code == "no_input" and not self.no_input_card_done:
            self.no_input_card_done = True
            self._sync_status_views()
        self.scroll.add_card(card)
        if self.busy:
            card.set_queued()
            self.queue.append(card)
            self.line.set("confirm", LineMessage(texts.QUEUED_LINE), timeout_ms=4000)
        else:
            self._send(card)
        self._update_save_links()
        self._sync_seal()
        return True

    def _send(self, card: TurnCard) -> None:
        card.set_pending()
        self.current = card
        self._sync_busy()
        if self.control is not None:
            self.control.ask(card.prompt)
        # bez rdzenia (jeszcze się wczytuje) pytanie czeka; wyśle je attach_control

    def core_failed(self) -> None:
        """Rdzeń nie wstał (szczegóły w logu): jedna linijka z tym, co zrobić."""
        self.turn_failed = True
        self.line.set("error", LineMessage(texts.CORE_FAILED, pinned=True))
        self._sync_seal()

    def attach_control(self, control: AgentControl, auto_events: bool | None = None) -> None:
        """Podłącza rdzeń wczytany w tle (po ``runtime.start``). To, co gracz zrobił w czasie wczytywania —
        klucz, przełącznik wydarzeń, pytanie — idzie teraz, w tej kolejności."""
        self.control = control
        self.loading_control = None
        key, self._pending_key = self._pending_key, None
        if key:
            control.save_api_key(key)
        if self._auto_events_pending:
            self._auto_events_pending = False
            control.set_auto_events(self.auto_events)   # gracz przełączył w trakcie startu: jego wybór wygrywa
        elif auto_events is not None:
            self.set_auto_events_initial(auto_events)
        card = self.current
        if card is not None and card.state == PENDING:
            control.ask(card.prompt)

    def _dispatch_next(self) -> None:
        self.awaiting_dispatch = False
        if self.busy or not self.queue:
            return
        self._send(self.queue.pop(0))

    def _bounced(self) -> None:
        """Rdzeń odrzucił pytanie (BUSY_TEXT): z powrotem na początek kolejki, ponowienie maks. co 1 s."""
        card = self.current
        if card is None or card.state != PENDING:
            return
        card.set_queued()
        self.queue.insert(0, card)
        self.current = None
        self.bounce_timer.start()
        self._sync_busy()

    def _remove_from_queue(self, card: TurnCard) -> None:
        if card in self.queue:
            self.queue.remove(card)
        if card in self.scroll.cards:
            self.scroll.cards.remove(card)
        discard(card)
        self.scroll.request_fit()

    def resend(self, card: TurnCard) -> None:
        """„Wyślij jeszcze raz”: zdjęte z kolejki wraca w tej samej karcie, nieudane/zatrzymane → nowa tura."""
        if card.state == UNSENT:
            if self.busy:
                if len(self.queue) >= MAX_QUEUE:
                    self.scroll.show_hint(texts.QUEUE_FULL, ms=4000)
                    return
                card.set_queued()
                self.queue.append(card)
            else:
                self._send(card)
            return
        self.submit(card.prompt, card.display, quick=card.quick)

    def _flush_queue(self) -> None:
        for card in self.queue:
            card.set_unsent()
        self.queue.clear()
        self.dispatch_timer.stop()
        self.bounce_timer.stop()
        self.awaiting_dispatch = False

    def stop(self) -> None:
        if not self.busy and not self.queue:
            return
        self._flush_queue()
        if not self.busy:
            return
        if self.control is not None:
            self.control.stop()
        self.stopping = True
        self.current.mark_stopping()
        self.line.clear("progress")
        self.line.set("stopping", LineMessage(texts.STOPPING))
        if self.current.state == PENDING:
            self.pending_stop_timer.start()

    def _pending_stop_expired(self) -> None:
        """Zatrzymanie, zanim rdzeń zaczął turę: tury nie będzie, karta wraca do „Nie wysłane”."""
        card = self.current
        if card is not None and card.state == PENDING:
            card.set_unsent()
            self.current = None
            self.stopping = False
            self.line.clear("stopping")
            self._sync_busy()

    def new_conversation(self) -> None:
        if self.control is not None:
            self.control.new_conversation()
        self._flush_queue()
        for card in self.scroll.cards:
            card.set_dimmed()
        self.scroll.add_separator(texts.NEW_CONVERSATION_DONE)
        self.line.clear("answer")
        self.line.clear("error")

    def _update_save_links(self) -> None:
        last = next((c for c in reversed(self.scroll.cards) if c.state == FINISHED and not c.dimmed), None)
        for card in self.scroll.cards:
            if card.state in (QUEUED, UNSENT, PENDING, RUNNING):
                continue
            card.show_save_link(card is last)

    # ------------------------------------------------------------------ pole i przyciski

    def on_ask_clicked(self) -> None:
        if self.status_code == "no_key" and not self._key_grace():
            self.show_key_card()
            return
        if not self.scroll_open or self.scroll.view != CONVERSATION:
            self.open_scroll(CONVERSATION, focus=True)
            return
        text = self.scroll.field.toPlainText()
        if text.strip():
            self._on_field_submitted(text)
        else:
            self._focus_field()
            self.scroll.show_hint(texts.EMPTY_CLICK_HINT, ms=3000, flash=True)

    def _on_field_submitted(self, text: str) -> None:
        if not text.strip():
            self.scroll.show_hint(texts.EMPTY_CLICK_HINT, ms=3000, flash=True)
            return
        found, key = key_in_question(text)
        if found != "none":
            # klucz nie idzie do modelu ani do karty rozmowy; pole czyścimy, żeby nie leżał na ekranie
            self.scroll.field.clear()
            if found == "key":
                self._handle_key(key, "paste", "field")
            else:
                self.scroll.show_hint(texts.KEY_IN_QUESTION, ms=8000, flash=True)
            return
        if self.submit(text):
            self.scroll.field.clear()
            self._return_focus()

    def _on_quick(self, action: QuickAction) -> None:
        if self.submit(action.prompt, action.label, quick=True):
            self._return_focus()

    def _on_ribbon_hover(self) -> None:
        if self.line_collapsed:
            self.line_collapsed = False
            self._apply_line()
            self.collapse_timer.start(3000)

    # ================================================================== zwój

    def open_scroll(self, view: str = CONVERSATION, focus: bool = False, card: TurnCard | None = None) -> None:
        if self.status_code == "no_key" and not self.key_later and not self._key_grace():
            self.show_key_card()
            return
        was_open = self.scroll_open
        self.scroll_open = True
        self.scroll.show_view(view)
        if view == CONVERSATION:
            self.line.clear("answer")
            self.line.clear("error")
        if view == JOURNAL:
            self.unseen_events = 0
            self.ribbon.seal.set_badge(0)
            self.line.clear("events")
        self._sync_fix_card()
        self._apply_visibility()
        self._place()
        if not was_open and self.animations and self.scroll.isVisible():
            self._fade_in()
        if card is not None:
            self.scroll.scroll_to_card(card)
        elif view == CONVERSATION:
            self.scroll.conversation.scroll_to_bottom()
        if focus:
            self._focus_field()

    def close_scroll(self) -> None:
        if not self.scroll_open:
            return
        self.scroll_open = False
        self.scroll.hide()
        self._sync_fix_card()
        self._apply_visibility()
        self._return_focus()

    def open_journal(self) -> None:
        self.open_scroll(JOURNAL)

    def open_settings(self, section: str = "", focus_key: bool = False) -> None:
        self._refresh_key_status()
        self.open_scroll(SETTINGS)
        sv = self.scroll.settings_view
        anchor = {"keys": sv.keys_anchor, "quick": sv.quick_anchor}.get(section)
        if anchor is not None:
            QTimer.singleShot(0, lambda: self.scroll.settings.ensureWidgetVisible(anchor, 0, 0))
        if focus_key:
            self._activate(self.scroll)
            sv.focus_key_field()

    def _fade_in(self) -> None:
        self.scroll.setWindowOpacity(0.0)
        anim = QPropertyAnimation(self.scroll, b"windowOpacity", self)
        anim.setDuration(140)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.start()
        self._fade = anim

    def _focus_field(self) -> None:
        self._activate(self.scroll)
        self.scroll.field.setFocus()

    def _activate(self, window) -> None:
        window.raise_()
        window.activateWindow()
        win32.set_foreground(int(window.winId()))

    def _return_focus(self) -> None:
        if self.game_hwnd:
            win32.set_foreground(self.game_hwnd)

    # ================================================================== linia zmian

    def _render_line(self) -> None:
        msg = self.line.current()
        self.ribbon.line.show_message(msg, flash_allowed=self.animations)
        key = (self.line.current_slot(), msg.text if msg else "")
        if key == self._last_line_key:
            return   # ten sam komunikat (np. tylko „2 min temu” → „3 min temu”): linia nie wraca
        self._last_line_key = key
        self.line_collapsed = False
        self._apply_line()
        self.collapse_timer.start(COLLAPSE_MS)

    def _apply_line(self) -> None:
        want = self._line_wanted()
        if want != self.ribbon.line_visible:
            self.ribbon.set_line_visible(want)
            self._place()

    def _line_wanted(self) -> bool:
        """Gdy widać kartę naprawy, a linia nie ma nic ważniejszego niż „Gotowy”/„Ostatnio”, linia
        znika — „Gotowy” pod kartą „Uruchom EU4” byłby sprzeczny."""
        if self.line_collapsed:
            return False
        if self.fix.isVisible() and self.line.current_slot() in (None, "recent") and not self.busy:
            return False
        return True

    def _collapse_line(self) -> None:
        if self.line.pinned() or self.busy or self.stopping:
            return
        self.line_collapsed = True
        self._apply_line()

    def _on_line_clicked(self) -> None:
        msg = self.line.current()
        if msg is not None and msg.on_click is not None:
            msg.on_click()
        else:
            self.open_journal()

    def _on_line_link(self) -> None:
        msg = self.line.current()
        if msg is not None and msg.on_link is not None:
            msg.on_link()

    def _journal(self, item: JournalItem) -> None:
        self.scroll.journal_view.add(item)
        self.last_entry_text = item.entry.text_pl
        self.last_entry_at = time.monotonic()
        self._refresh_recent()

    def _refresh_recent(self) -> None:
        if not self.last_entry_text:
            return
        ago = texts.ago(time.monotonic() - self.last_entry_at)
        current = self.line.get("recent")
        text = self.last_entry_text   # „Otworzyłem … · 2 min temu” mówi samo; „Ostatnio:” zjadało treść
        suffix = f" · {ago} ›"   # czas zostaje widoczny, ucinamy tylko treść wpisu
        if current is None or current.text != text or current.suffix != suffix:
            self.line.set("recent", LineMessage(text, suffix=suffix, on_click=self.open_journal))

    def _link_opened(self, _url: str) -> None:
        self.line.set("confirm", LineMessage(texts.LINK_OPENED), timeout_ms=5000)

    def _open_link(self, url: str) -> None:
        if open_external(url):
            self._link_opened(url)

    # ================================================================== wydarzenia: przełącznik

    def _set_toggles(self, value: bool) -> None:
        for toggle in (self.ribbon.toggle, self.scroll.settings_view.toggle):
            toggle.setChecked(value)
        self.scroll.journal_view.set_auto_events(value)

    def set_auto_events_initial(self, value: bool) -> None:
        """Wartość zapamiętana przez rdzeń (Settings.auto_events), bez komunikatu i bez wołania rdzenia."""
        self.auto_events = value
        self._set_toggles(value)

    def set_auto_events(self, value: bool, undo: bool = True) -> None:
        previous = self.auto_events
        self.auto_events = value
        self._set_toggles(value)
        if self.control is not None:
            self.control.set_auto_events(value)
        else:
            self._auto_events_pending = True   # rdzeń się wczytuje: attach_control przekaże wybór
        text = texts.EVENTS_ON if value else texts.EVENTS_OFF
        self.line.set("confirm", LineMessage(text + " ·", link=texts.UNDO if undo else "",
                                             on_link=lambda: self.set_auto_events(previous)),
                      timeout_ms=CONFIRM_MS)

    # ================================================================== klucze

    def _key_grace(self) -> bool:
        return time.monotonic() - self.key_saved_at < KEY_GRACE_S

    def show_key_card(self) -> None:
        self.key_later = False
        self.line.clear("game")
        self._apply_visibility()
        self._place()
        if self.key.isVisible():
            self._activate(self.key)
            self.key.field.setFocus()
            self.key.start_watching()

    def _key_later(self) -> None:
        self.key_later = True
        self.key.stop_watching()
        self._sync_status_views()
        self._return_focus()

    def _open_key_page(self) -> None:
        open_external(texts.KEY_PAGE_URL)
        self.key.show_status(texts.KEY_PAGE_OPENED)
        self._place()

    def _handle_key(self, key: str, source: str, where: str) -> None:
        """Rozpoznaje klucz i zapisuje go. Klucza nigdy nie pokazujemy ani nie logujemy."""
        kind = classify_key(key)
        if where == "card":
            show = self.key.show_status
        elif where == "field":   # klucz wklejony w pole pytania: wynik pod polem
            def show(text: str, error: bool = False) -> None:
                self.scroll.show_hint(text, ms=8000, flash=error)
        else:
            show = self.scroll.settings_view.show_key_result
        if kind in ("empty", "unknown"):
            if where == "card" and source == "auto":
                return
            empty_clip = kind == "empty" and source == "clipboard"
            show(texts.KEY_NO_CLIPBOARD if (where == "card" or empty_clip) else texts.KEY_UNKNOWN, True)
        elif kind == "anthropic_truncated":
            show(texts.KEY_TRUNCATED.format(n=len(key)), True)
        elif kind == "anthropic":
            if self.control is not None:
                self.control.save_api_key(key)
            else:
                self._pending_key = key   # rdzeń się wczytuje: attach_control zapisze klucz
            log.info("Klucz zapisany, długość %d", len(key))
            self.key_saved_at = time.monotonic()
            self.key_later = False
            if self.status_code == "no_key":
                self.status_code = None
                self._sync_status_views()
            if where == "card":
                self.key.show_status("")
                self.key.stop_watching()
                self._apply_visibility()
                self.open_scroll(CONVERSATION, focus=True)
                self.scroll.show_hint(texts.KEY_SAVED_START, ms=8000)
            else:
                show(texts.MAIN_KEY_SAVED_MSG, False)
                self._refresh_key_status(main_saved=True)
                card = self.failed_for_key
                self.turn_failed = False
                self.line.clear("error")
                self._sync_seal()
                if card is not None:
                    self.failed_for_key = None
                    self.line.set("confirm", LineMessage(texts.KEY_SAVED_RESEND + " ·", link=texts.RESEND,
                                                         on_link=lambda c=card: self.resend(c)),
                                  timeout_ms=15000)
        else:   # openai / gemini
            name = community_credentials.LABELS[kind]
            try:
                community_credentials.save_key(kind, key)
            except Exception:  # noqa: BLE001 - keyring niedostępny
                log.exception("Nie można zapisać klucza %s", name)
                show(texts.KEY_STORE_FAILED, True)
                return
            log.info("Klucz %s zapisany, długość %d", name, len(key))
            if where == "card":
                show(texts.KEY_COMMUNITY_ON_START, False)
            else:
                show(texts.COMMUNITY_KEY_SAVED.format(name=name), False)
                self._refresh_key_status()
        self._place()

    def _refresh_key_status(self, main_saved: bool | None = None) -> None:
        if main_saved is None:
            main_saved = self.status_code != "no_key"
        community = {}
        for provider in ("openai", "gemini"):
            try:
                community[provider] = community_credentials.load_key(provider) is not None
            except Exception:  # noqa: BLE001
                community[provider] = False
        self.scroll.settings_view.set_key_status(main_saved, community)

    def _delete_community_key(self, provider: str) -> None:
        try:
            community_credentials.delete_key(provider)
        except Exception:  # noqa: BLE001
            log.exception("Nie można usunąć klucza %s", provider)
        self._refresh_key_status()
        self.scroll.settings_view.show_key_result(
            texts.KEY_REMOVED.format(name=community_credentials.LABELS[provider]))

    def _on_lock_mouse(self, checked: bool) -> None:
        self.ui_settings.lock_mouse = checked
        if not self.ui_settings.save(self.ui_settings_path):
            self.line.set("confirm", LineMessage(texts.SETTINGS_SAVE_FAILED), timeout_ms=CONFIRM_MS)

    # ================================================================== szybkie akcje

    def _refresh_quick(self) -> None:
        self.scroll.set_quick_actions(list(self.quick.items))
        self.scroll.settings_view.set_quick_actions(list(self.quick.items))

    def _quick_full(self, label: str | None = None) -> bool:
        if label is not None and any(a.label == label for a in self.quick.items):
            return False
        return len(self.quick.items) >= MAX_ACTIONS

    def _on_save_link(self, card: TurnCard) -> None:
        if self._quick_full():
            card.show_save_note("", texts.BUTTONS_FULL, "settings")
            return
        card.open_name_editor()

    def _save_as_button(self, card: TurnCard, label: str) -> None:
        if self._quick_full(label):
            card.show_save_note("", texts.BUTTONS_FULL, "settings")
            return
        try:
            action = self.quick.add(label, card.prompt)
        except OSError:
            log.exception("Nie można zapisać szybkiej akcji")
            self.line.set("confirm", LineMessage(texts.SETTINGS_SAVE_FAILED), timeout_ms=CONFIRM_MS)
            return
        self.last_saved = (card, action.label)
        self._refresh_quick()
        card.show_save_note(texts.BUTTON_ADDED.format(label=action.label) + " ·", texts.UNDO, "undo")
        QTimer.singleShot(CONFIRM_MS, card, lambda: card.show_save_note("", "", ""))

    def _undo_save(self, card: TurnCard) -> None:
        if self.last_saved and self.last_saved[0] is card:
            self.quick.remove(self.last_saved[1])
            self.last_saved = None
            self._refresh_quick()
        card.show_save_link(True)

    def _remove_quick(self, label: str) -> None:
        index = next((i for i, a in enumerate(self.quick.items) if a.label == label), None)
        removed = self.quick.remove(label)
        if removed is None or index is None:
            return
        self.removed_quick = (removed, index)
        self._refresh_quick()
        self.scroll.settings_view.show_quick_note(texts.QUICK_REMOVED.format(label=removed.label) + " ·", undo=True)

    def _undo_remove_quick(self) -> None:
        if self.removed_quick is None:
            return
        action, index = self.removed_quick
        self.removed_quick = None
        if len(self.quick.items) < MAX_ACTIONS:
            self.quick.restore(action, index)
        self._refresh_quick()
        self.scroll.settings_view.show_quick_note("", ms=1)

    def _restore_quick(self) -> None:
        missing = [(i, a) for i, a in enumerate(UI_DEFAULT_ACTIONS)
                   if not any(x.label == a.label for x in self.quick.items)]
        if not missing:
            self.scroll.settings_view.show_quick_note(texts.QUICK_ALL_THERE)
            return
        added = 0
        for index, action in missing:
            if len(self.quick.items) >= MAX_ACTIONS:
                break
            self.quick.restore(action, index)
            added += 1
        self._refresh_quick()
        if added == 0:
            self.scroll.settings_view.show_quick_note(texts.QUICK_NO_ROOM)
        else:
            self.scroll.settings_view.show_quick_note(
                texts.QUICK_RESTORED.format(n=added, word=texts.buttons_word(added)))

    # ================================================================== sugestie Google

    def show_search_suggestions(self, turn_id: int, html: list[str]) -> None:
        """Dla rdzenia: widżety Google dla tury. Bezpieczne z dowolnego wątku; puste → rząd ukryty."""
        self.bridge.push_suggestions(turn_id, list(html or []))

    def _apply_suggestions(self, turn_id: int, html: list) -> None:
        card = self.cards_by_id.get(turn_id)
        if card is not None:
            card.set_suggestions([str(h) for h in html])
            self.scroll.request_fit()

    # ================================================================== okna: położenie i widoczność

    def _work_area(self) -> tuple[int, int, int, int]:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return 0, 0, 1920, 1040
        g = screen.availableGeometry()
        return g.left(), g.top(), g.left() + g.width(), g.top() + g.height()

    def key_card_wanted(self) -> bool:
        return self.status_code == "no_key" and not self.key_later and not self._key_grace()

    def _apply_visibility(self) -> None:
        show = self.overlay_visible and not self.user_hidden
        key = show and self.key_card_wanted()
        ribbon = show and not key
        scroll = ribbon and self.scroll_open
        fix = ribbon and not self.scroll_open and self.fix_card_wanted()
        set_outlined(self.ribbon.ask, fix)
        for window, visible in ((self.ribbon, ribbon), (self.scroll, scroll), (self.fix, fix), (self.key, key)):
            if visible and not window.isVisible():
                window.show()
            elif not visible and window.isVisible():
                window.hide()
        if key:
            self.key.start_watching()
        self.ribbon.set_line_visible(self._line_wanted())
        self._place()

    def _place(self) -> None:
        layout = geometry.compute(self._game_client_logical(), self._work_area(), 1.0 / self._game_dpr())
        self.layout = layout
        on_top = layout.on_game
        for w in (self.ribbon, self.scroll, self.fix, self.key):
            if w.width() != layout.width:
                w.setFixedWidth(layout.width)
            w.set_on_top(on_top)
        r = layout.ribbon(self.ribbon.line_visible)
        self.ribbon.setGeometry(r.x, r.y, r.w, r.h)
        if self.scroll_open:
            wanted = self.scroll.desired_height()
            self.scroll.set_fits(wanted <= layout.scroll_max)
            s = layout.scroll(wanted)
            self.scroll.setGeometry(s.x, s.y, s.w, s.h)
        fix_h = max(geometry.FIX_H, self.fix.layout().totalHeightForWidth(layout.width))
        # Karta stoi 8 px nad wstęgą. Linia zmian pod kartą bywa schowana; przy stałym dole (B−188)
        # karta wisiała wtedy 40 px nad paskiem, oderwana od przycisku, którego dotyczy.
        fix_bottom = r.y - geometry.SCROLL_GAP   # = scroll_bottom, gdy linia widoczna
        self.fix.setGeometry(layout.x, fix_bottom - fix_h, layout.width, fix_h)
        key_h = max(geometry.KEY_H, self.key.layout().totalHeightForWidth(layout.width))
        self.key.setGeometry(layout.x, layout.key.bottom - key_h, layout.width, key_h)

    def _game_client_logical(self) -> tuple[int, int, int, int] | None:
        if self.game_client is None:
            return None
        left, top, right, bottom = self.game_client
        for screen in QGuiApplication.screens():
            g = screen.geometry()
            dpr = screen.devicePixelRatio() or 1.0
            nw, nh = g.width() * dpr, g.height() * dpr
            if g.x() <= left < g.x() + nw and g.y() <= top < g.y() + nh:
                def tx(v: int, origin: int) -> int:
                    return int(origin + (v - origin) / dpr)
                return tx(left, g.x()), tx(top, g.y()), tx(right, g.x()), tx(bottom, g.y())
        return self.game_client

    def _game_dpr(self) -> float:
        """devicePixelRatio monitora z grą (1.25/1.5 przy skalowaniu Windows); bez gry 1.0."""
        if self.game_client is None:
            return 1.0
        left, top = self.game_client[0], self.game_client[1]
        for screen in QGuiApplication.screens():
            g = screen.geometry()
            dpr = screen.devicePixelRatio() or 1.0
            if g.x() <= left < g.x() + g.width() * dpr and g.y() <= top < g.y() + g.height() * dpr:
                return dpr
        return 1.0

    def _poll_game_window(self) -> None:
        if not self.game_hwnd or win32.client_rect(self.game_hwnd) is None:
            self.game_hwnd = win32.find_game_window() or 0
        client = win32.client_rect(self.game_hwnd) if self.game_hwnd else None
        if client is not None and client[2] - client[0] < win32.MIN_GAME_CLIENT_W:
            client = None
        fg = win32.foreground_window()
        if self.game_hwnd:
            ok = (not win32.is_minimized(self.game_hwnd)) and (
                win32.same_window(fg, self.game_hwnd) or win32.is_own_window(fg))
        else:
            ok = True
        moved = client != self.game_client
        self.game_client = client
        if ok != self.foreground_ok:
            self.foreground_ok = ok
            self.overlay_visible = ok
            self._apply_visibility()
            self._sync_hotkeys()
            if ok and self.away_events:
                n, self.away_events = self.away_events, 0
                self.line.set("events", LineMessage(texts.EVENT_AWAY.format(n=n).removesuffix(" ›"), suffix=" ›",
                                                    pinned=True, on_click=self.open_journal))
        elif moved:
            self._place()

    def show_overlay(self) -> None:
        self.user_hidden = False
        self._apply_visibility()

    def hide_overlay(self) -> None:
        self.user_hidden = True
        self._apply_visibility()

    def start(self) -> None:
        """Pierwsze pokazanie okien (po podłączeniu rdzenia)."""
        if self.track_game:
            self._poll_game_window()
        self._sync_status_views()
        self._sync_hotkeys()
        self._apply_visibility()
        if win32.native() and self.tray is not None and win32.game_is_exclusive_fullscreen():
            self.tray.showMessage(texts.APP_NAME, texts.FULLSCREEN_NOTICE, QSystemTrayIcon.MessageIcon.Information,
                                  10_000)

    # ================================================================== skróty

    def _sync_hotkeys(self) -> None:
        if not self.hotkeys.available:
            return
        active = self.foreground_ok and not self.user_hidden
        if active:
            if not self.hotkeys.is_registered(HOTKEY_ASK) and not self.hotkey_ask_taken:
                if not self.hotkeys.register(HOTKEY_ASK, "A"):
                    self.hotkey_ask_taken = True
                    self.ribbon.ask.set_hint("")
                    self.line.set("confirm", LineMessage(texts.HOTKEY_TAKEN), timeout_ms=CONFIRM_MS)
        else:
            self.hotkeys.unregister(HOTKEY_ASK)
        if active and self.busy:
            if not self.hotkeys.is_registered(HOTKEY_STOP) and not self.hotkey_stop_taken:
                if not self.hotkeys.register(HOTKEY_STOP, "X"):
                    self.hotkey_stop_taken = True
                    self.scroll.settings_view.set_stop_hotkey_taken(True)
                    if self.current is not None:
                        self.current.set_stop_hint(False)
        else:
            self.hotkeys.unregister(HOTKEY_STOP)

    def _on_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_STOP:
            self.stop()
        elif hotkey_id == HOTKEY_ASK:
            self.on_hotkey_ask()

    def on_hotkey_ask(self) -> None:
        """Ctrl+Shift+A: otwiera pole albo zwija zwój. Nigdy nie zatrzymuje pracy."""
        if self.key_card_wanted() or (self.status_code == "no_key" and self.key_later):
            self.show_key_card()
        elif self.scroll_open:
            self.close_scroll()
        else:
            self.open_scroll(CONVERSATION, focus=True)

    # ================================================================== zasobnik i zamykanie

    def _make_tray(self) -> None:
        self.tray = QSystemTrayIcon(seal_icon(), self)
        self.tray.setToolTip(texts.APP_NAME)
        menu = QMenu()
        menu.addAction(texts.TRAY_SHOW, self.show_overlay)
        menu.addAction(texts.TRAY_HIDE, self.hide_overlay)
        menu.addAction(texts.TRAY_SETTINGS, lambda: (self.show_overlay(), self.open_settings()))
        menu.addSeparator()
        menu.addAction(texts.TRAY_QUIT, self.quit_requested.emit)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self.show_overlay() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    def shutdown(self) -> None:
        """Wyrejestrowanie skrótów i zamknięcie rdzenia (AgentControl.shutdown)."""
        self.window_timer.stop()
        self.hotkeys.unregister_all()
        self.key.stop_watching()
        if self.tray is not None:
            self.tray.hide()
        for w in (self.ribbon, self.scroll, self.fix, self.key):
            w.hide()
        self._pending_key = None
        # rdzeń podłączony albo dopiero startujący (zamknięcie w czasie „Uruchamiam się…”)
        control = self.control or self.loading_control
        self.control = self.loading_control = None   # drugi shutdown nic już nie robi
        if control is not None:
            try:
                control.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("Zamykanie rdzenia nie powiodło się")

    # ------------------------------------------------------------------ do testów i zrzutów

    def windows(self) -> dict[str, object]:
        return {"ribbon": self.ribbon, "scroll": self.scroll, "fix": self.fix, "key": self.key}

    def visible_windows(self) -> list[str]:
        return [name for name, w in self.windows().items() if w.isVisible()]

