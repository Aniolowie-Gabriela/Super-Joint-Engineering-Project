"""Ukryte znaczniki na końcu odpowiedzi: tak model zapisuje coś w kampanii bez dodatkowego zapytania.

``<ustalenie cytat="słowa gracza">Gracz …</ustalenie>`` to decyzja gracza, a ``<rada podstawa="…">…</rada>`` rada
Supportera. Gracz znaczników nie widzi, a o tym, czy wpis wejdzie, decyduje kod (``memory.py`` i ``advice.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TAGS = ("<ustalenie", "<rada")
MAX_MARKS = 3
MAX_ADVICE = 8
_MARK = re.compile(r'<ustalenie(?:\s+nr="(\d{1,4})")?(?:\s+cytat="(.*?)")?\s*>(.*?)</ustalenie>', re.S)
_ADVICE = re.compile(r'<rada((?:\s+\w+="[^"]*")*)\s*>(.*?)</rada>', re.S)
_ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')


@dataclass(frozen=True)
class Mark:
    nr: int | None     # numer wpisu z listy; None: nowy
    quote: str         # słowa gracza, na które powołuje się model
    text: str          # treść; pusta z numerem: usuń wpis


@dataclass(frozen=True)
class AdviceMark:
    nr: int | None     # numer rady z listy; None: nowa
    text: str
    basis: str = ""    # wartości, na których rada się opiera
    status: str = ""
    quote: str = ""    # słowa gracza, gdy radę przyjął albo odrzucił


def _start(answer: str) -> int:
    return min((at for tag in TAGS if (at := answer.find(tag)) >= 0), default=-1)


def split_marks(answer: str) -> tuple[str, list[Mark]]:
    """(odpowiedź bez znaczników, ustalenia). Niedomknięty znacznik przepada i nigdy nie jest pokazany."""
    at = _start(answer)
    if at < 0:
        return answer, []
    marks = [Mark(int(nr) if nr else None, _line(quote), _line(text)) for nr, quote, text in _MARK.findall(answer[at:])]
    return answer[:at].rstrip(), marks[:MAX_MARKS]


def advice_marks(answer: str) -> list[AdviceMark]:
    found = []
    for attributes, text in _ADVICE.findall(answer):
        said = {name: _line(value) for name, value in _ATTRIBUTE.findall(attributes)}
        nr = said.get("nr", "")
        if nr and not nr.isdecimal():
            continue
        found.append(AdviceMark(int(nr) if nr else None, _line(text), said.get("podstawa", ""), said.get("status", ""),
                                said.get("cytat", "")))
    return found[:MAX_ADVICE]


def _line(text: str) -> str:
    return " ".join(text.split())


class MarkFilter:
    """Strumień odpowiedzi bez znaczników: wstrzymuje wszystko od miejsca, które może być ich początkiem."""

    def __init__(self) -> None:
        self._held = ""
        self._closed = False

    def feed(self, delta: str) -> str:
        if self._closed:
            return ""
        self._held += delta
        at = _start(self._held)
        if at >= 0:
            out, self._held, self._closed = self._held[:at], "", True
            return out
        keep = next((n for n in range(min(max(map(len, TAGS)) - 1, len(self._held)), 0, -1)
                     if any(tag.startswith(self._held[-n:]) for tag in TAGS)), 0)
        cut = len(self._held) - keep
        out, self._held = self._held[:cut], self._held[cut:]
        return out
