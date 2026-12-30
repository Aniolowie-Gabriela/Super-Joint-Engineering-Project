"""Ustawienia samego UI w ``data_dir()/ui.json`` (np. blokada myszy). Zepsuty plik → domyślne.

Ten sam plik czyta rdzeń: ``eu4_supporter.game.input_guard`` bierze z niego klucz ``mouse_lock``
przy każdym przejęciu myszy. Dlatego UI zapisuje dokładnie ten klucz i nie kasuje innych kluczy.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eu4_supporter.config import data_dir, replace_file, tester_mode
from eu4_supporter.ui import geometry

log = logging.getLogger("eu4_supporter.ui.settings")

MOUSE_LOCK_KEY = "mouse_lock"      # = input_guard.SETTING_KEY (sprawdza test)
LEGACY_MOUSE_LOCK_KEY = "lock_mouse"   # pierwsza wersja UI zapisywała pod tą nazwą
READ_ALOUD_KEY = "read_aloud"
SIZE_KEY = "size"
SAVE_TALKS_KEY = "save_talks"      # = talk_log.SETTING_KEY (sprawdza test)
STOP_KEY_KEY = "stop_key"
BAR_KEY = "bar"                    # {"screen": nazwa monitora albo "", "x": 0..1, "y": 0..1}


def _read(path: Path) -> dict[str, Any] | None:
    """Zawartość pliku; ``{}`` gdy go nie ma, None gdy zepsuty."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def valid_stop_key(key: object) -> bool:
    return isinstance(key, str) and len(key) == 1 and "A" <= key <= "Z" and key != "A"   # Ctrl+Shift+A to pytanie


def default_size() -> int:
    """Tester dostaje większe okno, bo pod odpowiedzią ma jeszcze ocenę i notatkę."""
    return geometry.SIZE + 1 if tester_mode() else geometry.SIZE


@dataclass
class UiSettings:
    lock_mouse: bool = True
    read_aloud: bool = True
    save_talks: bool = False
    stop_key: str = "X"                               # litera do Ctrl+Shift, zatrzymuje Supportera
    bar_position: tuple[float, float] | None = None   # None: pasek w domyślnym miejscu nad minimapą
    size: int = field(default_factory=lambda: default_size())                         # która z geometry.SIZES
    bar_screen: str = ""                              # "" = okno gry (albo główny monitor, gdy gry nie ma)

    @staticmethod
    def default_path() -> Path:
        return data_dir() / "ui.json"

    @classmethod
    def load(cls, path: Path | None = None) -> "UiSettings":
        path = path or cls.default_path()
        raw = _read(path)
        if raw is None:
            log.warning("Zepsuty plik ustawień UI %s, używam domyślnych", path)
            return cls()
        settings = cls()
        for key in (MOUSE_LOCK_KEY, LEGACY_MOUSE_LOCK_KEY):
            if isinstance(raw.get(key), bool):
                settings.lock_mouse = raw[key]
                break
        if isinstance(raw.get(READ_ALOUD_KEY), bool):
            settings.read_aloud = raw[READ_ALOUD_KEY]
        settings.save_talks = raw.get(SAVE_TALKS_KEY) is True
        if valid_stop_key(raw.get(STOP_KEY_KEY)):
            settings.stop_key = raw[STOP_KEY_KEY]
        if type(raw.get(SIZE_KEY)) is int and 0 <= raw[SIZE_KEY] < len(geometry.SIZES):
            settings.size = raw[SIZE_KEY]
        bar = raw.get(BAR_KEY)
        if isinstance(bar, dict):
            x, y = bar.get("x"), bar.get("y")
            if all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in (x, y)):
                settings.bar_position = (float(x), float(y))
                settings.bar_screen = str(bar.get("screen") or "")
        return settings

    def save(self, path: Path | None = None) -> bool:
        """Zapis atomowy (tmp + replace), inne klucze pliku zostają. False, gdy się nie udało
        (UI mówi o tym graczowi)."""
        path = path or self.default_path()
        data = _read(path) or {}
        data.pop(LEGACY_MOUSE_LOCK_KEY, None)
        data[MOUSE_LOCK_KEY] = self.lock_mouse
        data[READ_ALOUD_KEY] = self.read_aloud
        data[SAVE_TALKS_KEY] = self.save_talks or tester_mode()   # u testera zapis działa zawsze, więc plik mówi to samo
        data.pop(STOP_KEY_KEY, None)
        if self.stop_key != "X":
            data[STOP_KEY_KEY] = self.stop_key
        data.pop(SIZE_KEY, None)
        if self.size != default_size():
            data[SIZE_KEY] = self.size
        if self.bar_position is None:
            data.pop(BAR_KEY, None)
        else:
            x, y = self.bar_position
            data[BAR_KEY] = {"screen": self.bar_screen, "x": round(x, 4), "y": round(y, 4)}
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            replace_file(tmp, path)
        except OSError:
            log.exception("Nie można zapisać ustawień UI")
            return False
        return True
