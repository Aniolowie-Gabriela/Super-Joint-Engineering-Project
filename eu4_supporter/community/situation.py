"""Sytuacja gracza dołączana do pytania o rady graczy.

Badacz widział dotąd tylko pytanie i kraj, więc radził „weź Exploration” komuś, kto ją ma od lat, albo
sojusz z krajem, który jest rywalem gracza. Sytuację składa program z tego, co model i tak już odczytał
z gry: nic nie kosztuje, nie wymaga nowych kliknięć i nie zależy od tego, czy model o niej wspomni.
"""

from __future__ import annotations

import json
import re
from typing import Any

OVERVIEW = "game_country_overview"
STATE_TOOLS = frozenset({
    OVERVIEW, "game_advisor_candidates", "game_alerts", "game_edicts", "game_estate_privileges", "game_estates",
    "game_events", "game_rival_candidates", "game_parliament_issues", "game_tooltip", "game_ui_read", "tongs_country",
    "tongs_province", "tongs_ui_find", "tongs_units",
})
"""Odczyty stanu gry. Bez plików gry i notatek: to wiedza ogólna, a nie sytuacja tego gracza."""
MAX_READ = 5000
MAX_TOTAL = 12000
OVERVIEW_YEARS = 1
"""Przegląd starszy o więcej lat gry opisuje już inny kraj: badacz radziłby na dawną wojnę i dawny skarbiec."""
EARLIER = "(Odczyt sprzed wcześniejszego pytania: gracz mógł od tego czasu coś już zmienić.)\n"
_HEAD = re.compile(r"^Stan kraju ([A-Z][A-Z0-9]{2})(?:, (\d+)\.)?")


class Situation:
    """Ostatni przegląd kraju z rozmowy i odczyty z bieżącej odpowiedzi."""

    def __init__(self) -> None:
        self.country_tag: str | None = None
        """Kraj gracza: gdy model nie poda kraju, rada ukształtowana jego sytuacją nie może uchodzić za ogólną."""
        self._year: int | None = None
        self._date = ""
        self._overview = ""
        self._earlier = False   # przegląd z wcześniejszego pytania: gracz mógł od tego czasu coś kliknąć
        self._reads: dict[str, str] = {}

    def new_conversation(self) -> None:
        self.forget()
        self.country_tag = None

    def forget(self) -> None:
        """Nic, co było odczytane, już nie obowiązuje: nowa rozmowa albo Supporter właśnie zmienił coś w grze."""
        self._overview = ""
        self._reads.clear()

    def new_turn(self, date: str | None = None, country_tag: str | None = None) -> None:
        """Szczegóły z poprzednich odpowiedzi mogą być nieaktualne; przegląd ma datę, więc zostaje.
        ``date``: data w grze (np. ``1512.3.8``)."""
        self._reads.clear()
        self._earlier = True
        self.country_tag = country_tag or self.country_tag
        head = (date or "").partition(".")[0]
        self._year = int(head) if head.isdecimal() else None
        self._date = str(date) if self._year is not None else ""

    def state(self, text: str, whole: bool) -> None:
        """Automatyczny odczyt sprzed odpowiedzi: pełny raport albo tylko to, co widać bez otwierania okien."""
        if whole:
            self._overview, self._earlier = text, False
        else:
            self._reads["stan"] = f"Stan kraju odczytany przed chwilą:\n{text}"

    def add(self, tool: str, args: dict[str, Any], text: str) -> None:
        text = text.strip()
        if tool not in STATE_TOOLS or not text:
            return
        if tool == OVERVIEW:
            self._overview, self._earlier = text, False
            return
        key = f"{tool} {json.dumps(args, ensure_ascii=False, sort_keys=True)}"
        self._reads.pop(key, None)  # nowszy odczyt tego samego zastępuje starszy i idzie na koniec
        self._reads[key] = text

    def text(self, country_tag: str | None = None) -> str:
        """Data, przegląd, potem odczyty od najnowszego, razem ok. ``MAX_TOTAL`` znaków. Przegląd innego
        kraju niż ``country_tag`` albo sprzed lat odpada."""
        parts = [f"Data w grze: {self._date}"] if self._date else []
        if self._overview and self._current(country_tag):
            parts.append((EARLIER if self._earlier else "") + _cut(self._overview, MAX_READ))
        room = MAX_TOTAL - sum(map(len, parts))
        for text in reversed(self._reads.values()):
            piece = _cut(text, min(MAX_READ, room))
            if len(piece) < 80 and len(piece) < len(text):
                break  # zostałby strzęp
            parts.append(piece)
            room -= len(piece)
        return "\n\n".join(parts)

    def _current(self, country_tag: str | None) -> bool:
        head = _HEAD.match(self._overview)
        if head is None:
            return True
        if country_tag and head.group(1) != country_tag.strip().upper():
            return False
        return self._year is None or head.group(2) is None or abs(self._year - int(head.group(2))) <= OVERVIEW_YEARS

    def year_for(self, country_tag: str | None = None) -> int | None:
        """Rok w grze, a gdy gra nie odpowiada: rok przeglądu, który idzie do badacza."""
        if self._year is None and self._overview and self._current(country_tag):
            head = _HEAD.match(self._overview)
            return int(head.group(2)) if head and head.group(2) else None
        return self._year


def _cut(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 0:
        return ""
    cut = text[:limit]
    line = cut.rfind("\n")
    return cut[:line] if line > limit // 2 else cut
