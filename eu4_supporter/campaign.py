"""Która to kampania? Gra na żywo tego nie mówi, a ``campaign_id`` w zapisie potrafi się zmienić między
uruchomieniami tej samej kampanii. Stałe są losowe ziarna trzech technicznych krajów (REB, PIR, NAT) razem
z datą startu: takie same we wszystkich zapisach jednej kampanii, także po zmianie kraju gracza.

Tylko odczyt zapisów gry, zawsze krótko: otwarty uchwyt blokowałby grze podmianę autozapisu.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

log = logging.getLogger("eu4_supporter.campaign")

_START = re.compile(rb"(?m)^start_date=([\d.]+)")
_SEED = re.compile(rb"\n\t\tdecision_seed=(\d+)")
_META = re.compile(rb'(?m)^(date|player)="?([^"\r\n]+)"?')
_STEP = 4 * 1024 * 1024
_FIRST = 16 * 1024 * 1024   # ziarna leżą ok. 11 MB od początku i oddalają się z wiekiem kampanii
_META_BYTES = 16 * 1024


def _key_in(buf: bytes) -> str | None:
    start, pos = _START.search(buf), buf.find(b"\ncountries={")
    if not start or pos < 0:
        return None
    out = [start[1].decode()]
    for tag in (b"REB", b"PIR", b"NAT"):
        begin = buf.find(b"\n\t" + tag + b"={", pos)
        end = buf.find(b"\n\t}", begin) if begin >= 0 else -1
        seed = _SEED.search(buf, begin, end) if end > 0 else None
        if not seed:
            return None
        out.append(seed[1].decode())
        pos = end
    return ":".join(out)


def _key_from(stream: BinaryIO) -> str | None:
    if stream.read(6) != b"EU4txt":
        return None   # ironman (EU4bin): binarny, ziaren bez tabeli znaków nie odczytamy
    buf = bytearray()
    while chunk := stream.read(_STEP if len(buf) >= _FIRST else _FIRST - len(buf)):
        buf += chunk
        if len(buf) >= _FIRST and (key := _key_in(bytes(buf))):
            return key
    return _key_in(bytes(buf))


@dataclass(frozen=True)
class Save:
    path: Path
    mtime: float
    size: int
    date: str
    player: str


def campaign_key(path: Path) -> str | None:
    """Klucz kampanii z zapisu gry albo None (binarny, ucięty, w trakcie zapisywania)."""
    try:
        with path.open("rb") as file:
            packed = file.read(2) == b"PK"
            file.seek(0)
            if not packed:
                return _key_from(file)
            with zipfile.ZipFile(file) as archive, archive.open("gamestate") as state:
                return _key_from(state)
    except (OSError, KeyError, EOFError, ValueError, zipfile.BadZipFile) as exc:
        log.info("Nie odczytałem kampanii z %s: %s", path.name, exc)
        return None


def read_save(path: Path) -> Save | None:
    """Data i kraj gracza z nagłówka zapisu (poniżej 1 ms)."""
    try:
        stat = path.stat()
        with path.open("rb") as file:
            head = file.read(_META_BYTES)
            if head[:2] == b"PK":
                file.seek(0)
                with zipfile.ZipFile(file) as archive, archive.open("meta") as meta:
                    head = meta.read(_META_BYTES)
        found = {name.decode(): value.decode("cp1252", "replace") for name, value in reversed(_META.findall(head))}
    except (OSError, KeyError, EOFError, ValueError, zipfile.BadZipFile):
        return None
    if not found.get("date") or not found.get("player"):
        return None
    return Save(path, stat.st_mtime, stat.st_size, found["date"], found["player"])


def saves(folders: Iterable[Path]) -> list[tuple[Path, float, int]]:
    """Pliki zapisów z czasem i rozmiarem; bez otwierania. Także jeden zagnieżdżony ``save games`` (gra sieciowa)."""
    out = []
    for folder in folders:
        for place in (folder, folder / "save games"):
            try:
                with os.scandir(place) as entries:
                    for entry in entries:
                        if entry.name.lower().endswith(".eu4") and entry.is_file():
                            stat = entry.stat()
                            out.append((Path(entry.path), stat.st_mtime, stat.st_size))
            except OSError:
                continue
    return out


def date_key(date: str | None) -> tuple[int, ...]:
    """"1444.11.11" → (1444, 11, 11); nieczytelna data jest najwcześniejsza."""
    try:
        return tuple(int(part) for part in str(date).split("."))
    except ValueError:
        return ()


def _documents() -> list[Path]:
    found = [Path.home() / "Documents"]
    if sys.platform == "win32":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                found.append(Path(os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0])))
        except OSError:
            pass
    found += [Path(place) / "Documents" for name in ("OneDrive", "OneDriveConsumer") if (place := os.environ.get(name))]
    return found


def save_folders() -> list[Path]:
    relative = Path("Paradox Interactive", "Europa Universalis IV", "save games")
    return list(dict.fromkeys(folder for place in _documents() if (folder := place / relative).is_dir()))
