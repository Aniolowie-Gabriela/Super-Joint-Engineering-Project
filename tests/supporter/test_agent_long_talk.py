"""Długa rozmowa ma być tania i dalej pamiętać: streszczenie po odpowiedzi, krótki start po przerwie, ustalenia."""

from __future__ import annotations

import asyncio
from dataclasses import replace

from eu4_supporter.agent import loop as loop_mod
from eu4_supporter.agent.loop import Agent
from eu4_supporter.contracts import AnswerDelta, ConversationReset, GameStatus, ModelError, MemoryNote, Progress, TurnFinished
from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn
from tests.supporter.test_memory import World, status, world  # noqa: F401 - world to fixture

SUMMARY = [{"type": "compaction", "content": "Streszczenie", "signature": "s"}]


class Model(FakeModel):
    def __init__(self, turns, summaries=()) -> None:
        super().__init__(turns)
        self.summaries = list(summaries)
        self.summarised: list[list[dict]] = []
        self.wait: asyncio.Event | None = None

    async def compact(self, *, system, messages, tools):
        self.summarised.append(messages)
        if self.wait is not None:
            await self.wait.wait()
        return self.summaries.pop(0) if self.summaries else None


class Bridge(FakeBridge):
    state = status(date="1450.5.1")

    async def status(self):
        return self.state


def big(text: str, tokens: int = 90_000):
    return replace(text_turn(text), context_tokens=tokens)


def make(turns, summaries=(), memory=None):
    events: list = []
    clock = {"now": 1000.0}
    model = Model(turns, summaries)
    notes: list[str] = []
    agent = Agent(Bridge(), model, events.append, clock=lambda: NOW, wall=lambda: clock["now"], memory=memory,
                  on_note=lambda turn, line: notes.append(line))
    return agent, model, events, clock, notes


def texts(message) -> list[str]:
    return [block["text"] for block in message["content"]]


async def settled(agent) -> None:
    if agent._tidy is not None:
        await asyncio.wait({agent._tidy})


async def test_a_long_talk_is_summarised_after_the_answer_not_before_it():
    agent, model, events, _, _ = make([big("Pierwsza."), text_turn("Druga.")], [SUMMARY])
    await agent.ask(1, "Pytanie")
    assert isinstance(events[-1], TurnFinished) and model.summarised == []   # gracz ma już odpowiedź
    await settled(agent)
    assert len(model.summarised[0]) == 2 and agent.messages == [{"role": "assistant", "content": SUMMARY}]
    await agent.ask(2, "Dalej")
    assert model.seen[1][0]["content"] is SUMMARY and len(model.seen[1]) == 2


async def test_a_short_talk_is_left_alone():
    agent, model, _, _, _ = make([big("Krótka.", 79_000)])
    await agent.ask(1, "Pytanie")
    assert agent._tidy is None and model.summarised == []


async def test_a_new_question_does_not_wait_for_the_summary():
    agent, model, _, _, _ = make([big("Pierwsza."), text_turn("Druga.")], [SUMMARY])
    model.wait = asyncio.Event()
    await agent.ask(1, "Pytanie")
    await asyncio.sleep(0)
    await agent.ask(2, "Szybko dalej")
    assert len(model.seen[1]) == 3 and texts(agent.messages[-1]) == ["Druga."]   # cała rozmowa, nic nie zginęło


async def test_a_very_long_talk_waits_once_so_it_cannot_grow_forever():
    agent, model, events, _, _ = make([big("Pierwsza.", 170_000), text_turn("Druga.")], [SUMMARY])
    model.wait = asyncio.Event()
    await agent.ask(1, "Pytanie")
    turn = asyncio.create_task(agent.ask(2, "Szybko dalej"))
    await asyncio.sleep(0.01)
    assert events[-1] == Progress(2, loop_mod.TIDYING_NOTE) and len(model.seen) == 1
    model.wait.set()
    await turn
    assert model.seen[1][0]["content"] is SUMMARY


async def test_a_failed_summary_keeps_everything_and_the_second_one_starts_short():
    agent, model, _, _, _ = make([big("Pierwsza."), big("Druga."), text_turn("Trzecia.")])
    await agent.ask(1, "Raz")
    await settled(agent)
    assert len(agent.messages) == 2
    await agent.ask(2, "Dwa")
    await settled(agent)
    assert agent.messages == []
    await agent.ask(3, "Trzy")
    recap = texts(model.seen[2][0])[0]
    assert "Gracz (1450.5.1): Raz" in recap and "Ty: Druga." in recap and "to były rady" in recap


