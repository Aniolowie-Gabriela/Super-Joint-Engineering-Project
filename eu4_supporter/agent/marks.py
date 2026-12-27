"""Ukryty znacznik na końcu odpowiedzi: ``<ustalenie cytat="słowa gracza">Gracz …</ustalenie>``.

Tak model zapisuje ustalenia z graczem bez dodatkowego zapytania. Gracz znacznika nie widzi, a o tym, czy wpis
wejdzie do pamięci, decyduje kod (``memory.py``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TAG = "<ustalenie"
MAX_MARKS = 3
_MARK = re.compile(r'<ustalenie(?:\s+nr="(\d{1,4})")?(?:\s+cytat="(.*?)")?\s*>(.*?)</ustalenie>', re.S)


@dataclass(frozen=True)
class Mark:
    nr: int | None     # numer wpisu z listy; None: nowy
    quote: str         # słowa gracza, na które powołuje się model
    text: str          # treść; pusta z numerem: usuń wpis


def split_marks(answer: str) -> tuple[str, list[Mark]]:
    """(odpowiedź bez znaczników, znaczniki). Niedomknięty znacznik przepada i nigdy nie jest pokazany."""
    at = answer.find(TAG)
    if at < 0:
        return answer, []
    marks = [Mark(int(nr) if nr else None, " ".join(quote.split()), " ".join(text.split()))
             for nr, quote, text in _MARK.findall(answer[at:])]
    return answer[:at].rstrip(), marks[:MAX_MARKS]


class MarkFilter:
    """Strumień odpowiedzi bez znaczników: wstrzymuje wszystko od miejsca, które może być ich początkiem."""

    def __init__(self) -> None:
        self._held = ""
        self._closed = False

    def feed(self, delta: str) -> str:
        if self._closed:
            return ""
        self._held += delta
        at = self._held.find(TAG)
        if at >= 0:
            out, self._held, self._closed = self._held[:at], "", True
            return out
        keep = next((n for n in range(min(len(TAG) - 1, len(self._held)), 0, -1) if TAG.startswith(self._held[-n:])), 0)
        cut = len(self._held) - keep
        out, self._held = self._held[:cut], self._held[cut:]
        return out
