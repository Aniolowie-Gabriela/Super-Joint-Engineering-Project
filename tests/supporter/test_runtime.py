"""Rdzeń w wątku: pytanie z wątku UI -> zdarzenia z powrotem."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from eu4_supporter import credentials, runtime as runtime_mod
from eu4_supporter.config import Settings
from eu4_supporter.contracts import GameStatus, ModelTurn, StatusChanged, ToolOutcome, TurnFailed, TurnFinished


class Bridge:
    async def tool_specs(self):
        return []

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome([])

    async def status(self) -> GameStatus:
        return GameStatus("ok", "", date="1444.11.11", player_tag="POL", paused=True)

    async def pause_for_agent(self) -> bool:
        return False

    async def resume_after_agent(self) -> None: ...

    async def stop_input(self) -> None: ...

    async def open_events(self):
        return []

    async def choose_event(self, event_number: int, option_number: int) -> ToolOutcome:
        return ToolOutcome([])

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