async def test_after_a_long_break_the_talk_starts_short_but_remembers():
    agent, model, _, clock, _ = make([big("<glos>Bierz.</glos>\n\nWeź " + "a" * 2000, 50_000), text_turn("Dalej."),
                                      text_turn("Koniec.")])
    await agent.ask(1, "Raz")
    clock["now"] += 58 * 60
    agent._context = 50_000
    await agent.ask(2, "Przed godziną")
    assert len(model.seen[1]) == 3
    clock["now"] += 60 * 60
    agent._context = 50_000
    await agent.ask(3, "Po przerwie")
    sent = model.seen[2]
    assert len(sent) == 1
    recap, question = texts(sent[0])
    assert "Raz" in recap and "Przed godziną" in recap and "<glos>" not in recap and "a" * 1501 not in recap
    assert question.endswith("Po przerwie")


async def test_an_earlier_summary_survives_the_break():
    agent, model, _, clock, _ = make([big("Raz."), big("Dwa.", 50_000), text_turn("Trzy.")], [SUMMARY])
    await agent.ask(1, "1")
    await settled(agent)
    await agent.ask(2, "2")
    clock["now"] += 2 * 60 * 60
    await agent.ask(3, "3")
    assert model.seen[2][0]["content"] is SUMMARY and len(model.seen[2]) == 2


async def test_a_cheap_talk_goes_on_after_the_break():
    agent, model, _, clock, _ = make([big("Raz.", 30_000), text_turn("Dwa.")])
    await agent.ask(1, "1")
    clock["now"] += 5 * 60 * 60
    await agent.ask(2, "2")
    assert len(model.seen[1]) == 3


# --------------------------------------------------------------------------- ustalenia z graczem

MARKED = "<glos>Dobrze.</glos>\n\nWeź drugą.\n\n<ustalenie cytat=\"nie chcę kolonii\">Gracz nie chce kolonii.</ustalenie>"


async def test_a_decision_is_saved_with_the_answer_and_never_shown_as_a_mark(world: World):
    agent, model, events, _, notes = make([text_turn(MARKED), text_turn("Dwa."), text_turn("Trzy.")], memory=world.memory)
    await agent.ask(1, "Co wybrać? Pamiętaj, nie chcę kolonii.")
    assert events[-1].answer_markdown == "Weź drugą."
    assert all("ustalenie" not in e.text for e in events if isinstance(e, AnswerDelta))
    assert world.notes == [MemoryNote(1, "Zapamiętałem: „Gracz nie chce kolonii.”")]
    assert any(note.startswith("PAMIĘĆ: zapisane") for note in notes)
    await agent.ask(2, "A teraz?")
    assert "nr 1 | 1450.5.1 | Gracz nie chce kolonii." in texts(model.seen[1][-1])[0]
    assert "USTALENIA DLA MODELU: nr 1" in notes
    await agent.ask(3, "I dalej?")
    assert len(texts(model.seen[2][-1])) == 1                      # ta sama lista nie idzie drugi raz
    world.memory.undo(1)
    agent.model.turns.append(text_turn("Cztery."))
    await agent.ask(4, "No i?")
    assert texts(model.seen[3][-1])[0] == loop_mod.LIST_EMPTIED


async def test_a_quick_undo_is_told_to_the_model(world: World):
    """Znacznik zostaje w rozmowie, więc bez tego model dalej trzymałby się cofniętej decyzji."""
    agent, model, _, _, _ = make([text_turn(MARKED), text_turn("Dwa.")], memory=world.memory)
    await agent.ask(1, "Pamiętaj, nie chcę kolonii.")
    world.memory.undo(1)
    await agent.ask(2, "A teraz?")
    assert texts(model.seen[1][-1])[0] == loop_mod.LIST_EMPTIED


async def test_a_decision_removed_after_the_summary_is_told_to_the_model(world: World):
    await world.see(status(date="1450.5.1"))
    world.tell()
    agent, model, _, _, _ = make([big("Raz."), text_turn("Dwa.")], [SUMMARY], memory=world.memory)
    await agent.ask(5, "1")
    await settled(agent)
    world.memory.forget("1")
    await agent.ask(6, "2")
    assert texts(model.seen[1][-1])[0] == loop_mod.LIST_EMPTIED


async def test_no_decisions_mean_no_extra_text(world: World):
    agent, model, _, _, _ = make([text_turn("Raz.")], memory=world.memory)
    await agent.ask(1, "Co wybrać?")
    assert len(texts(model.seen[0][0])) == 1


