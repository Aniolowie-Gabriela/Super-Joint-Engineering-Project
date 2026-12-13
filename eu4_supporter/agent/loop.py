"""Pętla rozmowy: pytanie gracza -> model -> narzędzia w grze -> odpowiedź."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Callable

import jsonschema

from eu4_supporter.agent.prompts import SYSTEM_PROMPT, game_context_line
from eu4_supporter.community.tools import (
    COMMUNITY_NAMES, PROGRESS_NOTES as COMMUNITY_NOTES, CommunityTools, not_configured as community_not_configured,
)
from eu4_supporter.config import MAX_AGENT_STEPS
from eu4_supporter.contracts import (
    ActionDone, AnswerDelta, EventSink, GameBridge, JournalEntry, ModelClient, ModelError,
    Progress, ToolOutcome, ToolSpec, ToolUse, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)
from eu4_supporter.knowledge.store import KnowledgeBase
from eu4_supporter.knowledge.tools import KNOWLEDGE_NAMES, PROGRESS_NOTES as KNOWLEDGE_NOTES, KnowledgeTools
from eu4_supporter.rag.tools import (
    PROGRESS_NOTES as RAG_NOTES, RAG_NAMES, RagTools, not_configured as rag_not_configured,
)
from eu4_supporter.reddit.tools import PROGRESS_NOTES as REDDIT_NOTES, REDDIT_NAMES, RedditTools, not_configured

log = logging.getLogger("eu4_supporter.agent")

OVERVIEW_TOOL = "game_country_overview"
"""Przegląd kraju: jego wynik daje ``game_conditions`` stan kraju (``RagTools.observe_overview``)."""

SPEED_TOOLS = frozenset({"tongs_pause", "tongs_resume", "tongs_speed"})
"""Gdy model sam steruje czasem gry, Supporter nie wznawia gry po turze."""

READ_NOTES = {
    "game_screenshot": "Patrzę na ekran gry…",
    "game_files_search": "Sprawdzam w plikach gry…",
    "game_file_read": "Sprawdzam w plikach gry…",
    "game_ui_read": "Czytam okno gry…",
    "game_ui_windows": "Sprawdzam, jakie okna są otwarte…",
    "game_tooltip": "Czytam podpowiedź w grze…",
    "game_alerts": "Sprawdzam alerty gry…",
    **KNOWLEDGE_NOTES,
    **COMMUNITY_NOTES,
    **REDDIT_NOTES,
    **RAG_NOTES,
}
"""Linijka postępu przed narzędziem (bez linijki: gracz widzi tylko notatkę modelu)."""
GAME_READ_NOTE = "Sprawdzam w grze…"
"""Dla procedur odczytu gry (``game_*``, typ ``read``) spoza ``READ_NOTES``, np. nowych procedur
ustawiania kraju: lista procedur rośnie w ``game/**``, a gracz i tak ma widzieć, że coś się dzieje."""
MAX_JSON_RETRIES = 2


def read_note(name: str, spec: ToolSpec) -> str | None:
    note = READ_NOTES.get(name)
    if note is None and spec.kind == "read" and name.startswith("game_"):
        return GAME_READ_NOTE
    return note


class Agent:
    """Jedna rozmowa z graczem. Historia rośnie tylko na końcu (wymóg zachowania myślenia
    modelu i cache promptu); przy błędzie wracamy do stanu sprzed tury."""

    def __init__(
        self,
        bridge: GameBridge,
        model: ModelClient,
        sink: EventSink,
        *,
        clock: Callable[[], datetime] = datetime.now,
        max_steps: int = MAX_AGENT_STEPS,
        knowledge: KnowledgeBase | None = None,
        reddit: RedditTools | None = None,
        community: CommunityTools | None = None,
        rag: RagTools | None = None,
    ) -> None:
        self.bridge = bridge
        self.model = model
        self.sink = sink
        self.clock = clock
        self.max_steps = max_steps
        self.knowledge = KnowledgeTools(knowledge, rag=rag) if knowledge is not None else None
        self.reddit = reddit  # None: Reddit nie jest skonfigurowany, model nie widzi narzędzi reddit_*
        self.community = community  # None: brak kluczy Gemini/OpenAI, model nie widzi community_research
        self.rag = rag  # None: brak bazy plików gry, model nie widzi game_facts_search i reszty
        self.messages: list[dict[str, Any]] = []
        self.busy = False

    def reset(self) -> None:
        self.messages = []
        if self.rag is not None:
            self.rag.new_conversation()  # stan kraju z przeglądu dotyczy tylko tej rozmowy
        if self.community is not None:
            self.community.new_conversation()  # id badań (follow_up_of) żyją tylko w jednej rozmowie

    async def ask(self, turn_id: int, question: str) -> None:
        """Obsługuje jedno pytanie. Wszystko, co gracz ma zobaczyć, idzie przez ``sink``."""
        self.busy = True
        start = len(self.messages)
        actions: list[JournalEntry] = []
        paused_by_luna = False
        speed_touched = False
        self.sink(TurnStarted(turn_id, question))
        try:
            specs = self._with_local_tools(await self.bridge.tool_specs())
            by_name = {spec.name: spec for spec in specs}
            tools = [api_tool(spec) for spec in specs]
            status = await self.bridge.status()
            country = status.player_name or status.player_tag
            if status.player_name and status.player_tag and status.player_tag not in status.player_name:
                country = f"{status.player_name} ({status.player_tag})"  # tag dla narzędzi (community_research)
            context = game_context_line(date=status.date, country=country, paused=status.paused)
            self.messages.append({
                "role": "user",
                "content": [{"type": "text", "text": f"{context}\n\n{question}"}],
            })

            answer, sources = "", ()
            for _ in range(self.max_steps):
                turn = await self._model_turn(turn_id, tools)
                self.messages.append({"role": "assistant", "content": turn.content})

                if turn.stop_reason == "pause_turn":
                    continue
                if turn.stop_reason == "refusal":
                    raise ModelError("Supporter nie może pomóc w tej sprawie. Zapytaj inaczej.", "refusal")
                if not turn.tool_uses:
                    answer, sources = turn.text, tuple(turn.sources)
                    break
                if turn.stop_reason == "max_tokens":
                    raise ModelError("Odpowiedź była za długa. Zapytaj o mniejszą rzecz.", "max_tokens z tool_use")

                results = []
                for use in turn.tool_uses:
                    spec = by_name.get(use.name)
                    if spec is not None and spec.kind == "act":
                        if use.name in SPEED_TOOLS:
                            speed_touched = True
                        elif not paused_by_luna and not speed_touched:
                            paused_by_luna = await self.bridge.pause_for_agent()
                    outcome = await self._run_tool(turn_id, use, spec)
                    if spec is not None and spec.kind == "act" and not outcome.is_error:
                        entry = JournalEntry(
                            at=self.clock(), who="supporter", text_pl=outcome.summary or "Zmieniłem coś w grze",
                            game_date=status.date, tool=use.name,
                        )
                        actions.append(entry)
                        self.sink(ActionDone(turn_id, entry))
                    results.append(tool_result(use, outcome))
                self.messages.append({"role": "user", "content": results})
            else:
                answer = "Zatrzymałem się, bo to zadanie wymagało zbyt wielu kroków. Napisz, co dalej."

            self.sink(TurnFinished(turn_id, answer, sources, tuple(actions)))
        except asyncio.CancelledError:
            await self._after_stop(start)
            self.sink(TurnStopped(turn_id, tuple(actions)))
            raise
        except ModelError as exc:
            self._rollback(start, actions)
            self.sink(TurnFailed(turn_id, exc.message_pl, exc.detail))
        except Exception as exc:  # noqa: BLE001 - gracz musi dostać komunikat, a nie zawieszony stan
            log.exception("Nieoczekiwany błąd w turze %s", turn_id)
            self._rollback(start, actions)
            self.sink(TurnFailed(turn_id, "Coś poszło nie tak. Spróbuj jeszcze raz.", repr(exc)))
        finally:
            if paused_by_luna and not speed_touched:
                try:
                    await self.bridge.resume_after_agent()
                except Exception:  # noqa: BLE001
                    log.exception("Nie udało się wznowić gry")
            self.busy = False

    async def _model_turn(self, turn_id: int, tools: list[dict[str, Any]]):
        retries = 0
        while True:
            try:
                return await self.model.stream_turn(
                    system=SYSTEM_PROMPT,
                    messages=self.messages,
                    tools=tools,
                    on_progress=lambda text: self.sink(Progress(turn_id, text)),
                    on_text=lambda text: self.sink(AnswerDelta(turn_id, text)),
                )
            except ValueError:
                # Model wysłał wejście narzędzia, którego nie da się sparsować; ponawiamy turę.
                retries += 1
                if retries > MAX_JSON_RETRIES:
                    raise ModelError("Coś poszło nie tak. Spróbuj jeszcze raz.", "nieczytelne wejście narzędzia")

    def _with_local_tools(self, specs: list[ToolSpec]) -> list[ToolSpec]:
        """Narzędzia gry + lokalne narzędzia wiedzy, rad graczy, Reddita i bazy plików gry (na końcu,
        w stałej kolejności, żeby nie psuć cache)."""
        local = [
            *(self.knowledge.specs() if self.knowledge else []),
            *(self.community.specs() if self.community else []),
            *(self.reddit.specs() if self.reddit else []),
            *(self.rag.specs() if self.rag else []),
        ]
        if not local:
            return list(specs)
        names = {spec.name for spec in local}
        return [spec for spec in specs if spec.name not in names] + local

    async def _run_tool(self, turn_id: int, use: ToolUse, spec: ToolSpec | None) -> ToolOutcome:
        if spec is None:
            if use.name in REDDIT_NAMES:
                return not_configured()
            if use.name in COMMUNITY_NAMES:
                return community_not_configured()
            if use.name in RAG_NAMES:
                return rag_not_configured()
            return ToolOutcome([text_block(f"Unknown tool: {use.name}")], is_error=True)
        problem = schema_problem(use.input, spec.input_schema)
        if problem:
            return ToolOutcome([text_block(f"Invalid input for {use.name}: {problem}")], is_error=True)
        note = read_note(use.name, spec)
        if note:
            self.sink(Progress(turn_id, note))
        try:
            if self.knowledge is not None and use.name in KNOWLEDGE_NAMES:
                # Zapis notatek i liczników to IO na dysku: poza pętlą zdarzeń.
                return await asyncio.to_thread(self.knowledge.call, use.name, use.input)
            if self.community is not None and use.name in COMMUNITY_NAMES:
                # Natywnie async (sieć); pamięć, notatki i liczniki idą przez to_thread w serwisie.
                # „Sprawdzam w pamięci…” poszło wyżej; „Pytam społeczność…” dopiero przed płatnym zapytaniem.
                return await self.community.call(use.name, use.input, turn_id=turn_id,
                                                 progress=lambda text: self.sink(Progress(turn_id, text)))
            if self.reddit is not None and use.name in REDDIT_NAMES:
                return await self.reddit.call(use.name, use.input)
            if self.rag is not None and use.name in RAG_NAMES:
                # SQLite i wyszukiwanie hybrydowe (~0,5 s): poza pętlą zdarzeń.
                return await asyncio.to_thread(self.rag.call, use.name, use.input)
            outcome = await self.bridge.call(use.name, use.input)
            if self.rag is not None and not outcome.is_error:
                if use.name == OVERVIEW_TOOL:
                    self.rag.observe_overview(outcome)  # game_conditions dostanie stan kraju bez przepisywania
                elif spec.kind != "read":
                    self.rag.forget_overview()  # coś zmieniło się w grze: stary odczyt już nie obowiązuje
            return outcome
        except Exception as exc:  # noqa: BLE001 - most nie powinien rzucać, ale model musi dostać wynik
            log.exception("Narzędzie %s rzuciło wyjątek", use.name)
            return ToolOutcome([text_block(f"Tool failed: {exc}")], is_error=True)

    async def _after_stop(self, start: int) -> None:
        """Gracz zatrzymał Supportera: oddajemy mysz i zamykamy historię tak, żeby była poprawna."""
        try:
            await asyncio.shield(self.bridge.stop_input())
        except Exception:  # noqa: BLE001
            log.exception("stop_input nie powiódł się")
        pending = pending_tool_uses(self.messages)
        if pending:
            self.messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "is_error": True,
                 "content": [text_block("Gracz zatrzymał Supportera przed wykonaniem tego kroku.")]}
                for tool_id in pending
            ]})
        if self.messages and self.messages[-1]["role"] == "user":
            self.messages.append({"role": "assistant", "content": [
                text_block("(Gracz zatrzymał mnie w trakcie. Część zmian w grze mogła już zostać wykonana.)"),
            ]})
        if len(self.messages) == start:
            return

    def _rollback(self, start: int, actions: list[JournalEntry]) -> None:
        """Błąd modelu: usuwamy niedokończoną turę. Jeśli Supporter zdążył coś zmienić w grze,
        zostawiamy po tym ślad, żeby następna odpowiedź o tym wiedziała."""
        del self.messages[start:]
        if actions:
            done = "; ".join(entry.text_pl for entry in actions)
            self.messages.append({"role": "user", "content": [text_block(
                f"[Poprzednia prośba przerwana błędem. Zdążyłem już: {done}.]")]})
            self.messages.append({"role": "assistant", "content": [text_block("Rozumiem.")]})


def api_tool(spec: ToolSpec) -> dict[str, Any]:
    return {
        "name": spec.name,
        "description": spec.description,
        "input_schema": spec.input_schema,
        "eager_input_streaming": True,
    }


def text_block(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def tool_result(use: ToolUse, outcome: ToolOutcome) -> dict[str, Any]:
    block: dict[str, Any] = {
        "type": "tool_result",
        "tool_use_id": use.id,
        "content": outcome.content or [text_block("(no output)")],
    }
    if outcome.is_error:
        block["is_error"] = True
    return block


def schema_problem(value: Any, schema: dict[str, Any]) -> str | None:
    """Wejście z eager streaming nie jest sprawdzane przez API: sprawdzamy sami."""
    if not isinstance(value, dict):
        return "input must be a JSON object"
    try:
        jsonschema.validate(value, schema)
    except jsonschema.ValidationError as exc:
        return exc.message
    except jsonschema.SchemaError:
        log.warning("Zły schemat narzędzia: %s", json.dumps(schema)[:300])
    return None


def pending_tool_uses(messages: list[dict[str, Any]]) -> list[str]:
    """Id wywołań narzędzi z ostatniej odpowiedzi modelu, które nie dostały wyniku."""
    if not messages or messages[-1]["role"] != "assistant":
        return []
    ids = []
    for block in messages[-1]["content"]:
        kind = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
        if kind == "tool_use":
            ids.append(block["id"] if isinstance(block, dict) else block.id)
    return ids
