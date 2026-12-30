"""Okno rozmowy samo dopasowuje się do gotowej odpowiedzi (decyzja właściciela 2026-12-30)."""

from __future__ import annotations

import json

import pytest

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QPlainTextEdit

from tests.supporter.overlay import answered, make, qapp, settle, started  # noqa: F401 - qapp i make to fixtury

from eu4_supporter.contracts import (  # noqa: E402
    AnswerDelta, ConversationReset, ProposalShown, Reminder, Spoken, TurnFailed, TurnFinished, TurnStarted,
)
from eu4_supporter.ui import geometry, texts  # noqa: E402
from eu4_supporter.ui.scroll import CONVERSATION  # noqa: E402
from eu4_supporter.ui.settings import UiSettings  # noqa: E402
from eu4_supporter.ui.turn import UNSENT  # noqa: E402

START = geometry.SIZES[geometry.START]


def words(paragraphs: int) -> str:
    return "Nadaj przywilej.\n\n" + "\n\n".join(
        f"{i}. **Krok {i}:** " + "zrób to, bo inaczej stracisz co miesiąc trochę podatków. " * 3 for i in range(1, paragraphs + 1))


def seen(w) -> bool:
    """Całą ostatnią kartę widać bez przewijania."""
    page, card = w.scroll.conversation, w.scroll.cards[-1]
    top = card.mapTo(page.viewport(), QPoint(0, 0)).y()
    return 0 <= top and top + card.height() <= page.viewport().height()


@pytest.mark.parametrize("paragraphs, width", [(1, 340), (4, 340), (7, 500)])
def test_the_whole_answer_is_seen_and_the_window_widens_only_when_height_is_not_enough(make, paragraphs, width):
    w = make()
    answered(w, 1, "Pierwsze", answer=words(9))   # wcześniejsza długa odpowiedź nie powiększa okna następnej
    answered(w, 2, "Drugie", answer=words(paragraphs))
    w.open_scroll(CONVERSATION)
    assert w.scroll.width() == width   # od razu, bez skoku po otwarciu
    settle(w, 20)
    assert w.scroll.width() == width == w.ribbon.width() and seen(w)
    room = w._layout_of(geometry.START, all_room=True).scroll_max
    if width > geometry.WIDTH:
        assert w.scroll.answer_height(w.scroll.cards[-1], geometry.WIDTH) > room


def test_an_answer_longer_than_the_screen_takes_all_the_room_and_scrolls(make):
    w = make()
    answered(w, 1, "Co teraz?", answer=words(30))
    w.open_scroll(CONVERSATION)
    settle(w, 20)
    assert (w.scroll.width(), w.scroll.height()) == (geometry.SIZES[-1][0], w.layout.scroll_max)
    assert w.scroll.conversation.verticalScrollBar().maximum() > 0


def test_window_stands_still_while_the_answer_is_written_and_steps_back_for_the_next_question(make):
    w = make()
    started(w, 1, "Co teraz?")
    w.open_scroll(CONVERSATION)
    text, sizes = words(7), set()
    for at in range(0, len(text), 150):
        w.handle_event(AnswerDelta(1, text[at:at + 150]))
        w.scroll.cards[-1]._render_answer()
        settle(w)
        sizes.add((w.scroll.width(), w.scroll.height() > START[1]))
    assert sizes == {(START[0], False)}
    w.handle_event(TurnFinished(1, text))
    settle(w, 20)
    assert w.scroll.width() > START[0] and seen(w)
    started(w, 2, "A potem?")
    settle(w, 20)
    assert w.scroll.width() == START[0] and w.scroll.height() <= START[1]


