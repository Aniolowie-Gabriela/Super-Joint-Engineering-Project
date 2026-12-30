"""Część odpowiedzi czytana na głos: model zaczyna odpowiedź od ``<glos>…</glos>`` i sam wybiera, co powiedzieć.

Znacznik zamiast narzędzia: wywołanie narzędzia to dodatkowe zapytanie do modelu, czyli kilka sekund ciszy.
Tak głos rusza z pierwszym zdaniem, zanim reszta odpowiedzi w ogóle powstanie.
"""

from __future__ import annotations

import re

OPEN, CLOSE = "<glos>", "</glos>"
MAX_SPOKEN = 1500
"""Ok. półtorej minuty mówienia: bezpiecznik, gdy model wrzuci do znacznika całą odpowiedź. Zwykłej wypowiedzi nie skraca."""

_SENTENCE = re.compile(r".+?(?:[.!?…](?=\s|$)|$)", re.S)


class SpokenSplitter:
    """Dzieli strumień odpowiedzi: ``feed`` oddaje (tekst do pokazania, tekst do powiedzenia albo "")."""

    def __init__(self) -> None:
        self._held = ""
        self._state = "start"   # start -> spoken -> gap -> text

    def feed(self, delta: str) -> tuple[str, str]:
        if self._state == "text":
            return delta, ""
        self._held += delta
        spoken = ""
        if self._state == "start":
            begin = self._held.lstrip()
            if OPEN.startswith(begin[:len(OPEN)]) and len(begin) < len(OPEN):
                return "", ""   # za mało, żeby rozstrzygnąć
            if not begin.startswith(OPEN):
                return self._release(), ""
            self._held, self._state = begin[len(OPEN):], "spoken"
        if self._state == "spoken":
            inside, closed, rest = self._held.partition(CLOSE)
            if not closed:
                return "", ""
            spoken, self._held, self._state = clean(inside), rest, "gap"
        if not self._held.strip():
            return "", spoken   # puste linijki między znacznikiem a odpowiedzią
        self._held = self._held.lstrip()
        return self._release(), spoken

    def _release(self) -> str:
        text, self._held, self._state = self._held, "", "text"
        return text


def split_spoken(answer: str) -> tuple[str, str]:
    """Cała odpowiedź: (tekst do pokazania, tekst do powiedzenia). Niedomknięty znacznik nie zjada odpowiedzi."""
    text, spoken = SpokenSplitter().feed(answer)
    if not text and not spoken:
        text = answer.replace(OPEN, "").strip()
    elif not text:
        text = spoken   # model powiedział wszystko i nic nie napisał
    return text.strip(), spoken


def clean(text: str) -> str:
    """Bez znaczników markdown i linków, najwyżej ``MAX_SPOKEN`` znaków, całymi zdaniami."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = " ".join(re.sub(r"[*_`#]+", "", text).split())
    if len(text) <= MAX_SPOKEN:
        return text
    out = ""
    for sentence in _SENTENCE.findall(text):
        if out and len(out) + len(sentence) > MAX_SPOKEN:
            break
        out += sentence
    return out.strip()[:MAX_SPOKEN]


def first_words(answer: str) -> str:
    """Gdy model zapomniał o znaczniku: dwa pierwsze zdania, także z drugiego akapitu, bo tam jest powód."""
    head = " ".join(re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", part) for part in answer.strip().split("\n\n")[:2])
    return " ".join(s.strip() for s in _SENTENCE.findall(clean(head))[:2] if s.strip())
