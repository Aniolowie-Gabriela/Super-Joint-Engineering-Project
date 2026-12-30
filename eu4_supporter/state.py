"""Stan gry, który program sam dokleja do każdego pytania, i historia wcześniejszych wartości.

Model dostaje najwyżej jedną, aktualną wartość każdego pola. Poprzednie zostają tutaj i sięga się po nie narzędziem
``campaign_history``. Sama data z gry nie wystarcza do ich odróżnienia: przed odpauzowaniem Anglia testera miała na
1444.11.11 kolejno 71, 39, 899 i 824 dukatów. Dlatego każdy odczyt ma własny numer i czas rzeczywisty.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from eu4_supporter.campaign import date_key
from eu4_supporter.contracts import ToolOutcome, ToolSpec
from eu4_supporter.knowledge.search import fold

STATE_TOOL = "game_state"
"""Nazwa automatycznego odczytu w zapisie rozmów. Model go nie wywołuje: dostaje go z każdym pytaniem."""
HISTORY_TOOL = "campaign_history"

WINDOW_FIELDS = ("bilans", "ziemie korony")
"""Najważniejsze pola, których gra nie pokazuje bez otwierania okna gracza."""
LISTS = ("rywale", "sojusze", "małżeństwa", "poddani", "wojny", "doradcy", "przywileje", "przypomnienia gry")
"""Pola z listą rozdzieloną średnikami: pokazujemy, co doszło i co zniknęło."""
FIELDS = (
    "złoto", "bilans", "dochody", "wydatki", "odsetki", "pożyczki", "utrzymanie fortów", "technologia", "siła robocza", "stabilność", "prestiż", "legitymizacja", "korupcja",
    "punkty ADM", "punkty DIP", "punkty MIL", "ziemie korony", "stany", "suwaki budżetu", *LISTS,
)
JUMPS = {"złoto": 50, "siła robocza": 1000, "punkty ADM": 50, "punkty DIP": 50, "punkty MIL": 50, "prestiż": 10,
         "legitymizacja": 10, "bilans": 2, "utrzymanie fortów": 1}
"""Od jakiej różnicy podajemy poprzednią wartość (i musi to być co najmniej ćwierć poprzedniej). Reszta pól: przy
każdej zmianie."""
QUIET = frozenset({"dochody", "wydatki", "odsetki", "stany", "suwaki budżetu"})
"""Zmian tych pól nie wymieniamy: jest ich dużo i rzadko coś znaczą. W historii są."""
MAX_READS = 400
MAX_LINES = 30
NOTHING = "brak"

_WHOLE = re.compile(
    r"od czego (?:mam |mozna |najlepiej )?zacz|co (?:my |ja |mam )?(?:dokladnie |konkretnie )?"
    r"(?:dalej|teraz (?:rob(?:ic|imy|ie)\b|zrob|mam)|rob(?:ic|imy|ie)\b)|co teraz\W*$|co mam zrob\w*\W*$|(?:co|cos) jeszcze"
    r"|na poczatek|\b(?:przed|po) odpauz|(?:moge|mozna|mozemy) (?:juz )?(?:odpauz|rusz)|strategi|priorytet|najwazniejsz"
    r"|jak (?:mi |nam )?(?:idzie|stoje|stoimy)|jest (?:git|ok|dobrze|spoko)\b|\bocen(?:|isz|iasz|iacie)\b"
    r"|zrobil\w* (?:cos )?(?:zle|nie tak)|(?:bylo|jest|poszlo) (?:cos )?(?:zle|nie tak)\b|zapomnia|co sie dzieje|sytuacj"
    r"|(?:zrobil|robil)bys|bys (?:\w+ )?(?:zrobil|robil)")
_WINDOW = re.compile(r"\bokn|\bokien|\bevent|\bwydarz|\bzaklad")
_NUMBER = re.compile(r"[-+−]?\d[\d,. ]*")


def about_the_whole(question: str) -> bool:
    """Czy gracz pyta o całość („od czego zacząć?”, „co zrobiłem źle?”). Wtedy program czyta pełny raport, choć ten na
    około sekundę otwiera okno kraju. Nie, gdy mowa o otwartym oknie: raport by je zasłonił. Pomyłka nie szkodzi:
    model może poprosić o raport sam."""
    text = fold(question)
    return bool(_WHOLE.search(text)) and not _WINDOW.search(text)


@dataclass(frozen=True)
class Read:
    """Jeden odczyt gry. ``values``: tylko pola, które się zmieniły od poprzedniego odczytu tej samej gry."""

    nr: int
    date: str | None       # w grze
    at: str                # naprawdę
    run: str | None        # jedna ciągła gra: po wczytaniu innego zapisu zaczyna się nowa
    source: str
    values: dict[str, str]


@dataclass(frozen=True)
class Now:
    value: str
    nr: int
    date: str | None


class StateLog:
    """Odczyty jednej kampanii: ostatnia wartość każdego pola i to, jak się zmieniały."""

    def __init__(self, reads: list[Read] | None = None, next_nr: int = 1) -> None:
        self.reads = reads or []
        self.next_nr = max([next_nr, *(read.nr + 1 for read in self.reads)])
        self._run: str | None = None
        self._now: dict[str, Now] = {}
        self._last = 0

    def now(self, run: str | None) -> dict[str, Now]:
        """Ostatnie wartości w tej grze. Po wczytaniu innego zapisu wcześniejsze już nie obowiązują."""
        if run != self._run or not self._now:
            self._run, self._now, self._last = run, {}, 0
            for read in self.reads:
                if read.run == run:
                    self._last = read.nr
                    self._now |= {name: Now(value, read.nr, read.date) for name, value in read.values.items()}
        return self._now

    def take(self, reads: list[Read]) -> None:
        """Odczyty z listy, która okazała się tą samą kampanią."""
        for read in reads:
            self.reads.append(replace(read, nr=self.next_nr))
            self.next_nr += 1
        self._now = {}

    def add(self, values: Mapping[str, str], *, date: str | None, run: str | None, at: str, source: str) -> tuple[int, str]:
        """Zapisuje odczyt. Zwraca jego numer i zdanie o tym, co się zmieniło (puste: nic godnego uwagi)."""
        now, before = self.now(run), self._last
        nr, self.next_nr = self.next_nr, self.next_nr + 1
        changed = {name: value for name, value in values.items() if name not in now or now[name].value != value}
        told = [text + self._since(now[name], before) for name, value in changed.items()
                if name in now and (text := change(name, now[name].value, value))]
        if changed:
            self.reads = [*self.reads, Read(nr, date, at, run, source, changed)][-MAX_READS:]
        now |= {name: Now(value, nr, date) for name, value in values.items()}
        self._last = nr
        return nr, f"Zmiany od odczytu nr {before}: {'; '.join(told)}." if told else ""

    @staticmethod
    def _since(seen: Now, before: int) -> str:
        """Bilans i ziemia korony są tylko w pełnym raporcie, więc poprzednia wartość bywa starsza niż ostatni odczyt."""
        return "" if seen.nr == before else f" [poprzednio: odczyt nr {seen.nr}, {seen.date or 'data nieznana'}]"

    def older(self, run: str | None, fresh: Mapping[str, str]) -> str:
        """Najważniejsze wartości, których ten odczyt nie objął."""
        known = [(name, self.now(run).get(name)) for name in WINDOW_FIELDS if name not in fresh]
        said = [f"{name} {seen.value} (odczyt nr {seen.nr}, {seen.date or 'data nieznana'})" for name, seen in known if seen]
        unread = [name for name, seen in known if not seen]
        lines = [f"Z wcześniejszego odczytu, mogły się zmienić: {'; '.join(said)}."] if said else []
        lines += [f"Jeszcze nie odczytane: {', '.join(unread)}."] if unread else []
        return " ".join([*lines, "Aktualne poda game_country_overview."]) if lines else ""

    def history(self, name: str, date: str | None) -> str:
        """Wcześniejsze wartości pola, od najnowszej. Bez tych, które gracz cofnął, wczytując starszy zapis: z każdej
        gry liczy się tylko to, co było przed datą, od której zaczęła się następna."""
        rows: list[Read] = []
        skipped: list[Read] = []
        edge, newer = date, None
        for read in reversed(self.reads):
            if newer is not None and read.run != newer.run and newer.date and not (edge and date_key(edge) < date_key(newer.date)):
                edge = newer.date
            newer = read
            if name in read.values and not (edge and date_key(read.date) > date_key(edge)):
                rows.append(read)
            elif name in read.values and not (date and date_key(read.date) > date_key(date)):
                skipped.append(read)
        if not rows:
            return f"Pole „{name}”: nie mam żadnego odczytu z tej kampanii."
        lines = [f"- {read.values[name]} ({read.date or 'data nieznana'}, odczyt nr {read.nr}, {read.at[:16].replace('T', ' ')})"
                 for read in rows[:MAX_LINES]]
        if skipped:   # z samych dat nie wiadomo, którą z gier gracz potem ciągnął
            first, last = (pick((read.date or "" for read in skipped), key=date_key) for pick in (min, max))
            lines.append(f"Pominięte odczyty z {first}–{last}: gracz wczytał potem starszy zapis i nie wiadomo, z której gry "
                         "pochodzą. Historia może mieć tu lukę.")
        return "\n".join([f"Pole „{name}” w tej kampanii, od najnowszej wartości. Podane są tylko zmiany:", *lines])


def change(name: str, old: str, new: str) -> str:
    """„złoto 899 (było 39)”; pusty, gdy zmiana jest zwyczajna."""
    if name in QUIET:
        return ""
    if name == "wojny":   # wynik zmienia się co chwilę, a numery się przesuwają: liczy się tylko, ile ich jest
        was, now = (0 if text == NOTHING else len(text.split("; ")) for text in (old, new))
        return f"wojny: {now} (było {was})" if was != now else ""
    if name in LISTS:
        was, now = (["" if part == NOTHING else part for part in text.split("; ")] for text in (old, new))
        came, went = ([part for part in a if part and part not in b] for a, b in ((now, was), (was, now)))
        said = [f"{what} {', '.join(parts)}" for what, parts in (("doszło", came), ("zniknęło", went)) if parts]
        return f"{name}: {', '.join(said)}" if said else ""
    a, b = number(old), number(new)
    if a is not None and b is not None and name in JUMPS and abs(b - a) < max(JUMPS[name], abs(a) / 4):
        return ""
    return f"{name} {new} (było {old})"


def number(text: str) -> float | None:
    """„9,267” i „103k” jako liczby."""
    found = _NUMBER.search(text)
    if found is None:
        return None
    digits = found[0].replace(",", "").replace(" ", "").replace("−", "-").rstrip(".")
    try:
        value = float(digits)
    except ValueError:
        return None
    return value * {"k": 1e3, "m": 1e6}.get(text[found.end():found.end() + 1].lower(), 1)


ADVICE = "rady"

HISTORY_SPEC = ToolSpec(
    name=HISTORY_TOOL,
    description=(
        "Wcześniejsze wartości jednego pola stanu gry z tej kampanii, z datami i numerami odczytów, albo wszystkie twoje "
        "rady (field: rady). Kiedy użyć: gdy odpowiedź zależy od tego, jak coś się zmieniało (ile złota ubyło, od kiedy "
        "ktoś jest rywalem, co gracz przestawił). Kiedy nie: do aktualnych wartości i ostatnich rad, bo te masz przy "
        "pytaniu gracza."),
    input_schema={"type": "object", "properties": {"field": {"type": "string", "enum": [*FIELDS, ADVICE]}},
                  "required": ["field"], "additionalProperties": False},
    kind="read",
)


def said_outcome(text: str) -> ToolOutcome:
    return ToolOutcome([{"type": "text", "text": text}])


def head(nr: int, *, date: str | None, country: str | None, paused: bool | None, whole: bool) -> str:
    parts = [f"odczyt nr {nr}", f"gracz: {country}" if country else "", f"data: {date}" if date else "",
             "" if paused is None else "gra zapauzowana" if paused else "gra biegnie"]
    what = "To cały raport o kraju, nie czytaj go drugi raz. Misji, skutków przywilejów, miejsc w parlamencie i innych krajów " \
        "w nim nie ma: odczytaj je, gdy zależy od nich rada." if whole else \
        "Wydarzeń, przywilejów, budżetu i innych krajów tu nie ma: odczytaj je, gdy są potrzebne."
    return (f"[Stan gry, {', '.join(part for part in parts if part)}. Program odczytał to przed chwilą. Liczby z wcześniejszych "
            f"odpowiedzi mogą być nieaktualne. {what}]")