def test_minus_always_makes_the_fitted_window_smaller_and_plus_brings_it_back(make):
    for paragraphs in (1, 4, 7, 30):
        w = make()
        answered(w, 1, "Co teraz?", answer=words(paragraphs))
        w.open_scroll(CONVERSATION)
        settle(w, 20)
        fitted = w.scroll.width(), w.scroll.height()
        w.scroll.smaller.click()
        settle(w, 20)
        assert w.scroll.height() < fitted[1] and w.scroll.width() <= fitted[0]
        while w.scroll.bigger.isEnabled():
            w.scroll.bigger.click()
        settle(w, 20)
        assert (w.scroll.width(), w.scroll.height()) == fitted


def test_chosen_size_is_kept_and_no_choice_means_fitted(tmp_path):
    path = tmp_path / "ui.json"
    assert UiSettings.load(path).size == geometry.FITTED
    path.write_text(json.dumps({"window": 2}), encoding="utf-8")
    settings = UiSettings.load(path)
    assert settings.size == 2 and settings.save(path) and UiSettings.load(path).size == 2


def test_consent_card_over_a_long_answer_is_whole_and_nothing_jumps(make):
    w = make()
    started(w, 1, "Ustaw kraj")
    w.open_scroll(CONVERSATION)
    w.handle_event(ProposalShown(1, tuple(f"Nadam przywilej numer {i}, który daje jeden punkt miesięcznie" for i in range(4))))
    w.handle_event(TurnFinished(1, words(7)))
    settle(w, 20)
    row, sizes = w.ribbon.proposal, set()
    for _ in range(6):
        w._sync_ribbon()
        settle(w)
        sizes.add((w.scroll.geometry().getRect(), w.ribbon.geometry().getRect()))
        assert row.isVisible() and row.height() == row.layout().totalHeightForWidth(w.ribbon.width())
    assert len(sizes) == 1 and w.scroll.y() >= 0 and w.scroll.geometry().bottom() < w.ribbon.y()


def top_line(w) -> str:
    """Pierwsza linijka tekstu na górze widoku."""
    view = w.scroll.conversation.viewport()
    for card in w.scroll.cards:
        at = card.body.mapFromGlobal(view.mapToGlobal(QPoint(40, 6)))
        if 0 <= at.y() < card.body.height():
            cursor = card.body.cursorForPosition(at)
            return f"{card.turn_id}: {cursor.block().text()[:40]} +{cursor.positionInBlock() // 40}"
    return ""


def test_reading_an_earlier_answer_is_not_disturbed_when_the_new_one_is_ready(make):
    w = make()
    for turn in (1, 2, 3):
        answered(w, turn, f"Pytanie {turn}", answer=words(8))
    started(w, 4, "A teraz?")
    w.open_scroll(CONVERSATION)
    settle(w, 20)
    bar = w.scroll.conversation.verticalScrollBar()
    bar.setValue(w.scroll.cards[2].y() + 300)     # gracz wraca do odpowiedzi 3
    settle(w, 20)
    reading, window = top_line(w), w.scroll.geometry().getRect()
    assert reading.startswith("3: ")
    w.handle_event(TurnFinished(4, words(7)))
    settle(w, 20)
    assert top_line(w) == reading and w.scroll.geometry().getRect() == window
    bar.setValue(w.scroll.cards[3].y() - 20)      # zjeżdża do nowej
    settle(w, 20)
    assert w.scroll.width() > START[0] and seen(w)
    bar.setValue(w.scroll.cards[2].y())           # i znów w górę: okno zostaje
    settle(w, 20)
    assert w.scroll.width() > START[0]


def test_going_up_and_back_down_while_waiting_still_fits_the_answer(make):
    w = make()
    answered(w, 1, "Pierwsze", answer=words(8))
    started(w, 2, "Drugie")
    w.open_scroll(CONVERSATION)
    w.scroll.allow_quick(False)
    settle(w, 20)
    page = w.scroll.conversation
    bar, card = page.verticalScrollBar(), w.scroll.cards[-1]
    bar.setValue(0)
    bar.setValue(bar.maximum())
    assert card.mapTo(page.viewport(), QPoint(0, 0)).y() > page.viewport().height() // 2   # krótka karta na samym dole
    w.handle_event(TurnFinished(2, words(7)))
    settle(w, 20)
    assert w.scroll.width() > START[0] and seen(w)


