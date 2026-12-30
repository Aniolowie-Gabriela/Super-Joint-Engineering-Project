"""Rady Supportera w jednej kampanii i to, co gracz z nimi zrobił.

Lista idzie do każdego zapytania i nigdy nie jest streszczana. Bez niej Supporter polecił najemników, żeby oszczędzać
rekrutów, a pięć pytań później radził ich rozwiązać.

Radę i jej podstawę zapisuje model ukrytym znacznikiem na końcu odpowiedzi. Datę, numer odczytu i status prowadzi
program, a „przyjęta” i „odrzucona” przechodzą tylko ze słowami, które gracz naprawdę powiedział.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from eu4_supporter.agent.marks import AdviceMark
from eu4_supporter.campaign import date_key
from eu4_supporter.knowledge.search import fold

WAITS, TAKEN, REFUSED, DONE, OLD = "czeka", "przyjęta", "odrzucona", "zrobiona", "nieaktualna"
STATUSES = (WAITS, TAKEN, REFUSED, DONE, OLD)
OPEN = (WAITS, TAKEN)
MIN_TEXT, MAX_TEXT = 8, 220
MAX_NEW = 3
MAX_SHOWN = 30
"""Niezamknięte rady widzi model zawsze, a do tylu wpisów dopełniamy zamkniętymi. Resztę podaje ``campaign_history``."""
MAX_OPEN = 100
"""Bezpiecznik: ok. 7 tys. tokenów w każdym pytaniu."""
MAX_KEPT = 300

_BRACKETS = str.maketrans("[]{}", "()()")   # lista stoi w nawiasie kwadratowym

HEAD = ("[Twoje wcześniejsze rady z tej kampanii i to, co gracz z nimi zrobił. „czeka” znaczy, że nie wiadomo, czy ich "
        "posłuchał. Obowiązuje tylko ta, najnowsza lista.")


@dataclass(frozen=True)
class Advice:
    nr: int
    text: str
    basis: str             # wartości, na których się opierała
    date: str | None       # w grze
    run: str | None
    read: int              # numer odczytu stanu gry, przy którym powstała
    status: str = WAITS
    said: str = ""         # decyzja gracza jego słowami
    changed: str | None = None   # kiedy w grze dostała ten status

    @property
    def line(self) -> str:
        when = f"{self.date or 'data nieznana'}" + (f", odczyt nr {self.read}" if self.read else "")
        parts = (f"rada nr {self.nr}", when, self.status, self.text, f"podstawa: {self.basis}" if self.basis else "",
                 f"gracz: „{self.said}”" if self.said else "")
        return " | ".join(part for part in parts if part)


class AdviceLog:
    def __init__(self, items: list[Advice] | None = None, next_nr: int = 1) -> None:
        self.items = items or []
        self.next_nr = max([next_nr, *(item.nr + 1 for item in self.items)])

    def apply(self, marks: Iterable[AdviceMark], question: str, *, date: str | None, run: str | None, read: int) -> list[str]:
        """Zapisuje rady z jednej odpowiedzi i zmiany starszych. Zwraca, co i dlaczego (do zapisu rozmów)."""
        report, new = [], 0
        for mark in marks:
            why = self._problem(mark, question, new)
            report.append(f"{'odrzucone (' + why + ')' if why else 'zapisane'}: nr={mark.nr} {mark.status} „{mark.text}”")
            if why:
                continue
            if mark.nr is None:
                new += 1
                self.items.append(Advice(self.next_nr, _cut(mark.text), _cut(mark.basis), date, run, read,
                                         mark.status or WAITS, _cut(mark.quote), date if mark.status else None))
                self.next_nr += 1
                continue
            self.items = [replace(item, status=mark.status or item.status, said=_cut(mark.quote) or item.said,
                                  text=_cut(mark.text) or item.text, basis=_cut(mark.basis) or item.basis,
                                  changed=date if mark.status else item.changed)
                          if item.nr == mark.nr else item for item in self.items]
        self.items = self.items[-MAX_KEPT:]
        return report

    def add(self, text: str, status: str, said: str, *, date: str | None, run: str | None, read: int) -> None:
        """Wpis od programu, a nie od modelu."""
        self.items = [*self.items, Advice(self.next_nr, _cut(text), "", date, run, read, status, said, date)][-MAX_KEPT:]
        self.next_nr += 1

    def _problem(self, mark: AdviceMark, question: str, new: int) -> str:
        if mark.status and mark.status not in STATUSES:
            return "nieznany status"
        if re.search(r"https?://|www\.|</?[a-z]", mark.text + mark.basis, re.I):   # sam znak „< 20%” jest w porządku
            return "adres albo znaczniki"
        if mark.status in (TAKEN, REFUSED) and not mark.quote:
            return "decyzja bez słów gracza"
        if mark.quote and not _contains(question, mark.quote):
            return "gracz tego nie powiedział"
        if mark.status in (TAKEN, REFUSED) and not _decided(mark.quote, question):
            return "to nie jest decyzja gracza"
        if mark.nr is not None:
            return "" if any(item.nr == mark.nr for item in self.items) else "nie ma takiego numeru"
        if len(mark.text) < MIN_TEXT:
            return "pusta"
        if new >= MAX_NEW:
            return "za dużo naraz"
        same = _words(mark.text)
        return "już jest" if any(item.status in OPEN and _words(item.text) == same for item in self.items) else ""

    def take(self, items: Iterable[Advice]) -> None:
        """Rady z listy, która okazała się tą samą kampanią."""
        for item in items:
            self.items.append(replace(item, nr=self.next_nr))
            self.next_nr += 1

    def for_model(self, date: str | None) -> str:
        if not self.items:
            return ""
        opened = [item for item in self.items if item.status in OPEN][-MAX_OPEN:]
        closed = [item for item in self.items if item.status not in OPEN]
        shown = opened + closed[max(0, len(closed) - max(0, MAX_SHOWN - len(opened))):]
        left = len(self.items) - len(shown)
        return "\n".join([HEAD, *self._lines(shown, date),
                          *([f"Starszych rad: {left}, podaje je campaign_history."] if left else [])]) + "]"

    def history(self, date: str | None) -> str:
        if not self.items:
            return "Nie mam żadnej rady z tej kampanii."
        return "\n".join(["Rady z tej kampanii, od najstarszej:", *self._lines(self.items, date)])

    @staticmethod
    def _lines(items: Iterable[Advice], date: str | None) -> list[str]:
        def later(item: Advice) -> str:
            if date and date_key(item.date) > date_key(date):
                return " | później niż teraz w grze: gracz wczytał starszy zapis"
            if date and item.changed and date_key(item.changed) > date_key(date):
                return f" | „{item.status}” dopiero {item.changed}, później niż teraz w grze: gracz wczytał starszy zapis, sprawdź to"
            return ""

        return [item.line + later(item) for item in sorted(items, key=lambda item: item.nr)]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _contains(question: str, quote: str) -> bool:
    said, wanted = _words(question), _words(quote)
    return bool(wanted) and any(said[i:i + len(wanted)] == wanted for i in range(len(said) - len(wanted) + 1))


def _decided(quote: str, question: str) -> bool:
    from eu4_supporter.memory import decided   # memory importuje ten moduł
    return decided(quote, question)


def _cut(text: str) -> str:
    text = text.translate(_BRACKETS)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1].rstrip() + "…"
