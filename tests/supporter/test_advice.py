"""Lista rad: co wchodzi, czego program nie przyjmie i co widzi model."""

from __future__ import annotations

import pytest

from eu4_supporter.advice import MAX_SHOWN, Advice, AdviceLog
from eu4_supporter.agent.marks import AdviceMark, MarkFilter, advice_marks, split_marks, unreadable_advice
from tests.supporter.test_memory import START_MS, World, status, world  # noqa: F401 - world to fixture

ANSWER = ('Weź najemników.\n\n<rada podstawa="siła robocza < 10k, złoto 899">Weź kompanię najemną.</rada>\n'
          '<ustalenie cytat="oszczędzam ludzi">Gracz oszczędza ludzi.</ustalenie>\n<rada nr="3" status="nieaktualna"></rada>')


def put(log: AdviceLog, *marks: AdviceMark, question: str = "Co dalej?", date: str = "1444.11.11", run: str = "1-1") -> list[str]:
    return log.apply(marks, question, date=date, run=run, read=7)


def new(text: str = "Weź kompanię najemną.", **kw) -> AdviceMark:
    return AdviceMark(None, text, **kw)


def test_both_kinds_of_marks_are_read_and_hidden() -> None:
    assert advice_marks(ANSWER) == [AdviceMark(None, "Weź kompanię najemną.", "siła robocza < 10k, złoto 899"),
                                    AdviceMark(3, "", status="nieaktualna")]
    text, marks = split_marks(ANSWER)
    assert text == "Weź najemników." and [m.text for m in marks] == ["Gracz oszczędza ludzi."]


@pytest.mark.parametrize("size", [1, 2, 5, 9, 400])
def test_no_part_of_a_mark_reaches_the_screen(size: int) -> None:
    keep, out = MarkFilter(), ""
    for i in range(0, len(ANSWER), size):
        out += keep.feed(ANSWER[i:i + size])
    assert out.rstrip() == "Weź najemników."


@pytest.mark.parametrize("size", [1, 4, 400])
def test_a_mark_in_the_middle_does_not_cut_the_answer(size: int) -> None:
    answer = 'Najpierw ludzie.\n\n<rada podstawa="złoto 899 -> 39">Weź najemników.</rada>\n\nPotem flota. <rada nr="1" status="zrobiona"/> Koniec.'
    keep = MarkFilter()
    stream = "".join(keep.feed(answer[i:i + size]) for i in range(0, len(answer), size))
    assert split_marks(answer)[0] == "Najpierw ludzie.\n\nPotem flota. Koniec."
    assert "rada" not in stream and stream.split() == split_marks(answer)[0].split()
    assert [m.nr for m in advice_marks(answer)] == [None, 1] and unreadable_advice(answer) == 0


def test_an_open_mark_does_not_eat_the_next_one() -> None:
    answer = 'Dobrze.\n<rada nr="1" status="zrobiona">\n<rada podstawa="x">Zbuduj flotę.</rada>'
    assert [m.text for m in advice_marks(answer)] == ["Zbuduj flotę."] and unreadable_advice(answer) == 1
    assert split_marks(answer)[0] == "Dobrze."


def test_a_less_than_sign_or_an_open_mark_does_no_harm() -> None:
    keep = MarkFilter()
    assert keep.feed("1 < 3 i <r") + keep.feed("ok>") == "1 < 3 i <rok>"
    assert advice_marks('<rada podstawa="x">Weź') == [] and split_marks('Dobrze.\n<rada podstawa="x">Weź') == ("Dobrze.", [])


def test_the_line_says_when_why_and_what_the_player_did() -> None:
    log = AdviceLog()
    put(log, new(basis="siła robocza 9,267"))
    put(log, AdviceMark(1, "", status="odrzucona", quote="nie chcę najemników"), question="Nie, nie chcę najemników.")
    assert log.items[0].line == ("rada nr 1 | 1444.11.11, odczyt nr 7 | odrzucona | Weź kompanię najemną. | podstawa: "
                                 "siła robocza 9,267 | gracz: „nie chcę najemników”")


@pytest.mark.parametrize(("mark", "why"), [
    (AdviceMark(1, "", status="przyjęta"), "bez słów gracza"),
    (AdviceMark(1, "", status="odrzucona", quote="nie chcę"), "nie powiedział"),
    (AdviceMark(1, "", status="super"), "nieznany status"),
    (AdviceMark(9, "", status="zrobiona"), "nie ma takiego numeru"),
    (AdviceMark(1, "", status="przyjęta", quote="co"), "to nie jest decyzja"),
    (new("Weź!"), "pusta"),
    (new("Weź  kompanię najemną"), "już jest"),
    (new("Zajrzyj na www.zla-strona.pl"), "adres"),
])
def test_what_is_not_taken(mark: AdviceMark, why: str) -> None:
    log = AdviceLog()
    put(log, new())
    assert why in put(log, mark)[0] and [(i.text, i.status) for i in log.items] == [("Weź kompanię najemną.", "czeka")]