def test_removed_card_does_not_leave_the_window_small(make):
    w = make()
    started(w, 1, "Co teraz?")
    w.open_scroll(CONVERSATION)
    w.submit("Do usunięcia")
    w.scroll.cards[-1].meta_link.click()
    w.handle_event(TurnFinished(1, words(7)))
    settle(w, 20)
    assert len(w.scroll.cards) == 1 and w.scroll.width() > START[0] and seen(w)


def test_failed_consent_brings_the_reasons_back(make):
    w = make()
    answered(w, 1, "Ustaw kraj", answer=words(5), lines=("Nadam przywilej",))
    w.open_scroll(CONVERSATION)
    settle(w, 20)
    before = w.scroll.geometry().getRect()
    w.ribbon.proposal._enable(True)
    w.ribbon.proposal.do.click()
    w.handle_event(TurnStarted(2, "Zrób to"))
    w.handle_event(TurnFailed(2, "Najpierw zatrzymaj grę."))
    settle(w, 20)
    assert w.proposal is not None and w.scroll.width() == before[2] and w.scroll.shown is w.scroll.cards[0]
    assert w.scroll.height() > START[1] - w.ribbon.proposal.height()


def test_answer_after_a_new_campaign_is_noticed_fits_too(make):
    w = make()
    answered(w, 1, "Stara kampania", answer=words(3))
    w.open_scroll(CONVERSATION)
    started(w, 2, "Co teraz?")
    w.handle_event(ConversationReset("Wczytałeś inną kampanię, zaczynam nową rozmowę."))
    w.handle_event(TurnFinished(2, words(7)))
    settle(w, 20)
    assert w.scroll.width() > START[0]


def test_hint_and_a_longer_question_do_not_change_the_width(make):
    for paragraphs in range(1, 9):
        w = make()
        answered(w, 1, "Co teraz?", answer=words(paragraphs))
        w.open_scroll(CONVERSATION)
        settle(w, 20)
        width = w.scroll.width()
        w.scroll.show_hint("Napisz pytanie")
        w.scroll.field.setPlainText("raz\ndwa\ntrzy")
        w._sync_ribbon()
        settle(w, 20)
        assert w.scroll.width() == width == w.ribbon.width(), paragraphs


def test_consent_card_is_never_cut_and_the_bar_stays_put_when_the_size_changes(make):
    w = make()
    answered(w, 1, "Ustaw kraj", answer=words(3), lines=tuple(
        f"Nadam przywilej numer {i}, który co miesiąc daje jeden punkt" for i in range(5)))
    w.open_scroll(CONVERSATION)
    settle(w, 20)
    row, bottom = w.ribbon.proposal, w.ribbon.geometry().bottom()
    for button in [w.scroll.smaller] * 5 + [w.scroll.bigger] * 5:
        button.click()
        settle(w, 20)
        assert row.height() == row.layout().totalHeightForWidth(w.ribbon.width())
        assert w.ribbon.geometry().bottom() == bottom


def test_bar_is_narrow_again_when_the_conversation_closes(make):
    w = make()
    answered(w, 1, "Co teraz?", answer=words(30))
    w.open_scroll(CONVERSATION)
    settle(w, 20)
    assert w.ribbon.width() > geometry.WIDTH
    w.close_scroll()
    settle(w, 20)
    assert w.ribbon.width() == geometry.WIDTH


def test_long_words_above_the_bar_leave_the_buttons_on_a_small_screen(make):
    w = make()
    w.game_client = (0, 0, 1280, 720)
    said = "Najpierw zajmij ziemię stanów. " * 48
    started(w)
    w.handle_event(Spoken(1, said))
    w.handle_event(TurnFinished(1, words(3)))
    settle(w, 20)
    assert w.scroll.cards[-1].said == said and w.ribbon.heard.label.text().endswith("…")
    assert w.ribbon.geometry().bottom() < 720


