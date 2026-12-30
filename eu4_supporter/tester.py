"""Wersja dla testera: pełny zapis pytań, punkty i notatki oraz jeden plik ZIP do analizy.

Wszystko zostaje na komputerze testera, dopóki sam nie wyśle pliku. Oceny widzi model tylko przy notatkach, z których
korzystały ocenione odpowiedzi (``opinion``): porady nie da się sprawdzić w plikach gry. ``test.jsonl``: jedna linijka na zdarzenie; ``turn`` ma pytanie,
odpowiedź i całe odczyty, a pozostałe dotyczą tury o tym samym ``session`` i ``turn`` (ostatni wpis wygrywa):
``own_view`` to zdanie testera, zanim zobaczył odpowiedź, ``score`` i ``note`` ocena od razu, a ``bad`` i
``bad_note`` ocena po skutkach. Tura 0 to uwaga do całego testu. ``zapytania.jsonl`` (``api_log.py``): co naprawdę
poszło do modelu w każdym kroku.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import platform
import re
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
PACKED = (FILE, "zapytania.jsonl", "rozmowy/*.md", "supporter.log*", "dziennik.jsonl", "wiedza/**/*", "kampanie/**/*", "*.json")
OPINIONS = ("own_view", "score", "note", "bad", "bad_note")
MAX_REVIEW = 40   # tyle rad mieści się w liście, którą da się jeszcze przejrzeć
_lock = threading.Lock()   # tury zapisuje rdzeń, a oceny okno


def record(kind: str, turn: int = 0, *, session: str = "", **data: Any) -> bool:
    if not tester_mode():
        return False
    entry = {"kind": kind, "session": session or SESSION, "turn": turn, "at": datetime.now().isoformat(timespec="seconds"), **data}
    try:
        with _lock, (data_dir() / FILE).open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except OSError:
        log.exception("Nie można zapisać testu")
        return False
    return True


def _entries() -> list[dict[str, Any]]:
    try:
        lines = (data_dir() / FILE).read_text(encoding="utf-8", errors="replace").split("\n")   # splitlines tnie też na U+2028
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


def summary(entries: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Tury z ostatnią oceną i notatką; na końcu uwagi do całego testu."""
    entries = _entries() if entries is None else entries
    last: dict[tuple[str, Any, Any], Any] = {}
    for e in entries:
        if e.get("kind") in OPINIONS:
            last[e["kind"], e.get("session"), e.get("turn")] = e.get("value")
    rows = []
    for e in entries:
        if e.get("kind") == "turn":
            at = e.get("session"), e.get("turn")
            rows.append({**e, **{kind: last.get((kind, *at)) for kind in OPINIONS}})
    rows += [{"at": key[1], "question": "(uwaga do całego testu)", "score": None, "note": value, "turn": 0}
             for key, value in last.items() if key[0] == "note" and key[2] == 0 and value]
    return rows


_known: tuple[tuple[int, int], dict[str, str]] | None = None


def opinion(note_id: str) -> str:
    """Jak tester ocenił odpowiedzi, które korzystały z tej notatki; "" bez ocen i w zwykłej wersji."""
    global _known
    if not tester_mode():
        return ""
    try:
        info = (data_dir() / FILE).stat()
    except OSError:
        return ""
    at = info.st_mtime_ns, info.st_size
    if _known is None or _known[0] != at:
        scores: dict[str, list[int]] = {}
        bad: dict[str, int] = {}
        for row in summary():
            for used in row.get("used") or ():
                if row["score"] is not None:
                    scores.setdefault(used, []).append(row["score"])
                if row["bad"]:
                    bad[used] = bad.get(used, 0) + 1
        said: dict[str, str] = {}
        for used in {*scores, *bad}:
            parts = [f"oceny {', '.join(map(str, scores[used][-5:]))} (na 5)"] if used in scores else []
            parts += [f"w grze okazała się zła ({bad[used]}×)"] if used in bad else []
            said[used] = f"Odpowiedzi z tą notatką u testera: {', '.join(parts)}."
        _known = at, said
    return _known[1].get(note_id, "")


def to_review() -> list[dict[str, Any]]:
    """Rady, które można ocenić po skutkach, od najnowszej."""
    return [r for r in reversed(summary()) if r["turn"] and r.get("result") == "TurnFinished"][:MAX_REVIEW]


def _table(rows: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";", lineterminator="\n")
    writer.writerow(("kiedy", "gra", "pytanie", "odpowiedź", "co zrobiłby tester", "punkty 1-5", "notatka",
                     "okazała się zła", "co się stało", "sekundy"))
    for r in rows:
        cells = (r.get("at"), r.get("game"), r.get("question"), r.get("answer"), r.get("own_view"), r.get("score"),
                 r.get("note"), "tak" if r.get("bad") else "", r.get("bad_note") if r.get("bad") else "", r.get("seconds"))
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
    from eu4_supporter.rules import proposals
    from eu4_supporter.talk_log import KEYS
    rows = summary()
    if not rows:
        return None
    # ukośniki bywają podwojone po kilka razy: raz w tekście błędu, drugi raz w JSON-ie
    parts = [re.escape(part) for part in re.split(r"[\\/]+", str(Path.home())) if part]
    home = re.compile(r"[\\/]+".join(parts), re.I) if len(parts) > 1 else None   # „H:\\” nie mówi, czyj to komputer

    def clean(text: str) -> str:
        return KEYS.sub(r"\1…", home.sub("~", text) if home else text)

    root = data_dir()
    files = {f for pattern in PACKED for f in root.glob(pattern) if f.is_file() and f.suffix != ".tmp"}
    path = target / f"Supporter-test-{(now or datetime.now()):%Y-%m-%d-%H%M}.zip"
    tmp = path.with_suffix(".tmp")
    try:
        with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
            archive.writestr("oceny.csv", clean(_table(rows)))
            archive.writestr("propozycje-regul.toml", clean(proposals(rows)))
            for file in sorted(files):
                archive.writestr(file.relative_to(root).as_posix(), clean(file.read_text(encoding="utf-8", errors="replace")))
            archive.writestr("polecenie.txt", SYSTEM_PROMPT)
            archive.writestr("wersja.txt", _about())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path, sum(1 for r in rows if r["turn"] and r["score"] is None)
