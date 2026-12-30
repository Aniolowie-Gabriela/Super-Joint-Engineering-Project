"""Progi i zasady z ``progi.toml``: co w stanie gry jest nie tak, niezależnie od pytania gracza.

Liczy je program, nie model. Wartości leżą w jednym pliku, żeby zespół mógł je zmienić bez ruszania kodu.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from eu4_supporter.campaign import date_key
from eu4_supporter.state import NOTHING, Now, number

FILE = Path(__file__).with_name("progi.toml")
GAME = "gra"
"""Źródło alertów, które pokazuje sama gra."""
REMINDERS, WARS = "przypomnienia gry", "wojny"
OVER, BETWEEN, NORMAL = "za progiem", "wraca", "w normie"
TECH_YEARS = (1350, 1390, 1420, 1440, 1453, 1466, 1479, 1492, 1505, 1518, 1531, 1544, 1557, 1570, 1583, 1596, 1609, 1622,
              1635, 1648, 1661, 1674, 1687, 1700, 1715, 1730, 1745, 1760, 1775, 1790, 1805, 1820, 1835)
"""Lata poziomów technologii z common/technologies (1.37.5, wszystkie trzy rodzaje takie same). Kara dotyczy lat przed
rokiem poziomu, który gracz już ma: na ósmym w 1500 roku gra pokazuje „Ahead of Time: +50.0% (+5 years)”, a 8 to 1505."""


@dataclass(frozen=True)
class Sign:
    """Coś, co właśnie jest nie tak."""

    source: str                  # „gra” albo id progu
    subject: str                 # czego dotyczy, gdy źródło mówi o kilku rzeczach naraz
    text: str
    level: float | None = None   # im więcej, tym gorzej
    worse_by: float = 0
    over: bool = True            # False: już za progiem, ale jeszcze nie w normie

    @property
    def key(self) -> str:
        return f"{self.source}:{self.subject}"


@dataclass(frozen=True)
class Rule:
    id: str
    field: str
    part: str
    below: float | None
    at_least: float | None
    back: float
    worse_by: float
    when: str
    points: float
    without: str
    replaces: tuple[str, ...]
    text: str
    effect: str
    action: str
    limit: str
    aloud: str

    def applies(self, *, war: bool, war_near: bool, reminders: Iterable[str]) -> bool:
        skipped = {"": False, "pokój": war or war_near, "wojna": not war, "plan wojny": war or not war_near}[self.when]
        return not skipped and not (self.without and self.without in reminders)

    def level(self, value: float) -> float:
        return -value if self.below is not None else value

    def over(self, value: float) -> bool:
        return value < self.below if self.below is not None else value >= (self.at_least or 0)

    def normal(self, value: float) -> bool:
        return value >= self.back if self.below is not None else value < self.back


@cache
def _file() -> dict[str, Any]:
    return tomllib.loads(FILE.read_text(encoding="utf-8"))


@cache
def rules() -> tuple[Rule, ...]:
    return tuple(Rule(
        id=raw["id"], field=raw["pole"], part=raw.get("czesc", ""), below=raw.get("ponizej"), at_least=raw.get("od"),
        back=raw["wraca"], worse_by=raw["gorzej_o"], when=raw.get("kiedy", ""), points=raw.get("punkty", 0),
        without=raw.get("bez_przypomnienia", ""), replaces=tuple(raw.get("zastepuje", ())), text=raw["alert"],
        effect=raw["skutek"], action=raw["dzialanie"], limit=raw.get("granica", ""),
        aloud=raw.get("na_glos", ""),
    ) for raw in _file()["prog"])


def approved() -> list[str]:
    """Reguły ogólne zatwierdzone przez zespół."""
    return [" ".join(raw["tresc"].split()) for raw in _file().get("zasada", ()) if raw.get("zatwierdzona") is True]


def only_possible(title: str) -> bool:
    """Przypomnienie gry, które mówi tylko, że coś da się kliknąć."""
    return title.startswith(tuple(_file()["przypomnienia"]["mozliwosci"]))


def measure(rule: Rule, value: str, date: str | None) -> dict[str, float]:
    """Liczby z pola, po jednej na każdą rzecz, o której pole mówi."""
    if rule.field == "suwaki budżetu":
        found = re.search(re.escape(rule.part) + r" (\d+)%", value)
        return {"": float(found[1])} if found else {}
    if rule.field == "stany":
        return {name.strip(): float(share) for name, share in
                re.findall(r"([^;:]+): [^;]*?" + re.escape(rule.part) + r" (\d+(?:\.\d+)?)%", value)}
    if rule.field == "technologia":
        year = (date_key(date) or (0,))[0]
        return {kind: float(TECH_YEARS[int(level)] - year) for kind, level in re.findall(r"(ADM|DIP|MIL) (\d+)", value)
                if year and int(level) < len(TECH_YEARS)}
    one = number(value)
    return {} if one is None else {"": one}


@dataclass(frozen=True)
class Checked:
    signs: list[Sign]
    known: frozenset[str]    # źródła, o których ten odczyt coś mówi: ich alerty mogą zniknąć
    dropped: frozenset[str]  # progi, które teraz nikogo nie obchodzą (np. żołd na wojnie, gdy trwa pokój)
    paused: frozenset[str] = frozenset()   # progi pokojowe w czasie wojny albo tuż przed nią: wrócą po niej


def check(now: Mapping[str, Now], fresh: Iterable[str], date: str | None, *, war_near: bool = False) -> Checked:
    """``now``: ostatnie wartości pól, ``fresh``: pola z tego odczytu. Suwaki i stany gra pokazuje tylko w oknie, więc
    próg bywa liczony ze starszej wartości i wtedy to mówi."""
    fresh = frozenset(fresh)
    signs: list[Sign] = []
    known, dropped, paused = set(), set(), set()
    wars = now.get(WARS)
    reminders = {english(name): name for name in _names(now[REMINDERS].value)} if REMINDERS in now else {}
    for rule in rules():
        if rule.when and wars is None:
            continue
        war = wars is not None and wars.value != NOTHING
        if not rule.applies(war=war, war_near=war_near, reminders=reminders):
            (paused if rule.when == "pokój" and (war or war_near) else dropped).add(rule.id)
            continue
        if (seen := now.get(rule.field)) is None:
            continue
        values = measure(rule, seen.value, date)
        if seen.nr:
            known.add(rule.id)
        old = "" if rule.field in fresh else f" (wartość z odczytu nr {seen.nr}, {seen.date or 'data nieznana'}: sprawdź ją)"
        for subject, value in values.items():
            if rule.normal(value) and not rule.over(value):
                continue
            points = now.get(f"punkty {subject}") if rule.points else None
            over = rule.over(value) and (not rule.points or points is not None and (number(points.value) or 0) >= rule.points)
            said = rule.text.format(wartosc=_plain(value), co=subject)
            signs.append(Sign(rule.id, subject, f"{said}{old}. Skutek: {rule.effect}. Co zrobić: {rule.action}",
                              rule.level(value), rule.worse_by, over))
    if REMINDERS in fresh:
        known.add(GAME)
        signs += [Sign(GAME, title, name) for title, name in reminders.items() if not only_possible(title)]
    return Checked(signs, frozenset(known), frozenset(dropped), frozenset(paused))


def aloud(values: Mapping[str, str], date: str | None, *, war_near: bool = False) -> Iterator[tuple[str, str, str]]:
    """Progi, o których program mówi graczowi od razu, z samych wartości z tego odczytu: (klucz, zdanie, stan)."""
    war = values.get(WARS, NOTHING) != NOTHING
    reminders = [english(name) for name in _names(values.get(REMINDERS, NOTHING))]
    for rule in rules():
        if not rule.aloud or rule.field not in values or not rule.applies(war=war, war_near=war_near, reminders=reminders):
            continue
        for subject, value in measure(rule, values[rule.field], date).items():
            state = OVER if rule.over(value) else NORMAL if rule.normal(value) else BETWEEN
            yield f"{rule.id}:{subject}", rule.aloud.format(wartosc=_plain(value), co=subject), state


def limits(now: Mapping[str, Now]) -> str:
    """Granice, których nie mogą przekroczyć rady Supportera."""
    said = []
    for rule in rules():
        if rule.limit and rule.field in now:
            said += [rule.limit.format(wartosc=_plain(value), co=subject)
                     for subject, value in measure(rule, now[rule.field].value, now[rule.field].date).items()]
    return f"Granica dla twoich rad: {'; '.join(said)}." if said else ""


def possible(now: Mapping[str, Now]) -> list[str]:
    """To, co gra podpowiada jako możliwe do kliknięcia."""
    return [name for name in _names(now[REMINDERS].value) if only_possible(english(name))] if REMINDERS in now else []


def _names(value: str) -> list[str]:
    return [] if value == NOTHING else [name.strip() for name in value.split(";") if name.strip()]


def english(name: str) -> str:
    """„Mało ziem korony (Low Crownland)” → tytuł z gry."""
    found = re.search(r"\(([^()]*)\)$", name)
    return (found[1] if found else name).rstrip(".")


def _plain(value: float) -> str:
    return f"{value:.0f}" if value == int(value) else f"{value:.2f}".rstrip("0").rstrip(".").replace(".", ",")


# ----------------------------------------------------------------------- propozycje z ocen testera

PROPOSALS_HEAD = """\
# Propozycje reguł z ocen testera 1-3 z notatką. Żadna z nich nie działa.
# Dobrą przepisz do eu4_supporter/progi.toml jednym ogólnym zdaniem i ustaw zatwierdzona = true. Jeśli da się ją
# policzyć ze stanu gry, zrób z niej [[prog]]. Uwaga dobra dla jednej kampanii nie musi być dobra dla każdej.
"""


def proposals(rows: Iterable[Mapping[str, Any]]) -> str:
    """Każda ocena 1-3 z notatką jako reguła do zatwierdzenia. ``rows``: tury z oceną (``tester.summary``)."""
    text = [PROPOSALS_HEAD]
    for row in rows:
        if not row.get("turn") or row.get("score") not in (1, 2, 3) or not str(row.get("note") or "").strip():
            continue
        fields = (("tresc", row["note"]), ("skad", f"{row.get('game') or 'gra nieznana'}, ocena {row['score']}, {row.get('at', '')}"),
                  ("pytanie", row.get("question")), ("odpowiedz", _short(row.get("answer"))))
        text.append("\n".join(["[[zasada]]", "zatwierdzona = false",
                               *(f"{name} = {json.dumps(' '.join(str(value or '').split()), ensure_ascii=False)}" for name, value in fields)]) + "\n")
    return "\n".join(text)


def _short(text: Any, size: int = 400) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[:size].rstrip() + "…"
