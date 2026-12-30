"""Zmiana w grze: tylko na wyraźne polecenie, tylko po zgodzie i tylko to, co gracz widział."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from eu4_supporter.agent import loop as loop_mod
from eu4_supporter.agent.loop import Agent
from eu4_supporter.contracts import (
    ActionDone, GameStatus, ModelError, PlannedCall, ProposalClosed, ProposalShown, Spoken, ToolOutcome, ToolSpec, ToolUse,
    TurnFailed, TurnFinished, TurnStopped,
)
from tests.supporter.test_agent_loop import NOW, FakeModel, text_turn, tool_turn

PLAN = {"hire": ("Zatrudnić doradcę Jan za 15 dukatów", "zatrudnić doradcę Jan za 15 dukatów"),
        "budget": ("Ustawić utrzymanie armii na 100%", "ustawić utrzymanie armii na sto procent"),
        "edict": ("Wydać edykt w stanie Mazowsze", "wydać edykt w stanie Mazowsze")}


class Game:
    """Gra, w której widać każdą zmianę."""

    def __init__(self) -> None:
        self.log: list[str] = []
        self.paused = False
        self.world = dict(code="ok", message="", run="1-1", tag="POL")
        self.pause_works = True
        self.outcomes: dict[str, ToolOutcome | Exception] = {}
        self.block: asyncio.Event | None = None

    async def tool_specs(self) -> list[ToolSpec]:
        schema = {"type": "object", "properties": {"slot": {"type": "string"}}, "additionalProperties": False}
        return [ToolSpec("tongs_player", "p", {"type": "object"}, "read"), *(ToolSpec(n, n, schema, "propose") for n in PLAN)]

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        self.log.append(f"call {name}")
        return ToolOutcome([{"type": "text", "text": "{}"}])

    async def plan(self, name: str, args: dict[str, Any]) -> PlannedCall | ToolOutcome:
        if args.get("slot") == "zły":
            return ToolOutcome([{"type": "text", "text": "read first"}], is_error=True)
        return PlannedCall(name, "{}", f"{name}:{args.get('slot', '')}", *PLAN[name])

    async def perform(self, call: PlannedCall) -> ToolOutcome:
        self.log.append(f"perform {call.tool}")
        if self.block is not None:
            await self.block.wait()
        outcome = self.outcomes.get(call.tool, ToolOutcome([], summary=f"Ustawiłem: {call.tool}.", changed="yes"))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def status(self) -> GameStatus:
        s = self.world
        return GameStatus(s["code"], s["message"], "1450.1.1", s["tag"], "Polska", self.paused, s["run"])

    async def state(self, whole: bool) -> ToolOutcome:
        return ToolOutcome([{"type": "text", "text": "Kraj: złoto 120."}], values={"złoto": "120"})

    async def pause_for_agent(self) -> bool:
        self.log.append("pause")
        if self.pause_works and not self.paused:
            self.paused = True
            return True
        return False

    async def resume_after_agent(self) -> None:
        self.log.append("resume")
        self.paused = False

    async def stop_input(self) -> None:
        self.log.append("stop_input")


def use(name: str, **args: Any) -> ToolUse:
    return ToolUse(f"id-{name}", name, args)


def make(*turns):
    game, events = Game(), []
    model = FakeModel(list(turns))
    return Agent(game, model, events.append, clock=lambda: NOW), game, model, events


def of(events, kind):
    return [e for e in events if isinstance(e, kind)]


def last_question(model) -> list[str]:
    """Dopiski programu i samo pytanie, bez stanu gry."""
    return model.seen[-1][-1]["content"][-1]["text"].split("\n\n")


ANSWER = "<glos>Zatrudnię Jana, bo jest tani.</glos>\n\nZatrudnię Jana."


async def proposed(*names: str, answer=ANSWER, then=()):
    agent, game, model, events = make(tool_turn(*(use(n) for n in names)), text_turn(answer), *then)
    await agent.ask(1, "Ustaw to za mnie")
    return agent, game, model, events


async def test_the_model_only_proposes_and_nothing_happens_in_the_game():
    agent, game, model, events = await proposed("hire")
    assert game.log == [] and of(events, ActionDone) == []
    assert events[-2:] == [ProposalShown(1, ("Zatrudnić doradcę Jan za 15 dukatów",)),
                           TurnFinished(1, "Zatrudnię Jana.", (), ())]
    told = model.seen[1][-1]["content"][0]["content"][0]["text"]
    assert told.startswith("NIC NIE ZROBIONE.") and "Zatrudnić doradcę Jan" in told


async def test_the_voice_says_what_exactly_will_be_done():
    _, _, _, events = await proposed("hire")
    assert [e.text for e in of(events, Spoken)] == [
        "Zatrudnię Jana, bo jest tani. Mam zatrudnić doradcę Jan za 15 dukatów? Powiedz: zrób to, albo: nie."]
    _, _, _, events = await proposed("hire", "budget", answer="Zrobię dwie rzeczy. Bo wojna.")
    assert of(events, Spoken)[0].text.endswith("Mam zrobić te 2 rzeczy, które widzisz na ekranie? Powiedz: zrób to, albo: nie.")


async def test_consent_runs_exactly_the_shown_changes_in_a_paused_game():
    agent, game, model, events = await proposed("hire", "budget", then=[text_turn("Dobrze.")])
    await agent.carry_out(2, 1)
    assert game.log == ["pause", "perform hire", "perform budget", "resume"] and not game.paused
    assert [e.entry.text_pl for e in of(events, ActionDone)] == ["Ustawiłem: hire", "Ustawiłem: budget"]
    done = events[-1]
    assert isinstance(done, TurnFinished) and "Ustawiłem: hire" in done.answer_markdown and len(done.actions) == 2
    await agent.ask(3, "Co dalej?")
    assert last_question(model)[0] == ("[Supporter wykonał za zgodą gracza, 1450.1.1. ZROBIONE: Ustawiłem: hire; "
                                       "Ustawiłem: budget.]")
    assert last_question(model)[-1].endswith("Co dalej?")


async def test_a_second_click_does_nothing():
    agent, game, _, events = await proposed("hire")
    await agent.carry_out(2, 1)
    await agent.carry_out(3, 1)
    assert game.log.count("perform hire") == 1
    assert events[-2:] == [ProposalClosed(1), TurnFailed(3, loop_mod.GONE)]


async def test_consent_to_an_older_proposal_does_not_run_the_newer_one():
    agent, game, _, _ = await proposed("hire", then=[tool_turn(use("budget")), text_turn("Teraz armia.")])
    await agent.ask(2, "Ustaw armię")
    await agent.carry_out(3, 1)
    assert "perform budget" not in game.log and "perform hire" not in game.log
    assert agent.proposal is not None and agent.proposal.id == 2


async def test_another_question_drops_the_proposal_and_the_model_hears_about_it():
    agent, game, model, events = await proposed("hire", then=[text_turn("Bo tani.")])
    await agent.ask(2, "Dlaczego ten?")
    assert of(events, ProposalClosed) == [ProposalClosed(1)] and agent.proposal is None
    assert "przepadła, nic nie zostało ustawione: Zatrudnić doradcę Jan" in last_question(model)[0]


async def test_no_means_no():
    agent, game, model, events = await proposed("hire", then=[text_turn("Dobrze.")])
    agent.decline(7)
    assert agent.proposal is not None
    agent.decline(1)
    assert events[-1] == ProposalClosed(1) and game.log == []
    await agent.ask(2, "Co dalej?")
    assert "Gracz nie zgodził się na: Zatrudnić doradcę Jan" in last_question(model)[0]


async def test_a_question_in_the_answer_makes_a_bare_yes_ambiguous():
    _, _, _, events = await proposed("hire", answer="Zatrudnię Jana. Chcesz poznać innych?")
    assert of(events, ProposalShown)[0].plain_yes is False


async def test_a_failed_or_stopped_answer_leaves_no_proposal():
    agent, _, _, events = make(tool_turn(use("hire")), ModelError("Brak internetu."))
    await agent.ask(1, "Ustaw to")
    assert agent.proposal is None and of(events, ProposalShown) == []


async def test_a_plan_the_game_refuses_is_not_shown():
    agent, _, model, events = make(tool_turn(use("hire", slot="zły")), text_turn("Najpierw sprawdzę."))
    await agent.ask(1, "Ustaw to")
    assert agent.proposal is None and model.seen[1][-1]["content"][0]["is_error"] is True


async def test_the_same_thing_twice_is_one_change_and_five_is_the_limit():
    agent, _, model, _ = make(tool_turn(use("hire", slot="a"), use("hire", slot="a")),
                              tool_turn(*(use("budget", slot=str(n)) for n in range(5))), text_turn("Dużo."))
    await agent.ask(1, "Ustaw wszystko")
    assert len(agent.proposal.calls) == 5
    assert "At most 5" in model.seen[2][-1]["content"][-1]["content"][0]["text"]


@pytest.mark.parametrize("state, message", [
    (dict(run="1-2"), loop_mod.OTHER_GAME), (dict(tag="FRA"), loop_mod.OTHER_GAME),
    (dict(run="1-2", code="menu", message="Wczytaj grę."), loop_mod.OTHER_GAME)])
async def test_another_game_was_loaded(state, message):
    agent, game, _, events = await proposed("hire")
    game.world.update(state)
    await agent.carry_out(2, 1)
    assert "perform hire" not in game.log and events[-1] == TurnFailed(2, message) and agent.proposal is None


async def test_loading_another_game_closes_the_card_by_itself():
    agent, game, _, events = await proposed("hire")
    agent.watch_game(await game.status())
    assert agent.proposal is not None
    game.world["run"] = "1-2"
    agent.watch_game(await game.status())
    assert events[-1] == ProposalClosed(1, loop_mod.OTHER_GAME)


async def test_an_old_proposal_expires(monkeypatch):
    agent, game, _, events = await proposed("hire")
    monkeypatch.setattr(loop_mod, "PROPOSAL_SECONDS", -1)
    await agent.carry_out(2, 1)
    assert game.log == [] and events[-1] == TurnFailed(2, loop_mod.GONE)


async def test_a_game_that_does_not_pause_keeps_the_card_with_a_hint():
    agent, game, _, events = await proposed("hire")
    game.pause_works = False
    await agent.carry_out(2, 1)
    assert "perform hire" not in game.log
    assert events[-2:] == [ProposalShown(1, ("Zatrudnić doradcę Jan za 15 dukatów",), note=loop_mod.PAUSE_FIRST),
                           TurnFailed(2, loop_mod.PAUSE_FIRST)]
    game.paused = True
    await agent.carry_out(3, 1)
    assert "perform hire" in game.log and "resume" not in game.log   # gracz sam zatrzymał, więc sam puści


async def test_the_first_failure_stops_the_rest_and_the_report_is_honest():
    agent, game, model, events = await proposed("hire", "budget", "edict", then=[text_turn("Dobrze.")])
    game.outcomes["budget"] = ToolOutcome([], is_error=True, summary="Nie ustawiłem armii: okno się nie otworzyło.")
    await agent.carry_out(2, 1)
    assert "perform edict" not in game.log and "resume" not in game.log
    answer = events[-1].answer_markdown
    assert answer.index("Zrobione:") < answer.index("Nie udało się:") < answer.index("Tego nie zacząłem:")
    assert "Zostawiłem grę zatrzymaną." in answer and len(events[-1].actions) == 1
    await agent.ask(3, "I co?")
    assert "NIE UDAŁO SIĘ: Nie ustawiłem armii" in last_question(model)[0] and "NIE ZACZĘTE: Wydać edykt" in last_question(model)[0]


async def test_an_unconfirmed_change_is_never_called_done_nor_undone():
    agent, game, _, events = await proposed("hire")
    game.outcomes["hire"] = ToolOutcome([], is_error=True, summary="Nie widzę Jana na liście", changed="unknown")
    await agent.carry_out(2, 1)
    assert events[-1].answer_markdown.startswith("Nie wiem, czy gra to przyjęła, sprawdź w grze:")
    assert "Zrobione" not in events[-1].answer_markdown


async def test_an_exception_in_the_middle_counts_as_unknown():
    agent, game, model, events = await proposed("hire", "budget", then=[text_turn("Dobrze.")])
    game.outcomes["budget"] = RuntimeError("coś pękło")
    await agent.carry_out(2, 1)
    assert isinstance(events[-1], TurnFailed) and not agent.busy
    await agent.ask(3, "I co?")
    assert "ZROBIONE: Ustawiłem: hire" in last_question(model)[0]
    assert "NIE WIADOMO, CZY SIĘ UDAŁO: Ustawić utrzymanie armii" in last_question(model)[0]


async def test_stop_in_the_middle_tells_what_was_done():
    agent, game, _, events = await proposed("hire", "budget", "edict")
    game.block = asyncio.Event()
    task = asyncio.create_task(agent.carry_out(2, 1))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    end = events[-1]
    assert isinstance(end, TurnStopped) and "stop_input" in game.log and "perform budget" not in game.log
    assert "Nie wiem, czy gra to przyjęła" in end.message_pl and "Tego nie zacząłem" in end.message_pl
    assert agent.proposal is None and not agent.busy


async def test_a_new_talk_closes_the_proposal():
    agent, _, _, events = await proposed("hire")
    agent.reset()
    assert events[-1] == ProposalClosed(1) and agent.history == [] and agent._before_next == []


# --------------------------------------------------------------------------- z przeglądu

async def test_no_right_after_yes_changes_nothing():
    agent, game, model, events = await proposed("hire", then=[text_turn("Dobrze.")])
    slow, status = asyncio.Event(), game.status

    async def slow_status():
        await slow.wait()
        return await status()

    game.status = slow_status
    task = asyncio.create_task(agent.carry_out(2, 1))
    await asyncio.sleep(0.01)
    agent.decline(1)
    slow.set()
    await task
    assert "perform hire" not in game.log and not game.paused
    assert events[-1] == TurnStopped(2, (), loop_mod.NOTHING_SET)
    await agent.ask(3, "Co dalej?")
    assert len(last_question(model)) == 2 and "Gracz nie zgodził się na" in last_question(model)[0]


async def test_stop_before_the_first_change_means_no():
    agent, game, _, events = await proposed("hire")
    game.pause_for_agent = lambda: slow_pause(game)
    task = asyncio.create_task(agent.carry_out(2, 1))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert agent.proposal is None and ProposalClosed(1) in events and events[-1] == TurnStopped(2, (), loop_mod.NOTHING_SET)
    assert not game.paused   # sam zatrzymał grę, więc sam ją puścił


async def slow_pause(game) -> bool:
    await asyncio.sleep(0.03)
    game.paused = True
    return True


async def test_who_only_listens_hears_about_the_trouble():
    agent, game, _, events = await proposed("hire", "budget", "edict")
    game.outcomes["budget"] = ToolOutcome([], is_error=True, summary="Nie ustawiłem armii, okno się nie otworzyło.")
    await agent.carry_out(2, 1)
    said = of(events, Spoken)[-1].text
    assert said.startswith("Nie wszystko się udało. Nie udało się:") and "Nie ustawiłem armii" in said and "hire" not in said


async def test_new_talk_while_the_game_resumes_leaves_nothing_hanging():
    agent, game, _, _ = await proposed("hire")

    async def slow_resume():
        await asyncio.sleep(0.03)
        game.paused = False

    game.resume_after_agent = slow_resume
    task = asyncio.create_task(agent.carry_out(2, 1))
    while agent.busy or not game.paused:
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.wait({task})
    await asyncio.sleep(0.05)
    assert not agent.busy and not game.paused


async def test_the_explanation_given_together_with_the_proposal_is_the_answer():
    """Model wyjaśnił i wywołał narzędzie w jednej odpowiedzi, a potem nic już nie dodał."""
    both = tool_turn(use("hire"))
    both.text = ANSWER
    both.content.insert(0, {"type": "text", "text": ANSWER})
    empty = text_turn("")
    empty.content = []
    agent, _, _, events = make(both, empty)
    await agent.ask(1, "Ustaw to")
    assert events[-1].answer_markdown == "Zatrudnię Jana."
    assert of(events, Spoken)[-1].text.endswith("Powiedz: zrób to, albo: nie.")
    assert all(message["content"] for message in agent.messages)


async def test_an_empty_answer_is_an_error_and_does_not_spoil_the_talk():
    empty = text_turn("")
    empty.content = []
    agent, _, _, events = make(empty)
    await agent.ask(1, "Co teraz?")
    assert isinstance(events[-1], TurnFailed) and agent.messages == []


async def test_plain_yes_stays_ambiguous_after_a_failed_pause():
    agent, game, _, events = await proposed("hire", answer="Zatrudnię Jana. Chcesz poznać innych?")
    game.pause_works = False
    await agent.carry_out(2, 1)
    assert [e.plain_yes for e in of(events, ProposalShown)] == [False, False]


async def test_a_stopped_answer_does_not_claim_that_something_was_changed():
    agent, game, _, _ = make(tool_turn(use("hire"), ToolUse("r", "tongs_player", {})))
    game.call = lambda name, args: asyncio.sleep(10)
    task = asyncio.create_task(agent.ask(1, "Ustaw to"))
    await asyncio.sleep(0.02)
    task.cancel()
    await asyncio.wait({task})
    assert "Niczego w grze nie zmieniłem" in agent.history[-1]["content"][0]["text"] and agent.proposal is None


async def test_a_task_with_too_many_steps_tells_the_model_that_the_proposal_is_gone():
    agent, game, model, events = make(tool_turn(use("hire")), tool_turn(use("hire")), tool_turn(use("hire")), text_turn("Dobrze."))
    agent.max_steps = 1
    await agent.ask(1, "Ustaw to")
    assert agent.proposal is None and of(events, ProposalShown) == []
    await agent.ask(2, "Dalej")
    assert "propozycja przepadła" in last_question(model)[0]


def test_the_prompt_names_only_tools_the_model_really_has():
    """Nazwa spoza listy kończy się pustym wywołaniem i czekaniem gracza."""
    import re

    from eu4_supporter.game.bridge import ADVISOR_TOOLS, CONSENT_TOOLS
    from eu4_supporter.agent.prompts import SYSTEM_PROMPT

    named = set(re.findall(r"\b(?:game|tongs)_[a-z_]+", SYSTEM_PROMPT))
    known = set(ADVISOR_TOOLS) | loop_mod.FILE_TOOLS
    assert named <= known, named - known
    assert not named & set(CONSENT_TOOLS)   # o ustawianiu mówi osobna część, bez wymieniania narzędzi z nazwy


# --------------------------------------------------------------------------- decyzja przyciskiem a lista rad

HIRE = '\n<rada podstawa="złoto 120">Zatrudnij doradcę Jana.</rada>'


async def test_a_mark_after_the_explanation_does_not_silence_the_question():
    both = tool_turn(use("hire"))
    both.text = ANSWER
    agent, _, _, events = make(both, text_turn(HIRE.strip()))
    await agent.ask(1, "Ustaw to")
    assert events[-1].answer_markdown == "Zatrudnię Jana."
    assert of(events, Spoken)[-1].text.endswith("Powiedz: zrób to, albo: nie.")


async def test_no_and_yes_given_by_a_button_reach_the_list_of_advice():
    """Decyzja omija model. Program wpisuje ją swoimi słowami i nie zgaduje, której rady dotyczyła."""
    fort = "\n<rada>Zbuduj fort w Smoleńsku przed wojną.</rada>"
    agent, _, model, _ = await proposed("hire", answer=ANSWER + fort, then=(text_turn("Dobrze."),))
    agent.decline(1)
    await agent.ask(2, "Co dalej?")
    listed = model.seen[-1][-1]["content"][0]["text"]
    assert "czeka | Zbuduj fort w Smoleńsku" in listed
    assert "1450.1.1, odczyt nr 1 | odrzucona | Zatrudnić doradcę Jan za 15 dukatów | gracz: „Nie”" in listed
    agent, _, _, _ = await proposed("hire", "budget", answer=ANSWER + fort)
    await agent.carry_out(2, 1)
    assert [(a.status, a.text) for a in agent._advices.items] == [
        ("czeka", "Zbuduj fort w Smoleńsku przed wojną."),
        ("zrobiona", "Zatrudnić doradcę Jan za 15 dukatów; Ustawić utrzymanie armii na 100%")]


async def test_a_change_that_failed_is_not_written_down_as_done():
    agent, game, _, _ = await proposed("hire")
    game.outcomes["hire"] = ToolOutcome([], is_error=True, summary="Za mało złota", changed="no")
    await agent.carry_out(2, 1)
    assert agent._advices.items == []


async def test_what_a_change_left_in_the_game_is_the_newest_read():
    agent, game, model, _ = await proposed("hire", then=(text_turn("Dobrze."),))
    game.outcomes["hire"] = ToolOutcome([], summary="Zająłem ziemię stanów", changed="yes", values={"ziemie korony": "35%"})
    await agent.carry_out(2, 1)
    await agent.ask(3, "Co teraz?")
    assert any("ziemie korony 35% (odczyt nr" in block["text"] for block in model.seen[-1][-1]["content"])
