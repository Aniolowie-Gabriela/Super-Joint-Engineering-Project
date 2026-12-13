from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import pytest

from eu4_supporter.agent.events import FAILED_PL, EventResolver
from eu4_supporter.contracts import (
    EventDecided,
    EventDecisionFailed,
    GameStatus,
    ModelError,
    ToolOutcome,
    ToolSpec,
)

NOW = datetime(2026, 12, 10, 12, 0)
OK = GameStatus(code="ok", message_pl="Gra gotowa.", date="1444.11.11",
                player_tag="POL", player_name="Polska", paused=True)
DEFINITION = "country_event = { id = flavor_pol.5 option = { name = a add_stability = 1 } }"


def make_event(**overrides: Any) -> dict[str, Any]:
    event = {
        "number": 1,
        "id": "flavor_pol.5",
        "title": "Sejm walny",
        "description": "Szlachta zbiera się na sejm.",
        "options": [
            {"number": 1, "text": "Wspieramy szlachtę", "enabled": True},
            {"number": 2, "text": "Wzmacniamy króla", "enabled": True},
            {"number": 3, "text": "Ukryta opcja", "enabled": False},
        ],
    }
    event.update(overrides)
    return event


class FakeBridge:
    def __init__(self, events: list[dict[str, Any]] | None = None,
                 status: GameStatus = OK) -> None:
        self.events = events if events is not None else [make_event()]
        self.status_value = status
        self.chosen: list[tuple[int, int]] = []
        self.choose_error = False
        self.status_calls = 0

    async def tool_specs(self) -> list[ToolSpec]:
        return []

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        return ToolOutcome(content=[])

    async def status(self) -> GameStatus:
        self.status_calls += 1
        return self.status_value

    async def pause_for_agent(self) -> bool:
        return False

    async def resume_after_agent(self) -> None:
        return None

    async def stop_input(self) -> None:
        return None

    async def open_events(self) -> list[dict[str, Any]]:
        return list(self.events)

    async def choose_event(self, event_number: int, option_number: int) -> ToolOutcome:
        self.chosen.append((event_number, option_number))
        if self.choose_error:
            return ToolOutcome(content=[{"type": "text", "text": "disabled"}], is_error=True)
        self.events = [e for e in self.events if e.get("number") != event_number]
        return ToolOutcome(content=[{"type": "text", "text": "closed"}])

    async def event_definition(self, event_id: str) -> str | None:
        return DEFINITION if event_id == "flavor_pol.5" else None


class FakeModel:
    def __init__(self, answer: dict[str, Any] | Exception | None = None) -> None:
        self.answer = answer if answer is not None else {
            "option_number": 2, "reason_pl": "Bo daje stabilność."}
        self.calls: list[dict[str, Any]] = []

    async def stream_turn(self, **kwargs: Any) -> Any:
        raise NotImplementedError

    async def decide_json(self, *, system: str, content: list[dict[str, Any]],
                          schema: dict[str, Any]) -> dict[str, Any]:
        self.calls.append({"system": system, "content": content, "schema": schema})
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class Setup:
    def __init__(self, *, bridge: FakeBridge | None = None, model: FakeModel | None = None,
                 busy: bool = False, enabled: bool = True) -> None:
        self.bridge = bridge or FakeBridge()
        self.model = model or FakeModel()
        self.sunk: list[Any] = []
        self.busy = busy
        self.resolver = EventResolver(self.bridge, self.model, self.sunk.append,
                                      is_agent_busy=lambda: self.busy,
                                      poll_seconds=0.01, clock=lambda: NOW)
        self.resolver.set_enabled(enabled)


def content_text(call: dict[str, Any]) -> str:
    return "\n".join(block["text"] for block in call["content"])


async def test_disabled_does_nothing() -> None:
    s = Setup(enabled=False)
    assert s.resolver.enabled is False
    await s.resolver.tick()
    assert s.bridge.status_calls == 0
    assert s.model.calls == [] and s.sunk == []


async def test_busy_agent_skips() -> None:
    s = Setup(busy=True)
    await s.resolver.tick()
    assert s.bridge.status_calls == 0
    assert s.model.calls == []


@pytest.mark.parametrize("code", ["menu", "no_game", "no_input", "suspended", "unsupported"])
async def test_status_not_ok_skips(code: str) -> None:
    s = Setup(bridge=FakeBridge(status=GameStatus(code=code, message_pl="x")))
    await s.resolver.tick()
    assert s.model.calls == [] and s.bridge.chosen == [] and s.sunk == []


async def test_decision_is_chosen_and_emitted() -> None:
    s = Setup()
    await s.resolver.tick()

    assert s.bridge.chosen == [(1, 2)]
    assert len(s.sunk) == 1
    decided = s.sunk[0]
    assert isinstance(decided, EventDecided)
    assert decided.event_title == "Sejm walny"
    assert decided.option_text == "Wzmacniamy króla"
    assert decided.reason_pl == "Bo daje stabilność."
    assert decided.entry.text_pl == "Wydarzenie „Sejm walny”: wybrałem „Wzmacniamy króla”"
    assert decided.entry.who == "auto"
    assert decided.entry.at == NOW
    assert decided.entry.game_date == "1444.11.11"
    assert decided.entry.tool == "tongs_event_choose"


