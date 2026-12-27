"""UI Supportera na atrapie rdzenia: most zdarzeń, kolejka, klucze, szybkie akcje, stany (offscreen, bez pytest-qt)."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from datetime import datetime

import pytest

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

if QApplication.instance() is None:   # testy bez okien na ekranie
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
if sys.platform == "win32":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

from eu4_supporter.contracts import (  # noqa: E402
    ActionDone, AnswerDelta, JournalEntry, Progress, Source, StatusChanged, TurnFailed, TurnFinished,
    TurnStarted, TurnStopped,
)
from eu4_supporter.quick_actions import QuickActions  # noqa: E402
from eu4_supporter.ui import texts, theme  # noqa: E402
from eu4_supporter.ui.bridge import EventBridge  # noqa: E402
from eu4_supporter.ui.main_window import MAX_QUEUE, MainWindow, busy_text, load_quick_actions  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION, SETTINGS  # noqa: E402
from eu4_supporter.ui.turn import FAILED, FINISHED, QUEUED, RUNNING, STOPPED, UNSENT, source_text, split_verdict  # noqa: E402

ANTHROPIC = "sk-ant-api03-" + "Ab1_" * 20
READY = StatusChanged("ready", "Gotowy.")
DEFAULTS = ["Co wybrać?", "Którego doradcę?", "Co teraz?"]


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


class Recorder:
    """AgentControl, który tylko zapisuje wywołania."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.suggestions: dict[int, list[str]] = {}

    def ask(self, text):
        self.calls.append(("ask", text))

    def stop(self):
        self.calls.append(("stop",))

    def new_conversation(self):
        self.calls.append(("new_conversation",))

    def save_api_key(self, key):
        self.calls.append(("save_api_key", key))

    def retry_connection(self):
        self.calls.append(("retry_connection",))

    def approve(self, proposal_id):
        self.calls.append(("approve", proposal_id))

    def decline(self, proposal_id):
        self.calls.append(("decline", proposal_id))

    def undo_memory(self, turn_id):
        self.calls.append(("undo_memory", turn_id))

    def forget(self, entry_id):
        self.calls.append(("forget", entry_id))

    def remember(self, entry_id):
        self.calls.append(("remember", entry_id))

    def shutdown(self):
        self.calls.append(("shutdown",))

    def search_suggestions(self, turn_id):
        return self.suggestions.get(turn_id, [])

    def asks(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "ask"]


@pytest.fixture
def control():
    return Recorder()


@pytest.fixture
def win(qapp, control):
    w = MainWindow(control, tray=False, track_game=False)
    w.game_client = (0, 0, 1920, 1080)
    w.start()
    w.handle_event(READY)
    yield w
    w.shutdown()
    for window in w.windows().values():
        window.deleteLater()
    w.deleteLater()
    QCoreApplication.processEvents()


def pump(ms: int = 0) -> None:
    QTest.qWait(ms) if ms else QCoreApplication.processEvents()


def entry(text: str) -> JournalEntry:
    return JournalEntry(at=datetime.now(), who="supporter", text_pl=text, game_date="1444.11.11")


def line_text(w: MainWindow) -> str:
    msg = w.line.current()
    return (msg.text + msg.suffix) if msg else ""


# --------------------------------------------------------------------------- most zdarzeń

def test_bridge_delivers_events_on_gui_thread(qapp):
    bridge = EventBridge()
    seen: list[tuple[object, threading.Thread]] = []
    bridge.connect_to(lambda e: seen.append((e, threading.current_thread())))
    worker = threading.Thread(target=lambda: bridge.sink(READY), name="supporter-core")
    worker.start()
    worker.join()
    assert seen == []                      # nic nie wykonało się w wątku rdzenia
    deadline = time.monotonic() + 2
    while not seen and time.monotonic() < deadline:
        pump(10)
    assert seen and seen[0][0] is READY
    assert seen[0][1] is threading.main_thread()


def test_window_sink_from_thread_updates_widgets_on_gui_thread(win):
    t = threading.Thread(target=lambda: win.sink(StatusChanged("menu", "Wczytaj kampanię w EU4.")))
    t.start()
    t.join()
    pump(20)
    assert win.status_code == "menu"
    assert line_text(win) == "Wczytaj kampanię w EU4."


