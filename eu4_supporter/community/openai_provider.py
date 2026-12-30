"""OpenAI Responses API z narzędziem ``web_search`` przez REST, bez SDK (domyślny dostawca).

Filtr ``filters.allowed_domains`` ogranicza wyszukiwanie do r/eu4, wiki i forum Paradoxu
(pomiar 2026-12-10: same prawdziwe permalinki r/eu4), ``max_tool_calls`` ogranicza liczbę wywołań
narzędzi (płatnych za wyszukiwanie). Źródła to adnotacje ``url_citation``; gdy ich brak, bierzemy
listę przejrzanych stron z ``web_search_call.action.sources``.

Dopytania: ``store: true`` (OpenAI przechowuje odpowiedź), bo tylko zapisaną odpowiedź można
kontynuować przez ``previous_response_id``. Dopytanie w wątku też ma ``tool_choice: required``: wyniki
poprzedniego wyszukiwania są w kontekście, ale model musi poszukać pod nowe pytanie (przy
``auto`` szukał w 1 z 4 dopytań, a odpowiedzi bez szukania były błędne). Gdy OpenAI nie zna już tej odpowiedzi, dopytanie idzie bez wątku, z poprzednią
rozmową jako tekstem (i z nakazem szukania).
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any

import httpx2 as httpx

from eu4_supporter.community.base import (
    PREFERRED_DOMAINS, CommunityError, ResearchResult, Source, clean_summary, is_empty_answer, scrub,
    is_trusted, select_sources, split_note, split_patch, thread_key,
)
from eu4_supporter.community.pricing import estimate_cost_usd
from eu4_supporter.community.prompt import build_follow_up_prompt, build_prompt

log = logging.getLogger("eu4_supporter.community.openai")

API_URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-6-luna"
"""Najtańszy model z web_search (0,10 / 0,50 USD za 1M tokenów), rozumujący."""
MODEL_ENV = "SUPPORTER_OPENAI_MODEL"
TIMEOUT = 25.0
CONNECT_TIMEOUT = 5.0
MAX_TOOL_CALLS = 3
MAX_OUTPUT_TOKENS = 4000
"""Z rozumowaniem: za mały limit kończy się odpowiedzią ``incomplete`` bez tekstu."""
REASONING_EFFORT = "low"
SETUP_HINT = "python -m eu4_supporter.community setup openai"

MESSAGES = {
    "no_key": f"Brak klucza OpenAI. Dodaj go poleceniem: {SETUP_HINT}",
    "bad_key": f"OpenAI odrzuciło klucz. Wpisz go ponownie: {SETUP_HINT}",
    "quota": "Brak środków albo wyczerpany limit na koncie OpenAI. Sprawdź Billing na platform.openai.com.",
    "rate_limit": "OpenAI chwilowo ogranicza zapytania. Spróbuj za minutę.",
    "network": "Brak połączenia z OpenAI. Spróbuj za chwilę.",
    "timeout": "OpenAI nie odpowiedziało na czas. Spróbuj za chwilę.",
    "empty": "OpenAI nie znalazło rad graczy na ten temat.",
    "bad_response": "OpenAI zwróciło nieczytelną odpowiedź.",
}


def _error(kind: str, *, status: int | None = None, detail: str = "", message: str | None = None) -> CommunityError:
    return CommunityError(kind, message or MESSAGES[kind], provider="openai", status=status, detail=detail)  # type: ignore[arg-type]


def map_error(response: httpx.Response, key: str | None = None) -> CommunityError:
    status = response.status_code
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    error = payload.get("error") if isinstance(payload, dict) else None
    code = str((error or {}).get("code") or (error or {}).get("type") or "") if isinstance(error, dict) else ""
    detail = scrub(f"{code} {(error or {}).get('message', '') if isinstance(error, dict) else ''}", key)
    if status == 401 or code == "invalid_api_key":
        return _error("bad_key", status=status, detail=detail)
    if status == 403:
        return _error("bad_key", status=status, detail=detail,
                      message=f"Klucz OpenAI nie ma dostępu do tego modelu albo kraju. Sprawdź go: {SETUP_HINT}")
    if status == 429:
        return _error("quota" if code in ("insufficient_quota", "billing_hard_limit_reached") else "rate_limit",
                      status=status, detail=detail)
    if status >= 500:
        return _error("api", status=status, detail=detail,
                      message=f"OpenAI ma chwilowe kłopoty (HTTP {status}). Spróbuj za chwilę.")
    return _error("api", status=status, detail=detail, message=f"OpenAI zwróciło błąd (HTTP {status}).")


def parse_response(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or not isinstance(payload.get("output"), list):
        raise _error("api", message=MESSAGES["bad_response"])
    texts: list[str] = []
    cited: list[Source] = []
    spans: dict[tuple[int, int, int], set[str]] = {}
    consulted: list[Source] = []
    queries: list[str] = []
    searches = 0
    for item in payload["output"]:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "web_search_call":
            action = item.get("action") or {}
            if action.get("type") == "search":
                searches += 1
                found = action.get("queries") or ([action["query"]] if action.get("query") else [])
                queries.extend(str(q) for q in found if str(q).strip())
            for src in action.get("sources") or []:
                if isinstance(src, dict) and str(src.get("url") or "").startswith(("http://", "https://")):
                    consulted.append(Source(url=str(src["url"]), title=str(src.get("title") or "")))
        elif item.get("type") == "message":
            for block_no, block in enumerate(item.get("content") or []):
                if not isinstance(block, dict) or block.get("type") != "output_text":
                    continue
                texts.append(str(block.get("text") or ""))
                for note in block.get("annotations") or []:
                    if not isinstance(note, dict) or note.get("type") != "url_citation":
                        continue
                    url = str(note.get("url") or "")
                    if not url.startswith(("http://", "https://")):
                        continue
                    cited.append(Source(url=url, title=str(note.get("title") or "")))
                    span = (len(texts), int(note.get("start_index") or 0), int(note.get("end_index") or 0))
                    if is_trusted(Source(url=url, title="")):  # YouTube, fandom itp. nie potwierdzają rady
                        spans.setdefault(span, set()).add(thread_key(url))
    usage_raw = payload.get("usage") or {}
    details = usage_raw.get("output_tokens_details") or {}
    usage = {
        "input_tokens": int(usage_raw.get("input_tokens") or 0),
        "output_tokens": int(usage_raw.get("output_tokens") or 0),
        "reasoning_tokens": int(details.get("reasoning_tokens") or 0),
        "total_tokens": int(usage_raw.get("total_tokens") or 0),
        "searches": searches,
    }
    return {
        "text": "\n".join(t for t in texts if t.strip()),
        "cited": cited, "consulted": consulted, "queries": list(dict.fromkeys(queries)),
        "corroborated": any(len(keys) >= 2 for keys in spans.values()),
        "usage": usage, "status": payload.get("status"),
        "response_id": str(payload["id"]) if isinstance(payload.get("id"), str) and payload["id"] else None,
        "incomplete": (payload.get("incomplete_details") or {}).get("reason"),
    }


class OpenAIProvider:
    name = "openai"

    def __init__(
        self,
        api_key: str | None,
        *,
        model: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT,
        allowed_domains: tuple[str, ...] = PREFERRED_DOMAINS,
    ) -> None:
        self._key = (api_key or "").strip() or None
        self.model = model or os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL
        self._transport = transport
        self._timeout = timeout
        self._domains = allowed_domains

    def __repr__(self) -> str:
        return f"OpenAIProvider(model={self.model!r}, key={'set' if self._key else 'missing'})"

    @property
    def has_key(self) -> bool:
        return self._key is not None

    def request_body(self, prompt: str, *, previous_response_id: str | None = None) -> dict[str, Any]:
        """Zawsze ``tool_choice: required``, także przy dopytaniu w wątku (``previous_response_id``):
        na żywo dopytania bez wyszukiwania były niepełne albo błędne (1/4 szukało przy ``auto``),
        więc płacimy ~0,01 $ więcej za dopytanie, ale dostajemy źródła. ``store: true`` zawsze, bo bez zapisanej odpowiedzi
        nie ma dopytań (``previous_response_id`` wymaga zapisanej poprzedniej odpowiedzi)."""
        tool: dict[str, Any] = {"type": "web_search", "search_context_size": "medium"}
        if self._domains:
            tool["filters"] = {"allowed_domains": list(self._domains)}
        body: dict[str, Any] = {
            "model": self.model,
            "input": prompt,
            "tools": [tool],
            "tool_choice": "required",
            "max_tool_calls": MAX_TOOL_CALLS,
            "include": ["web_search_call.action.sources"],
            "reasoning": {"effort": REASONING_EFFORT},
            "max_output_tokens": MAX_OUTPUT_TOKENS,
            "store": True,
        }
        if previous_response_id:
            body["previous_response_id"] = previous_response_id
        return body

    async def research(
        self, question: str, *, country_tag: str | None = None, country_name: str | None = None,
        max_sources: int = 6, situation: str = "",
    ) -> ResearchResult:
        if not self._key:
            raise _error("no_key")
        prompt = build_prompt(question, country_tag=country_tag, country_name=country_name, situation=situation)
        return await self._ask(self.request_body(prompt), max_sources)

    async def follow_up(
        self, question: str, *, previous_response_id: str | None, context: str,
        country_tag: str | None = None, country_name: str | None = None, max_sources: int = 6, situation: str = "",
    ) -> ResearchResult:
        """Dopytanie: w wątku OpenAI (``previous_response_id``), a gdy go nie ma albo OpenAI już
        nie zna tej odpowiedzi, z poprzednią rozmową jako tekstem (``context``)."""
        if not self._key:
            raise _error("no_key")
        if previous_response_id:
            prompt = build_follow_up_prompt(question, context=None, country_tag=country_tag,
                                            country_name=country_name, situation=situation)
            body = self.request_body(prompt, previous_response_id=previous_response_id)
            try:
                result = await self._ask(body, max_sources)
            except CommunityError as exc:
                if not is_lost_thread(exc):
                    raise
                log.info("OpenAI nie zna już poprzedniej odpowiedzi; dopytuję bez wątku")
            else:
                result.usage["thread"] = "native"
                return result
        prompt = build_follow_up_prompt(question, context=context, country_tag=country_tag,
                                        country_name=country_name, situation=situation)
        result = await self._ask(self.request_body(prompt), max_sources)
        result.usage["thread"] = "emulated"
        return result

    async def _ask(self, body: dict[str, Any], max_sources: int) -> ResearchResult:
        started = time.monotonic()
        timeout = httpx.Timeout(self._timeout, connect=min(CONNECT_TIMEOUT, self._timeout))
        async with httpx.AsyncClient(transport=self._transport, timeout=timeout, follow_redirects=False) as client:
            try:
                response = await client.post(
                    API_URL, json=body,
                    headers={"Authorization": f"Bearer {self._key}", "Content-Type": "application/json"},
                )
            except httpx.TimeoutException as exc:
                raise _error("network", detail=type(exc).__name__, message=MESSAGES["timeout"]) from exc
            except httpx.HTTPError as exc:
                raise _error("network", detail=type(exc).__name__) from exc
        log.info("OpenAI %s: HTTP %s w %.1f s", self.model, response.status_code, time.monotonic() - started)
        if response.status_code != 200:
            error = map_error(response, self._key)
            log.warning("OpenAI błąd %s: %s", error.kind, error.detail)
            raise error
        try:
            payload = response.json()
        except ValueError as exc:
            raise _error("api", detail="json", message=MESSAGES["bad_response"]) from exc
        try:
            parsed = parse_response(payload)
        except (AttributeError, TypeError, ValueError) as exc:  # pole o innym typie niż w dokumentacji
            raise _error("api", detail=f"shape: {type(exc).__name__}", message=MESSAGES["bad_response"]) from exc
        whole, patch = split_patch(clean_summary(parsed["text"]))
        summary, note = split_note(whole)
        usage = dict(parsed["usage"])
        usage["searches_exact"] = True  # opłata za wywołanie web_search, nie za zapytanie w ``queries``
        usage["elapsed_s"] = round(time.monotonic() - started, 2)
        usage["estimated_usd"] = estimate_cost_usd(self.name, self.model, usage)
        if is_empty_answer(summary):
            # „BRAK” po wyszukiwaniach też jest opłacony: zużycie idzie z błędem do liczników
            error = _error("empty", detail=f"status={parsed['status']} incomplete={parsed['incomplete']}")
            error.usage = usage
            error.conclusive = bool(summary.strip()) and parsed["incomplete"] is None and usage.get("searches", 0) > 0
            raise error
        sources = select_sources(parsed["cited"] or parsed["consulted"], max_sources)
        return ResearchResult(
            summary_pl=summary, sources=sources, provider=self.name, model=self.model,
            queries=parsed["queries"], patch_note=patch, note=note, usage=usage, corroborated=parsed["corroborated"],
            response_id=parsed["response_id"],
        )


def is_lost_thread(error: CommunityError) -> bool:
    """OpenAI nie zna już poprzedniej odpowiedzi (wygasła albo usunięta): ``previous_response_not_found``."""
    detail = error.detail.lower()
    return error.status in (400, 404) and ("previous_response" in detail or "previous response" in detail)
