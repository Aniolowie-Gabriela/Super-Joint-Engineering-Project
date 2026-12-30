"""Gemini z wyszukiwarką Google (grounding) przez REST ``generateContent``, bez SDK.

Dlaczego ``generateContent``, a nie nowsze Interactions API: dokumentacja nazywa je „legacy”, ale
„fully supported”, a kształt odpowiedzi jest opisany dokładnie (``groundingChunks``,
``groundingSupports``). W Interactions API nie jest pewne, czy nagłówek ``Api-Revision`` jest
wymagany ani pod jakim kluczem leżą kroki odpowiedzi (stan na 2026-12-10).

Źródła z ``groundingChunks[].web.uri`` to adresy pośrednie Google
(``vertexaisearch.cloud.google.com/grounding-api-redirect/...``), a ``web.title`` to sama domena.
Prawdziwy adres (np. wątek r/eu4) bierzemy z nagłówka ``Location`` po GET bez podążania za
przekierowaniem (ciała nie czytamy). Tego dokumentacja nie opisuje; gdy się nie uda, zostaje
adres pośredni z tytułem-domeną i ``redirect=True``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx2 as httpx

from eu4_supporter.community.base import (
    ATTEMPT_DEADLINE, CommunityError, ResearchResult, Source, clean_summary, is_empty_answer, scrub,
    is_trusted, select_sources, split_note, split_patch, thread_key,
)
from eu4_supporter.community.pricing import estimate_cost_usd
from eu4_supporter.community.prompt import build_follow_up_parts, build_parts

log = logging.getLogger("eu4_supporter.community.gemini")

API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
"""Stabilny i tani (0,30 / 2,50 USD za 1M tokenów). Mocniejszy: gemini-4-hydrogen (1,50 / 7,50).
Zmiana bez kodu: zmienna SUPPORTER_GEMINI_MODEL."""
MODEL_ENV = "SUPPORTER_GEMINI_MODEL"
REDIRECT_HOSTS = ("vertexaisearch.cloud.google.com",)
TIMEOUT = 25.0
CONNECT_TIMEOUT = 5.0
RESOLVE_TIMEOUT = 4.0
RESOLVE_BUDGET = 8.0
RESOLVE_CONCURRENCY = 3
RESOLVE_EXTRA = 4
"""Ile adresów pośrednich rozwijamy ponad ``max_sources`` (zapas na duplikaty)."""
RESOLVE_MARGIN = 1.0
"""Zapas sekund przed terminem badacza (zwrócenie wyniku, zamknięcie połączeń)."""
MIN_RESOLVE_BUDGET = 0.2
MAX_HOPS = 3
MAX_OUTPUT_TOKENS = 2048
SETUP_HINT = "python -m eu4_supporter.community setup gemini"

MESSAGES = {
    "no_key": f"Brak klucza Gemini. Dodaj go poleceniem: {SETUP_HINT}",
    "bad_key": f"Google odrzucił klucz Gemini. Wpisz go ponownie: {SETUP_HINT}",
    "quota": ("Wyczerpany limit Gemini albo wyszukiwanie Google wymaga płatnego planu. "
              "Sprawdź rozliczenia (Billing) w Google AI Studio."),
    "rate_limit": "Gemini chwilowo ogranicza zapytania. Spróbuj za minutę.",
    "network": "Brak połączenia z Gemini. Spróbuj za chwilę.",
    "timeout": "Gemini nie odpowiedział na czas. Spróbuj za chwilę.",
    "empty": "Gemini nie znalazł rad graczy na ten temat.",
    "blocked": "Gemini odmówił odpowiedzi na to pytanie.",
    "bad_response": "Gemini zwrócił nieczytelną odpowiedź.",
}


def is_redirect(url: str) -> bool:
    parsed = urlparse(url)
    return (parsed.hostname or "").lower() in REDIRECT_HOSTS


def _error(kind: str, *, status: int | None = None, detail: str = "", message: str | None = None) -> CommunityError:
    return CommunityError(kind, message or MESSAGES[kind], provider="gemini", status=status, detail=detail)  # type: ignore[arg-type]


def map_error(response: httpx.Response, key: str | None = None) -> CommunityError:
    """Kod HTTP + treść błędu Google -> ``CommunityError`` z polską linijką."""
    status = response.status_code
    try:
        text = response.text
    except Exception:  # noqa: BLE001 - nieczytelne ciało nie może zasłonić kodu
        text = ""
    upper, lower = text.upper(), text.lower()
    detail = scrub(text, key)
    if "API_KEY_INVALID" in upper or "api key not valid" in lower or "api key expired" in lower or status == 401:
        return _error("bad_key", status=status, detail=detail)
    if status in (400, 403, 429) and "billing" in lower:
        return _error("quota", status=status, detail=detail)
    if status in (400, 403) and _grounding_unavailable(lower):
        # darmowy plan: wyszukiwanie Google niedostępne dla Gemini 3+; zapasowy dostawca ma szansę
        return _error("quota", status=status, detail=detail)
    if status == 403:
        return _error("bad_key", status=status, detail=detail,
                      message=f"Klucz Gemini nie ma dostępu do tego modelu. Sprawdź go: {SETUP_HINT}")
    if status == 429 or "RESOURCE_EXHAUSTED" in upper:
        per_day = "perday" in lower.replace("_", "").replace("-", "") or "limit: 0" in lower
        return _error("quota" if per_day else "rate_limit", status=status, detail=detail)
    if status >= 500:
        return _error("api", status=status, detail=detail,
                      message=f"Gemini ma chwilowe kłopoty (HTTP {status}). Spróbuj za chwilę.")
    return _error("api", status=status, detail=detail, message=f"Gemini zwrócił błąd (HTTP {status}).")


def _grounding_unavailable(lower: str) -> bool:
    """Heurystyka (treść błędu Google nie jest opisana): „search/grounding … not supported/available”."""
    about_search = any(w in lower for w in ("grounding", "google_search", "google search", "search tool"))
    refused = any(w in lower for w in ("not supported", "unsupported", "not available", "not enabled",
                                       "not allowed", "free tier"))
    return about_search and refused


# --------------------------------------------------------------------------- odpowiedź

def parse_response(payload: Any) -> dict[str, Any]:
    """Tekst, kandydaci na źródła, wsparcia fragmentów, zapytania, widżet i zużycie."""
    if not isinstance(payload, dict):
        raise _error("api", message=MESSAGES["bad_response"])
    candidates = payload.get("candidates") or []
    if not candidates:
        reason = (payload.get("promptFeedback") or {}).get("blockReason")
        if reason:
            raise _error("empty", detail=f"blockReason={reason}", message=MESSAGES["blocked"])
        raise _error("empty", detail="no candidates")
    candidate = candidates[0] if isinstance(candidates[0], dict) else {}
    parts = ((candidate.get("content") or {}).get("parts")) or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
    meta = candidate.get("groundingMetadata") or {}
    chunks: list[Source | None] = []
    for chunk in meta.get("groundingChunks") or []:
        web = chunk.get("web") if isinstance(chunk, dict) else None
        uri = str((web or {}).get("uri") or "").strip()
        if uri.startswith(("http://", "https://")):
            chunks.append(Source(url=uri, title=str(web.get("title") or "").strip(), redirect=is_redirect(uri)))
        else:
            chunks.append(None)  # indeksy wsparć muszą zostać zgodne z kolejnością
    supports: list[list[int]] = []
    for support in meta.get("groundingSupports") or []:
        indices = support.get("groundingChunkIndices") if isinstance(support, dict) else None
        if isinstance(indices, list):
            supports.append([i for i in indices if isinstance(i, int) and 0 <= i < len(chunks)])
    queries = [str(q) for q in meta.get("webSearchQueries") or [] if str(q).strip()]
    entry = (meta.get("searchEntryPoint") or {}).get("renderedContent")
    usage_raw = payload.get("usageMetadata") or {}
    usage = {
        "input_tokens": int(usage_raw.get("promptTokenCount") or 0) + int(usage_raw.get("toolUsePromptTokenCount") or 0),
        "output_tokens": int(usage_raw.get("candidatesTokenCount") or 0) + int(usage_raw.get("thoughtsTokenCount") or 0),
        "total_tokens": int(usage_raw.get("totalTokenCount") or 0),
        "searches": len(queries),
        "searches_note": "z webSearchQueries; Google może nie pokazać wszystkich zapytań",
    }
    return {
        "text": text, "chunks": chunks, "supports": supports, "queries": queries,
        "search_entry_html": entry if isinstance(entry, str) and entry.strip() else None,
        "usage": usage, "finish_reason": candidate.get("finishReason"),
    }


async def resolve_redirect(client: httpx.AsyncClient, url: str, *, timeout: float = RESOLVE_TIMEOUT) -> str | None:
    """Prawdziwy adres z ``Location`` (bez czytania ciała), najwyżej ``MAX_HOPS`` skoków."""
    current = url
    for _ in range(MAX_HOPS):
        try:
            async with client.stream("GET", current, timeout=timeout, follow_redirects=False) as response:
                status, location = response.status_code, response.headers.get("location")
        except httpx.HTTPError as exc:
            log.info("Nie rozwinąłem adresu Google: %s", type(exc).__name__)
            return None
        if status not in (301, 302, 303, 307, 308) or not location:
            return None
        target = urljoin(current, location)
        if not target.startswith(("http://", "https://")):
            return None
        if not is_redirect(target):
            return target
        current = target
    return None


class GeminiProvider:
    name = "gemini"

    def __init__(
        self,
        api_key: str | None,
        *,
        model: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = TIMEOUT,
        resolve_timeout: float = RESOLVE_TIMEOUT,
        resolve_budget: float = RESOLVE_BUDGET,
        resolve_concurrency: int = RESOLVE_CONCURRENCY,
    ) -> None:
        self._key = (api_key or "").strip() or None
        self.model = model or os.environ.get(MODEL_ENV, "").strip() or DEFAULT_MODEL
        self._transport = transport
        self._timeout = timeout
        self._resolve_timeout = resolve_timeout
        self._resolve_budget = resolve_budget
        self._resolve_concurrency = max(1, resolve_concurrency)

    def __repr__(self) -> str:  # klucz nigdy w repr
        return f"GeminiProvider(model={self.model!r}, key={'set' if self._key else 'missing'})"

    @property
    def has_key(self) -> bool:
        return self._key is not None

    def request_body(self, prompt: str, instruction: str | None = None) -> dict[str, Any]:
        """``instruction`` idzie do ``systemInstruction``: tylko wtedy flash-lite szuka przy polskim
        pytaniu (zob. ``prompt.build_parts``)."""
        body: dict[str, Any] = {}
        if instruction:
            body["systemInstruction"] = {"parts": [{"text": instruction}]}
        return body | {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"maxOutputTokens": MAX_OUTPUT_TOKENS},
        }

    async def research(
        self, question: str, *, country_tag: str | None = None, country_name: str | None = None,
        max_sources: int = 6, situation: str = "",
    ) -> ResearchResult:
        if not self._key:
            raise _error("no_key")
        instruction, prompt = build_parts(question, country_tag=country_tag, country_name=country_name,
                                          situation=situation)
        return await self._generate(instruction, prompt, max_sources)

    async def follow_up(
        self, question: str, *, previous_response_id: str | None = None, context: str,
        country_tag: str | None = None, country_name: str | None = None, max_sources: int = 6, situation: str = "",
    ) -> ResearchResult:
        """Dopytanie bez wątku po stronie Google (``generateContent`` nie ma odpowiednika
        ``previous_response_id``): poprzednie pytania i odpowiedzi idą jako tekst w
        ``systemInstruction`` (najwyżej ``FOLLOW_UP_CONTEXT_CAP`` znaków). Nakaz szukania dopiero
        przy ponownej próbie (``STRICT_SEARCH``), jak przy pierwszym pytaniu."""
        del previous_response_id  # Gemini nie ma wątków po swojej stronie
        if not self._key:
            raise _error("no_key")
        instruction, prompt = build_follow_up_parts(question, context=context, country_tag=country_tag,
                                                    country_name=country_name, situation=situation)
        result = await self._generate(instruction, prompt, max_sources)
        result.usage["thread"] = "emulated"
        return result

    async def _generate(self, instruction: str, prompt: str, max_sources: int) -> ResearchResult:
        url = f"{API_BASE}/{self.model}:generateContent"
        started = time.monotonic()
        timeout = httpx.Timeout(self._timeout, connect=min(CONNECT_TIMEOUT, self._timeout))
        async with httpx.AsyncClient(transport=self._transport, timeout=timeout, follow_redirects=False) as client:
            try:
                response = await client.post(
                    url, json=self.request_body(prompt, instruction),
                    headers={"x-goog-api-key": self._key, "Content-Type": "application/json"},
                )
            except httpx.TimeoutException as exc:
                raise _error("network", detail=type(exc).__name__, message=MESSAGES["timeout"]) from exc
            except httpx.HTTPError as exc:
                raise _error("network", detail=type(exc).__name__) from exc
            log.info("Gemini %s: HTTP %s w %.1f s", self.model, response.status_code, time.monotonic() - started)
            if response.status_code != 200:
                error = map_error(response, self._key)
                log.warning("Gemini błąd %s: %s", error.kind, error.detail)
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
            if is_empty_answer(summary):
                # „BRAK” po wyszukiwaniach też jest opłacony: zużycie idzie z błędem do liczników
                error = _error("empty", detail=f"finishReason={parsed['finish_reason']}")
                error.usage = _billed(self.name, self.model, parsed["usage"], started)
                error.conclusive = (bool(summary.strip()) and bool(parsed["queries"])
                                    and parsed["finish_reason"] in (None, "STOP"))
                raise error
            # Odpowiedź (i wyszukiwania) są już opłacone: rozwijanie linków nie może przekroczyć
            # terminu badacza, bo wtedy wynik przepadłby i poszłoby drugie, płatne zapytanie.
            budget = self._resolve_budget
            deadline = ATTEMPT_DEADLINE.get()
            if deadline is not None:
                budget = min(budget, deadline - time.monotonic() - RESOLVE_MARGIN)
            chunks = parsed["chunks"]
            if budget >= MIN_RESOLVE_BUDGET:
                chunks = await self._resolve_chunks(client, chunks, parsed["supports"], max_sources, budget)
            else:
                log.info("Gemini: brak czasu na rozwinięcie adresów Google, zostają pośrednie")

        sources = select_sources(_by_support(chunks, parsed["supports"]), max_sources)
        usage = _billed(self.name, self.model, parsed["usage"], started)
        return ResearchResult(
            summary_pl=summary, sources=sources, provider=self.name, model=self.model,
            queries=parsed["queries"], patch_note=patch, note=note, usage=usage,
            corroborated=_corroborated(chunks, parsed["supports"]),
            search_entry_html=parsed["search_entry_html"],
        )

    async def _resolve_chunks(
        self, client: httpx.AsyncClient, chunks: list[Source | None], supports: list[list[int]], max_sources: int,
        budget: float,
    ) -> list[Source | None]:
        """Rozwija adresy pośrednie najbardziej przydatnych źródeł; reszta zostaje bez zmian."""
        order = [i for i, _ in _ranked(chunks, supports)]
        wanted: dict[str, list[int]] = {}
        for index in order:
            chunk = chunks[index]
            if chunk is None or not chunk.redirect:
                continue
            if chunk.url not in wanted and len(wanted) >= max_sources + RESOLVE_EXTRA:
                continue
            wanted.setdefault(chunk.url, []).append(index)
        if not wanted:
            return chunks
        semaphore = asyncio.Semaphore(self._resolve_concurrency)

        async def one(url: str) -> tuple[str, str | None]:
            async with semaphore:
                return url, await resolve_redirect(client, url, timeout=self._resolve_timeout)

        tasks = [asyncio.create_task(one(url)) for url in wanted]
        try:
            done, pending = await asyncio.wait(tasks, timeout=budget)
        finally:
            # także gdy badacz przerwie nas w trakcie: żadne zadanie nie może zostać sierotą
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        resolved = dict(t.result() for t in done if not t.cancelled() and t.exception() is None)
        out = list(chunks)
        for url, indices in wanted.items():
            target = resolved.get(url)
            if not target:
                continue
            for index in indices:
                out[index] = Source(url=target, title=chunks[index].title, redirect=False)  # type: ignore[union-attr]
        log.info("Gemini: rozwinąłem %d z %d adresów Google", sum(1 for u in wanted if resolved.get(u)), len(wanted))
        return out


def _billed(provider: str, model: str, usage: dict[str, Any], started: float) -> dict[str, Any]:
    out = dict(usage)
    out["elapsed_s"] = round(time.monotonic() - started, 2)
    out["estimated_usd"] = estimate_cost_usd(provider, model, out)
    return out


def _support_counts(chunks: list[Source | None], supports: list[list[int]]) -> list[int]:
    counts = [0] * len(chunks)
    for indices in supports:
        for index in set(indices):
            counts[index] += 1
    return counts


def _ranked(chunks: list[Source | None], supports: list[list[int]]) -> list[tuple[int, Source]]:
    """Indeksy źródeł od najczęściej cytowanych (stabilnie)."""
    counts = _support_counts(chunks, supports)
    items = [(i, c) for i, c in enumerate(chunks) if c is not None]
    return sorted(items, key=lambda item: -counts[item[0]])


def _by_support(chunks: list[Source | None], supports: list[list[int]]) -> list[Source]:
    return [source for _, source in _ranked(chunks, supports)]


def _corroborated(chunks: list[Source | None], supports: list[list[int]]) -> bool:
    """Czy jakiś fragment odpowiedzi popierają dwa różne, rozwinięte wątki/strony z Reddita, wiki
    albo forum (YouTube, fandom, namu.wiki, eu4db, Steam itp. się nie liczą)."""
    for indices in supports:
        keys = {thread_key(c.url) for i in indices
                if (c := chunks[i]) is not None and not c.redirect and is_trusted(c)}
        if len(keys) >= 2:
            return True
    return False
