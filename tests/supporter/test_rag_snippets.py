"""Fragmenty plików gry dla weryfikatora z bazy RAG (``rag_snippets``): atrapa indeksu, mały folder gry.

Baza wskazuje tylko plik i zakres linii; treść i numery linii muszą pochodzić z pliku gry. Jeden test
integracyjny na prawdziwej bazie i grze (pomijany bez ``EU4_RAG_DB``/``SUPPORTER_EU4_DIR``).
"""

from __future__ import annotations

import logging
import os
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from eu4_supporter.community.rag_snippets import CombinedSnippets, RagSnippets
from eu4_supporter.community.verify import (
    CONTEXT_LINES, MAX_BLOCK_LINES, MAX_OTHER_BLOCK_LINES, MAX_SNIPPETS_PER_CLAIM, SNIPPET_BUDGET, GameFileSnippets,
    NoteVerifier, Snippet,
)
from eu4_supporter.game.files import GameFiles
from tests.supporter.test_verify import game_dir

__all__ = ["game_dir"]  # fixture z test_verify


def rec(path: str, first: int, last: int, symbol: str = "", *, family: str = "decisions",
        source_type: str = "game_script", text: str = "tekst z bazy (nieużywany)") -> dict[str, Any]:
    return {"chunk_id": f"{path}:{first}", "title": symbol, "symbol": symbol, "family": family, "text": text,
            "source_path": path, "lines": [first, last], "source_type": source_type, "game_version": "1.37.5"}


class FakeIndex:
    """``symbol``/``search`` jak ``RagIndex``; zapisuje zapytania."""

    def __init__(self, symbols: dict[str, list[dict[str, Any]]] | None = None,
                 searches: dict[str, list[dict[str, Any]]] | None = None, *, fail: bool = False) -> None:
        self.symbols = symbols or {}
        self.searches = searches or {}
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def symbol(self, name: str, family: str | None = None) -> list[dict[str, Any]]:
        self.calls.append(("symbol", name))
        if self.fail:
            raise RuntimeError("baza uszkodzona")
        return list(self.symbols.get(name, []))

    def search(self, query: str, limit: int = 6, *, game_files_only: bool = False) -> list[dict[str, Any]]:
        self.calls.append(("search", query))
        assert game_files_only
        return list(self.searches.get(query, []))[:limit]


COMMONWEALTH = rec("decisions/TheCommonwealth.txt", 2, 15, "pol_commonwealth")


def size(snippets: list[Snippet]) -> int:
    return sum(len(s.render()) + 2 for s in snippets)


def no_overlaps(snippets: list[Snippet]) -> bool:
    return not any(a.overlaps(b) for a, b in combinations(snippets, 2))


def long_decision(game_dir: Path, *, at: int = 150, total: int = 200) -> Path:
    """``decisions/Long.txt``: blok ``long_decision`` od linii 1 do ``total + 2``, ``stability = 3`` w ``at``."""
    body = [f"\tfiller_{i} = yes" for i in range(2, total + 2)]
    body[at - 2] = "\tstability = 3"
    (game_dir / "decisions" / "Long.txt").write_text("long_decision = {\n" + "\n".join(body) + "\n}\n",
                                                     encoding="cp1252")
    return game_dir


# --------------------------------------------------------------------------- okna i linie

def test_lines_come_from_the_game_file_not_from_the_record(game_dir) -> None:
    index = FakeIndex({"pol_commonwealth": [rec("decisions/TheCommonwealth.txt", 2, 15, "pol_commonwealth",
                                                text="zupełnie inna treść")]})
    found = RagSnippets(index, GameFiles(game_dir)).gather([(1, ["pol_commonwealth", "adm_tech"])])
    assert [(s.path, s.start, s.end) for s in found] == [("decisions/TheCommonwealth.txt", 2, 15)]
    rendered = found[0].render().splitlines()
    assert any(line.startswith("8: ") and line.endswith("adm_tech = 10") for line in rendered)
    file_lines = (game_dir / "decisions" / "TheCommonwealth.txt").read_text(encoding="cp1252").splitlines()
    assert list(found[0].lines) == file_lines[1:15]
    assert "inna treść" not in found[0].render()


