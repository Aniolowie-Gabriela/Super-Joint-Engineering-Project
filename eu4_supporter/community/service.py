"""Rady graczy z pamięcią (RAG): najpierw pamięć, dopiero potem płatne wyszukiwanie.

Kolejność dla jednego pytania:
0. rzecz z gry, gdy ją podano (``about``, np. ``event:flavor_pol.5``): dowolne słowa, ta sama odpowiedź,
1. dokładna pamięć (to samo pytanie, kraj i wersja gry; bezpiecznik 365 dni),
2. podobna notatka społeczności w bazie wiedzy (BM25 + nakładanie się słów pytania), zapisana dla
   tej samej wersji gry (ważność po patchu, nie po dniach; decyzja właściciela 2026-12-10),
3. limit dzienny wyszukiwań, potem pytanie do dostawcy (OpenAI z web_search, zapasowo Gemini),
4. odpowiedź bez wyszukiwania -> jedna ponowna próba z nakazem szukania (tylko gdy mieści się
   w budżecie wyszukiwań pytania); dalej bez źródeł -> oddajemy ją oznaczoną „BEZ ŹRÓDEŁ”
   i NIE zapisujemy ani nie pamiętamy,
5. odpowiedź ze źródłem z Reddita/wiki/forum -> notatka w bazie wiedzy + pamięć + dziennik
   (z widżetem „Sugestie wyszukiwania” Google, który interfejs musi pokazać obok rady).

Każda odpowiedź (bez błędu) dostaje id badania (``r-3f9a``, ``threads.py``). Dopytanie
(``follow_up``) kontynuuje wątek: OpenAI po swojej stronie (``previous_response_id``), inni
dostawcy z poprzednią rozmową jako tekstem. Dopytania mają pamięć pod kluczem (pytanie wyjściowe
+ wszystkie dopytania w wątku + kraj + patch) i trafiają do notatek jak zwykłe odpowiedzi. Limit
dopytań liczy się na pytanie wyjściowe (jego notatkę), nie na id: ponowne zadanie tego samego
pytania nie otwiera nowej puli dopytań. Wątki kasuje „Nowa rozmowa” (``new_conversation``).

Sprawdzanie w plikach gry (``verify.py``): każda nowa notatka z rady graczy jest sprawdzana poza
gorącą ścieżką. Odpowiedź wraca do modelu od razu, a weryfikacja biegnie w tle (``verify="background"``,
jedna naraz) i zmienia status notatki; następne wyszukanie widzi już wynik. ``harvest`` sprawdza od razu
(``verify="inline"``). Bez klucza Anthropic/OpenAI albo bez plików gry notatka zostaje „do sprawdzenia”.
"""

from __future__ import annotations

import asyncio
import functools
import itertools
import json
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from eu4_supporter.community.base import (
    STRICT_SEARCH, CommunityError, ResearchResult, Source, is_grounded, is_trusted,
)
from eu4_supporter.community.cache import (
    COUNTRY_WORDS, CacheEntry, ResultCache, detect_topics, find_similar_note, normalize_question, note_year,
)
from eu4_supporter.community.prompt import MAX_SEARCHES
from eu4_supporter.community.researcher import (
    NO_FOLLOW_UP, NO_KEYS, for_later, render_for_model, to_note,
)
from eu4_supporter.community.subject import (
    canonical_about, canonical_question, is_advisor, is_event, named, sent_question, still_valid,
)
from eu4_supporter.community.threads import (
    LIMIT_MESSAGE, MAX_FOLLOW_UPS, UNKNOWN_MESSAGE, ThreadNode, ThreadRegistry, thread_context,
)
from eu4_supporter.community.usage import USAGE_FILE, SearchUsage, usd_of
from eu4_supporter.community.verify import (
    NoteVerifier, VerifierUnavailable, apply_report, correction_section,
)
from eu4_supporter.community.verify_models import VerifyModelError
from eu4_supporter.knowledge.general import FOLLOW_UP_ARROW, short_title
from eu4_supporter.knowledge.store import SHELF_ADVICE, STATUS_CORRECTED, KnowledgeBase, KnowledgeError, Note
from eu4_supporter.knowledge.version import GAME_VERSION, canonical_version

log = logging.getLogger("eu4_supporter.community.service")

MAX_QUESTION = 400
CACHE_DIR = "cache"
JOURNAL_FILE = "dziennik.jsonl"
UNGROUNDED_LABEL = "BEZ ŹRÓDEŁ — nie traktuj jako wiedzy."
INHERITED_NOTE = ("(Dopytałem w tym samym wątku OpenAI, bez nowego wyszukiwania i bez cytatów: to wnioski "
                  "modelu z poprzednich wyników, źródła niżej są z poprzedniego badania i nowych twierdzeń "
                  "nie potwierdzają. Nie zapisałem tego; sprawdź w plikach gry albo dopytaj o źródło.)")
NOTHING_FOUND = ("Szukałem rad graczy ({day}): o tym konkretnie nie piszą. Nie pytaj o to ponownie. Oceń sam po "
                 "skutkach z plików gry i sytuacji kraju, a graczowi powiedz, że to Twoja ocena.")
