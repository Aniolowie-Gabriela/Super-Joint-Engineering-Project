"""``python -m eu4_supporter.rag build`` buduje bazę RAG z zainstalowanej gry (tylko odczyt plików gry)
w ``%LOCALAPPDATA%\\EU4 Supporter\\rag``; ``status`` pokazuje, której bazy Supporter użyje."""

from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

from eu4_supporter.rag.index import DB_NAME, MECHANICS_DIR, RagIndex, RagUnavailable, default_db_candidates


DB_FILES = frozenset({DB_NAME, "chunks.jsonl", "coverage.json", "semantic", "embedding-model",
                      f"{DB_NAME}-wal", f"{DB_NAME}-shm", f"{DB_NAME}-journal"})
"""Co może leżeć w folderze bazy; folderu z czymkolwiek innym budowa nie zastąpi."""


def _unsafe_target(target: Path, game_dir: Path) -> str | None:
    """Powód odmowy, gdy ``target`` nie jest folderem bazy (zastąpienie skasowałoby cudze pliki)."""
    game = game_dir.resolve()
    if target == game or target.is_relative_to(game) or game.is_relative_to(target):
        return f"{target} to folder gry albo jego część; wybierz inny folder bazy"
    if target.exists():
        if not target.is_dir():
            return f"{target} nie jest folderem"
        foreign = sorted(item.name for item in target.iterdir() if item.name not in DB_FILES)
        if foreign:
            return (f"w {target} są pliki spoza bazy ({', '.join(foreign[:5])}); "
                    "wskaż pusty folder albo folder poprzedniej bazy")
    return None


def _recover(target: Path, staging: Path, previous: Path) -> None:
    """Po przerwanej podmianie: brak bazy, a obok kompletna stara (.old) lub nowa (.new)."""
    if target.exists():
        for leftover in (staging, previous):
            shutil.rmtree(leftover, ignore_errors=True)
        return
    if previous.is_dir() and (previous / DB_NAME).is_file():
        previous.rename(target)
        print(f"Przywróciłem poprzednią bazę z {previous}.")
    elif staging.is_dir() and (staging / "coverage.json").is_file() and (staging / DB_NAME).is_file():
        staging.rename(target)
        print(f"Przeniosłem gotową bazę z {staging}.")
    for leftover in (staging, previous):
        shutil.rmtree(leftover, ignore_errors=True)


def build(game_dir: Path | None, output: Path | None, wiki: Path | None) -> int:
    from eu4_supporter.config import data_dir
    from eu4_supporter.game.install import find_game_dir

    game_dir = game_dir or find_game_dir()
    if game_dir is None:
        print("Nie znalazłem gry. Podaj folder przez --game-dir albo SUPPORTER_EU4_DIR.")
        return 2
    if not MECHANICS_DIR.is_dir():
        print(f"Brak modułów RAG w {MECHANICS_DIR}.")
        return 2
    target = (output or data_dir() / "rag").resolve()
    problem = _unsafe_target(target, Path(game_dir))
    if problem:
        print(f"Nie buduję: {problem}.")
        return 2
    staging = target.with_name(target.name + ".new")
    previous = target.with_name(target.name + ".old")
    try:
        _recover(target, staging, previous)  # resztki przerwanej budowy
    except OSError as exc:
        print(f"Nie mogę uporządkować resztek poprzedniej budowy obok {target}: {exc}. Zamknij Supportera.")
        return 1
    print(f"Buduję bazę z {game_dir} (zwykle 4–5 minut)…")
    started = time.monotonic()
    try:
        if str(MECHANICS_DIR) not in sys.path:
            sys.path.append(str(MECHANICS_DIR))
        import build_index  # moduł RAG; czyta pliki gry, pisze tylko do ``staging``

        coverage = build_index.build(
            game_dir, staging, MECHANICS_DIR.parent / "video-notes" / "chunks.jsonl", MECHANICS_DIR / "rules.json",
            MECHANICS_DIR.parent / "strategies-1.37.json", wiki)
    except Exception as exc:  # noqa: BLE001 - każdy błąd budowy: stara baza zostaje, gracz dostaje komunikat
        shutil.rmtree(staging, ignore_errors=True)
        print(f"Nie udało się zbudować bazy: {exc}. Poprzednia baza (jeśli była) zostaje bez zmian.")
        return 1
    failed = [name for name, log in coverage.get("extensions", {}).items() if "error" in log]
    if failed and (target / DB_NAME).is_file():
        shutil.rmtree(staging, ignore_errors=True)
        print(f"Rozszerzenia z błędem: {', '.join(failed)}. Zostawiam poprzednią, pełną bazę w {target}.")
        return 1
    # Stara baza znika dopiero, gdy nowa jest na miejscu; zajęty plik (otwarty Supporter) nie niszczy żadnej.
    try:
        if target.exists():
            target.rename(previous)
        staging.rename(target)
    except OSError as exc:
        try:
            if previous.exists() and not target.exists():
                previous.rename(target)
        except OSError:
            pass  # następna budowa przywróci .old (_recover)
        print(f"Nowa baza jest w {staging}, ale nie mogę podmienić {target}: {exc}. "
              "Zamknij Supportera i uruchom budowę ponownie.")
        return 1
    shutil.rmtree(previous, ignore_errors=True)
    print(f"Gotowe w {time.monotonic() - started:.0f} s: {coverage['chunks']} fragmentów, gra "
          f"{coverage['game_version']}, baza {target / DB_NAME}. Uruchom Supportera ponownie, żeby jej użył.")
    if failed:
        print(f"Rozszerzenia z błędem: {', '.join(failed)} (szczegóły w coverage.json).")
    return 0


def status() -> int:
    print("Kolejność szukania bazy:", *(f"  {p}" for p in default_db_candidates()), sep="\n")
    try:
        index = RagIndex.open()
    except RagUnavailable as exc:
        print(f"Supporter działa bez bazy RAG: {exc}")
        return 1
    print(f"Używam {index.db_path} (gra {index.game_version}).")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m eu4_supporter.rag", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    make = sub.add_parser("build", help="zbuduj bazę z zainstalowanej gry")
    make.add_argument("--game-dir", type=Path)
    make.add_argument("--output", type=Path, help="folder bazy (domyślnie folder danych Supportera\\rag)")
    make.add_argument("--wiki-jsonl", type=Path, help="artykuły wiki z import_wiki.py --all")
    sub.add_parser("status", help="pokaż, której bazy Supporter użyje")
    args = parser.parse_args(argv)
    if args.command == "build":
        return build(args.game_dir, args.output, args.wiki_jsonl)
    return status()


if __name__ == "__main__":
    raise SystemExit(main())
