"""Stan gry przy każdym pytaniu: co się zmieniło, czego nie widać bez okna i jak wyglądało to wcześniej."""

from __future__ import annotations

import pytest

from eu4_supporter.agent.loop import STATE_FAILED, Agent
from eu4_supporter.community.situation import Situation
from eu4_supporter.contracts import ToolOutcome, ToolUse
from eu4_supporter.state import FIELDS, HISTORY_TOOL, StateLog, about_the_whole, change, number
from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn
from tests.supporter.test_memory import World, status, world  # noqa: F401 - world to fixture


def add(log: StateLog, date: str = "1444.11.11", run: str = "1-1", **values: str) -> tuple[int, str]:
    return log.add({name.replace("_", " "): value for name, value in values.items()}, date=date, run=run, at="2026-12-29T22:41:00",
                   source="test")


@pytest.mark.parametrize("question", [
    "Od czego zacząć?", "Co dalej?", "coś jeszcze?", "co jeszcze musi zrobić przed odpauzowaniem?", "jaką mamy strategię?",
    "Czy coś, co już zrobiłem, było złe?", "Zrobiłem coś źle?", "jest git teraz?", "Jak oceniasz moją grę?", "Co teraz robić?",
    "Mogę już ruszać?", "O czym zapomniałem?", "co byś zrobił inaczej?", "Jak mi idzie?", "Jaka jest teraz sytuacja?",
    "co dokładnie teraz robić?", "co teraz?", "co mam zrobić?", "co robimy?"])
def test_questions_about_the_whole_country(question: str) -> None:
    assert about_the_whole(question)


@pytest.mark.parametrize("question", [
    "Którą debatę wybrać?", "a co z munster?", "co wybrac w tym evencie?", "czy coś jeszcze w tym okienku?", "Ile kosztuje fort?",
    "Kogo wziąć na doradcę?", "możesz wziąć za mnie doradcę?", "jaki sojusznik byłby najlepszy?", "Czym jest prestiż?",
    "co robi ten przywilej?", "Co robi fort?", "co mam zrobić z tą prowincją?"])
def test_other_questions_do_not_open_the_country_window(question: str) -> None:
    assert not about_the_whole(question)


def test_every_read_has_its_own_number_even_on_the_same_day() -> None:
    log = StateLog()
    assert [add(log, złoto=gold)[0] for gold in ("71", "39", "899", "824")] == [1, 2, 3, 4]
    assert [read.values["złoto"] for read in log.reads] == ["71", "39", "899", "824"]
    said = log.history("złoto", "1444.11.11")
    assert said.index("824") < said.index("899") < said.index("39 (") < said.index("71 (") and "odczyt nr 3, 2026-12-29 22:41" in said


def test_a_jump_shows_the_earlier_value_and_a_small_change_does_not() -> None:
    log = StateLog()
    add(log, złoto="39", stabilność="+1", rywale="FRA (Francja); DAN (Dania)")
    assert add(log, złoto="899", stabilność="+0", rywale="FRA (Francja); BUR (Burgundia)")[1] == (
        "Zmiany od odczytu nr 1: złoto 899 (było 39); stabilność +0 (było +1); rywale: doszło BUR (Burgundia), zniknęło DAN (Dania).")
    assert add(log, złoto="880")[1] == ""


def test_only_changes_are_kept_and_the_file_does_not_grow_forever() -> None:
    log = StateLog()
    add(log, złoto="71")
    add(log, złoto="71")
    assert len(log.reads) == 1 and log.now("1-1")["złoto"].nr == 2   # wartość ta sama, ale potwierdzona później
    for n in range(1000):
        add(log, złoto=str(n))
    assert len(log.reads) == 400


