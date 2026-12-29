from __future__ import annotations

from pathlib import Path

import pytest

from eu4_supporter.game import files as files_mod
from eu4_supporter.game.files import GameFileError, GameFiles, _share, index_event_blocks, normalize_relative
from eu4_supporter.game.install import find_game_dir, parse_vdf, read_tongs_settings, steam_libraries

EVENTS = """\
namespace = flavor_tst
# comment with { brace
country_event = {
	id = flavor_tst.5
	title = "flavor_tst.EVTNAME5" # } in a comment
	desc = "text with { brace"
	option = {
		name = "flavor_tst.EVTOPTA5"
		country_event = {
			id = flavor_tst.50
			days = 30
		}
	}
}

country_event =
{
	id = flavor_tst.50
	title = "flavor_tst.EVTNAME50"
}
"""


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode(encoding))
    return path


@pytest.fixture
def game(tmp_path: Path) -> Path:
    root = tmp_path / "Europa Universalis IV"
    write(root / "events" / "flavorTST.txt", EVENTS)
    write(root / "events" / "Other.txt", "province_event = {\n\tid = other.1\n}\n")
    write(root / "common" / "buildings" / "00_buildings.txt", "marketplace = {\n\tcost = 100\n\ttime = 12\n}\n")
    write(root / "common" / "countries" / "Poland.txt", 'leader_names = { "Kraków" Lwów }\n', "cp1252")
    write(root / "localisation" / "countries_l_english.yml", '\ufeffl_english:\n POL:0 "Poland"\n')
    write(root / "localisation" / "countries_l_german.yml", '\ufeffl_german:\n POL:0 "Polen"\n')
    write(root / "localisation" / "prov_names_l_english.yml", '\ufeffl_english:\n PROV262:0 "Krakow"\n')
    write(root / "gfx" / "secret.txt", "marketplace\n")
    write(root / "common" / "image.dds", "marketplace\n")
    write(root / "anvil" / "data" / "tongs" / "settings.toml", "enabled = true\ninput = true\n")
    return root


# --------------------------------------------------------------------------- paths

@pytest.mark.parametrize("bad", [
    "../x.txt", "events/../../anvil/anvil.toml", r"events\..\..\x.txt", "C:/Windows/win.ini",
    r"C:\Windows\win.ini", "/etc/passwd", "gfx/secret.txt", "anvil/data/tongs/settings.toml",
])
def test_unsafe_paths_are_refused(game: Path, bad: str) -> None:
    with pytest.raises(GameFileError):
        GameFiles(game).read(bad)


def test_normalize_relative() -> None:
    assert normalize_relative(r"common\buildings") == "common/buildings"
    assert normalize_relative("./events/") == "events/"
    assert normalize_relative("") == ""


def test_read_refuses_other_suffixes_and_missing_files(game: Path) -> None:
    with pytest.raises(GameFileError, match="only text files"):
        GameFiles(game).read("common/image.dds")
    with pytest.raises(GameFileError, match="no such file"):
        GameFiles(game).read("common/nope.txt")


# --------------------------------------------------------------------------- search / read

def test_search_substring_case_insensitive(game: Path) -> None:
    out = GameFiles(game).search("MARKETPLACE")
    assert out == "common/buildings/00_buildings.txt:1: marketplace = {"


def test_search_reads_windows_1252(game: Path) -> None:
    out = GameFiles(game).search("kraków", "common/")
    assert out.startswith("common/countries/Poland.txt:1:")
    assert "Lwów" in out


def test_search_regex_and_prefix(game: Path) -> None:
    gf = GameFiles(game)
    out = gf.search(r"^\s*id\s*=\s*flavor_tst\.\d+$", "events/", regex=True)
    assert out.splitlines() == [
        "events/flavorTST.txt:4: id = flavor_tst.5",
        "events/flavorTST.txt:10: id = flavor_tst.50",
        "events/flavorTST.txt:18: id = flavor_tst.50",
    ]
    with pytest.raises(GameFileError, match="bad regex"):
        gf.search("(", regex=True)


def test_search_localisation_english_only_by_default(game: Path) -> None:
    gf = GameFiles(game)
    assert "Polen" not in gf.search("POL:")
    assert "Poland" in gf.search("POL:")
    assert "Polen" in gf.search("POL:", "localisation/countries_l_german.yml")


def test_search_caps_results(game: Path) -> None:
    out = GameFiles(game).search("flavor_tst", max_results=2).splitlines()
    assert len(out) == 3
    assert out[-1].startswith("[showing 2 of ")


