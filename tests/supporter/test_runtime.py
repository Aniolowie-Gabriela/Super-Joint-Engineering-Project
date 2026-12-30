"""Rdzeń w wątku: pytanie z wątku UI -> zdarzenia z powrotem."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from eu4_supporter import credentials, runtime as runtime_mod
from eu4_supporter.config import Settings
from eu4_supporter.contracts import (
    ActionDone, GameStatus, MemoryChanged, MemoryNote, ModelTurn, PlannedCall, ProposalClosed, ProposalShown, StatusChanged,
    ToolOutcome, ToolSpec, ToolUse, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)
from eu4_supporter.memory import CampaignMemory


class Bridge:
    async def tool_specs(self):
        return []

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome([])

    async def status(self) -> GameStatus:
        return GameStatus("ok", "", date="1444.11.11", player_tag="POL", paused=True)

    async def state(self, whole: bool) -> ToolOutcome:
        return ToolOutcome([{"type": "text", "text": "Kraj: złoto 120."}], values={"złoto": "120"})

    async def pause_for_agent(self) -> bool:
        return False

    async def resume_after_agent(self) -> None: ...

    async def stop_input(self) -> None: ...

    async def open_events(self):
        return []

    async def event_definition(self, event_id: str):
        return None


class Model:
    async def stream_turn(self, *, system, messages, tools, on_progress, on_text) -> ModelTurn:
        return ModelTurn([{"type": "text", "text": "Cześć"}], "end_turn", [], "Cześć")

    async def decide_json(self, *, system, content, schema):
        return {}


@pytest.fixture
def collected(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    events: list[Any] = []
    lock = threading.Lock()

    def sink(event):
        with lock:
            events.append(event)

    return events, sink


def wait_for(events, kind, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = [e for e in list(events) if isinstance(e, kind)]
        if found:
            return found
        time.sleep(0.02)
    raise AssertionError(f"brak zdarzenia {kind.__name__}: {events}")


def test_ask_roundtrip(collected, monkeypatch, tmp_path):
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                 settings=Settings())
    rt.start()
    try:
        ready = wait_for(events, StatusChanged)
        assert ready[0].code == "ready"
        rt.ask("Hej")
        finished = wait_for(events, TurnFinished)
        assert finished[0].answer_markdown == "Cześć"
    finally:
        rt.shutdown()


def test_no_key_status_and_refusal_to_answer(collected, monkeypatch):
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: None)
    monkeypatch.setattr(credentials, "has_cli_login", lambda: False)
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                 settings=Settings())
    rt.start()
    try:
        status = wait_for(events, StatusChanged)
        assert status[0].code == "no_key"
        rt.ask("Hej")
        failed = wait_for(events, TurnFailed)
        assert failed[0].message_pl == runtime_mod.NO_KEY_TEXT
    finally:
        rt.shutdown()


def test_agent_gets_knowledge_base_from_data_dir(collected, monkeypatch, tmp_path):
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                 settings=Settings())
    rt.start()
    try:
        wait_for(events, StatusChanged)
        assert rt.knowledge is not None and rt.knowledge.user_dir == tmp_path / "wiedza"
        assert rt.agent.knowledge is not None and rt.agent.knowledge.kb is rt.knowledge
    finally:
        rt.shutdown()


def test_broken_knowledge_does_not_stop_the_runtime(collected, monkeypatch):
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")

    def broken():
        raise OSError("dysk")

    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                 settings=Settings(), knowledge_factory=broken)
    rt.start()
    try:
        assert wait_for(events, StatusChanged)[0].code == "ready"
        assert rt.knowledge is None and rt.agent.knowledge is None
    finally:
        rt.shutdown()


def test_status_texts_are_masculine_and_match_the_ui():
    """Supporter mówi o sobie w rodzaju męskim; rdzeń i UI pokazują te same teksty."""
    from eu4_supporter.ui import texts

    assert runtime_mod.READY_TEXT == texts.READY
    assert runtime_mod.WORKING_TEXT == texts.WORKING
    for text in (runtime_mod.READY_TEXT, runtime_mod.WORKING_TEXT, runtime_mod.BUSY_TEXT, runtime_mod.NO_KEY_TEXT):
        assert "Gotowa" not in text and "łam" not in text and "twojej" not in text


# --------------------------------------------------------------------------- zgoda i pamięć z wątku UI

class ProposingBridge(Bridge):
    """Gra z jedną zmianą do ustawienia."""

    def __init__(self) -> None:
        self.performed: list[str] = []
        self.run = "1-1"

    async def tool_specs(self):
        return [ToolSpec("game_budget_set", "budget", {"type": "object"}, "propose")]

    async def status(self) -> GameStatus:
        return GameStatus("ok", "", date="1444.11.11", player_tag="POL", paused=True, run=self.run)

    async def plan(self, name, args):
        return PlannedCall(name, "{}", name, "Ustawić armię na 100%", "ustawić armię na sto procent")

    async def perform(self, call):
        self.performed.append(call.tool)
        return ToolOutcome([], summary="Armia ma 100%", changed="yes")


class ProposingModel(Model):
    def __init__(self) -> None:
        self.turns = 0

    async def stream_turn(self, *, system, messages, tools, on_progress, on_text) -> ModelTurn:
        self.turns += 1
        if self.turns == 1:
            use = ToolUse("t1", "game_budget_set", {})
            return ModelTurn([{"type": "tool_use", "id": "t1", "name": use.name, "input": {}}], "tool_use", [use], "")
        text = 'Ustawię armię.\n\n<ustalenie cytat="nie chcę kolonii">Gracz nie chce kolonii.</ustalenie>'
        return ModelTurn([{"type": "text", "text": text}], "end_turn", [], text)


@pytest.fixture
def proposing(collected, monkeypatch, tmp_path):
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")
    bridge = ProposingBridge()
    memory = CampaignMemory(lambda event: rt._emit(event), save_dirs=lambda: [tmp_path / "brak"])
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=lambda: bridge, model_factory=lambda key: ProposingModel(),
                                      settings=Settings(), memory=memory)
    rt.start()
    rt.ask("Ustaw armię. Aha, nie chcę kolonii.")
    wait_for(events, TurnFinished)
    yield rt, bridge, events
    rt.shutdown()


def test_consent_and_memory_go_through_the_core(proposing, tmp_path):
    rt, bridge, events = proposing
    shown = wait_for(events, ProposalShown)[0]
    assert shown.lines == ("Ustawić armię na 100%",) and bridge.performed == []
    assert wait_for(events, MemoryNote)[0].text_pl == "Zapamiętałem: „Gracz nie chce kolonii.”"
    rt.approve(shown.id)
    assert wait_for(events, ActionDone)[0].entry.text_pl == "Armia ma 100%" and bridge.performed == ["game_budget_set"]
    assert (tmp_path / "dziennik.jsonl").exists()
    rt.forget("1")
    rt.remember("1")
    rt.undo_memory(1)
    rt.shutdown()
    lists = [[(e.id, e.removed) for e in event.entries] for event in events if isinstance(event, MemoryChanged)]
    assert lists[-4:] == [[("1", False)], [("1", True)], [("1", False)], []]
    assert "nie chce kolonii" not in "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "kampanie").glob("*.json"))


@pytest.mark.parametrize("how", ["stop", "decline", "new_conversation"])
def test_every_way_out_closes_the_proposal_and_changes_nothing(proposing, how):
    rt, bridge, events = proposing
    shown = wait_for(events, ProposalShown)[0]
    rt.decline(shown.id) if how == "decline" else getattr(rt, how)()
    assert wait_for(events, ProposalClosed)[0].id == shown.id
    rt.approve(shown.id)
    wait_for(events, TurnFailed)
    assert bridge.performed == []


def test_loading_another_game_closes_the_proposal_without_a_click(proposing, monkeypatch):
    rt, bridge, events = proposing
    wait_for(events, ProposalShown)
    bridge.run = "1-2"
    rt.retry_connection()
    assert "inna gra" in wait_for(events, ProposalClosed)[0].message_pl


def test_stop_pressed_twice_still_ends_the_turn(collected, monkeypatch):
    """Drugi „stop” urywał sprzątanie po pierwszym: okno czekało bez końca na wiadomość, że już stoi."""
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")

    class SlowModel(Model):
        async def stream_turn(self, **_):
            await asyncio.sleep(30)

    class SlowBridge(Bridge):
        async def stop_input(self) -> None:
            await asyncio.sleep(0.2)

    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=SlowBridge, model_factory=lambda key: SlowModel(), settings=Settings())
    rt.start()
    try:
        rt.ask("Hej")
        wait_for(events, TurnStarted)
        for _ in range(3):
            rt.stop()
            time.sleep(0.05)
        assert len(wait_for(events, TurnStopped)) == 1
    finally:
        rt.shutdown()