# --------------------------------------------------------------------------- pierwsze uruchomienie i klucze

def test_first_run_shows_only_key_card(win):
    win.handle_event(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć."))
    assert win.visible_windows() == ["key"]


def test_key_card_later_leaves_ribbon_and_ask_reopens_card(win):
    win.handle_event(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć."))
    win._key_later()
    assert win.visible_windows() == ["ribbon"]
    assert line_text(win) == texts.NO_KEY_LATER
    win.on_ask_clicked()
    assert win.visible_windows() == ["key"]


def test_key_pasted_with_line_breaks_is_cleaned_saved_and_never_shown(win, control, caplog):
    caplog.set_level(logging.DEBUG)
    win.handle_event(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć."))
    QApplication.clipboard().setText("  " + ANTHROPIC[:25] + "\r\n" + ANTHROPIC[25:] + "\n")
    pump()
    control.calls.clear()   # karta przy pokazaniu sama sprawdza schowek
    field = win.key.field
    QTest.keyClick(field, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    pump()
    assert ("save_api_key", ANTHROPIC) in control.calls
    assert field.text() == ""
    assert field.echoMode() == field.EchoMode.Password
    assert field.contextMenuPolicy() == Qt.ContextMenuPolicy.NoContextMenu
    assert ANTHROPIC not in caplog.text and ANTHROPIC[:25] not in caplog.text
    assert ANTHROPIC not in win.key.status.text()
    # po zapisie od razu zwój z polem pytania i komunikatem
    assert win.scroll_open and "scroll" in win.visible_windows() and "key" not in win.visible_windows()
    assert win.scroll.hint.text() == texts.KEY_SAVED_START
    QApplication.clipboard().clear()


def test_key_card_watches_clipboard_and_saves_automatically(win, control):
    QApplication.clipboard().setText("nic ciekawego")
    win.handle_event(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć."))
    pump()
    QApplication.clipboard().setText(ANTHROPIC + "\n")
    pump(20)
    assert ("save_api_key", ANTHROPIC) in control.calls
    QApplication.clipboard().clear()


def test_truncated_key_reports_length_and_saves_nothing(win, control):
    win.handle_event(StatusChanged("no_key", "x"))
    short = "sk-ant-api03-abcdefghijklmnopqrstuvwx"
    win._handle_key(short, "clipboard", "card")
    assert not any(c[0] == "save_api_key" for c in control.calls)
    assert win.key.status.text() == texts.KEY_TRUNCATED.format(n=len(short))
    assert short not in win.key.status.text()


def test_empty_clipboard_on_key_card(win):
    win.handle_event(StatusChanged("no_key", "x"))
    win._handle_key("", "clipboard", "card")
    assert win.key.status.text() == texts.KEY_NO_CLIPBOARD


def test_community_key_on_key_card_is_saved_not_rejected(win, fake_keyring):
    win.handle_event(StatusChanged("no_key", "x"))
    key = "sk-proj-" + "a1B2c3D4" * 6
    win._handle_key(key, "paste", "card")
    assert fake_keyring.store[("EU4 Supporter", "openai")] == key
    assert win.key.status.text() == texts.KEY_COMMUNITY_ON_START


def test_settings_single_key_field_routes_by_prefix(win, control, fake_keyring):
    win.open_settings(section="keys")
    sv = win.scroll.settings_view
    gemini = "AIza" + "SyD3x" * 7
    win._handle_key(gemini, "paste", "settings")
    assert fake_keyring.store[("EU4 Supporter", "gemini")] == gemini
    assert sv.key_result.text() == texts.COMMUNITY_KEY_SAVED.format(name="Gemini")
    assert sv.community_labels["gemini"].text() == "Gemini: zapisany ✓"
    assert sv.community_labels["openai"].text() == "OpenAI: brak"
    win._handle_key(ANTHROPIC, "clipboard", "settings")
    assert ("save_api_key", ANTHROPIC) not in control.calls   # stary klucz: najpierw pytanie
    sv.replace_key.click()
    assert ("save_api_key", ANTHROPIC) in control.calls
    assert sv.key_result.text() == texts.MAIN_KEY_SAVED_MSG
    win._handle_key("cokolwiek", "paste", "settings")
    assert sv.key_result.text() == texts.KEY_UNKNOWN


def test_delete_community_key_needs_named_second_click(win, fake_keyring):
    fake_keyring.store[("EU4 Supporter", "openai")] = "sk-proj-" + "x" * 40
    win.open_settings()
    sv = win.scroll.settings_view
    sv._remove_clicked("openai")
    assert sv.community_remove["openai"].text() == texts.REMOVE_KEY_FOREVER
    assert ("EU4 Supporter", "openai") in fake_keyring.store
    sv._remove_clicked("openai")
    assert ("EU4 Supporter", "openai") not in fake_keyring.store
    assert sv.key_result.text() == texts.KEY_REMOVED.format(name="OpenAI")


# --------------------------------------------------------------------------- tura

def test_turn_flow_streams_answer_and_shows_answer_line(win, control):
    assert win.submit("Kogo wybrać na rywali?")
    assert control.asks() == ["Kogo wybrać na rywali?"]
    card = win.scroll.cards[-1]
    win.handle_event(TurnStarted(1, "Kogo wybrać na rywali?"))
    assert card.state == RUNNING and win.busy
    assert line_text(win) == texts.READING
    assert win.ribbon.line.stop.isVisibleTo(win.ribbon)
    win.handle_event(Progress(1, "Sprawdzam sąsiadów…"))
    assert line_text(win) == "Sprawdzam sąsiadów…"
    win.handle_event(ActionDone(1, entry("Otworzyłem okno rywali")))
    assert line_text(win) == "Otworzyłem okno rywali"
    win.handle_event(AnswerDelta(1, "Zakon, Moskwa"))
    pump(150)
    assert card.verdict == "Zakon, Moskwa"
    answer = "Zakon, Moskwa i Węgry.\n\nTo sąsiedzi o podobnej sile."
    win.handle_event(TurnFinished(1, answer, (Source("Wiki", "https://eu4.paradoxwikis.com/Rivals"),),
                                  (entry("Otworzyłem okno rywali"),)))
    assert card.state == FINISHED and not win.busy
    assert card.verdict == "Zakon, Moskwa i Węgry."
    assert card.changed_link.text() == "Zmieniłem w grze: 1 rzecz ›"
    assert line_text(win) == "Cała odpowiedź ›"
    assert win.ribbon.heard.label.text() == "Zakon, Moskwa i Węgry." and win.ribbon.heard.isVisible()
    assert not win.ribbon.line.stop.isVisibleTo(win.ribbon)
    assert card.sources_box.isVisibleTo(card)
    assert card.meta_link.text() == texts.SAVE_AS_BUTTON


def test_question_while_busy_is_queued_and_sent_after_status(win, control):
    win.submit("Pierwsze")
    win.handle_event(TurnStarted(1, "Pierwsze"))
    assert win.submit("Drugie")
    second = win.scroll.cards[-1]
    assert second.state == QUEUED
    assert second.meta_note.text().startswith(texts.QUEUED)
    assert control.asks() == ["Pierwsze"]
    assert win.line.get("confirm").text == texts.QUEUED_LINE
    win.handle_event(TurnFinished(1, "Gotowe."))
    assert control.asks() == ["Pierwsze"]           # czeka na stan ≠ working albo 800 ms
    win.handle_event(StatusChanged("ready", "Gotowy."))
    assert control.asks() == ["Pierwsze", "Drugie"]
    win.handle_event(TurnStarted(2, "Drugie"))
    assert second.state == RUNNING and second.turn_id == 2


def test_queued_question_dispatched_after_800ms_without_status(win, control):
    win.submit("Pierwsze")
    win.handle_event(TurnStarted(1, "Pierwsze"))
    win.submit("Drugie")
    win.handle_event(TurnFinished(1, "Gotowe."))
    pump(900)
    assert control.asks() == ["Pierwsze", "Drugie"]


def test_busy_bounce_requeues_silently_and_retries(win, control):
    win.submit("Pytanie")
    card = win.scroll.cards[-1]
    win.handle_event(StatusChanged("working", busy_text()))
    assert card.state == QUEUED and not win.busy
    assert busy_text() not in line_text(win)
    pump(1100)
    assert control.asks() == ["Pytanie", "Pytanie"]


def test_queue_limit_keeps_text_in_field(win, control):
    win.submit("Pierwsze")
    win.handle_event(TurnStarted(1, "Pierwsze"))
    for i in range(MAX_QUEUE):
        assert win.submit(f"Pytanie {i}")
    win.open_scroll(CONVERSATION)
    win.scroll.field.setPlainText("Szóste")
    win._on_field_submitted("Szóste")
    assert len(win.queue) == MAX_QUEUE
    assert win.scroll.field.toPlainText() == "Szóste"
    assert win.scroll.hint.text() == texts.QUEUE_FULL


def test_input_is_never_blocked_while_working(win):
    win.open_scroll(CONVERSATION)
    win.submit("Pierwsze")
    win.handle_event(TurnStarted(1, "Pierwsze"))
    assert win.scroll.field.isEnabled() and not win.scroll.field.isReadOnly()
    assert win.ribbon.ask.isEnabled()


def test_stop_flushes_queue_and_resend(win, control):
    win.submit("Pierwsze")
    win.handle_event(TurnStarted(1, "Pierwsze"))
    win.submit("Drugie")
    queued = win.scroll.cards[-1]
    win.stop()
    assert ("stop",) in control.calls
    assert queued.state == UNSENT and win.queue == []
    assert line_text(win) == texts.STOPPING
    win.handle_event(TurnStopped(1))
    assert win.scroll.cards[0].state == STOPPED
    assert line_text(win) == texts.STOPPED
    win.resend(queued)
    assert control.asks()[-1] == "Drugie"


def test_hotkey_ask_toggles_scroll_and_never_stops(win, control):
    win.submit("Pierwsze")
    win.handle_event(TurnStarted(1, "Pierwsze"))
    win.on_hotkey_ask()
    assert win.scroll_open
    win.on_hotkey_ask()
    assert not win.scroll_open
    assert ("stop",) not in control.calls


def test_empty_ask_click_shows_hint(win, control):
    win.open_scroll(CONVERSATION)
    win.on_ask_clicked()
    assert win.scroll.hint.text() == texts.EMPTY_CLICK_HINT
    assert control.asks() == []


def test_turn_failed_with_key_message_offers_new_key(win):
    win.submit("Pytanie")
    win.handle_event(TurnStarted(1, "Pytanie"))
    win.handle_event(TurnFailed(1, "Klucz Claude nie działa. Wklej nowy klucz.", "401"))
    card = win.scroll.cards[-1]
    assert card.state == FAILED
    assert card.error_button.text() == texts.PASTE_NEW_KEY
    assert win.ribbon.seal.ring == theme.ERROR
    card.error_button.click()
    assert win.scroll.view == SETTINGS
    win._handle_key(ANTHROPIC, "paste", "settings")
    assert win.line.get("confirm").link == texts.RESEND
    assert win.ribbon.seal.ring == theme.GOLD


def test_turn_failed_without_started_binds_pending_card(win):
    win.submit("Pytanie")
    win.handle_event(TurnFailed(1, "Wklej klucz Claude, żeby zacząć."))
    card = win.scroll.cards[-1]
    assert card.state == FAILED and not win.busy


def test_new_conversation_dims_old_turns_and_flushes_queue(win, control):
    win.submit("Pierwsze")
    win.handle_event(TurnStarted(1, "Pierwsze"))
    win.submit("Drugie")
    win.new_conversation()
    assert ("new_conversation",) in control.calls
    assert all(c.dimmed for c in win.scroll.cards)
    assert win.queue == [] and win.scroll.cards[-1].state == UNSENT


# --------------------------------------------------------------------------- stany gry, wydarzenia

def test_no_game_shows_fix_card_and_folding_moves_text_to_line(win, control):
    win.handle_event(StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."))
    assert "fix" in win.visible_windows()
    assert win.fix.button.text() == texts.RECONNECT
    assert win.ribbon.ask.property("outlined") is True
    win.fix.button.click()
    assert ("retry_connection",) in control.calls
    win.fix.fold_link.click()
    assert win.visible_windows() == ["ribbon"]
    assert line_text(win).endswith(" ›")
    win.on_seal_clicked()
    win.close_scroll()
    assert "fix" not in win.visible_windows()      # zwinięta karta nie wraca sama
    win._on_line_clicked()
    assert "fix" in win.visible_windows()
    win.handle_event(StatusChanged("ready", "Gotowy."))
    assert "fix" not in win.visible_windows()
    assert line_text(win) == texts.CONNECTED


def test_menu_status_uses_line_without_card(win):
    win.handle_event(StatusChanged("menu", "Wczytaj kampanię w EU4."))
    assert "fix" not in win.visible_windows()
    assert line_text(win) == "Wczytaj kampanię w EU4."
    assert win.scroll.advisor.text() == texts.ADVISOR_NO_GAME


def test_seal_opens_the_conversation(win):
    win.ribbon.seal.click()
    assert win.scroll_open and win.scroll.view == CONVERSATION


def test_offline_status_offers_retry(win):
    win.handle_event(StatusChanged("offline", "Brak połączenia z internetem. Spróbuj za chwilę."))
    assert win.fix.button.text() == texts.RETRY
    assert win.ribbon.seal.ring == theme.ERROR


# --------------------------------------------------------------------------- sugestie Google i źródła

def test_search_suggestions_slot_hidden_until_given_and_threadsafe(win):
    win.submit("Pytanie")
    win.handle_event(TurnStarted(4, "Pytanie"))
    win.handle_event(TurnFinished(4, "Odpowiedź."))
    card = win.scroll.cards[-1]
    assert card.google_box.isHidden()
    html = '<div class="container"><a href="https://www.google.com/search?q=eu4">eu4</a></div>'
    t = threading.Thread(target=lambda: win.show_search_suggestions(4, [html, html]))
    t.start()
    t.join()
    pump(20)
    assert not card.google_box.isHidden()
    assert card.suggestions.html == [html]            # bez duplikatów
    win.show_search_suggestions(4, [])
    pump(20)
    assert card.google_box.isHidden()


def test_search_suggestions_fetched_from_core_after_finish(win, control):
    control.suggestions[6] = ["<div>Google</div>"]
    win.submit("Pytanie")
    win.handle_event(TurnStarted(6, "Pytanie"))
    win.handle_event(TurnFinished(6, "Odpowiedź."))
    assert win.scroll.cards[-1].suggestions.html == ["<div>Google</div>"]


def test_split_verdict_and_source_text():
    assert split_verdict("**Tak.** Rób unię.\n\nReszta") == ("Tak. Rób unię.", "Reszta")
    assert split_verdict("## Werdykt\n\n- a") == ("Werdykt", "- a")
    assert source_text(Source("Poland guide 1.37", "https://www.reddit.com/r/eu4/x")) == "Poland guide 1.37 · reddit.com ↗"


def test_non_http_sources_are_not_shown(win):
    win.submit("Pytanie")
    win.handle_event(TurnStarted(8, "Pytanie"))
    win.handle_event(TurnFinished(8, "Odp.", (Source("zły", "file:///C:/Windows"), Source("ok", "https://a.pl"))))
    card = win.scroll.cards[-1]
    assert card.sources_lay.count() == 2   # podpis „Źródła:” + jeden link


# --------------------------------------------------------------------------- szybkie akcje

def test_quick_actions_seeded_once_with_ui_defaults(tmp_path):
    store = load_quick_actions(tmp_path / "szybkie-akcje.json")
    assert [a.label for a in store.items] == DEFAULTS
    store.remove("Co teraz?")
    again = load_quick_actions(tmp_path / "szybkie-akcje.json")
    assert [a.label for a in again.items] == DEFAULTS[:2]   # bez ponownego dosiewania


def test_untouched_old_defaults_become_the_new_ones_and_own_buttons_stay(tmp_path):
    path = tmp_path / "szybkie-akcje.json"
    old = QuickActions(path)
    old.remove("Co teraz?")
    old.add("Ustaw kraj", "Ustaw mój kraj na start gry: alerty, rywale. Działaj sam, bez pytania.")
    old.add("Co teraz?", "Co teraz?")
    old.add("Co byś wybrał?", "W grze jest otwarte wydarzenie. Przeczytaj je.")
    old.add("Moje", "Moje pytanie")
    assert [a.label for a in load_quick_actions(path).items] == [*DEFAULTS, "Moje"]
    assert [a.label for a in QuickActions(path).items] == [*DEFAULTS, "Moje"]     # zapisane

    mine = QuickActions(tmp_path / "moje.json")
    mine.add("Ustaw kraj", "Moje własne polecenie")
    assert "Ustaw kraj" in [a.label for a in load_quick_actions(mine.path).items]


def test_the_old_three_things_button_asks_an_open_question_now(tmp_path):
    path = tmp_path / "szybkie-akcje.json"
    old = QuickActions(path)
    old.remove("Co teraz?")
    old.add("Moje", "Moje pytanie")
    old.add("Co teraz?", "Sprawdź moją sytuację w grze i podaj 3 najważniejsze rzeczy, które warto teraz zrobić.")
    old.add("Drugie", "Drugie pytanie")
    items = load_quick_actions(path).items
    assert [a.label for a in items] == ["Moje", "Co teraz?", "Drugie"]
    assert items[1].prompt == "Co teraz powinienem zrobić i dlaczego?"

    own = QuickActions(tmp_path / "moje.json")
    own.remove("Co teraz?")
    own.add("Co teraz?", "Podaj 5 rzeczy.")
    assert load_quick_actions(own.path).items[0].prompt == "Podaj 5 rzeczy."


def test_quick_action_click_sends_full_prompt_but_shows_label(win, control):
    action = win.quick.items[0]
    win._on_quick(action)
    assert control.asks() == [action.prompt]
    assert win.scroll.cards[-1].bubble.text() == DEFAULTS[0]


def test_save_as_button_and_undo(win):
    win.submit("Przygotuj mnie do wojny z Zakonem Krzyżackim")
    win.handle_event(TurnStarted(1, "Przygotuj mnie do wojny z Zakonem Krzyżackim"))
    win.handle_event(TurnFinished(1, "Gotowe."))
    card = win.scroll.cards[-1]
    win._on_save_link(card)
    assert card.name_field.text() == "Przygotuj mnie do wojny z"
    win._save_as_button(card, "Wojna z Zakonem")
    assert win.quick.items[-1].label == "Wojna z Zakonem"
    assert win.quick.items[-1].prompt == "Przygotuj mnie do wojny z Zakonem Krzyżackim"
    assert card.meta_link.text() == texts.UNDO
    win._undo_save(card)
    assert all(a.label != "Wojna z Zakonem" for a in win.quick.items)


def test_save_as_button_refuses_when_eight(win):
    for i in range(8 - len(win.quick.items)):
        win.quick.add(f"Przycisk {i}", "p")
    labels = [a.label for a in win.quick.items]
    win.submit("Nowe pytanie")
    win.handle_event(TurnStarted(1, "Nowe pytanie"))
    win.handle_event(TurnFinished(1, "Gotowe."))
    card = win.scroll.cards[-1]
    win._on_save_link(card)
    assert card.meta_link.text() == texts.BUTTONS_FULL
    win._save_as_button(card, "Nowy")
    assert [a.label for a in win.quick.items] == labels      # pierwszy przycisk nie wypadł po cichu


def test_save_link_only_under_last_finished_turn(win):
    for i in (1, 2):
        win.submit(f"P{i}")
        win.handle_event(TurnStarted(i, f"P{i}"))
        win.handle_event(TurnFinished(i, "Odp."))
        win.handle_event(READY)
    first, second = win.scroll.cards
    assert first.meta.isHidden()
    assert second.meta_link.text() == texts.SAVE_AS_BUTTON


def test_remove_quick_action_undo_and_restore_defaults(win):
    win._remove_quick("Co teraz?")
    assert [a.label for a in win.quick.items] == DEFAULTS[:2]
    win._undo_remove_quick()
    assert [a.label for a in win.quick.items] == DEFAULTS
    win._remove_quick(DEFAULTS[0])
    win._restore_quick()
    assert [a.label for a in win.quick.items][0] == DEFAULTS[0]
    assert win.scroll.settings_view.quick_note_label.text() == texts.QUICK_RESTORED.format(n=1, word="przycisk")
    win._restore_quick()
    assert win.scroll.settings_view.quick_note_label.text() == texts.QUICK_ALL_THERE
    reloaded = QuickActions(win.quick.path)
    assert [a.label for a in reloaded.items] == [a.label for a in win.quick.items]


# --------------------------------------------------------------------------- ustawienia UI

def test_mouse_lock_from_the_file_survives_a_change_of_another_setting(qapp, control, tmp_path):
    path = tmp_path / "ui.json"
    path.write_text('{"mouse_lock": false}', encoding="utf-8")
    w = MainWindow(control, tray=False, track_game=False, ui_settings_path=path)
    w.scroll.settings_view.save_talks.setChecked(True)
    w.shutdown()
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "mouse_lock": False, "read_aloud": True, "save_talks": True}


# --------------------------------------------------------------------------- tryb pokazowy (wątki jak w rdzeniu)

def test_demo_fake_control_end_to_end(qapp):
    from eu4_supporter.ui.demo import FakeControl
    fake = FakeControl(speed=200)
    w = MainWindow(fake, tray=False, track_game=False)
    fake.sink = w.sink
    w.start()
    fake.start()
    pump(20)
    assert w.status_code == "ready"
    w.submit("Jak zrobić unię z Litwą?")
    deadline = time.monotonic() + 5
    while (not w.scroll.cards or w.scroll.cards[-1].state != FINISHED) and time.monotonic() < deadline:
        pump(20)
    card = w.scroll.cards[-1]
    assert card.state == FINISHED and card.verdict
    assert card.suggestions.html                        # sugestie Google z FakeControl.search_suggestions
    fake.join()
    w.shutdown()
    assert ("shutdown", None) in fake.calls


# --------------------------------------------------------------------------- start aplikacji: rdzeń w tle

def test_core_loaded_in_background_gets_question_asked_while_loading(qapp, monkeypatch):
    import types

    from eu4_supporter.ui.app import load_core_in_background

    created: list[object] = []

    class FakeRuntime(Recorder):
        def __init__(self, sink):
            super().__init__()
            self.sink = sink
            self.started = threading.Event()
            created.append(self)

        def start(self):
            self.started.set()

        def ask(self, text):
            # prawdziwy rdzeń: ask przed start wykonuje się przed _setup → fałszywe „Wklej klucz…”
            assert self.started.is_set(), "pytanie poszło do rdzenia przed runtime.start()"
            super().ask(text)

    module = types.ModuleType("eu4_supporter.runtime")
    module.SupporterRuntime = FakeRuntime
    module.BUSY_TEXT = "Zajęty (z rdzenia)"
    monkeypatch.setitem(sys.modules, "eu4_supporter.runtime", module)
    import eu4_supporter
    monkeypatch.setattr(eu4_supporter, "runtime", module, raising=False)   # nigdy prawdziwy rdzeń w teście
    w = MainWindow(None, tray=False, track_game=False)
    w.start()
    assert line_text(w) == texts.STARTING
    assert w.submit("Pytanie w trakcie startu")          # pole działa, zanim rdzeń wstanie
    load_core_in_background(w)
    deadline = time.monotonic() + 3
    while w.control is None and time.monotonic() < deadline:
        pump(20)
    runtime = created[0]
    assert w.control is runtime
    assert w.loading_control is None
    assert runtime.asks() == ["Pytanie w trakcie startu"]
    assert runtime.started.wait(2)
    assert busy_text() == "Zajęty (z rdzenia)"
    w.handle_event(READY)
    assert w.line.get("recent").text == texts.READY       # „Uruchamiam się…” znika po pierwszym stanie
    assert line_text(w) == texts.WORKING                  # pytanie wysłane, Supporter pracuje
    w.shutdown()


def test_busy_text_does_not_import_core(monkeypatch):
    monkeypatch.delitem(sys.modules, "eu4_supporter.runtime", raising=False)
    assert busy_text() == "Supporter jeszcze pracuje. Poczekaj albo go zatrzymaj."
    assert "eu4_supporter.runtime" not in sys.modules


def test_openai_key_can_be_pasted_in_its_own_row_or_field(win, fake_keyring):
    from PySide6.QtWidgets import QApplication

    first, second = "sk-proj-" + "a" * 60, "sk-proj-" + "b" * 60
    saved = lambda: fake_keyring.store.get(("EU4 Supporter", "openai"))   # noqa: E731
    win.open_settings(section="keys")
    sv = win.scroll.settings_view
    assert sv.keys.name.text().startswith(texts.KEYS_NO_OPENAI)
    assert not sv.community_paste["openai"].isHidden() and not sv.key_field.isHidden()
    QApplication.clipboard().setText(ANTHROPIC)
    sv.community_paste["openai"].click()
    assert saved() is None and sv.key_result.text() == texts.WRONG_KEY.format(found="Claude", wanted="OpenAI")
    QApplication.clipboard().setText(f"OPENAI_API_KEY={first}\n")
    sv.community_paste["openai"].click()
    assert saved() == first and sv.key_result.text() == texts.OPENAI_KEY_SAVED
    assert ("EU4 Supporter", "gemini") not in fake_keyring.store
    sv.key_field.key_entered.emit(second, "paste")
    assert saved() == first and not sv.key_question.isHidden()
    sv.keep_key.click()
    assert saved() == first and sv.key_question.isHidden() and sv.key_result.text() == texts.KEY_KEPT
    sv.key_field.key_entered.emit(second, "paste")
    sv.replace_key.click()
    assert saved() == second
    sv.key_field.key_entered.emit(first, "paste")
    win.fold()   # wyjście z Ustawień: stary zostaje
    assert sv._replace is None and saved() == second


def test_a_named_key_is_never_taken_for_another_service():
    from eu4_supporter.ui.keys import classify_key, clean_key

    assert classify_key(clean_key("OPENAI_API_KEY=sk-proj-" + "a" * 40)) == "openai"
    assert classify_key(clean_key('export ANTHROPIC_API_KEY="sk-ant-' + "a" * 60 + '"')) == "anthropic"
    assert classify_key("cokolwiek-sk-" + "a" * 40) == "unknown"


class Checker:
    """Sprawdzanie klucza, które kończy się wtedy, gdy powie test."""

    def __init__(self) -> None:
        self.then = None

    def run(self, kind, key, then) -> None:
        self.kind, self.then = kind, then


def test_a_rejected_key_never_replaces_the_old_one(win, fake_keyring):
    old, new = "sk-proj-" + "a" * 60, "sk-proj-" + "b" * 60
    fake_keyring.store[("EU4 Supporter", "openai")] = old
    win.key_checker = checker = Checker()
    win.open_settings(section="keys")
    sv = win.scroll.settings_view
    win._handle_key(new, "paste", "settings")
    assert checker.kind == "openai" and sv.key_result.text() == texts.KEY_CHECKING
    checker.then("rejected")
    assert sv.key_result.text() == texts.KEY_REJECTED.format(name="OpenAI") and sv.key_question.isHidden()
    assert fake_keyring.store[("EU4 Supporter", "openai")] == old
    win._handle_key(new, "paste", "settings")
    checker.then("ok")
    assert not sv.key_question.isHidden()
    checker.then = None
    sv.replace_key.click()   # sprawdzony już klucz nie idzie drugi raz do dostawcy
    assert checker.then is None and fake_keyring.store[("EU4 Supporter", "openai")] == new
    assert sv.key_result.text() == texts.OPENAI_KEY_SAVED + texts.KEY_WORKS


def test_without_internet_the_key_is_saved_with_a_note(win, control):
    win.key_checker = checker = Checker()
    win.status_code = "no_key"
    win.open_settings(section="keys")
    win._handle_key(ANTHROPIC, "paste", "settings")
    assert ("save_api_key", ANTHROPIC) not in control.calls
    checker.then("unknown")
    assert ("save_api_key", ANTHROPIC) in control.calls
    assert win.scroll.settings_view.key_result.text() == texts.MAIN_KEY_SAVED_MSG + texts.KEY_UNCHECKED
