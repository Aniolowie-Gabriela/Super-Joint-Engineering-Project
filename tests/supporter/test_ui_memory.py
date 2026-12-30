"""Pamięć kampanii w nakładce: „Zapamiętałem… Cofnij”, lista w Ustawieniach i nowa rozmowa po wczytaniu innej kampanii."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

from tests.supporter.overlay import (  # noqa: F401 - qapp i make to fixtury
    answered, line_text, make, qapp, settle, started,
)

from eu4_supporter.contracts import (  # noqa: E402
    ConversationReset, MemoryChanged, MemoryEntry, MemoryNote, Reminder, StatusChanged, TurnFinished,
)
from eu4_supporter.ui import texts  # noqa: E402
from eu4_supporter.ui.line import LineMessage  # noqa: E402
from eu4_supporter.ui.main_window import HOTKEY_STOP  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION, SETTINGS  # noqa: E402
from eu4_supporter.ui.settings import UiSettings  # noqa: E402
from eu4_supporter.ui.widgets import NoteRow  # noqa: E402

NOTE = "Zapamiętałem: „Gracz nie chce kolonii, stawia na podboje na lądzie i nie da się od tego odwieść.”"
RESET = "To inna kampania, więc zaczynam nową rozmowę."


def told(w, turn_id: int = 1, note: str = NOTE, undo: bool = True) -> None:
    started(w, turn_id, f"Pytanie {turn_id}")
    w.handle_event(MemoryNote(turn_id, note, undo))
    w.handle_event(TurnFinished(turn_id, "**Dobrze.**\n\nBędę o tym pamiętał."))
    settle(w)


def test_note_stands_under_the_answer_on_the_bar(make):
    w = make()
    told(w)
    row = w.ribbon.memory
    assert w.ribbon.heard.isVisible() and row.isVisible() and row.label.text() == NOTE
    assert row.y() > w.ribbon.heard.y() and row.label.height() >= row.label.heightForWidth(row.label.width())
    row.link.click()
    assert ("undo_memory", 1) in w.control.calls and row.label.text() == NOTE    # zmieni to dopiero rdzeń
    w.handle_event(MemoryNote(1, "Cofnąłem, jest jak przedtem.", undo=False))
    assert row.label.text() == "Cofnąłem, jest jak przedtem." and not row.link.isVisible()
    started(w, 2, "Następne")
    assert not row.isVisible()


def test_note_in_the_conversation_and_undo_only_in_the_last_answer(make):
    w = make()
    told(w, 1)
    w.open_scroll(CONVERSATION)
    first = w.scroll.cards[0].memory_row
    assert first.isVisible() and first.label.text() == NOTE and first.link.isVisible()
    assert not w.ribbon.memory.isVisible()                    # to samo jest już w rozmowie
    first.link.click()
    assert ("undo_memory", 1) in w.control.calls
    told(w, 2)
    second = w.scroll.cards[1].memory_row
    assert first.isVisible() and not first.link.isVisible() and second.link.isVisible()
    w.handle_event(MemoryNote(2, "Nie mogę tego zapisać na dysku. Spróbuj jeszcze raz."))
    assert second.link.isVisible() and second.label.text().startswith("Nie mogę")
    w.new_conversation()
    assert second.isVisible() and not second.link.isVisible()


def test_undo_waits_for_the_end_of_the_turn(make):
    w = make()
    started(w)
    w.open_scroll(CONVERSATION)
    w.handle_event(MemoryNote(1, NOTE))
    assert w.scroll.cards[-1].memory_row.isVisible() and not w.scroll.cards[-1].memory_row.link.isVisible()


# --------------------------------------------------------------------------- lista w Ustawieniach

ENTRIES = (
    MemoryEntry("1", "Gracz chce unii z Litwą", "1444.11.11"),
    MemoryEntry("2", "Gracz nie chce kolonii", "1445.2.3"),
    MemoryEntry("4", "Gracz woli krótkie wojny"),
)


def rows(w) -> list[NoteRow]:
    lay = w.scroll.settings_view.memory_rows
    return [lay.itemAt(i).widget() for i in range(lay.count())]


def shown(w) -> list[tuple[str, str]]:
    return [(row.label.text(), "" if row.link.isHidden() else row.link.text()) for row in rows(w)]


def test_list_is_newest_first_and_every_entry_can_go(make):
    w = make()
    w.open_settings()
    assert shown(w) == [(texts.MEMORY_UNKNOWN, "")]
    w.handle_event(MemoryChanged(True))
    assert shown(w) == [(texts.MEMORY_EMPTY, "")]
    w.handle_event(MemoryChanged(True, ENTRIES))
    assert shown(w) == [("Gracz woli krótkie wojny", "Usuń"), ("Gracz nie chce kolonii (3 lutego 1445)", "Usuń"),
                        ("Gracz chce unii z Litwą (11 listopada 1444)", "Usuń")]
    rows(w)[1].link.click()
    assert w.control.calls[-1] == ("forget", "2")
    gone = MemoryEntry("2", "Gracz nie chce kolonii", "1445.2.3", removed=True)
    w.handle_event(MemoryChanged(True, (ENTRIES[0], gone, ENTRIES[2])))
    assert shown(w)[1] == ("Usunąłem: „Gracz nie chce kolonii”", "Cofnij")        # na tym samym miejscu
    rows(w)[1].link.click()
    assert w.control.calls[-1] == ("remember", "2")
    w.handle_event(MemoryChanged(False, ENTRIES))
    assert shown(w) == [(texts.MEMORY_UNKNOWN, "")]


def test_long_entries_stay_inside_the_window(make):
    w = make()
    w.handle_event(MemoryChanged(True, tuple(
        MemoryEntry(str(i), "Gracz " + "nie-chce-żadnych-kolonii-i-bardzo-lubi-podboje " * 3, "1445.2.3")
        for i in range(15))))
    w.open_settings()
    w.scroll.settings_view.keys.open()
    settle(w)
    page = w.scroll.settings
    assert page.inner.width() <= page.viewport().width() <= 340
    for row in rows(w):
        assert row.link.mapTo(page.inner, row.link.rect().topRight()).x() <= page.viewport().width()
        assert row.label.height() >= row.label.heightForWidth(row.label.width())


def test_problem_with_saving_is_said_once(make):
    w = make()
    w.handle_event(MemoryChanged(True, ENTRIES, "Nie mogę tego zapisać. Spróbuj jeszcze raz."))
    assert line_text(w) == "Nie mogę tego zapisać. Spróbuj jeszcze raz." and w.line.current_slot() == "confirm"


# --------------------------------------------------------------------------- inna kampania

def test_other_campaign_between_questions(make):
    w = make()
    told(w)
    w.handle_event(ConversationReset(RESET))
    assert w.scroll.cards[0].dimmed and w.line.get("answer") is None and not w.ribbon.heard.isVisible()
    assert not w.scroll.cards[0].memory_row.link.isVisible()


def test_other_campaign_noticed_after_the_question_started(make):
    w = make()
    answered(w, 1, "Stare")
    started(w, 2, "Nowe")
    w.submit("W kolejce")
    w.handle_event(ConversationReset(RESET))
    old, new, queued = w.scroll.cards
    assert old.dimmed and not new.dimmed and not queued.dimmed
    lay = w.scroll.turns_lay
    assert lay.indexOf(old) < lay.indexOf(new) - 1             # kreska stoi między starą a nową rozmową
    assert lay.itemAt(lay.indexOf(new) - 1).widget().findChildren(type(old.meta_note))[0].text() == RESET
    w.handle_event(TurnFinished(2, "Odpowiedź."))
    assert line_text(w) == "Cała odpowiedź ›" and not new.dimmed


def test_new_conversation_says_what_stays():
    assert texts.NEW_CONVERSATION_DONE == "Zacząłem nową rozmowę. Z poprzedniej zostaje to, co zapamiętałem."


# --------------------------------------------------------------------------- plany i przypominanie

PLAN = MemoryEntry("plan-1", "Wojna z Granadą, od 1447.9.1", plan=True)


def plan_rows(w) -> list[NoteRow]:
    lay = w.scroll.settings_view.plan_rows
    return [lay.itemAt(i).widget() for i in range(lay.count())]


def test_plans_have_their_own_list_and_every_one_can_go(make):
    w = make()
    w.open_settings()
    w.handle_event(MemoryChanged(True, ENTRIES))
    title = w.scroll.settings_view.plans_title
    assert not title.isVisible() and plan_rows(w) == []          # bez planów nie ma o czym mówić
    w.handle_event(MemoryChanged(True, (*ENTRIES, PLAN)))
    row, = plan_rows(w)
    assert title.isVisible() and row.label.text() == "Wojna z Granadą, od 1 września 1447" and len(rows(w)) == len(ENTRIES)
    row.link.click()
    assert w.control.calls[-1] == ("forget", "plan-1")
    w.handle_event(MemoryChanged(True, (replace(PLAN, removed=True),)))
    row, = plan_rows(w)
    assert shown(w) == [(texts.MEMORY_EMPTY, "")] and row.link.text() == "Cofnij"
    row.link.click()
    assert w.control.calls[-1] == ("remember", "plan-1")


def in_talk(w) -> int:
    lay = w.scroll.turns_lay
    return sum("Granad" in found.text() for i in range(lay.count()) if (item := lay.itemAt(i).widget()) is not None
               for found in item.findChildren(QLabel) if item not in w.scroll.cards)


def test_a_reminder_is_shown_over_the_last_answer_and_said_aloud(make):
    w = make()
    answered(w)
    w.handle_event(Reminder("Przypominam: Wojna z Granadą. Od 1447.9.1 jest sama."))
    text = "Przypominam: Wojna z Granadą. Od 1 września 1447 jest sama."
    assert w.line.current_slot() == "reminder" and w.line.current().full == text and line_text(w) == texts.HIDE_REMINDER
    assert w.speaker.said[-1] == text
    w.line.current().on_click()
    assert w.line.current_slot() != "reminder"


@pytest.mark.parametrize("page", [CONVERSATION, SETTINGS])
def test_a_reminder_is_seen_also_with_the_window_open(make, page):
    w = make()
    answered(w)
    w.open_scroll(page)
    w.handle_event(Reminder("Przypominam: Wojna z Granadą."))
    settle(w)
    assert w.ribbon.heard.isVisible() and "Granad" in w.ribbon.heard.label.text() and in_talk(w) == 1


def test_a_reminder_waits_in_the_talk_when_the_bar_is_folded_or_asks_for_consent(make):
    w = make()
    answered(w)
    w.fold()
    w.handle_event(Reminder("Przypominam: Wojna z Granadą."))
    assert w.line.get("reminder") is None and in_talk(w) == 1 and w.ribbon.seal.unread
    w = make()
    answered(w, lines=("Edykt w Krakowie",))
    w.handle_event(Reminder("Przypominam: Wojna z Granadą."))
    assert w.line.get("reminder") is None and w.ribbon.proposal.isVisible() and in_talk(w) == 1


LONG = "**Bierz doradcę.**\n\n" + "\n\n".join(["Akapit, który zajmuje kilka linijek w oknie rozmowy i spycha resztę w dół. " * 4] * 6)


def seen_in_talk(w) -> bool:
    page = w.scroll.conversation
    found = next(label for label in page.inner.findChildren(QLabel) if "Granad" in label.text())
    top = found.mapTo(page.viewport(), found.rect().topLeft()).y()
    return 0 <= top and top + found.height() <= page.viewport().height()


@pytest.mark.parametrize("hidden_by", ["folded", "error"])
def test_the_dot_leads_to_a_reminder_that_was_not_seen(make, hidden_by):
    w = make()
    answered(w, answer=LONG)
    if hidden_by == "folded":
        w.fold()
    else:
        w.line.set("error", LineMessage("Klucz OpenAI nie działa.", pinned=True))
    w.handle_event(Reminder("Przypominam: Wojna z Granadą."))
    assert w.ribbon.seal.unread
    w._unfold()
    assert w.ribbon.seal.unread                                  # samo rozwinięcie paska jeszcze niczego nie pokazało
    w.open_scroll(CONVERSATION)
    settle(w, 50)
    assert seen_in_talk(w) and not w.ribbon.seal.unread


def test_a_reminder_gives_way_to_the_next_question_and_shows_itself_while_spoken(make):
    w = make()
    w.handle_event(Reminder("Przypominam: Wojna z Granadą."))
    w._show_speech()                                             # głośnik ruszył, a odpowiedzi jeszcze nie było
    assert w.line.current_slot() == "speech" and "Granad" in w.ribbon.heard.label.text() and not w.ribbon.memory.isVisible()
    w.handle_event(Reminder("Masz już 900 punktów."))
    assert w.line.get("reminder").full == "Przypominam: Wojna z Granadą.\nMasz już 900 punktów."
    w.submit("Co z tą Granadą?")
    assert w.line.get("reminder") is None and w.line.get("speech") is None


def test_a_reminder_never_talks_over_an_answer_or_the_player(make):
    w = make()
    started(w, 1, "Co wybrać?")
    before = list(w.speaker.said)
    w.handle_event(Reminder("Przypominam: Wojna z Granadą."))
    assert w.speaker.said == before and w.line.get("reminder") is not None


# --------------------------------------------------------------------------- skrót „Zatrzymaj”

def press(w, key) -> None:
    QTest.keyClick(w.scroll.settings_view.stop_key, key)


def test_a_taken_stop_key_is_said_before_it_is_needed_and_can_be_changed(make):
    from tests.supporter.test_voice import Hotkeys
    w = make()
    w.hotkeys, w._stop_key_checked = Hotkeys(taken=("X", "Q")), False
    w._sync_hotkeys()
    assert line_text(w) == texts.STOP_KEY_TAKEN.format(key="X") + " ›" and HOTKEY_STOP not in w.hotkeys.on
    row = w.scroll.settings_view.stop_key
    w.open_settings("stop_key")
    row.change.click()
    assert row.name.text() == texts.STOP_KEY_PRESS
    for key in (Qt.Key.Key_Q, Qt.Key.Key_A):                     # zajęty przez inny program i przez „Zapytaj”
        press(w, key)
        assert row.name.text() == texts.STOP_KEY_BUSY.format(key=chr(key)) and row.waiting
    press(w, Qt.Key.Key_K)
    assert row.name.text() == "Zatrzymywanie: Ctrl+Shift+K ✓" and w.ui_settings.stop_key == "K" and "zajęty" not in line_text(w)
    started(w, 1, "Co wybrać?")
    w._sync_hotkeys()
    assert w.hotkeys.on[HOTKEY_STOP] == ("K", False) and w.current.stop_button.text() == "Zatrzymaj (Ctrl+Shift+K)"
    assert UiSettings.load().stop_key == "K"


def test_trying_a_taken_letter_keeps_the_old_key_working(make):
    from tests.supporter.test_voice import Hotkeys
    w = make()
    w.hotkeys = Hotkeys(taken=("Q",))
    started(w, 1, "Co wybrać?")
    w._sync_hotkeys()
    w.open_settings("stop_key")
    w.scroll.settings_view.stop_key.start()
    press(w, Qt.Key.Key_Q)
    assert w.hotkeys.on[HOTKEY_STOP] == ("X", False)


def test_a_taken_key_is_said_when_the_game_connects_and_stays_in_settings(make):
    from tests.supporter.test_voice import Hotkeys
    w = make(StatusChanged("no_game", "Włącz EU4."))
    w.hotkeys, w._stop_key_checked = Hotkeys(taken=("X",)), False
    w._sync_hotkeys()
    assert "zajęty" not in line_text(w)                          # bez gry i tak nie ma czego zatrzymywać
    w.handle_event(StatusChanged("ready", "Gotowy."))
    assert "Ctrl+Shift+X jest zajęty" in line_text(w)
    assert w.scroll.settings_view.stop_key.name.text() == texts.STOP_KEY_DEAD.format(key="X")


def test_escape_keeps_the_old_key(make):
    w = make()
    row = w.scroll.settings_view.stop_key
    w.open_settings("stop_key")
    row.change.click()
    press(w, Qt.Key.Key_Escape)
    assert row.name.text() == "Zatrzymywanie: Ctrl+Shift+X" and not row.waiting


def test_the_tester_knows_that_talks_are_saved(make, monkeypatch):
    monkeypatch.setenv("SUPPORTER_TESTER", "1")
    w = make()
    assert w.scroll.intro.text().startswith(texts.TEST_INTRO)
    w._save_ui_settings()
    assert json.loads(UiSettings.default_path().read_text(encoding="utf-8"))["save_talks"] is True
