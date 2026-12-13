"""Ustawienia samego UI w ``data_dir()/ui.json`` (np. blokada myszy). Zepsuty plik → domyślne.

Ten sam plik czyta rdzeń: ``eu4_supporter.game.input_guard`` bierze z niego klucz ``mouse_lock``
przy każdym przejęciu myszy. Dlatego UI zapisuje dokładnie ten klucz i nie kasuje innych kluczy.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eu4_supporter.config import data_dir, replace_file

log = logging.getLogger("eu4_supporter.ui.settings")

MOUSE_LOCK_KEY = "mouse_lock"      # = input_guard.SETTING_KEY (sprawdza test)
LEGACY_MOUSE_LOCK_KEY = "lock_mouse"   # pierwsza wersja UI zapisywała pod tą nazwą


def _read(path: Path) -> dict[str, Any] | None:
    """Zawartość pliku; ``{}`` gdy go nie ma, None gdy zepsuty."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


@dataclass
class UiSettings:
    lock_mouse: bool = True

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
        return settings

    def save(self, path: Path | None = None) -> bool:
        """Zapis atomowy (tmp + replace), inne klucze pliku zostają. False, gdy się nie udało
        (UI mówi o tym graczowi)."""
        path = path or self.default_path()
        data = _read(path) or {}
        data.pop(LEGACY_MOUSE_LOCK_KEY, None)
        data[MOUSE_LOCK_KEY] = self.lock_mouse
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            replace_file(tmp, path)
        except OSError:
            log.exception("Nie można zapisać ustawień UI")
            return False
        return True
