"""Koordynator UI: okna, stany 1–15, kolejka pytań, skróty, zasobnik (docs/ux-spec.md).

UI rozmawia z rdzeniem wyłącznie przez ``AgentControl``, a zdarzenia dostaje przez ``EventBridge.sink`` —
zawsze w wątku Qt.
"""

from __future__ import annotations

import logging
import sys
import time
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QPropertyAnimation, QRect, QStandardPaths, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QGuiApplication, QIcon, QPainter, QPixmap, QTextCursor
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from shiboken6 import isValid

from eu4_supporter import credentials, talk_log, tester
from eu4_supporter.community import credentials as community_credentials
from eu4_supporter.config import tester_mode
from eu4_supporter.consent import consent
from eu4_supporter.contracts import (
    ActionDone, AgentControl, AnswerDelta, ConversationReset, GameStatus, MemoryChanged, MemoryNote, Progress,
    ProposalClosed, ProposalShown, Reminder, Spoken, StatusChanged, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)
from eu4_supporter.quick_actions import DEFAULT_ACTIONS, MAX_ACTIONS, QuickAction, QuickActions
from eu4_supporter.ui import geometry, texts, theme, win32
from eu4_supporter.ui.bridge import EventBridge
from eu4_supporter.ui.cards import FixCard, KeyCard
from eu4_supporter.ui.keys import classify_key, key_in_question
from eu4_supporter.ui.line import ChangeLine, LineMessage
from eu4_supporter.ui.ribbon import Ribbon
from eu4_supporter.ui.scroll import CONVERSATION, SETTINGS, ScrollWindow
from eu4_supporter.ui.settings import UiSettings, valid_stop_key
from eu4_supporter.ui.speech import Speaker
from eu4_supporter.ui.rating import NoteBox, Review
from eu4_supporter.ui.turn import FINISHED, PENDING, QUEUED, RUNNING, UNSENT, TurnCard
from eu4_supporter.ui.views import KEY_NAMES
from eu4_supporter.ui.voice import VoiceInput
from eu4_supporter.ui.widgets import discard, open_external, set_outlined
from eu4_supporter.voice import BAD_KEY

log = logging.getLogger("eu4_supporter.ui")

MAX_QUEUE = 5
BAR_TEXT = 900        # tyle znaków nad paskiem mieści się jeszcze na małym ekranie; głos i rozmowa mają całość
DISPATCH_DELAY_MS = 800
BOUNCE_RETRY_MS = 1000
COLLAPSE_MS = 8_000          # po tylu ms bez zmian zostaje sam mały pasek
COLLAPSE_ANSWER_MS = 30_000
THINKING_MS = 2000
NO_INPUT_CARD_MS = 15_000
CONFIRM_MS = 8000
REMINDER_MS = 60_000
KEY_GRACE_S = 5.0
PENDING_STOP_MS = 2000
WINDOW_POLL_MS = 500

HOTKEY_ASK = 0xA51
HOTKEY_STOP = 0xA52
HOTKEY_VOICE = 0xA53
VOICE_KEY = "F8"   # wolny w EU4 (interface/*.gui 1.37.5) i ten sam co w dawnej Lunie
VOICE_POLL_MS = 30
HOLD_S = 0.5       # dłużej wciśnięty F8 to „trzymam i mówię”, krócej: stuknięcie
VOICE_WARM_UP_MS = 3000

FALLBACK_BUSY_TEXT = "Supporter jeszcze pracuje. Poczekaj albo go zatrzymaj."


def busy_text() -> str:
    """``runtime.BUSY_TEXT``, jeśli rdzeń jest już wczytany. UI nigdy sam go nie importuje: import
    rdzenia (anthropic) trwa kilka sekund i zamroziłby okna."""
    runtime = sys.modules.get("eu4_supporter.runtime")
    return getattr(runtime, "BUSY_TEXT", FALLBACK_BUSY_TEXT)


# Domyślne szybkie akcje UI (docs/ux-spec.md, stan 14). „Co teraz?” bierzemy z rdzenia.
UI_DEFAULT_ACTIONS = (
    QuickAction(
        "Co wybrać?",
        "Stoję przed wyborem w grze: wydarzenie albo okno, które mam teraz otwarte. Sprawdź, jakie mam opcje, "
        "i napisz krótko, którą wybrać i dlaczego.",
    ),
    QuickAction(
        "Którego doradcę?",
        "Sprawdź kandydatów na doradców w wolnych miejscach mojego dworu i napisz krótko, których zatrudnić "
        "i dlaczego. Gdy nie ma wolnych miejsc, powiedz, czy warto kogoś wymienić.",
    ),
    next((a for a in DEFAULT_ACTIONS if a.label == "Co teraz?"), DEFAULT_ACTIONS[0]),
)

GAME_CODES = ("no_game", "menu", "no_input", "suspended", "unsupported")
OPENAI_PAGE = "https://platform.openai.com/api-keys"
ERROR_CODES = ("offline", "api_error")
FIX_CARDS = {   # kod → (przycisk, kolor paska)
    "no_game": (texts.RECONNECT, theme.NOGAME),
    "no_input": (texts.RECONNECT, theme.AMBER),
    "suspended": (texts.RECONNECT, theme.AMBER),
    "unsupported": ("", theme.AMBER),
    "offline": (texts.RETRY, theme.ERROR),
    "api_error": (texts.RETRY, theme.ERROR),
}


# Początki domyślnych poleceń z czasów, gdy Supporter sam zmieniał grę. Gracz, który ich nie przerobił,
# dostaje w to miejsce obecne domyślne; własnych przycisków nie ruszamy.
OLD_DEFAULTS = {"Ustaw kraj": "Ustaw mój kraj na start gry:", "Co byś wybrał?": "W grze jest otwarte wydarzenie."}
# „Podaj 3 rzeczy” kazało dopychać listę błahostkami, gdy ważna była jedna. Podmieniamy na miejscu.
OLD_WHAT_NOW = "Sprawdź moją sytuację w grze i podaj 3 najważniejsze rzeczy"


def _replace_old_defaults(store: QuickActions) -> None:
    what_now = UI_DEFAULT_ACTIONS[-1]
    for position, action in enumerate(list(store.items)):
        if action.label == what_now.label and action.prompt.startswith(OLD_WHAT_NOW):
            store.remove(action.label)
            store.restore(what_now, position)
    old = [a for a in store.items if a.prompt.startswith(OLD_DEFAULTS.get(a.label, "\0"))]
    if not old:
        return
    for action in old:
        store.remove(action.label)
    for position, action in enumerate(UI_DEFAULT_ACTIONS[:len(old)]):
        store.restore(action, position)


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
    else:
        try:
            _replace_old_defaults(store)
        except OSError:
            log.exception("Nie można podmienić starych szybkich akcji")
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


def _corners(rect: QRect) -> tuple[int, int, int, int]:
    return rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height()


