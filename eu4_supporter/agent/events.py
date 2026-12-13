"""Automatyczne decyzje w wydarzeniach ("auto-resolve").

Gdy gracz włączy tę opcję, ``EventResolver`` co kilka sekund patrzy na otwarte wydarzenia,
pyta szybki model o wybór opcji i klika ją w grze. Każde wydarzenie jest rozstrzygane
najwyżej raz: przy błędzie zostaje dla gracza.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, Callable

from eu4_supporter.contracts import (
    EventDecided,
    EventDecisionFailed,
    EventSink,
    GameBridge,
    GameStatus,
    JournalEntry,
    SupporterEvent,
    ModelClient,
    ModelError,
)

log = logging.getLogger("supporter.events")

DEFINITION_LIMIT = 6000
DESCRIPTION_LIMIT = 3000
CHOOSE_TOOL = "tongs_event_choose"

FAILED_PL = "Nie udało się wybrać opcji. Zdecyduj sam w grze."
INVALID_CHOICE_PL = "Nie wiem, którą opcję wybrać. Zdecyduj sam w grze."

SYSTEM_PROMPT = (
    "Wybierasz opcję wydarzenia w Europa Universalis IV za gracza na średnim poziomie. "
    "Wolisz opcje, które utrzymują stabilność i legitymację, nie dają dużej agresywnej "
    "ekspansji (AE) i nie wciągają w niechcianą wojnę. Porównaj koszty (złoto, punkty "
    "władzy, prestiż, niepokój) z obecną sytuacją kraju. Definicja wydarzenia z plików gry "
    "pokazuje prawdziwe skutki opcji: opieraj się na niej, a nie tylko na tytule. "
    "Jeśli nie masz pewności, wybierz najbezpieczniejszą opcję. Wybieraj tylko spośród "
    "opcji dostępnych (enabled). Odpowiadasz wyłącznie JSON-em: option_number to numer "
    "opcji z listy, reason_pl to jedno krótkie zdanie po polsku (do 120 znaków), "
    "dlaczego ta opcja, zwrócone do gracza na \"ty\"."
)

DECISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "option_number": {"type": "integer"},
        "reason_pl": {
            "type": "string",
            "description": "jedno krótkie zdanie, dlaczego, max 120 znaków",
        },
    },
    "required": ["option_number", "reason_pl"],
    "additionalProperties": False,
}

EventKey = tuple[str, str | None]


def event_key(event: dict[str, Any], status: GameStatus) -> EventKey:
    """Wydarzenie rozpoznajemy po id (albo tytule) i dacie w grze."""
    name = event.get("id") or event.get("title") or f"#{event.get('number', '?')}"
    return str(name), status.date


def event_title(event: dict[str, Any]) -> str:
    return str(event.get("title") or event.get("id") or "Wydarzenie")


def event_options(event: dict[str, Any]) -> list[dict[str, Any]]:
    options = event.get("options")
    return [o for o in options if isinstance(o, dict)] if isinstance(options, list) else []


def option_number(option: dict[str, Any], position: int) -> int:
    try:
        return int(option.get("number", position))
    except (TypeError, ValueError):
        return position


def numbered_options(event: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    return [(option_number(o, i), o) for i, o in enumerate(event_options(event), start=1)]


def is_enabled(option: dict[str, Any]) -> bool:
    return option.get("enabled", True) is not False


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n[... ucięto {len(text) - limit} znaków]"


class EventResolver:
    """Wybiera opcje w wydarzeniach za gracza, gdy auto-decyzje są włączone."""

    def __init__(
        self,
        bridge: GameBridge,
        model: ModelClient,
        sink: EventSink,
        *,
        is_agent_busy: Callable[[], bool],
        poll_seconds: float = 1.5,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._bridge = bridge
        self._model = model
        self._sink = sink
        self._is_agent_busy = is_agent_busy
        self._poll_seconds = poll_seconds
        self._clock = clock
        self._enabled = False
        self._handled: set[EventKey] = set()

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    async def run(self) -> None:
        """Pętla do anulowania. Żaden błąd poza ``CancelledError`` jej nie kończy."""
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Auto-decyzja: błąd w pętli")
            await asyncio.sleep(self._poll_seconds)

    async def tick(self) -> None:
        """Jeden obrót pętli: rozstrzyga najwyżej jedno wydarzenie."""
        if not self._enabled or self._is_agent_busy():
            return
        status = await self._bridge.status()
        if status.code != "ok":
            return
        event = self._next_event(await self._bridge.open_events(), status)
        if event is None:
            return
        try:
            await self.decide_one(event, status)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Auto-decyzja: nieoczekiwany błąd przy %r", event_title(event))
            self._handled.add(event_key(event, status))
            self._emit(EventDecisionFailed(event_title(event), FAILED_PL))

    def _next_event(self, events: list[dict[str, Any]], status: GameStatus) -> dict[str, Any] | None:
        for event in events:
            if not isinstance(event, dict) or event_key(event, status) in self._handled:
                continue
            # Tuż po otwarciu okna opcje są chwilę nieaktywne; poczekaj do następnego obrotu.
            if not any(is_enabled(o) for o in event_options(event)):
                return None
            return event
        return None

    async def decide_one(self, event: dict[str, Any], status: GameStatus) -> None:
        """Pyta model o opcję i klika ją. Po wyniku (sukces lub błąd) wydarzenie jest
        oznaczone jako obsłużone; przerwanie, bo agent rozmowy ruszył albo gracz wyłączył
        auto-decyzje, zostawia je do następnego obrotu."""
        key = event_key(event, status)
        title = event_title(event)
        options = dict(numbered_options(event))

        try:
            decision = await self._model.decide_json(
                system=SYSTEM_PROMPT,
                content=await self._build_content(event, status),
                schema=DECISION_SCHEMA,
            )
        except ModelError as exc:
            log.warning("Auto-decyzja %r: błąd modelu: %s", title, exc.detail or exc.message_pl)
            self._fail(key, title, FAILED_PL)
            return

        chosen = self._validated_choice(decision, options)
        if chosen is None:
            log.warning("Auto-decyzja %r: niepoprawna odpowiedź modelu: %r", title, decision)
            self._fail(key, title, INVALID_CHOICE_PL)
            return
        number, reason = chosen

        if not self._enabled or self._is_agent_busy():
            log.info("Auto-decyzja %r: przerwana przed kliknięciem", title)
            return

        event_number = await self._current_event_number(key, status)
        if event_number is None:
            log.info("Auto-decyzja %r: wydarzenie już zamknięte", title)
            self._handled.add(key)
            return

        outcome = await self._bridge.choose_event(event_number, number)
        self._handled.add(key)
        if outcome.is_error:
            log.warning("Auto-decyzja %r: wybór się nie udał: %s", title, _outcome_text(outcome))
            self._emit(EventDecisionFailed(title, FAILED_PL))
            return

        option_text = str(options[number].get("text") or f"opcja {number}")
        entry = JournalEntry(
            at=self._clock(),
            who="auto",
            text_pl=f"Wydarzenie „{title}”: wybrałem „{option_text}”",
            game_date=status.date,
            tool=CHOOSE_TOOL,
        )
        self._emit(EventDecided(entry=entry, event_title=title, option_text=option_text,
                                reason_pl=reason))

    async def _build_content(self, event: dict[str, Any], status: GameStatus) -> list[dict[str, Any]]:
        lines = [
            f"Kraj gracza: {status.player_name or '?'} ({status.player_tag or '?'})",
            f"Data w grze: {status.date or '?'}",
            f"Wydarzenie: {event_title(event)} (id: {event.get('id') or '?'})",
            f"Opis: {truncate(str(event.get('description') or ''), DESCRIPTION_LIMIT)}",
            "Opcje:",
        ]
        for number, option in numbered_options(event):
            state = "enabled" if is_enabled(option) else "disabled"
            lines.append(f"  {number}. {option.get('text') or '?'} [{state}]")

        definition = await self._definition(event)
        if definition:
            lines += ["", "Definicja wydarzenia z plików gry:", truncate(definition, DEFINITION_LIMIT)]
        else:
            lines += ["", "Definicja wydarzenia z plików gry: brak."]
        return [{"type": "text", "text": "\n".join(lines)}]

    async def _definition(self, event: dict[str, Any]) -> str | None:
        event_id = event.get("id")
        if not event_id:
            return None
        try:
            return await self._bridge.event_definition(str(event_id))
        except Exception:
            log.exception("Auto-decyzja: brak definicji %r", event_id)
            return None

    @staticmethod
    def _validated_choice(
        decision: Any, options: dict[int, dict[str, Any]]
    ) -> tuple[int, str] | None:
        if not isinstance(decision, dict):
            return None
        number = decision.get("option_number")
        if isinstance(number, bool) or not isinstance(number, int):
            return None
        option = options.get(number)
        if option is None or not is_enabled(option):
            return None
        reason = " ".join(str(decision.get("reason_pl") or "").split())
        return number, reason[:160]

    async def _current_event_number(self, key: EventKey, status: GameStatus) -> int | None:
        """Numer wydarzenia na liście teraz: gracz mógł w międzyczasie coś zamknąć."""
        for position, event in enumerate(await self._bridge.open_events(), start=1):
            if isinstance(event, dict) and event_key(event, status) == key:
                try:
                    return int(event.get("number", position))
                except (TypeError, ValueError):
                    return position
        return None

    def _fail(self, key: EventKey, title: str, message_pl: str) -> None:
        self._handled.add(key)
        self._emit(EventDecisionFailed(title, message_pl))

    def _emit(self, event: SupporterEvent) -> None:
        try:
            self._sink(event)
        except Exception:
            log.exception("Auto-decyzja: odbiorca zdarzeń rzucił wyjątek")


def _outcome_text(outcome: Any) -> str:
    parts = [b.get("text", "") for b in getattr(outcome, "content", []) if isinstance(b, dict)]
    return " ".join(p for p in parts if p)[:500]
