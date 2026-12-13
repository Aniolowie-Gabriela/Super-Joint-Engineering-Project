"""Polecenia Reddita dla gracza (PowerShell, w folderze Supportera):

    python -m eu4_supporter.reddit setup      wpisanie danych aplikacji Reddita (sekret nie jest widoczny)
    python -m eu4_supporter.reddit check      sprawdzenie, czy Reddit odpowiada
    python -m eu4_supporter.reddit harvest --country POL --topics "rywale,idee,otwarcie" [--max-threads 6] [--dry-run]
    python -m eu4_supporter.reddit forget     usunięcie danych Reddita z Menedżera poświadczeń
    python -m eu4_supporter.reddit clean      usunięcie notatek zebranych z Reddita
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from eu4_supporter.knowledge.store import KnowledgeBase, KnowledgeError, parse_note
from eu4_supporter.reddit import credentials as reddit_credentials
from eu4_supporter.reddit.client import MESSAGES, RedditClient, RedditError
from eu4_supporter.reddit.models import is_reddit_url

log = logging.getLogger("eu4_supporter.reddit.cli")

SETUP_DONE = "Zapisałem dane Reddita. Sprawdź je: python -m eu4_supporter.reddit check"
CHECK_OK = "OK: Reddit działa."
NO_CLAUDE = "Brak klucza Claude. Wklej go najpierw w oknie Supportera."


def _out(text: str) -> None:
    print(text, flush=True)


# --------------------------------------------------------------------------- setup / forget

def cmd_setup() -> int:
    _out("Dane znajdziesz na stronie https://www.reddit.com/prefs/apps (twoja aplikacja typu „script”).")
    client_id = input("Identyfikator aplikacji (napis pod nazwą aplikacji): ").strip()
    if not reddit_credentials.valid_client_id(client_id):
        _out("To nie wygląda na identyfikator aplikacji. Skopiuj napis spod nazwy aplikacji i spróbuj jeszcze raz.")
        return 1
    secret = getpass.getpass("Sekret aplikacji (pole „secret”; wpisywanych znaków nie widać): ").strip()
    if not secret:
        _out("Sekret jest pusty. Uruchom polecenie jeszcze raz.")
        return 1
    username = input("Twoja nazwa konta na Reddicie (bez u/): ").strip()
    if not reddit_credentials.valid_username(username):
        _out("To nie wygląda na nazwę konta Reddita. Uruchom polecenie jeszcze raz.")
        return 1
    try:
        reddit_credentials.save_credentials(client_id, secret, username)
    except Exception as exc:  # noqa: BLE001 - keyring może rzucić różne błędy systemowe
        log.warning("Zapis danych Reddita nie powiódł się: %s", type(exc).__name__)
        _out("Nie udało się zapisać danych w Menedżerze poświadczeń Windows. Spróbuj jeszcze raz.")
        return 1
    _out(SETUP_DONE)
    return 0


def cmd_forget() -> int:
    removed = reddit_credentials.delete_credentials()
    _out("Usunąłem dane Reddita z Menedżera poświadczeń." if removed else "Nie było zapisanych danych Reddita.")
    return 0


# --------------------------------------------------------------------------- check

async def run_check(client: RedditClient) -> str:
    try:
        await client.search("Poland", limit=1)
    except RedditError as exc:
        return f"Błąd: {exc.message_pl}"
    finally:
        await client.aclose()
    return CHECK_OK


def cmd_check() -> int:
    creds = reddit_credentials.load_credentials()
    if creds is None:
        _out(f"Błąd: {MESSAGES['no_credentials']}")
        return 1
    message = asyncio.run(run_check(RedditClient(creds)))
    _out(message)
    return 0 if message == CHECK_OK else 1


# --------------------------------------------------------------------------- harvest

def _game_name_lookup():
    """Angielska nazwa kraju z lokalizacji gry (tylko odczyt), gdy gra jest zainstalowana."""
    def lookup(tag: str) -> str | None:
        from eu4_supporter.game.files import GameFiles
        from eu4_supporter.game.install import find_game_dir
        game_dir = find_game_dir()
        return GameFiles(game_dir).country_name(tag) if game_dir else None
    return lookup


def _model():
    from eu4_supporter import credentials
    from eu4_supporter.agent.claude import ClaudeClient
    key = credentials.load_api_key()
    if key is None and not credentials.has_cli_login():
        return None
    return ClaudeClient(api_key=key)


async def run_harvest(args: argparse.Namespace, client: RedditClient, model, kb: KnowledgeBase) -> str:
    from eu4_supporter.reddit.harvest import harvest
    try:
        report = await harvest(args.country, args.topics, reddit=client, model=model, kb=kb,
                               max_threads=args.max_threads, dry_run=args.dry_run,
                               name_lookup=_game_name_lookup())
    except RedditError as exc:
        return f"Błąd: {exc.message_pl}"
    except ValueError:
        return 'Błąd: podaj co najmniej jeden temat, np. --topics "rywale,idee".'
    finally:
        await client.aclose()
        close = getattr(model, "close", None)
        if close:
            await close()
    return report.summary_pl()


def cmd_harvest(args: argparse.Namespace) -> int:
    creds = reddit_credentials.load_credentials()
    if creds is None:
        _out(f"Błąd: {MESSAGES['no_credentials']}")
        return 1
    model = None if args.dry_run else _model()
    if model is None and not args.dry_run:
        _out(NO_CLAUDE)
        return 1
    _out("Zbieram rady z r/eu4…")
    message = asyncio.run(run_harvest(args, RedditClient(creds), model, KnowledgeBase.open_default()))
    _out(message)
    return 1 if message.startswith("Błąd:") else 0


# --------------------------------------------------------------------------- clean

def reddit_note_files(folder: Path) -> list[Path]:
    """Własne notatki, które mają choć jedno źródło z Reddita (treść pochodna z Reddita)."""
    found = []
    for path in sorted(folder.glob("*.md")):
        try:
            note = parse_note(path.read_text(encoding="utf-8"), fallback_id=path.stem)
        except (OSError, UnicodeDecodeError, KnowledgeError):
            continue
        if any(is_reddit_url(s.url) for s in note.sources):
            found.append(path)
    return found


def cmd_clean() -> int:
    folder = KnowledgeBase.open_default().user_dir
    files = reddit_note_files(folder)
    if not files:
        _out("Nie ma notatek z Reddita.")
        return 0
    answer = input(f"Usunąć {len(files)} notatek z Reddita na zawsze? Wpisz TAK: ").strip()
    if answer.upper() != "TAK":
        _out("Nic nie usunąłem.")
        return 0
    for path in files:
        path.unlink(missing_ok=True)
    _out(f"Usunąłem {len(files)} notatek z Reddita.")
    return 0


# --------------------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m eu4_supporter.reddit", description="Reddit dla EU4 Supportera")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup", help="wpisz dane aplikacji Reddita")
    sub.add_parser("check", help="sprawdź, czy Reddit działa")
    harvest = sub.add_parser("harvest", help="zbierz rady z r/eu4 do notatek")
    harvest.add_argument("--country", required=True, help="tag kraju, np. POL")
    harvest.add_argument("--topics", required=True, help='tematy po przecinku, np. "rywale,idee,otwarcie"')
    harvest.add_argument("--max-threads", type=int, default=6, help="ile wątków najwyżej przeczytać (domyślnie 6)")
    harvest.add_argument("--dry-run", action="store_true", help="tylko pokaż, które wątki bym przeczytał")
    sub.add_parser("forget", help="usuń dane Reddita z Menedżera poświadczeń")
    sub.add_parser("clean", help="usuń notatki zebrane z Reddita")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "setup":
        return cmd_setup()
    if args.command == "check":
        return cmd_check()
    if args.command == "harvest":
        return cmd_harvest(args)
    if args.command == "forget":
        return cmd_forget()
    return cmd_clean()


if __name__ == "__main__":
    sys.exit(main())
