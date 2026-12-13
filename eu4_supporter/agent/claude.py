"""Klient Claude: strumieniowa pętla rozmowy (Sonnet) i szybkie decyzje JSON (Haiku)."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

import anthropic

from eu4_supporter.config import COMMUNITY_DOMAINS, FAST_MODEL, MAIN_MODEL
from eu4_supporter.contracts import ModelError, ModelTurn, Source, ToolUse

log = logging.getLogger("supporter.claude")

BETAS = [
    "server-side-fallback-2026-07-01",   # fallbacks="default": odmowa modelu -> inny model w tym samym wywołaniu
    "thinking-display-updates-2026-08-18",  # krótkie notatki modelu między narzędziami
    "compact-2026-01-12",                 # kompakcja po stronie serwera przy długiej rozmowie
]

COMPACTION_TRIGGER = 150_000
"""Od ilu tokenów wejścia serwer streszcza starszą część rozmowy (minimum API: 50 000)."""

CONTEXT_MANAGEMENT: dict[str, Any] = {
    "edits": [{"type": "compact_20260112", "trigger": {"type": "input_tokens", "value": COMPACTION_TRIGGER}}],
}
"""Kompakcja progowa (beta ``compact-2026-01-12``). API zwraca blok ``compaction`` na początku
odpowiedzi; pętla dopisuje całe ``content`` do historii bez zmian, więc blok wraca w kolejnych
zapytaniach. Historii nie przycinamy po stronie klienta: serwer sam pomija to, co przed blokiem."""

COMMUNITY_TOOLS: list[dict[str, Any]] = [
    {
        "type": "web_search_20260318",
        "name": "web_search",
        "max_uses": 5,
        "allowed_domains": list(COMMUNITY_DOMAINS),
    },
    {
        "type": "web_fetch_20260318",
        "name": "web_fetch",
        "max_uses": 4,
        "allowed_domains": list(COMMUNITY_DOMAINS),
    },
]

SEARCH_NOTE = "Szukam na wiki i forum…"
FETCH_NOTE = "Czytam stronę…"
COMPACTION_NOTE = "Porządkuję pamięć długiej rozmowy…"


def player_message(exc: Exception) -> str:
    """Jedna linijka dla gracza: co się stało i co zrobić."""
    if isinstance(exc, anthropic.AuthenticationError):
        return "Klucz Claude nie działa. Wklej nowy klucz."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "Ten klucz nie ma dostępu do Claude. Sprawdź konto w konsoli Anthropic."
    if isinstance(exc, anthropic.NotFoundError):
        return "Model Claude jest niedostępny dla tego klucza."
    if isinstance(exc, anthropic.RateLimitError):
        return "Za dużo pytań naraz. Spróbuj za minutę."
    if isinstance(exc, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
        return "Brak połączenia z internetem. Spróbuj za chwilę."
    if isinstance(exc, (anthropic.InternalServerError, anthropic.OverloadedError)):
        return "Claude jest teraz przeciążony. Spróbuj za chwilę."
    if isinstance(exc, anthropic.BadRequestError):
        return "Coś poszło nie tak w rozmowie. Zacznij nową rozmowę."
    return "Coś poszło nie tak. Spróbuj jeszcze raz."


class ClaudeClient:
    """Implementacja ``ModelClient``."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        main_model: str = MAIN_MODEL,
        fast_model: str = FAST_MODEL,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        # Bez klucza SDK sam szuka ANTHROPIC_API_KEY / profilu `ant auth login`.
        self._client = client or (
            anthropic.AsyncAnthropic(api_key=api_key) if api_key else anthropic.AsyncAnthropic()
        )
        self.main_model = main_model
        self.fast_model = fast_model

    async def close(self) -> None:
        await self._client.close()

    async def stream_turn(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_progress: Callable[[str], None],
        on_text: Callable[[str], None],
    ) -> ModelTurn:
        try:
            async with self._client.beta.messages.stream(
                model=self.main_model,
                max_tokens=64000,
                system=[{"type": "text", "text": system}],
                messages=messages,
                tools=[*tools, *COMMUNITY_TOOLS],
                betas=BETAS,
                fallbacks="default",
                thinking={"type": "adaptive", "display": "updates"},
                output_config={"effort": "medium"},
                cache_control={"type": "ephemeral"},
                context_management=CONTEXT_MANAGEMENT,
            ) as stream:
                async for event in stream:
                    self._forward(event, on_progress, on_text)
                message = await stream.get_final_message()
        except ValueError:
            # Wejście narzędzia, którego SDK nie umiało sparsować (eager streaming): pętla ponowi turę.
            raise
        except anthropic.APIError as exc:
            log.warning("Błąd API (%s): %s", type(exc).__name__, exc)
            raise ModelError(player_message(exc), f"{type(exc).__name__}: {exc}") from exc

        log.info(
            "tura: stop=%s model=%s usage=%s", message.stop_reason, message.model,
            getattr(message, "usage", None),
        )
        if any(getattr(block, "type", "") == "compaction" for block in message.content):
            log.info("serwer skompaktował rozmowę (blok compaction w odpowiedzi)")
        return to_model_turn(message)

    @staticmethod
    def _forward(event: Any, on_progress: Callable[[str], None], on_text: Callable[[str], None]) -> None:
        kind = getattr(event, "type", "")
        if kind == "content_block_delta" and getattr(event.delta, "type", "") == "text_delta":
            on_text(event.delta.text)
        elif kind == "content_block_start":
            block = event.content_block
            if getattr(block, "type", "") == "server_tool_use":
                on_progress(FETCH_NOTE if block.name == "web_fetch" else SEARCH_NOTE)
            elif getattr(block, "type", "") == "compaction":
                on_progress(COMPACTION_NOTE)
        elif kind == "content_block_stop":
            block = getattr(event, "content_block", None)
            if getattr(block, "type", "") == "thinking":
                note = (getattr(block, "thinking", "") or "").strip()
                if note:
                    on_progress(first_line(note))

    async def decide_json(
        self, *, system: str, content: list[dict[str, Any]], schema: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            message = await self._client.messages.create(
                model=self.fast_model,
                max_tokens=4000,
                system=system,
                messages=[{"role": "user", "content": content}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.APIError as exc:
            log.warning("Błąd API przy decyzji (%s): %s", type(exc).__name__, exc)
            raise ModelError(player_message(exc), f"{type(exc).__name__}: {exc}") from exc
        if message.stop_reason == "refusal":
            raise ModelError("Supporter nie podjął tej decyzji. Zdecyduj sam.", "refusal")
        text = next((b.text for b in message.content if getattr(b, "type", "") == "text"), "")
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise ModelError("Supporter nie podjął tej decyzji. Zdecyduj sam.", f"zły JSON: {text[:200]}") from exc
        if not isinstance(value, dict):
            raise ModelError("Supporter nie podjął tej decyzji. Zdecyduj sam.", f"nie obiekt: {text[:200]}")
        return value


def first_line(text: str, limit: int = 140) -> str:
    line = text.strip().splitlines()[0].strip() if text.strip() else ""
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def to_model_turn(message: Any) -> ModelTurn:
    tool_uses: list[ToolUse] = []
    texts: list[str] = []
    cited: dict[str, Source] = {}
    found: dict[str, Source] = {}
    for block in message.content:
        kind = getattr(block, "type", "")
        if kind == "tool_use":
            raw = block.input if isinstance(block.input, dict) else {}
            tool_uses.append(ToolUse(id=block.id, name=block.name, input=dict(raw)))
        elif kind == "text":
            texts.append(block.text)
            for citation in getattr(block, "citations", None) or []:
                url = getattr(citation, "url", None)
                if url:
                    cited.setdefault(url, Source(getattr(citation, "title", None) or url, url))
        elif kind == "web_search_tool_result":
            results = getattr(block, "content", None)
            if isinstance(results, list):  # lista = wyniki; obiekt = błąd wyszukiwania
                for item in results:
                    url = getattr(item, "url", None)
                    if url:
                        found.setdefault(url, Source(getattr(item, "title", None) or url, url))
    # Pokazujemy źródła, na które odpowiedź się powołuje; bez cytatów - kilka pierwszych wyników.
    sources = list(cited.values()) or list(found.values())[:MAX_UNCITED_SOURCES]
    return ModelTurn(
        content=list(message.content),
        stop_reason=message.stop_reason,
        tool_uses=tool_uses,
        text="".join(texts).strip(),
        sources=sources,
    )


MAX_UNCITED_SOURCES = 4