def test_one_noisy_file_does_not_hide_the_others(game: Path) -> None:
    write(game / "common" / "aaa" / "noise.txt", "zz_share = 15\n" * 200)
    write(game / "common" / "bbb" / "bonus.txt", "key = zz_share_level_0\nkey = zz_share_level_1\n")
    out = GameFiles(game).search("zz_share", "common", max_results=10).splitlines()
    assert sum("bbb/bonus.txt" in line for line in out[:-1]) == 2 and len(out) == 11
    assert out[-1].startswith("[showing 10 of 202 matches") and "common/aaa/noise.txt (192)" in out[-1]
    many = {f"plik{n}": 3 for n in range(50)}
    assert sum(_share(many, 30).values()) == 30 and max(_share(many, 30).values()) == 1
    assert _share({"a": 1, "b": 9}, 5) == {"a": 1, "b": 4}


def test_history_is_searched_only_on_request(game: Path) -> None:
    write(game / "history" / "provinces" / "262 - Krakow.txt", "marketplace = yes\n")
    gf = GameFiles(game)
    assert "history/" not in gf.search("marketplace")
    assert "history/provinces/262 - Krakow.txt:1" in gf.search("marketplace", "history")
    assert 'path_prefix "history"' in gf.search("zzz_nothing")


def test_search_keeps_file_order_across_batches(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files_mod, "READ_BATCH", 2)
    for n in range(9):
        write(game / "decisions" / f"{n}.txt", "needle\n")
    assert GameFiles(game).search("needle").splitlines() == [f"decisions/{n}.txt:1: needle" for n in range(9)]


def test_search_stops_when_it_takes_too_long(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files_mod, "SEARCH_SECONDS", -1.0)
    assert "narrow path_prefix" in GameFiles(game).search("marketplace")


def test_warm_up_leaves_nothing_to_index(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gf = GameFiles(game)
    gf.warm_up()
    monkeypatch.setattr(gf, "_texts", lambda _wanted: pytest.fail("spis wydarzeń liczony drugi raz"))
    assert "flavor_tst.5" in (gf.event_definition("flavor_tst.5") or "")


def test_search_scan_budget(game: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files_mod, "MAX_SCAN_BYTES", 10)
    assert "[stopped after" in GameFiles(game).search("marketplace")


def test_search_no_match_and_bad_prefix(game: Path) -> None:
    gf = GameFiles(game)
    assert gf.search("zzz_nothing").startswith("No matches for 'zzz_nothing'")
    with pytest.raises(GameFileError):
        gf.search("x", "../")


def test_read_numbered_lines(game: Path) -> None:
    out = GameFiles(game).read("common/buildings/00_buildings.txt", start_line=2, max_lines=1)
    assert out.splitlines() == [
        "common/buildings/00_buildings.txt lines 2-2 of 4",
        "2: \tcost = 100",
        "[more: start_line=3]",
    ]
    assert "past the end" in GameFiles(game).read("common/buildings/00_buildings.txt", start_line=99)


def test_run_tool_dispatch(game: Path) -> None:
    gf = GameFiles(game)
    assert "marketplace" in gf.run_tool("game_files_search", {"query": "marketplace"})
    assert "lines 1-4 of 4" in gf.run_tool("game_file_read", {"path": "common/buildings/00_buildings.txt"})


# --------------------------------------------------------------------------- events

def test_event_definition_takes_the_defining_block(game: Path) -> None:
    gf = GameFiles(game)
    five = gf.event_definition("flavor_tst.5")
    assert five is not None
    assert five.startswith("# events/flavorTST.txt\ncountry_event = {\n\tid = flavor_tst.5")
    assert "option = {" in five and five.rstrip().endswith("}")
    assert "EVTNAME50" not in five

    fifty = gf.event_definition("FLAVOR_TST.50")
    assert fifty is not None
    assert fifty.startswith("# events/flavorTST.txt\ncountry_event =\n{\n\tid = flavor_tst.50")
    assert "EVTNAME50" in fifty and "EVTNAME5\"" not in fifty

    assert gf.event_definition("flavor_tst.6") is None
    assert gf.event_definition("other.1") is not None


def test_event_definition_is_cached(game: Path) -> None:
    gf = GameFiles(game)
    first = gf.event_definition("flavor_tst.5")
    (game / "events" / "flavorTST.txt").unlink()
    assert gf.event_definition("flavor_tst.5") == first


def test_event_definition_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files_mod, "EVENT_BLOCK_CHARS", 30)
    write(tmp_path / "events" / "big.txt", "country_event = {\n\tid = big.1\n" + "\tx = 1\n" * 50 + "}\n")
    text = GameFiles(tmp_path).event_definition("big.1")
    assert text is not None and "[ucięto" in text


