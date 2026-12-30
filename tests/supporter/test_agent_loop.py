"""Pętla agenta na atrapach gry i modelu."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import pytest

from eu4_supporter.agent.loop import Agent, pending_tool_uses
from eu4_supporter.contracts import (
    ActionDone, AnswerDelta, GameStatus, ModelError, ModelTurn, Progress, Spoken, ToolOutcome, ToolSpec, ToolUse,
    TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)

NOW = datetime(2026, 12, 10, 12, 0)


class FakeBridge:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.paused = False
        self.pause_calls = 0
        self.resume_calls = 0
        self.stopped = False
        self.block: asyncio.Event | None = None

    async def tool_specs(self) -> list[ToolSpec]:
        schema = {"type": "object", "properties": {"selector": {"type": "string"}},
                  "required": ["selector"], "additionalProperties": False}
        return [
            ToolSpec("tongs_player", "player", {"type": "object", "properties": {}}, "read"),
            ToolSpec("tongs_ui_click", "click", schema, "act"),
            ToolSpec("tongs_speed", "speed", {"type": "object", "properties": {"speed": {"type": "integer"}}}, "act"),
        ]

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        self.calls.append((name, args))
        if self.block is not None:
            await self.block.wait()
        if name == "tongs_ui_click":
            return ToolOutcome([{"type": "text", "text": '{"ok": true}'}], summary=f"Kliknąłem: {args['selector']}")
        return ToolOutcome([{"type": "text", "text": '{"tag": "POL"}'}])

    async def status(self) -> GameStatus:
        return GameStatus("ok", "", date="1444.11.11", player_tag="POL", player_name="Polska", paused=False)

    async def state(self, whole: bool) -> ToolOutcome:
        return ToolOutcome([{"type": "text", "text": "Kraj: złoto 120."}], values={"złoto": "120"})

    async def pause_for_agent(self) -> bool:
        self.pause_calls += 1
        self.paused = True
        return True

    async def resume_after_agent(self) -> None:
        self.resume_calls += 1
        self.paused = False

    async def stop_input(self) -> None:
        self.stopped = True


class FakeModel:
    def __init__(self, turns: list[Any]) -> None:
        self.turns = list(turns)
        self.seen: list[list[dict]] = []

    async def stream_turn(self, *, system, messages, tools, on_progress, on_text) -> ModelTurn:
        self.seen.append([dict(m) for m in messages])
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        if turn.text and not turn.tool_uses:
            on_text(turn.text)
        on_progress("notatka")
        return turn


def tool_turn(*uses: ToolUse) -> ModelTurn:
    content = [{"type": "tool_use", "id": u.id, "name": u.name, "input": u.input} for u in uses]
    return ModelTurn(content=content, stop_reason="tool_use", tool_uses=list(uses), text="")


def text_turn(text: str) -> ModelTurn:
    return ModelTurn(content=[{"type": "text", "text": text}], stop_reason="end_turn", tool_uses=[], text=text)


def make(turns):
    events: list[Any] = []
    bridge = FakeBridge()
    model = FakeModel(turns)
    agent = Agent(bridge, model, events.append, clock=lambda: NOW)
    return agent, bridge, model, events


async def test_chosen_words_go_to_the_speaker_and_not_to_the_screen():
    agent, _, model, events = make([text_turn("<glos>Bierz commandanta.</glos>\n\n**commandant**, bo wojna."),
                                    text_turn("Weź drugą opcję. Bo tak.")])
    await agent.ask(1, "Kogo?")
    kinds = [type(e).__name__ for e in events]
    assert [e.text for e in events if isinstance(e, Spoken)] == ["Bierz commandanta."]
    assert kinds.index("Spoken") < kinds.index("AnswerDelta")
    assert events[-1].answer_markdown == "**commandant**, bo wojna."
    assert all("glos" not in e.text for e in events if isinstance(e, AnswerDelta))
    await agent.ask(2, "A teraz?")                   # model zapomniał o znaczniku: mówimy początek odpowiedzi
    assert model.seen[1][1]["content"][0]["text"].startswith("<glos>")   # historia dla modelu bez zmian
    assert [e.text for e in events if isinstance(e, Spoken) and e.turn_id == 2] == ["Weź drugą opcję. Bo tak."]


async def test_answer_without_tools():
    agent, bridge, model, events = make([text_turn("Masz 120 dukatów.")])
    await agent.ask(1, "Ile mam złota?")
    assert isinstance(events[0], TurnStarted)
    done = events[-1]
    assert isinstance(done, TurnFinished) and done.answer_markdown == "Masz 120 dukatów."
    first_user = model.seen[0][0]["content"][0]["text"]
    assert "Polska" in first_user and "1444.11.11" in first_user and "Ile mam złota?" in first_user
    assert bridge.pause_calls == 0 and not agent.busy


async def test_act_tool_pauses_logs_and_resumes():
    use = ToolUse("t1", "tongs_ui_click", {"selector": "economy"})
    agent, bridge, model, events = make([tool_turn(use), text_turn("Gotowe.")])
    await agent.ask(1, "Otwórz gospodarkę")
    assert bridge.calls == [("tongs_ui_click", {"selector": "economy"})]
    assert bridge.pause_calls == 1 and bridge.resume_calls == 1
    actions = [e for e in events if isinstance(e, ActionDone)]
    assert actions[0].entry.text_pl == "Kliknąłem: economy" and actions[0].entry.game_date == "1444.11.11"
    assert events[-1].actions == (actions[0].entry,)
    # wynik narzędzia wraca do modelu w kolejnej turze
    result = model.seen[1][-1]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "t1"


async def test_read_tool_does_not_pause():
    agent, bridge, _model, events = make([tool_turn(ToolUse("t1", "tongs_player", {})), text_turn("POL")])
    await agent.ask(1, "Kim gram?")
    assert bridge.pause_calls == 0 and not [e for e in events if isinstance(e, ActionDone)]


async def test_speed_tool_leaves_game_speed_to_model():
    use = ToolUse("t1", "tongs_speed", {"speed": 3})
    agent, bridge, _model, _events = make([tool_turn(use), text_turn("Ustawione.")])
    await agent.ask(1, "Puść grę na trójce")
    assert bridge.pause_calls == 0 and bridge.resume_calls == 0


async def test_invalid_tool_input_returns_error_to_model():
    use = ToolUse("t1", "tongs_ui_click", {"wrong": 1})
    agent, bridge, model, _events = make([tool_turn(use), text_turn("Nie wyszło.")])
    await agent.ask(1, "Kliknij")
    assert bridge.calls == []
    result = model.seen[1][-1]["content"][0]
    assert result["is_error"] is True


async def test_unknown_tool_is_error_not_crash():
    agent, _bridge, model, events = make([tool_turn(ToolUse("t1", "nope", {})), text_turn("ok")])
    await agent.ask(1, "x")
    assert isinstance(events[-1], TurnFinished)
    assert model.seen[1][-1]["content"][0]["is_error"] is True


async def test_model_error_rolls_back_history():
    agent, _bridge, _model, events = make([ModelError("Brak internetu.", "conn")])
    await agent.ask(1, "Hej")
    assert isinstance(events[-1], TurnFailed) and events[-1].message_pl == "Brak internetu."
    assert agent.messages == [] and not agent.busy


async def test_model_error_after_action_keeps_trace():
    use = ToolUse("t1", "tongs_ui_click", {"selector": "a"})
    agent, bridge, _model, events = make([tool_turn(use), ModelError("Brak internetu.", "conn")])
    await agent.ask(1, "Zrób coś")
    assert isinstance(events[-1], TurnFailed)
    assert "Kliknąłem: a" in agent.messages[0]["content"][0]["text"]
    assert agent.messages[-1]["role"] == "assistant"
    assert bridge.resume_calls == 1


async def test_refusal_is_failure():
    refusal = ModelTurn(content=[], stop_reason="refusal", tool_uses=[], text="")
    agent, _b, _m, events = make([refusal])
    await agent.ask(1, "x")
    assert isinstance(events[-1], TurnFailed)


async def test_json_value_error_is_retried():
    agent, _b, _m, events = make([ValueError("bad json"), text_turn("ok")])
    await agent.ask(1, "x")
    assert isinstance(events[-1], TurnFinished)


async def test_pause_turn_continues():
    paused = ModelTurn(content=[{"type": "text", "text": ""}], stop_reason="pause_turn", tool_uses=[], text="")
    agent, _b, model, events = make([paused, text_turn("koniec")])
    await agent.ask(1, "x")
    assert events[-1].answer_markdown == "koniec" and len(model.seen) == 2


async def test_step_limit():
    uses = [tool_turn(ToolUse(f"t{i}", "tongs_player", {})) for i in range(3)]
    agent, _b, _m, events = make(uses)
    agent.max_steps = 3
    await agent.ask(1, "x")
    assert isinstance(events[-1], TurnFinished) and "zbyt wielu kroków" in events[-1].answer_markdown


async def test_stop_mid_tool_releases_input_and_keeps_history_valid():
    use = ToolUse("t1", "tongs_ui_click", {"selector": "a"})
    agent, bridge, _model, events = make([tool_turn(use), text_turn("never")])
    bridge.block = asyncio.Event()
    task = asyncio.create_task(agent.ask(1, "Zrób coś długiego"))
    while not bridge.calls:
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert bridge.stopped and bridge.resume_calls == 1
    assert isinstance(events[-1], TurnStopped)
    assert pending_tool_uses(agent.messages) == []
    roles = [m["role"] for m in agent.messages]
    assert roles[-1] == "assistant" and not agent.busy


async def test_game_and_files_are_read_at_the_same_time_but_windows_in_order():
    uses = [ToolUse("t1", "tongs_player", {}), ToolUse("t2", "tongs_ui_click", {"selector": "a"}),
            ToolUse("t3", "game_files_search", {})]
    agent, bridge, model, _events = make([tool_turn(*uses), text_turn("ok")])
    specs, running = await bridge.tool_specs(), []
    bridge.tool_specs = lambda: _value([*specs, ToolSpec("game_files_search", "f", {"type": "object"}, "read")])
    files_started = asyncio.Event()

    async def call(name, args):
        running.append(name)
        if name == "game_files_search":
            files_started.set()
        elif name == "tongs_player":
            await asyncio.wait_for(files_started.wait(), 2)  # pliki ruszają, zanim gra odpowie
            assert "tongs_ui_click" not in running
        return ToolOutcome([{"type": "text", "text": name}])

    bridge.call = call
    await agent.ask(1, "x")
    assert [r["tool_use_id"] for r in model.seen[1][-1]["content"]] == ["t1", "t2", "t3"]
    assert [r["content"][0]["text"] for r in model.seen[1][-1]["content"]] == [u.name for u in uses]


async def test_model_knows_the_game_is_not_there():
    agent, bridge, model, _events = make([text_turn("ok")])
    bridge.status = lambda: _value(GameStatus("no_game", "Uruchom EU4 przez Anvil."))
    await agent.ask(1, "Jakie idee dla Polski?")
    asked = model.seen[0][-1]["content"][0]["text"]
    assert "niedostępna" in asked and "Uruchom EU4 przez Anvil." in asked and "Jakie idee dla Polski?" in asked


async def _value(value):
    return value


async def test_progress_forwarded():
    agent, _b, _m, events = make([text_turn("ok")])
    await agent.ask(1, "x")
    assert any(isinstance(e, Progress) and e.text_pl == "notatka" for e in events)
