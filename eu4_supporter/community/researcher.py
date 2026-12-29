"""Badacz społeczności: pyta dostawców po kolei (domyślnie OpenAI, zapasowo Gemini) w budżecie 30 s.

Kolejność wybrał właściciel po pomiarze 2026-12-10 (te same 6 pytań): OpenAI (gpt-6-luna)
4–7,6 s, ok. 0,011 USD za pytanie, tylko prawdziwe permalinki r/eu4 (``allowed_domains``),
uczciwe „BRAK”, konkretniej i z patchem. Gemini flash-lite 2–3,5 s, w darmowej puli, ale domeny
mieszane i czasem w ogóle nie szuka.

Claude jako szukający (pomiar 2026-12-29, 13 pytań, ocena w ciemno) ma lepsze notatki, ale gotowa odpowiedź
dla gracza wychodzi taka sama, a jedno pytanie kosztuje ok. 0,13 zamiast 0,013 USD. Reddita nie czyta wcale:
``reddit.com`` w jego ``allowed_domains`` kończy się błędem 400.

Następnego dostawcę próbujemy, gdy poprzedni nie ma klucza, wyczerpał limit, ogranicza zapytania,
nie odpowiada, ma awarię (5xx) albo nic nie znalazł. Zły klucz (``bad_key``) zgłaszamy od razu:
gracz musi go poprawić, a cicha zmiana dostawcy by to ukryła.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from eu4_supporter.community import credentials
from eu4_supporter.community.base import (
    ATTEMPT_DEADLINE, FORUM_HOST, WIKI_HOST, CommunityError, CommunityProvider, ResearchResult, Source, host_of, is_reddit,
    is_trusted,
    patch_version, thread_key,
)

log = logging.getLogger("eu4_supporter.community")

TOTAL_BUDGET = 30.0
FIRST_PROVIDER_SHARE = 20.0
"""Gdy jest zapasowy dostawca, pierwszy dostaje najwyżej tyle sekund, żeby zostało na drugi."""
MIN_ATTEMPT = 3.0
PROVIDERS_ENV = "SUPPORTER_COMMUNITY_PROVIDERS"
DEFAULT_ORDER = ("openai", "gemini")
FALLBACK_KINDS = frozenset({"no_key", "quota", "rate_limit", "network", "empty"})
NO_KEYS = ("Brak klucza do wyszukiwania rad graczy. Dodaj klucz OpenAI: "
           "python -m eu4_supporter.community setup openai (zapasowo, opcjonalnie: setup gemini)")
NO_FOLLOW_UP = "Żaden skonfigurowany dostawca nie obsługuje dopytań. Zadaj nowe pytanie."
TIMEOUT_MESSAGE = "Wyszukiwanie rad graczy trwało za długo. Spróbuj za chwilę."
MAX_QUESTION = 500

# limity notatki z eu4_supporter/knowledge/store.py (tu skopiowane, żeby nie zależeć od zmian tam)
NOTE_KIND = "strategia"
NOTE_MAX_TITLE = 120
NOTE_MAX_BODY = 1500
NOTE_MAX_TAGS = 12
NOTE_MAX_TAG = 30
NOTE_MAX_SOURCES = 10
NOTE_DEFAULT_PATCH = "1.37"
COMMUNITY_TAG = "spolecznosc"
_COUNTRY_TAG = re.compile(r"[A-Z][A-Z0-9]{2}")


def should_fallback(error: CommunityError) -> bool:
    if error.kind in FALLBACK_KINDS:
        return True
    return error.kind == "api" and error.status is not None and error.status >= 500


def build_provider(name: str, *, transport: Any = None) -> CommunityProvider:
    """Dostawca z kluczem z Menedżera poświadczeń/zmiennej (``None`` -> błąd ``no_key`` przy użyciu)."""
    key = credentials.load_key(name)
    if name == "gemini":
        from eu4_supporter.community.gemini import GeminiProvider
        return GeminiProvider(key, transport=transport)
    if name == "openai":
        from eu4_supporter.community.openai_provider import OpenAIProvider
        return OpenAIProvider(key, transport=transport)
    raise ValueError(f"nieznany dostawca: {name!r}")


def provider_order() -> tuple[str, ...]:
    raw = os.environ.get(PROVIDERS_ENV, "")
    wanted = (n.strip().lower() for n in raw.split(","))
    names = tuple(dict.fromkeys(n for n in wanted if n in credentials.PROVIDERS))
    return names or DEFAULT_ORDER


class CommunityResearcher:
    def __init__(self, providers: Sequence[CommunityProvider], *, budget: float = TOTAL_BUDGET,
                 first_share: float = FIRST_PROVIDER_SHARE) -> None:
        if not providers:
            raise ValueError("brak dostawców")
        self.providers = list(providers)
        self.budget = budget
        self.first_share = first_share

    @classmethod
    def from_config(cls, names: Sequence[str] | None = None, *, transport: Any = None) -> "CommunityResearcher":
        return cls([build_provider(n, transport=transport) for n in (names or provider_order())])

    async def research(
        self, question: str, *, country_tag: str | None = None, country_name: str | None = None,
        max_sources: int = 6, situation: str = "",
    ) -> ResearchResult:
        """``situation``: stan gry gracza (``situation.py``), dopisywany do pytania."""
        question = " ".join(str(question).split())[:MAX_QUESTION]
        if len(question) < 3:
            raise CommunityError("empty", "Podaj pytanie o grę (co najmniej kilka słów).")
        tag = country_tag.strip().upper() if country_tag and country_tag.strip() else None
        return await self._run(self.providers, lambda provider: provider.research(
            question, country_tag=tag, country_name=country_name, max_sources=max_sources, situation=situation))

    async def follow_up(
        self, question: str, *, provider: str | None, response_id: str | None, context: str,
        country_tag: str | None = None, country_name: str | None = None, max_sources: int = 6, situation: str = "",
    ) -> ResearchResult:
        """Dopytanie w wątku. Najpierw dostawca, który odpowiadał w tym wątku (OpenAI kontynuuje
        wtedy po swojej stronie przez ``response_id``), potem pozostali z poprzednią rozmową jako
        tekstem (``context``). Zasady zapasu i budżetu jak przy pierwszym pytaniu."""
        question = " ".join(str(question).split())[:MAX_QUESTION]
        if len(question) < 3:
            raise CommunityError("empty", "Podaj pytanie o grę (co najmniej kilka słów).")
        tag = country_tag.strip().upper() if country_tag and country_tag.strip() else None
        able = [p for p in self.providers if callable(getattr(p, "follow_up", None))]
        if not able:
            raise CommunityError("api", NO_FOLLOW_UP)
        able.sort(key=lambda p: p.name != provider)  # stabilnie: reszta w kolejności konfiguracji
        return await self._run(able, lambda p: p.follow_up(  # type: ignore[attr-defined]
            question, previous_response_id=response_id if p.name == provider else None, context=context,
            country_tag=tag, country_name=country_name, max_sources=max_sources, situation=situation))

    async def _run(self, providers: Sequence[CommunityProvider],
                   call: Callable[[CommunityProvider], Awaitable[ResearchResult]]) -> ResearchResult:
        deadline = time.monotonic() + self.budget
        errors: list[CommunityError] = []
        for position, provider in enumerate(providers):
            remaining = deadline - time.monotonic()
            if remaining < MIN_ATTEMPT and errors:
                break
            limit = remaining
            # Limit pierwszego tylko wtedy, gdy zapasowy dostawca ma klucz: inaczej przerwanie
            # wyrzuciłoby już opłacone wyszukiwanie, a zapas i tak skończyłby się na „brak klucza”.
            if position == 0 and any(_has_key(p) for p in providers[1:]):
                limit = min(remaining, self.first_share)
            limit = max(0.1, limit)
            # dostawca widzi ten termin (ATTEMPT_DEADLINE) i skraca prace dodatkowe przed przerwaniem
            token = ATTEMPT_DEADLINE.set(time.monotonic() + limit)
            error: CommunityError | None = None
            try:
                result = await asyncio.wait_for(call(provider), timeout=limit)
            except TimeoutError:
                error = CommunityError("network", TIMEOUT_MESSAGE, provider=provider.name, detail="budget")
            except CommunityError as exc:
                error = exc
            finally:
                ATTEMPT_DEADLINE.reset(token)
            if error is None:
                if errors:
                    result.usage.setdefault("fallback_from", [e.provider for e in errors])
                    billed = billed_usage(errors)
                    if billed:  # np. Gemini odpowiedział „BRAK” po wyszukiwaniach: to też jest opłacone
                        result.usage["earlier_searches"] = billed["searches"]
                        result.usage["earlier_tokens"] = billed["total_tokens"]
                        result.usage["earlier_usd"] = billed["estimated_usd"]
                log.info("Rady społeczności: %s/%s, %d źródeł", result.provider, result.model, len(result.sources))
                return result
            log.info("Dostawca %s: %s (%s)", provider.name, error.kind, error.status or "-")
            if not should_fallback(error):
                raise error
            errors.append(error)
        final = _final_error(errors)
        billed = billed_usage(errors)
        if billed:
            final.usage = billed
        raise final


def billed_usage(errors: Sequence[CommunityError]) -> dict[str, Any]:
    """Suma opłaconego zużycia z nieudanych prób (pusty słownik, gdy nic nie kosztowały)."""
    searches = sum(int(e.usage.get("searches") or 0) for e in errors)
    tokens = sum(int(e.usage.get("total_tokens") or 0) for e in errors)
    usd = sum(float(v) for e in errors if isinstance(v := e.usage.get("estimated_usd"), (int, float)))
    if not (searches or tokens or usd):
        return {}
    return {"searches": searches, "total_tokens": tokens, "estimated_usd": round(usd, 6)}


def _has_key(provider: CommunityProvider) -> bool:
    """Dostawca bez atrybutu ``has_key`` (np. testowy) liczy się jako gotowy."""
    return bool(getattr(provider, "has_key", True))


def _final_error(errors: list[CommunityError]) -> CommunityError:
    if not errors:
        return CommunityError("network", TIMEOUT_MESSAGE)
    real = [e for e in errors if e.kind != "no_key"]
    if not real:
        return CommunityError("no_key", NO_KEYS)
    return real[0]


# --------------------------------------------------------------------------- dla modelu i notatek

def render_for_model(result: ResearchResult) -> str:
    """Zwięzły tekst dla agenta: podsumowanie, numerowane źródła, dostawca."""
    head = f"Rady graczy (źródło: {result.provider} / {result.model}"
    head += f", patch {result.patch_note})" if result.patch_note else ", patch nieznany)"
    lines = [head, result.summary_pl.strip()]
    if result.sources:
        lines.append("Źródła:")
        for number, source in enumerate(result.sources, 1):
            mark = " (link tymczasowy Google)" if source.redirect else ""
            if not is_trusted(source):
                mark += " (słabe źródło: nie Reddit, wiki ani forum)"
            lines.append(f"{number}. {source.title} — {source.url}{mark}")
    else:
        lines.append("Źródła: brak (traktuj jako niepewne).")
    if not result.corroborated:
        lines.append("Pewność: do sprawdzenia (żadna rada nie ma dwóch niezależnych źródeł).")
    return "\n".join(lines)


def _cut(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit - 1]
    for sep in ("\n", " "):
        pos = cut.rfind(sep)
        if pos > limit // 2:
            cut = cut[:pos]
            break
    return cut.rstrip() + "…"


def _cut_middle(text: str, limit: int) -> str:
    """Skrót z początkiem i końcem: długie pytania zaczynają się tak samo (opis kraju), a różni je koniec
    (decyzja). Notatka o tym samym tytule zastępuje poprzednią, więc ucięty koniec gubiłby cudzą radę."""
    text = text.strip()
    if len(text) <= limit:
        return text
    head = (limit - 3) // 2
    return f"{text[:head].rstrip()} … {text[len(text) - (limit - 3 - head):].lstrip()}"


def _note_sources(sources: list[Source]) -> list[Source]:
    """Najpierw rozwinięte źródła z Reddita/wiki/forum, potem ich adresy pośrednie Google.
    YouTube, fandom itp. trafiają do notatki tylko wtedy, gdy nie ma nic lepszego."""
    trusted = [s for s in sources if is_trusted(s)]
    pool = trusted or sources
    resolved = [s for s in pool if not s.redirect]
    return (resolved or pool)[:NOTE_MAX_SOURCES]


FOLLOW_UP_ARROW = " → "
"""Separator w pytaniu dopytania: „pytanie wyjściowe → dopytanie” (notatka, pamięć, dziennik)."""
QUESTION_PREFIX = "Pytanie: "
"""Linia notatki z oryginalnym pytaniem: po niej pamięć podręczna rozpoznaje to samo pytanie."""


ASKED_IN = "Gracz pytał w {year} roku gry, w innym czasie rada może nie pasować."
"""Rok stoi w samej notatce: po nim (``cache.note_year``) pamięć poznaje radę z innej epoki."""


def to_note(result: ResearchResult, question: str, country_tag: str | None = None,
            topics: Sequence[str] = (), game_year: int | None = None) -> dict[str, Any]:
    """Argumenty do ``KnowledgeBase.save(**note)`` (rodzaj „strategia”, limity jak w store.py).

    Pewność „prawdopodobne” tylko wtedy, gdy dostawca pokazał ten sam fragment poparty dwoma
    różnymi wątkami/stronami; inaczej „do sprawdzenia”. Bez źródeł nie ma notatki (store i tak
    odrzuca strategię bez źródła). ``topics`` to tagi tematu (np. „rywale”). Treść kończy się
    linią z oryginalnym pytaniem (``QUESTION_PREFIX``). ``game_year``: rok w grze, gdy gracz pytał; stoi też
    w tytule, żeby rada na 1533 nie wyglądała jak rada na start i nie nadpisała tamtej."""
    sources = _note_sources(result.sources)
    if not sources:
        raise CommunityError("empty", "Bez źródeł nie zapisuję rady jako notatki.", provider=result.provider)
    tag = country_tag.strip().upper() if country_tag and country_tag.strip() else None
    tag = tag if tag and _COUNTRY_TAG.fullmatch(tag) else None
    question = " ".join(str(question).split())
    root, arrow, follow = question.rpartition(FOLLOW_UP_ARROW)
    # Dopytanie: najpierw (ostatnie) dopytanie, potem to, do czego dopytuje. Przy „pytanie → dopytanie”
    # limit tytułu ucinał dopytanie („… → Czy da się to zrobić…”), a notatka o tym samym tytule jest
    # nadpisywana: inne dopytanie z tym samym początkiem zastąpiłoby cudzą radę (pomiar 2026-12-10).
    topic = f"{follow} (dopytanie do: {root})" if arrow and follow and root else question
    who = ", ".join(str(part) for part in (tag, game_year) if part)
    shorten = _cut if topic != question else _cut_middle   # dopytanie stoi na początku i ma zostać całe
    title = shorten(f"Rady graczy ({who}): {topic}" if who else f"Rady graczy: {topic}", NOTE_MAX_TITLE)

    label = {"gemini": "Gemini z wyszukiwarką Google", "openai": "OpenAI z wyszukiwaniem"}.get(
        result.provider, result.provider)
    asked_in = " " + ASKED_IN.format(year=game_year) if game_year else ""
    footer = (f"\n\nZebrane przez {label} ({result.model}); sprawdź w grze.{asked_in}"
              f"\n{QUESTION_PREFIX}{_cut(question, 400)}")
    body = _cut(result.summary_pl, NOTE_MAX_BODY - len(footer)) + footer

    tags = [t for t in (tag, COMMUNITY_TAG, *topics) if t]
    if any(is_reddit(s.url) for s in sources):
        tags.append("reddit")
    if any(host_of(s.url) == WIKI_HOST for s in sources):
        tags.append("wiki")
    if any(host_of(s.url) == FORUM_HOST for s in sources):
        tags.append("forum")
    tags = [t[:NOTE_MAX_TAG] for t in dict.fromkeys(tags)][:NOTE_MAX_TAGS]

    independent = len({thread_key(s.url) for s in sources if not s.redirect and is_trusted(s)})
    confidence = "prawdopodobne" if result.corroborated and independent >= 2 else "do sprawdzenia"
    return {
        "title": title,
        "kind": NOTE_KIND,
        "body": body,
        "tags": tags,
        "sources": [{"title": s.title[:200], "url": s.url} for s in sources],
        "confidence": confidence,
        "patch": patch_version(result.patch_note) or NOTE_DEFAULT_PATCH,
    }