async def test_model_content_has_context_and_definition() -> None:
    s = Setup()
    await s.resolver.tick()

    call = s.model.calls[0]
    text = content_text(call)
    assert DEFINITION in text
    assert "Polska (POL)" in text and "1444.11.11" in text
    assert "Sejm walny" in text and "Szlachta zbiera się na sejm." in text
    assert "2. Wzmacniamy króla [enabled]" in text
    assert "3. Ukryta opcja [disabled]" in text
    assert call["schema"]["required"] == ["option_number", "reason_pl"]
    assert "JSON" in call["system"]


async def test_definition_is_truncated() -> None:
    bridge = FakeBridge()

    async def long_definition(event_id: str) -> str:
        return "x" * 10_000

    bridge.event_definition = long_definition  # type: ignore[method-assign]
    s = Setup(bridge=bridge)
    await s.resolver.tick()
    text = content_text(s.model.calls[0])
    assert "x" * 6000 in text and "x" * 6001 not in text


@pytest.mark.parametrize("answer", [
    {"option_number": 3, "reason_pl": "wyłączona"},
    {"option_number": 7, "reason_pl": "nie istnieje"},
    {"option_number": "2", "reason_pl": "tekst zamiast liczby"},
    {"reason_pl": "brak numeru"},
])
async def test_invalid_option_fails_without_choosing(answer: dict[str, Any]) -> None:
    s = Setup(model=FakeModel(answer))
    await s.resolver.tick()

    assert s.bridge.chosen == []
    assert len(s.sunk) == 1 and isinstance(s.sunk[0], EventDecisionFailed)
    assert s.sunk[0].event_title == "Sejm walny"


async def test_model_error_fails() -> None:
    s = Setup(model=FakeModel(ModelError("Brak połączenia.", "timeout")))
    await s.resolver.tick()

    assert s.bridge.chosen == []
    assert s.sunk == [EventDecisionFailed("Sejm walny", FAILED_PL)]


async def test_failed_choice_emits_failure() -> None:
    bridge = FakeBridge()
    bridge.choose_error = True
    s = Setup(bridge=bridge)
    await s.resolver.tick()

    assert bridge.chosen == [(1, 2)]
    assert s.sunk == [EventDecisionFailed("Sejm walny", FAILED_PL)]


async def test_same_event_not_decided_twice() -> None:
    bridge = FakeBridge()
    bridge.choose_error = True  # wydarzenie zostaje otwarte
    s = Setup(bridge=bridge)
    for _ in range(3):
        await s.resolver.tick()

    assert len(s.model.calls) == 1
    assert bridge.chosen == [(1, 2)]
    assert len(s.sunk) == 1


async def test_model_error_not_retried() -> None:
    s = Setup(model=FakeModel(ModelError("Brak połączenia.")))
    for _ in range(3):
        await s.resolver.tick()
    assert len(s.model.calls) == 1


async def test_topmost_unhandled_event_goes_first() -> None:
    second = make_event(number=2, id="flavor_pol.6", title="Unia z Litwą")
    bridge = FakeBridge(events=[make_event(), second])
    bridge.choose_error = True
    s = Setup(bridge=bridge)

    await s.resolver.tick()
    await s.resolver.tick()

    titles = [content_text(c).split("Wydarzenie: ")[1].split(" (")[0] for c in s.model.calls]
    assert titles == ["Sejm walny", "Unia z Litwą"]
    assert bridge.chosen == [(1, 2), (2, 2)]


async def test_options_not_yet_active_wait() -> None:
    event = make_event(options=[{"number": 1, "text": "OK", "enabled": False}])
    bridge = FakeBridge(events=[event])
    s = Setup(bridge=bridge)
    await s.resolver.tick()
    assert s.model.calls == [] and s.sunk == []

    event["options"][0]["enabled"] = True
    s.model.answer = {"option_number": 1, "reason_pl": "Jedyna opcja."}
    await s.resolver.tick()
    assert bridge.chosen == [(1, 1)]


async def test_event_closed_by_player_meanwhile() -> None:
    bridge = FakeBridge()
    model = FakeModel()
    original = model.decide_json

    async def decide_and_close(**kwargs: Any) -> dict[str, Any]:
        bridge.events = []
        return await original(**kwargs)

    model.decide_json = decide_and_close  # type: ignore[method-assign]
    s = Setup(bridge=bridge, model=model)
    await s.resolver.tick()

    assert bridge.chosen == [] and s.sunk == []


async def test_agent_became_busy_before_click() -> None:
    s = Setup()
    original = s.model.decide_json

    async def decide_then_busy(**kwargs: Any) -> dict[str, Any]:
        s.busy = not s.model.calls  # rozmowa rusza tylko przy pierwszej decyzji
        return await original(**kwargs)

    s.model.decide_json = decide_then_busy  # type: ignore[method-assign]
    await s.resolver.tick()
    assert s.bridge.chosen == [] and s.sunk == []

    s.busy = False
    await s.resolver.tick()
    assert s.bridge.chosen == [(1, 2)]


async def test_run_survives_errors_and_stops_on_cancel() -> None:
    bridge = FakeBridge()
    calls = 0

    async def broken_status() -> GameStatus:
        nonlocal calls
        calls += 1
        raise RuntimeError("boom")

    bridge.status = broken_status  # type: ignore[method-assign]
    s = Setup(bridge=bridge)
    task = asyncio.create_task(s.resolver.run())
    for _ in range(100):
        await asyncio.sleep(0.01)
        if calls >= 2:
            break
    assert calls >= 2 and not task.done()

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_set_enabled_toggles() -> None:
    s = Setup(enabled=False)
    s.resolver.set_enabled(True)
    assert s.resolver.enabled is True
    await s.resolver.tick()
    assert s.bridge.chosen == [(1, 2)]
