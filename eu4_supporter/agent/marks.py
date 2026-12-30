"""Ukryte znaczniki na końcu odpowiedzi: tak model zapisuje coś w kampanii bez dodatkowego zapytania.

``<ustalenie cytat="słowa gracza">Gracz …</ustalenie>`` to decyzja gracza, a ``<rada podstawa="…">…</rada>`` rada
Supportera. Gracz znaczników nie widzi, a o tym, czy wpis wejdzie, decyduje kod (``memory.py`` i ``advice.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TAGS = ("<ustalenie", "<rada")
_START = re.compile(r"<(?:ustalenie|rada)(?!\w)", re.I)
_WHOLE = re.compile(r"""\s*<(ustalenie|rada)(?!\w)(?:"[^"]*"|[^">/]|/(?!>))*(?:/>|>(?:(?!<(?:ustalenie|rada)(?!\w)).)*?</\1\s*>)""",
                    re.S | re.I)
"""Cały znacznik, także pusty ``<rada nr="1" status="zrobiona"/>``."""
MAX_MARKS = 3
MAX_ADVICE = 8
_MARK = re.compile(r'<ustalenie(?:\s+nr="(\d{1,4})")?(?:\s+cytat="(.*?)")?\s*(?:/>|>(.*?)</ustalenie>)', re.S | re.I)
_ADVICE = re.compile(r'<rada((?:\s+\w+="[^"]*")*)\s*(?:/>|>((?:(?!<rada).)*?)</rada>)', re.S | re.I)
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


def split_marks(answer: str) -> tuple[str, list[Mark]]:
    """(odpowiedź bez znaczników, ustalenia). Tekst po znaczniku zostaje: model bywa, że wstawi go w środku.
    Niedomknięty znacznik przepada razem z tym, co po nim, i nigdy nie jest pokazany."""
    if not _START.search(answer):
        return answer, []
    marks = [Mark(int(nr) if nr else None, _line(quote), _line(text)) for nr, quote, text in _MARK.findall(answer)]
    text = _WHOLE.sub("", answer)
    cut = _START.search(text)
    return (text[:cut.start()] if cut else text).strip(), marks[:MAX_MARKS]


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


def unreadable_advice(answer: str) -> int:
    """Ile znaczników rady model zapisał tak, że nie da się ich odczytać."""
    return len(re.findall(r"<rada(?!\w)", answer, re.I)) - len(_ADVICE.findall(answer))


def _line(text: str) -> str:
    return " ".join(text.split())


class MarkFilter:
    """Strumień odpowiedzi bez znaczników: wstrzymuje wszystko od miejsca, które może być początkiem znacznika,
    do jego końca."""

    def __init__(self) -> None:
        self._held = ""

    def feed(self, delta: str) -> str:
        self._held = _WHOLE.sub("", self._held + delta)
        if at := _START.search(self._held):
            out, self._held = self._held[:at.start()], self._held[at.start():]
            return out
        end = self._held.lower()
        keep = next((n for n in range(min(max(map(len, TAGS)) - 1, len(end)), 0, -1)
                     if any(tag.startswith(end[-n:]) for tag in TAGS)), 0)
        cut = len(self._held) - keep
        out, self._held = self._held[:cut], self._held[cut:]
        return out
