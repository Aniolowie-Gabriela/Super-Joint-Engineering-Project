"""Gdzie leży EU4 i jak gracz ustawił Tongs (tylko odczyt, nic tu nie zapisujemy)."""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

EU4_APP_ID = "236850"
GAME_FOLDER = "Europa Universalis IV"
ENV_GAME_DIR = "SUPPORTER_EU4_DIR"
TONGS_SETTINGS = Path("anvil") / "data" / "tongs" / "settings.toml"
TONGS_DEFAULTS: dict[str, Any] = {"enabled": False, "input": False}

SteamPathLookup = Callable[[], str | None]


def registry_steam_path() -> str | None:
    """HKCU\\Software\\Valve\\Steam\\SteamPath, or None off Windows / without Steam."""
    try:
        import winreg
    except ImportError:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            value, _ = winreg.QueryValueEx(key, "SteamPath")
    except OSError:
        return None
    return str(value) if value else None


def find_game_dir(
    env: Mapping[str, str] | None = None,
    steam_path: SteamPathLookup = registry_steam_path,
) -> Path | None:
    """EU4 install folder: $SUPPORTER_EU4_DIR first, then the Steam library that holds app 236850."""
    env = os.environ if env is None else env
    override = env.get(ENV_GAME_DIR, "").strip()
    if override:
        path = Path(override)
        return path if path.is_dir() else None
    root = steam_path()
    if not root:
        return None
    for library in steam_libraries(Path(root)):
        candidate = library / "steamapps" / "common" / GAME_FOLDER
        if candidate.is_dir():
            return candidate
    return None


def steam_libraries(steam_root: Path) -> list[Path]:
    """Libraries that list EU4 first, then the rest; the Steam root is always a library."""
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    with_eu4: list[Path] = []
    others: list[Path] = [steam_root]
    try:
        data = parse_vdf(vdf.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        data = {}
    folders = data.get("libraryfolders", {})
    if isinstance(folders, dict):
        for entry in folders.values():
            if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                continue
            apps = entry.get("apps")
            target = with_eu4 if isinstance(apps, dict) and EU4_APP_ID in apps else others
            target.append(Path(entry["path"]))
    seen: set[str] = set()
    ordered: list[Path] = []
    for path in with_eu4 + others:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            ordered.append(path)
    return ordered


_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


def parse_vdf(text: str) -> dict[str, Any]:
    """Minimal Valve KeyValues parser: quoted keys/values and nested braces."""
    root: dict[str, Any] = {}
    stack: list[dict[str, Any]] = [root]
    key: str | None = None
    for match in _VDF_TOKEN.finditer(text):
        quoted, brace = match.groups()
        if brace == "{":
            child: dict[str, Any] = {}
            stack[-1][key or ""] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        else:
            value = re.sub(r"\\(.)", r"\1", quoted)
            if key is None:
                key = value
            else:
                stack[-1][key] = value
                key = None
    return root


def read_tongs_settings(game_dir: Path) -> dict[str, Any]:
    """The player's Tongs settings (anvil/data/tongs/settings.toml) over the plugin defaults."""
    settings = dict(TONGS_DEFAULTS)
    try:
        with (game_dir / TONGS_SETTINGS).open("rb") as f:
            settings.update(tomllib.load(f))
    except (OSError, tomllib.TOMLDecodeError):
        pass
    return settings