DIET = """country_event = {
\tid = diet.1
\toption = {
\t\tname = diet.1.a # ai_chance = { nie ten }
\t\tadd_prestige = 5
\t\tai_chance = {
\t\t\tfactor = 1
\t\t\tmodifier = { factor = 2 is_at_war = yes }
\t\t}
\t}
\toption = { name = "diet.1.b" add_prestige = 7 }
\toption = {
\t\tadd_country_modifier = { name = "diet.1.a" duration = 365 }
\t\tname = diet.1.c
\t\tadd_prestige = 9
\t}
}
"""


def test_event_definition_shows_what_the_player_can_pick(tmp_path: Path) -> None:
    write(tmp_path / "events" / "diet.txt", DIET)
    gf = GameFiles(tmp_path)
    whole = gf.event_definition("diet.1") or ""
    assert "factor" not in whole and "nie ten" in whole and all(f"add_prestige = {n}" in whole for n in (5, 7, 9))
    offered = gf.event_definition("diet.1", ["diet.1.a", "DIET.1.B"]) or ""
    assert "add_prestige = 5" in offered and "add_prestige = 7" in offered and "add_prestige = 9" not in offered
    assert "# option diet.1.c: not offered now" in offered and offered.count("{") - offered.count("nie ten") == offered.count("}") - 1
    assert gf.event_definition("diet.1", ["diet.1.a", "nieznana"]) == whole   # klucze z gry nie pasują: nic nie chowamy


def test_index_ignores_nested_ids() -> None:
    index = index_event_blocks("events/a.txt", EVENTS)
    assert set(index) == {"flavor_tst.5", "flavor_tst.50"}
    assert EVENTS[index["flavor_tst.50"].start:].startswith("country_event =\n{")


# --------------------------------------------------------------------------- localisation

def test_names_from_english_localisation(game: Path) -> None:
    gf = GameFiles(game)
    assert gf.country_name("POL") == "Poland"
    assert gf.country_name("pol") == "Poland"
    assert gf.province_name(262) == "Krakow"
    assert gf.province_name(1) is None


# --------------------------------------------------------------------------- install

def test_read_tongs_settings(game: Path, tmp_path: Path) -> None:
    assert read_tongs_settings(game) == {"enabled": True, "input": True}
    assert read_tongs_settings(tmp_path / "missing") == {"enabled": False, "input": False}
    write(tmp_path / "bad" / "anvil" / "data" / "tongs" / "settings.toml", "enabled = = 1")
    assert read_tongs_settings(tmp_path / "bad") == {"enabled": False, "input": False}


def test_find_game_dir_env_override(game: Path, tmp_path: Path) -> None:
    def no_steam() -> str | None:
        raise AssertionError("registry must not be read with the override set")

    assert find_game_dir({"SUPPORTER_EU4_DIR": str(game)}, no_steam) == game
    assert find_game_dir({"SUPPORTER_EU4_DIR": str(tmp_path / "nope")}, no_steam) is None


VDF = r'''
"libraryfolders"
{
	"0"
	{
		"path"		"%s"
		"apps"
		{
			"228980"		"1"
		}
	}
	"1"
	{
		"path"		"%s"
		"apps"
		{
			"236850"		"3578053324"
		}
	}
}
'''


def test_find_game_dir_through_steam_libraries(tmp_path: Path) -> None:
    steam = tmp_path / "Steam"
    library = tmp_path / "Library2"
    eu4 = library / "steamapps" / "common" / "Europa Universalis IV"
    eu4.mkdir(parents=True)
    escaped = [str(p).replace("\\", "\\\\") for p in (steam, library)]
    write(steam / "steamapps" / "libraryfolders.vdf", VDF % tuple(escaped))

    assert steam_libraries(steam)[0] == library
    assert find_game_dir({}, lambda: str(steam)) == eu4
    assert find_game_dir({}, lambda: None) is None
    assert find_game_dir({}, lambda: str(tmp_path / "no_steam")) is None


def test_find_game_dir_in_steam_root_without_vdf(tmp_path: Path) -> None:
    eu4 = tmp_path / "Steam" / "steamapps" / "common" / "Europa Universalis IV"
    eu4.mkdir(parents=True)
    assert find_game_dir({}, lambda: str(tmp_path / "Steam")) == eu4


def test_parse_vdf_unescapes() -> None:
    data = parse_vdf('"a" { "path" "D:\\\\Gry\\\\Steam" "n" { "k" "v" } }')
    assert data == {"a": {"path": "D:\\Gry\\Steam", "n": {"k": "v"}}}