def test_last_plus_says_that_it_fits_the_window(make):
    w = make()
    w.open_scroll(CONVERSATION)
    for _ in geometry.SIZES:
        w.scroll.smaller.click()
    assert w.scroll.bigger.toolTip() == texts.BIGGER
    while w.ui_settings.size < geometry.FITTED - 1:
        w.scroll.bigger.click()
    assert w.scroll.bigger.toolTip() == w.scroll.bigger.accessibleName() == texts.FIT_WINDOW


@pytest.mark.parametrize("tester, old, now", [
    (False, None, geometry.FITTED), (False, 0, 0), (False, 2, geometry.FITTED), (False, 3, geometry.FITTED), (False, 4, geometry.FITTED),
    (True, None, geometry.FITTED), (True, 0, 0), (True, 1, 1), (True, 3, geometry.FITTED), (True, 4, geometry.FITTED),
    (False, "3", geometry.FITTED), (False, True, geometry.FITTED),
])
def test_a_window_made_bigger_in_an_older_version_now_fits_the_answer(tmp_path, monkeypatch, tester, old, now):
    monkeypatch.setattr("eu4_supporter.ui.settings.tester_mode", lambda: tester)
    path = tmp_path / "ui.json"
    path.write_text(json.dumps({} if old is None else {"size": old}), encoding="utf-8")
    settings = UiSettings.load(path)
    assert settings.size == now
    assert settings.save(path) and "size" not in json.loads(path.read_text(encoding="utf-8"))
    assert UiSettings.load(path).size == now
    for chosen in range(len(geometry.SIZES)):      # wybór z tej wersji wraca dokładnie taki sam
        settings.size = chosen
        assert settings.save(path) and UiSettings.load(path).size == chosen


def as_tester(monkeypatch, folder) -> None:
    monkeypatch.setenv("SUPPORTER_TESTER", "1")
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(folder / "dane"))


@pytest.mark.parametrize("client, scale, tester", [((0, 0, 1920, 1080), 1.0, False), ((0, 0, 1280, 720), 1.5, True)])
@pytest.mark.parametrize("wheel", [40, 120, 330])
def test_scrolling_while_the_answer_is_written_keeps_the_same_sentence_on_top(
        make, monkeypatch, tmp_path, client, scale, tester, wheel):
    if tester:
        as_tester(monkeypatch, tmp_path)
    w = make()
    w.game_client = client
    w._game_dpr = lambda: scale
    for turn in (1, 2):
        answered(w, turn, f"Pytanie {turn}", answer=words(6))
    started(w, 3, "A teraz?")
    w.open_scroll(CONVERSATION)
    text = "\n\n".join(f"{i}. Punkt numer {i} mówi, co zrobić w kraju i dlaczego to się opłaca przed wojną." for i in range(1, 40))
    w.handle_event(AnswerDelta(3, text))
    w.scroll.cards[-1]._render_answer()
    settle(w, 20)
    bar, width = w.scroll.conversation.verticalScrollBar(), w.scroll.width()
    bar.setValue(bar.value() + wheel)
    settle(w, 20)
    before = top_line(w)
    w.handle_event(TurnFinished(3, text))
    settle(w, 20)
    assert w.scroll.width() > width
    point = [int(line.split("Punkt numer ")[1].split()[0]) if "Punkt" in line else 1 for line in (before, top_line(w))]
    assert abs(point[0] - point[1]) <= 1, (before, top_line(w))


def test_voice_question_after_a_missed_reminder_still_fits_the_answer(make):
    w = make()
    answered(w, 1, "Pierwsze", answer=words(2))
    w.fold()
    w.handle_event(Reminder("Kończy się rozejm z Moskwą."))
    started(w, 2, "Co teraz?")
    w.open_scroll(CONVERSATION)
    w.handle_event(TurnFinished(2, words(7)))
    settle(w, 20)
    assert w.scroll.width() > START[0]