@pytest.mark.parametrize(("quote", "question", "taken"), [
    ("wziąć najemników", "Czy wziąć najemników?", False), ("a", "A co z Francją?", False), ("ok", "Ok, a co z flotą?", False),
    ("nie", "Czemu nie widzę okna?", False), ("Tak", "Tak. Co dalej?", True), ("Biorę", "Biorę, co dalej?", True),
    ("Nie", "Nie, wolę flotę.", True), ("wezmę ich", "Dobra, wezmę ich.", True), ("Tak, zrób to", "Tak, zrób to.", True),
    ("Nie, dziękuję", "Nie, dziękuję. Co z flotą?", True), ("Nie, dziękuję", "Nie, dziękuję?", False),
    ("Nie chcę najemników", "Nie chcę najemników i co teraz?", True), ("Biorę", "Biorę a jak z flotą?", True),
    ("wziąć najemników", "Mam wziąć najemników i kiedy?", False)])
def test_a_question_is_not_a_decision(quote: str, question: str, taken: bool) -> None:
    log = AdviceLog()
    put(log, new())
    put(log, AdviceMark(1, "", status="przyjęta", quote=quote), question=question)
    assert (log.items[0].status == "przyjęta") is taken


def test_thresholds_in_the_basis_are_fine_and_brackets_cannot_end_the_list() -> None:
    log = AdviceLog()
    put(log, *advice_marks(ANSWER), new("Trzymaj ziemię korony > 20%.", basis="teraz 19% [było 30%]"))
    assert [i.basis for i in log.items] == ["siła robocza < 10k, złoto 899", "teraz 19% (było 30%)"]


def test_a_status_from_after_the_loaded_save_is_marked() -> None:
    log = AdviceLog()
    put(log, new("Zbuduj 3 galery."), date="1445.6.1")
    put(log, AdviceMark(1, "", status="zrobiona"), date="1447.5.1")
    assert "„zrobiona” dopiero 1447.5.1" in log.for_model("1446.1.1") and "dopiero" not in log.for_model("1448.1.1")


def test_the_state_of_the_game_is_enough_to_call_it_done() -> None:
    log = AdviceLog()
    put(log, new())
    put(log, AdviceMark(1, "", status="zrobiona"))
    assert log.items[0].status == "zrobiona"
    assert "zapisane" in put(log, new())[0]   # po latach ta sama rada może wrócić jako nowa


def test_open_advice_is_never_pushed_out_by_closed_one() -> None:
    log = AdviceLog()
    put(log, new("Trzymaj sojusz z Portugalią."))
    for n in range(MAX_SHOWN + 5):
        put(log, new(f"Rada numer {n} na dziś."))
        put(log, AdviceMark(log.next_nr - 1, "", status="zrobiona"))
    text = log.for_model("1445.1.1")
    assert "Trzymaj sojusz z Portugalią." in text and "Rada numer 0 " not in text and text.count("\nrada nr ") == MAX_SHOWN
    assert "Starszych rad: 6, podaje je campaign_history." in text and "Rada numer 0 " in log.history("1445.1.1")


def test_every_open_advice_is_shown_however_many_there_are() -> None:
    log = AdviceLog()
    for n in range(MAX_SHOWN + 5):
        put(log, new(f"Rada numer {n} na dziś."))
    assert log.for_model("1445.1.1").count("\nrada nr ") == MAX_SHOWN + 5 and "Starszych rad" not in log.for_model("1445.1.1")


def test_three_new_ones_at_most_and_the_numbers_do_not_come_back() -> None:
    log = AdviceLog()
    assert sum("za dużo" in line for line in put(log, *(new(f"Rada numer {n}.") for n in range(5)))) == 2
    assert AdviceLog([], log.next_nr).next_nr == 4


def test_advice_from_after_the_loaded_save_is_marked() -> None:
    log = AdviceLog()
    put(log, new(), date="1450.1.1")
    assert "gracz wczytał starszy zapis" in log.for_model("1444.11.11") and "starszy" not in log.for_model("1451.1.1")


def test_nothing_yet() -> None:
    assert AdviceLog().for_model("1444.11.11") == "" and "Nie mam żadnej rady" in AdviceLog().history(None)


async def test_advice_given_before_the_campaign_was_known_joins_the_right_one(world: World) -> None:  # noqa: F811
    await world.see(status(date="1450.1.1"))
    world.save(date="1450.1.1")
    await world.see(status(date="1450.1.1"), times=2)
    known = world.memory.book.id
    put(world.memory.book.advice, new("Trzymaj sojusz z Węgrami."), date="1450.1.1", run=world.memory._run)
    world.memory.keep(world.memory.book)
    memory, later = world.start(), START_MS + 9_000_000
    await world.see(status(date="1453.6.1", started=later))       # brak zapisu z tego roku: nie wiadomo, co to za gra
    temporary = memory.book.id
    assert temporary != known and memory.book.advice.items == []
    put(memory.book.advice, new("Zbuduj flotę na Bałtyku."), date="1453.6.1", run=memory._run)
    memory.keep(memory.book)
    world.save(date="1454.1.1", after=9_100)
    await world.see(status(date="1454.1.2", started=later), times=2)
    assert memory.book.id == known
    assert [(a.nr, a.text) for a in memory.book.advice.items] == [(1, "Trzymaj sojusz z Węgrami."), (2, "Zbuduj flotę na Bałtyku.")]
    assert [a.text for a in memory._load(known).advice.items] == ["Trzymaj sojusz z Węgrami.", "Zbuduj flotę na Bałtyku."]
    assert len(list(world.folder.glob("*.json"))) == 2             # jedna kampania i spis gier


def test_items_round_trip() -> None:
    item = Advice(3, "Weź sojusz.", "", None, None, 0)
    assert AdviceLog([item]).next_nr == 4 and item.line == "rada nr 3 | data nieznana | czeka | Weź sojusz."