def test_long_block_is_cut_to_a_window_around_the_claim_words(game_dir) -> None:
    long_decision(game_dir, at=150)
    index = FakeIndex({"long_decision": [rec("decisions/Long.txt", 1, 202, "long_decision")]})
    found = RagSnippets(index, GameFiles(game_dir)).gather([(1, ["long_decision", "stability"])])
    window = next(s for s in found if s.covers("decisions/Long.txt", 150))
    assert window.end - window.start + 1 <= MAX_BLOCK_LINES
    assert (window.start, window.end) == (150 - CONTEXT_LINES, 150 + CONTEXT_LINES)
    assert any(line.startswith("150: ") and line.endswith("stability = 3") for line in window.render().splitlines())
    # nagłówek bloku osobno: sędzia widzi, której definicji dotyczy okno
    assert ("decisions/Long.txt", 1, 1) in {(s.path, s.start, s.end) for s in found}
    assert no_overlaps(found)


def test_without_claim_words_the_start_of_the_block_up_to_the_cap(game_dir) -> None:
    body = "\n".join(f"\tline_{i} = {i}" for i in range(200))
    (game_dir / "common" / "buildings" / "01_big.txt").write_text(f"big_building = {{\n\tcost = 7\n{body}\n}}\n",
                                                                  encoding="cp1252")
    index = FakeIndex({"big_building": [rec("common/buildings/01_big.txt", 1, 203, "big_building",
                                            family="buildings")]})
    found = RagSnippets(index, GameFiles(game_dir)).gather([(1, ["big_building", "nieobecne_slowo"])])
    assert [(s.start, s.end) for s in found] == [(1, MAX_OTHER_BLOCK_LINES)]
    assert "cost = 7" in found[0].render()


def test_identifiers_go_to_symbol_and_names_to_search(game_dir) -> None:
    index = FakeIndex({"pol_commonwealth": [COMMONWEALTH]},
                      {"Polish-Lithuanian Commonwealth": [COMMONWEALTH]})
    RagSnippets(index, GameFiles(game_dir)).gather([(1, ["Polish-Lithuanian Commonwealth", "pol_commonwealth"])])
    assert ("search", "Polish-Lithuanian Commonwealth") in index.calls
    assert ("symbol", "pol_commonwealth") in index.calls
    assert not any(kind == "search" and "pol_commonwealth" in query for kind, query in index.calls)


def test_records_that_are_not_game_file_fragments_are_ignored(game_dir) -> None:
    index = FakeIndex({"pol_commonwealth": [
        rec("https://eu4.paradoxwikis.com/Poland", 1, 2, "pol_commonwealth", source_type="wiki"),
        {**rec("decisions/TheCommonwealth.txt", 2, 15, "pol_commonwealth"), "lines": None},
        rec("decisions/TheCommonwealth.txt", 2, 15, "x", source_type="checked_game_rule"),
        rec("../poza_gra.txt", 1, 3, "pol_commonwealth"),
        rec("decisions/Brak.txt", 1, 3, "pol_commonwealth"),
    ]})
    assert RagSnippets(index, GameFiles(game_dir)).gather([(1, ["pol_commonwealth"])]) == []


def test_budget_and_snippets_per_claim_are_respected(game_dir) -> None:
    big = "".join(f"decision_{i} = {{\n\tallow = {{ adm_tech = {i} }}\n}}\n" for i in range(60))
    (game_dir / "decisions" / "big.txt").write_text(big, encoding="cp1252")
    records = [rec("decisions/big.txt", 3 * i + 1, 3 * i + 3, f"decision_{i}") for i in range(60)]
    index = FakeIndex(searches={"Many Decisions": records})
    snippets = RagSnippets(index, GameFiles(game_dir))
    found = snippets.gather([(1, ["Many Decisions"])])
    assert 0 < len(found) <= MAX_SNIPPETS_PER_CLAIM
    many = [(i, [f"Decision {i}"]) for i in range(1, 30)]
    index.searches.update({f"Decision {i}": [records[i]] for i in range(1, 30)})
    found = snippets.gather(many, budget=400)
    assert found and size(found) <= 400


def test_two_claims_on_one_block_do_not_repeat_lines_and_context_goes_first(game_dir) -> None:
    building = rec("common/buildings/00_buildings.txt", 1, 4, "marketplace", family="buildings")
    index = FakeIndex({"pol_commonwealth": [COMMONWEALTH], "marketplace": [building]},
                      {"Form Polish-Lithuanian Commonwealth": [COMMONWEALTH]})
    found = RagSnippets(index, GameFiles(game_dir)).gather(
        [(1, ["marketplace"]), (2, ["pol_commonwealth", "stability"]), (3, ["pol_commonwealth", "adm_tech"])],
        context=["Form Polish-Lithuanian Commonwealth"])
    assert (found[0].path, found[0].start) == ("decisions/TheCommonwealth.txt", 2)
    assert [s.path for s in found].count("decisions/TheCommonwealth.txt") == 1
    assert any(s.path == "common/buildings/00_buildings.txt" for s in found)
    assert no_overlaps(found)


