"""Każde pytanie dostaje kontekst złożony od nowa: rozmowa bez odczytów, listy z kampanii, świeży stan gry."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import replace

from eu4_supporter.agent import loop as loop_mod
from eu4_supporter.agent.claude import COMMUNITY_TOOLS
from eu4_supporter.agent.loop import CACHED, COMPACT_AT, KEPT, LAST_STEP, NO_MORE_STEPS, ON_DEMAND, STOPPED, Agent, api_tool
from eu4_supporter.agent.marks import advice_marks
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.config import MAX_AGENT_STEPS
from eu4_supporter.contracts import (
    AnswerDelta, ConversationReset, GameStatus, MemoryNote, ModelError, ModelTurn, Progress, Spoken, ToolOutcome, ToolSpec, ToolUse, TurnFailed,
    TurnFinished,
)
from eu4_supporter.game.bridge import ADVISOR_TOOLS, CONSENT_TOOLS
from eu4_supporter.knowledge import KNOWLEDGE_NAMES
from eu4_supporter.memory import Book
from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn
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
    now = status(date="1450.5.1")

    async def status(self):
        return self.now


def big(text: str, tokens: int = COMPACT_AT + 5_000):
    return replace(text_turn(text), context_tokens=tokens)


def make(turns, summaries=(), memory=None):
    events: list = []
    model = Model(turns, summaries)
    notes: list[str] = []
    agent = Agent(Bridge(), model, events.append, clock=lambda: NOW, memory=memory, on_note=lambda turn, line: notes.append(line))
    return agent, model, events, notes


def texts(message) -> list[str]:
    return [block["text"] for block in message["content"]]


def said(model, step: int = -1) -> str:
    """Wszystko, co poszło do modelu w tym kroku."""
    return json.dumps(model.seen[step], ensure_ascii=False)


async def settled(agent) -> None:
    if agent._tidy is not None:
        await asyncio.wait({agent._tidy})


# --------------------------------------------------------------------------- z czego składa się zapytanie

async def test_earlier_reads_and_thoughts_are_gone_but_the_talk_stays():
    thought = {"type": "thinking", "thinking": "", "signature": "x"}
    call = ToolUse("t1", "tongs_player", {})
    reading = ModelTurn(content=[thought, {"type": "tool_use", "id": "t1", "name": call.name, "input": {}}], stop_reason="tool_use",
                        tool_uses=[call], text="")
    agent, model, _, _ = make([reading, text_turn("<glos>Bierz.</glos>\n\nWeź sojusz."), text_turn("Dwa.")])
    await agent.ask(1, "Kogo?")
    assert "signature" in said(model, 1) and "tool_result" in said(model, 1)       # w trakcie odpowiedzi nic nie znika
    assert model.seen[1][:1] == model.seen[0]                                       # tylko dopisywane
    await agent.ask(2, "Czemu?")
    sent = model.seen[2]
    assert [m["role"] for m in sent] == ["user", "assistant", "user"]
    assert "signature" not in said(model) and "tool_result" not in said(model)
    assert texts(sent[0]) == ["[Data w grze: 1450.5.1]\nKogo?"] and texts(sent[1]) == ["<glos>Bierz.</glos>\n\nWeź sojusz."]
    assert said(model).count("Stan gry, odczyt nr") == 1 and "odczyt nr 2" in said(model)   # jedna wartość na pole


async def test_the_past_is_the_same_every_time_so_the_cache_works():
    agent, model, _, _ = make([text_turn(f"Odpowiedź {n}.") for n in range(4)])
    for n in range(4):
        await agent.ask(n + 1, f"Pytanie {n}")

    def plain(messages):
        return [{**m, "content": [{k: v for k, v in b.items() if k != "cache_control"} for b in m["content"]]} for m in messages]

    for earlier, later in zip(model.seen, model.seen[1:]):
        past = plain(earlier[:-1])
        assert plain(later)[:len(past)] == past
        marked = [b for m in later for b in m["content"] if "cache_control" in b]
        assert marked == [later[-2]["content"][-1]] and marked[0]["cache_control"] == CACHED
    assert "cache_control" not in json.dumps(agent.history)


async def test_twenty_questions_need_no_summary():
    agent, model, _, _ = make([big("Odpowiedź.", 60_000) for _ in range(22)])
    for n in range(22):
        await agent.ask(n + 1, "Pytanie")
    assert agent._tidy is None and model.summarised == [] and len(agent.history) == 44


async def test_the_size_that_counts_is_the_one_without_this_answers_reads():
    first = replace(tool_turn(ToolUse("t", "tongs_player", {})), context_tokens=30_000)
    agent, model, _, _ = make([first, big("Dużo odczytów.")], [SUMMARY])
    await agent.ask(1, "Pytanie")
    assert agent._context == 30_000 and agent._tidy is None


# --------------------------------------------------------------------------- limit kroków

async def test_after_the_last_step_the_model_answers_with_what_it_has():
    steps = [tool_turn(ToolUse(f"t{n}", "tongs_player", {})) for n in range(MAX_AGENT_STEPS)]
    agent, model, events, _ = make([*steps, text_turn("Weź to, ale nie sprawdziłem floty.")])
    await agent.ask(1, "Co wybrać?")
    assert events[-1].answer_markdown == "Weź to, ale nie sprawdziłem floty."
    assert LAST_STEP not in said(model, MAX_AGENT_STEPS - 1) and model.seen[-1][-1]["content"][-1]["text"] == LAST_STEP
    assert model.seen[-1][-1]["content"][0]["type"] == "tool_result"   # wyniki narzędzi muszą stać pierwsze


async def test_a_model_that_keeps_reading_is_refused_once_and_then_stopped():
    steps = [tool_turn(ToolUse(f"t{n}", "tongs_player", {})) for n in range(MAX_AGENT_STEPS + 2)]
    agent, model, events, _ = make(steps)
    await agent.ask(1, "Co wybrać?")
    assert len(agent.bridge.calls) == MAX_AGENT_STEPS and NO_MORE_STEPS in said(model, MAX_AGENT_STEPS + 1)
    assert "zbyt wielu kroków" in events[-1].answer_markdown and len(agent.history) == 2


async def test_a_search_in_the_web_is_not_a_step():
    paused = ModelTurn(content=[{"type": "text", "text": "x"}], stop_reason="pause_turn", tool_uses=[], text="")
    steps = [turn for n in range(MAX_AGENT_STEPS) for turn in (paused, tool_turn(ToolUse(f"t{n}", "tongs_player", {})))]
    agent, _, events, _ = make([*steps, text_turn("Gotowe.")])
    await agent.ask(1, "x")
    assert events[-1].answer_markdown == "Gotowe."


# --------------------------------------------------------------------------- streszczenie jako zabezpieczenie

async def test_a_huge_talk_is_summarised_after_the_answer_and_keeps_the_last_questions():
    agent, model, events, _ = make([text_turn("Raz."), text_turn("Dwa."), text_turn("Trzy."), big("Cztery."), text_turn("Pięć.")], [SUMMARY])
    for n in range(4):
        await agent.ask(n + 1, f"Pytanie {n}")
    assert isinstance(events[-1], TurnFinished) and model.summarised == []   # gracz ma już odpowiedź
    await settled(agent)
    assert len(model.summarised[0]) == 8 and agent.history[0] == {"role": "assistant", "content": SUMMARY}
    await agent.ask(5, "to drugie")
    sent = model.seen[4]
    assert sent[0]["content"] is SUMMARY and len(sent) == 1 + 2 * KEPT + 1
    assert "Pytanie 1" in texts(sent[1])[0] and texts(sent[-2]) == ["Cztery."]   # „to drugie” ma do czego się odnieść


async def test_a_summary_alone_goes_back_unchanged():
    assert loop_mod.past([{"role": "assistant", "content": SUMMARY}]) == [{"role": "assistant", "content": SUMMARY}]


async def test_a_new_question_does_not_wait_for_the_summary():
    agent, model, _, _ = make([big("Pierwsza."), text_turn("Druga.")], [SUMMARY])
    model.wait = asyncio.Event()
    await agent.ask(1, "Pytanie")
    await asyncio.sleep(0)
    await agent.ask(2, "Szybko dalej")
    assert len(model.seen[1]) == 3 and texts(agent.history[-1]) == ["Druga."]   # cała rozmowa, nic nie zginęło


async def test_a_very_long_talk_waits_once_so_it_cannot_grow_forever():
    agent, model, events, _ = make([big("Pierwsza.", 2 * COMPACT_AT + 10_000), text_turn("Druga.")], [SUMMARY])
    model.wait = asyncio.Event()
    await agent.ask(1, "Pytanie")
    turn = asyncio.create_task(agent.ask(2, "Szybko dalej"))
    await asyncio.sleep(0.01)
    assert events[-1] == Progress(2, loop_mod.TIDYING_NOTE) and len(model.seen) == 1
    model.wait.set()
    await turn
    assert model.seen[1][0]["content"] is SUMMARY


async def test_failed_summaries_only_cut_the_oldest_questions():
    agent, _, _, _ = make([big("Odpowiedź.") for _ in range(50)])
    for n in range(50):
        await agent.ask(n + 1, f"Pytanie {n}")
        await settled(agent)
    assert len(agent.history) <= 2 * (loop_mod.KEPT_WITHOUT_SUMMARY + 2) and "Pytanie 49" in texts(agent.history[-2])[0]
    assert agent.history[0]["role"] == "user"


async def test_consent_does_not_stop_the_summary():
    agent, model, _, _ = make([big("Raz.")], [SUMMARY])
    model.wait = asyncio.Event()
    await agent.ask(1, "1")
    await agent.carry_out(2, 1)
    assert agent._tidy is not None and not agent._tidy.done()
    model.wait.set()
    await settled(agent)
    assert agent.history[0]["content"] is SUMMARY


# --------------------------------------------------------------------------- co zostaje po przerwanej odpowiedzi

async def test_what_was_set_in_the_game_stays_in_the_talk():
    """Bez tego model czyta własne „ustawię” i nie wie, że to już zrobione albo odrzucone."""
    agent, model, _, _ = make([text_turn("Ustawię edykt."), text_turn("Dalej wojsko."), text_turn("Tak.")])
    await agent.ask(1, "Ustaw edykt")
    agent._before_next.append("[Supporter wykonał za zgodą gracza: edykt w Mazowszu.]")
    await agent.ask(2, "Co dalej?")
    await agent.ask(3, "Co z Mazowszem?")
    assert said(model).count("edykt w Mazowszu") == 1 and agent._before_next == []


async def test_a_new_conversation_started_in_the_middle_gets_nothing_from_the_old_one():
    agent, model, _, _ = make([text_turn("Ustawię edykt.")])
    await agent.ask(1, "Ustaw edykt")
    agent._before_next.append("[Supporter wykonał za zgodą gracza: edykt w Mazowszu.]")
    waiting = asyncio.Event()

    async def slow(**_):
        waiting.set()
        await asyncio.Event().wait()

    model.stream_turn = slow
    turn = asyncio.create_task(agent.ask(2, "Co dalej?"))
    await waiting.wait()
    turn.cancel()
    agent.reset()   # tak robi runtime: czyści rozmowę, zanim przerwana odpowiedź zdąży posprzątać
    await asyncio.gather(turn, return_exceptions=True)
    assert agent.history == agent._before_next == agent.messages == []


async def test_a_failed_answer_leaves_no_trace_and_the_notes_wait_for_the_next_question():
    agent, model, _, _ = make([text_turn("Raz."), ModelError("Brak internetu."), text_turn("Dwa.")])
    await agent.ask(1, "1")
    agent._before_next.append("[Gracz nie zgodził się na: edykt.]")
    await agent.ask(2, "Nieudane")
    assert len(agent.history) == 2
    await agent.ask(3, "Teraz")
    assert "Nieudane" not in said(model) and "Gracz nie zgodził się na: edykt" in texts(model.seen[-1][-1])[-1]


async def test_a_stopped_answer_stays_as_a_question_without_an_answer():
    agent, model, _, _ = make([])
    started = asyncio.Event()

    async def slow(**_):
        started.set()
        await asyncio.Event().wait()

    model.stream_turn = slow
    turn = asyncio.create_task(agent.ask(1, "Co dalej?"))
    await started.wait()
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)
    assert [texts(m) for m in agent.history] == [["[Data w grze: 1450.5.1]\nCo dalej?"], [STOPPED]]


def test_rare_tools_are_loaded_only_when_the_model_looks_for_them():
    known = ADVISOR_TOOLS | KNOWLEDGE_NAMES
    assert ON_DEMAND <= known and not ON_DEMAND & CONSENT_TOOLS   # ustawianie gry i zwykłe odczyty model ma od razu
    listed = SYSTEM_PROMPT[SYSTEM_PROMPT.index("Opis tych narzędzi wczytujesz"):SYSTEM_PROMPT.index("Masz je wszystkie")]
    assert set(re.findall(r"[a-z]+(?:_[a-z]+)+", listed)) == ON_DEMAND | {tool["name"] for tool in COMMUNITY_TOOLS}
    rare, usual = (api_tool(ToolSpec(name, "opis", {"type": "object"}, "read")) for name in ("tongs_units", "game_ui_read"))
    assert rare["defer_loading"] is True and "cache_control" not in rare and "defer_loading" not in usual


# --------------------------------------------------------------------------- ustalenia z graczem

MARKED = "<glos>Dobrze.</glos>\n\nWeź drugą.\n\n<ustalenie cytat=\"nie chcę kolonii\">Gracz nie chce kolonii.</ustalenie>"


async def test_a_decision_is_saved_with_the_answer_and_never_shown_as_a_mark(world: World):
    agent, model, events, notes = make([text_turn(MARKED), text_turn("Dwa."), text_turn("Trzy."), text_turn("Cztery.")], memory=world.memory)
    await agent.ask(1, "Co wybrać? Pamiętaj, nie chcę kolonii.")
    assert events[-1].answer_markdown == "Weź drugą."
    assert all("ustalenie" not in e.text for e in events if isinstance(e, AnswerDelta))
    assert world.notes == [MemoryNote(1, "Zapamiętałem: „Gracz nie chce kolonii.”")]
    assert any(note.startswith("PAMIĘĆ: zapisane") for note in notes)
    for turn in (2, 3):   # lista idzie za każdym razem, nie tylko po zmianie
        await agent.ask(turn, "A teraz?")
        assert "nr 1 | 1450.5.1 | Gracz nie chce kolonii." in texts(model.seen[-1][-1])[0]
    world.memory.undo(1)
    await agent.ask(4, "No i?")
    assert not any("Ustalenia z graczem" in text for text in texts(model.seen[-1][-1]))


async def test_the_goal_hidden_in_a_question_can_be_saved(world: World):
    mark = "Tak, sprzedaj.\n\n<ustalenie cytat=\"żeby mieć na armię lądową\">Gracz woli armię lądową niż flotę.</ustalenie>"
    agent, _, _, _ = make([text_turn(mark)], memory=world.memory)
    await agent.ask(1, "a nie lepiej sprzedać okręty żeby mieć na armię lądową?")
    assert world.texts == ["Gracz woli armię lądową niż flotę."]


async def test_no_lists_mean_no_extra_text(world: World):
    agent, model, _, _ = make([text_turn("Raz.")], memory=world.memory)
    await agent.ask(1, "Co wybrać?")
    assert len(texts(model.seen[0][0])) == 2   # stan gry i pytanie


async def test_after_closing_the_game_the_lists_stay_and_in_the_menu_they_go(world: World):
    await world.see(status(date="1450.5.1"))
    world.tell()
    agent, model, _, _ = make([text_turn("Raz."), text_turn("Dwa.")], memory=world.memory)
    agent.bridge.now = GameStatus("no_game", "Włącz EU4.")
    await agent.ask(5, "Jaki plan na jutro?")
    assert "Gracz nie chce kolonii" in said(model) and "niedostępna" in said(model)
    agent.bridge.now = GameStatus("menu", "Wczytaj grę.")
    await agent.ask(6, "A teraz?")
    assert "Gracz nie chce kolonii" not in said(model)


async def test_a_question_right_after_loading_another_campaign_carries_nothing_over(world: World):
    agent, model, events, _ = make([text_turn(MARKED + ADVISED), text_turn("Nowa.")], memory=world.memory)
    world.save(date="1450.5.1")
    await world.see(status(date="1450.5.1"), times=2)
    await agent.ask(1, "Wiesz, nie chcę kolonii.")
    agent.bridge.now = status(date="1444.11.11", tag="FRA", session=2)
    await agent.ask(2, "Kim gram?")
    assert ConversationReset(loop_mod.OTHER_CAMPAIGN) in events
    assert len(model.seen[1]) == 1 and len(texts(model.seen[1][0])) == 2
    assert events[-1].answer_markdown == "Nowa."


async def test_the_watcher_starts_a_new_talk_only_when_nobody_waits(world: World):
    agent, _, events, _ = make([text_turn("Raz.")], memory=world.memory)
    await agent.ask(1, "Raz?")
    agent.busy = True
    await agent.follow_campaign(status(date="1444.11.11", tag="FRA", session=2))
    assert agent.history
    agent.busy = False
    await agent.follow_campaign(status(date="1444.11.11", tag="FRA", session=2))
    assert agent.history == [] and events[-1] == ConversationReset(loop_mod.OTHER_CAMPAIGN)


# --------------------------------------------------------------------------- rady Supportera

ADVISED = "\n<rada podstawa=\"siła robocza 9,267, złoto 899\">Weź kompanię najemną zamiast werbować piechotę.</rada>"


async def test_advice_comes_back_with_every_question_and_the_player_never_sees_it(world: World):
    agent, model, events, notes = make([text_turn("Weź najemników." + ADVISED), text_turn("Dwa."),
                                        text_turn("Trzy.\n<rada nr=\"1\" status=\"przyjęta\" cytat=\"wezmę ich\"></rada>"), text_turn("Cztery.")],
                                       memory=world.memory)
    await agent.ask(1, "Mam mało ludzi, co robić?")
    assert events[-1].answer_markdown == "Weź najemników." and all("rada" not in e.text for e in events if isinstance(e, AnswerDelta))
    assert any(note.startswith("RADA: zapisane") for note in notes)
    await agent.ask(2, "Co dalej?")
    line = "rada nr 1 | 1450.5.1, odczyt nr 1 | czeka | Weź kompanię najemną zamiast werbować piechotę. | podstawa: siła robocza 9,267, złoto 899"
    assert line in texts(model.seen[1][-1])[0]
    await agent.ask(3, "Dobra, wezmę ich.")
    await agent.ask(4, "Komu wypowiedzieć wojnę?")
    assert line.replace("czeka", "przyjęta") + " | gracz: „wezmę ich”" in texts(model.seen[3][-1])[0]


async def test_advice_survives_a_new_talk_a_summary_and_a_restart(world: World):
    world.save(date="1450.5.1")
    await world.see(status(date="1450.5.1"), times=2)
    agent, model, _, _ = make([big("Raz." + ADVISED), text_turn("Dwa."), text_turn("Trzy.")], [SUMMARY], memory=world.memory)
    await agent.ask(1, "1")
    await settled(agent)
    await agent.ask(2, "2")
    assert "rada nr 1" in texts(model.seen[1][-1])[0]
    agent.reset()
    await agent.ask(3, "3")
    assert len(model.seen[2]) == 1 and "rada nr 1" in texts(model.seen[2][0])[0]
    again, model, _, _ = make([text_turn("Raz.")], memory=world.start())
    await again.ask(1, "Co dalej?")
    assert "rada nr 1" in texts(model.seen[0][0])[0]


async def test_advice_without_a_known_campaign_lives_as_long_as_the_talk():
    agent, model, _, _ = make([text_turn("Raz." + ADVISED), text_turn("Dwa.")])
    await agent.ask(1, "1")
    await agent.ask(2, "2")
    assert "rada nr 1" in texts(model.seen[1][-1])[0]
    agent.reset()
    assert agent._advices.items == []


async def test_the_model_can_read_all_its_advice():
    agent, model, _, _ = make([text_turn("Raz." + ADVISED), tool_turn(ToolUse("h", "campaign_history", {"field": "rady"})), text_turn("Dwa.")])
    await agent.ask(1, "1")
    await agent.ask(2, "Co mi radziłeś?")
    assert "Weź kompanię najemną" in model.seen[2][-1]["content"][0]["content"][0]["text"]


# --------------------------------------------------------------------------- kłopotliwe odpowiedzi modelu

async def test_no_note_is_added_while_the_api_still_searches():
    """Przy niedokończonym wyszukiwaniu API przyjmuje z powrotem same wyniki narzędzi; dopisek dawał błąd 400."""
    searching = {"type": "server_tool_use", "id": "s1", "name": "web_search", "input": {}}
    steps = [tool_turn(ToolUse(f"t{n}", "tongs_player", {})) for n in range(MAX_AGENT_STEPS)]
    steps[-1].content.append(searching)
    agent, model, events, _ = make([*steps, text_turn("Gotowe.")])
    await agent.ask(1, "x")
    assert [b["type"] for b in model.seen[-1][-1]["content"]] == ["tool_result"] and events[-1].answer_markdown == "Gotowe."
    steps[-1].content.append({"type": "web_search_tool_result", "tool_use_id": "s1", "content": []})
    agent, model, _, _ = make([*steps, text_turn("Gotowe.")])
    await agent.ask(1, "x")
    assert model.seen[-1][-1]["content"][-1]["text"] == LAST_STEP


async def test_an_undone_or_refused_decision_is_taken_back(world: World):
    refused = "Dobrze.\n<ustalenie cytat=\"tego nie mówiłem\">Gracz chce wojny z Francją.</ustalenie>"
    agent, model, _, _ = make([text_turn(MARKED), text_turn("Dwa."), text_turn(refused), text_turn("Trzy.")], memory=world.memory)
    await agent.ask(1, "Co wybrać? Pamiętaj, nie chcę kolonii.")
    world.memory.undo(1)
    await agent.ask(2, "No i?")
    assert texts(model.seen[-1][-1])[0] == loop_mod.NO_DECISIONS
    agent.reset()
    await agent.ask(3, "Co dalej?")
    assert loop_mod.NO_DECISIONS not in said(model)
    await agent.ask(4, "A teraz?")
    assert texts(model.seen[-1][-1])[0] == loop_mod.NO_DECISIONS


async def test_marks_alone_do_not_replace_what_was_already_said():
    explained = replace(tool_turn(ToolUse("t", "tongs_player", {})), text="<glos>Weź go.</glos>\n\nJan jest tani.")
    agent, _, events, _ = make([explained, text_turn(ADVISED.strip())])
    await agent.ask(1, "Kogo wziąć?")
    assert events[-1].answer_markdown == "Jan jest tani." and "Jan jest tani." in texts(agent.history[-1])[0]
    assert len(agent._advices.items) == 1


async def test_noting_what_the_player_did_is_not_an_empty_answer():
    agent, _, events, _ = make([text_turn("Raz." + ADVISED), text_turn("<rada nr=\"1\" status=\"zrobiona\"/>")])
    await agent.ask(1, "1")
    await agent.ask(2, "Dzięki, zrobiłem.")
    assert events[-1].answer_markdown == "Dobrze." and agent._advices.items[0].status == "zrobiona"


async def test_thoughts_without_any_answer_are_an_error():
    only = ModelTurn(content=[{"type": "thinking", "thinking": "", "signature": "x"}], stop_reason="end_turn", tool_uses=[], text="")
    agent, _, events, _ = make([only])
    await agent.ask(1, "x")
    assert isinstance(events[-1], TurnFailed) and agent.history == []


async def test_a_mark_before_or_inside_the_spoken_part_is_neither_shown_nor_said():
    mark = "<rada podstawa=\"złoto 10\">Weź sojusz z Danią.</rada>"
    for answer in (f"{mark}\n<glos>Weź sojusz.</glos>\n\nDania pomoże.", f"<glos>Weź sojusz. {mark}</glos>\n\nDania pomoże."):
        agent, model, events, _ = make([])

        async def stream(on_text, **_):
            for ch in answer:
                on_text(ch)
            return text_turn(answer)

        model.stream_turn = stream
        await agent.ask(1, "x")
        assert "".join(e.text for e in events if isinstance(e, AnswerDelta)) == events[-1].answer_markdown == "Dania pomoże."
        assert [e.text for e in events if isinstance(e, Spoken)] == ["Weź sojusz."] and len(agent._advices.items) == 1


async def test_going_to_the_menu_before_the_answer_ends_does_not_lose_the_advice(world: World):
    world.save(date="1450.5.1")
    await world.see(status(date="1450.5.1"), times=2)
    agent, model, _, _ = make([text_turn("Raz." + ADVISED)], memory=world.memory)
    book, answer = world.memory.book, model.stream_turn

    async def slow(**kw):
        await world.see(GameStatus("menu", "Wczytaj grę."))
        return await answer(**kw)

    model.stream_turn = slow
    await agent.ask(1, "Co dalej?")
    assert [a.text for a in book.advice.items] == ["Weź kompanię najemną zamiast werbować piechotę."]
    assert [a.nr for a in world.memory._load(book.id).advice.items] == [1]


async def test_a_number_from_the_old_list_does_not_touch_the_recognised_campaign(world: World):
    agent, model, _, _ = make([text_turn("Raz." + ADVISED), text_turn("Dwa.\n<rada nr=\"1\" status=\"zrobiona\"></rada>")], memory=world.memory)
    await agent.ask(1, "Co dalej?")
    other, answer = Book("0" * 12, "inna"), model.stream_turn
    other.advice.apply(advice_marks(ADVISED.replace("Weź kompanię", "Zwolnij kompanię")), "", date="1449.1.1", run="x", read=1)

    async def slow(**kw):
        world.memory.book = other   # tak jak po zapisie gry, który dopiero teraz pokazał, która to kampania
        return await answer(**kw)

    model.stream_turn = slow
    await agent.ask(2, "Zrobione, co dalej?")
    assert [a.status for a in other.advice.items] == ["czeka"]


# --------------------------------------------------------------------------- alerty

class Alarmed(Bridge):
    crown = "19%"

    async def state(self, whole: bool):
        return ToolOutcome([{"type": "text", "text": f"Kraj: złoto 120.\nPrzypomnienia gry (1): Za mało rywali.\nZiemie korony: {self.crown}."}],
                           values={"złoto": "120", "przypomnienia gry": "Za mało rywali (Too few rivals)", "ziemie korony": self.crown})


async def test_alerts_stand_between_the_state_and_the_question_and_quiet_down_once_told(world: World):
    world.save(date="1450.5.1")
    await world.see(status(date="1450.5.1"), times=2)
    agent, model, _, notes = make([
        text_turn('Zajmij ziemię.\n<alert nr="1" status="omówiony"/>'), text_turn("Tak."), text_turn("Oto całość."),
        text_turn('Dobrze.\n<alert nr="2" status="gracz tak chce" cytat="Rywali celowo nie ustawiam"/>')], memory=world.memory)
    agent.bridge = Alarmed()
    await agent.ask(1, "Mogę wziąć kredyt?")
    state, alerts, asked = texts(model.seen[0][-1])[-3:]
    assert state.startswith("[Stan gry, odczyt nr 1") and "Przypomnienia gry (" not in state and asked.endswith("Mogę wziąć kredyt?")
    assert "alert nr 1 | PRÓG | nowy" in alerts and "alert nr 2 | przypomnienie gry | nowy" in alerts
    assert "nie może spaść poniżej 20%" in alerts and any("ALERT: zapisane" in note for note in notes)
    await agent.ask(2, "A jaki kredyt?")
    alerts = texts(model.seen[1][-1])[-2]
    assert "alert nr 1 |" not in alerts and "Poza listą: 1" in alerts and "alert nr 2 | przypomnienie gry | trwa, nieomówiony" in alerts
    await agent.ask(3, "Co jeszcze muszę zrobić?")
    assert "alert nr 1 | PRÓG | omówiony | od 1450.5.1" in texts(model.seen[2][-1])[-2]
    await agent.ask(4, "Rywali celowo nie ustawiam.")
    again, model, _, _ = make([text_turn("Tak.")], memory=world.start())
    again.bridge = Alarmed()
    await again.ask(1, "Mogę wziąć kredyt?")   # po ponownym włączeniu pierwsze pytanie dostaje pełną listę
    alerts = texts(model.seen[-1][-1])[-2]
    assert "gracz tak chce | od 1450.5.1" in alerts and "gracz: „Rywali celowo nie ustawiam”" in alerts


async def test_a_failed_answer_leaves_the_alerts_new():
    agent, model, _, _ = make([ModelError("Błąd", "x"), text_turn("Tak.")])
    agent.bridge = Alarmed()
    for turn in (1, 2):
        await agent.ask(turn, "Mogę wziąć kredyt?")
    assert "alert nr 1 | PRÓG | nowy" in texts(model.seen[-1][-1])[-2]


def test_the_model_knows_that_the_list_of_reminders_is_not_whole():
    whole = "Kraj: złoto 5.\nPrzypomnienia gry (2): Za mało rywali (Too few rivals); Kończy się rozejm (Truce will expire)."
    assert loop_mod.without_reminders(whole) == "Kraj: złoto 5."
    assert loop_mod.without_reminders(f"{whole} Nazw 3 nie odczytałem, poda je game_alerts.").endswith(
        "\nPrzypomnienia gry: Nazw 3 nie odczytałem, poda je game_alerts.")
