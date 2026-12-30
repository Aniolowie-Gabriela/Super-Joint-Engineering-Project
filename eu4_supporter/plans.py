"""Plany modelu na jedną kampanię: cel, który wraca sam, gdy spełni się jego warunek.

„Od 1447.09 przygotować wojnę z Granadą” ginęło po kilku pytaniach, bo model nie widzi gry między pytaniami. Plan
zakłada model, a warunku pilnuje program: czyta datę i górny pasek co kilka sekund. Reguły dla wszystkich kampanii to
co innego: ma je zespół w ``progi.toml``, model ich nie tworzy.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from eu4_supporter import rules
from eu4_supporter.campaign import date_key
from eu4_supporter.contracts import ToolSpec
from eu4_supporter.game.procedures import ALERT_FRAMES
from eu4_supporter.knowledge.search import tokenize
from eu4_supporter.state import NOTHING, number

PLAN_TOOL = "campaign_plan"
DATE, VALUE, ALERT, ALERT_GONE, TRUCE = CONDITIONS = ("data", "wartość", "alert się pojawi", "alert zniknie", "koniec rozejmu")
ENDINGS = (ALERT_GONE, TRUCE)
WAR, PEACE = "wybuch wojny", "koniec wojny"
YEARS = {DATE: 2, TRUCE: 16}
"""Po tylu latach plan bez podanego końca wygasa, inaczej po 10. Rozejm po pokoju za 100% trwa 15 lat."""
MAX_ACTIVE = 10
MAX_KEPT = 60
MIN_GOAL, MAX_GOAL, MAX_WHY = 8, 120, 240
READS_SURE = 2
"""Tyle odczytów z rzędu musi mówić to samo o alercie i o liczbie wojen: gra bywa w trakcie rysowania i przez chwilę nie ma żadnego."""
NUMBERS = ("złoto", "siła robocza", "stabilność", "prestiż", "legitymizacja", "korupcja", "punkty ADM", "punkty DIP",
           "punkty MIL", "bilans", "ziemie korony", "utrzymanie fortów")
IN_WINDOWS = NUMBERS[-3:]
"""Tych pól górny pasek nie pokazuje, więc program sprawdza je dopiero przy pytaniu gracza."""
_FORBIDDEN = re.compile(r"https?://|www\.|[<>\[\]{}|]")

HEAD = ("[Plany tej kampanii. Warunków pilnuje program. Obowiązuje tylko ta, najnowsza lista. Przy spełnionym najpierw "
        "sprawdź w stanie gry, czy cel dalej ma sens, i dopiero wtedy powiedz o nim graczowi. O czekających nie wspominaj, "
        "chyba że pytanie ich dotyczy.")


@dataclass(frozen=True)
class Plan:
    nr: int
    goal: str
    why: str
    kind: str                       # jeden z CONDITIONS
    what: str                       # data, nazwa pola, angielski tytuł alertu albo tag kraju
    below: float | None = None
    at_least: float | None = None
    war: bool = False               # przygotowanie wojny: od spełnienia do wybuchu obowiązują progi „plan wojny”
    aloud: bool = False
    loss: str = ""                  # co gracz straci, jeśli się nie dowie
    until: str = ""                 # data wygaśnięcia
    until_event: str = ""           # WAR albo PEACE
    wars: int | None = None         # ile wojen trwało, gdy zaczęliśmy czekać na until_event
    made: str | None = None         # w grze
    run: str | None = None
    fired: str = ""                 # kiedy w grze spełnił się warunek
    seen: bool = False              # model dostał go przy pytaniu
    said: bool = False              # program powiedział go graczowi
    ended: str = ""                 # kiedy w grze wygasł

    @property
    def active(self) -> bool:
        return not self.ended and not (self.seen and not self.war)

    @property
    def when_pl(self) -> str:
        """Warunek zwykłymi słowami, dla gracza i dla modelu."""
        if self.kind == DATE:
            return f"od {self.what}"
        if self.kind == VALUE:
            return f"gdy {self.what}: " + (f"poniżej {_plain(self.below)}" if self.below is not None else f"co najmniej {_plain(self.at_least)}")
        if self.kind == TRUCE:
            return f"gdy skończy się rozejm ({self.what})"
        return f"gdy {'pojawi się' if self.kind == ALERT else 'zniknie'} alert „{self.what}”"

    @property
    def line_pl(self) -> str:
        return f"{self.goal}, {self.when_pl}"

    @property
    def aloud_pl(self) -> str:
        return f"Przypominam: {self.goal}. {_sentence(self.loss or self.why)}"

    def line(self) -> str:
        status = f"SPEŁNIONY {self.fired}" + (", gracz już to usłyszał" if self.said else "") if self.fired and not self.seen else \
            f"w toku od {self.fired}" if self.fired else "czeka"
        ends = " albo ".join(part for part in (self.until, self.until_event) if part)
        return " | ".join(part for part in (
            f"plan nr {self.nr}", status, self.goal, f"warunek: {self.when_pl}", f"powód: {self.why}",
            f"grozi: {self.loss}" if self.loss else "", f"wygasa: {ends}" if ends else "") if part)


class PlanLog:
    def __init__(self, items: list[Plan] | None = None, next_nr: int = 1, said: dict[str, str] | None = None) -> None:
        self.items = items or []
        self.next_nr = max([next_nr, *(item.nr + 1 for item in self.items)])
        self.said = said or {}                 # próg powiedziany na głos → kiedy; znika, gdy wartość wróci do normy
        self._sure: dict[int, int] = {}
        self._last_wars: int | None = None

    # ------------------------------------------------------------------ zakładanie

    def prepare(self, args: Mapping[str, Any], *, now: Mapping[str, str], date: str | None, run: str | None,
                known_alerts: Iterable[str] = ()) -> tuple[Plan | None, Plan | None] | str:
        """(stary, nowy) plan albo powód odmowy. ``now``: ostatnie wartości, z rozejmem jako „rozejm TAG”.
        ``known_alerts``: źródła alertów, które w tej kampanii już były."""
        nr = args.get("nr")
        old = next((item for item in self.items if item.nr == nr and item.active), None)
        if nr is not None and old is None:
            return f"Nie ma czynnego planu nr {nr}."
        if args.get("remove"):
            return (old, None) if old is not None else "Podaj nr planu do usunięcia."
        goal, why, loss = (" ".join(str(args.get(name) or "").split()) for name in ("goal", "why", "loss"))
        goal = goal.rstrip(".")
        if not MIN_GOAL <= len(goal) <= MAX_GOAL or not why or max(len(why), len(loss)) > MAX_WHY:
            return f"Podaj goal ({MIN_GOAL}–{MAX_GOAL} znaków) i why (do {MAX_WHY} znaków)."
        if _FORBIDDEN.search(goal + why + loss):
            return "Bez adresów, nawiasów i znaczników."
        others = [item for item in self.items if item.active and item is not old]
        if same := next((item for item in others if _same_goal(item.goal, goal)), None):
            return f"Plan nr {same.nr} ma już ten cel („{same.goal}”). Zmień go: podaj nr {same.nr}. Jeśli to inny cel, nazwij go wyraźnie inaczej."
        if len(others) >= MAX_ACTIVE:
            return f"Jest już {MAX_ACTIVE} czynnych planów. Zmień albo usuń któryś z nich."
        found = self._condition(args, now, date, set(known_alerts))
        if isinstance(found, str):
            return found
        aloud = bool(args.get("aloud"))
        if aloud and not loss and found["kind"] not in (DATE, TRUCE):
            return "Na głos idzie tylko to, co ma termin albo grozi stratą: podaj w loss, co gracz straci, albo aloud: false."
        until = _day(args.get("until"))
        if args.get("until") and (until is None or date_key(until) <= max(date_key(date), date_key(found["what"]) if found["kind"] == DATE else ())):
            return "until to data w grze późniejsza niż dziś i niż warunek, np. „1450.1”."
        if until is None:
            start = date_key(found["what"] if found["kind"] == DATE else date)
            until = f"{start[0] + YEARS.get(found['kind'], 10)}.{start[1]}.1" if len(start) == 3 else ""
        war = bool(args.get("war"))
        event = str(args.get("until_event") or "") or (WAR if war else "")
        new = Plan(old.nr if old else self.next_nr, goal, why, **found, war=war, aloud=aloud, loss=loss, until=until,
                   until_event=event, wars=_wars(now), made=date, run=run)
        return old, new

    def _condition(self, args: Mapping[str, Any], now: Mapping[str, str], date: str | None, known: set[str]) -> dict[str, Any] | str:
        kind = args.get("when")
        if kind == DATE:
            day = _day(args.get("date"))
            if day is None:
                return "Podaj date jako rok i miesiąc w grze, np. „1447.9”."
            return "Ta data już minęła: powiedz o tym graczowi teraz." if date_key(day) <= date_key(date) else {"kind": DATE, "what": day}
        if kind == VALUE:
            field, below, at_least = args.get("field"), args.get("below"), args.get("at_least")
            if field not in NUMBERS or (below is None) == (at_least is None):
                return "Przy wartości podaj field i jedno z dwojga: below albo at_least."
            found = {"kind": VALUE, "what": field, "below": below, "at_least": at_least}
            value = number(now[field]) if field in now else None
            return f"Ten warunek jest już spełniony ({field} {now[field]}): powiedz o tym graczowi teraz." \
                if value is not None and _over(value, below, at_least) else found
        if kind in (ALERT, ALERT_GONE):
            title = rules.english(str(args.get("alert") or "").strip())
            up = {rules.english(name).casefold(): rules.english(name) for name in _names(now.get(rules.REMINDERS, NOTHING))}
            if kind == ALERT_GONE:
                return {"kind": kind, "what": up[title.casefold()]} if title.casefold() in up else "Takiego alertu teraz nie ma, więc nie może zniknąć."
            if title.casefold() in up or f"{rules.GAME}:{title}".casefold() in {key.casefold() for key in known}:
                return "Ten alert już w tej kampanii był. O jego powrocie powie sam program (stan „wrócił”): plan niepotrzebny."
            real = {name.rstrip(".").casefold(): name.rstrip(".") for name in ALERT_FRAMES.values()}
            return {"kind": kind, "what": real[title.casefold()]} if title.casefold() in real else \
                f"Nie znam takiego alertu. Znam: {'; '.join(sorted(real.values()))}."
        tag = str(args.get("country") or "").upper()
        if kind != TRUCE or not re.fullmatch(r"[A-Z][A-Z0-9]{2}", tag):
            return "Podaj warunek (when) i to, czego dotyczy: date, field, alert albo country (tag kraju)."
        return {"kind": TRUCE, "what": tag} if now.get(truce_key(tag)) == "tak" else f"Nie widzę teraz rozejmu z {tag}, więc nie ma na co czekać."

    def put(self, old: Plan | None, new: Plan | None) -> None:
        self.items = [item for item in self.items if old is None or item.nr != old.nr]
        if new is not None:
            self.items = sorted([*(item for item in self.items if item.nr != new.nr), new], key=lambda item: item.nr)
            self.next_nr = max(self.next_nr, new.nr + 1)
        spare = [item.nr for item in self.items if not item.active][:max(0, len(self.items) - MAX_KEPT)]
        self.items = [item for item in self.items if item.nr not in spare]

    def take(self, items: Iterable[Plan]) -> None:
        """Plany z listy, która okazała się tą samą kampanią."""
        for item in items:
            self.put(None, replace(item, nr=self.next_nr))

    # ------------------------------------------------------------------ pilnowanie

    @property
    def active(self) -> list[Plan]:
        return [item for item in self.items if item.active]

    @property
    def truces(self) -> list[str]:
        """Kraje, których rozejmu trzeba pilnować."""
        return sorted({item.what for item in self.active if item.kind == TRUCE and not item.fired})

    @property
    def war_near(self) -> bool:
        return any(item.war and item.fired and not item.ended for item in self.items)

    def check(self, values: Mapping[str, str], date: str | None, run: str | None) -> bool:
        """Porównuje warunki z tym, co program właśnie odczytał. True: coś się zmieniło."""
        before = (self.items, dict(self.said))
        self._rewind(date)
        wars = _wars(values)
        steady, self._last_wars = wars if wars == self._last_wars else None, wars
        self.items = [self._checked(item, values, steady, date, run) if not item.ended else item for item in self.items]
        return before != (self.items, self.said)

    def _checked(self, item: Plan, values: Mapping[str, str], wars: int | None, date: str | None, run: str | None) -> Plan:
        if item.until_event and wars is not None:
            # plan przygotowania wojny kończy dopiero ta, która wybuchnie po jego terminie, a nie każda cudza po drodze
            if item.wars is not None and (wars > item.wars and (bool(item.fired) or not item.war) if item.until_event == WAR else wars < item.wars):
                return replace(item, ended=date or "?")
            if item.wars is None or wars != item.wars:   # wojna, na którą nie czekamy, przesuwa punkt odniesienia
                item = replace(item, wars=wars)
        if item.until and date and date_key(date) >= date_key(item.until):
            return replace(item, ended=date)
        if item.made is None and item.kind in ENDINGS and self._lasts(item, values):
            item = replace(item, made=date)
        if item.fired or not self._met(item, values, date):
            return item
        return replace(item, fired=date or "?", run=run)

    @staticmethod
    def _lasts(item: Plan, values: Mapping[str, str]) -> bool:
        """Czy trwa to, na czego koniec plan czeka."""
        return values.get(truce_key(item.what)) == "tak" if item.kind == TRUCE else \
            item.what.casefold() in {rules.english(name).casefold() for name in _names(values.get(rules.REMINDERS, NOTHING))}

    def _met(self, item: Plan, values: Mapping[str, str], date: str | None) -> bool:
        if item.kind in ENDINGS and item.made is None:
            return False
        if item.kind == DATE:
            return bool(date) and date_key(date) >= date_key(item.what)
        if item.kind == VALUE:
            value = number(values[item.what]) if item.what in values else None
            return value is not None and _over(value, item.below, item.at_least)
        if item.kind == TRUCE:
            return values.get(truce_key(item.what)) == "nie"
        if rules.REMINDERS not in values:
            return False
        up = item.what.casefold() in {rules.english(name).casefold() for name in _names(values[rules.REMINDERS])}
        self._sure[item.nr] = self._sure.get(item.nr, 0) + 1 if up == (item.kind == ALERT) else 0
        return self._sure[item.nr] >= READS_SURE

    def _rewind(self, date: str | None) -> None:
        """Gracz wczytał starszy zapis: to, co spełniło się albo wygasło później, jeszcze się nie zdarzyło."""
        if not date:
            return
        now = date_key(date)
        self.said = {key: when for key, when in self.said.items() if date_key(when) <= now}
        found = []
        for item in self.items:
            if date_key(item.ended) > now:
                item = replace(item, ended="", wars=None)
            if date_key(item.fired) > now:
                item = replace(item, fired="", seen=False, said=False)
            if item.kind in ENDINGS and date_key(item.made) > now:
                item = replace(item, made=None)   # w tym zapisie rozejmu albo alertu może jeszcze nie być: czekamy, aż się zacznie
            found.append(item)
        self.items = found

    def to_say(self, values: Mapping[str, str], date: str | None) -> list[str]:
        """Co program ma teraz powiedzieć na głos, każde raz: spełnione plany z terminem i przekroczone progi, przez
        które gracz coś traci."""
        said = []
        for item in self.items:
            if item.aloud and item.fired and not item.said and not item.seen and not item.ended:
                self.items = [replace(other, said=True) if other is item else other for other in self.items]
                said.append(item.aloud_pl)
        for key, text, state in rules.aloud(values, date, war_near=self.war_near):
            if state == rules.NORMAL:
                self.said.pop(key, None)
            elif state == rules.OVER and key not in self.said:
                self.said[key] = date or "?"
                said.append(text)
        return said

    # ------------------------------------------------------------------ dla modelu

    def for_model(self) -> tuple[str, list[int]]:
        """Lista do pytania i numery spełnionych planów, które model na niej zobaczy."""
        shown = sorted(self.active, key=lambda item: (not item.fired or item.seen, item.nr))
        if not shown:
            return "", []
        return "\n".join([HEAD, *(item.line() for item in shown)]) + "]", [item.nr for item in shown if item.fired]

    def seen(self, numbers: Iterable[int]) -> None:
        """Odpowiedź się udała, więc te plany model już dostał. Plan odpala się raz."""
        numbers = set(numbers)   # plan przesunięty w tej odpowiedzi ma ten sam numer, ale znów czeka
        self.items = [replace(item, seen=True) if item.nr in numbers and item.fired else item for item in self.items]


def truce_key(tag: str) -> str:
    return f"rozejm {tag}"


def _names(value: str) -> list[str]:
    return [] if value == NOTHING else [name.strip() for name in value.split(";") if name.strip()]


def _wars(values: Mapping[str, str]) -> int | None:
    return len(_names(values[rules.WARS])) if rules.WARS in values else None


def _over(value: float, below: float | None, at_least: float | None) -> bool:
    return value < below if below is not None else value >= (at_least or 0)


def _day(text: Any) -> str | None:
    """„1447.09” → „1447.9.1”; None, gdy to nie data z czasu gry."""
    found = re.fullmatch(r"(\d{4})\.(\d{1,2})(?:\.(\d{1,2}))?", str(text or "").strip())
    if found is None:
        return None
    year, month, day = int(found[1]), int(found[2]), int(found[3] or 1)
    return f"{year}.{month}.{day}" if 1444 <= year <= 1821 and 1 <= month <= 12 and 1 <= day <= 31 else None


def _same_goal(one: str, other: str) -> bool:
    """Jeden cel ma wszystkie słowa drugiego. „Galery przed wojną z Granadą” i „piechota przed wojną z Granadą” to dwa etapy."""
    a, b = set(tokenize(one)), set(tokenize(other))
    return bool(a and b) and (a <= b or b <= a) and len(a & b) >= 0.6 * max(len(a), len(b))


def _plain(value: float | None) -> str:
    return f"{value:g}".replace(".", ",") if value is not None else "?"


def _sentence(text: str) -> str:
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else f"{text}."


PLAN_SPEC = ToolSpec(
    name=PLAN_TOOL,
    kind="read",   # niczego w grze nie zmienia
    description=(
        "Zapisuje plan na później w tej kampanii: cel, który wróci do ciebie sam, gdy spełni się warunek. Warunku pilnuje "
        "program, także między pytaniami. Kiedy użyć: gdy z rozmowy wynika coś, co trzeba zrobić dopiero później, np. "
        "przygotować wojnę od podanej daty, wrócić do sprawy, gdy uzbiera się złoto, uderzyć po końcu rozejmu. Kiedy nie: do "
        "rzeczy na teraz, do przypomnień gry, które wracają (o nich mówi stan „wrócił”), do ogólnych zasad gry ani na zapas. "
        "W goal wpisz cel, a nie gotowy rozkaz: za kilka lat sytuacja będzie inna. Ten sam nr zmienia plan, a nr z remove: true "
        "usuwa go, gdy gracz zmienił zdanie albo cel jest już załatwiony. Graczowi pokaże to program, więc o zapisie nie pisz."),
    input_schema={
        "type": "object",
        "properties": {
            "nr": {"type": "integer", "minimum": 1, "description": "Numer planu z listy, gdy go zmieniasz albo usuwasz."},
            "remove": {"type": "boolean", "description": "true: usuń plan o tym numerze."},
            "goal": {"type": "string", "description": "Cel w kilku słowach, np. „Wojna z Granadą”."},
            "why": {"type": "string", "description": "Dlaczego to ważne, jedno zdanie."},
            "when": {"type": "string", "enum": list(CONDITIONS), "description": "Rodzaj warunku."},
            "date": {"type": "string", "description": "Przy „data”: rok i miesiąc w grze, np. „1447.9”."},
            "field": {"type": "string", "enum": list(NUMBERS), "description": "Przy „wartość”: pole stanu gry."},
            "below": {"type": "number", "description": "Przy „wartość”: spełnione, gdy pole spadnie poniżej."},
            "at_least": {"type": "number", "description": "Przy „wartość”: spełnione, gdy pole dojdzie do tej liczby."},
            "alert": {"type": "string", "description": "Przy alercie: angielski tytuł przypomnienia gry."},
            "country": {"type": "string", "description": "Przy „koniec rozejmu”: tag kraju, np. „GRA”."},
            "war": {"type": "boolean", "description": "true: to przygotowanie wojny. Od spełnienia program pilnuje żołdu na 100%."},
            "aloud": {"type": "boolean", "description": "true: program powie to graczowi na głos od razu. Tylko, gdy jest termin "
                                                        "albo grozi strata."},
            "loss": {"type": "string", "description": "Co gracz straci, jeśli się nie dowie. Potrzebne przy aloud bez terminu."},
            "until": {"type": "string", "description": "Kiedy plan przestaje mieć sens: rok i miesiąc w grze."},
            "until_event": {"type": "string", "enum": [WAR, PEACE], "description": "Zdarzenie, po którym plan wygasa."},
        },
        "additionalProperties": False,
    },
)
