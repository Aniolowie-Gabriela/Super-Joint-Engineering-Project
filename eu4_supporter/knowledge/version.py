"""Wersja gry, dla której ważne są notatki i pamięć odpowiedzi.

Decyzja właściciela (2026-12-10): ważność po wersji gry, nie po dniach. Zapisana rada albo fakt
z plików gry obowiązuje, dopóki zainstalowana gra ma tę samą wersję co przy zapisie. Wersję czytamy
z ``launcher-settings.json`` w folderze gry (``"rawVersion": "v1.37.5.0"``); gdy gry nie ma albo
pliku nie da się przeczytać, bierzemy stałą projektu ``GAME_VERSION``.

Stare zapisy (przed tą zmianą) mają tylko ``"1.37"``. Wtedy projekt zawsze celował w 1.37.5, więc
``canonical_version("1.37")`` daje ``"1.37.5"``: działają dalej, a po aktualizacji gry do innej
wersji przestaną obowiązywać jak wszystkie inne.
"""

from __future__ import annotations

import functools
import json
import logging
import re
from pathlib import Path

log = logging.getLogger("eu4_supporter.knowledge.version")

GAME_VERSION = "1.37.5"
"""Stała projektu: wersja gry, na której mierzono procedury i pliki (docs/ui-map-1.37.md)."""
LEGACY_VERSION = GAME_VERSION
"""Wersja przypisywana zapisom bez pełnej wersji (``"1.37"``, sprzed decyzji o ważności po patchu)."""
LAUNCHER_SETTINGS = "launcher-settings.json"
_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


def canonical_version(value: str | None) -> str:
    """``"v1.37.5.0"`` -> ``"1.37.5"``; ``"1.37"`` (stary zapis) -> ``"1.37.5"``; pusty -> ``LEGACY_VERSION``.
    Inne wersje bez trzeciej liczby zostają jak są (``"1.38"``), żeby nie udawać pewności."""
    text = str(value or "").strip()
    if not text:
        return LEGACY_VERSION
    match = _VERSION.search(text)
    if not match:
        return text
    major, minor, patch = match.groups()
    if patch is not None:
        return f"{int(major)}.{int(minor)}.{int(patch)}"
    short = f"{int(major)}.{int(minor)}"
    return LEGACY_VERSION if LEGACY_VERSION.startswith(short + ".") else short


def read_game_version(game_dir: Path | str | None) -> str | None:
    """Wersja z ``launcher-settings.json`` w folderze gry albo ``None``."""
    if not game_dir:
        return None
    try:
        raw = json.loads((Path(game_dir) / LAUNCHER_SETTINGS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    for key in ("rawVersion", "version"):
        value = raw.get(key)
        if isinstance(value, str) and _VERSION.search(value):
            return canonical_version(value)
    return None


@functools.lru_cache(maxsize=1)
def current_game_version() -> str:
    """Wersja zainstalowanej gry (raz na proces) albo ``GAME_VERSION``."""
    try:
        from eu4_supporter.game.install import find_game_dir  # tylko odczyt
        found = read_game_version(find_game_dir())
    except Exception:  # noqa: BLE001 - brak gry/rejestru: stała projektu
        log.info("Nie odczytałem wersji gry; przyjmuję %s", GAME_VERSION)
        found = None
    return found or GAME_VERSION
