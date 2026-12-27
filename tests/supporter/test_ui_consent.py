"""Karta zgody: nic nie rusza w grze bez wyraźnego „zrób to” o tym, co gracz ma na ekranie."""

from __future__ import annotations

import pytest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from tests.supporter.overlay import (  # noqa: F401 - qapp i make to fixtury
    READY, answered, finish_talking, hear, line_text, make, qapp, settle, started,
)
from tests.supporter.test_voice import Hotkeys

from eu4_supporter.agent import loop  # noqa: E402
from eu4_supporter.contracts import (  # noqa: E402
    ConversationReset, ProposalClosed, ProposalShown, StatusChanged, TurnFailed, TurnFinished, TurnStarted,
    TurnStopped,
)
from eu4_supporter.ui import geometry, texts, theme  # noqa: E402
from eu4_supporter.ui.demo import PROPOSAL_LINES  # noqa: E402
from eu4_supporter.ui.main_window import HOTKEY_STOP, busy_text  # noqa: E402
from eu4_supporter.ui.ribbon import CONSENT_WAIT_MS  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION  # noqa: E402
from eu4_supporter.ui.turn import QUEUED, TurnCard  # noqa: E402

LINES = PROPOSAL_LINES[:1]
NOTE = "Zatrzymaj grę spacją i powiedz jeszcze raz: zrób to."


def asked(make, *, plain_yes: bool = True, lines: tuple[str, ...] = LINES, voice: bool = True):
    w = make(voice=voice)
    answered(w, 7, "Ustaw przywilej", lines=lines, plain_yes=plain_yes)
    w.control.calls.clear()
    return w


def ready(w) -> None:
    """Mija czas, w którym przyciski jeszcze nie działają."""
    w.ribbon.proposal._wait.stop()
    w.ribbon.proposal._enable(True)


def agreed(w) -> list[tuple]:
    return [c for c in w.control.calls if c[0] == "approve"]


# --------------------------------------------------------------------------- wygląd

def test_card_appears_when_the_turn_ends_and_asks_plainly(make):
    w = make()
    started(w, 7, "Ustaw przywilej")
    w.handle_event(ProposalShown(7, LINES))
    assert not w.ribbon.proposal.isVisible()       # Supporter jeszcze pisze wyjaśnienie
    w.handle_event(TurnFinished(7, "Nadam przywilej."))
    settle(w)
    row = w.ribbon.proposal
    assert row.isVisible() and not w.ribbon.heard.isVisible()
    assert [row.changes.itemAt(i).widget().text() for i in range(row.changes.count())] == list(LINES)
    assert line_text(w) == texts.CONSENT_SAY and w.ribbon.line.link.text() == texts.CONSENT_WHY
    assert w.ribbon.ask.property("outlined") is True      # jeden złoty przycisk na ekranie
    w.ribbon.line.link.click()
    settle(w)
    assert w.scroll_open and row.isVisible() and line_text(w) == texts.CONSENT_SAY
    assert not w.scroll.quick_bar.isVisible()


def test_without_voice_the_line_does_not_tell_to_speak(make):
    assert line_text(asked(make, voice=False)) == texts.CONSENT_WAITING


@pytest.mark.parametrize("count, note, height", [(1, "", 205), (3, NOTE, 297), (5, "", 362)])
def test_card_shows_every_change_in_full(make, count, note, height):
    w = asked(make, lines=PROPOSAL_LINES[:count])
    if note:
        w.handle_event(ProposalShown(7, PROPOSAL_LINES[:count], note=note))
    settle(w)
    row = w.ribbon.proposal
    labels = [row.changes.itemAt(i).widget() for i in range(row.changes.count())]
    assert (w.ribbon.width(), w.ribbon.height()) == (geometry.WIDTH, height)
    assert all(x.height() >= x.heightForWidth(x.width()) for x in labels)
    assert labels[0].text().startswith("1. ") is (count > 1)


def test_markup_in_a_line_is_only_text(make):
    w = asked(make, lines=("Nadać <b>przywilej</b> & coś",))
    lab = w.ribbon.proposal.changes.itemAt(0).widget()
    assert lab.text() == "Nadać <b>przywilej</b> & coś" and lab.textFormat() == Qt.TextFormat.PlainText


