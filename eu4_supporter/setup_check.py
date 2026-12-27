"""Czego brakuje, żeby Supporter zadziałał: gra, Tongs, klucze. Okno pierwszego startu: ``ui/welcome.py``."""

from __future__ import annotations

import json
import logging
import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from eu4_supporter import credentials
from eu4_supporter.community import credentials as community_credentials
from eu4_supporter.config import Settings, replace_file
from eu4_supporter.game.install import ENV_GAME_DIR, TONGS_SETTINGS, find_game_dir, read_tongs_settings

log = logging.getLogger("eu4_supporter.setup")

GAME_VERSION = "1.37.5"
MANAGER = "AnvilManager.exe"

GameState = Literal["ok", "missing", "old"]
AddonState = Literal["ok", "no_anvil", "no_tongs", "off"]


@dataclass(frozen=True)
class SetupState:
    game: GameState
    game_dir: Path | None
    game_version: str        # "" gdy nieznana
    addon: AddonState
    main_key: bool
    voice_key: bool

    @property
    def ready(self) -> bool:
        """Czy da się zagrać z Supporterem. Bez klucza OpenAI się da: pisząc i bez rad graczy."""
        return self.game == "ok" and self.addon == "ok" and self.main_key


def check() -> SetupState:
    game_dir = find_game_dir()
    version = game_version(game_dir) if game_dir else ""
    game: GameState = "missing" if game_dir is None else "old" if version and not _same_version(version) else "ok"
    return SetupState(game, game_dir, version, addon_state(game_dir),
                      bool(credentials.load_api_key()) or credentials.has_cli_login(),
                      bool(community_credentials.load_key("openai")))


def _same_version(version: str) -> bool:
    return version == GAME_VERSION or version.startswith(GAME_VERSION + ".")


def game_version(game_dir: Path) -> str:
    """„1.37.5.0” z pliku launchera; "" gdy go nie ma albo wygląda inaczej."""
    try:
        raw = json.loads((game_dir / "launcher-settings.json").read_text(encoding="utf-8-sig")).get("rawVersion")
    except (OSError, ValueError, AttributeError):
        return ""
    match = re.fullmatch(r"v?(\d+(?:\.\d+)+)", str(raw or "").strip())
    return match[1] if match else ""


def addon_state(game_dir: Path | None) -> AddonState:
    if game_dir is None or not (game_dir / "version.dll").is_file() or not (game_dir / "anvil").is_dir():
        return "no_anvil"
    if not (game_dir / "anvil" / "plugins" / "tongs" / "plugin.toml").is_file():
        return "no_tongs"
    settings = read_tongs_settings(game_dir)
    return "ok" if settings.get("enabled") is True and settings.get("input") is True else "off"


def turn_on_tongs(game_dir: Path) -> bool:
    """Włącza odczyt gry i otwieranie okien (``enabled``, ``input``). Reszta ustawień gracza zostaje.

    Tylko po kliknięciu gracza. Dokumentacja Tongs wskazuje ten plik do ręcznej zmiany; działa od następnego
    startu gry. Pliku, którego nie umiemy przeczytać, nie ruszamy."""
    path = game_dir / TONGS_SETTINGS
    try:
        text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
        before = tomllib.loads(text)
        for name in ("enabled", "input"):
            line = re.compile(rf"^[ \t]*{name}[ \t]*=.*$", re.MULTILINE)
            # nowy wpis na początek: na końcu trafiłby do ostatniej [tabeli], gdyby jakaś była
            text = line.sub(f"{name} = true", text, count=1) if name in before else f"{name} = true\n{text}"
        after = tomllib.loads(text)
        if after != {**before, "enabled": True, "input": True}:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".supporter.tmp")
        tmp.write_text(text, encoding="utf-8")
        replace_file(tmp, path)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        log.exception("Nie można włączyć Tongs w %s", path)
        return False
    return True


# --------------------------------------------------------------------------- folder gry spoza Steam

def use_saved_game_dir() -> None:
    """Folder wskazany kiedyś przez gracza obowiązuje w całym programie (gra spoza Steam)."""
    saved = Settings.load().game_dir
    if saved and not os.environ.get(ENV_GAME_DIR):
        os.environ[ENV_GAME_DIR] = saved


def save_game_dir(folder: Path) -> bool:
    if not (folder / "eu4.exe").is_file():
        return False
    settings = Settings.load()
    settings.game_dir = str(folder)
    try:
        settings.save()
    except OSError:
        log.exception("Nie można zapisać folderu gry")
    os.environ[ENV_GAME_DIR] = str(folder)
    return True