# --------------------------------------------------------------------------- razem ze starym przeszukiwaniem

def test_combined_fills_the_rest_without_duplicates(game_dir) -> None:
    files = GameFiles(game_dir)
    index = FakeIndex({"pol_commonwealth": [COMMONWEALTH]})
    claims = [(1, ["Polish-Lithuanian Commonwealth", "pol_commonwealth"]), (2, ["marketplace"])]
    found = CombinedSnippets(RagSnippets(index, files), GameFileSnippets(files)).gather(claims)
    spans = [(s.path, s.start, s.end) for s in found]
    assert spans[0] == ("decisions/TheCommonwealth.txt", 2, 15)  # najpierw baza
    assert ("common/buildings/00_buildings.txt", 1, 4) in spans  # stare przeszukiwanie dopełnia
    assert spans[-1] == ("localisation/decisions_l_english.yml", 2, 2)  # lokalizacja na końcu
    assert no_overlaps(found) and size(found) <= SNIPPET_BUDGET
    small = CombinedSnippets(RagSnippets(index, files), GameFileSnippets(files)).gather(claims, budget=420)
    assert small and size(small) <= 420


def test_combined_uses_only_the_old_search_when_rag_fails(game_dir, caplog) -> None:
    files = GameFiles(game_dir)
    claims = [(1, ["Polish-Lithuanian Commonwealth", "adm_tech"]), (2, ["marketplace"])]
    with caplog.at_level(logging.ERROR, logger="eu4_supporter.community.rag_snippets"):
        found = CombinedSnippets(RagSnippets(FakeIndex(fail=True), files), GameFileSnippets(files)).gather(claims)
    assert found == GameFileSnippets(files).gather(claims)
    assert "bazy RAG" in caplog.text


def test_from_config_without_rag_db_keeps_the_old_search(game_dir, monkeypatch) -> None:
    from eu4_supporter.game import install
    from eu4_supporter.rag import RagIndex

    asked: list[dict[str, Any]] = []
    monkeypatch.setattr(install, "find_game_dir", lambda: game_dir)
    monkeypatch.setattr(RagIndex, "try_open", staticmethod(lambda **kw: asked.append(kw)))
    snippets = NoteVerifier.from_config(game_version="1.37.5")._snippets_factory()
    assert type(snippets) is GameFileSnippets and asked == [{"game_version": "1.37.5"}]

    monkeypatch.setattr(RagIndex, "try_open", staticmethod(lambda **kw: FakeIndex()))
    combined = NoteVerifier.from_config(game_version="1.37.5")._snippets_factory()
    assert isinstance(combined, CombinedSnippets) and isinstance(combined.fallback, GameFileSnippets)
    assert isinstance(combined.primary, RagSnippets) and combined.primary.files is combined.fallback.files

    monkeypatch.setattr(install, "find_game_dir", lambda: None)
    assert NoteVerifier.from_config(game_version="1.37.5")._snippets_factory() is None


# --------------------------------------------------------------------------- prawdziwa baza i gra

def _real() -> tuple[Any, Path] | None:
    db, game = os.environ.get("EU4_RAG_DB", ""), os.environ.get("SUPPORTER_EU4_DIR", "")
    if not db or not Path(db).is_file() or not game or not Path(game).is_dir():
        return None
    from eu4_supporter.rag import RagIndex
    index = RagIndex.try_open(game_version="1.37.5")
    return (index, Path(game)) if index is not None else None


@pytest.mark.skipif(_real() is None, reason="bez EU4_RAG_DB i SUPPORTER_EU4_DIR (baza 1.37.5 i gra)")
def test_real_commonwealth_claim_finds_the_decision() -> None:
    index, game = _real()  # type: ignore[misc]
    files = GameFiles(game)
    found = RagSnippets(index, files).gather(
        [(1, ["Polish-Lithuanian Commonwealth", "pol_commonwealth", "adm_tech"])],
        context=["Form Polish-Lithuanian Commonwealth"])
    decision = [s for s in found if s.path == "decisions/TheCommonwealth.txt"]
    assert decision and any(s.covers("decisions/TheCommonwealth.txt", 53) for s in decision)  # else = { adm_tech = 10 }
    lines = (game / "decisions" / "TheCommonwealth.txt").read_bytes().decode("cp1252").splitlines()
    for snippet in decision:
        assert list(snippet.lines) == lines[snippet.start - 1:snippet.end]
    assert size(found) <= SNIPPET_BUDGET