@pytest.mark.parametrize("place", [(0, 0), (1900, 1070), (900, 500), (0, 1000), (1700, 40), (900, 400), (700, 460)])
def test_conversation_with_the_card_stays_on_the_screen(make, place):
    w = asked(make, lines=PROPOSAL_LINES)
    w.ui_settings.bar_position = geometry.position_of(*place, (0, 0, 1920, 1080))
    w.open_scroll(CONVERSATION)
    settle(w)
    bar, talk = w.ribbon.geometry(), w.scroll.geometry()
    for rect in (bar, talk):
        assert 0 <= rect.left() and rect.right() < 1920 and 0 <= rect.top() and rect.bottom() < 1080, rect
    assert not bar.intersects(talk)


# --------------------------------------------------------------------------- przyciski

def test_text_of_the_order_is_the_same_as_in_the_core():
    assert texts.DO_IT == loop.CARRYING_OUT


def test_click_aimed_at_something_else_is_not_an_agreement(make):
    w = asked(make)
    row = w.ribbon.proposal
    QTest.mouseClick(row.do, Qt.MouseButton.LeftButton)
    QTest.mouseClick(row.dont, Qt.MouseButton.LeftButton)
    assert w.control.calls == [] and w.proposal is not None
    QTest.qWait(CONSENT_WAIT_MS + 80)
    assert row.do.isEnabled()
    w.handle_event(ProposalShown(7, LINES, note=NOTE))     # treść się zmieniła: od nowa
    assert not row.do.isEnabled()
    ready(w)
    w.hide_overlay()
    w.show_overlay()                                       # karta wyskakuje po Alt+Tab
    assert not row.do.isEnabled()


def test_double_click_agrees_once(make):
    w = asked(make)
    ready(w)
    w.ribbon.proposal.do.click()
    w.ribbon.proposal.do.click()
    w.ribbon.proposal.dont.click()
    assert w.control.calls == [("approve", 7)]
    card = w.scroll.cards[-1]
    assert (card.prompt, card.approves, card.quick) == (texts.DO_IT, 7, True) and w.busy
    assert not w.ribbon.proposal.isVisible()
    w.handle_event(TurnStarted(8, loop.CARRYING_OUT))
    assert w.scroll.cards[-1] is card and card.turn_id == 8
    w.handle_event(ProposalClosed(7))
    w.handle_event(TurnFinished(8, "Zrobione:\n\n- jedno\n- drugie"))
    assert w.ribbon.heard.label.text() == "Zrobione:\n- jedno\n- drugie" and w.proposal is None


def test_no_is_no(make):
    w = asked(make)
    ready(w)
    w.ribbon.proposal.dont.click()
    assert w.control.calls == [("decline", 7)] and w.proposal is None
    assert not w.ribbon.proposal.isVisible() and line_text(w) == texts.DECLINED


# --------------------------------------------------------------------------- głos i pisanie

SAID = [
    ("zrób to", True, "approve"), ("Tak.", True, "approve"), ("tak", False, "ask again"), ("zrób to", False, "approve"),
    ("nie", True, "decline"), ("ok", True, "ask again"), ("tak, ale tańszego", True, "ask"), ("Co to da?", True, "ask"),
]


@pytest.mark.parametrize("text, plain_yes, result", SAID)
@pytest.mark.parametrize("typed", [False, True])
def test_spoken_and_typed_answers(make, text, plain_yes, result, typed):
    w = asked(make, plain_yes=plain_yes)
    if typed:
        w.open_scroll(CONVERSATION)
        w.scroll.field.setPlainText(text)
        w._on_field_submitted(text)
        assert w.scroll.field.toPlainText() == ""
    else:
        hear(w, text)
    if result == "ask again":
        assert w.control.calls == [] and w.ribbon.proposal.note.text() == texts.CONSENT_SAY
        assert w.ribbon.proposal.isVisible()
    else:
        assert w.control.sent() == [(result, text if result == "ask" else 7)]


