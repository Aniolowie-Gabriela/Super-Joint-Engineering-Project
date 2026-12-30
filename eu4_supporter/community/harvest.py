"""Zbieranie rad graczy na zapas: kilka pytań na temat, ta sama droga co w grze
(pamięć -> płatne wyszukiwanie -> notatka), z twardym budżetem wyszukiwań. Każda nowa notatka
jest od razu sprawdzana w plikach gry (``verify="inline"``; tani model, osobne liczniki).

    python -m eu4_supporter.community harvest --country POL --topics "rywale,idee,otwarcie" [--max-searches 40] [--dry-run]
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from eu4_supporter.community.cache import COUNTRY_WORDS
from eu4_supporter.community.service import SEARCHES_RESERVE, CommunityService, clean_tag
from eu4_supporter.community.subject import canonical_question, opening_year

log = logging.getLogger("eu4_supporter.community.harvest")

DEFAULT_MAX_SEARCHES = 40
STOP_KINDS = frozenset({"no_key", "bad_key", "quota"})

TOPIC_QUESTIONS: dict[str, tuple[str, ...]] = {
    "rywale": ("Kogo wybrać na rywali grając jako {pl} na start?", "{en} rivals and alliances in the early game"),
    "idee": ("Jakie grupy idei wybrać grając jako {pl} i w jakiej kolejności?",),
    "otwarcie": ("Jak zacząć grę jako {pl} w 1444, co zrobić w pierwszych latach?", "{en} opening guide 1444"),
    "unie": ("Jak zdobyć i utrzymać unię personalną grając jako {pl}?",),
    "rzeczpospolita": ("Jak i kiedy utworzyć Rzeczpospolitą grając jako {pl}?",),
    "sejm": ("Jak radzić sobie z sejmem grając jako {pl} (Rzeczpospolita)?",),
    "stany": ("Jak zarządzać stanami (szlachta, duchowieństwo, mieszczanie) grając jako {pl}?",),
    "doradcy": (),
    "misje": ("Które misje robić najpierw grając jako {pl}?",),
}
TOPIC_SUBJECTS: dict[str, tuple[str, ...]] = {
    "rywale": ("rival",), "sojusze": ("ally",), "idee": ("ideas",),
    "doradcy": ("advisor:adm", "advisor:dip", "advisor:mil"),
}
"""Temat -> rzeczy z gry (``subject.py``), o które gra spyta tak samo; zebrana rada trafia od razu."""
GENERIC_QUESTION = "Co radzą doświadczeni gracze w temacie „{topic}” grając jako {pl}?"


def build_questions(tag: str, topics: Sequence[str], *, english_name: str | None = None) -> list[tuple[str, str]]:
    """(temat, pytanie): 1–2 pytania na temat, z nazwą kraju (po polsku i po angielsku)."""
    pl, en = COUNTRY_WORDS.get(tag, (None, None))
    en = english_name or en or tag
    pl = pl or en
    out: list[tuple[str, str]] = []
    for raw in topics:
        topic = raw.strip().lower()
        if not topic:
            continue
        out += [(topic, str(canonical_question(about, pl))) for about in TOPIC_SUBJECTS.get(topic, ())]
        templates = TOPIC_QUESTIONS.get(topic, () if topic in TOPIC_SUBJECTS else (GENERIC_QUESTION,))
        for template in templates[:2]:
            out.append((topic, template.format(pl=pl, en=en, topic=topic)))
    return list(dict.fromkeys(out))


def subject_of(topic: str, question: str, country: str) -> str | None:
    """Rzecz z gry, której dotyczy pytanie z ``build_questions``."""
    return next((a for a in TOPIC_SUBJECTS.get(topic, ()) if canonical_question(a, country) == question), None)


@dataclass
class HarvestReport:
    asked: int = 0
    cache_hits: int = 0
    notes_saved: int = 0
    searches: int = 0
    usd: float = 0.0
    ungrounded: int = 0
    errors: list[str] = field(default_factory=list)
    skipped: int = 0
    stop_reason: str | None = None
    statuses: dict[str, int] = field(default_factory=dict)
    """Status sprawdzenia nowych notatek w plikach gry, np. {"sprawdzone w plikach": 2}."""


async def run_harvest(
    service: CommunityService, tag: str, topics: Sequence[str], *, max_searches: int = DEFAULT_MAX_SEARCHES,
    dry_run: bool = False, out: Callable[[str], None] = lambda _t: None,
) -> HarvestReport:
    """Zadaje pytania po kolei. Nie zaczyna płatnego pytania, gdy mogłoby przekroczyć budżet
    (najgorszy przypadek: ``SEARCHES_RESERVE`` wyszukiwań na zapytanie), a ponowna próba po
    odpowiedzi bez wyszukiwania idzie tylko wtedy, gdy też się mieści. Budżet jest twardy na tyle,
    na ile Gemini słucha polecenia o liczbie wyszukiwań (zmierzone: najwyżej o 1 ponad nie)."""
    tag = clean_tag(tag) or tag.strip().upper()
    report = HarvestReport()
    name = await asyncio.to_thread(service.country_name, tag)
    questions = build_questions(tag, topics, english_name=name)
    country = COUNTRY_WORDS.get(tag, (None,))[0] or name or tag
    for index, (topic, question) in enumerate(questions):
        about = subject_of(topic, question, country)
        year = opening_year(question)   # rada na start: odpowiedź z późnej gry jej nie zastąpi
        cached = await asyncio.to_thread(service.lookup_sync, question, tag, about, year)
        if cached is not None:
            report.cache_hits += 1
            out(f"  [pamięć] {question}")
            continue
        if dry_run:
            out(f"  [do zapytania] {question}")
            report.skipped += 1
            continue
        if report.searches + SEARCHES_RESERVE > max_searches:
            report.stop_reason = (f"Zatrzymałem się: budżet {max_searches} wyszukiwań "
                                  f"(zużyte {report.searches}).")
            report.skipped += len(questions) - index
            break
        checked = service.verify_usd
        answer = await service.ask(question, tag, force_fresh=True, topics=[topic], journal=False,
                                   search_budget=max_searches - report.searches, verify="inline", about=about,
                                   game_year=year)
        report.asked += 1
        report.searches += answer.searches
        report.usd += answer.estimated_usd + service.verify_usd - checked   # sprawdzenie bywa droższe niż wyszukiwanie
        if answer.origin == "refused":
            report.stop_reason = answer.text
            report.skipped += len(questions) - index - 1
            out(f"  [limit] {question}")
            break
        if answer.is_error:
            report.errors.append(answer.text)
            out(f"  [błąd] {question}: {answer.text}")
            if answer.extra.get("kind") in STOP_KINDS:  # następne pytania skończą się tak samo
                report.stop_reason = answer.text
                break
            continue
        if answer.origin == "ungrounded":
            report.ungrounded += 1
            out(f"  [bez źródeł, nie zapisałem] {question}")
            continue
        status = ""
        if answer.note_saved:
            report.notes_saved += 1
            note = service.kb.get(answer.note_id) if service.kb is not None and answer.note_id else None
            if note is not None:
                report.statuses[note.status] = report.statuses.get(note.status, 0) + 1
                status = f", {note.status}"
        mark = "notatka" if answer.note_saved else "tylko pamięć (słabe źródła)"
        out(f"  [{mark}] {question} ({answer.searches} wyszuk.{status})")
    return report


def format_report(report: HarvestReport, *, dry_run: bool = False) -> str:
    if dry_run:
        return (f"Próba bez kosztów: {report.cache_hits} pytań jest już w pamięci, "
                f"{report.skipped} trzeba by zadać.")
    lines = [
        f"Zadane pytania: {report.asked}, z pamięci: {report.cache_hits}, nowe notatki: {report.notes_saved}.",
        f"Wyszukiwania w sieci: {report.searches}, szacunkowy koszt: ok. {report.usd:.4f} USD.",
    ]
    if report.statuses:
        lines.append("Sprawdzenie w plikach gry: " + ", ".join(f"{k}: {v}" for k, v in sorted(report.statuses.items()))
                     + ".")
    if report.ungrounded:
        lines.append(f"Bez źródeł (nie zapisałem): {report.ungrounded}.")
    if report.errors:
        lines.append(f"Błędy: {len(report.errors)} (pierwszy: {report.errors[0]})")
    if report.stop_reason:
        lines.append(report.stop_reason)
    return "\n".join(lines)