_TAG = re.compile(r"[A-Z][A-Z0-9]{2}")
SEARCHES_RESERVE = MAX_SEARCHES + 1
"""Najgorszy przypadek jednego zapytania do dostawcy przy planowaniu budżetu. Polecenie prosi
o najwyżej ``MAX_SEARCHES`` wyszukiwań, ale Gemini tego nie gwarantuje (zmierzone 2026-12-10: do 4)."""

Origin = Literal["cache", "note", "fresh", "weak", "ungrounded", "refused", "error"]
VerifyMode = Literal["background", "inline", "off"]
BACKGROUND_NOTE = ("Liczby i warunki z tej rady sprawdzam teraz w tle w plikach gry; wynik (status notatki) "
                   "zobaczysz przy następnym wyszukaniu. Do tego czasu traktuj liczby jako podpowiedź.")


class Researcher(Protocol):
    async def research(self, question: str, *, country_tag: str | None = None,
                       country_name: str | None = None, max_sources: int = 6,
                       situation: str = "") -> ResearchResult: ...


@dataclass
class CommunityAnswer:
    """Wynik jednego pytania: tekst dla modelu i to, skąd się wziął."""

    text: str
    origin: Origin
    question: str = ""
    country_tag: str | None = None
    is_error: bool = False
    result: ResearchResult | None = None
    note_id: str | None = None
    note_saved: bool = False
    searches: int = 0
    estimated_usd: float = 0.0
    search_entry_html: str | None = None
    retried: bool = False
    extra: dict[str, Any] = field(default_factory=dict)
    research_id: str | None = None
    """Id badania do dopytań (``follow_up_of``); ``None`` przy błędzie."""
    follow_up_of: str | None = None

    @property
    def from_memory(self) -> bool:
        return self.origin in ("cache", "note")


def clean_tag(country_tag: str | None) -> str | None:
    tag = (country_tag or "").strip().upper()
    return tag if _TAG.fullmatch(tag) else None


def clean_question(question: str) -> str:
    return " ".join(str(question).split())[:MAX_QUESTION]