def test_values_the_game_hides_come_from_the_last_report_with_its_number() -> None:
    log = StateLog()
    add(log, bilans="+1.38", ziemie_korony="25%")
    add(log, date="1445.1.1", złoto="71")
    assert log.older("1-1", {"złoto": "71"}) == (
        "Z wcześniejszego odczytu, mogły się zmienić: bilans +1.38 (odczyt nr 1, 1444.11.11); ziemie korony 25% "
        "(odczyt nr 1, 1444.11.11). Aktualne poda game_country_overview.")
    assert log.older("1-1", {"bilans": "+1", "ziemie korony": "25%"}) == ""
    assert "Jeszcze nie odczytane: bilans, ziemie korony." in StateLog().older("1-1", {})


def test_another_loaded_save_starts_from_nothing() -> None:
    log = StateLog()
    add(log, date="1450.1.1", złoto="900", bilans="+9")
    assert add(log, date="1444.11.11", run="1-2", złoto="71")[1] == ""      # to nie wydatek, tylko inny zapis
    assert "Jeszcze nie odczytane: bilans" in log.older("1-2", {})
    assert "900" not in log.history("złoto", "1444.12.1")                   # tego w tej grze jeszcze nie było


def test_a_restarted_supporter_still_knows_the_last_values() -> None:
    log = StateLog()
    add(log, złoto="39")
    again = StateLog(list(log.reads))
    assert add(again, złoto="899") == (2, "Zmiany od odczytu nr 1: złoto 899 (było 39).")


@pytest.mark.parametrize(("text", "value"), [("9,267", 9267), ("103k", 103_000), ("+1.38", 1.38), ("−3", -3), ("25%", 25), ("brak", None)])
def test_numbers_as_the_game_writes_them(text: str, value: float | None) -> None:
    assert number(text) == value


def test_a_list_that_became_empty() -> None:
    assert change("sojusze", "POR (Portugalia)", "brak") == "sojusze: zniknęło POR (Portugalia)"
    assert change("stany", "a", "b") == ""


class Bridge(FakeBridge):
    def __init__(self) -> None:
        super().__init__()
        self.whole: list[bool] = []
        self.gold = "71"
        self.fails = False

    async def state(self, whole: bool) -> ToolOutcome:
        self.whole.append(whole)
        if self.fails:
            return ToolOutcome([{"type": "text", "text": "registry"}], is_error=True)
        return ToolOutcome([{"type": "text", "text": f"Kraj: złoto {self.gold}."}], values={"złoto": self.gold})


def make(turns, memory=None):
    model, bridge, reads = FakeModel(turns), Bridge(), []
    agent = Agent(bridge, model, lambda _: None, clock=lambda: NOW, memory=memory,
                  on_tool=lambda turn, use, outcome, seconds: reads.append((turn, use.name, use.input)))
    return agent, model, bridge, reads


def asked(model: FakeModel, step: int = -1) -> str:
    return "\n".join(block["text"] for block in model.seen[step][-1]["content"])


async def test_every_question_carries_a_fresh_numbered_state() -> None:
    agent, model, bridge, reads = make([text_turn("Raz."), text_turn("Dwa.")])
    await agent.ask(1, "Którą debatę wybrać?")
    bridge.gold = "899"
    await agent.ask(2, "Od czego zacząć?")
    first, second = asked(model, 0), asked(model, 1)
    assert "odczyt nr 1, gracz: Polska (POL), data: 1444.11.11, gra zapauzowana" in first.replace("gra biegnie", "gra zapauzowana")
    assert "złoto 71" in first and first.endswith("Którą debatę wybrać?")
    assert "odczyt nr 2" in second and "złoto 899 (było 71)" in second and "nie czytaj go drugi raz" in second
    assert bridge.whole == [False, True]
    assert reads == [(1, "game_state", {"whole": False}), (2, "game_state", {"whole": True})]   # do paczki testera


async def test_a_failed_read_is_admitted_and_does_not_stop_the_answer() -> None:
    agent, model, bridge, _ = make([text_turn("Raz.")])
    bridge.fails = True
    await agent.ask(1, "Co dalej?")
    assert STATE_FAILED in asked(model) and "Polska" in asked(model)


