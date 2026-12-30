"""Alerty jednej kampanii ze stanem: nowy, omówiony, chciany przez gracza, zniknął, wrócił.

Sama lista alertów nie mówi, co jest ważne i o czym już była mowa: „Mało ziem korony” trwało w teście od dawna, więc
przy „czy coś zrobiłem źle?” nie doszło nic nowego i Supporter milczał. Stan nadaje program. Model tylko zaznacza
ukrytym znacznikiem, o czym właśnie powiedział, a „gracz tak chce” przechodzi wyłącznie ze słowami gracza.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from eu4_supporter.agent.marks import AlertMark
from eu4_supporter.campaign import date_key
from eu4_supporter.rules import GAME, Checked, rules

NEW, WORSE, BACK, GONE = "nowy", "gorszy", "wrócił", "zniknął"
TOLD, WANTED = "omówiony", "gracz tak chce"
OPEN = "trwa, nieomówiony"
MAX_KEPT = 80
MAX_HOW = 240
BEFORE_LOADING = " (sprzed wczytania gry: sprawdź, czy to aktualne)"

HEAD = ("[Alerty tej kampanii. Stan nadał program. Obowiązuje tylko ta, najnowsza lista.")


@dataclass(frozen=True)
class Watch:
    nr: int
    key: str
    text: str
    since: str | None              # od kiedy w grze trwa
    run: str | None
    level: float | None = None     # im więcej, tym gorzej
    base: float | None = None      # poziom, od którego liczymy „gorszy”
    event: str = NEW               # co model ma dopiero zobaczyć; "" gdy już widział
    told: bool = False
    wanted: str = ""               # słowa gracza
    over: bool = True              # False: wartość wraca do normy, więc o niej nie mówimy
    ended: str | None = None       # od kiedy go nie ma
    how: str = ""                  # co się zmieniło, gdy ostatnio znikał
    before: str = ""               # kiedy trwał poprzednio
    asleep: bool = False           # teraz nieważny (żołd w pokoju, gdy trwa wojna), ale słowa gracza mają przetrwać

    @property
    def status(self) -> str:
        return self.event or (WANTED if self.wanted else TOLD if self.told else OPEN)

    @property
    def quiet(self) -> bool:
        """Program o nim milczy, dopóki gracz nie zapyta o całość."""
        return not self.event and (self.told or bool(self.wanted))

    @property
    def line(self) -> str:
        kind = "przypomnienie gry" if self.key.startswith(f"{GAME}:") else "PRÓG"
        when = f"od {self.since or '?'} do {self.ended}" if self.event == GONE else f"od {self.since or '?'}"
        extra = [f"gracz: „{self.wanted}”" if self.wanted else "",
                 f"poprzednio {self.before}, a gdy znikał, zmieniło się: {self.how or 'nie wiadomo co'}" if self.event == BACK else ""]
        return " | ".join(part for part in (f"alert nr {self.nr}", kind, self.status, when, self.text, *extra) if part)


class AlertLog:
    def __init__(self, items: list[Watch] | None = None, next_nr: int = 1) -> None:
        self.items = items or []
        self.next_nr = max([next_nr, *(item.nr + 1 for item in self.items)])

    def update(self, checked: Checked, *, date: str | None, run: str | None, changes: str = "") -> None:
        """Porównuje to, co jest nie tak teraz, z tym, co było. ``changes``: co się zmieniło od poprzedniego odczytu."""
        self._rewind(date, run)
        signs = {sign.key: sign for sign in checked.signs}
        kept: list[Watch] = []
        for item in self.items:
            source = item.key.partition(":")[0]
            sign = signs.pop(item.key, None)
            if sign is None:
                if source in checked.paused and item.wanted and item.ended is None:
                    kept.append(replace(item, asleep=True))
                    continue
                if source in checked.dropped | checked.paused and item.ended is None:
                    continue   # słowa o jednej wojnie nie uciszają alertu w następnej
                if item.asleep:
                    if source == GAME or source not in checked.known:   # wartość w normie: następny raz to nowa sprawa
                        kept.append(item)
                    continue
                if source in checked.known and item.ended is None:
                    told = item.told or bool(item.wanted) or item.event != NEW   # o czym model nie wiedział, tego nie rozlicza
                    item = replace(item, ended=date or "?", event=GONE if told else "", how=changes[:MAX_HOW])
                elif source != GAME and item.ended is None and item.run != run and not item.text.endswith(BEFORE_LOADING):
                    item = replace(item, text=item.text + BEFORE_LOADING)   # okna z tą wartością nikt jeszcze nie otworzył
                kept.append(item)
                continue
            if item.asleep:
                item = replace(item, asleep=False)
            if item.ended is not None:
                if not sign.over:
                    kept.append(item)
                    continue
                item = Watch(item.nr, item.key, sign.text, date, run, sign.level, sign.level, BACK,
                             how=item.how, before=f"{item.since or '?'}–{item.ended}")
            elif sign.over:
                worse = None not in (sign.level, item.base) and sign.level - item.base >= sign.worse_by > 0
                base = sign.level if worse or item.base is None or sign.level is None else min(item.base, sign.level)
                item = replace(item, text=sign.text, run=run, level=sign.level, base=base, over=True)
                if worse:
                    item = replace(item, event=item.event or WORSE, told=False, wanted="")
            else:
                item = replace(item, text=sign.text, run=run, level=sign.level, over=False)
            kept.append(item)
        for sign in signs.values():
            if sign.over:
                kept.append(Watch(self.next_nr, sign.key, sign.text, date, run, sign.level, sign.level))
                self.next_nr += 1
        kept.sort(key=lambda item: (item.ended is None, item.nr))   # nadmiar tracą najpierw te, których już nie ma
        self.items = sorted(kept[-MAX_KEPT:], key=lambda item: item.nr)

    def _rewind(self, date: str | None, run: str | None) -> None:
        """Gracz wczytał starszy zapis: to, co zaczęło się później, jeszcze się nie zdarzyło."""
        if not date:
            return
        now = date_key(date)
        found = []
        for item in self.items:
            if item.run == run and item.ended is None or date_key(item.since) <= now:
                if item.ended and date_key(item.ended) > now:
                    item = replace(item, ended=None, event="", how="")
                found.append(item)
            elif item.wanted:   # jak ustalenia: gracz dalej tego chce
                found.append(replace(item, since=date, ended=None, event="", how="", asleep=True))
        self.items = found

    def for_model(self, *, full: bool) -> tuple[str, list[int]]:
        """Lista do pytania i numery alertów, które model na niej zobaczy. ``full``: pytanie o całość, nowa rozmowa."""
        opened = {item.key.partition(":")[0] for item in self.items if item.ended is None and item.over and not item.asleep}
        covered = {f"{GAME}:{title}" for rule in rules() if rule.id in opened for title in rule.replaces}   # próg mówi to samo dokładniej
        current = [item for item in self.items if (item.event == GONE if item.ended else item.over)
                   and not item.asleep and item.key not in covered]
        shown = [item for item in current if full or not item.quiet]
        shown.sort(key=lambda item: (item.key.startswith(f"{GAME}:"), item.quiet, not item.event, item.nr))
        hidden = len(current) - len(shown)
        if not current:
            return "", []
        lines = [HEAD, *(item.line for item in shown)]
        if hidden:
            lines.append(f"Poza listą: {hidden}, już omówione albo gracz tak chce. Nie wracaj do nich.")
        return "\n".join(lines) + "]", [item.nr for item in shown]

    def seen(self, numbers: Iterable[int]) -> None:
        """Odpowiedź się udała, więc model te alerty zobaczył."""
        numbers = set(numbers)
        self.items = [replace(item, event="", base=item.base if item.level is None else item.level)
                      if item.nr in numbers and item.event else item for item in self.items]

    def apply(self, marks: Iterable[AlertMark], question: str) -> list[str]:
        """Zapisuje, o czym model powiedział i co gracz uznał za swój wybór. Zwraca, co i dlaczego (do zapisu rozmów)."""
        from eu4_supporter.memory import decided   # memory importuje ten moduł
        report = []
        for mark in marks:
            item = next((item for item in self.items if item.nr == mark.nr), None)
            why = "nie ma takiego numeru" if item is None else \
                "nieznany status" if mark.status not in (TOLD, WANTED) else \
                "gracz tego nie powiedział" if mark.status == WANTED and not (mark.quote and decided(mark.quote, question)) else ""
            report.append(f"{'odrzucone (' + why + ')' if why else 'zapisane'}: nr={mark.nr} {mark.status}")
            if not why:
                done = replace(item, told=True, wanted=mark.quote[:120] if mark.status == WANTED else item.wanted)
                self.items = [done if other is item else other for other in self.items]
        return report

    def merge(self, items: Iterable[Watch]) -> None:
        """Alerty z listy, która okazała się tą samą kampanią. To, co już tu wiemy o tym samym alercie, zostaje."""
        have = {item.key for item in self.items}
        for item in items:
            if item.key not in have:
                self.items.append(replace(item, nr=self.next_nr))
                self.next_nr += 1
