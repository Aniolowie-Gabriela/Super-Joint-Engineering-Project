"""Adapter bazy RAG (``eu4_supporter.rag``): kolejność baz, otwieranie, leniwe moduły, delegowanie,
``python -m eu4_supporter.rag status/build``. Bez gry, sieci i kluczy: mała baza powstaje w tmp
przez prawdziwy ``build_index`` ze sztucznego folderu gry."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import time
import types
from pathlib import Path

import pytest

from eu4_supporter.knowledge import version as version_module
from eu4_supporter.rag import RagIndex, RagUnavailable, is_game_file
from eu4_supporter.rag import __main__ as rag_cli
from eu4_supporter.rag import index as rag_index

REPO_ROOT = Path(__file__).resolve().parents[2]
BUILD_HINT = "python -m eu4_supporter.rag build"

COMMONWEALTH = """\
country_decisions = {
	form_the_commonwealth = {
		major = yes
		potential = {
			tag = POL
			NOT = { has_country_flag = formed_commonwealth }
		}
		allow = {
			adm_tech = 10
			is_at_war = no
			owns_core_province = 262
		}
		effect = {
			change_tag = PLC
			set_country_flag = formed_commonwealth
		}
		ai_will_do = { factor = 1 }
	}
}
"""
IDEAS = """\
aristocracy_ideas = {
	category = MIL
	start = { cavalry_power = 0.10 }
	bonus = { leader_land_shock = 1 }
	noble_resilience = { prestige = 1 }
}
"""


# ---------------------------------------------------------------------------- mała prawdziwa baza


def _fake_game(root: Path, raw_version: str = "v1.37.5.0") -> Path:
    game = root / "game"
    (game / "decisions").mkdir(parents=True)
    (game / "common" / "ideas").mkdir(parents=True)
    (game / "launcher-settings.json").write_text(
        json.dumps({"gameId": "eu4", "rawVersion": raw_version}), encoding="utf-8")
    (game / "decisions" / "TheCommonwealth.txt").write_text(COMMONWEALTH, encoding="utf-8")
    (game / "common" / "ideas" / "00_basic_ideas.txt").write_text(IDEAS, encoding="utf-8")
    return game


@pytest.fixture(scope="session")
def mini_db(tmp_path_factory) -> Path:
    """Prawdziwa minimalna baza z ``build_index`` (z rozszerzeniami, więc z tabelą ``game_version``)."""
    rag_index.mechanics()  # dopisuje folder modułów RAG na koniec sys.path
    import build_index

    root = tmp_path_factory.mktemp("rag-mini")
    coverage = build_index.build(_fake_game(root), root / "index", None, None, None, None)
    assert coverage["game_version"] == "1.37.5.0"
    return root / "index" / rag_index.DB_NAME


@pytest.fixture
def idx(mini_db) -> RagIndex:
    return RagIndex.open(game_version="1.37.5", candidates=[mini_db])


def _run_python(code: str, cwd: Path = REPO_ROOT) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONSTARTUP")}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, "-B", "-c", textwrap.dedent(code)], cwd=cwd, env=env,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


# ---------------------------------------------------------------------------- kolejność kandydatów


def test_candidates_env_supporter_only_that(tmp_path):
    db = tmp_path / "x.sqlite3"
    assert rag_index.default_db_candidates({"SUPPORTER_RAG_DB": str(db), "EU4_RAG_DB": "C:/inna.sqlite3"}) == [db]


def test_candidates_env_eu4_when_supporter_missing_or_blank(tmp_path):
    db = tmp_path / "y.sqlite3"
    assert rag_index.default_db_candidates({"EU4_RAG_DB": f"  {db}  "}) == [db]
    assert rag_index.default_db_candidates({"SUPPORTER_RAG_DB": "   ", "EU4_RAG_DB": str(db)}) == [db]


def test_candidates_env_folder_means_db_inside(tmp_path):
    assert rag_index.default_db_candidates({"EU4_RAG_DB": str(tmp_path)}) == [tmp_path / rag_index.DB_NAME]


def test_candidates_default_order_data_dir_then_repo(tmp_path):
    found = rag_index.default_db_candidates({})
    assert found[0] == tmp_path / "supporter-data" / "rag" / rag_index.DB_NAME  # conftest: SUPPORTER_DATA_DIR
    assert found[1:] == [rag_index.REPO_ROOT / folder / rag_index.DB_NAME for folder in rag_index.REPO_DBS]
    assert found[1].parent.name == "agent-v3"


def test_candidates_reads_os_environ(monkeypatch, tmp_path):
    monkeypatch.setenv("EU4_RAG_DB", str(tmp_path / "z.sqlite3"))
    monkeypatch.delenv("SUPPORTER_RAG_DB", raising=False)
    assert rag_index.default_db_candidates() == [tmp_path / "z.sqlite3"]


# ---------------------------------------------------------------------------- otwieranie


def test_open_missing_db_says_how_to_build(tmp_path):
    with pytest.raises(RagUnavailable) as err:
        RagIndex.open(game_version="1.37.5", candidates=[tmp_path / "brak.sqlite3", tmp_path])
    assert BUILD_HINT in str(err.value)
    assert "brak bazy" in str(err.value)
    assert RagIndex.try_open(game_version="1.37.5", candidates=[tmp_path / "brak.sqlite3"]) is None


def test_open_other_game_version_says_rebuild(mini_db):
    with pytest.raises(RagUnavailable) as err:
        RagIndex.open(game_version="1.38.0", candidates=[mini_db])
    message = str(err.value)
    assert "przebuduj" in message and BUILD_HINT in message
    assert "1.37.5" in message and "1.38.0" in message
    assert RagIndex.try_open(game_version="1.38.0", candidates=[mini_db]) is None


def test_open_db_without_game_version_table(tmp_path):
    db = tmp_path / rag_index.DB_NAME
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE record (id INTEGER PRIMARY KEY, json TEXT)")
    con.close()
    assert rag_index.db_game_version(db) is None
    with pytest.raises(RagUnavailable) as err:
        RagIndex.open(game_version="1.37.5", candidates=[db])
    assert "nieznanej" in str(err.value) and "przebuduj" in str(err.value)


@pytest.mark.parametrize("content", [b"to nie jest baza SQLite" * 50, b""])
def test_open_corrupted_or_empty_file(tmp_path, content):
    db = tmp_path / rag_index.DB_NAME
    db.write_bytes(content)
    assert rag_index.db_game_version(db) is None
    with pytest.raises(RagUnavailable):
        RagIndex.open(game_version="1.37.5", candidates=[db])
    assert RagIndex.try_open(game_version="1.37.5", candidates=[db]) is None
    assert db.read_bytes() == content  # tylko odczyt


def test_open_picks_first_matching_version(tmp_path, mini_db):
    old = tmp_path / "old" / rag_index.DB_NAME
    old.parent.mkdir()
    with sqlite3.connect(old) as con:
        con.execute("CREATE TABLE game_version (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT INTO game_version VALUES ('raw_version', 'v1.36.2.0')")
    con.close()
    opened = RagIndex.open(game_version="v1.37.5.0", candidates=[tmp_path / "nie-ma", old, mini_db])
    assert opened.db_path == mini_db and opened.game_version == "1.37.5"


def test_open_uses_env_and_installed_game_version(monkeypatch, mini_db):
    monkeypatch.setenv("SUPPORTER_RAG_DB", str(mini_db))
    monkeypatch.setattr(version_module, "current_game_version", lambda: "1.37.5")
    opened = RagIndex.open()
    assert opened.db_path == mini_db and opened.game_version == "1.37.5"
    monkeypatch.setattr(version_module, "current_game_version", lambda: "1.38.1")
    assert RagIndex.try_open() is None


def test_db_path_with_hash_and_percent_is_read_only(tmp_path, mini_db):
    """'#' w ścieżce nie może uciąć ``mode=ro`` (wtedy SQLite tworzył pusty plik obok)."""
    folder = tmp_path / "a#b %20c"
    folder.mkdir()
    db = folder / rag_index.DB_NAME
    shutil.copy(mini_db, db)
    assert rag_index.db_game_version(db) == "1.37.5"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a#b %20c"]
    assert rag_index.db_game_version(folder / "brak.sqlite3") is None
    assert not (folder / "brak.sqlite3").exists()


def test_try_open_swallows_unexpected_errors(monkeypatch, mini_db):
    def broken():
        raise RuntimeError("zepsute moduły")

    monkeypatch.setattr(rag_index, "mechanics", broken)
    assert RagIndex.try_open(game_version="1.37.5", candidates=[mini_db]) is None


def test_mechanics_missing_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_index, "MECHANICS_DIR", tmp_path / "brak")
    with pytest.raises(RagUnavailable):
        rag_index.mechanics()


# ---------------------------------------------------------------------------- leniwe moduły (podprocesy)


def test_import_supporter_does_not_load_rag_modules():
    proc = _run_python("""
        import json, sys
        import eu4_supporter, eu4_supporter.rag, eu4_supporter.rag.index
        from eu4_supporter.rag import RagIndex, RagUnavailable, is_game_file
        names = ("search", "retrieve", "tools", "conditions", "build_index", "interpret")
        print(json.dumps({"loaded": [n for n in names if n in sys.modules],
                          "mechanics_on_path": any(p.replace("\\\\", "/").endswith("sources/eu4/mechanics")
                                                   for p in sys.path)}))
    """)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout.strip().splitlines()[-1]) == {"loaded": [], "mechanics_on_path": False}


def test_mechanics_loads_from_mechanics_dir_appended_last():
    assert (REPO_ROOT / "tools").is_dir()  # folder tools/ w repo nie może zasłonić tools.py z mechanics
    proc = _run_python("""
        import json, sys
        from eu4_supporter.rag.index import MECHANICS_DIR, mechanics
        first = mechanics()
        second = mechanics()
        import tools
        print(json.dumps({"files": {n: m.__file__ for n, m in first.items()},
                          "same": all(first[n] is second[n] for n in first),
                          "tools_is_mechanics": tools is first["tools"],
                          "last": sys.path[-1] == str(MECHANICS_DIR),
                          "count": sys.path.count(str(MECHANICS_DIR)),
                          "repo_first": sys.path.index(str(MECHANICS_DIR)) > 0}))
    """)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    mechanics_dir = (REPO_ROOT / "sources" / "eu4" / "mechanics").resolve()
    assert set(data["files"]) == {"search", "retrieve", "tools", "conditions"}
    for name, file in data["files"].items():
        assert Path(file).resolve() == mechanics_dir / f"{name}.py"
    assert data["same"] and data["tools_is_mechanics"] and data["last"] and data["repo_first"]
    assert data["count"] == 1


def test_mechanics_rejects_shadowing_module(tmp_path):
    (tmp_path / "search.py").write_text("X = 1\n", encoding="utf-8")
    proc = _run_python(f"""
        import sys
        sys.path.insert(0, {str(tmp_path)!r})
        from eu4_supporter.rag.index import RagUnavailable, mechanics
        try:
            mechanics()
        except RagUnavailable as exc:
            print("ODRZUCONE", exc)
    """)
    assert proc.returncode == 0, proc.stderr
    assert "ODRZUCONE" in proc.stdout and "search" in proc.stdout


# ---------------------------------------------------------------------------- is_game_file


@pytest.mark.parametrize("record, expected", [
    ({"source_type": "game_script", "family": "decisions", "source_path": "decisions/TheCommonwealth.txt",
      "lines": [3, 156]}, True),
    ({"source_type": "game_history", "family": "history", "source_path": "history/countries/POL - Poland.txt",
      "lines": (1, 40)}, True),
    ({"source_type": "engine_parameter", "family": "common", "source_path": "common/defines.lua",
      "lines": [10, 10]}, True),
    ({"source_type": "game_script", "family": "decisions", "source_path": "decisions/X.txt", "lines": None}, False),
    ({"source_type": "game_script", "family": "decisions", "source_path": "decisions/X.txt"}, False),
    ({"source_type": "game_script", "family": "decisions", "source_path": "decisions/X.txt", "lines": [3]}, False),
    ({"source_type": "game_script", "family": "modifier_sources", "source_path": "common/ideas/00.txt",
      "lines": [3, 3]}, False),
    ({"source_type": "game_script", "family": "mission_series", "source_path": "missions/Pol.txt",
      "lines": [1, 90]}, False),
    ({"source_type": "wiki", "family": "wiki", "source_path": "https://eu4.paradoxwikis.com/Poland",
      "lines": None}, False),
    ({"source_type": "wiki", "family": "wiki", "source_path": "wiki/Poland", "lines": [1, 2]}, False),
    ({"source_type": "game_script", "family": "x", "source_path": "https://example.com/a", "lines": [1, 2]}, False),
    ({"source_type": "curated_strategy", "family": "strategy_notes", "source_path": "strategies-1.37.json",
      "lines": None}, False),
    ({"source_type": "game_script", "family": "decisions", "source_path": "", "lines": [1, 2]}, False),
    ({}, False),
])
def test_is_game_file(record, expected):
    assert is_game_file(record) is expected


# ---------------------------------------------------------------------------- delegowanie na małej bazie


def test_search_game_files_only_on_real_mini_db(idx):
    found = idx.search("form the commonwealth", 6, game_files_only=True)
    assert found and all(is_game_file(r) for r in found)
    top = next(r for r in found if r["source_path"] == "decisions/TheCommonwealth.txt")
    assert top["lines"] == [2, 18] and top["symbol"] == "form_the_commonwealth"
    assert len(idx.search("form the commonwealth", 1)) == 1


def test_symbol_record_and_bad_identifiers(idx):
    found = idx.symbol("form_the_commonwealth")
    assert [r["source_path"] for r in found] == ["decisions/TheCommonwealth.txt"]
    assert idx.symbol("form_the_commonwealth", family="missions") == []
    assert idx.symbol("zła nazwa!") == []
    assert idx.symbol("") == []
    chunk_id = found[0]["chunk_id"]
    assert idx.record(chunk_id)["chunk_id"] == chunk_id
    assert idx.record("") is None
    assert idx.record("game:nie/ma:tego:0") is None


def test_conditions_explanation_has_polish_report(idx):
    result = idx.conditions("form_the_commonwealth")
    assert result["mode"] == "explanation"
    assert "potential" in result["blocks"] and "allow" in result["blocks"]
    assert "Warunki wykonania (allow)" in result["report"] and "Technologia administracyjna" in result["report"]
    assert result["note"]
    evaluated = idx.conditions("form_the_commonwealth", {"tag": "POL", "adm_tech": 12})
    assert evaluated["mode"] == "evaluation" and isinstance(evaluated["report"], str) and evaluated["note"]
    assert "error" in idx.conditions("nie_ma_takiej_decyzji")


def test_tools_on_mini_db(idx):
    sources = idx.modifier_sources("cavalry_power")
    assert sources["modifier"] == "cavalry_power"
    assert sources["sources"][0]["source_path"] == "common/ideas/00_basic_ideas.txt"
    assert "error" in idx.mission_path("nie_ma_misji")
    assert "error" in idx.province("Kraków")  # mini baza nie ma mapy: komunikat zamiast wyjątku
    assert "error" in idx.province_route("Kraków", "Wilno")
    assert idx.why_connected("a", "b")["found"] is False


class _FakeTools(types.SimpleNamespace):
    pass


def test_choice_effects_without_function_returns_error(monkeypatch, mini_db):
    monkeypatch.setattr(rag_index, "mechanics", lambda: {"tools": _FakeTools()})
    result = RagIndex(mini_db, "1.37.5").choice_effects("ideas", ["aristocracy_ideas"])
    assert set(result) == {"error"} and "choice_effects" in result["error"]


def test_choice_effects_delegates_when_available(monkeypatch, mini_db):
    calls = []
    fake = _FakeTools(choice_effects=lambda db, kind, names: calls.append((db, kind, names)) or {"options": []})
    monkeypatch.setattr(rag_index, "mechanics", lambda: {"tools": fake})
    assert RagIndex(mini_db, "1.37.5").choice_effects("ideas", ["a", "b"]) == {"options": []}
    assert calls == [(mini_db, "ideas", ["a", "b"])]


def test_search_pool_and_filter_with_fake_retrieve(monkeypatch, mini_db):
    calls = []
    game = {"source_type": "game_script", "family": "decisions", "source_path": "decisions/a.txt", "lines": [1, 2]}
    wiki = {"source_type": "wiki", "family": "wiki", "source_path": "https://eu4.paradoxwikis.com/A", "lines": None}

    def hybrid_context(db, query, limit):
        calls.append(limit)
        return [wiki, game, wiki, game, game][:limit]

    monkeypatch.setattr(rag_index, "mechanics",
                        lambda: {"retrieve": types.SimpleNamespace(hybrid_context=hybrid_context)})
    index = RagIndex(mini_db, "1.37.5")
    assert index.search("q", 2, game_files_only=True) == [game, game]
    assert index.search("q", 2) == [wiki, game]
    assert index.search("q", 50, game_files_only=True) == [game, game, game]
    assert calls == [6, 2, 20]


# ---------------------------------------------------------------------------- python -m eu4_supporter.rag


def test_status_with_db(monkeypatch, capsys, mini_db):
    monkeypatch.setenv("SUPPORTER_RAG_DB", str(mini_db))
    monkeypatch.setattr(version_module, "current_game_version", lambda: "1.37.5")
    assert rag_cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Kolejność szukania bazy" in out and f"Używam {mini_db}" in out and "1.37.5" in out


def test_status_without_db(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("SUPPORTER_RAG_DB", str(tmp_path / "brak.sqlite3"))
    monkeypatch.setattr(version_module, "current_game_version", lambda: "1.37.5")
    assert rag_cli.main(["status"]) == 1
    out = capsys.readouterr().out
    assert "Supporter działa bez bazy RAG" in out and BUILD_HINT in out


class _FakeBuildIndex(types.ModuleType):
    """Atrapa ``build_index``: pisze bazę do wskazanego (nowego) folderu jak prawdziwy moduł."""

    def __init__(self, error: Exception | None = None, extensions: dict | None = None) -> None:
        super().__init__("build_index")
        self.calls: list[tuple] = []
        self.error = error
        self.extensions = extensions or {}

    def build(self, game, output, notes, rules=None, strategies=None, wiki=None, facts_game=None, extensions=True):
        self.calls.append((game, output, notes, rules, strategies, wiki))
        if output.exists():
            raise ValueError("Folder wyników już istnieje.")
        if self.error:
            raise self.error
        output.mkdir(parents=True)
        (output / rag_index.DB_NAME).write_text("nowa", encoding="utf-8")
        return {"chunks": 7, "game_version": "1.37.5.0", "extensions": self.extensions}


@pytest.fixture
def fake_build(monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))  # build dopisuje folder modułów; przywróć po teście

    def install(**kwargs) -> _FakeBuildIndex:
        fake = _FakeBuildIndex(**kwargs)
        monkeypatch.setitem(sys.modules, "build_index", fake)
        return fake

    return install


def test_build_replaces_old_folder_via_staging(fake_build, capsys, tmp_path):
    fake = fake_build()
    game = _fake_game(tmp_path)
    target = tmp_path / "rag"
    target.mkdir()
    (target / rag_index.DB_NAME).write_text("stara", encoding="utf-8")
    (target / "coverage.json").write_text("{}", encoding="utf-8")
    (tmp_path / "rag.new").mkdir()  # resztka przerwanej budowy (niekompletna)
    (tmp_path / "rag.new" / "smiec").write_text("x", encoding="utf-8")
    wiki = tmp_path / "wiki.jsonl"

    assert rag_cli.main(["build", "--game-dir", str(game), "--output", str(target), "--wiki-jsonl", str(wiki)]) == 0

    assert (target / rag_index.DB_NAME).read_text(encoding="utf-8") == "nowa"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["game", "rag"]  # bez .new i .old
    called_game, output, notes, rules, strategies, called_wiki = fake.calls[0]
    assert called_game == game and output == tmp_path / "rag.new" and called_wiki == wiki
    assert rules == rag_index.MECHANICS_DIR / "rules.json"
    out = capsys.readouterr().out
    assert "7 fragmentów" in out and "1.37.5.0" in out


def test_build_refuses_folder_with_foreign_files(fake_build, capsys, tmp_path):
    fake = fake_build()
    game = _fake_game(tmp_path)
    target = tmp_path / "moje"
    target.mkdir()
    (target / "wazne.txt").write_text("x", encoding="utf-8")
    assert rag_cli.main(["build", "--game-dir", str(game), "--output", str(target)]) == 2
    assert (target / "wazne.txt").read_text(encoding="utf-8") == "x" and fake.calls == []
    assert "pliki spoza bazy" in capsys.readouterr().out


def test_build_refuses_game_folder(fake_build, capsys, tmp_path):
    fake = fake_build()
    game = _fake_game(tmp_path)
    for output in (game, game / "decisions", tmp_path):
        assert rag_cli.main(["build", "--game-dir", str(game), "--output", str(output)]) == 2
    assert fake.calls == [] and (game / "decisions" / "TheCommonwealth.txt").is_file()
    assert "folder gry" in capsys.readouterr().out


def test_build_with_failed_extensions_keeps_complete_old_base(fake_build, capsys, tmp_path):
    fake_build(extensions={"script_terms": {"records": 3}, "ref_graph": {"error": "KeyError: x"},
                           "extract_map": {"error": "OSError: y"}})
    game = _fake_game(tmp_path)
    target = tmp_path / "rag"
    target.mkdir()
    (target / rag_index.DB_NAME).write_text("stara", encoding="utf-8")
    assert rag_cli.main(["build", "--game-dir", str(game), "--output", str(target)]) == 1
    assert (target / rag_index.DB_NAME).read_text(encoding="utf-8") == "stara"
    assert not (tmp_path / "rag.new").exists()
    assert "Rozszerzenia z błędem: ref_graph, extract_map" in capsys.readouterr().out


def test_build_with_failed_extensions_and_no_old_base_installs_it(fake_build, capsys, tmp_path):
    fake_build(extensions={"ref_graph": {"error": "KeyError: x"}})
    game = _fake_game(tmp_path)
    target = tmp_path / "rag"
    assert rag_cli.main(["build", "--game-dir", str(game), "--output", str(target)]) == 0
    assert (target / rag_index.DB_NAME).read_text(encoding="utf-8") == "nowa"
    assert "Rozszerzenia z błędem: ref_graph" in capsys.readouterr().out


def test_interrupted_swap_restores_old_base_before_building(fake_build, capsys, tmp_path):
    fake_build(error=RuntimeError("przerwane"))  # nietypowy wyjątek (nie OSError/ValueError)
    game = _fake_game(tmp_path)
    target = tmp_path / "rag"
    (tmp_path / "rag.old").mkdir()  # proces padł między rename(target→old) a rename(new→target)
    (tmp_path / "rag.old" / rag_index.DB_NAME).write_text("stara", encoding="utf-8")
    assert rag_cli.main(["build", "--game-dir", str(game), "--output", str(target)]) == 1
    assert (target / rag_index.DB_NAME).read_text(encoding="utf-8") == "stara"  # wróciła, a błąd jej nie ruszył
    out = capsys.readouterr().out
    assert "Przywróciłem poprzednią bazę" in out and "przerwane" in out


def test_build_default_target_in_data_dir(fake_build, capsys, tmp_path):
    fake_build()
    assert rag_cli.main(["build", "--game-dir", str(_fake_game(tmp_path))]) == 0
    db = tmp_path / "supporter-data" / "rag" / rag_index.DB_NAME
    assert db.read_text(encoding="utf-8") == "nowa"
    assert "Rozszerzenia z błędem" not in capsys.readouterr().out


def test_build_failure_keeps_old_db(fake_build, capsys, tmp_path):
    fake_build(error=ValueError("Wskaż katalog instalacji Europa Universalis IV."))
    target = tmp_path / "rag"
    target.mkdir()
    (target / rag_index.DB_NAME).write_text("stara", encoding="utf-8")
    assert rag_cli.main(["build", "--game-dir", str(_fake_game(tmp_path)), "--output", str(target)]) == 1
    assert (target / rag_index.DB_NAME).read_text(encoding="utf-8") == "stara"
    assert not (tmp_path / "rag.new").exists()
    assert "Nie udało się zbudować bazy" in capsys.readouterr().out


def test_build_swap_failure_restores_old_db(fake_build, monkeypatch, capsys, tmp_path):
    fake_build()
    target = tmp_path / "rag"
    target.mkdir()
    (target / rag_index.DB_NAME).write_text("stara", encoding="utf-8")
    staging = tmp_path / "rag.new"
    original = Path.rename

    def rename(self, new):
        if self == staging:
            raise PermissionError("plik w użyciu")
        return original(self, new)

    monkeypatch.setattr(Path, "rename", rename)
    assert rag_cli.main(["build", "--game-dir", str(_fake_game(tmp_path)), "--output", str(target)]) == 1
    assert (target / rag_index.DB_NAME).read_text(encoding="utf-8") == "stara"
    assert (staging / rag_index.DB_NAME).read_text(encoding="utf-8") == "nowa"
    assert "Zamknij Supportera" in capsys.readouterr().out


def test_build_without_game(fake_build, monkeypatch, capsys):
    fake = fake_build()
    from eu4_supporter.game import install

    monkeypatch.setattr(install, "find_game_dir", lambda: None)
    assert rag_cli.main(["build"]) == 2
    assert fake.calls == []
    assert "Nie znalazłem gry" in capsys.readouterr().out


# ---------------------------------------------------------------------------- pełna baza (opcjonalnie)


@pytest.mark.skipif(not os.environ.get("EU4_RAG_DB") or not Path(os.environ["EU4_RAG_DB"]).is_file(),
                    reason="EU4_RAG_DB nie wskazuje pełnej bazy RAG")
def test_full_db_commonwealth_conditions():
    started = time.monotonic()
    index = RagIndex.open(game_version="1.37.5", candidates=[Path(os.environ["EU4_RAG_DB"])])
    assert index.game_version == "1.37.5"
    found = index.search("warunki utworzenia Rzeczypospolitej", game_files_only=True)
    elapsed = time.monotonic() - started
    assert "decisions/TheCommonwealth.txt" in [r["source_path"] for r in found]
    assert all(is_game_file(r) for r in found)
    assert elapsed < 3.0