async def test_the_model_can_ask_how_a_value_changed() -> None:
    agent, model, bridge, _ = make([text_turn("Raz."), tool_turn(ToolUse("h", HISTORY_TOOL, {"field": "złoto"})), text_turn("Dwa.")])
    await agent.ask(1, "Raz")
    bridge.gold = "39"
    await agent.ask(2, "Gdzie moje złoto?")
    said = model.seen[2][-1]["content"][0]["content"][0]["text"]
    assert "- 39 (1444.11.11, odczyt nr 2" in said and "- 71 (1444.11.11, odczyt nr 1" in said


async def test_the_history_stays_with_the_campaign(world: World) -> None:  # noqa: F811
    world.save(date="1450.5.1")
    await world.see(status(date="1450.5.1"), times=2)
    world.tell()
    agent, *_ = make([text_turn("Raz.")], memory=world.memory)
    agent.bridge.status = lambda: _now()

    async def _now():
        return status(date="1450.5.1")

    await agent.ask(5, "Raz")
    book = world.memory._load(world.memory.book.id)
    assert [read.values for read in book.state.reads] == [{"złoto": "71"}] and book.state.next_nr == 2
    assert book.state.reads[0].source == "game_state" and book.state.reads[0].at == NOW.isoformat(timespec="seconds")


def test_the_researcher_gets_the_same_state() -> None:
    situation = Situation()
    situation.new_turn("1444.11.11", "ENG")
    situation.state("Kraj: złoto 71.", False)
    assert "złoto 71" in situation.text("ENG")
    situation.state("Stan kraju ENG, 1444.11.11:\nKraj: złoto 71.\nStany: brak.", True)
    assert "Stany: brak" in situation.text("ENG")


def test_field_names_are_unique() -> None:
    assert len(FIELDS) == len(set(FIELDS))


def test_a_change_says_which_read_the_old_value_comes_from() -> None:
    """Bilans i ziemia korony są tylko w pełnym raporcie, a między raportami bywa wiele zwykłych pytań."""
    log = StateLog()
    add(log, bilans="+9.79", złoto="100")
    for _ in range(3):
        add(log, "1449.1.1", złoto="100")
    assert add(log, "1453.1.1", bilans="-2.10", złoto="500")[1] == (
        "Zmiany od odczytu nr 4: bilans -2.10 (było +9.79) [poprzednio: odczyt nr 1, 1444.11.11]; złoto 500 (było 100).")


def test_wars_change_only_when_their_number_does() -> None:
    assert change("wojny", "wojna 1 (wynik 0%)", "wojna 1 (wynik 27%)") == ""
    assert change("wojny", "wojna 1 (wynik 27%); wojna 2 (wynik 12%)", "wojna 1 (wynik 13%)") == "wojny: 1 (było 2)"
    assert change("wojny", "brak", "wojna 1 (wynik 0%)") == "wojny: 1 (było 0)"


def test_what_happened_only_in_an_abandoned_game_is_not_history() -> None:
    log = StateLog()
    for date, run, gold in (("1450.1.1", "1-1", "100"), ("1455.1.1", "1-1", "900"), ("1451.1.1", "1-2", "200"),
                            ("1452.6.1", "1-2", "300"), ("1452.1.1", "1-3", "250"), ("1460.1.1", "1-3", "400")):
        add(log, date, run, złoto=gold)
    said = log.history("złoto", "1461.1.1")
    assert [gold for gold in ("400", "250", "300", "200", "900", "100") if f"- {gold} (" in said] == ["400", "250", "200", "100"]
    assert "Pominięte odczyty z 1452.6.1–1455.1.1" in said and "lukę" in said
    assert "Pominięte" not in log.history("złoto", "1451.6.1")   # późniejsze niż teraz w grze to nie luka