class MainWindow(QObject):
    """Całe UI Supportera. ``sink`` przekaż do ``SupporterRuntime(sink)``."""

    quit_requested = Signal()

    def __init__(
        self,
        control: AgentControl | None = None,
        *,
        quick_actions: QuickActions | None = None,
        ui_settings_path: Path | None = None,
        tray: bool = True,
        track_game: bool = True,
        voice: VoiceInput | None = None,
        speaker: Speaker | None = None,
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
        self.heard_card: TurnCard | None = None   # ostatnie pytanie głosem
        self.heard_text = ""
        self.answer_card: TurnCard | None = None  # czyja odpowiedź stoi nad linią
        self.proposal: ProposalShown | None = None   # zmiany w grze czekające na zgodę
        self.voice_proposal: int | None = None    # którą kartę zgody było widać, gdy gracz zaczął mówić
        self.turn_failed = False
        self.stopping = False
        self.scroll_open = False
        self.rows_width = 0               # dla jakiej szerokości policzone są rzędy nad linią
        self.folded = False               # „Zwiń”: sam mały pasek, dopóki gracz go nie rozwinie
        self.key_later = False
        self.key_saved_at = 0.0
        self.hidden_codes: set[str] = set()
        self.no_input_card_done = False
        self.overlay_visible = True       # zasobnik „Ukryj” albo gra w tle → False
        self.user_hidden = False
        self.foreground_ok = True
        self.awaiting_dispatch = False
        self.failed_for_key: TurnCard | None = None
        self.dead_keys: set[str] = set()   # zapisane, ale odrzucone przez dostawcę przy starcie
        self.dead_line: LineMessage | None = None
        self.key_checker = None   # KeyChecker z app.py; bez niego klucze zapisujemy bez pytania dostawcy
        # rdzeń wczytywany w tle: utworzony, ale jeszcze nie po ``start`` (zamknięcie musi go też zamknąć)
        self.loading_control: AgentControl | None = None
        self._pending_key: str | None = None        # klucz wklejony w czasie wczytywania (tylko w pamięci)
        self.hotkey_ask_taken = False
        self.hotkey_stop_taken = False
        self._stop_key_checked = False
        self.stop_key_line: LineMessage | None = None
        self.missed: QWidget | None = None        # pierwsze przypomnienie, którego nie było widać nad paskiem
        self.saying = "answer"                    # co Supporter mówi: "answer" albo "reminder"
        self.hotkey_voice_taken = False
        self.voice = voice                # None: bez pytań głosem (testy)
        self.speaker = speaker
        self.voice_ready = False          # jest klucz OpenAI
        self.voice_state = ""             # "" | "listening" | "writing"
        self.voice_held_since = 0.0
        self.note_box: NoteBox | None = None   # nagranie idzie do tej notatki, a nie do Supportera
        self.export_waits = False              # „spakuj” kliknięte, zanim podyktowana notatka się zapisała
        self.drag_from: dict[object, QPoint] = {}   # gdzie stały okna, gdy gracz złapał pasek; puste: nie ciągnie
        self.voice_window_ok = True       # na wierzchu gra albo my: F8 nie zabieramy innym programom
        self.game_hwnd = 0
        self.game_pid = 0                 # niezerowy, dopóki proces gry działa, także bez okna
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

        # zegary
        self.dispatch_timer = self._timer(DISPATCH_DELAY_MS, self._dispatch_next)
        self.bounce_timer = self._timer(BOUNCE_RETRY_MS, self._dispatch_next)
        self.collapse_timer = self._timer(COLLAPSE_MS, self._collapse_line)
        self.thinking_timer = self._timer(THINKING_MS, self._thinking)
        self.no_input_timer = self._timer(NO_INPUT_CARD_MS, self._no_input_card_expired)
        self.pending_stop_timer = self._timer(PENDING_STOP_MS, self._pending_stop_expired)
        self.line.set("recent", LineMessage(texts.STARTING, on_click=self.on_ask_clicked))

        # gra, skróty, zasobnik
        self.hotkeys = win32.GlobalHotkeys(self._on_hotkey)
        self.voice_timer = QTimer(self)
        self.voice_timer.setInterval(VOICE_POLL_MS)
        self.voice_timer.timeout.connect(self._voice_poll)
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
        r.ask_clicked.connect(self.on_ask_button)
        r.seal_clicked.connect(self.on_seal_clicked)
        r.fold_clicked.connect(self.fold)
        r.drag_started.connect(self._on_drag_started)
        r.dragged.connect(self._on_dragged)
        r.drag_ended.connect(self._on_drag_ended)
        r.line.text_clicked.connect(self._on_line_clicked)
        r.line.link_clicked.connect(self._on_line_link)
        r.heard.link_clicked.connect(self._fix_heard)
        r.heard.clicked.connect(self._on_line_clicked)
        r.memory.link_clicked.connect(lambda: self._undo_memory(self.answer_card))
        r.memory.clicked.connect(self._on_line_clicked)
        r.proposal.approved.connect(self._approve)
        r.proposal.declined.connect(self._decline)
        for answered in (r.proposal.approved, r.proposal.declined):
            answered.connect(lambda _id: self._return_focus())
        r.line.stop_clicked.connect(self.stop)

        s = self.scroll
        s.new_conversation_clicked.connect(self.new_conversation)
        s.settings_clicked.connect(self.open_settings)
        s.back_clicked.connect(lambda: self.open_scroll(CONVERSATION))
        s.submitted.connect(self._on_field_submitted)
        s.quick_clicked.connect(self._on_quick)
        s.escaped.connect(self.fold)
        s.height_wanted.connect(lambda _h: self._place())
        for handle in (s.header, s.title):   # za nagłówek rozmowy też można przeciągnąć
            handle.installEventFilter(r)

        sv = s.settings_view
        sv.read_aloud.setChecked(self.ui_settings.read_aloud)
        sv.read_aloud_changed.connect(self._on_read_aloud)
        sv.save_talks.setChecked(self.ui_settings.save_talks)
        sv.stop_key.set_key(self.ui_settings.stop_key)
        sv.stop_key.capture_started.connect(lambda: self._activate(self.scroll))
        sv.stop_key.chosen.connect(self._on_stop_key)
        sv.save_talks_changed.connect(self._on_save_talks)
        sv.talks_folder_requested.connect(self._open_talks)
        sv.talks_export_requested.connect(self._export_talks)
        self.scroll.size_clicked.connect(self._resize)
        self._sync_size()
        if sv.test_note is not None:
            sv.test_export_requested.connect(self._review_or_export)
            self._wire_review(sv.review)
            self._wire_note(sv.test_note, 0)
        sv.openai_page_requested.connect(lambda: open_external(OPENAI_PAGE))
        sv.key_entered.connect(lambda key, source: self._handle_key(key, source, "settings"))
        sv.key_page_requested.connect(lambda: self._open_link(texts.KEY_PAGE_URL))
        sv.delete_key_requested.connect(self._delete_community_key)
        sv.quick_remove_requested.connect(self._remove_quick)
        sv.quick_undo_requested.connect(self._undo_remove_quick)
        sv.quick_restore_requested.connect(self._restore_quick)
        sv.forget_requested.connect(lambda entry: self.control and self.control.forget(entry))
        sv.remember_requested.connect(lambda entry: self.control and self.control.remember(entry))

        self.fix.action_clicked.connect(self._on_fix_action)
        self.fix.fold_clicked.connect(self.fold)

        k = self.key
        k.open_page_clicked.connect(self._open_key_page)
        k.key_entered.connect(lambda key, source: self._handle_key(key, source, "card"))
        k.later_clicked.connect(self._key_later)

        if self.voice is not None:
            self.voice.heard.connect(self._on_voice_heard)
            self.voice.failed.connect(self._on_voice_failed)
            self.voice.over.connect(self._voice_finish)
            self.voice.level.connect(r.ask.push_level)
        if self.speaker is not None:
            self.speaker.started.connect(self._show_speech)
            self.speaker.finished.connect(self.hush)
            self.speaker.failed.connect(self._on_speech_failed)

        # Alt+F4 na oknie z fokusem = to samo, co jego „Zwiń”/„Później”
        s.close_requested.connect(self.fold)
        k.close_requested.connect(self._key_later)
        self.fix.close_requested.connect(self.fold)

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
            elif isinstance(event, Spoken):
                self._on_spoken(event)
            elif isinstance(event, TurnFinished):
                self._on_turn_finished(event)
            elif isinstance(event, TurnFailed):
                self._on_turn_failed(event)
            elif isinstance(event, TurnStopped):
                self._on_turn_stopped(event)
            elif isinstance(event, StatusChanged):
                self._on_status(event)
            elif isinstance(event, ProposalShown):
                self._on_proposal(event)
            elif isinstance(event, ProposalClosed):
                self._on_proposal_closed(event)
            elif isinstance(event, MemoryNote):
                self._on_memory_note(event)
            elif isinstance(event, MemoryChanged):
                self._on_memory_changed(event)
            elif isinstance(event, ConversationReset):
                self._on_reset(event)
            elif isinstance(event, Reminder):
                self._on_reminder(event)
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
        card.set_stop_hint(self._stop_hint())
        self.line.clear("answer")
        self.line.set("progress", LineMessage(texts.READING, on_click=lambda: self.open_scroll(CONVERSATION)))
        self.thinking_timer.start()
        self._sync_busy()
        if self._reads_aloud():
            self.speaker.prepare()
        if tester_mode() and card.own_view is None and card.approves is None:
            box = card.ask_own_view()
            self._wire_note(box, e.turn_id, "own_view")
            if not self.folded and not self.scroll_open:
                self.open_scroll(CONVERSATION)   # inaczej pole mignęłoby w zamkniętej rozmowie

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
        if card is not None and card is self.current and not self.stopping:
            self.line.set("progress", LineMessage(e.entry.text_pl, flash=self.animations,
                                                  on_click=lambda: self.open_scroll(CONVERSATION)))
            self.thinking_timer.start()

    def _on_turn_finished(self, e: TurnFinished) -> None:
        card = self._bind_card(e.turn_id, None)
        if card is None:
            return
        self.scroll.wait_for_note()   # zanim odpowiedź zmieni układ rozmowy
        card.finish(e.answer_markdown, e.sources, e.actions)
        self._turn_ended(card)
        if self.proposal is None and not self._conversation_open:
            if card.approves is not None:
                full = e.answer_markdown.replace("\n\n", "\n")   # co dokładnie zmieniłem, a nie samo „Zrobione”
            else:
                full = card.said or texts.shorten(card.verdict or card.answer, 400)
                full = full if len(full) <= BAR_TEXT else texts.shorten(full, BAR_TEXT)
            self._show_result("answer", card, LineMessage(texts.RATE_ANSWER if tester_mode() else texts.WHOLE_ANSWER, suffix=" ›", full=full))
        if self.speaking and self.line.get("answer") is not None:
            self._show_speech()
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
        if card is not None and self.proposal is not None and card.approves == self.proposal.id:
            # Nic się nie zaczęło (np. najpierw trzeba zatrzymać grę): to nie błąd, wraca karta zgody z uwagą.
            if not self.proposal.note:
                self.proposal = replace(self.proposal, note=e.message_pl)
            self._turn_ended(card)
            self._drop_card(card)
            return
        self.turn_failed = True
        if card is None:
            self.line.set("error", LineMessage(e.message_pl, pinned=True))
            self._sync_busy()
            return
        card.fail(e.message_pl)
        if card.is_key_error() and card.approves is None:
            self.failed_for_key = card
        self._turn_ended(card)
        if not self._conversation_open:
            self._show_result("error", card, LineMessage(e.message_pl, suffix=" ›"))

    def _on_turn_stopped(self, e: TurnStopped) -> None:
        card = self._bind_card(e.turn_id, None)
        if card is None:
            return
        card.stopped(e.actions, e.message_pl)
        self._turn_ended(card)
        if e.message_pl:
            self._show_result("answer", card, LineMessage(texts.STOPPED, full=e.message_pl.replace("\n\n", "\n")))
        else:
            self.line.set("confirm", LineMessage(texts.STOPPED), timeout_ms=CONFIRM_MS)

    def _show_result(self, slot: str, card: TurnCard, message: LineMessage) -> None:
        """Odpowiedź albo błąd tury; klik otwiera ją w rozmowie. Zwinięty pasek zostaje mały, tylko z kropką na S."""
        self.answer_card = card
        message.on_click = lambda: self.open_scroll(CONVERSATION, card=card)
        self.line.set(slot, message)
        if self.folded:
            self.ribbon.seal.set_unread(True)

    def _turn_ended(self, card: TurnCard) -> None:
        if card is self.current:
            self.current = None
        self.stopping = False
        self._ask_for_rating(card)
        self.thinking_timer.stop()
        self.pending_stop_timer.stop()
        self.line.clear("progress")
        self.line.clear("stopping")
        self._update_save_links()
        self._sync_busy()
        if self.queue:
            self.awaiting_dispatch = True
            self.dispatch_timer.start()

    # ------------------------------------------------------------------ zgoda na zmiany w grze

    def _on_proposal(self, e: ProposalShown) -> None:
        if self.proposal is not None and self.proposal.id == e.id:
            self.proposal = replace(self.proposal, note=e.note)   # powtórka niesie tylko nową uwagę
        else:
            self.proposal = e
            self.folded = False   # pyta o zgodę i wstrzymuje kolejkę, więc musi być widać
        self._sync_hotkeys()
        self._sync_fix_card()
        self._apply_visibility()

    def _on_proposal_closed(self, e: ProposalClosed) -> None:
        if self.proposal is None or self.proposal.id != e.id:
            return
        if not self.busy:
            self.hush()   # nie ma już o co pytać na głos
        self._end_proposal()
        if e.message_pl:
            self.line.set("confirm", LineMessage(texts.NOTHING_CHANGED, full=e.message_pl), timeout_ms=15_000)

    def _end_proposal(self) -> None:
        self.proposal = None
        self.line.clear("answer")
        self._sync_hotkeys()
        self._sync_ribbon()
        if self.queue and not self.busy:
            self.dispatch_timer.start()

    def _consent_wanted(self) -> bool:
        return self.proposal is not None and not (
            self.folded or self.busy or self.queue and self.queue[0].approves is not None)

    def _show_consent_line(self) -> None:
        card = self.cards_by_id.get(self.proposal.id)

        def why() -> None:
            self.open_scroll(CONVERSATION, card=card)
        self.line.set("answer", LineMessage(texts.CONSENT_SAY if self.voice_ready else texts.CONSENT_WAITING,
                                            link=texts.CONSENT_WHY, on_link=why, on_click=why))

    def _seen_proposal(self) -> int | None:
        """Numer propozycji, którą gracz ma teraz na ekranie."""
        row = self.ribbon.proposal
        return row.shown.id if row.isVisible() else None

    def _approve(self, proposal_id: int) -> None:
        if self.proposal is None or self.proposal.id != proposal_id or self.busy:
            return
        self.hush()
        self.voice_cancel()
        self.proposal = replace(self.proposal, note="")
        self.turn_failed = False
        self.line.clear("answer")
        self.line.clear("error")
        card = self._new_card(texts.DO_IT, texts.DO_IT, quick=True)
        card.approves = proposal_id
        self.scroll.add_card(card)
        self._send(card)

    def _decline(self, proposal_id: int) -> None:
        if self.proposal is None or self.proposal.id != proposal_id or self.busy:
            return
        self.hush()
        if self.control is not None:
            self.control.decline(proposal_id)
        self._end_proposal()
        self.line.set("confirm", LineMessage(texts.DECLINED), timeout_ms=CONFIRM_MS)

    def _answer_proposal(self, text: str, seen_id: int | None) -> bool:
        """Zgoda albo odmowa powiedziana lub napisana. ``seen_id``: którą kartę gracz widział, gdy odpowiadał.
        False: to zwykłe pytanie, a rdzeń sam zamknie propozycję."""
        answer = consent(text)
        if self.proposal is None or self.busy or answer is None:
            return False
        if seen_id == self.proposal.id and (answer == "order" or answer == "yes" and self.proposal.plain_yes):
            self._approve(seen_id)
        elif seen_id == self.proposal.id and answer == "no":
            self._decline(seen_id)
        else:
            self.proposal = replace(self.proposal, note=texts.CONSENT_SAY)
            self._unfold()
            self._sync_ribbon()
        return True

    # ------------------------------------------------------------------ pamięć kampanii i nowa kampania

    def _on_memory_note(self, e: MemoryNote) -> None:
        card = self.cards_by_id.get(e.turn_id)
        if card is not None:
            card.set_memory(e.text_pl, e.undo)
            self._sync_ribbon()

    def _undo_memory(self, card: TurnCard) -> None:
        if self.control is not None:
            self.control.undo_memory(card.turn_id)

    def _on_memory_changed(self, e: MemoryChanged) -> None:
        self.scroll.settings_view.set_memory(e.known, e.entries)
        if e.problem_pl:
            self.line.set("confirm", LineMessage(e.problem_pl), timeout_ms=CONFIRM_MS)

    def _on_reset(self, e: ConversationReset) -> None:
        """Rdzeń zaczął nową rozmowę. Zdarzenie bywa już po ``TurnStarted``, więc bieżące pytanie należy do nowej."""
        new = [card for card in (self.current, *self.queue) if card is not None]
        for card in self.scroll.cards:
            if card not in new:
                card.set_dimmed()
        self.scroll.add_separator(e.message_pl, before=new[0] if new else None)
        if not self.busy:
            self.line.clear("answer")
            self.line.clear("error")
        self._update_save_links()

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
        if self.line.get("recent") and self.line.get("recent").text == texts.STARTING:
            self.line.set("recent", LineMessage(texts.READY, on_click=self.on_ask_clicked))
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
        self._sync_hotkeys()   # po „Połączyłem się”, żeby nie zakryło ono wieści o zajętym skrócie

    def _sync_status_views(self) -> None:
        code = self.status_code
        # karta klucza / linia „Bez klucza nie pomogę”
        if code == "no_key" and self.key_later:
            self.line.set("game", LineMessage(texts.NO_KEY_LATER, on_click=self.show_key_card))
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
        if self.folded or code not in FIX_CARDS or code in self.hidden_codes:
            return False
        if code == "no_input" and self.no_input_card_done:
            return False
        return True

    def _sync_fix_card(self) -> None:
        code = self.status_code
        if code not in FIX_CARDS and code != "menu":
            return
        if code == "menu":
            self.line.set("game", LineMessage(self.status_message))
            return
        button, stripe = FIX_CARDS[code]
        self.fix.show_problem(code, self.status_message, button, stripe)
        if code == "no_input" and not self.no_input_card_done and not self.no_input_timer.isActive():
            self.no_input_timer.start()
        if self.fix_card_wanted() and not self.scroll_open:
            self.line.clear("game")
        else:
            # karta zwinięta albo zakryta zwojem: tekst w linii, klik przywraca kartę (z przyciskiem)
            self.line.set("game", LineMessage(self.status_message, suffix=" ›",
                                              on_click=lambda c=code: self._unhide_fix_card(c)))

    def _no_input_card_expired(self) -> None:
        self.no_input_card_done = True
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
        if self.busy or self.voice_state:
            ring, pulse = theme.WORKING, True
        elif self.turn_failed or code in ("no_key",) + ERROR_CODES:
            ring, pulse = theme.ERROR, False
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
        if self.proposal is not None and not self.busy:
            self._show_consent_line()
            if self.folded:
                self.ribbon.seal.set_unread(True)
        self._sync_ribbon()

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
        card.paste_key_requested.connect(self._paste_new_key)
        card.undo_memory_requested.connect(self._undo_memory)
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
        self.hush()
        card = self._new_card(text, (display or text).strip(), quick=quick)
        self.ribbon.seal.set_unread(self.missed is not None)
        self.turn_failed = False
        self.line.clear("error")
        self.line.clear("answer")
        self.line.clear("reminder")   # gracz już je widział, a teraz czeka na odpowiedź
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
        if self.control is None:
            return   # rdzeń jeszcze się wczytuje: pytanie czeka i wyśle je attach_control
        if card.approves is not None:
            self.control.approve(card.approves)
        else:
            self.control.ask(card.prompt)

    def core_failed(self) -> None:
        """Rdzeń nie wstał (szczegóły w logu): jedna linijka z tym, co zrobić."""
        self.turn_failed = True
        self.line.set("error", LineMessage(texts.CORE_FAILED, pinned=True))
        self._sync_seal()

    def attach_control(self, control: AgentControl) -> None:
        """Podłącza rdzeń wczytany w tle (po ``runtime.start``). To, co gracz zrobił w czasie wczytywania —
        klucz, pytanie — idzie teraz, w tej kolejności."""
        self.control = control
        self.loading_control = None
        key, self._pending_key = self._pending_key, None
        if key:
            control.save_api_key(key)
        card = self.current
        if card is not None and card.state == PENDING:
            control.ask(card.prompt)

    def _dispatch_next(self) -> None:
        self.awaiting_dispatch = False
        if self.busy or not self.queue:
            return
        if self.proposal is not None and self.queue[0].approves is None:
            return   # najpierw odpowiedź na kartę zgody: nowe pytanie by ją skasowało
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
        self._drop_card(card)
        if not self.busy and not self.queue:
            self.line.clear("progress")
        self._sync_busy()

    def _drop_card(self, card: TurnCard) -> None:
        if card in self.scroll.cards:
            self.scroll.cards.remove(card)
        self.cards_by_id.pop(card.turn_id, None)
        discard(card)
        left = self.current or next(reversed(self.scroll.cards), None)
        if self.scroll.shown is card and left is not None:
            self.scroll.follow(left)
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
        spoke = self.speaking
        self.hush()
        if spoke and not self.busy:
            return   # tylko „Ucisz”
        self._flush_queue()
        if not self.busy:
            if self.proposal is not None:
                self._decline(self.proposal.id)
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
        self.hush()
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
            card.show_memory_undo(card is last)

    # ------------------------------------------------------------------ pole i przyciski

    def on_seal_clicked(self) -> None:
        """Pieczęć: rozmowa z polem do pisania, drugi klik zwija. Zwinięta karta zgody wraca przed rozmową."""
        if self.scroll_open:
            self.fold()
        elif self.status_code == "no_key" and not self._key_grace():
            self.show_key_card()
        elif self.folded and self.proposal is not None:
            self._unfold()
        else:
            self.open_scroll(CONVERSATION, focus=True)

    def on_ask_button(self) -> None:
        """Złoty „Zapytaj”: słucham. Bez głosu albo z tekstem w polu działa jak zwykłe wysłanie."""
        typed = (self.scroll_open and self.scroll.view == CONVERSATION
                 and bool(self.scroll.field.toPlainText().strip()))
        if self.voice_ready and (self.voice_state or not typed):
            self.talk()
        else:
            self.on_ask_clicked()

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
        if self._answer_proposal(text, self._seen_proposal()) or self.submit(text):
            self.scroll.field.clear()
            if not self._consent_wanted():   # inaczej dopytuję i gracz zaraz odpisze
                self._return_focus()

    def _on_quick(self, action: QuickAction) -> None:
        if self.submit(action.prompt, action.label, quick=True):
            self._return_focus()

    # ================================================================== zwój i „Zwiń”

    @property
    def _conversation_open(self) -> bool:
        return self.scroll_open and self.scroll.view == CONVERSATION

    def fold(self) -> None:
        """„Zwiń”: zostaje sam mały pasek. Praca, głos i czekająca propozycja trwają dalej."""
        if self.fix.isVisible():
            self.hidden_codes.add(self.fix.code)
        self.folded = True
        self.scroll_open = False
        if self.proposal is not None and not self.busy:
            self.ribbon.seal.set_unread(True)
        self._sync_fix_card()
        self._apply_visibility()
        self._return_focus()

    def _unfold(self) -> None:
        if self.folded:
            self.folded = self.line_collapsed = False
            self.ribbon.seal.set_unread(self.missed is not None)
            self._sync_fix_card()
            self._apply_visibility()

    def open_scroll(self, view: str = CONVERSATION, focus: bool = False, card: TurnCard | None = None) -> None:
        if self.status_code == "no_key" and not self.key_later and not self._key_grace():
            self.show_key_card()
            return
        was_open = self.scroll_open
        self.folded = False
        self.scroll_open = True
        self.scroll.show_view(view)
        if view == CONVERSATION:
            if self.proposal is None:
                self.line.clear("answer")
            self.line.clear("error")
            if card is None:
                card, self.missed = self.missed if self.missed is not None and isValid(self.missed) else None, None
            self.ribbon.seal.set_unread(self.missed is not None)
            card = card or self.current or next(reversed(self.scroll.cards), None)
            if card is not None:
                self.scroll.scroll_to_card(card)   # przed pokazaniem: okno od razu ma właściwą wielkość
        self._sync_fix_card()
        self._apply_visibility()
        if not was_open and self.animations and self.scroll.isVisible():
            self._fade_in()
        if focus:
            self._focus_field()

    def close_scroll(self) -> None:
        """Chowa samą rozmowę, bez zwijania paska (np. gdy zakrywała kartę naprawy)."""
        if not self.scroll_open:
            return
        self.scroll_open = False
        self._sync_fix_card()
        self._apply_visibility()
        self._return_focus()

    def open_settings(self, section: str = "") -> None:
        """``section``: "keys", "quick" albo "stop_key", czyli od którego wiersza zacząć."""
        self._refresh_key_status()
        self.open_scroll(SETTINGS)
        sv = self.scroll.settings_view
        row = {"keys": sv.keys, "quick": sv.quick, "stop_key": sv.stop_key}.get(section)
        if row is not None:
            if section != "stop_key":
                row.open()
            self.scroll.settings.show_from(row)

    def _paste_new_key(self, _card: TurnCard) -> None:
        self.open_settings("keys")
        self.scroll.settings_view.paste()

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
        if key != self._last_line_key:   # ten sam komunikat nie rozwija linii drugi raz
            self._last_line_key = key
            if key[0] not in (None, "recent"):   # „Gotowy” po komunikacie, który zgasł, to żadna nowość
                self.line_collapsed = False
            long = key[0] in ("answer", "error") or msg is not None and bool(msg.full)
            self.collapse_timer.start(COLLAPSE_ANSWER_MS if long else COLLAPSE_MS)
        self._sync_ribbon()

    def _sync_ribbon(self) -> None:
        """Rzędy, linia i „Zwiń” według stanu, a potem miejsce wszystkich okien."""
        if self.drag_from:
            return   # okna jadą za myszą; wszystko nadrobi ``_on_drag_ended``
        self._sync_rows()
        self.ribbon.set_line_visible(self._line_wanted())
        self._place()

    def _sync_rows(self) -> None:
        """Nad linią stoi jedno: karta zgody, podyktowane pytanie albo odpowiedź (pod nią to, co zapamiętałem)."""
        ribbon, width, msg = self.ribbon, self._compute_layout().width, self.line.current()
        self.rows_width = width
        consent_wanted = self._consent_wanted()
        text = link = tip = memory = undo = ""
        slot = self.line.current_slot()
        reminds = slot == "reminder" or slot == "speech" and self.saying == "reminder"
        if consent_wanted or self.folded or self.scroll_open and not reminds:
            pass   # w rozmowie i tak to wszystko widać, tylko przypomnienie przychodzi samo
        elif self._heard_wanted():
            text, link, tip = texts.HEARD.format(text=self.heard_text), texts.FIX_HEARD, texts.FIX_HEARD_TIP
        elif msg is not None and msg.full and not self.line_collapsed:
            text = msg.full
            if self.answer_card is not None and (slot == "answer" or slot == "speech" and self.saying == "answer"):
                memory, can_undo = self.answer_card.memory
                undo = texts.UNDO if can_undo else ""
        ribbon.proposal.show_proposal(self.proposal if consent_wanted else None, width)
        ribbon.heard.show_text(text, width, link, tip)
        ribbon.memory.show_text(memory, width, undo)
        set_outlined(ribbon.ask, consent_wanted or self.fix.isVisible())
        self.scroll.allow_quick(not consent_wanted)

    def _line_wanted(self) -> bool:
        """Gdy widać kartę naprawy, a linia nie ma nic ważniejszego niż „Gotowy”/„Ostatnio”, linia
        znika — „Gotowy” pod kartą „Uruchom EU4” byłby sprzeczny."""
        if self.folded:
            return False
        if self.scroll_open or self.ribbon.rows_height:
            return True    # pod rozmową pasek ma jej szerokość
        if self.line_collapsed:
            return False
        if self.fix.isVisible() and self.line.current_slot() in (None, "recent") and not self.busy:
            return False
        return True

    def _collapse_line(self) -> None:
        if self.folded or self.line.pinned() or self.busy or self.stopping or self.proposal is not None:
            return
        if self.ribbon.underMouse():
            self.collapse_timer.start()   # gracz właśnie czyta albo celuje w „Cofnij”
            return
        self.line_collapsed = True
        if self.line.current_slot() in ("answer", "error"):
            self.ribbon.seal.set_unread(True)
        self._sync_ribbon()

    def _on_line_clicked(self) -> None:
        msg = self.line.current()
        if msg is not None and msg.on_click is not None:
            msg.on_click()
        else:
            self.on_ask_clicked()

    def _on_line_link(self) -> None:
        msg = self.line.current()
        if msg is not None and msg.on_link is not None:
            msg.on_link()

    def _link_opened(self, _url: str) -> None:
        self.line.set("confirm", LineMessage(texts.LINK_OPENED), timeout_ms=5000)

    def _open_link(self, url: str) -> None:
        if open_external(url):
            self._link_opened(url)

    # ================================================================== klucze

    def _key_grace(self) -> bool:
        return time.monotonic() - self.key_saved_at < KEY_GRACE_S

    def show_key_card(self) -> None:
        self.key_later = self.folded = False
        self.line.clear("game")
        self._apply_visibility()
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

    def check_saved_keys(self) -> None:
        """Przy starcie: nieważny klucz ma wyjść teraz, a nie przy pierwszym pytaniu w środku gry."""
        for kind in ("anthropic", "openai"):
            key = self._saved_key(kind)
            if key and self.key_checker is not None:
                self.key_checker.run(kind, key, lambda result, kind=kind, key=key: self._saved_key_checked(kind, result, key))

    @staticmethod
    def _saved_key(kind: str) -> str | None:
        try:
            return credentials.load_api_key() if kind == "anthropic" else community_credentials.load_key(kind)
        except Exception:  # noqa: BLE001 - keyring niedostępny
            return None

    def _saved_key_checked(self, kind: str, result: str, key: str) -> None:
        if result == "rejected" and self._saved_key(kind) == key:   # w czasie sprawdzania gracz mógł go usunąć
            self.dead_keys.add(kind)
            self._show_dead_keys()

    def _show_dead_keys(self) -> None:
        self._refresh_key_status()
        dead = next((k for k in ("anthropic", "openai") if k in self.dead_keys), None)
        if self.dead_line is not None and self.line.get("error") is self.dead_line:   # innego błędu nie zdejmujemy
            self.line.clear("error")
        if dead is not None:
            self.dead_line = LineMessage(texts.KEY_DEAD.format(name=KEY_NAMES[dead]), suffix=" ›", pinned=True,
                                         on_click=lambda: self.open_settings("keys"))
            self.line.set("error", self.dead_line)

    def _revive(self, kind: str) -> None:
        if kind in self.dead_keys:
            self.dead_keys.discard(kind)
            self._show_dead_keys()

    def _key_exists(self, kind: str) -> bool:
        if kind in self.dead_keys:
            return False
        if kind == "anthropic":   # klucza odrzuconego przed chwilą nie ma czego żałować
            return self.status_code not in (None, "no_key") and self.failed_for_key is None
        try:
            return community_credentials.load_key(kind) is not None
        except Exception:  # noqa: BLE001
            return False

    def _handle_key(self, key: str, source: str, where: str, sure: bool = False,
                    checked: str | None = None) -> None:
        """Rozpoznaje klucz i zapisuje go. Klucza nigdy nie pokazujemy ani nie logujemy."""
        kind = classify_key(key)
        if where == "card":
            show = self.key.show_status
        elif where == "field":   # klucz wklejony w pole pytania: wynik pod polem
            def show(text: str, error: bool = False) -> None:
                self.scroll.show_hint(text, ms=8000, flash=error)
        else:
            show = self.scroll.settings_view.show_key_result
        name = {"anthropic": "Claude", **community_credentials.LABELS}.get(kind, "")
        if name and self.key_checker is not None and checked is None:
            show(texts.KEY_CHECKING, False)
            self._place()
            self.key_checker.run(kind, key, lambda result: self._handle_key(key, source, where, sure, result))
            return
        if name and checked == "rejected":
            show(texts.KEY_REJECTED.format(name=name), True)
            self._place()
            return
        note = {"ok": texts.KEY_WORKS, "unknown": texts.KEY_UNCHECKED}.get(checked or "", "")
        if where != "card" and not sure and kind in ("anthropic", "openai", "gemini") and self._key_exists(kind):
            if where == "field" or checked and not self.scroll.settings_view.isVisible():
                self.open_settings("keys")
            self.scroll.settings_view.ask_replace_key(
                name, lambda: self._handle_key(key, source, "settings", sure=True, checked=checked or "sure"))
            self._place()
            return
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
            self._revive("anthropic")
            self.key_later = False
            if self.status_code == "no_key":
                self.status_code = None
                self._sync_status_views()
            if where == "card":
                self.key.show_status("")
                self.key.stop_watching()
                self._apply_visibility()
                self.open_scroll(CONVERSATION, focus=True)
                self.scroll.show_hint(texts.KEY_SAVED_START + (note if checked == "unknown" else ""), ms=8000)
            else:
                show(texts.MAIN_KEY_SAVED_MSG + note, False)
                self._refresh_key_status(main_saved=True)
                card = self.failed_for_key
                self.turn_failed = False
                self.line.clear("error")
                if self.dead_keys:   # klucz OpenAI dalej czeka na wymianę
                    self._show_dead_keys()
                self._sync_seal()
                if card is not None:
                    self.failed_for_key = None
                    self.line.set("confirm", LineMessage(texts.KEY_SAVED_RESEND + " ·", link=texts.RESEND,
                                                         on_link=lambda c=card: self.resend(c)),
                                  timeout_ms=15000)
        else:   # openai / gemini
            try:
                community_credentials.save_key(kind, key)
            except Exception:  # noqa: BLE001 - keyring niedostępny
                log.exception("Nie można zapisać klucza %s", name)
                show(texts.KEY_STORE_FAILED, True)
                return
            log.info("Klucz %s zapisany, długość %d", name, len(key))
            self._revive(kind)
            if where == "card":
                show(texts.KEY_COMMUNITY_ON_START, False)
            else:
                show((texts.OPENAI_KEY_SAVED if kind == "openai" else texts.COMMUNITY_KEY_SAVED.format(name=name)) + note, False)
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
        self.scroll.settings_view.set_key_status(main_saved, community, self.dead_keys)
        self._sync_voice()

    def _delete_community_key(self, provider: str) -> None:
        try:
            community_credentials.delete_key(provider)
        except Exception:  # noqa: BLE001
            log.exception("Nie można usunąć klucza %s", provider)
        else:
            self._revive(provider)
        self._refresh_key_status()
        self.scroll.settings_view.show_key_result(
            texts.KEY_REMOVED.format(name=community_credentials.LABELS[provider]))

    def _on_read_aloud(self, checked: bool) -> None:
        self.ui_settings.read_aloud = checked
        self._save_ui_settings()
        if not checked:
            self.hush()

    def _on_save_talks(self, checked: bool) -> None:
        self.ui_settings.save_talks = checked
        self._save_ui_settings()

    @staticmethod
    def _open_talks() -> None:
        folder = talk_log.folder()
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _wire_note(self, box: NoteBox, turn_id: int, kind: str = "note") -> None:
        box.changed.connect(lambda text: box.show_saved(tester.record(kind, turn_id, value=text)))
        self._wire_dictation(box)

    def _wire_dictation(self, box: NoteBox) -> None:
        box.dictate_requested.connect(self.dictate_note)
        box.record_button.setVisible(self.voice_ready)

    def _ask_for_rating(self, card: TurnCard) -> None:
        if not tester_mode() or card.turn_id is None or card.rating is not None:
            return
        if self.note_box is None or self.note_box is not card.own_view:   # nagranie w toku: zamknie je _voice_over
            card.close_own_view()
        row = card.ask_for_rating()
        row.rated.connect(lambda score: row.show_score(score, tester.record("score", card.turn_id, value=score)))
        self._wire_note(row.note, card.turn_id)

    def dictate_note(self, box: NoteBox) -> None:
        """Głos do notatki zamiast do Supportera. Drugi klik kończy nagranie."""
        self.talk()
        if self.voice_state == "listening":
            self.note_box = box
            self._show_listening(texts.NOTE_LISTENING)

    def _review_or_export(self) -> None:
        rows = tester.to_review()
        if rows:
            self.scroll.settings_view.show_review(rows)
            self._place()
        else:
            self._export_test()

    def _wire_review(self, review: Review) -> None:
        review.marked.connect(lambda row, bad: tester.record("bad", row["turn"], session=row["session"], value=bad))
        review.noted.connect(lambda row, text, box: box.show_saved(
            tester.record("bad_note", row["turn"], session=row["session"], value=text)))
        review.note_added.connect(self._wire_dictation)
        review.done.connect(self._export_test)

    def _note_boxes(self) -> list[NoteBox]:
        """Notatki, do których tester może jeszcze coś dopisać."""
        if not tester_mode():
            return []
        view = self.scroll.settings_view
        views = [c.own_view for c in self.scroll.cards if c.own_view is not None and not c.own_view.field.isReadOnly()]
        return [view.test_note, *view.review.notes, *views, *(c.rating.note for c in self.scroll.cards if c.rating)]

    def _export_test(self) -> None:
        if self.note_box is not None:   # podyktowana notatka też ma trafić do paczki
            self.export_waits = True
            self._voice_finish()
            return
        for box in self._note_boxes():
            box.save()
        self.scroll.settings_view.show_review([])
        desktop = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        try:
            packed = tester.export(Path(desktop))
            text = texts.NO_TALKS if packed is None else \
                texts.TEST_EXPORTED + (texts.TEST_UNRATED.format(n=packed[1]) if packed[1] else "")
        except OSError:
            log.exception("Nie można spakować testu")
            text = texts.TALKS_EXPORT_FAILED
        self.line.set("confirm", LineMessage(text), timeout_ms=15_000)

    def _export_talks(self) -> None:
        desktop = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        try:
            text = texts.TALKS_EXPORTED if talk_log.export(Path(desktop)) else texts.NO_TALKS
        except OSError:
            log.exception("Nie można spakować rozmów")
            text = texts.TALKS_EXPORT_FAILED
        self.line.set("confirm", LineMessage(text), timeout_ms=15_000)

    def _save_ui_settings(self) -> None:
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
        for window, visible in ((self.ribbon, ribbon), (self.scroll, scroll), (self.fix, fix), (self.key, key)):
            if visible and not window.isVisible():
                window.show()
            elif not visible and window.isVisible():
                window.hide()
        if key:
            self.key.start_watching()
        self._sync_ribbon()
        self._keep_on_top()

    def _keep_on_top(self, lift: bool = False) -> None:
        """Dopóki gra działa, nasze okna leżą nad nią. Zły porządek poprawiamy bez zabierania fokusu.
        Bez gry to zwykłe okna; ``lift`` wyciąga je raz na wierzch."""
        ours = [int(w.winId()) for w in (self.ribbon, self.fix, self.scroll, self.key) if w.isVisible()]
        wrong = any(not win32.is_topmost(h) for h in ours) or win32.game_is_above(self.game_hwnd, ours)
        if self.game_pid and wrong:
            log.info("Pasek nie leżał nad grą, poprawiam kolejność okien")
        if lift or (self.game_pid and wrong):
            for hwnd in ours:
                win32.put_on_top(hwnd)
        if not self.game_pid:
            for hwnd in ours:
                if win32.is_topmost(hwnd):
                    win32.put_among_others(hwnd)

    def _place(self) -> None:
        if self.drag_from:
            return
        layout = self.layout = self._compute_layout()
        if layout.width != self.rows_width:
            self._sync_rows()   # inna szerokość, więc tekst nad linią ma inną wysokość
            self.ribbon.layout().activate()   # inaczej okno paska trzyma starą najmniejszą wysokość i zjeżdża w dół
        line, rows = self.ribbon.line_visible, self.ribbon.rows_height
        r = layout.ribbon(line, rows)
        self.ribbon.set_fold_first(layout.pill.x > layout.x)
        answer = self.scroll.answer_shown() if self.scroll_open else None
        if answer is not None and self.scroll.width() != layout.width:
            self.scroll.keep_place(answer, layout.width)
        for w, width in ((self.ribbon, r.w), (self.scroll, layout.width), (self.fix, layout.width),
                         (self.key, layout.width)):
            if w.width() != width:
                w.setFixedWidth(width)
        self.ribbon.setGeometry(r.x, r.y, r.w, r.h)
        if self.scroll_open:
            whole = wanted = self.scroll.desired_height()
            answer = self.scroll.answer_shown() if self.ui_settings.size == geometry.FITTED else None
            if answer is not None:   # wcześniejsze pytania zostają wyżej, do przewinięcia
                wanted = min(whole, max(geometry.SIZES[self._start_size()][1],
                                        self.scroll.answer_height(answer, layout.width)))
            self.scroll.set_fits(whole <= min(wanted, layout.scroll_limit(rows)))
            s = layout.scroll(wanted, line, rows)
            self.scroll.setGeometry(s.x, s.y, s.w, s.h)
        fix_h = max(geometry.FIX_H, self.fix.layout().totalHeightForWidth(layout.width))
        # Karta stoi 8 px nad wstęgą. Linia zmian pod kartą bywa schowana; przy stałym dole (B−188)
        # karta wisiała wtedy 40 px nad paskiem, oderwana od przycisku, którego dotyczy.
        f = layout.beside(fix_h, line, rows)
        self.fix.setGeometry(f.x, f.y, f.w, f.h)
        key_h = max(geometry.KEY_H, self.key.layout().totalHeightForWidth(layout.width))
        k = layout.instead(key_h)
        self.key.setGeometry(k.x, k.y, k.w, k.h)

    @staticmethod
    def _start_size() -> int:
        """Tester ma większe okno od początku: przed odpowiedzią wpisuje w nim swoje zdanie."""
        return geometry.START + 1 if tester_mode() else geometry.START

    def _compute_layout(self) -> geometry.Layout:
        """Wielkość wybrana przez gracza albo najmniejsza, w której widać całą gotową odpowiedź. Karty zgody nad
        paskiem nie liczymy: sama zależy od szerokości, więc okno mogłoby skakać między dwiema wielkościami."""
        if self.ui_settings.size != geometry.FITTED:
            return self._layout_of(self.ui_settings.size)
        layout = self._layout_of(self._start_size())
        answer = self.scroll.answer_shown() if self.scroll_open else None
        if answer is not None:
            for size in range(self._start_size(), len(geometry.SIZES)):
                layout = self._layout_of(size, all_room=True)
                if self.scroll.answer_height(answer, layout.width, resting=True) <= layout.scroll_max:
                    break
        return layout

    def _layout_of(self, size: int, all_room: bool = False) -> geometry.Layout:
        client, settings = self._game_client_logical(), self.ui_settings
        if settings.bar_position is None:
            return geometry.compute(client, self._work_area(), 1.0 / self._game_dpr(), size, all_room)
        area = client or self._work_area()
        for screen in QGuiApplication.screens():
            if settings.bar_screen and screen.name() == settings.bar_screen:   # odłączony monitor: jak bez niego
                area = _corners(screen.availableGeometry())
        return geometry.dragged(area, settings.bar_position, client is not None, size, all_room,
                                round(geometry.TOP_MARGIN / self._game_dpr()) if area == client else 0)

    def _resize(self, step: int) -> None:
        if step < 0 and self.ui_settings.size == geometry.FITTED:
            self.ui_settings.size = geometry.smaller_than(self.scroll.width(), self.scroll.height())
        else:
            self.ui_settings.size = max(0, min(self.ui_settings.size + step, geometry.FITTED))
            read = self.scroll.reading()
            if self.ui_settings.size == geometry.FITTED and self.scroll.away and read is not None:
                self.scroll.scroll_to_card(read)   # „Dopasuj okno do odpowiedzi”: do tej, którą gracz czyta
        self._sync_size()
        self._save_ui_settings()
        self._place()
        self.scroll.request_fit()

    def _sync_size(self) -> None:
        self.scroll.set_compact(self.ui_settings.size == 0)
        self.scroll.smaller.setEnabled(self.ui_settings.size > 0)
        self.scroll.bigger.setEnabled(self.ui_settings.size < geometry.FITTED)
        tip = texts.FIT_WINDOW if self.ui_settings.size == geometry.FITTED - 1 else texts.BIGGER
        self.scroll.bigger.setToolTip(tip)
        self.scroll.bigger.setAccessibleName(tip)

    def _on_drag_started(self) -> None:
        self.drag_from = {w: w.pos() for w in (self.ribbon, self.scroll, self.fix) if w.isVisible()}

    def _on_dragged(self, moved: QPoint) -> None:
        """Wszystkie okna jadą sztywno za myszą; po której stronie paska stoi rozmowa, rozstrzyga puszczenie."""
        for window, start in self.drag_from.items():
            window.move(start + moved)

    def _on_drag_ended(self) -> None:
        """Nowe miejsce: w oknie gry albo na dowolnym innym monitorze."""
        moved = self.ribbon.pos() - self.drag_from[self.ribbon]
        self.drag_from = {}
        x, y = self.layout.pill.x + moved.x(), self.layout.pill.y + moved.y()
        middle = QPoint(x + geometry.PILL_W // 2, y + geometry.BAR_H // 2)
        home = self._game_client_logical() or self._work_area()
        area, name = home, ""
        if not (home[0] <= middle.x() < home[2] and home[1] <= middle.y() < home[3]):
            screen = QGuiApplication.screenAt(middle)
            if screen is not None and (self.game_client is not None or screen is not QGuiApplication.primaryScreen()):
                area, name = _corners(screen.availableGeometry()), screen.name()
        self.ui_settings.bar_screen = name
        self.ui_settings.bar_position = geometry.position_of(x, y, area)
        self._apply_visibility()
        self._save_ui_settings()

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
        fg = win32.foreground_window()
        if fg != self.game_hwnd or self._game_rect() is None:
            self.game_hwnd = win32.find_game_window() or 0   # gra mogła otworzyć nowe okno, a stare tylko schować
        if self.game_hwnd:
            self.game_pid = win32.window_pid(self.game_hwnd)
        elif win32.game_running(self.game_pid):
            self._keep_on_top()
            return   # gra działa, tylko przez chwilę nie ma okna: nic się nie zmienia
        else:
            self.game_pid = 0
        # zminimalizowana albo wczytywana gra nie ma wymiarów: zostają ostatnie znane
        client = self._game_rect() or (self.game_client if self.game_hwnd else None)
        moved = client != self.game_client
        self.game_client = client

        in_game, ok, visible = self.voice_window_ok, self.foreground_ok, self.overlay_visible
        if fg:   # 0: Windows właśnie przełącza okna, więc zostaje, jak było
            in_game = win32.is_own_window(fg) or win32.same_window(fg, self.game_hwnd)
            ok = in_game or not self.game_hwnd
            if ok:
                visible = True
            elif win32.same_monitor(fg, self.game_hwnd):
                visible = False   # inny program na monitorze gry; na drugim monitorze gry nie zasłania
        if win32.is_minimized(self.game_hwnd):
            ok = visible = False
        if in_game != self.voice_window_ok or ok != self.foreground_ok:
            if not ok:
                self.voice_cancel()   # gracz przeszedł do innego programu: nie podsłuchujemy
            self.voice_window_ok, self.foreground_ok = in_game, ok
            self._sync_hotkeys()
        if visible != self.overlay_visible:
            self.overlay_visible = visible
            self._apply_visibility()
        elif moved:
            self._place()
        self._keep_on_top()

    def _game_rect(self) -> tuple[int, int, int, int] | None:
        client = win32.client_rect(self.game_hwnd) if self.game_hwnd else None
        return client if client and client[2] - client[0] >= win32.MIN_GAME_CLIENT_W else None

    def show_overlay(self) -> None:
        self.user_hidden = False
        self._apply_visibility()
        self._keep_on_top(lift=True)   # ikona w zasobniku: pasek ma się pokazać, a nie leżeć pod przeglądarką
        if self.game_hwnd and not self.overlay_visible:
            win32.set_foreground(self.game_hwnd)   # grę zasłania inny program: wraca razem z paskiem

    def hide_overlay(self) -> None:
        self.user_hidden = True
        self._apply_visibility()

    def start(self) -> None:
        """Pierwsze pokazanie okien (po podłączeniu rdzenia)."""
        if self.track_game:
            self._poll_game_window()
        self._sync_status_views()
        self._sync_voice()
        self._sync_hotkeys()
        self._apply_visibility()
        if self.voice_ready:
            QTimer.singleShot(VOICE_WARM_UP_MS, self.voice, self.voice.warm_up)
        if win32.native() and self.tray is not None and win32.game_is_exclusive_fullscreen():
            self.tray.showMessage(texts.APP_NAME, texts.FULLSCREEN_NOTICE, QSystemTrayIcon.MessageIcon.Information,
                                  10_000)

    # ================================================================== skróty

    def _sync_hotkeys(self) -> None:
        if not self.hotkeys.available:
            return
        active = self.foreground_ok and not self.user_hidden
        if active and self.status_code == "ready" and not self._stop_key_checked:   # działa tylko w czasie pracy, a wtedy na wybieranie skrótu jest za późno
            self._stop_key_checked = True
            self.hotkey_stop_taken = not self._stop_key_free(self.ui_settings.stop_key)
            if self.hotkey_stop_taken:
                self.stop_key_line = LineMessage(texts.STOP_KEY_TAKEN.format(key=self.ui_settings.stop_key), suffix=" ›",
                                                 on_click=lambda: self.open_settings("stop_key"), pinned=True)
                self.line.set("confirm", self.stop_key_line, timeout_ms=4 * CONFIRM_MS)
            self._show_stop_key()
        if active:
            if not self.hotkeys.is_registered(HOTKEY_ASK) and not self.hotkey_ask_taken:
                if not self.hotkeys.register(HOTKEY_ASK, "A"):
                    self.hotkey_ask_taken = True
                    self._sync_voice_hints()
                    self.line.set("confirm", LineMessage(texts.HOTKEY_TAKEN), timeout_ms=CONFIRM_MS)
        else:
            self.hotkeys.unregister(HOTKEY_ASK)
        if active and (self.busy or self.speaking or self.proposal is not None):
            if not self.hotkeys.is_registered(HOTKEY_STOP) and not self.hotkey_stop_taken:
                if not self.hotkeys.register(HOTKEY_STOP, self.ui_settings.stop_key):
                    self.hotkey_stop_taken = True
                    self._show_stop_key()
        else:
            self.hotkeys.unregister(HOTKEY_STOP)
        if active and self.voice_ready and self.voice_window_ok and not self.hotkey_voice_taken:
            if not self.hotkeys.is_registered(HOTKEY_VOICE) and not self.hotkeys.register(
                    HOTKEY_VOICE, VOICE_KEY, bare=True):
                self.hotkey_voice_taken = True
                self._sync_voice_hints()
                self.line.set("confirm", LineMessage(texts.VOICE_HOTKEY_TAKEN), timeout_ms=CONFIRM_MS)
        else:
            self.hotkeys.unregister(HOTKEY_VOICE)

    def _stop_key_free(self, key: str) -> bool:
        self.hotkeys.unregister(HOTKEY_STOP)
        free = self.hotkeys.register(HOTKEY_STOP, key)
        self.hotkeys.unregister(HOTKEY_STOP)
        return free

    def _stop_hint(self) -> str:
        return "" if self.hotkey_stop_taken else self.ui_settings.stop_key

    def _show_stop_key(self) -> None:
        self.ribbon.line.stop.setToolTip(texts.STOP_TIP.format(key=self._stop_hint()) if self._stop_hint() else "")
        self.scroll.settings_view.stop_key.set_key(self.ui_settings.stop_key, taken=self.hotkey_stop_taken)
        if self.current is not None:
            self.current.set_stop_hint(self._stop_hint())

    def _on_stop_key(self, key: str) -> None:
        row = self.scroll.settings_view.stop_key
        if not valid_stop_key(key) or self.hotkeys.available and not self._stop_key_free(key):
            row.busy(key)
            self._sync_hotkeys()   # próba zdjęła dotychczasowy skrót, a Supporter może właśnie pracować
            return
        self.hotkey_stop_taken = False
        if self.line.get("confirm") is self.stop_key_line:
            self.line.clear("confirm")
        self.ui_settings.stop_key = key
        self._save_ui_settings()
        self._show_stop_key()
        row.set_key(key, saved=True)
        self._sync_hotkeys()

    def _on_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_STOP:
            self.stop()
        elif hotkey_id == HOTKEY_ASK:
            self.on_hotkey_ask()
        elif hotkey_id == HOTKEY_VOICE:
            self.on_voice_key()

    def on_hotkey_ask(self) -> None:
        """Ctrl+Shift+A: to samo co złoty przycisk, czyli mówienie. Bez głosu otwiera pole albo zwija wszystko.
        Nigdy nie zatrzymuje pracy."""
        if self.voice_ready:
            self.talk()
        elif self.key_card_wanted() or (self.status_code == "no_key" and self.key_later):
            self.show_key_card()
        elif self.scroll_open:
            self.fold()
        else:
            self.open_scroll(CONVERSATION, focus=True)

    # ================================================================== pytanie głosem

    def _sync_voice(self) -> None:
        """Klucz OpenAI się pojawił albo zniknął: mikrofon, klawisz i ustawienie głosu razem z nim."""
        ready = self.voice is not None and self.voice.available()
        if ready != self.voice_ready:
            self.voice_ready = ready
            self._sync_hotkeys()
            self.scroll.settings_view.read_aloud.setVisible(ready)
            self.scroll.request_fit()
        self._sync_voice_hints()

    def _sync_voice_hints(self) -> None:
        ask, voice = self.ribbon.ask, self.voice_ready
        ask.set_microphone(voice)
        ask.setToolTip(texts.ASK_VOICE_TIP if voice else "")
        if voice:
            ask.set_hint(texts.ASK_HINT_VOICE_ONLY if self.hotkey_voice_taken else texts.ASK_HINT_VOICE)
        else:
            ask.set_hint("" if self.hotkey_ask_taken else texts.ASK_HINT)
        for box in self._note_boxes():
            box.record_button.setVisible(voice)
        self.scroll.field.setPlaceholderText(texts.INPUT_PLACEHOLDER_VOICE if voice else texts.INPUT_PLACEHOLDER)

    def talk(self) -> None:
        """Pierwszy raz: słucham. Drugi raz: koniec pytania. Zwykle drugiego nie trzeba, bo kończy cisza."""
        if self.voice_state == "listening":
            self._voice_finish()
            return
        if not self.voice_ready or self.voice_state:
            return
        if self.key_card_wanted() or (self.status_code == "no_key" and self.key_later):
            self.show_key_card()
            return
        self.hush()   # inaczej mikrofon nagrałby moją własną odpowiedź
        self.voice_state = "listening"
        self.voice.wait_for_release = False
        self.voice.start()   # najpierw mikrofon, potem okna: nie ucinamy pierwszego słowa
        self.voice_proposal = self._seen_proposal()
        self._unfold()
        self.ribbon.ask.set_listening(True)
        self.ribbon.ask.setToolTip(texts.LISTENING_TIP)
        self._show_listening(texts.LISTENING)
        self._sync_seal()

    def _show_listening(self, text: str) -> None:
        self.line.set("voice", LineMessage(text, link=texts.CANCEL, on_link=self.voice_cancel, pinned=True))

    def on_voice_key(self) -> None:
        """F8: stuknięcie działa jak klik w „Zapytaj”; trzymany kończy pytanie puszczeniem."""
        self.talk()
        if self.voice_state == "listening":
            self.voice_held_since = time.monotonic()
            self.voice.wait_for_release = True
            self.voice_timer.start()

    def _voice_poll(self) -> None:
        held = time.monotonic() - self.voice_held_since >= HOLD_S
        if win32.key_down(VOICE_KEY):
            if held and self.line.get("voice").text != texts.LISTENING_HOLD:
                self._show_listening(texts.LISTENING_HOLD)
            return
        self.voice_timer.stop()
        if held:
            self._voice_finish()
        else:
            self.voice.wait_for_release = False

    def _voice_finish(self) -> None:
        if self.voice_state != "listening":
            return
        self.voice_timer.stop()
        self.voice_state = "writing"
        self.ribbon.ask.set_listening(False)
        self.line.set("voice", LineMessage(texts.WRITING_DOWN, pinned=True))
        self.voice.stop()

    def voice_cancel(self) -> None:
        if self.voice_state == "listening":
            self.voice.cancel()
            self._voice_over()

    def _voice_over(self) -> None:
        self.voice_timer.stop()
        box, self.voice_state, self.note_box = self.note_box, "", None
        for card in self.scroll.cards:
            if box is not None and card.own_view is box and card.rating is not None:   # odpowiedź przyszła w czasie nagrania
                card.close_own_view()
        self.ribbon.ask.set_listening(False)
        self.line.clear("voice")
        self._sync_seal()
        self._sync_voice_hints()
        if self.export_waits:
            self.export_waits = False
            self._export_test()

    def _on_voice_heard(self, text: str) -> None:
        """Pytanie idzie od razu, a „Popraw” cofa je do pola. Zaczętego tekstu nie wysyłamy za gracza."""
        box = self.note_box
        if box is not None and isValid(box):   # kartę mogło już zdjąć z długiej rozmowy
            box.add(text)
        self._voice_over()
        if box is not None:
            return
        draft = self.scroll.field.toPlainText().rstrip()
        if draft:
            self._to_field(f"{draft} {text}")
        elif self._answer_proposal(text, self.voice_proposal):
            return
        elif self.submit(text):
            self.heard_card, self.heard_text = self.scroll.cards[-1], text
            self._sync_ribbon()
        else:   # pełna kolejka: pytanie nie może przepaść
            self._to_field(text)
            self.scroll.show_hint(texts.QUEUE_FULL, ms=4000)

    def _heard_wanted(self) -> bool:
        """Podyktowane pytanie widać, dopóki Supporter nad nim pracuje. W otwartej rozmowie i tak jest w dymku."""
        card = self.heard_card
        return card is not None and (card is self.current or card in self.queue) \
            and not (self.stopping or self.voice_state)

    def _fix_heard(self) -> None:
        card, text, self.heard_card = self.heard_card, self.heard_text, None
        if card in self.queue:
            self._remove_from_queue(card)
        elif card is self.current:
            self.stop()
        self._to_field(text)

    def _to_field(self, text: str) -> None:
        field = self.scroll.field
        field.setPlainText(text)
        field.moveCursor(QTextCursor.MoveOperation.End)
        self.open_scroll(CONVERSATION, focus=True)
        self.scroll.show_hint(texts.VOICE_READY, ms=CONFIRM_MS)

    def _on_voice_failed(self, message: str) -> None:
        self.export_waits = False   # notatka się nie zapisała: lista zostaje, żeby dało się ją powtórzyć
        self._voice_over()
        if message == BAD_KEY:
            self._bad_openai_key()
        else:
            self.line.set("confirm", LineMessage(message), timeout_ms=CONFIRM_MS)

    def _bad_openai_key(self) -> None:
        to_keys = LineMessage(BAD_KEY, suffix=" ›", on_click=lambda: self.open_settings("keys"))
        self.line.set("confirm", to_keys, timeout_ms=2 * CONFIRM_MS)

    # ================================================================== odpowiedź na głos

    @property
    def speaking(self) -> bool:
        return self.speaker is not None and self.speaker.speaking

    def _on_spoken(self, e: Spoken) -> None:
        card = self.cards_by_id.get(e.turn_id)
        if card is None:
            return
        card.said = e.text
        if self._reads_aloud() and not self.stopping and not self.voice_state and card is self.current:
            self.saying = "answer"
            self.speaker.say(e.text)

    def _on_reminder(self, e: Reminder) -> None:
        """Program sam przypomina, i to raz, więc zdanie zostaje też w rozmowie. Nad paskiem stoi dłużej niż odpowiedź, bo
        gracz właśnie patrzy na mapę, a nie na nas."""
        text = texts.with_dates(e.text_pl)
        note = self.scroll.add_separator(text, follow=False)
        if not self.folded and self.proposal is None:   # zwinięty pasek i pytanie o zgodę zostają, jak są
            if self.line_collapsed:   # przeczytana odpowiedź ani błąd nie wracają razem z przypomnieniem
                self.line.clear("answer")
                self.line.clear("error")
            before = self.line.get("reminder")
            self.line.set("reminder", LineMessage(texts.HIDE_REMINDER, on_click=self._hide_reminder, flash=True, pinned=True,
                                                  full=f"{before.full}\n{text}" if before else text), timeout_ms=REMINDER_MS)
        if self.folded or self.proposal is not None or self.line.current_slot() != "reminder":   # zasłania je karta zgody, błąd, nagranie albo praca
            self.missed = self.missed or note
            self.ribbon.seal.set_unread(True)
        if self._reads_aloud() and not self.voice_state and not self.busy and not self.speaking:
            self.saying = "reminder"
            self.speaker.say(text)

    def _hide_reminder(self) -> None:
        self.line.clear("reminder")
        if self.saying == "reminder":
            self.hush()

    def _reads_aloud(self) -> bool:
        return self.speaker is not None and self.voice_ready and self.ui_settings.read_aloud

    def _show_speech(self) -> None:
        """Linia w czasie mówienia: to samo co przy odpowiedzi, ale z „Ucisz”."""
        answer = self.line.get(self.saying) or LineMessage(
            texts.SPEAKING, on_click=lambda: self.open_scroll(CONVERSATION))
        self.line.set("speech", LineMessage(answer.text, link=texts.HUSH, on_link=self.hush, pinned=True,
                                            on_click=answer.on_click, full=answer.full))
        self._sync_hotkeys()   # Ctrl+Shift+X też ucisza

    def hush(self) -> None:
        if self.speaker is not None:
            self.speaker.stop()
        self.saying = "answer"
        if self.line.get("speech") is not None:
            self.line.clear("speech")
            self._sync_hotkeys()

    def _on_speech_failed(self, bad_key: bool) -> None:
        self.hush()
        if bad_key:
            self._bad_openai_key()
        else:
            self.line.set("confirm", LineMessage(texts.SPEECH_FAILED, suffix=" ›",
                                                 on_click=lambda: self.open_scroll(CONVERSATION)),
                          timeout_ms=CONFIRM_MS)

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
        for box in self._note_boxes():   # ostatnie słowa testera czekają jeszcze na swój zapis
            box.save()
        self.hotkeys.unregister_all()
        self.voice_timer.stop()
        self.hush()
        if self.voice is not None:
            self.voice.shutdown()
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
