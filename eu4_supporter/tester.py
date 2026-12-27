"""Wersja dla testera: pełny zapis pytań, punkty i notatki oraz jeden plik ZIP do analizy.

Wszystko zostaje na komputerze testera, dopóki sam nie wyśle pliku. Oceny nie trafiają do modelu,
więc nie wpływają na następne odpowiedzi. ``test.jsonl``: jedna linijka na zdarzenie; ``turn`` ma pytanie,
odpowiedź i całe odczyty, a ``score`` i ``note`` dotyczą tury o tym samym ``session`` i ``turn``
(ostatni wpis wygrywa, tura 0 to uwaga do całego testu).
"""

from __future__ import annotations

import csv
import io
import json
import logging
import platform
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from eu4_supporter import __version__
from eu4_supporter.config import data_dir, tester_mode

log = logging.getLogger("eu4_supporter.tester")

SESSION = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
"""Jedno uruchomienie programu: numery tur zaczynają się w nim od nowa."""
FILE = "test.jsonl"
PACKED = (FILE, "rozmowy/*.md", "supporter.log*", "dziennik.jsonl", "wiedza/**/*", "kampanie/**/*", "*.json")
_lock = threading.Lock()   # tury zapisuje rdzeń, a oceny okno


def record(kind: str, turn: int = 0, **data: Any) -> bool:
    if not tester_mode():
        return False
    entry = {"kind": kind, "session": SESSION, "turn": turn, "at": datetime.now().isoformat(timespec="seconds"), **data}
    try:
        with _lock, (data_dir() / FILE).open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError:
        log.exception("Nie można zapisać testu")
        return False
    return True


def _entries() -> list[dict[str, Any]]:
    try:
        lines = (data_dir() / FILE).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:   # linijka ucięta, gdy komputer zgasł w trakcie zapisu
            continue
        if isinstance(entry, dict):
            found.append(entry)
    return found


def summary() -> list[dict[str, Any]]:
    """Tury z ostatnią oceną i notatką; na końcu uwagi do całego testu."""
    entries = _entries()
    last: dict[tuple[str, Any, Any], Any] = {}
    for e in entries:
        if e.get("kind") in ("score", "note"):
            last[e["kind"], e.get("session"), e.get("turn")] = e.get("value")
    rows = []
    for e in entries:
        if e.get("kind") == "turn":
            at = e.get("session"), e.get("turn")
            rows.append({**e, "score": last.get(("score", *at)), "note": last.get(("note", *at)) or ""})
    rows += [{"at": key[1], "question": "(uwaga do całego testu)", "score": None, "note": value, "turn": 0}
             for key, value in last.items() if key[0] == "note" and key[2] == 0 and value]
    return rows


def _table(rows: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\n")
    writer.writerow(("kiedy", "gra", "pytanie", "odpowiedź", "punkty 1-5", "notatka", "sekundy"))
    for r in rows:
        cells = (r.get("at"), r.get("game"), r.get("question"), r.get("answer"), r.get("score"), r.get("note"), r.get("seconds"))
        # apostrof: Excel nie może wziąć tekstu zaczynającego się od „=” za formułę
        writer.writerow(["'" + c if isinstance(c, str) and c[:1] in "=+-@" and c else c for c in cells])
    return "\ufeff" + out.getvalue()


def _about() -> str:
    from eu4_supporter.config import MAIN_MODEL
    from eu4_supporter.knowledge.version import current_game_version
    try:
        game = current_game_version()
    except Exception:  # noqa: BLE001 - bez gry też da się spakować test
        game = "nieznana"
    return f"EU4 Supporter {__version__} (wersja dla testera)\nmodel: {MAIN_MODEL}\nEU4: {game}\n{platform.platform()}\n"


def export(target: Path, now: datetime | None = None) -> tuple[Path, int] | None:
    """Cały test w jednym ZIP-ie i liczba odpowiedzi bez oceny; ``None``, gdy nie ma jeszcze żadnego pytania.

    Klucze API i nazwa konta Windows są wycinane."""
    from eu4_supporter.agent.prompts import SYSTEM_PROMPT
    from eu4_supporter.talk_log import KEYS
    rows = summary()
    if not rows:
        return None
    home = str(Path.home())
    names = [n for n in (home.replace("\\", "\\\\"), home, home.replace("\\", "/")) if len(n) > 3]

    def clean(text: str) -> str:
        for name in names:
            text = text.replace(name, "~")
        return KEYS.sub(r"\1…", text)

    root = data_dir()
    files = {f for pattern in PACKED for f in root.glob(pattern) if f.is_file() and f.suffix != ".tmp"}
    path = target / f"Supporter-test-{(now or datetime.now()):%Y-%m-%d-%H%M}.zip"
    tmp = path.with_suffix(".tmp")
    try:
        with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
            archive.writestr("oceny.csv", clean(_table(rows)))
            for file in sorted(files):
                archive.writestr(file.relative_to(root).as_posix(), clean(file.read_text(encoding="utf-8", errors="replace")))
            archive.writestr("polecenie.txt", SYSTEM_PROMPT)
            archive.writestr("wersja.txt", _about())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path, sum(1 for r in rows if r["turn"] and r["score"] is None)
