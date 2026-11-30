"""Read EU4 1.37.5's UI bindings and the active local shortcut profile."""

import ctypes
import json
import os
import re
from pathlib import Path
from time import time

from campaign_ui_driver import GameInputError


_GROUP = re.compile(r"\s*([\w.-]+)\s*=\s*\{([^{}]*)\}")
_ASSIGNMENT = re.compile(r'\s*"([^"\n]+)"\s*=\s*"([^"\n]*)"')
_GUI_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|#[^\n]*|[={}]|[\w.-]+|[^\s]', re.ASCII)
_KEYS = frozenset("0123456789,.'k") | {"f1"}
_INTERFACE = (
    "topbar", "countryview", "alerts", "outliner", "minimappanel", "speed_controls", "menubar",
    "provinceview", "mapicons", "macrobuild_mapicons",
    "countrycourtview", "countrygovernmentview", "countrydiplomacyview", "countryeconomyview",
    "countrytradeview", "countrytechnologyview", "countryideasview", "countrymissionsview",
    "countrydecisionsview", "countrystabilityview", "countryreligionview", "countrymilitaryview",
    "countrysubjectsview", "countryestatesview",
)


def _documents():
    if os.name == "nt":
        name = ctypes.create_unicode_buffer(260)
        # CSIDL_PERSONAL follows the account's Windows Documents redirection.
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, name) == 0 and name.value:
            return Path(name.value)
        raise ValueError("Documents")
    return Path.home() / "Documents"


def _user_directory(game_dir):
    try:
        override = (game_dir / "userdir.txt").read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        override = ""
    if override:
        return game_dir / Path(os.path.expandvars(override)).expanduser()
    return _documents() / "Paradox Interactive" / "Europa Universalis IV"


def _read_text(path):
    # EU4 GUI definitions use Windows-1252 alongside modern UTF-8 files.
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252")


def _profile_bindings(profile):
    result = {}
    text = re.sub(r"(?m)^\s*#[^\n]*", "", profile)
    cursor = 0
    for group in _GROUP.finditer(text):
        if text[cursor:group.start()].strip():
            raise ValueError("remaining profile text")
        cursor = group.end()
        name, body = group.groups()
        position = 0
        for assignment in _ASSIGNMENT.finditer(body):
            if body[position:assignment.start()].strip():
                raise ValueError(name)
            position = assignment.end()
            widget, shortcut = assignment.groups()
            action = name.casefold(), widget.casefold()
            if action in result:
                raise ValueError("duplicate profile action")
            result[action] = shortcut
        if body[position:].strip():
            raise ValueError(name)
    if text[cursor:].strip():
        raise ValueError("remaining profile text")
    return result


def _gui_bindings(text):
    result = {}
    stack = []
    tokens = (token.group() for token in _GUI_TOKEN.finditer(text))
    for token in tokens:
        if token.startswith("#") or len(token) > 1 and token.startswith('"'):
            continue
        if token == "{":
            stack.append({})
        elif token == "}":
            if not stack:
                raise ValueError("unbalanced GUI")
            widget = stack.pop()
            parent = stack[-1] if stack else {}
            if widget.get("name") and parent.get("name") and "shortcut" in widget:
                action = parent["name"].casefold(), widget["name"].casefold()
                result.setdefault(action, set()).add(widget["shortcut"])
        elif stack and token.lower() in ("name", "shortcut"):
            if next(tokens, None) != "=":
                raise ValueError(token)
            value = next(tokens, None)
            if value is None or value in ("{", "}", "="):
                raise ValueError(token)
            stack[-1][token.lower()] = value.strip('"')
    if stack:
        raise ValueError("unbalanced GUI")
    return result


class ShortcutProfile:
    def __init__(self, bindings):
        self.bindings = bindings

    @classmethod
    def read(cls, game_dir, started_ms):
        try:
            user_dir = _user_directory(game_dir)
            playset = json.loads((user_dir / "dlc_load.json").read_text(encoding="utf-8-sig"))
            if not isinstance(playset, dict) or playset.get("enabled_mods") != []:
                raise GameInputError("unsupported_mods", "Sprawdź skrót ręcznie. Luna przełącza zakładki w grze bez modów.")
            bindings = {}
            for name in _INTERFACE:
                path = game_dir / "interface" / (name + ".gui")
                for action, keys in _gui_bindings(_read_text(path)).items():
                    bindings.setdefault(action, set()).update(keys)
            profile = user_dir / "shortcuts.txt"
            try:
                stamp = profile.stat()
            except FileNotFoundError:
                return cls(bindings)
            # A profile edited while this game was already running may
            # disagree with its loaded bindings. Read and compare one file.
            if time() - started_ms / 1000 < 0 or stamp.st_mtime_ns // 1_000_000 > started_ms:
                raise GameInputError("shortcut_changed", "Skróty zmieniły się przy otwartej grze. Uruchom EU4 ponownie.")
            overrides = _profile_bindings(_read_text(profile))
            final = profile.stat()
            if (stamp.st_mtime_ns, stamp.st_size) != (final.st_mtime_ns, final.st_size):
                raise ValueError("shortcut profile changed")
            bindings.update((action, {key}) for action, key in overrides.items())
            return cls(bindings)
        except (OSError, UnicodeError, ValueError) as error:
            raise GameInputError("shortcut_unavailable", "Luna nie mogła potwierdzić skrótu. Otwórz zakładkę w grze.") from error

    def lookup(self, action):
        keys = {key.casefold() for key in self.bindings.get(action, set())}
        if len(keys) != 1 or not keys <= _KEYS:
            raise GameInputError("shortcut_unavailable", "Skrót tej zakładki jest nieobsługiwany. Otwórz ją w grze.")
        key, = keys
        conflicts = tuple(other for other, candidates in self.bindings.items()
                          if other != action and key in {candidate.casefold() for candidate in candidates})
        return key, conflicts
