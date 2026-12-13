"""Zbieracz wiedzy z r/eu4: najlepsze wątki -> krótkie notatki ``strategia`` w bazie wiedzy.

Dzięki temu większość pytań Supporter obsłuży z lokalnych notatek, bez czekania na sieć.

Zasady (warunki Reddit Data API i prywatność):
- notatka to własne streszczenie (szybki model), nie cytat; tekst przepisany dosłownie z wątku
  (60+ znaków z rzędu) odrzucamy;
- nie zapisujemy nazw użytkowników (klient Reddita ich nie przekazuje, wzmianki ``u/…`` są wycięte);
- źródłem jest permalink wątku; wątek, którego permalink już jest w notatce, pomijamy;
- tylko wpisy od patcha 1.35; pewność nigdy „pewne” (to rada graczy), przy sporze „do sprawdzenia”.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from eu4_supporter.contracts import ModelError
from eu4_supporter.knowledge.search import fold
from eu4_supporter.knowledge.store import (
    CONFIDENCES, MAX_BODY, MAX_TAG, MAX_TAGS, MAX_TITLE, MIN_TITLE, KnowledgeBase, KnowledgeError,
    normalize_tag,
)
from eu4_supporter.reddit.client import RedditClient, RedditError
from eu4_supporter.reddit.models import (
    PATCH_1_35, Post, Thread, day_of, is_reddit_url, normalize_url, patch_of, scrub,
)

log = logging.getLogger("eu4_supporter.reddit.harvest")

SOURCE_TAG = "reddit"
MIN_COMMENTS = 5
SEARCH_LIMIT = 25
THREAD_COMMENTS = 8
POST_CHARS = 1200
CONCURRENCY = 2
VERBATIM_WINDOW = 60
CHARS_PER_TOKEN = 3.5
FATAL = frozenset({"no_credentials", "bad_credentials", "forbidden", "rate_limited"})

COUNTRY_NAMES: dict[str, str] = {
    "POL": "Poland", "PLC": "Commonwealth", "LIT": "Lithuania", "TEU": "Teutonic Order", "PRU": "Prussia",
    "BRA": "Brandenburg", "HAB": "Austria", "BOH": "Bohemia", "HUN": "Hungary", "TUR": "Ottomans",
    "BYZ": "Byzantium", "MOS": "Muscovy", "RUS": "Russia", "NOV": "Novgorod", "SWE": "Sweden",
    "DAN": "Denmark", "NOR": "Norway", "SCA": "Scandinavia", "ENG": "England", "GBR": "Great Britain",
    "SCO": "Scotland", "FRA": "France", "BUR": "Burgundy", "HOL": "Holland", "NED": "Netherlands",
    "CAS": "Castile", "ARA": "Aragon", "SPA": "Spain", "POR": "Portugal", "VEN": "Venice", "MLO": "Milan",
    "NAP": "Naples", "PAP": "Papal States", "ITA": "Italy", "GER": "Germany", "HLR": "Holy Roman Empire",
    "MAM": "Mamluks", "TIM": "Timurids", "QAR": "Qara Qoyunlu", "PER": "Persia", "MUG": "Mughals",
    "BAH": "Bahmanis", "VIJ": "Vijayanagar", "MNG": "Ming", "QNG": "Qing", "JAP": "Japan", "KOR": "Korea",
    "MAJ": "Majapahit", "ETH": "Ethiopia", "MAL": "Mali", "INC": "Inca", "AZT": "Aztecs",
}
"""Nazwy z angielskiej lokalizacji gry dla częstych startów (zapytania na Reddicie są po angielsku)."""

TOPIC_QUERIES: dict[str, str] = {
    "rywale": "rivals", "idee": "idea groups", "otwarcie": "opening", "start": "opening",
    "doradcy": "advisors", "handel": "trade", "wojna": "war", "armia": "army", "sojusze": "alliances",
    "dyplomacja": "diplomacy", "religia": "religion", "kolonizacja": "colonization",
    "gospodarka": "economy", "budynki": "buildings", "misje": "missions", "reformy": "government reforms",
    "stany": "estates", "unia": "personal union", "sejm": "sejm", "technologia": "tech", "formowanie": "form",
}
"""Polskie tematy -> angielskie słowa do wyszukiwania. Nieznany temat idzie do zapytania tak, jak jest."""

DISTILL_SYSTEM = """\
Streszczasz wątek z r/eu4 (Europa Universalis IV, patch 1.35+) do krótkiej notatki dla gracza.
Pisz po polsku, własnymi słowami: nie cytuj i nie przepisuj zdań z wątku. Nie podawaj nazw \
użytkowników. Daj konkretną radę (co zrobić, kiedy, dlaczego) w 2-6 zdaniach, najwyżej 900 znaków. \
Liczby podawaj tylko, jeśli są w wątku. Jeśli komentarze się spierają, napisz krótko obie opcje \
i ustaw comments_agree na false. Jeśli wątek nie zawiera użytecznej rady na temat, ustaw useful na false."""

DISTILL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "useful": {"type": "boolean", "description": "czy wątek zawiera konkretną radę na ten temat"},
        "title": {"type": "string", "description": "krótki tytuł rady po polsku z nazwą kraju, 5-80 znaków"},
        "advice": {"type": "string", "description": "2-6 zdań rady po polsku, własnymi słowami, max 900 znaków"},
        "tags": {"type": "array", "items": {"type": "string"},
                 "description": "do 4 tematów po polsku jednym słowem, np. rywale, idee, handel"},
        "comments_agree": {"type": "boolean", "description": "false, gdy najlepsze komentarze się spierają"},
    },
    "required": ["useful", "title", "advice", "tags", "comments_agree"],
    "additionalProperties": False,
}


class JsonDecider(Protocol):
    async def decide_json(self, *, system: str, content: list[dict[str, Any]], schema: dict[str, Any]) -> dict[str, Any]: ...


@dataclass
class Candidate:
    post: Post
    topic: str


@dataclass
class HarvestReport:
    country: str
    country_name: str
    queries: list[str] = field(default_factory=list)
    picked: list[Candidate] = field(default_factory=list)
    threads_read: int = 0
    saved: int = 0
    merged: int = 0
    skipped_known: int = 0
    not_useful: int = 0
    rejected: int = 0
    errors: list[str] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    dry_run: bool = False
    stopped: str = ""  # komunikat, gdy zbieranie przerwano (np. limit Reddita)

    def summary_pl(self) -> str:
        if self.dry_run:
            lines = [f"Próba (nic nie zapisałem): {self.country_name} ({self.country}), "
                     f"wybrałbym {len(self.picked)} wątków, pominąłbym {self.skipped_known} znanych."]
            lines += [f"- [{c.topic}] {c.post.title} ({c.post.score} pkt) {c.post.permalink}" for c in self.picked]
            lines.append(f"Koszt pełnego zbierania: ok. {estimate_tokens_for(len(self.picked))} tokenów (szacunek).")
            return "\n".join(lines)
        lines = [
            f"Reddit, {self.country_name} ({self.country}): przeczytałem {self.threads_read} wątków, "
            f"nowe notatki: {self.saved}, uzupełnione: {self.merged}.",
        ]
        skipped = []
        if self.skipped_known:
            skipped.append(f"{self.skipped_known} już znanych")
        if self.not_useful:
            skipped.append(f"{self.not_useful} bez konkretnej rady")
        if self.rejected:
            skipped.append(f"{self.rejected} odrzuconych")
        if skipped:
            lines.append("Pominąłem: " + ", ".join(skipped) + ".")
        lines.append(f"Koszt: ok. {self.tokens_in + self.tokens_out} tokenów "
                     f"({self.tokens_in} wejście, {self.tokens_out} wyjście; szacunek).")
        if self.stopped:
            lines.append(f"Przerwałem: {self.stopped}")
        if self.errors:
            lines.append(f"Błędy przy {len(self.errors)} wątkach: {self.errors[0]}")
        return "\n".join(lines)


# --------------------------------------------------------------------------- pomocnicze

def estimate_tokens(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def estimate_tokens_for(threads: int) -> int:
    """Zgrubny koszt na wątek: system + ~8 komentarzy po 700 znaków + odpowiedź."""
    return threads * estimate_tokens(DISTILL_SYSTEM + "x" * 6500)


def parse_topics(raw: str | Iterable[str]) -> list[str]:
    items = raw.split(",") if isinstance(raw, str) else list(raw)
    return list(dict.fromkeys(t.strip() for t in items if t and t.strip()))


def country_name(tag: str, lookup: Callable[[str], str | None] | None = None) -> str:
    """Angielska nazwa kraju: wbudowana tabela, potem lokalizacja gry (``lookup``), na końcu tag."""
    tag = tag.strip().upper()
    if tag in COUNTRY_NAMES:
        return COUNTRY_NAMES[tag]
    if lookup is not None:
        try:
            found = lookup(tag)
        except Exception:  # noqa: BLE001 - brak gry nie może zatrzymać zbierania
            log.exception("Nie udało się odczytać nazwy kraju %s z plików gry", tag)
            found = None
        if found:
            return found
    return tag


def topic_query(name: str, topic: str) -> str:
    return f"{name} {TOPIC_QUERIES.get(fold(topic).strip(), topic)}"


def _squash(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", fold(text)))


def copies_source(advice: str, sources: Iterable[str], window: int = VERBATIM_WINDOW) -> bool:
    """Czy streszczenie zawiera dosłowny fragment (``window`` znaków) któregoś tekstu z wątku."""
    advice_flat = _squash(advice)
    for text in sources:
        flat = _squash(text)
        for start in range(0, max(1, len(flat) - window + 1)):  # co znak: krok > 1 przepuszczał kopie 60-74 zn.
            piece = flat[start:start + window]
            if len(piece) == window and piece in advice_flat:
                return True
    return False


def _lower_confidence(a: str, b: str) -> str:
    return max(a, b, key=CONFIDENCES.index)


def thread_content(thread: Thread, topic: str, name: str) -> str:
    post = thread.post
    lines = [f"Kraj: {name}. Temat: {topic}.", f"Tytuł wątku: {post.title}",
             f"Wynik {post.score}, {post.num_comments} komentarzy, {day_of(post.created_utc)}."]
    if post.selftext:
        lines.append(f"Treść posta: {post.selftext}")
    for i, comment in enumerate(thread.comments, 1):
        lines.append(f"Komentarz {i} ({comment.score} pkt): {comment.body}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- zbieranie

async def pick_threads(
    reddit: RedditClient, tag: str, name: str, topics: list[str], *, max_threads: int, known: set[str],
    report: HarvestReport,
) -> list[Candidate]:
    """Wyszukuje wątki dla każdego tematu i wybiera najlepsze (wynik + komentarze), na zmianę po tematach."""
    ranked: list[list[Candidate]] = []
    seen: set[str] = set()
    for topic in topics:
        query = topic_query(name, topic)
        report.queries.append(query)
        posts = await reddit.search(query, sort="relevance", time="all", limit=SEARCH_LIMIT, after_date=PATCH_1_35)
        per_topic = []
        for post in sorted(posts, key=lambda p: -(p.score + 2 * p.num_comments)):
            if post.id in seen or post.num_comments < MIN_COMMENTS:
                continue
            seen.add(post.id)
            if normalize_url(post.permalink) in known:
                report.skipped_known += 1
                continue
            per_topic.append(Candidate(post, topic))
        ranked.append(per_topic)
    picked: list[Candidate] = []
    depth = 0
    while len(picked) < max_threads and any(depth < len(r) for r in ranked):
        for per_topic in ranked:
            if depth < len(per_topic) and len(picked) < max_threads:
                picked.append(per_topic[depth])
        depth += 1
    return picked


def known_sources(kb: KnowledgeBase) -> set[str]:
    return {normalize_url(s.url) for note in kb.notes() for s in note.sources}


async def harvest(
    tag: str,
    topics: str | Iterable[str],
    *,
    reddit: RedditClient,
    model: JsonDecider | None,
    kb: KnowledgeBase,
    max_threads: int = 6,
    dry_run: bool = False,
    name_lookup: Callable[[str], str | None] | None = None,
    concurrency: int = CONCURRENCY,
) -> HarvestReport:
    """Zbiera rady z r/eu4 dla kraju i tematów do bazy wiedzy. Przy ``dry_run`` tylko wybiera wątki
    (bez czytania komentarzy, bez modelu, bez zapisu). Rzuca ``RedditError``, gdy Reddit w ogóle
    nie działa (brak danych, odmowa); błędy pojedynczych wątków trafiają do raportu."""
    tag = tag.strip().upper()
    topic_list = parse_topics(topics)
    if not topic_list:
        raise ValueError("brak tematów")
    name = country_name(tag, name_lookup)
    report = HarvestReport(country=tag, country_name=name, dry_run=dry_run)
    known = known_sources(kb)
    report.picked = await pick_threads(reddit, tag, name, topic_list, max_threads=max(1, max_threads),
                                       known=known, report=report)
    if dry_run or not report.picked:
        return report
    if model is None:
        raise ValueError("brak modelu do streszczania")

    semaphore = asyncio.Semaphore(max(1, concurrency))
    save_lock = asyncio.Lock()
    stop = asyncio.Event()

    async def one(candidate: Candidate) -> None:
        async with semaphore:
            if stop.is_set():
                return
            try:
                thread = await reddit.thread(candidate.post.id, top_comments=THREAD_COMMENTS, excerpt=POST_CHARS)
            except RedditError as exc:
                if exc.code in FATAL:
                    report.stopped = exc.message_pl
                    stop.set()
                else:
                    report.errors.append(exc.message_pl)
                return
            report.threads_read += 1
            content = thread_content(thread, candidate.topic, name)
            report.tokens_in += estimate_tokens(DISTILL_SYSTEM + content + json.dumps(DISTILL_SCHEMA))
            try:
                answer = await model.decide_json(system=DISTILL_SYSTEM,
                                                 content=[{"type": "text", "text": content}],
                                                 schema=DISTILL_SCHEMA)
            except ModelError as exc:
                report.errors.append(exc.message_pl)
                return
            report.tokens_out += estimate_tokens(json.dumps(answer, ensure_ascii=False))
            async with save_lock:
                await asyncio.to_thread(_save_note, kb, tag, candidate, thread, answer, report, known)

    await asyncio.gather(*(one(c) for c in report.picked))
    return report


def _separate_title(title: str, post_id: str) -> str:
    """Title of a separate note for this thread; the suffix always fits in MAX_TITLE (a 7-char
    Reddit id plus " (r/eu4 )" is 16 chars, more than the old fixed 12)."""
    suffix = f" (r/eu4 {post_id})"
    return f"{title[: MAX_TITLE - len(suffix)].rstrip()}{suffix}"


def _reddit_only(note: Any) -> bool:
    """Notatka w całości z Reddita (każde źródło na reddit.com), więc można do niej dopisać radę."""
    return bool(note.sources) and all(is_reddit_url(s.url) for s in note.sources)


def _save_note(
    kb: KnowledgeBase, tag: str, candidate: Candidate, thread: Thread, answer: dict[str, Any],
    report: HarvestReport, known: set[str],
) -> None:
    post = thread.post
    if not answer.get("useful"):
        report.not_useful += 1
        return
    advice = scrub(" ".join(str(answer.get("advice") or "").split()))
    title = " ".join(scrub(str(answer.get("title") or "")).split())[:MAX_TITLE].strip()
    if len(title) < MIN_TITLE or not advice:
        report.rejected += 1
        return
    if copies_source(advice, [post.selftext, *(c.body for c in thread.comments)]):
        log.info("Odrzucam streszczenie wątku %s: dosłowny fragment", post.id)
        report.rejected += 1
        return
    patch = patch_of(post.created_utc) or "1.34"
    footer = f"\n(Wątek r/eu4 z {day_of(post.created_utc)}, patch {patch}, {post.score} pkt, {post.num_comments} kom.)"
    confidence = "prawdopodobne" if answer.get("comments_agree") else "do sprawdzenia"
    tags = [tag, normalize_tag(candidate.topic), SOURCE_TAG]
    tags += [normalize_tag(str(t)) for t in (answer.get("tags") or []) if str(t).strip()]
    tags = [t for t in dict.fromkeys(tags) if t and len(t) <= MAX_TAG][:MAX_TAGS]
    source = {"title": post.title[:200], "url": post.permalink}

    body = advice[: MAX_BODY - len(footer)].rstrip() + footer
    existing = kb.find_by_title(title)
    if existing is not None and not _reddit_only(existing):
        # Nie mieszamy rady z Reddita z notatką z innych źródeł: `reddit clean` usuwa całe notatki
        # ze źródłem na Reddicie, więc po połączeniu zniknęłaby też rada z wiki albo gracza.
        title = _separate_title(title, post.id)
    elif existing is not None:
        combined = f"{existing.body.strip()}\n\n{advice}{footer}"
        if len(combined) <= MAX_BODY:
            body = combined
            confidence = _lower_confidence(confidence, existing.confidence)
        else:  # nie nadpisujemy starszej rady nowszą: osobna notatka
            title = _separate_title(title, post.id)
    try:
        result = kb.save(title=title, kind="strategia", body=body, tags=tags, sources=[source],
                         confidence=confidence, patch=patch)
    except KnowledgeError as exc:
        log.warning("Notatka z wątku %s odrzucona: %s", post.id, exc)
        report.rejected += 1
        return
    known.add(normalize_url(post.permalink))
    if result.created:
        report.saved += 1
    else:
        report.merged += 1