def test_window_fits_an_answer_that_the_player_reaches_by_scrolling(make):
    w = make()
    started(w, 1, "Pierwsze")
    w.open_scroll(CONVERSATION)
    w.submit("Drugie")
    first, second = w.scroll.cards
    w.scroll.scroll_to_card(second)
    second.state = UNSENT                     # niewysłane pytanie nigdy nie będzie gotową odpowiedzią
    w.handle_event(TurnFinished(1, words(7)))
    settle(w, 20)
    assert w.scroll.width() == START[0]
    w.scroll.conversation.verticalScrollBar().setValue(first.y() + 1)
    settle(w, 20)
    assert w.scroll.shown is first and w.scroll.width() > START[0]


def test_plus_fits_the_window_to_the_answer_being_read(make):
    w = make()
    w.ui_settings.size = geometry.FITTED - 1
    w._sync_size()
    for turn in (1, 2):
        answered(w, turn, f"Pytanie {turn}", answer=words(9))
    started(w, 3, "A teraz?")
    w.open_scroll(CONVERSATION)
    settle(w, 20)
    w.scroll.conversation.verticalScrollBar().setValue(w.scroll.cards[1].y() + 200)
    w.handle_event(TurnFinished(3, words(9)))
    settle(w, 20)
    before = w.scroll.width(), w.scroll.height()
    assert w.scroll.away and w.scroll.bigger.toolTip() == texts.FIT_WINDOW
    w.scroll.bigger.click()
    settle(w, 20)
    assert w.scroll.shown is w.scroll.cards[1]
    assert w.scroll.width() >= before[0] and w.scroll.height() >= before[1]


def test_note_to_an_earlier_answer_stays_under_the_cursor_when_the_next_one_is_ready(make, monkeypatch, tmp_path):
    as_tester(monkeypatch, tmp_path)
    w = make()
    answered(w, 1, "Pierwsze", answer=words(6))
    w.open_scroll(CONVERSATION)
    started(w, 2, "Drugie")
    settle(w, 20)
    page, card = w.scroll.conversation, w.scroll.cards[0]
    field = card.findChildren(QPlainTextEdit)[-1]
    bar = page.verticalScrollBar()
    bar.setValue(field.mapTo(page.inner, QPoint(0, 0)).y() - 20)
    settle(w, 20)
    at = field.mapTo(page.viewport(), QPoint(0, 0)).y()
    assert 0 <= at < page.viewport().height()
    w.scroll.away = False                     # nowa karta zaczyna się tuż pod notatką, więc sama pozycja nie wystarczy
    monkeypatch.setattr(w.scroll, "focusWidget", lambda: field)
    w.handle_event(TurnFinished(2, words(9)))
    settle(w, 20)
    assert 0 <= field.mapTo(page.viewport(), QPoint(0, 0)).y() < page.viewport().height()
    bar.setValue(w.scroll.cards[1].y())       # po notatce tester zjeżdża do nowej odpowiedzi
    settle(w, 20)
    assert not w.scroll.away and w.scroll.width() > geometry.SIZES[geometry.START + 1][0]


@pytest.mark.parametrize("client, scale", [((0, 0, 1920, 1080), 1.0), ((0, 0, 1280, 720), 1.5)])
def test_fitted_window_leaves_the_date_and_the_pause_button_uncovered(make, client, scale):
    w = make()
    w.game_client = client
    w._game_dpr = lambda: scale
    w.ui_settings.bar_position = (1.0, 1.0)   # pasek przeciągnięty w prawy dolny róg
    answered(w, 1, "Co teraz?", answer=words(30))
    w.open_scroll(CONVERSATION)
    settle(w, 20)
    assert w.scroll.width() > START[0] and w.scroll.y() == round(geometry.TOP_MARGIN / scale)