def test_answer_said_before_the_card_was_visible_never_agrees(make):
    w = make()
    started(w, 7, "Ustaw przywilej")
    w.talk()                                               # jeszcze nie wie, o co zapytam
    w.handle_event(ProposalShown(7, LINES))
    w.handle_event(TurnFinished(7, "Nadam przywilej."))
    finish_talking(w, "zrób to")
    assert not agreed(w) and w.ribbon.proposal.note.text() == texts.CONSENT_SAY

    w = asked(make)
    w.fold()
    hear(w, "zrób to")                                     # karta była zwinięta
    assert not agreed(w) and w.ribbon.proposal.isVisible()
    hear(w, "zrób to")
    assert agreed(w) == [("approve", 7)]


def test_answer_about_an_older_card_does_not_agree_to_the_new_one(make):
    w = asked(make)
    w.talk()
    w.handle_event(ProposalShown(9, PROPOSAL_LINES[1:2]))
    finish_talking(w, "zrób to")
    assert not agreed(w) and w.ribbon.proposal.shown.id == 9


def test_resend_quick_button_and_draft_never_agree(make):
    w = asked(make)
    w.resend(TurnCard("zrób to"))
    assert w.control.calls == [("ask", "zrób to")]

    w = asked(make)
    w._on_quick(type(w.quick.items[0])("Zrób to", "zrób to"))
    assert w.control.calls == [("ask", "zrób to")]

    w = asked(make)
    w.scroll.field.setPlainText("Zaczęte pytanie")
    hear(w, "zrób to")
    assert w.control.calls == [] and w.scroll.field.toPlainText() == "Zaczęte pytanie zrób to"


# --------------------------------------------------------------------------- rdzeń odpowiada inaczej niż zwykle

def test_bounced_agreement_is_sent_again_as_an_agreement(make):
    w = asked(make)
    w._approve(7)
    w.handle_event(StatusChanged("working", busy_text()))
    assert w.scroll.cards[-1].state == QUEUED and not w.ribbon.proposal.isVisible()
    w._dispatch_next()
    assert w.control.calls == [("approve", 7), ("approve", 7)]


def test_removing_the_bounced_agreement_brings_the_card_back(make):
    w = asked(make)
    w._approve(7)
    w.handle_event(StatusChanged("working", busy_text()))
    w.scroll.cards[-1].meta_link.click()
    assert w.ribbon.proposal.isVisible() and line_text(w) == texts.CONSENT_SAY


def test_pause_first_is_a_hint_not_an_error(make):
    w = asked(make)
    cards = len(w.scroll.cards)
    w._approve(7)
    w.handle_event(TurnStarted(8, texts.DO_IT))
    w.handle_event(ProposalShown(7, LINES, note=NOTE))
    w.handle_event(TurnFailed(8, NOTE))
    row = w.ribbon.proposal
    assert row.isVisible() and row.note.text() == NOTE and not row.do.isEnabled()
    assert len(w.scroll.cards) == cards and w.line.get("error") is None and w.ribbon.seal.ring == theme.GOLD
    assert line_text(w) == texts.CONSENT_SAY
    assert w.proposal.plain_yes                             # powtórka z rdzenia tego nie niesie i nie zmienia
    ready(w)
    row.do.click()
    assert agreed(w) == [("approve", 7), ("approve", 7)]


def test_repeat_does_not_allow_a_bare_yes(make):
    w = asked(make, plain_yes=False)
    w.handle_event(ProposalShown(7, LINES, note=NOTE))      # ``plain_yes`` domyślnie True
    hear(w, "tak")
    assert not agreed(w)


def test_failure_of_a_closed_proposal_is_an_error_without_resending(make):
    w = asked(make)
    w._approve(7)
    w.handle_event(TurnStarted(8, texts.DO_IT))
    w.handle_event(ProposalClosed(7))
    w.handle_event(TurnFailed(8, loop.GONE))
    card = w.scroll.cards[-1]
    assert line_text(w).startswith(loop.GONE) and w.ribbon.seal.ring == theme.ERROR
    w.open_scroll(CONVERSATION)
    assert card.error_box.isVisible() and not card.error_button.isVisible()


