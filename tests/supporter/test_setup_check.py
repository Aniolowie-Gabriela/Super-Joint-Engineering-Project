"""Co jest gotowe do gry, a czego brakuje (bez prawdziwej gry i prawdziwych kluczy)."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from eu4_supporter import credentials, setup_check
from eu4_supporter.community import credentials as community_credentials
from eu4_supporter.config import Settings


@pytest.fixture(autouse=True)
def nothing_real(monkeypatch, tmp_path, fake_keyring):
    monkeypatch.setattr(credentials, "keyring", fake_keyring)
    monkeypatch.setattr(credentials, "has_cli_login", lambda: False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path / "dane"))
    monkeypatch.setenv(setup_check.ENV_GAME_DIR, str(tmp_path / "gra"))


@pytest.fixture
def game(tmp_path: Path) -> Path:
    folder = tmp_path / "gra"
    folder.mkdir()
    (folder / "eu4.exe").touch()
    (folder / "launcher-settings.json").write_text(json.dumps({"rawVersion": "v1.37.5.0"}), encoding="utf-8")
    return folder


def add_anvil(game: Path) -> None:
    (game / "version.dll").touch()
    (game / "anvil").mkdir()


def add_tongs(game: Path, settings: str | None = None) -> Path:
    (game / "anvil" / "plugins" / "tongs").mkdir(parents=True)
    (game / "anvil" / "plugins" / "tongs" / "plugin.toml").touch()
    path = game / setup_check.TONGS_SETTINGS
    if settings is not None:
        path.parent.mkdir(parents=True)
        path.write_text(settings, encoding="utf-8")
    return path


def test_every_missing_thing_is_named_in_turn(game):
    assert setup_check.check().addon == "no_anvil"
    add_anvil(game)
    assert setup_check.check().addon == "no_tongs"
    add_tongs(game)
    assert setup_check.check().addon == "off"
    assert setup_check.turn_on_tongs(game)
    state = setup_check.check()
    assert (state.game, state.addon, state.main_key, state.ready) == ("ok", "ok", False, False)
    credentials.save_api_key("sk-ant-" + "a" * 60)
    assert setup_check.check().ready and not setup_check.check().voice_key
    community_credentials.save_key("openai", "sk-" + "b" * 40)
    assert setup_check.check().voice_key


def test_no_game_at_all():
    state = setup_check.check()
    assert (state.game, state.game_dir, state.addon) == ("missing", None, "no_anvil")


@pytest.mark.parametrize("raw, state", [("v1.37.5.0", "ok"), ("1.37.5", "ok"), ("v1.37.50", "old"), ("v1.36.2.0", "old"),
                                        ("coś innego", "ok"), (None, "ok")])
def test_only_a_known_other_version_is_a_problem(game, raw, state):
    (game / "launcher-settings.json").write_text(json.dumps({"rawVersion": raw}), encoding="utf-8")
    assert setup_check.check().game == state


@pytest.mark.parametrize("text", ["", "enabled = false\ninput = false\n", "journal = false\n", "  enabled=false # po co\n",
                                  "enabled = true\n", "journal = false\n[okno]\nenabled = false\n"])
def test_turning_tongs_on_keeps_the_other_settings(game, text):
    add_anvil(game)
    path = add_tongs(game, text)
    assert setup_check.turn_on_tongs(game)
    assert tomllib.loads(path.read_text(encoding="utf-8")) == {**tomllib.loads(text), "enabled": True, "input": True}
    assert setup_check.check().addon == "ok"
    assert [f.name for f in path.parent.iterdir()] == ["settings.toml"]


def test_a_settings_file_that_cannot_be_read_is_left_alone(game):
    add_anvil(game)
    path = add_tongs(game, "enabled = = tak")
    assert not setup_check.turn_on_tongs(game)
    assert path.read_text(encoding="utf-8") == "enabled = = tak"


def test_folder_chosen_by_the_player_is_remembered(monkeypatch, tmp_path):
    other = tmp_path / "gog"
    other.mkdir()
    assert not setup_check.save_game_dir(other)   # nie ma w nim gry
    (other / "eu4.exe").touch()
    monkeypatch.delenv(setup_check.ENV_GAME_DIR)
    assert setup_check.save_game_dir(other)
    monkeypatch.delenv(setup_check.ENV_GAME_DIR)
    assert Settings.load().game_dir == str(other)
    setup_check.use_saved_game_dir()
    assert setup_check.check().game_dir == other


def test_environment_wins_over_the_remembered_folder(monkeypatch, tmp_path):
    Settings(game_dir=str(tmp_path / "stary")).save()
    monkeypatch.setenv(setup_check.ENV_GAME_DIR, str(tmp_path / "nowy"))
    setup_check.use_saved_game_dir()
    assert setup_check.os.environ[setup_check.ENV_GAME_DIR] == str(tmp_path / "nowy")
