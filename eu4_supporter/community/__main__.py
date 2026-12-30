"""Polecenia badacza społeczności (PowerShell, w folderze Supportera):

    python -m eu4_supporter.community setup openai|gemini   wpisanie klucza (znaków nie widać)
    python -m eu4_supporter.community check [openai|gemini] jedno małe, prawdziwe wyszukiwanie
    python -m eu4_supporter.community ask "pytanie" [--country POL] [--fresh]   najpierw pamięć, potem wyszukiwanie
    python -m eu4_supporter.community forget gemini|openai  usunięcie klucza z Menedżera poświadczeń
    python -m eu4_supporter.community harvest --country POL --topics "rywale,idee" [--max-searches 40] [--dry-run]
                                                         rady na zapas do notatek (z budżetem wyszukiwań)
    python -m eu4_supporter.community verify [--note ID] [--again] [--dry-run]
                                                         sprawdzenie zapisanych rad w plikach gry
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import sys
from collections.abc import Callable, Sequence

from eu4_supporter.community import credentials
from eu4_supporter.community.base import CommunityError, ResearchResult
from eu4_supporter.community.researcher import CommunityResearcher
from eu4_supporter.community.service import CommunityService
from eu4_supporter.community.verify import correction_section
from eu4_supporter.knowledge.store import SHELF_ADVICE, STATUS_UNCHECKED

log = logging.getLogger("eu4_supporter.community.cli")

CHECK_QUESTION = "Poland opening rivals 1444"
KEY_PAGES = {
    "gemini": "https://aistudio.google.com/apikey (Google AI Studio, przycisk „Create API key”)",
    "openai": "https://platform.openai.com/api-keys (przycisk „Create new secret key”)",
}

make_researcher: Callable[[Sequence[str] | None], CommunityResearcher] = (
    lambda names: CommunityResearcher.from_config(names)
)
"""Podmieniane w testach."""


def _default_service() -> CommunityService:
    from eu4_supporter.community.service import build_service
    from eu4_supporter.community.tools import has_any_key
    from eu4_supporter.knowledge.store import KnowledgeBase
    researcher = CommunityResearcher.from_config() if has_any_key() else None
    return build_service(KnowledgeBase.open_default(), researcher, journal=False, country_name=country_name_for)


make_service: Callable[[], CommunityService] = lambda: _default_service()  # noqa: E731
"""Podmieniane w testach."""


def record_usage(result: ResearchResult | CommunityError) -> None:
    """Płatne zapytanie z ``check`` też liczy się do dziennego limitu wyszukiwań (``ask`` liczy
    serwis), także „BRAK” po wyszukiwaniach."""
    from eu4_supporter.community.service import default_usage
    try:
        usage = default_usage()
        if isinstance(result, CommunityError):
            usage.record_error(result)
        else:
            usage.record(result)
    except OSError:
        log.exception("Nie można zapisać liczników wyszukiwań")


def _out(text: str = "") -> None:
    print(text, flush=True)


def country_name_for(tag: str) -> str | None:
    """Angielska nazwa kraju z plików gry (tylko odczyt), gdy gra jest zainstalowana."""
    try:
        from eu4_supporter.game.files import GameFiles
        from eu4_supporter.game.install import find_game_dir
        game_dir = find_game_dir()
        return GameFiles(game_dir).country_name(tag) if game_dir else None
    except Exception:  # noqa: BLE001 - nazwa jest tylko podpowiedzią dla wyszukiwarki
        log.info("Brak nazwy kraju dla %s z plików gry", tag)
        return None


# --------------------------------------------------------------------------- setup / forget

def cmd_setup(provider: str) -> int:
    label = credentials.LABELS[provider]
    _out(f"Klucz {label} utworzysz na stronie: {KEY_PAGES[provider]}")
    key = getpass.getpass(f"Wklej klucz {label} i naciśnij Enter (wpisywanych znaków nie widać): ").strip()
    if not key:
        _out("Klucz jest pusty. Uruchom polecenie jeszcze raz.")
        return 1
    if not credentials.looks_like_key(provider, key):
        _out(f"To nie wygląda na klucz {label}. Skopiuj go jeszcze raz w całości i spróbuj ponownie.")
        return 1
    try:
        credentials.save_key(provider, key)
    except Exception as exc:  # noqa: BLE001 - keyring może rzucić różne błędy systemowe
        log.warning("Zapis klucza %s nie powiódł się: %s", provider, type(exc).__name__)
        _out("Nie udało się zapisać klucza w Menedżerze poświadczeń Windows. Spróbuj jeszcze raz.")
        return 1
    _out(f"Zapisałem klucz {label}. Sprawdź go: python -m eu4_supporter.community check {provider}")
    return 0


def cmd_forget(provider: str) -> int:
    label = credentials.LABELS[provider]
    removed = credentials.delete_key(provider)
    _out(f"Usunąłem klucz {label} z Menedżera poświadczeń." if removed else f"Nie było zapisanego klucza {label}.")
    return 0


# --------------------------------------------------------------------------- check / ask

async def run_check(researcher: CommunityResearcher) -> tuple[bool, str]:
    try:
        result = await researcher.research(CHECK_QUESTION, country_tag="POL", country_name="Poland")
    except CommunityError as exc:
        record_usage(exc)
        return False, f"Błąd: {exc.message_pl}"
    record_usage(result)
    lines = [f"OK: {result.provider} / {result.model}, źródeł: {len(result.sources)}"]
    lines += [f"  {n}. {s.title}" for n, s in enumerate(result.sources[:2], 1)]
    return True, "\n".join(lines)


def cmd_check(provider: str | None) -> int:
    _out("Sprawdzam jednym małym wyszukiwaniem (to kosztuje grosze albo mieści się w darmowym limicie)…")
    ok, message = asyncio.run(run_check(make_researcher([provider] if provider else None)))
    _out(message)
    return 0 if ok else 1


def format_answer(result: ResearchResult) -> str:
    lines = [result.summary_pl.strip(), ""]
    if result.patch_note:
        lines.append(f"Patch: {result.patch_note}")
    if result.sources:
        lines.append("Źródła:")
        for number, source in enumerate(result.sources, 1):
            mark = " (link tymczasowy)" if source.redirect else ""
            lines.append(f"  {number}. {source.title} — {source.url}{mark}")
    else:
        lines.append("Źródła: brak, traktuj rady ostrożnie.")
    cost = result.usage.get("estimated_usd")
    tail = f"({result.provider} / {result.model}"
    tail += f", szacunkowy koszt ok. {cost:.4f} USD)" if isinstance(cost, (int, float)) else ")"
    lines.append(tail)
    return "\n".join(lines)


async def run_ask(service: CommunityService, question: str, country: str | None, *,
                  fresh: bool = False) -> tuple[bool, str]:
    """Ta sama droga co w grze: pamięć, potem płatne wyszukiwanie (liczniki, limit dzienny,
    ponowna próba, notatka). Nowa rada drukowana w pełnej postaci, z pamięci jak dla modelu."""
    # w konsoli pętla kończy się zaraz po odpowiedzi, więc nowa notatka jest sprawdzana od razu
    answer = await service.ask(question, country, force_fresh=fresh, journal=False, verify="inline")
    if answer.is_error:
        return False, f"Błąd: {answer.text}"
    if answer.origin in ("fresh", "weak") and answer.result is not None:
        text = format_answer(answer.result)
        if answer.note_saved:
            text += f"\nZapisałem w notatkach (id: {answer.note_id})."
            note = service.kb.get(answer.note_id) if service.kb is not None and answer.note_id else None
            if note is not None:
                text += f"\nNotatka: {note.label(service.patch)}"
                fix = correction_section(note.body)
                if fix:
                    text += "\n" + fix
        return True, text
    return True, answer.text


def _ask_service() -> CommunityService:
    from eu4_supporter.community.service import build_service
    from eu4_supporter.knowledge.store import KnowledgeBase
    # bez klucza badacz i tak odpowie „brak klucza” dopiero wtedy, gdy pamięć nic nie ma
    return build_service(KnowledgeBase.open_default(), make_researcher(None), journal=False,
                         country_name=lambda tag: country_name_for(tag))


make_ask_service: Callable[[], CommunityService] = lambda: _ask_service()  # noqa: E731
"""Podmieniane w testach."""


def cmd_ask(question: str, country: str | None, fresh: bool = False) -> int:
    tag = country.strip().upper() if country and country.strip() else None
    _out("Szukam rad graczy (najpierw w pamięci)…")
    ok, message = asyncio.run(run_ask(make_ask_service(), question, tag, fresh=fresh))
    _out(message)
    return 0 if ok else 1


# --------------------------------------------------------------------------- verify

def notes_to_verify(service: CommunityService, note_id: str | None, *, again: bool = False) -> list[str]:
    """Rady graczy z obecnej wersji gry, jeszcze niesprawdzone (``again``: także sprawdzone)."""
    if service.kb is None:
        return []
    if note_id:
        return [note_id] if service.kb.get(note_id) is not None else []
    return [n.id for n in service.kb.notes()
            if n.shelf == SHELF_ADVICE and n.is_current(service.patch)
            and (again or n.status == STATUS_UNCHECKED   # także te sprawdzone dawniej, bez podziału na rodzaje zdań
                 and all("type" not in claim for claim in n.verification.get("claims") or ()))]


async def run_verify(service: CommunityService, ids: Sequence[str]) -> list[str]:
    lines = []
    for note_id in ids:
        note = await service.verify_note(note_id)
        if note is None:
            lines.append(f"  [bez zmian] {note_id} (brak klucza, plików gry albo błąd modelu; szczegóły w logu)")
            continue
        counts = note.verification.get("counts", {})
        lines.append(f"  {note.label(service.patch)} {note.title} "
                     f"({', '.join(f'{name} {n}' for name, n in counts.items())})")
    return lines


def cmd_verify(note_id: str | None, dry_run: bool, again: bool) -> int:
    service = make_service()
    ids = notes_to_verify(service, note_id, again=again)
    if not ids:
        _out("Nie ma rad graczy do sprawdzenia w plikach gry.")
        return 0 if not note_id else 1
    if dry_run:
        _out(f"Do sprawdzenia w plikach gry: {len(ids)} notatek (zwykle 0,02–0,04 USD każda):")
        for nid in ids:
            _out(f"  {nid}")
        return 0
    _out(f"Sprawdzam {len(ids)} notatek w plikach gry (zwykle 0,02–0,04 USD każda)…")
    for line in asyncio.run(run_verify(service, ids)):
        _out(line)
    return 0


# --------------------------------------------------------------------------- harvest

def cmd_harvest(country: str, topics: str, max_searches: int, dry_run: bool) -> int:
    from eu4_supporter.community.harvest import format_report, run_harvest
    tag = country.strip().upper()
    names = [t.strip() for t in topics.split(",") if t.strip()]
    if len(tag) != 3 or not tag.isalpha() or not names:
        _out("Podaj tag kraju (np. POL) i tematy po przecinku, np. --topics \"rywale,idee\".")
        return 1
    if max_searches < 1:
        _out("--max-searches musi być co najmniej 1.")
        return 1
    service = make_service()
    if dry_run:
        _out("Próba bez kosztów: sprawdzam tylko pamięć.")
    else:
        _out(f"Zbieram rady graczy dla {tag}, najwyżej {max_searches} wyszukiwań w sieci…")
    report = asyncio.run(run_harvest(service, tag, names, max_searches=max_searches, dry_run=dry_run, out=_out))
    _out(format_report(report, dry_run=dry_run))
    return 1 if report.errors and not (report.notes_saved or report.cache_hits) else 0


# --------------------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m eu4_supporter.community",
                                     description="Rady graczy EU4 z sieci (OpenAI, zapasowo Gemini)")
    sub = parser.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("setup", help="zapisz klucz OpenAI (domyślny) albo Gemini (zapasowy)")
    setup.add_argument("provider", choices=credentials.PROVIDERS)
    check = sub.add_parser("check", help="sprawdź klucz jednym małym wyszukiwaniem")
    check.add_argument("provider", nargs="?", choices=credentials.PROVIDERS)
    ask = sub.add_parser("ask", help="zapytaj, co radzą gracze")
    ask.add_argument("question", help='pytanie w cudzysłowie, np. "jakich rywali wybrać"')
    ask.add_argument("--country", help="tag kraju, np. POL")
    ask.add_argument("--fresh", action="store_true", help="pomiń pamięć i wyszukaj od nowa (kosztuje)")
    harvest = sub.add_parser("harvest", help="zbierz rady graczy do notatek (z budżetem wyszukiwań)")
    harvest.add_argument("--country", required=True, help="tag kraju, np. POL")
    harvest.add_argument("--topics", required=True, help='tematy po przecinku, np. "rywale,idee,otwarcie"')
    harvest.add_argument("--max-searches", type=int, default=40, help="najwyżej tyle wyszukiwań w sieci (domyślnie 40)")
    harvest.add_argument("--dry-run", action="store_true", help="pokaż pytania i trafienia w pamięć, bez kosztów")
    verify = sub.add_parser("verify", help="sprawdź zapisane rady graczy w plikach gry (tani model)")
    verify.add_argument("--note", help="id jednej notatki (domyślnie: wszystkie niesprawdzone rady graczy)")
    verify.add_argument("--again", action="store_true", help="sprawdź też notatki sprawdzone wcześniej")
    verify.add_argument("--dry-run", action="store_true", help="tylko pokaż, które notatki by sprawdził")
    forget = sub.add_parser("forget", help="usuń klucz z Menedżera poświadczeń")
    forget.add_argument("provider", choices=credentials.PROVIDERS)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure:
        try:
            reconfigure(errors="replace")  # tytuły wątków z emoji nie mogą wywrócić konsoli
        except (ValueError, OSError):
            pass
    args = build_parser().parse_args(argv)
    if args.command == "setup":
        return cmd_setup(args.provider)
    if args.command == "check":
        return cmd_check(args.provider)
    if args.command == "ask":
        return cmd_ask(args.question, args.country, args.fresh)
    if args.command == "harvest":
        return cmd_harvest(args.country, args.topics, args.max_searches, args.dry_run)
    if args.command == "verify":
        return cmd_verify(args.note, args.dry_run, args.again)
    return cmd_forget(args.provider)


if __name__ == "__main__":
    sys.exit(main())