async def test_a_failed_answer_saves_nothing_and_the_list_is_sent_again(world: World):
    await world.see(status(date="1450.5.1"))
    world.tell()
    agent, model, _, _, _ = make([ModelError("Brak internetu."), text_turn("Raz.")], memory=world.memory)
    await agent.ask(5, "Pytanie")
    await agent.ask(6, "Pytanie")
    assert "Gracz nie chce kolonii" in texts(model.seen[1][-1])[0]


async def test_closing_the_game_does_not_tell_the_model_that_the_decisions_are_gone(world: World):
    await world.see(status(date="1450.5.1"))
    world.tell()
    agent, model, _, _, _ = make([text_turn("Raz."), text_turn("Dwa."), text_turn("Trzy.")], memory=world.memory)
    await agent.ask(5, "1")
    agent.bridge.state = GameStatus("no_game", "Włącz EU4.")
    await agent.ask(6, "2")
    agent.bridge.state = status(date="1450.5.1")
    await agent.ask(7, "3")
    assert len(texts(model.seen[1][-1])) == len(texts(model.seen[2][-1])) == 1


async def test_the_list_comes_back_after_a_summary(world: World):
    await world.see(status(date="1450.5.1"))
    world.tell()
    agent, model, _, _, _ = make([big("Raz."), text_turn("Dwa.")], [SUMMARY], memory=world.memory)
    await agent.ask(5, "1")
    await settled(agent)
    await agent.ask(6, "2")
    assert "Gracz nie chce kolonii" in texts(model.seen[1][-1])[0]


async def test_a_question_right_after_loading_another_campaign_carries_nothing_over(world: World):
    agent, model, events, _, _ = make([text_turn(MARKED), text_turn("Nowa.")], memory=world.memory)
    world.save(date="1450.5.1")
    await world.see(status(date="1450.5.1"), times=2)
    await agent.ask(1, "Wiesz, nie chcę kolonii.")
    agent.bridge.state = status(date="1444.11.11", tag="FRA", session=2)
    await agent.ask(2, "Kim gram?")
    assert ConversationReset(loop_mod.OTHER_CAMPAIGN) in events
    assert len(model.seen[1]) == 1 and len(texts(model.seen[1][0])) == 1
    assert events[-1].answer_markdown == "Nowa."


async def test_the_watcher_starts_a_new_talk_only_when_nobody_waits(world: World):
    agent, _, events, _, _ = make([text_turn("Raz.")], memory=world.memory)
    await agent.ask(1, "Raz?")
    agent.busy = True
    await agent.follow_campaign(status(date="1444.11.11", tag="FRA", session=2))
    assert agent.messages
    agent.busy = False
    await agent.follow_campaign(status(date="1444.11.11", tag="FRA", session=2))
    assert agent.messages == [] and events[-1] == ConversationReset(loop_mod.OTHER_CAMPAIGN)


async def test_stop_during_a_web_search_does_not_spoil_the_next_question():
    waiting = {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {}}
    agent, _, _, _, _ = make([])
    agent.messages = [{"role": "user", "content": [{"type": "text", "text": "x"}]}, {"role": "assistant", "content": [waiting]}]
    await agent._after_stop(0)
    assert [m["role"] for m in agent.messages] == ["user", "assistant"] and waiting not in agent.messages[-1]["content"]


async def test_stop_after_a_search_asked_together_with_another_tool():
    waiting = {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {}}
    use = {"type": "tool_use", "id": "t1", "name": "x", "input": {}}
    agent, _, _, _, _ = make([])
    question = {"role": "user", "content": [{"type": "text", "text": "x"}]}
    agent.messages = [question, {"role": "assistant", "content": [waiting, use]},
                      {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": []}]}]
    await agent._after_stop(0)
    assert agent.messages[0] is question and len(agent.messages) == 2 and agent.messages[1]["role"] == "assistant"


async def test_consent_does_not_stop_the_summary():
    """Same zgody jedna po drugiej: streszczenie kończy się w tle, a wynik zmiany i tak trafia do modelu."""
    agent, model, _, _, _ = make([big("Raz.", 170_000)], [SUMMARY])
    model.wait = asyncio.Event()
    await agent.ask(1, "1")
    await agent.carry_out(2, 1)
    assert agent._tidy is not None and not agent._tidy.done()
    model.wait.set()
    await settled(agent)
    assert agent.messages[0]["content"] is SUMMARY

