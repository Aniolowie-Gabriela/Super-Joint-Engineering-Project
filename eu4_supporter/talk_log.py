"""Zapis rozmów do pliku: pytanie, co Supporter odczytał, co powiedział i odpowiedź.

Służy do oceny rad po grze: co podsunęło modelowi temat i czy po zmianie polecenia jest lepiej.
Domyślnie wyłączony. Włącza go gracz w Ustawieniach (``ui.json``, klucz ``save_talks``); działa od
następnego pytania. Jeden plik na dzień w ``data_dir()/rozmowy``, zwykły tekst, tylko na tym komputerze.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from eu4_supporter import __version__
from eu4_supporter import tester
from eu4_supporter.config import data_dir, tester_mode
from eu4_supporter.contracts import (
    GameStatus, Spoken, SupporterEvent, ToolOutcome, ToolUse, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)

log = logging.getLogger("eu4_supporter.talk_log")

SETTING_KEY = "save_talks"
MAX_RESULT = 4000
"""Tyle znaków z jednego odczytu: cały raport o kraju się mieści, a ogromne okna i pliki gry nie."""
KEYS = re.compile(r"(?:(?<![^\W_])|(?<=\\[nrt])|(?=sk-(?:ant|proj)-|AIza))(sk-|AIza)[A-Za-z0-9_\-]{16,}")
"""Klucz API w tekście. Litera tuż przed „sk-” to zwykle nazwa („Gdańsk-Danzig…”), chyba że to nowa linia zapisana
w JSON-ie jako „\\n” albo początek, którego żadna nazwa nie ma."""


def folder() -> Path:
    return data_dir() / "rozmowy"


def export(target: Path, now: datetime | None = None) -> Path | None:
    """Wszystkie zapisane rozmowy w jednym pliku ZIP w folderze ``target``; ``None``, gdy nic nie zapisano.

    Niczego nie wysyła. Plik niesie same rozmowy i numer wersji, bez ustawień, logu i kluczy."""
    talks = sorted(f for f in folder().glob("*.md") if f.is_file() and f.stat().st_size)
    if not talks:
        return None
    path = target / f"Supporter-rozmowy-{(now or datetime.now()):%Y-%m-%d-%H%M}.zip"
    tmp = path.with_suffix(".tmp")
    try:
        with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
            for talk in talks:
                archive.writestr(talk.name, KEYS.sub(r"\1…", talk.read_text(encoding="utf-8", errors="replace")))
            archive.writestr("wersja.txt", f"EU4 Supporter {__version__}\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def enabled() -> bool:
    """Brak klucza albo zepsuty plik znaczy: nie zapisuj. W wersji dla testera zapis działa zawsze."""
    if tester_mode():
        return True
    try:
        return json.loads((data_dir() / "ui.json").read_text(encoding="utf-8-sig")).get(SETTING_KEY) is True
    except (OSError, ValueError, AttributeError):
        return False


@dataclass
class _Talk:
    at: datetime
    began: float
    question: str
    game: str
    reads: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    spoken: str = ""
    full: list[dict] = field(default_factory=list)   # odczyty bez ucinania, tylko dla testera


class TalkLog:
    """Zbiera jedno pytanie i dopisuje je do pliku, gdy się skończy. Błąd zapisu nie przerywa rozmowy."""

    def __init__(self, prompt: str = "", used: Callable[[], Iterable[str]] = tuple) -> None:
        """``used``: notatki, z których korzystała kończąca się odpowiedź."""
        self._used = used
        self.version = hashlib.sha256(prompt.encode()).hexdigest()[:6]   # ta sama wersja = to samo polecenie
        self._talks: dict[int, _Talk] = {}

    def event(self, event: SupporterEvent, game: GameStatus | None = None) -> None:
        try:
            if isinstance(event, TurnStarted):
                if enabled():
                    where = " · ".join(t for t in (game.player_name or game.player_tag, game.date) if t) if game else ""
                    self._talks[event.turn_id] = _Talk(datetime.now(), time.monotonic(), event.question, where)
            elif isinstance(event, Spoken):
                if talk := self._talks.get(event.turn_id):
                    talk.spoken = event.text
            elif isinstance(event, (TurnFinished, TurnFailed, TurnStopped)):
                if talk := self._talks.pop(event.turn_id, None):
                    self._write(talk, event)
        except Exception:  # noqa: BLE001
            log.exception("Nie można zapisać rozmowy")

    def tool(self, turn_id: int, use: ToolUse, outcome: ToolOutcome, seconds: float) -> None:
        if (talk := self._talks.get(turn_id)) is None:
            return
        text = "\n".join(str(b.get("text", "")) if b.get("type") == "text" else "(obraz)"
                         for b in outcome.content).strip()
        if tester_mode():
            talk.full.append({"tool": use.name, "input": use.input, "seconds": round(seconds, 1),
                              "error": outcome.is_error, "text": text})
        if len(text) > MAX_RESULT:
            text = f"{text[:MAX_RESULT]}\n(ucięte, razem {len(text)} znaków)"
        head = f"{use.name} {json.dumps(use.input, ensure_ascii=False, default=str)}"
        talk.reads.append(f"{head} · {seconds:.1f} s{' · BŁĄD' if outcome.is_error else ''}\n"
                          + "\n".join(f"    {line}" for line in text.splitlines()))

    def note(self, turn_id: int, line: str) -> None:
        """Co stało się obok odpowiedzi: ustalenia z graczem (także odrzucone, z powodem) i propozycje zmian."""
        if talk := self._talks.get(turn_id):
            talk.notes.append(line)

    def _write(self, talk: _Talk, end: TurnFinished | TurnFailed | TurnStopped) -> None:
        if isinstance(end, TurnFinished):
            answer = end.answer_markdown
        else:
            answer = f"(błąd) {end.message_pl}" if isinstance(end, TurnFailed) else \
                f"(zatrzymane przez gracza) {end.message_pl}".rstrip()
        title = " · ".join(t for t in (f"{talk.at:%H:%M:%S}", talk.game, f"{time.monotonic() - talk.began:.0f} s",
                                       f"polecenie {self.version}") if t)
        reads = "\n".join(f"{n}. {read}" for n, read in enumerate(talk.reads, 1)) or "nic"
        notes = "\n".join(talk.notes) + "\n\n" if talk.notes else ""
        text = (f"## {title}\n\nPYTANIE: {talk.question}\n\nPOWIEDZIAŁ: {talk.spoken or 'nic'}\n\n"
                f"ODPOWIEDŹ:\n{answer}\n\n{notes}ODCZYTY ({len(talk.reads)}):\n{reads}\n\n\n")
        folder().mkdir(parents=True, exist_ok=True)
        tester.record("turn", end.turn_id, asked=talk.at.isoformat(timespec="seconds"), game=talk.game,
                      question=talk.question, spoken=talk.spoken, answer=answer, result=type(end).__name__,
                      seconds=round(time.monotonic() - talk.began), prompt=self.version, notes=talk.notes, used=sorted(self._used()),
                      sources=[s.url for s in getattr(end, "sources", ())], reads=talk.full)
        with (folder() / f"{talk.at:%Y-%m-%d}.md").open("a", encoding="utf-8") as file:
            file.write(KEYS.sub("[klucz]", text))
