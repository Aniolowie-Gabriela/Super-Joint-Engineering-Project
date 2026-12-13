"""Pomiar fragmentów dla weryfikatora rad: stare przeszukiwanie plików vs baza RAG vs oba razem.

Bez modeli i bez kosztów. Dla każdej „rady” z ``verify_rag_claims.json`` (twierdzenia + słowa tematu,
jak od modelu wyciągającego) woła ``gather`` z budżetem ``SNIPPET_BUDGET`` i sprawdza, czy któryś
fragment ``covers(oczekiwany plik, linia)``. Wypisuje tabelę: pokryte twierdzenia, znaki, czas.

Uruchom z katalogu projektu (gra i baza tylko do odczytu)::

    set SUPPORTER_EU4_DIR=K:\\...\\Europa Universalis IV
    set EU4_RAG_DB=...\\knowledge.sqlite3
    ...\\supporter-venv\\Scripts\\python.exe tools\\dev\\measure_verify_rag.py [--verbose] [--no-warmup]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eu4_supporter.community.rag_snippets import CombinedSnippets, RagSnippets  # noqa: E402
from eu4_supporter.community.verify import SNIPPET_BUDGET, GameFileSnippets  # noqa: E402
from eu4_supporter.game.files import GameFiles, decode  # noqa: E402
from eu4_supporter.game.install import find_game_dir  # noqa: E402
from eu4_supporter.rag import RagIndex  # noqa: E402

CLAIMS_FILE = Path(__file__).with_name("verify_rag_claims.json")


def check_expectations(data: dict, game_dir: Path) -> list[str]:
    """Kontrola zestawu: oczekiwana linia pliku zawiera ``text``."""
    problems = []
    for advice in data["advices"]:
        for claim in advice["claims"]:
            path = game_dir / claim["path"]
            try:
                lines = decode(path.read_bytes()).splitlines()
                line = lines[claim["line"] - 1]
            except (OSError, IndexError):
                problems.append(f"{claim['path']}:{claim['line']}: brak linii")
                continue
            if claim["text"] not in line:
                problems.append(f"{claim['path']}:{claim['line']}: {line.strip()!r} nie zawiera {claim['text']!r}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--claims", type=Path, default=CLAIMS_FILE)
    parser.add_argument("--verbose", action="store_true", help="wypisz brakujące twierdzenia i fragmenty")
    parser.add_argument("--no-warmup", action="store_true", help="bez rozgrzewki dysku (pierwszy wariant wolniejszy)")
    args = parser.parse_args()

    data = json.loads(args.claims.read_text(encoding="utf-8"))
    game_dir = find_game_dir()
    if game_dir is None:
        print("Brak folderu gry (SUPPORTER_EU4_DIR).")
        return 2
    index = RagIndex.try_open(game_version=data.get("game_version"))
    if index is None:
        print("Brak bazy RAG dla tej wersji gry (EU4_RAG_DB).")
        return 2
    problems = check_expectations(data, game_dir)
    if problems:
        print("Zestaw nie zgadza się z plikami gry:\n  " + "\n  ".join(problems))
        return 1
    files = GameFiles(game_dir)
    variants = {
        "GameFileSnippets (stare)": GameFileSnippets(files),
        "RagSnippets": RagSnippets(index, files),
        "CombinedSnippets": CombinedSnippets(RagSnippets(index, files), GameFileSnippets(files)),
    }
    if not args.no_warmup:  # pierwszy przebieg czyta wszystkie pliki z dysku; mierzymy przy ciepłej pamięci
        first = data["advices"][0]
        for snippets in variants.values():
            snippets.gather([(c["id"], c["keywords"]) for c in first["claims"]], context=first["context"])

    total = sum(len(a["claims"]) for a in data["advices"])
    rows = []
    for name, snippets in variants.items():
        covered, chars, count, seconds, missed = 0, 0, 0, 0.0, []
        for advice in data["advices"]:
            claims = [(c["id"], c["keywords"]) for c in advice["claims"]]
            started = time.perf_counter()
            found = snippets.gather(claims, budget=SNIPPET_BUDGET, context=advice["context"])
            seconds += time.perf_counter() - started
            chars += sum(len(s.render()) for s in found)
            count += len(found)
            for claim in advice["claims"]:
                if any(s.covers(claim["path"], claim["line"]) for s in found):
                    covered += 1
                else:
                    missed.append((advice["name"], claim, found))
        rows.append((name, covered, chars, count, seconds))
        if args.verbose and missed:
            print(f"\n== {name}: bez dowodu")
            for advice_name, claim, found in missed:
                print(f"  [{advice_name}] {claim['claim']} -> {claim['path']}:{claim['line']}")
                print("     pokazane: " + ", ".join(f"{s.path}:{s.start}-{s.end}" for s in found))

    print(f"\nTwierdzeń: {total} w {len(data['advices'])} radach; budżet {SNIPPET_BUDGET} znaków na radę;"
          f" baza {index.db_path} ({index.game_version}); gra {game_dir}")
    header = f"| {'wariant':<26} | {'pokryte':>9} | {'znaki':>7} | {'fragmenty':>9} | {'czas [s]':>8} | {'s/radę':>6} |"
    print(header)
    print("|" + "|".join("-" * (len(part)) for part in header.split("|")[1:-1]) + "|")
    for name, covered, chars, count, seconds in rows:
        print(f"| {name:<26} | {covered:>3}/{total:<3}   | {chars:>7} | {count:>9} | {seconds:>8.2f} |"
              f" {seconds / len(data['advices']):>6.2f} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
