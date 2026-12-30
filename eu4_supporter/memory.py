"""Pamięć kampanii: krótka lista tego, co gracz sam postanowił. Jeden plik na kampanię w ``data_dir()/kampanie``.

Najgroźniejsze w takiej pamięci jest to, że model zacytuje potem własną radę jako decyzję gracza. Dlatego każdy
nowy wpis musi mieć dosłowny cytat z tego, co gracz właśnie powiedział, a sprawdza to kod, nie model.

Obiekt żyje w wątku rdzenia i tylko on czyta i pisze pliki. Każda zmiana (lista, plik, zdarzenie dla okna) to jeden
krok bez ``await``, więc przerwana tura nie zostawi wpisu, o którym gracz się nie dowiedział.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from eu4_supporter.advice import Advice, AdviceLog
from eu4_supporter.alerts import AlertLog, Watch
from eu4_supporter.agent.marks import Mark
from eu4_supporter.campaign import Save, campaign_key, date_key, read_save, save_folders, saves
from eu4_supporter.config import data_dir, replace_file
from eu4_supporter.consent import consent
from eu4_supporter.contracts import GameStatus, MemoryChanged, MemoryEntry, MemoryNote, SupporterEvent
from eu4_supporter.knowledge.search import fold
from eu4_supporter.plans import Plan, PlanLog
from eu4_supporter.state import Read, StateLog

log = logging.getLogger("eu4_supporter.memory")

MAX_ENTRIES = 15
"""Pełna lista nie wypycha najstarszego wpisu: to zwykle cel całej kampanii. Nowy wchodzi tylko w miejsce innego."""
MIN_TEXT, MAX_TEXT = 10, 160
MAX_QUOTE = 120
MIN_QUOTE_LETTERS = 6
KEPT_RUNS = 20
NEAR_DAYS = 31

NO_CAMPAIGN = "Nie zapisałem tego, bo nie widzę Twojej kampanii w EU4."
NOT_SAVED = "Nie udało się tego zapisać. Powiedz to jednym krótkim zdaniem."
KNOWN_ALREADY = "To już pamiętam."
DISK_NOTE = "Nie mogę tego zapisać na dysku. Spróbuj jeszcze raz."
UNDONE = "Cofnąłem, jest jak przedtem."
PLAN_ID = "plan-"
CHANGED_SINCE = "Później to zmieniłeś, więc zostawiam nową wersję."

_QUESTIONS = frozenset(
    "co jak gdzie kiedy czy ile kto kogo komu ktory ktora ktore ktorego ktorych jaki jaka jakie jakich dlaczego czemu"
    .split())
_FILLERS = frozenset("no to a i okej ok dobra dobrze hej wiec".split())
_CLAUSE = re.compile(r"[.,;:!?…]|\b(?:bo|ale|więc|jednak|ponieważ)\b", re.IGNORECASE)
_PURPOSE = re.compile(r"\b(?:żeby|zeby|aby)(?:m|śmy|smy)?\b", re.IGNORECASE)
"""„Wziąć najemników, żeby oszczędzać rekrutów?” to pytanie, ale jego druga część mówi, na czym graczowi zależy."""
_TOLD = re.compile(r"\b((?:m[oó]wi|powiedzia|(?:do|po)?radzi|ka[zż]|polec|sugerow|proponow)\w*)[\s,]+(?:[żz]eby|aby)\w*",
                   re.IGNORECASE)
"""„Radziłeś, żeby rozwiązać najemników?” to pytanie o słowa Supportera, a nie cel gracza."""
_WANTS = re.compile(r"(?<!po )\b(?:co|kogo|jak(?:i|a|ą|ie|ich|iego|iej)|kt[oó]r\w+)\b[^.,;:!?…]*$", re.IGNORECASE)
"""„Co radzisz, żeby skolonizować Amerykę?” to już cel gracza."""
_NEXT = re.compile(r"\s+(?=i co (?:dalej|teraz|potem)\b|a (?:co|jak)\b)", re.IGNORECASE)
"""„Biorę najemników i co dalej?”: decyzja i pytanie jednym tchem, bez przecinka."""
_SENTENCE = re.compile(r"[^.!?…]+[.!?…]*")
_ASKED = re.compile(r"\b(?:za)?pamietaj|\bzanotuj|\bzapisz (?:sobie|to|ze)\b")


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _parts(text: str) -> list[tuple[list[str], bool]]:
    """Części zdania jako (słowa, czy to cel)."""
    text = _TOLD.sub(lambda told: told[0] if _WANTS.search(text[:told.start()]) else told[1], text)
    return [(words, n > 0) for clause in _CLAUSE.split(text) for n, part in enumerate(_PURPOSE.split(clause))
            if (words := _words(part))]


def said(quote: str, question: str) -> str:
    """"" gdy gracz naprawdę to powiedział i nie było to pytanie; inaczej powód odrzucenia."""
    if consent(quote):
        return "to tylko potakiwanie"
    wanted = _words(quote)
    if sum(map(len, wanted)) < MIN_QUOTE_LETTERS:
        return "za krótki cytat"
    clauses, asks = [], []
    for sentence in _SENTENCE.findall(question):
        parts = _parts(sentence)
        clauses += [words for words, _ in parts]
        asked = iter(_asking([words for words, goal in parts if not goal], sentence.rstrip()[-1:]))
        asks += [False if goal else next(asked) for _, goal in parts]
    spoken = [(word, n) for n, clause in enumerate(clauses) for word in clause]
    # spójniki, na których dzielimy, gracz mógł powiedzieć w środku cytatu
    wanted = [word for words, _ in _parts(quote) for word in words]
    size = len(wanted)
    at = next((i for i in range(len(spoken) - size + 1) if [w for w, _ in spoken[i:i + size]] == wanted), None)
    if not size or at is None:
        return "gracz tego nie powiedział"
    return "to pytanie, nie decyzja" if any(asks[n] for _, n in spoken[at:at + size]) else ""


def decided(quote: str, question: str) -> bool:
    """Czy gracz tymi słowami przyjął albo odrzucił radę. Krótkie „tak”, „nie”, „biorę” liczy się tylko jako osobna
    część wypowiedzi: „a” z „A co z Francją?” nie jest decyzją."""
    question = _NEXT.sub(", ", question)
    words, answer = _words(quote), consent(quote)
    if answer is None and sum(map(len, words)) >= MIN_QUOTE_LETTERS:
        return not said(quote, question)
    if answer == "soft" or not words or set(words) <= _QUESTIONS | _FILLERS:
        return False
    parts = [[*_words(part), *(["?"] if end == "?" else [])]
             for part, end in re.findall(r"([^.,;:!?…]+)([.,;:!?…]?)", question)]
    return any(sum(parts[i:j], []) == words for i in range(len(parts)) for j in range(i + 1, len(parts) + 1))


def _asking(parts: list[list[str]], end: str) -> list[bool]:
    """Które części zdania pytają. Rozpoznana mowa ma znaki, więc rozstrzyga pytajnik: „Po wojnie idę na Moskwę.” to
    plan, a „Warto iść w kolonie?” pytanie. Same słowa pytające liczą się dopiero, gdy brakuje znaku."""
    if end in tuple(".!…"):
        return [False] * len(parts)
    starts = [[word for word in part if word not in _FILLERS][:2] for part in parts]
    words = [start[:1] != [] and (start[0] in _QUESTIONS or start == ["po", "co"]) for start in starts]
    if end == "?" and parts and not any(words):
        words[-1] = True
    return words


@dataclass(frozen=True)
class Entry:
    nr: int
    text: str
    quote: str
    date: str | None
    run: str | None      # w której grze powstał: gdy kampania okaże się inna, przenosimy tylko te wpisy


@dataclass
class Book:
    id: str
    key: str | None = None          # None: nie wiadomo jeszcze, która to kampania (brak zapisu gry)
    tag: str = ""
    country: str = ""
    last_date: str | None = None
    next_nr: int = 1
    entries: list[Entry] = field(default_factory=list)
    state: StateLog = field(default_factory=StateLog)
    advice: AdviceLog = field(default_factory=AdviceLog)
    alerts: AlertLog = field(default_factory=AlertLog)
    plans: PlanLog = field(default_factory=PlanLog)

    @property
    def worth_keeping(self) -> bool:
        """Same odczyty i alerty nie są warte pliku: każde zajrzenie do gry na próbę zostawiałoby po sobie nową kampanię."""
        return bool(self.entries or self.advice.items or self.plans.items or any(alert.wanted for alert in self.alerts.items))


@dataclass(frozen=True)
class _Change:
    before: Entry | Plan | None
    after: Entry | Plan | None

    @property
    def text_pl(self) -> str:
        if isinstance(self.after or self.before, Plan):
            return f"Przypomnę: {self.after.line_pl}." if self.after else f"Nie będę już przypominać: {self.before.goal}."
        return f"Zapamiętałem: „{self.after.text}”" if self.after else f"Zapomniałem: „{self.before.text}”"


def _id(item: Entry | Plan) -> str:
    return f"{PLAN_ID}{item.nr}" if isinstance(item, Plan) else str(item.nr)


def _days(date: str | None) -> int | None:
    """Kolejny dzień gry (miesiąc liczony po 31 dni): tylko do porównania, czy daty są blisko siebie."""
    key = date_key(date)
    return (key[0] * 12 + key[1]) * 31 + key[2] if len(key) == 3 else None


def years_ago(then: str | None, now: str | None) -> str:
    """"41 lat temu"; pusty poniżej roku."""
    a, b = date_key(then), date_key(now)
    if len(a) != 3 or len(b) != 3:
        return ""
    years = b[0] - a[0] - (b[1:] < a[1:])
    if years < 1:
        return ""
    few = years % 10 in (2, 3, 4) and years % 100 not in (12, 13, 14)
    return "rok temu" if years == 1 else f"{years} {'lata' if few else 'lat'} temu"


class CampaignMemory:
    def __init__(self, emit: Callable[[SupporterEvent], None], *, folder: Path | None = None,
                 save_dirs: Callable[[], Iterable[Path]] = save_folders, clock: Callable[[], float] = time.time) -> None:
        self._emit = emit
        self._folder = folder or data_dir() / "kampanie"
        self._save_dirs = save_dirs
        self._clock = clock
        self._lock = asyncio.Lock()
        self.book: Book | None = None
        self.live = False                       # gra działa i widać kampanię: wolno zapisywać
        self.switches = 0                       # ile razy gracz przeszedł do innej kampanii
        self._listed = False                    # okno pokazuje listę; po wyłączeniu gry dalej ją widać
        self._run: str | None = None
        self._since = 0.0                       # zapisy gry młodsze niż to powstały w tej grze
        self._tag: str | None = None
        self._date: str | None = None
        self._writing: dict[Path, tuple[float, int]] = {}
        self._checked: set[tuple[Path, float, int]] = set()
        self._undo: dict[int, list[_Change]] = {}
        self._removed: dict[str, Entry | Plan] = {}
        self._planned: dict[int, list[_Change]] = {}   # plany z odpowiedzi, która jeszcze trwa

    # ------------------------------------------------------------------ która to kampania

    async def observe(self, status: GameStatus) -> bool:
        """Wołane co kilka sekund ze stanem gry. True: to już inna kampania, stara rozmowa jej nie dotyczy."""
        async with self._lock:
            changed = False
            if status.run and status.player_tag:
                if status.run != self._run:
                    changed = await self._enter(status)
                self.live, self._tag, self._date = True, status.player_tag, status.date or self._date
                if self.book and date_key(self.book.last_date)[:2] != date_key(self._date)[:2]:
                    self.keep_date()
                if not self._listed:
                    self.publish()
            else:
                self.live = False
                self.keep_date()
                if status.code == "menu" and self._listed:
                    self._listed = False
                    self._emit(MemoryChanged(known=False))
            changed = await self._prove() or changed
            self.switches += changed
            return changed

    def keep_date(self) -> None:
        """Po tej dacie poznamy jutro kampanię, której nie da się poznać po zapisie gry."""
        if self.book and self.book.worth_keeping and self.book.last_date != self._date:
            self._write(self.book)

    async def _enter(self, status: GameStatus) -> bool:
        started, _, session = str(status.run).rpartition("-")
        first = session == "1" and started.isdigit()
        since = int(started) / 1000 if first else self._clock()
        book = self._load(self._runs().get(str(status.run), ""))
        if book is None:
            key = await asyncio.to_thread(self._key_of_loaded_save, status)
            book = self._by_key(key) if key else None
        returned = book is not None and book.key is not None
        if book is None:
            book = self._continued(status) or Book(uuid.uuid4().hex[:12])
            book.key = key
        if date_key(status.date) < date_key(book.last_date):   # starszy zapis: wojna, która w nim trwa, nie jest nowa
            book.plans.items = [replace(item, wars=None) for item in book.plans.items]
        before, went_back = self.book, date_key(status.date) < date_key(self._date)
        known = before is not None and bool(before.key and book.key)
        changed = before is not None and before.id != book.id and (
            returned or (before.key != book.key if known else self._tag != status.player_tag or went_back))
        self.book, self._run, self._since = book, status.run, since
        self._undo.clear()
        self._removed.clear()
        self._writing.clear()
        self.live = True
        if book.worth_keeping:
            self._bind_run()
        self.publish()
        return changed

    def _key_of_loaded_save(self, status: GameStatus) -> str | None:
        """Wczytana gra musi pochodzić z pliku: ten sam kraj i ten sam rok (autozapis jest co rok), a w roku startu
        dokładnie ta sama data. Dzień startu nic nie znaczy, tak zaczyna każda nowa gra tym krajem."""
        now, keys, same_day = date_key(status.date), set(), set()
        for path, _, _ in saves(self._save_dirs()):
            save = read_save(path)
            then = date_key(save.date) if save else ()
            if not save or save.player != status.player_tag or not now or then[:1] != now[:1] or then > now:
                continue
            key = campaign_key(path)
            start = date_key(key.split(":")[0]) if key else ()
            if key and then != start and (then == now or now[:1] != start[:1]):
                keys.add(key)
                if then == now:
                    same_day.add(key)
        keys = same_day or keys
        return keys.pop() if len(keys) == 1 else None

    def _continued(self, status: GameStatus) -> Book | None:
        """Lista, której kampanii jeszcze nie znamy (ironman albo pierwszy wieczór bez zapisu w trakcie gry): ta sama
        tylko wtedy, gdy gra rusza mniej więcej tam, gdzie ją widzieliśmy. Od dnia startu rusza każda nowa gra."""
        now = _days(status.date)
        near = [book for book in self._books() if book.key is None and book.tag == status.player_tag
                and now is not None and (seen := _days(book.last_date)) is not None and abs(now - seen) <= NEAR_DAYS
                and (11, 11) not in (date_key(status.date)[1:], date_key(book.last_date)[1:])]
        return near[0] if len(near) == 1 else None

    async def _prove(self) -> bool:
        """Zapis zrobiony w trakcie tej gry mówi na pewno, która to kampania. Także „zapisz i wyjdź”."""
        if self.book is None or self._run is None:
            return False
        for path, mtime, size in await asyncio.to_thread(saves, self._save_dirs()):
            stamp = (path, mtime, size)
            if mtime <= self._since or stamp in self._checked:
                continue
            if self._writing.get(path) != (mtime, size):
                self._writing[path] = (mtime, size)   # gra może go jeszcze zapisywać: sprawdzimy za chwilę
                continue
            self._checked.add(stamp)
            save: Save | None = await asyncio.to_thread(read_save, path)
            if save is None or save.player != self._tag:
                continue
            then, now = date_key(save.date), date_key(self._date)
            if (then > now) if self.live else (then < now):
                continue
            key = await asyncio.to_thread(campaign_key, path)
            if key and key != self.book.key:
                return self._recognised(key)
        return False

    def _recognised(self, key: str) -> bool:
        book, target = self.book, self._by_key(key)
        assert book is not None
        mine = [entry for entry in book.entries if entry.run == self._run]
        reads = [read for read in book.state.reads if read.run == self._run]
        advice = [item for item in book.advice.items if item.run == self._run]
        plans = [item for item in book.plans.items if item.run == self._run]
        if target is None and len(mine) == len(book.entries) and len(advice) == len(book.advice.items) \
                and len(plans) == len(book.plans.items):
            book.key = key
            if book.worth_keeping:
                self._write(book)
            return False
        mistaken = book.key is not None
        target = target or Book(uuid.uuid4().hex[:12], key)
        log.info("Kampania rozpoznana po zapisie gry; przenoszę wpisy z tej gry: %s", len(mine))
        for entry in mine:
            target.entries.append(replace(entry, nr=target.next_nr))
            target.next_nr += 1
        book.entries = [entry for entry in book.entries if entry not in mine]
        target.advice.take(advice)
        book.advice.items = [item for item in book.advice.items if item not in advice]
        target.plans.take(plans)
        book.plans.items = [item for item in book.plans.items if item not in plans]
        target.alerts.merge(book.alerts.items if book.key is None else [i for i in book.alerts.items if i.run == self._run])
        target.state.take(reads)
        book.state = StateLog([read for read in book.state.reads if read.run != self._run], book.state.next_nr)
        self.book = target
        self._undo.clear()
        self._removed.clear()
        if self._write(target):
            if book.key is None and not book.worth_keeping:
                self._path(book.id).unlink(missing_ok=True)   # tymczasowa lista weszła w całości do właściwej
            elif mine or advice or plans or reads:
                self._write(book)
        self.publish()
        return mistaken

    # ------------------------------------------------------------------ pliki

    def _path(self, book_id: str) -> Path:
        return self._folder / f"{book_id}.json"

    def _load(self, book_id: str) -> Book | None:
        if not re.fullmatch(r"[0-9a-f]{12}", book_id):
            return None
        try:
            raw = json.loads(self._path(book_id).read_text(encoding="utf-8"))
            entries = [Entry(int(e["nr"]), str(e["text"]), str(e.get("quote", "")), e.get("date"), e.get("run"))
                       for e in raw["entries"]]
            reads = [Read(int(r["nr"]), r.get("date"), str(r["at"]), r.get("run"), str(r["source"]), dict(r["values"]))
                     for r in raw.get("reads", ())]
            return Book(book_id, raw.get("key"), str(raw.get("tag", "")), str(raw.get("country", "")), raw.get("last_date"),
                        max([int(raw.get("next_nr", 1)), *(e.nr + 1 for e in entries)]), entries,
                        StateLog(reads, int(raw.get("next_read", 1))),
                        AdviceLog([Advice(**item) for item in raw.get("advice", ())], int(raw.get("next_advice", 1))),
                        AlertLog([Watch(**item) for item in raw.get("alerts", ())], int(raw.get("next_alert", 1))),
                        PlanLog([Plan(**item) for item in raw.get("plans", ())], int(raw.get("next_plan", 1)), dict(raw.get("said", {}))))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            log.exception("Nie mogę odczytać pamięci kampanii %s", book_id)
            return None

    def _books(self) -> list[Book]:
        try:
            names = [path.stem for path in self._folder.glob("*.json")]
        except OSError:
            return []
        return [book for name in names if (book := self._load(name)) is not None]

    def _by_key(self, key: str) -> Book | None:
        return next((book for book in self._books() if book.key == key), None)

    def _runs(self) -> dict[str, str]:
        try:
            raw = json.loads((self._folder / "gry.json").read_text(encoding="utf-8"))
            return {str(run): str(book) for run, book in raw.items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def _bind_run(self) -> None:
        """Po ponownym uruchomieniu Supportera w środku gry od razu wiadomo, która to pamięć."""
        if self.book is None or self._run is None:
            return
        runs = {run: book for run, book in self._runs().items() if run != self._run}
        runs[self._run] = self.book.id
        try:
            self._dump(self._folder / "gry.json", dict(list(runs.items())[-KEPT_RUNS:]))
        except OSError:
            log.exception("Nie mogę zapisać, której gry dotyczy pamięć")

    def _dump(self, path: Path, value: object) -> None:
        self._folder.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
        replace_file(tmp, path)

    def _write(self, book: Book) -> bool:
        try:
            if book is self.book:
                book.tag, book.last_date = self._tag or book.tag, self._date or book.last_date
            self._dump(self._path(book.id), {
                "id": book.id, "key": book.key, "tag": book.tag, "country": book.country, "last_date": book.last_date,
                "next_nr": book.next_nr, "entries": [asdict(entry) for entry in book.entries],
                "next_advice": book.advice.next_nr, "advice": [asdict(item) for item in book.advice.items],
                "next_alert": book.alerts.next_nr, "alerts": [asdict(item) for item in book.alerts.items],
                "next_plan": book.plans.next_nr, "plans": [asdict(item) for item in book.plans.items], "said": book.plans.said,
                "next_read": book.state.next_nr, "reads": [asdict(read) for read in book.state.reads]})
            if book is self.book:
                self._bind_run()
            return True
        except OSError:
            log.exception("Nie mogę zapisać pamięci kampanii")
            return False

    # ------------------------------------------------------------------ zmiany

    @property
    def known(self) -> Book | None:
        """Kampania, o której jest rozmowa. Po wyłączeniu gry dalej ta ostatnia, w menu gry już żadna."""
        return self.book if self.live or self._listed else None

    def keep(self, book: Book) -> None:
        """Rady i odczyty stanu trafiają do pliku raz na odpowiedź."""
        if book.worth_keeping:
            self._write(book)

    def apply(self, turn_id: int, question: str, marks: Iterable[Mark], book: Book | None) -> list[str]:
        """Zapisuje ustalenia z jednej odpowiedzi. ``book``: pamięć z początku tury (None: nie było widać kampanii).
        Zwraca, co i dlaczego (do zapisu rozmów)."""
        asked = bool(_ASKED.search(fold(question)))
        report: list[str] = []
        planned = self._planned.pop(turn_id, []) if book is not None and book is self.book else []
        if book is None or book is not self.book:
            if asked:
                self._emit(MemoryNote(turn_id, NO_CAMPAIGN, undo=False))
            return ["brak kampanii"] if asked else []
        changes = list(planned)
        report += [f"plan: {change.text_pl}" for change in planned]
        was = list(book.entries)
        for mark in marks:
            why = self._problem(mark, question)
            report.append(f"{'odrzucone (' + why + ')' if why else 'zapisane'}: nr={mark.nr} „{mark.text}” cytat „{mark.quote}”")
            if why:
                continue
            old = next((e for e in book.entries if e.nr == mark.nr), None)
            new = None
            if mark.text:
                nr = old.nr if old else book.next_nr
                book.next_nr = max(book.next_nr, nr + 1)
                new = Entry(nr, mark.text, mark.quote[:MAX_QUOTE], self._date, self._run)
            self._put(old, new)
            changes.append(_Change(old, new))
        if changes and not self._write(book):
            book.entries = was
            self._take_back(book, planned)
            self._emit(MemoryNote(turn_id, DISK_NOTE, undo=False))
        elif changes:
            self._undo[turn_id] = changes
            self._emit(MemoryNote(turn_id, " ".join(change.text_pl for change in changes)))
            self.publish()
        elif asked:
            self._emit(MemoryNote(turn_id, KNOWN_ALREADY if any("już jest" in r for r in report) else NOT_SAVED, undo=False))
        return report

    def _problem(self, mark: Mark, question: str) -> str:
        book = self.book
        assert book is not None
        if mark.nr is not None and all(e.nr != mark.nr for e in book.entries):
            return "nie ma takiego numeru"
        if not mark.text:
            return "" if mark.nr is not None else "pusty"
        if not MIN_TEXT <= len(mark.text) <= MAX_TEXT:   # ucięte „nie chce X, chyba że…” znaczyłoby coś odwrotnego
            return "zła długość"
        if not mark.text.startswith("Gracz "):
            return "nie o graczu"
        if re.search(r"https?://|www\.|[<>\[\]{}]", mark.text):
            return "adres albo znaczniki"
        if why := said(mark.quote, question):
            return why
        if any(_words(e.text) == _words(mark.text) for e in book.entries):
            return "już jest"
        if mark.nr is None and len(book.entries) >= MAX_ENTRIES:
            return "lista pełna"
        return ""

    # ------------------------------------------------------------------ plany

    def plan(self, turn_id: int, book: Book | None, args: dict[str, Any], *, truces: dict[str, str] | None = None) -> str:
        """Plan od modelu (``PLAN_TOOL``). Do końca odpowiedzi jest na próbę: ``drop_plans`` go cofa."""
        if book is None or book is not self.book or not self.live:
            return "NIE ZAPISANE. Nie widać kampanii, więc nie ma gdzie zapisać planu."
        now = {name: seen.value for name, seen in book.state.now(self._run).items()} | (truces or {})
        found = book.plans.prepare(args, now=now, date=self._date, run=self._run, known_alerts=[item.key for item in book.alerts.items])
        if isinstance(found, str):
            return f"NIE ZAPISANE. {found}"
        change = _Change(*found)
        book.plans.put(*found)
        self._planned.setdefault(turn_id, []).append(change)
        return "Plan usunięty." if change.after is None else f"Zapisane jako {change.after.line()}. Gracz zobaczy to pod odpowiedzią i może to cofnąć."

    def drop_plans(self, turn_id: int, book: Book | None) -> None:
        """Odpowiedź się nie udała albo gracz ją przerwał: o jej planach nikt się nie dowiedział."""
        if (planned := self._planned.pop(turn_id, None)) and book is not None:
            self._take_back(book, planned)

    @staticmethod
    def _take_back(book: Book, planned: Iterable[_Change]) -> None:
        for change in reversed(list(planned)):
            book.plans.put(change.after, change.before)

    def _put(self, old: Entry | Plan | None, new: Entry | Plan | None) -> None:
        assert self.book is not None
        if isinstance(new or old, Plan):
            self.book.plans.put(old, new)
            return
        entries = [e for e in self.book.entries if old is None or e.nr != old.nr]
        self.book.entries = sorted([*entries, *([new] if new else [])], key=lambda e: e.nr)

    def undo(self, turn_id: int) -> None:
        changes = self._undo.pop(turn_id, None)
        if not changes or self.book is None:
            return
        was = list(self.book.entries), list(self.book.plans.items)
        for change in reversed(changes):
            item = change.after or change.before
            have = self.book.plans.items if isinstance(item, Plan) else self.book.entries
            if next((e for e in have if e.nr == item.nr), None) == change.after:   # nie było nowszej wersji
                self._put(change.after, change.before)
        if (self.book.entries, self.book.plans.items) == was:
            self._emit(MemoryNote(turn_id, CHANGED_SINCE, undo=False))
            return
        if not self._write(self.book):
            self.book.entries, self.book.plans.items = was
            self._undo[turn_id] = changes
            self._emit(MemoryNote(turn_id, DISK_NOTE))
            return
        self._emit(MemoryNote(turn_id, UNDONE, undo=False))
        self.publish()

    def forget(self, entry_id: str) -> None:
        rows = [*self.book.entries, *self.book.plans.active] if self.book else []
        entry = next((e for e in rows if _id(e) == entry_id), None)
        if entry is not None:
            self._change_list(entry, None)

    def remember(self, entry_id: str) -> None:
        entry = self._removed.get(entry_id)
        if entry is not None and self.book is not None:
            self._change_list(None, entry)

    def _change_list(self, old: Entry | Plan | None, new: Entry | Plan | None) -> None:
        assert self.book is not None
        was = list(self.book.entries), list(self.book.plans.items)
        self._put(old, new)
        if not self._write(self.book):
            self.book.entries, self.book.plans.items = was
            self.publish(DISK_NOTE)
            return
        if old is not None:
            self._removed[_id(old)] = old
        if new is not None:
            self._removed.pop(_id(new), None)
        self.publish()

    # ------------------------------------------------------------------ co widać

    def publish(self, problem: str = "") -> None:
        """Lista dla okna. Gdy gra się wyłączyła, ostatnia lista zostaje; znika dopiero w menu gry."""
        assert self.book is not None
        self._listed = True
        rows = [(e, False) for e in (*self.book.entries, *self.book.plans.active)] + [(e, True) for e in self._removed.values()]
        self._emit(MemoryChanged(True, tuple(
            MemoryEntry(_id(e), e.line_pl, None, removed, plan=True) if isinstance(e, Plan) else MemoryEntry(_id(e), e.text, e.date, removed)
            for e, removed in sorted(rows, key=lambda r: (isinstance(r[0], Plan), r[0].nr))), problem))

    def for_model(self, date: str | None) -> str:
        """Lista przy pytaniu gracza. Wpis z przyszłości znaczy, że gracz wczytał starszy zapis: dalej tego chce, ale
        to, na co się powoływał, mogło się w tej grze jeszcze nie zdarzyć."""
        entries = self.known.entries if self.known is not None else []
        if not entries:
            return ""
        lines = ["[Ustalenia z graczem z tej kampanii. Obowiązuje tylko ta, najnowsza lista. Gdy stan gry mówi co innego, "
                 "ważniejszy jest stan gry."]
        for e in entries:
            later = bool(date) and date_key(e.date) > date_key(date)
            when = ", ".join(t for t in (e.date or "", years_ago(e.date, date),
                                         "później niż teraz w grze: gracz wczytał starszy zapis" if later else "") if t)
            lines.append(" | ".join(t for t in (f"nr {e.nr}", when, e.text, f"jego słowa: „{e.quote}”") if t))
        if len(entries) >= MAX_ENTRIES:
            lines.append("Lista jest pełna: nowy wpis tylko w miejsce innego, z jego numerem.")
        return "\n".join(lines) + "]"