def test_interrupted_changes_cannot_be_sent_again(make):
    w = asked(make)
    w._approve(7)
    w.handle_event(TurnStarted(8, texts.DO_IT))
    w.handle_event(ProposalClosed(7))
    w.stop()
    w.handle_event(TurnStopped(8, (), "Zrobione:\n\n- jedno"))
    w.open_scroll(CONVERSATION)
    card = w.scroll.cards[-1]
    assert card.stopped_row.isVisible() and not card.stopped_resend.isVisible()
    card = TurnCard(texts.DO_IT)
    card.approves = 7
    card.set_unsent()
    assert card.meta_link.isHidden()


# --------------------------------------------------------------------------- kolejka i zamykanie

def waiting(make):
    """Pytanie zadane w czasie pracy, która skończyła się kartą zgody."""
    w = make()
    started(w, 7, "Ustaw przywilej")
    w.submit("A co z Litwą?")
    w.handle_event(ProposalShown(7, LINES))
    w.handle_event(TurnFinished(7, "Nadam przywilej."))
    w.handle_event(READY)
    w._dispatch_next()
    assert w.control.sent() == [("ask", "Ustaw przywilej")] and w.ribbon.proposal.isVisible()
    return w


def test_queue_waits_for_the_decision_and_then_goes(make):
    w = waiting(make)
    ready(w)
    w.ribbon.proposal.dont.click()
    assert w.dispatch_timer.isActive()
    w._dispatch_next()
    assert w.control.sent()[1:] == [("decline", 7), ("ask", "A co z Litwą?")]

    w = waiting(make)
    w._approve(7)
    w.handle_event(TurnStarted(8, texts.DO_IT))
    w.handle_event(ProposalClosed(7))
    w.handle_event(TurnFinished(8, "Zrobione."))
    w.handle_event(READY)
    assert w.control.sent()[1:] == [("approve", 7), ("ask", "A co z Litwą?")]


def test_stop_means_no_but_first_only_silences(make):
    w = asked(make)
    w.hotkeys = Hotkeys()
    w._sync_hotkeys()
    assert HOTKEY_STOP in w.hotkeys.on
    w.speaker.say("Ustawić?")
    w.stop()
    assert w.proposal is not None and w.control.calls == []
    w.stop()
    assert w.control.calls == [("decline", 7)] and w.proposal is None
    assert HOTKEY_STOP not in w.hotkeys.on


def test_closed_by_the_core(make):
    w = asked(make)
    w.handle_event(ProposalClosed(3, "inna"))
    assert w.ribbon.proposal.isVisible()
    w.handle_event(ProposalClosed(7, loop.OTHER_GAME))
    assert not w.ribbon.proposal.isVisible() and w.ribbon.ask.property("outlined") is False
    assert line_text(w) == texts.NOTHING_CHANGED and w.ribbon.heard.label.text() == loop.OTHER_GAME
    assert w.collapse_timer.interval() > 15_000             # widać je całe 15 s

    w = asked(make)
    w.new_conversation()
    assert w.control.calls == [("new_conversation",)]
    w.handle_event(ProposalClosed(7))
    assert not w.ribbon.proposal.isVisible() and line_text(w) == texts.READY


def test_fold_and_other_campaign_do_not_decide_for_the_player(make):
    w = asked(make)
    w.fold()
    w.handle_event(ProposalClosed(7, loop.OTHER_CAMPAIGN))
    w.handle_event(ConversationReset(loop.OTHER_CAMPAIGN))
    assert w.control.calls == [] and w.visible_windows() == ["ribbon"] and w.ribbon.width() == geometry.PILL_W


def test_dragging_by_the_gold_button_moves_the_bar_and_agrees_to_nothing(make):
    from tests.supporter.test_voice import drag
    w = asked(make)
    ready(w)
    drag(w.ribbon.proposal.do, -300, -100)
    assert w.control.calls == [] and w.ui_settings.bar_position is not None


def test_new_question_removes_the_card_through_the_core(make):
    w = asked(make)
    hear(w, "Co to jest gildia?")
    assert w.control.calls == [("ask", "Co to jest gildia?")]
    assert w.ribbon.heard.label.text() == "„Co to jest gildia?”" and not w.ribbon.proposal.isVisible()
    w.handle_event(ProposalClosed(7))
    w.handle_event(TurnStarted(8, "Co to jest gildia?"))
    w.handle_event(TurnFinished(8, "Związek kupców."))
    assert not w.ribbon.proposal.isVisible() and line_text(w) == "Cała odpowiedź ›"
