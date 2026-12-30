"""Pełne zapytania do modelu, tylko w wersji dla testera: ``data_dir()/zapytania.jsonl``.

Zapisujemy treść wysłaną do API co do bajta, a nie to, co program chciał wysłać, więc o kontekście nie trzeba już
zgadywać z logu. Klucz idzie w nagłówku, a nagłówków nie zapisujemy. Zrzuty ekranu zastępuje ich rozmiar.

Kolejne kroki rozmowy różnią się końcówką, więc każdy kawałek (polecenie, narzędzia, pojedyncza wiadomość) leży w pliku
raz, w linijce ``part``. Linijka ``request`` podaje numery kawałków, a ``answer`` odpowiedź i zużycie tokenów.
``read_requests`` składa z tego całe zapytania; czyta je ``tools/powtorka.py pokaz``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections.abc import Iterable, Iterator
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any

from eu4_supporter import tester
from eu4_supporter.config import data_dir

log = logging.getLogger("eu4_supporter.api_log")

FILE = "zapytania.jsonl"
PARTED = ("system", "tools")
turn: ContextVar[int] = ContextVar("supporter_turn", default=0)
"""Numer pytania gracza, którego dotyczy zapytanie; ten sam co w ``test.jsonl``."""
_sent: ContextVar[int] = ContextVar("supporter_request", default=0)


class ApiLog:
    """Błąd zapisu nigdy nie przerywa rozmowy."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or data_dir() / FILE
        self._known: set[str] = set()
        self._count = 0
        self._lock = threading.Lock()

    async def on_request(self, request: Any) -> None:
        """Hak klienta HTTP: ponowienia po błędzie sieci też tu trafiają, jako osobne zapytania."""
        try:
            body = json.loads(request.content)
            if not isinstance(body, dict) or "messages" not in body:
                return
            body = without_images(body)
            with self._lock:
                self._count += 1
                nr = self._count
                _sent.set(nr)
                known = set(self._known)
                lines: list[dict[str, Any]] = []
                for name in PARTED:
                    if name in body:
                        body[name] = self._part(body[name], lines)
                body["messages"] = [self._part(message, lines) for message in body["messages"]]
                lines.append(self._line("request", nr, body=body))
                try:
                    self._write(lines)
                except Exception:
                    self._known = known   # te kawałki nie trafiły do pliku, więc następne zapytanie musi je zapisać
                    raise
        except Exception:  # noqa: BLE001
            log.exception("Nie można zapisać zapytania do modelu")

    def answer(self, message: Any) -> None:
        try:
            with self._lock:
                self._write([self._line("answer", _sent.get(), stop=message.stop_reason, model=message.model,
                                        usage=_plain(message.usage), content=_plain(message.content))])
        except Exception:  # noqa: BLE001
            log.exception("Nie można zapisać odpowiedzi modelu")

    def _part(self, value: Any, lines: list[dict[str, Any]]) -> str:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
        key = hashlib.sha256(text.encode()).hexdigest()[:12]
        if key not in self._known:
            self._known.add(key)
            lines.append({"kind": "part", "id": key, "value": value})
        return key

    @staticmethod
    def _line(kind: str, nr: int, **data: Any) -> dict[str, Any]:
        return {"kind": kind, "session": tester.SESSION, "turn": turn.get(), "nr": nr,
                "at": datetime.now().isoformat(timespec="seconds"), **data}

    def _write(self, lines: list[dict[str, Any]]) -> None:
        with self._path.open("a", encoding="utf-8") as file:
            file.writelines(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)


def without_images(value: Any) -> Any:
    if isinstance(value, list):
        return [without_images(item) for item in value]
    if not isinstance(value, dict):
        return value
    if value.get("type") == "base64" and isinstance(value.get("data"), str):
        return {**value, "data": f"(obraz, {len(value['data'])} znaków)"}
    return {key: without_images(item) for key, item in value.items()}


def _plain(value: Any) -> Any:
    if isinstance(value, list):
        return [_plain(item) for item in value]
    dump = getattr(value, "model_dump", None)
    return dump(mode="json", exclude_unset=True) if dump is not None else value


def read_requests(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    """Zapytania w kolejności wysłania, w całości: ``body`` jak poszło do API i ``answer`` (``None``: nie doszła)."""
    parts: dict[str, Any] = {}
    waiting: dict[tuple[str, int], dict[str, Any]] = {}
    requests: list[dict[str, Any]] = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:   # linijka ucięta, gdy komputer zgasł w trakcie zapisu
            continue
        kind = entry.get("kind") if isinstance(entry, dict) else None
        if kind == "part":
            parts[entry["id"]] = entry["value"]
        elif kind == "request":
            body = entry["body"]
            for name in PARTED:
                if name in body:
                    body[name] = parts.get(body[name])
            body["messages"] = [parts.get(key) for key in body["messages"]]
            requests.append({**entry, "answer": None})
            waiting[entry["session"], entry["nr"]] = requests[-1]
        elif kind == "answer" and (asked := waiting.get((entry["session"], entry["nr"]))) is not None:
            asked["answer"] = entry
    yield from requests