class CommunityService:
    """Pamięć + badacz + notatki + liczniki. ``researcher`` może być ``None`` (brak kluczy):
    wtedy działa tylko pamięć, a nowe pytanie kończy się komunikatem o kluczu."""

    def __init__(
        self,
        researcher: Researcher | None,
        *,
        kb: KnowledgeBase | None,
        cache: ResultCache,
        usage: SearchUsage,
        journal_path: Path | None = None,
        country_name: Callable[[str], str | None] | None = None,
        now: Callable[[], datetime] = datetime.now,
        patch: str = GAME_VERSION,
        verifier: NoteVerifier | None = None,
    ) -> None:
        self.researcher = researcher
        self.kb = kb
        self.cache = cache
        self.usage = usage
        self.journal_path = journal_path
        self._country_name = functools.lru_cache(maxsize=32)(country_name) if country_name else None
        self._now = now
        self.patch = patch
        """Wersja gry (np. 1.37.5): klucz pamięci dokładnej i warunek ważności notatek."""
        self.threads = ThreadRegistry()
        self.verifier = verifier
        self._verify_tasks: set[asyncio.Task[Any]] = set()
        self._verifying: set[str] = set()
        self._verify_lock: asyncio.Lock | None = None
        self.verify_usd = 0.0   # koszt sprawdzeń od startu, do podsumowań

    # ------------------------------------------------------------------ pamięć

    def country_name(self, tag: str | None) -> str | None:
        if not tag or self._country_name is None:
            return None
        try:
            return self._country_name(tag)
        except Exception:  # noqa: BLE001 - nazwa kraju to tylko podpowiedź
            log.info("Brak nazwy kraju dla %s", tag)
            return None

    def _gone(self, entry: CacheEntry) -> bool:
        """Notatkę usunięto (po sprawdzeniu został w niej tylko stan jednej kampanii): jej treść z pamięci też odpada."""
        return entry.note_id is not None and self.kb is not None and self._note(entry.note_id) is None

    def lookup_sync(self, question: str, country_tag: str | None, about: str | None = None,
                    game_year: int | None = None) -> CommunityAnswer | None:
        """Pamięć bez sieci i bez kosztów: rzecz z gry, to samo pytanie, potem podobna notatka. Rada z innej
        epoki gry (``game_year``) nie pasuje: to samo pytanie w 1444 i w 1533 dotyczy innego kraju."""
        question, tag, about = clean_question(question), clean_tag(country_tag), canonical_about(about)
        nothing = self.cache.get_about(about, tag, self.patch, year=game_year) if about is not None else None
        if nothing is not None and not nothing.empty:
            if not self._gone(nothing):
                return self._from_cache(nothing, question, tag)
            nothing = None
        # „Nic nie znaleziono” zwracamy dopiero, gdy nigdzie nie ma prawdziwej rady.
        # „Co wybrać w tym wydarzeniu?” brzmi tak samo przy każdym: tam decyduje tylko id.
        wordings = [] if is_event(about) else [question]
        if is_advisor(about):  # starsze rankingi doradców są zapisane pod samym pytaniem
            wordings.append(str(canonical_question(about, self._country(tag))))
        for asked in wordings:
            entry = self.cache.get(asked, tag, self.patch, year=game_year)
            if entry is not None and entry.empty:
                nothing = nothing or (entry if about is None else None)   # puste słowa nie mówią nic o konkretnej rzeczy
            elif entry is not None and not self._gone(entry) and self._same_thing(entry.note_id, about):
                self._link(entry, tag, about)
                return self._from_cache(entry, question, tag)
            if self.kb is None:
                continue
            match = find_similar_note(self.kb, asked, tag, english_name=self.country_name(tag),
                                      name_of=self.country_name, accept=lambda note: self._note_usable(note, about, game_year),
                                      newest=self._saved_at)
            if match is not None:
                self._link(self.cache.for_note(match.note.id), tag, about)
                return self._from_note(match.note, question, tag, match.overlap)
        return self._from_cache(nothing, question, tag) if nothing is not None else None

    def _saved_at(self, note: Note) -> str:
        entry = self.cache.for_note(note.id)
        return entry.saved_at.isoformat() if entry is not None else str(note.updated or note.created)

    def _link(self, entry: CacheEntry | None, tag: str | None, about: str | None) -> None:
        """Znana odpowiedź dostaje zapis pod rzeczą z gry: następnym razem trafi przy każdych słowach."""
        if about is not None and entry is not None and entry.about != about:
            self._remember(entry.question, tag, entry.result, entry.note_id, about, entry.game_year)

    def _remember(self, question: str, tag: str | None, result: ResearchResult, note_id: str | None,
                  about: str | None, game_year: int | None = None) -> None:
        try:
            self.cache.put(question, tag, self.patch, result, note_id, about=about, game_year=game_year)
        except OSError:
            log.exception("Nie można zapisać pamięci odpowiedzi")

    def _remember_nothing(self, exc: CommunityError, question: str, tag: str | None, about: str | None,
                          game_year: int | None) -> None:
        """„Nikt o tym nie pisze” zapisujemy na miesiąc, ale nigdy zamiast rady, którą już mamy."""
        known = self.cache.get_about(about, tag, self.patch, year=game_year) if about else \
            self.cache.get(question, tag, self.patch, year=game_year)
        if known is None or known.empty:
            nothing = ResearchResult(summary_pl="", sources=[], provider=exc.provider, model="", usage=exc.usage)
            self._remember(question, tag, nothing, None, about, game_year)

    def _note_usable(self, note: Note, about: str | None = None, game_year: int | None = None) -> bool:
        """Notatka zapisana przy tej samej wersji gry (``note.game_version``; ``note.patch`` to patch,
        którego dotyczy sama rada, np. 1.36). Bez limitu dni: ważność po patchu. Gdy pytanie jest
        o konkretną rzecz (``about``), podobnie brzmiąca notatka o innej rzeczy nie pasuje."""
        if canonical_version(note.game_version) != canonical_version(self.patch):
            return False
        return still_valid(note_year(note), game_year) and self._same_thing(note.id, about)

    def _same_thing(self, note_id: str | None, about: str | None) -> bool:
        """„Czy warto nadać ten przywilej?” brzmi tak samo przy każdym: rada o innej rzeczy nie pasuje."""
        known = self.cache.abouts_of(note_id) if note_id else set()
        if about is None:
            return not any(is_event(k) for k in known)
        return not known or about in known

    def _note(self, note_id: str | None) -> Note | None:
        if not note_id or self.kb is None:
            return None
        try:
            return self.kb.get(note_id)
        except Exception:  # noqa: BLE001 - etykieta to tylko dodatek
            return None

    def _from_cache(self, entry: CacheEntry, question: str, tag: str | None,
                    lead: Sequence[str] = ()) -> CommunityAnswer:
        if entry.empty:
            return CommunityAnswer(NOTHING_FOUND.format(day=entry.day.isoformat()), "error", question, tag,
                                   is_error=True, extra={"kind": "empty", "remembered": True})
        note = self._note(entry.note_id)
        label = note.label(self.patch) + " " if note is not None else ""
        text = "".join(line + "\n" for line in lead)
        text += f"{label}(z pamięci, {entry.day.isoformat()}) Ta sama rada była już wyszukana; nic nie kosztowała.\n"
        if entry.about and normalize_question(entry.question) != normalize_question(question):
            text += (f"Zapisana jako „{note.title if note is not None else short_title(entry.question)}”. Gdy nie dotyczy tego, o co pyta gracz, "
                     "dopytaj przez follow_up_of.\n")
        text += render_for_model(entry.result if note is None else replace(entry.result, summary_pl=note.body))   # z poprawkami
        if note is not None and note.status == STATUS_CORRECTED:
            text += "\nLiczby i warunki z poprawki mają pierwszeństwo przed resztą rady."
        if entry.note_id:
            text += f"\nJest już w notatkach (id: {entry.note_id})."
        return CommunityAnswer(text=text, origin="cache", question=question, country_tag=tag,
                               result=entry.result, note_id=entry.note_id,
                               search_entry_html=entry.result.search_entry_html)

    def _from_note(self, note: Note, question: str, tag: str | None, share: float) -> CommunityAnswer:
        lines = [
            f"{note.label(self.patch)} (z pamięci, {note.updated or note.created}) Podobne pytanie było już "
            "zadane; rada z moich notatek.",
            f"Notatka „{note.title}” (id: {note.id}, pewność: {note.confidence}, patch {note.patch})",
            note.body.strip(),
        ]
        if note.sources:
            lines.append("Źródła:")
            lines += [f"{n}. {s.title} — {s.url}" for n, s in enumerate(note.sources, 1)]
        lines.append("Jeśli to nie odpowiada na pytanie gracza, zapytaj ponownie z force_fresh.")
        cached = self.cache.for_note(note.id)
        return CommunityAnswer(text="\n".join(lines), origin="note", question=question, country_tag=tag,
                               note_id=note.id, search_entry_html=cached.result.search_entry_html if cached else None,
                               extra={"overlap": round(share, 2), "answer": note.body.strip(),
                                      "sources": [Source(url=s.url, title=s.title) for s in note.sources]})

    # ------------------------------------------------------------------ pytanie

    async def ask(self, question: str, country_tag: str | None = None, *, force_fresh: bool = False,
                  topics: Sequence[str] | None = None, journal: bool = True,
                  search_budget: int | None = None,
                  on_network: Callable[[], None] | None = None,
                  verify: VerifyMode = "background", about: str | None = None,
                  situation: str = "", game_year: int | None = None) -> CommunityAnswer:
        """``about``: rzecz z gry, której dotyczy pytanie (``subject.py``).
        ``situation``: stan gry gracza dla badacza (``situation.py``), ``game_year``: rok w grze.
        ``search_budget``: najwyżej tyle wyszukiwań na to pytanie (``harvest``); ponowna próba po
        odpowiedzi bez wyszukiwania idzie tylko wtedy, gdy się w nim mieści.
        ``on_network`` woła się tuż przed płatnym zapytaniem (pamięć nic nie miała), np. dla linijki postępu.
        ``verify``: sprawdzenie nowej notatki w plikach gry w tle, od razu (``inline``) albo wcale."""
        question, tag, about = clean_question(question), clean_tag(country_tag), canonical_about(about)
        if len(question) < 3:
            return CommunityAnswer("Podaj pytanie o grę (co najmniej kilka słów).", "error", question, tag,
                                   is_error=True)
        answer: CommunityAnswer | None = None
        if not force_fresh:
            answer = await asyncio.to_thread(self.lookup_sync, question, tag, about, game_year)
        if answer is None:
            _notify(on_network)
            question = sent_question(question, about, await asyncio.to_thread(self._country, tag))
            answer = await self.fresh(question, tag, topics=topics, search_budget=search_budget, verify=verify,
                                      about=about, situation=situation, game_year=game_year)
        if answer.is_error:
            return answer
        self._register(answer, None, named(question, about))
        if journal:
            await asyncio.to_thread(self._journal, answer)
        return answer

    def _country(self, tag: str | None) -> str | None:
        return COUNTRY_WORDS.get(tag or "", (None,))[0] or self.country_name(tag) or tag

    async def follow_up(self, question: str, parent_id: str, country_tag: str | None = None, *,
                        force_fresh: bool = False, journal: bool = True,
                        on_network: Callable[[], None] | None = None,
                        situation: str = "", game_year: int | None = None) -> CommunityAnswer:
        """Dopytanie w wątku badania ``parent_id`` (najwyżej ``MAX_FOLLOW_UPS`` na badanie wyjściowe).
        Najpierw pamięć dokładna dopytania, potem płatne zapytanie w tym samym wątku."""
        question = clean_question(question)
        parent = self.threads.get(str(parent_id or ""))
        tag = clean_tag(country_tag) or (parent.country_tag if parent else None)
        if parent is None:
            shown = " ".join(str(parent_id or "").split())[:20] or "?"
            return CommunityAnswer(UNKNOWN_MESSAGE.format(id=shown), "error", question, tag, is_error=True,
                                   extra={"kind": "unknown_thread"})
        if len(question) < 3:
            return CommunityAnswer("Podaj pytanie o grę (co najmniej kilka słów).", "error", question, tag,
                                   is_error=True)
        if not self.threads.try_reserve(parent.limit_key):
            return CommunityAnswer(LIMIT_MESSAGE, "error", question, tag, is_error=True,
                                   extra={"kind": "follow_up_limit"})
        path = (*parent.path, question)  # dopytanie do dopytania: pamięć pod całą ścieżką
        asked = FOLLOW_UP_ARROW.join((parent.root_question, *path))
        lead = [f"Dopytanie {self.threads.used(parent.limit_key)}/{MAX_FOLLOW_UPS} w wątku {parent.root_id} "
                f"(do badania {parent.research_id})."]
        answer: CommunityAnswer | None = None
        if not force_fresh:
            entry = await asyncio.to_thread(self.cache.get, parent.root_question, tag, self.patch,
                                            follow_up=path, year=game_year)
            if entry is not None:
                answer = self._from_cache(entry, asked, tag, lead)
        if answer is None:
            _notify(on_network)
            answer = await self._fresh_follow_up(question, parent, tag, asked, lead, situation, game_year)
        if answer.is_error:
            self.threads.release(parent.limit_key)  # błąd dostawcy nie zjada limitu dopytań
            return answer
        answer.follow_up_of = parent.research_id
        self._register(answer, parent, question)
        if journal:
            await asyncio.to_thread(self._journal, answer)
        return answer

    def new_conversation(self) -> None:
        """Nowa rozmowa z graczem: id badań i liczniki dopytań z poprzedniej przestają działać."""
        self.threads.clear()

    def _register(self, answer: CommunityAnswer, parent: ThreadNode | None, question: str) -> None:
        result = answer.result
        limit_key = None
        if parent is None:
            # Ta sama notatka (dokładnie to samo albo podobne pytanie) albo to samo pytanie: wspólna
            # pula dopytań. Inaczej model mógłby zadać pytanie jeszcze raz (z pamięci, za darmo)
            # i dostać kolejne 3 płatne dopytania.
            limit_key = (f"note:{answer.note_id}" if answer.note_id
                         else f"q:{answer.country_tag or '-'}|{normalize_question(question)}")
        node = self.threads.add(
            parent=parent, question=question, country_tag=answer.country_tag,
            provider=result.provider if result is not None else "",
            response_id=result.response_id if result is not None else None,
            answer=result.summary_pl if result is not None else str(answer.extra.get("answer") or answer.text),
            sources=result.sources if result is not None else answer.extra.get("sources") or (),
            limit_key=limit_key,
        )
        answer.research_id = node.research_id

    async def fresh(self, question: str, tag: str | None, *, topics: Sequence[str] | None = None,
                    search_budget: int | None = None, verify: VerifyMode = "background",
                    about: str | None = None, situation: str = "",
                    game_year: int | None = None) -> CommunityAnswer:
        """Płatne pytanie (z limitem dziennym, ponowną próbą i zapisem). Bez sprawdzania pamięci."""
        if self.researcher is None:
            return CommunityAnswer(NO_KEYS, "error", question, tag, is_error=True, extra={"kind": "no_key"})
        refusal = await asyncio.to_thread(self.usage.refusal)
        if refusal:
            return CommunityAnswer(refusal, "refused", question, tag, is_error=True)
        name = await asyncio.to_thread(self.country_name, tag)
        researcher = self.researcher
        paid = await self._paid(
            lambda: researcher.research(question, country_tag=tag, country_name=name, situation=situation),
            question, tag, grounded=is_grounded, search_budget=search_budget, about=about, game_year=game_year,
        )
        if isinstance(paid, CommunityAnswer):
            return paid
        result, searches, usd, retried = paid
        return await self._finish(result, question=question, tag=tag, root_question=question, follow_up=None,
                                  topics=topics, searches=searches, usd=usd, retried=retried,
                                  grounded=is_grounded(result), verify=verify, about=about, game_year=game_year,
                                  situation=situation)

    async def _fresh_follow_up(self, question: str, parent: ThreadNode, tag: str | None, asked: str,
                               lead: list[str], situation: str = "",
                               game_year: int | None = None) -> CommunityAnswer:
        if self.researcher is None:
            return CommunityAnswer(NO_KEYS, "error", asked, tag, is_error=True, extra={"kind": "no_key"})
        follow = getattr(self.researcher, "follow_up", None)
        if follow is None:
            return CommunityAnswer(NO_FOLLOW_UP, "error", asked, tag, is_error=True)
        refusal = await asyncio.to_thread(self.usage.refusal)
        if refusal:
            return CommunityAnswer(refusal, "refused", asked, tag, is_error=True)
        name = await asyncio.to_thread(self.country_name, tag)
        context = thread_context(self.threads.chain(parent))

        def call() -> Awaitable[ResearchResult]:
            return follow(question, provider=parent.provider or None, response_id=parent.response_id,
                          context=context, country_tag=tag, country_name=name, situation=situation)

        # W wątku OpenAI wyniki poprzedniego wyszukiwania są w kontekście: odpowiedź bez nowego
        # wyszukiwania jest w porządku (bez ponownej próby). Bez wątku: jak pierwsze pytanie.
        paid = await self._paid(call, asked, tag, grounded=lambda r: _native(r) or is_grounded(r), remember_nothing=False)
        if isinstance(paid, CommunityAnswer):
            return paid
        result, searches, usd, retried = paid
        persist = True
        if _native(result):
            searched = int(result.usage.get("searches") or 0) > 0
            if not result.sources and parent.sources:
                # Model nie szukał i niczego nie cytuje: to jego wnioski, nie rada graczy. Źródła
                # poprzedniego badania pokazujemy, ale nowych twierdzeń nie potwierdzają, więc bez
                # notatki i bez pamięci (pomiar 2026-12-10: takie dopytanie o technologię 8 dało
                # błędne „nie da się”, a notatka z linkami z Reddita wyglądałaby na potwierdzoną).
                result = replace(result, sources=list(parent.sources),
                                 usage={**result.usage, "inherited_sources": True})
                persist = False
                lead.append(INHERITED_NOTE)
            else:
                lead.append("(Dopytałem w tym samym wątku OpenAI"
                            + (", z nowym wyszukiwaniem.)" if searched
                               else ", bez nowego wyszukiwania: cytuje wyniki poprzedniego wyszukiwania.)"))
            grounded = bool(result.sources)
        else:
            lead.append("(Dopytanie bez wątku po stronie dostawcy: poprzednią rozmowę przekazałem jako tekst"
                        + (", ponowione z nakazem szukania.)" if retried else ".)"))
            grounded = is_grounded(result)
        return await self._finish(result, question=asked, tag=tag, root_question=parent.root_question,
                                  follow_up=(*parent.path, question), topics=None, searches=searches, usd=usd,
                                  retried=retried, grounded=grounded, lead=lead, persist=persist, game_year=game_year,
                                  situation=situation)

    async def _paid(
        self, call: Callable[[], Awaitable[ResearchResult]], question: str, tag: str | None, *,
        grounded: Callable[[ResearchResult], bool], search_budget: int | None = None, about: str | None = None,
        game_year: int | None = None, remember_nothing: bool = True,
    ) -> CommunityAnswer | tuple[ResearchResult, int, float, bool]:
        """Zapytanie do badacza z licznikami i jedną ponowną próbą z nakazem szukania, gdy
        odpowiedź nie jest oparta na wyszukiwaniu (i mieści się w budżecie wyszukiwań)."""
        searches, usd = 0, 0.0
        try:
            result = await call()
        except CommunityError as exc:
            # np. „BRAK” po wyszukiwaniach: odpowiedzi nie ma, ale wyszukiwania są opłacone
            spent = await asyncio.to_thread(self.usage.record_error, exc)
            message = exc.message_pl
            if exc.kind == "empty" and exc.conclusive and remember_nothing:
                await asyncio.to_thread(self._remember_nothing, exc, question, tag, about, game_year)
                message = NOTHING_FOUND.format(day=self._now().date().isoformat())
            return CommunityAnswer(message, "error", question, tag, is_error=True, searches=spent,
                                   estimated_usd=round(_usd(exc.usage), 6), extra={"kind": exc.kind})
        searches += await asyncio.to_thread(self.usage.record, result)
        usd += usd_of(result)
        retried = False
        fits = search_budget is None or searches + SEARCHES_RESERVE <= search_budget
        if not grounded(result) and not fits:
            log.info("Odpowiedź bez wyszukiwania; bez ponownej próby, bo nie mieści się w budżecie wyszukiwań")
        if not grounded(result) and fits:
            retried = True
            log.info("Odpowiedź bez wyszukiwania (%s), ponawiam z nakazem szukania", result.provider)
            token = STRICT_SEARCH.set(True)
            try:
                second = await call()
            except CommunityError as exc:
                log.info("Ponowna próba nie powiodła się: %s", exc.kind)
                searches += await asyncio.to_thread(self.usage.record_error, exc)
                usd += _usd(exc.usage)
                second = None
            finally:
                STRICT_SEARCH.reset(token)
            if second is not None:
                searches += await asyncio.to_thread(self.usage.record, second)
                usd += usd_of(second)
                result = second
        return result, searches, usd, retried

    async def _finish(self, result: ResearchResult, *, question: str, tag: str | None, root_question: str,
                      follow_up: Sequence[str] | None, topics: Sequence[str] | None, searches: int, usd: float,
                      retried: bool, grounded: bool, lead: Sequence[str] = (),
                      persist: bool = True, verify: VerifyMode = "background",
                      about: str | None = None, game_year: int | None = None, situation: str = "") -> CommunityAnswer:
        """Odpowiedź ze źródłem: notatka + pamięć; bez źródeł: oznaczona i niezapisana. Zapamiętujemy tylko to, co nie
        zależy od stanu tej kampanii (``for_later``).
        ``persist=False``: pokazujemy, ale bez notatki i bez pamięci (dopytanie bez własnych źródeł)."""
        common = dict(question=question, country_tag=tag, result=result, searches=searches,
                      estimated_usd=round(usd, 6), retried=retried)
        if not grounded:
            text = "".join(line + "\n" for line in lead)
            text += f"{UNGROUNDED_LABEL} Model odpowiedział bez wyszukiwania; nie zapisałem tego.\n"
            text += result.summary_pl.strip()
            return CommunityAnswer(text=text, origin="ungrounded", **common)

        trusted = any(is_trusted(s) for s in result.sources)
        note_id, saved = None, False
        later = for_later(result, situation) if persist else None
        if later is not None and trusted and self.kb is not None:
            topics = topics or detect_topics(" ".join((root_question, *(follow_up or ()))))
            note_id, saved = await asyncio.to_thread(self._save_note, later, named(question, about), tag, topics,
                                                     game_year, about)
        if later is not None:
            try:  # rzecz z gry albo treść pytania, nigdy jedno i drugie: te same słowa bywają o różnych rzeczach
                await asyncio.to_thread(self.cache.put, root_question, tag, self.patch, later, note_id,
                                        follow_up=follow_up, about=about, game_year=game_year)
            except OSError:
                log.exception("Nie można zapisać pamięci odpowiedzi")

        checked: Note | None = None
        if saved and note_id and self.verifier is not None and verify == "inline":
            checked = await self.verify_note(note_id)
            saved = self._note(note_id) is not None
        elif saved and note_id and self.verifier is not None and verify == "background":
            self.schedule_verification(note_id)
        note_now = checked or self._note(note_id)
        label = f"{note_now.label(self.patch)} " if note_now is not None else ""
        lines = [*lead, label + render_for_model(result)]
        if checked is not None and checked.status == STATUS_CORRECTED and (fix := correction_section(checked.body)):
            lines.append(fix + "\nLiczby i warunki z poprawki mają pierwszeństwo przed radą powyżej.")
        if saved:
            lines.append(f"Zapisałem to w notatkach (id: {note_id}); nie zapisuj drugi raz.")
            if note_id in self._verifying:
                lines.append(BACKGROUND_NOTE)
        if persist and not trusted:  # bez ``persist`` powód jest już w ``lead`` (INHERITED_NOTE)
            lines.append("Uwaga: brak źródeł z Reddita, wiki ani forum; nie zapisałem tego jako notatki.")
        note = await asyncio.to_thread(self.usage.monthly_note)
        if note:
            lines.append(note)
        return CommunityAnswer(text="\n".join(lines), origin="fresh" if trusted else "weak", note_id=note_id,
                               note_saved=saved, search_entry_html=result.search_entry_html, **common)

    def _own_title(self, title: str, question: str, about: str | None) -> str:
        """Zapis pod tym samym tytułem zastępuje treść, a krótkie tytuły się powtarzają. Zastąpić wolno tylko radę na
        to samo pytanie albo o tej samej rzeczy z gry; inna dostaje numer."""
        for number in itertools.count(1):
            candidate = title if number == 1 else f"{title} ({number})"
            known = self.kb.find_by_title(candidate) if self.kb is not None else None
            if known is None or normalize_question(known.question) == normalize_question(question) \
                    or about is not None and about in self.cache.abouts_of(known.id):
                return candidate
        raise AssertionError

    def _save_note(self, result: ResearchResult, question: str, tag: str | None, topics: Sequence[str] | None,
                   game_year: int | None = None, about: str | None = None) -> tuple[str | None, bool]:
        assert self.kb is not None
        try:
            note = to_note(result, question, tag, topics=list(topics) if topics else detect_topics(question),
                           game_year=game_year)
            old = next((n for n in self.kb.notes() if n.shelf == SHELF_ADVICE and n.asked_in == note["asked_in"]
                        and normalize_question(n.question) == normalize_question(note["question"])
                        and set(n.countries) == {t for t in note["tags"] if t.isupper()}), None)
            # ta sama rada zapytana od nowa ma inny tytuł od badacza: zastępuje starą, a nie staje obok niej
            saved = self.kb.save(**{**note, "title": old.title if old else self._own_title(note["title"], note["question"], about)})
        except (CommunityError, KnowledgeError, OSError) as exc:
            log.warning("Nie zapisałem rady graczy jako notatki: %s", exc)
            return None, False
        return saved.note.id, True

    # ------------------------------------------------------------------ sprawdzanie w plikach gry

    def schedule_verification(self, note_id: str) -> bool:
        """Sprawdzenie notatki w tle (poza gorącą ścieżką). ``False``, gdy już trwa albo nie ma pętli."""
        if self.verifier is None or self.kb is None or note_id in self._verifying:
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return False
        self._verifying.add(note_id)
        task = loop.create_task(self._verify_background(note_id), name=f"verify:{note_id}")
        self._verify_tasks.add(task)
        task.add_done_callback(self._verify_tasks.discard)
        return True

    async def _verify_background(self, note_id: str) -> None:
        try:
            await self.verify_note(note_id, _scheduled=True)
        except Exception:  # noqa: BLE001 - zadanie w tle nie może wywrócić pętli agenta
            log.exception("Sprawdzanie notatki %s w plikach gry nie powiodło się", note_id)
        finally:
            self._verifying.discard(note_id)

    async def verify_note(self, note_id: str, *, _scheduled: bool = False) -> Note | None:
        """Sprawdza notatkę w plikach gry i zapisuje status; ``None``, gdy się nie dało (brak klucza,
        gry, błąd modelu) albo treść notatki zmieniła się w międzyczasie. Jedno sprawdzenie naraz."""
        if self.verifier is None or self.kb is None:
            return None
        if self._verify_lock is None:
            self._verify_lock = asyncio.Lock()
        if not _scheduled:
            self._verifying.add(note_id)
        try:
            async with self._verify_lock:
                note = await asyncio.to_thread(self.kb.get, note_id)
                if note is None:
                    return None
                try:
                    report = await self.verifier.verify(note)
                except VerifierUnavailable as exc:
                    log.info("Bez sprawdzania w plikach gry: %s", exc)
                    return None
                except VerifyModelError as exc:
                    self.verify_usd += exc.usage.usd
                    await asyncio.to_thread(self.usage.record_verification, exc.usage.calls, exc.usage.tokens,
                                            exc.usage.usd)
                    log.warning("Sprawdzanie notatki %s w plikach gry: %s", note_id, exc)
                    return None
                self.verify_usd += report.usage.usd
                await asyncio.to_thread(self.usage.record_verification, report.usage.calls, report.usage.tokens,
                                        report.usage.usd)
                updated = await asyncio.to_thread(apply_report, self.kb, note, report, today=self._now().date())
                log.info("Notatka %s: %s (%s), koszt ok. %.4f USD", note_id, updated.status if updated else "-",
                         report.counts(), report.usage.usd)
                return updated
        finally:
            if not _scheduled:
                self._verifying.discard(note_id)

    async def drain_verifications(self) -> None:
        """Czeka na sprawdzenia w tle (testy, CLI przed zamknięciem pętli)."""
        while self._verify_tasks:
            await asyncio.gather(*list(self._verify_tasks), return_exceptions=True)

    # ------------------------------------------------------------------ dziennik

    def _journal(self, answer: CommunityAnswer) -> None:
        """Wpis w ``dziennik.jsonl`` (rodzaj ``community_research``), z widżetem sugestii Google."""
        if self.journal_path is None or answer.is_error or answer.origin == "ungrounded":
            return
        if answer.result is not None and answer.result.usage.get("inherited_sources"):
            return  # wnioski modelu ze źródłami poprzedniego badania: jak „BEZ ŹRÓDEŁ”, bez wpisu
        sources = []
        if answer.result is not None:
            sources = [{"title": s.title, "url": s.url} for s in answer.result.sources]
        elif answer.note_id and self.kb is not None and (note := self.kb.get(answer.note_id)):
            sources = [{"title": s.title, "url": s.url} for s in note.sources]
        record = {
            "at": self._now().isoformat(timespec="seconds"), "who": "supporter",
            "text_pl": f"Sprawdziłem rady graczy: {answer.question[:80]}", "game_date": None,
            "tool": "community_research", "kind": "community_research", "origin": answer.origin,
            "question": answer.question, "country_tag": answer.country_tag, "note_id": answer.note_id,
            "research_id": answer.research_id, "follow_up_of": answer.follow_up_of,
            "sources": sources, "search_entry_html": answer.search_entry_html,
            "searches": answer.searches, "estimated_usd": answer.estimated_usd,
        }
        try:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            with self.journal_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            log.exception("Nie można zapisać dziennika")


def _native(result: ResearchResult) -> bool:
    """Dopytanie w wątku po stronie dostawcy (OpenAI ``previous_response_id``)."""
    return result.usage.get("thread") == "native"


def _notify(callback: Callable[[], None] | None) -> None:
    if callback is None:
        return
    try:
        callback()
    except Exception:  # noqa: BLE001 - linijka postępu nie może przerwać pytania
        log.exception("Powiadomienie o wyszukiwaniu nie powiodło się")


def _usd(usage: dict[str, Any]) -> float:
    value = usage.get("estimated_usd")
    return float(value) if isinstance(value, (int, float)) else 0.0


# --------------------------------------------------------------------------- domyślna konfiguracja

def default_paths(kb: KnowledgeBase | None = None) -> tuple[Path, Path, Path]:
    """(folder pamięci, plik liczników, dziennik) w ``data_dir()``."""
    from eu4_supporter.config import data_dir
    root = data_dir()
    wiedza = kb.user_dir if kb is not None else root / "wiedza"
    return wiedza / CACHE_DIR, wiedza / USAGE_FILE, root / JOURNAL_FILE


def default_usage() -> SearchUsage:
    return SearchUsage(default_paths()[1])


def build_service(kb: KnowledgeBase | None, researcher: Researcher | None, *, journal: bool = True,
                  country_name: Callable[[str], str | None] | None = None,
                  verifier: NoteVerifier | None = None) -> CommunityService:
    """Serwis z domyślnymi ścieżkami, wersją zainstalowanej gry i weryfikatorem (klucze i pliki gry
    odczytywane leniwie, przy pierwszym sprawdzeniu)."""
    from eu4_supporter.knowledge.version import current_game_version
    cache_dir, usage_path, journal_path = default_paths(kb)
    version = kb.game_version if kb is not None else current_game_version()
    return CommunityService(
        researcher, kb=kb, cache=ResultCache(cache_dir), usage=SearchUsage(usage_path),
        journal_path=journal_path if journal else None, country_name=country_name, patch=version,
        verifier=verifier if verifier is not None else (
            NoteVerifier.from_config(game_version=version) if kb is not None else None),
    )
