"""Notatki Supportera: jedna notatka = jeden plik markdown z nagłówkiem (front matter).

Dwa źródła notatek:
- wbudowane (``eu4_supporter/knowledge/seed/*.md``), tylko do odczytu, dostarczane z kodem;
- własne (``data_dir()/wiedza/*.md``), zapisywane przez model narzędziem ``knowledge_save``.
Własna notatka o tym samym id przesłania wbudowaną. Duplikaty łączymy po znormalizowanym
tytule; przy aktualizacji źródła się sumują, a ``history`` zapisuje, co i kiedy doszło.

Nagłówek to linie ``klucz: wartość`` między ``---``; wartość jest JSON-em (poprawny YAML),
a gdy nie jest, traktujemy ją jako zwykły tekst. Liczniki użyć leżą osobno (``uzycia.json``),
żeby otwieranie nie przepisywało notatek.

Model nie szuka w notatkach: dostaje spis tytułów (``index``) dla kraju gracza i zasad ogólnych i otwiera
notatkę po numerze (``use``). ``search`` służy tylko pamięci rad, do rozpoznania tego samego pytania.

Treść rady nie zawiera stanu kampanii (``general.py``). Pytanie, na które odpowiada, stoi w nagłówku
(``question``, ``asked_in``): służy pamięci, modelowi go nie pokazujemy. Starsze notatki miały je w stopce
treści, a w treści bywały kwoty z jednej gry: czyścimy je przy odczycie.

Dwie półki (decyzja właściciela 2026-12-10), widoczne w nagłówku i w wynikach dla modelu:
- „fakty z plików gry” (``shelf``): koszty, warunki, modyfikatory odczytane z plików gry; pewne;
- „rady graczy”: rady społeczności; ``status`` mówi, czy sprawdzono je w plikach gry:
  „do sprawdzenia” (domyślnie), „sprawdzone w plikach”, „poprawione” (treść ma sekcję
  „Poprawka z plików gry:”). Status ustawia tylko weryfikacja (``apply_verification``).
Notatki bez półki (przepisy „jak_w_grze”, własne notatki modelu) zostają jak były.

Ważność po wersji gry (``game_version``), nie po dniach: notatka z półki obowiązuje, dopóki gra ma
tę samą wersję co przy zapisie (``version.py``). Stare notatki bez nowych pól dostają przy odczycie
półkę po tagach (``spolecznosc`` -> rady graczy, ``fakt_z_plikow`` -> fakty), status „do sprawdzenia”
i wersję ``LEGACY_VERSION``; plik zmienia się dopiero przy następnym zapisie tej notatki.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from eu4_supporter.knowledge.general import country_bound, short_title, without_campaign
from eu4_supporter.knowledge.search import BM25Retriever, Retriever, fold
from eu4_supporter.knowledge.version import GAME_VERSION, LEGACY_VERSION, canonical_version
from eu4_supporter.config import replace_file

log = logging.getLogger("eu4_supporter.knowledge")

NoteKind = Literal["strategia", "jak_w_grze", "fakt_z_plikow"]
Confidence = Literal["pewne", "prawdopodobne", "do sprawdzenia"]

KINDS: tuple[str, ...] = ("strategia", "jak_w_grze", "fakt_z_plikow")
CONFIDENCES: tuple[str, ...] = ("pewne", "prawdopodobne", "do sprawdzenia")
DEFAULT_PATCH = "1.37"
MAX_TITLE = 120
MIN_TITLE = 3
MAX_BODY = 1500
MAX_TAGS = 12
MAX_TAG = 30
MAX_SOURCES = 10
MAX_HISTORY = 20
GAME_SOURCE = "gra"
"""Adres źródła dla faktów z plików gry: ``gra`` albo ``gra:common/ideas/00_basic_ideas.txt``."""

SHELF_FACTS = "fakty z plików gry"
SHELF_ADVICE = "rady graczy"
SHELVES: tuple[str, ...] = (SHELF_FACTS, SHELF_ADVICE)
STATUS_UNCHECKED = "do sprawdzenia"
STATUS_VERIFIED = "sprawdzone w plikach"
STATUS_CORRECTED = "poprawione"
STATUS_ADVICE = "porada"
"""Nie ma w niej faktów, więc pliki gry nic o niej nie powiedzą."""
STATUSES: tuple[str, ...] = (STATUS_UNCHECKED, STATUS_VERIFIED, STATUS_CORRECTED, STATUS_ADVICE)
CORRECTION_HEADER = "Poprawka z plików gry:"
COMMUNITY_TAG = "spolecznosc"
"""Tag notatek z ``community_research`` (ten sam co ``researcher.COMMUNITY_TAG``)."""
CHECKED_TAG = "z_weryfikacji"
"""Tag faktów, które zapisało sprawdzanie rady w plikach gry."""
MAX_INDEX = 80
"""Tyle tytułów mieści spis (ok. 2 tys. tokenów). Nadmiar najstarszych rad i faktów odpada, z uwagą w spisie."""

SEED_DIR = Path(__file__).with_name("seed")
USES_FILE = "uzycia.json"
TITLE_WEIGHT = 2  # tytuł i tagi liczą się w rankingu mocniej niż treść


class KnowledgeError(ValueError):
    """Notatka odrzucona; ``str(exc)`` to powód dla modelu."""


@dataclass(frozen=True)
class NoteSource:
    title: str
    url: str


@dataclass(frozen=True)
class Note:
    id: str
    title: str
    kind: str
    body: str
    tags: tuple[str, ...] = ()
    patch: str = DEFAULT_PATCH
    sources: tuple[NoteSource, ...] = ()
    confidence: str = "prawdopodobne"
    created: str = ""
    updated: str = ""
    uses: int = 0
    history: tuple[dict[str, Any], ...] = ()
    seed: bool = False  # wbudowana (tylko do odczytu)
    shelf: str = ""
    """``SHELF_FACTS``, ``SHELF_ADVICE`` albo "" (przepis „jak_w_grze”, własna notatka)."""
    status: str = STATUS_UNCHECKED
    """Wynik sprawdzenia w plikach gry (ma znaczenie dla „rad graczy”)."""
    game_version: str = LEGACY_VERSION
    """Wersja gry przy zapisie; notatka z półki obowiązuje tylko przy tej samej wersji."""
    verification: dict[str, Any] = field(default_factory=dict)
    """Ostatnie sprawdzenie w plikach gry: data, model, liczniki, twierdzenia (zwięźle)."""
    question: str = ""
    """Pytanie, na które odpowiada rada graczy. Bywa w nim stan gry, więc model go nie widzi."""
    asked_in: int | None = None
    """Rok w grze, gdy gracz pytał."""

    @property
    def countries(self) -> tuple[str, ...]:
        """Kraje, których notatka dotyczy; bez nich obowiązuje wszystkich."""
        return tuple(t for t in self.tags if _COUNTRY.fullmatch(t))

    def search_text(self) -> str:
        head = " ".join([self.title, *self.tags])
        return " ".join([head] * TITLE_WEIGHT + [self.body, self.question])

    def is_current(self, game_version: str) -> bool:
        """Notatka z półki obowiązuje tylko dla wersji gry, przy której ją zapisano; bez półki zawsze."""
        return not self.shelf or canonical_version(self.game_version) == canonical_version(game_version)

    def label(self, game_version: str | None = None) -> str:
        """Półka i status na początek wyniku dla modelu, np. „[rada graczy · do sprawdzenia]”."""
        if self.shelf == SHELF_FACTS:
            text = "fakt z plików gry"
        elif self.shelf == SHELF_ADVICE:
            status = {STATUS_VERIFIED: "fakty sprawdzone w plikach", STATUS_CORRECTED: "fakty poprawione — patrz Poprawka",
                      STATUS_ADVICE: "same porady"}.get(self.status, STATUS_UNCHECKED)
            text = f"rada graczy · {status}"
        elif self.kind == "jak_w_grze":
            text = "przepis jak w grze"
        else:
            text = f"własna notatka · {self.confidence}"
        if game_version and not self.is_current(game_version):
            text += f" · zapisana dla wersji {self.game_version}, gra ma {game_version}"
        return f"[{text}]"

    def for_model(self, game_version: str | None = None) -> str:
        """Etykieta, tytuł, treść i jedna linijka o źródłach. Adresy, tagi i daty to dla modelu szum."""
        text = f"{self.label(game_version)} {self.title}\n{self.body.strip()}"
        missing = [c["claim"] for c in self.verification.get("claims") or ()
                   if c.get("type") == "fakt" and c.get("verdict") == "nie znalezione"]
        if missing:
            text += "\nBez potwierdzenia w plikach gry: " + " / ".join(missing)
        web = [urlparse(s.url).netloc.removeprefix("www.") for s in self.sources if is_web_source(s.url)]
        if web:
            text += f"\nŹródła: {len(web)} ({', '.join(dict.fromkeys(web))}), patch {self.patch}."
        return text


@dataclass(frozen=True)
class SearchHit:
    note: Note
    score: float


@dataclass(frozen=True)
class SaveResult:
    note: Note
    created: bool  # False: połączona z istniejącą notatką o tym samym tytule


# --------------------------------------------------------------------------- normalizacja

def normalize_title(title: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", fold(title)))


def slugify(title: str, limit: int = 60) -> str:
    slug = normalize_title(title).replace(" ", "-")[:limit].strip("-")
    return slug or "notatka"


def normalize_tag(tag: str) -> str:
    tag = tag.strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2}", tag) and tag.isupper():
        return tag  # tag kraju, np. POL
    return re.sub(r"\s+", "_", fold(tag))


def is_game_source(url: str) -> bool:
    url = url.strip().lower()
    return url == GAME_SOURCE or url.startswith(GAME_SOURCE + ":")


def is_web_source(url: str) -> bool:
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc) and "." in parsed.netloc


_COUNTRY = re.compile(r"[A-Z][A-Z0-9]{2}")
_CITATION = re.compile(r"[ \t]*\(\[[^\]\n]*\]\(https?://[^)\s]*\)\)")
_MD_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]*)\)")
_URL = re.compile(r"https?://[^\s)\]>\"]+")


def _without_utm(match: re.Match[str]) -> str:
    url = match.group(0)
    parsed = urlparse(url)
    if "utm_" not in parsed.query.lower():
        return url
    query = "&".join(p for p in parsed.query.split("&") if p and not p.lower().startswith("utm_"))
    return parsed._replace(query=query).geturl()


def strip_tracking_links(text: str) -> str:
    """Bez wtrąconych odnośników z odpowiedzi modelu („([reddit.com](https://…?utm_source=openai))”)
    i bez parametrów ``utm_*`` w pozostałych adresach. Źródła są osobną listą w nagłówku notatki."""
    if "](http" not in text and "utm_" not in text.lower():
        return text
    text = _CITATION.sub("", text)
    text = _MD_LINK.sub(lambda m: m.group(1), text)
    return _URL.sub(_without_utm, text)


def derive_shelf(kind: str, tags: Iterable[str], sources: Iterable[NoteSource] = (), *,
                 migrating: bool = False) -> str:
    """Półka notatki bez jawnej półki. Migracja starych notatek: ``spolecznosc`` -> rady graczy,
    ``fakt_z_plikow`` -> fakty, reszta bez półki. Nowa strategia z adresem www to też rada graczy."""
    if kind == "fakt_z_plikow":
        return SHELF_FACTS
    if COMMUNITY_TAG in set(tags):
        return SHELF_ADVICE
    if not migrating and kind == "strategia" and any(is_web_source(s.url) for s in sources):
        return SHELF_ADVICE
    return ""


# --------------------------------------------------------------------------- plik notatki

_OLD_FOOTER = "\n\nZebrane przez "
_OLD_QUESTION = re.compile(r"^Pytanie: (.+)$", re.MULTILINE)
_OLD_YEAR = re.compile(r"Gracz pytał w (\d+) roku gry")


def _from_old_advice(note: Note) -> Note:
    """Rada zapisana przed grudniowym testem: pytanie przechodzi do nagłówka, tytuł przestaje być ucięty, a linijki
    ze stanem tamtej kampanii znikają. Bez nich notatka może nie mieć już nic do powiedzenia."""
    body, _, footer = note.body.partition(_OLD_FOOTER)
    asked, year = _OLD_QUESTION.search(footer), _OLD_YEAR.search(footer)
    question = asked[1].strip() if asked else ""
    body, dropped = without_campaign(body)
    if not body:
        raise KnowledgeError("została tylko treść z jednej kampanii")
    title = note.title
    if question and title.startswith("Rady graczy"):
        who = ", ".join([*note.countries, *([year[1]] if year else [])])
        title = short_title(question) + (f" ({who})" if who else "")
    if dropped:
        log.info("Notatka %s: pomijam linijki z jednej kampanii (%d)", note.id, len(dropped))
    return replace(note, title=title, body=body, question=question, asked_in=int(year[1]) if year else None)


def _general_fact(note: Note) -> Note:
    """Fakt z ``common/`` obowiązuje wszystkich, a dawniej dziedziczył kraj po radzie, przy której go sprawdzono."""
    paths = [s.url.partition(":")[2] for s in note.sources if is_game_source(s.url)]
    return replace(note, tags=tuple(t for t in note.tags if t not in note.countries
                                    or any(country_bound(path, t) for path in paths)))


def parse_note(text: str, *, fallback_id: str, seed: bool = False) -> Note:
    """Czyta notatkę z markdownu z nagłówkiem. Rzuca ``KnowledgeError`` przy złym formacie."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise KnowledgeError("brak nagłówka '---'")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise KnowledgeError("niezamknięty nagłówek") from None
    meta: dict[str, Any] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, raw = line.partition(":")
        if not sep:
            raise KnowledgeError(f"zła linia nagłówka: {line[:60]}")
        raw = raw.strip()
        try:
            meta[key.strip()] = json.loads(raw)
        except ValueError:
            meta[key.strip()] = raw
    body = "\n".join(lines[end + 1:]).strip()
    title = str(meta.get("title") or "").strip()
    kind = str(meta.get("kind") or "")
    if not title or kind not in KINDS:
        raise KnowledgeError("brak tytułu albo zły rodzaj")
    sources = tuple(
        NoteSource(str(s.get("title") or s.get("url")), str(s["url"]))
        for s in (meta.get("sources") or []) if isinstance(s, dict) and s.get("url")
    )
    history = tuple(h for h in (meta.get("history") or []) if isinstance(h, dict))
    confidence = str(meta.get("confidence") or "prawdopodobne")
    tags = tuple(normalize_tag(str(t)) for t in (meta.get("tags") or []) if str(t).strip())
    shelf = str(meta.get("shelf") or "")
    if shelf not in SHELVES:
        shelf = derive_shelf(kind, tags, sources, migrating=True)  # migracja notatek sprzed półek
    status = str(meta.get("status") or STATUS_UNCHECKED)
    verification = meta.get("verification")
    asked_in = meta.get("asked_in")
    note = Note(
        id=str(meta.get("id") or fallback_id),
        title=title,
        kind=kind,
        body=strip_tracking_links(body),
        tags=tags,
        patch=str(meta.get("patch") or DEFAULT_PATCH),
        sources=sources,
        confidence=confidence if confidence in CONFIDENCES else "do sprawdzenia",
        created=str(meta.get("created") or ""),
        updated=str(meta.get("updated") or meta.get("created") or ""),
        history=history,
        seed=seed,
        shelf=shelf,
        status=status if status in STATUSES else STATUS_UNCHECKED,
        game_version=canonical_version(str(meta.get("game_version") or "")),
        verification=verification if isinstance(verification, dict) else {},
        question=str(meta.get("question") or ""),
        asked_in=asked_in if isinstance(asked_in, int) else None,
    )
    if COMMUNITY_TAG in tags and "question" not in meta:
        return _from_old_advice(note)
    return _general_fact(note) if CHECKED_TAG in tags else note


def format_note(note: Note) -> str:
    def dump(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    meta = [
        ("id", note.id), ("title", note.title), ("kind", note.kind), ("tags", list(note.tags)),
        ("patch", note.patch), ("confidence", note.confidence),
        ("sources", [{"title": s.title, "url": s.url} for s in note.sources]),
        ("created", note.created), ("updated", note.updated), ("history", list(note.history)),
        ("shelf", note.shelf), ("status", note.status), ("game_version", note.game_version),
    ]
    if note.question:
        meta.append(("question", note.question))
    if note.asked_in is not None:
        meta.append(("asked_in", note.asked_in))
    if note.verification:
        meta.append(("verification", note.verification))
    head = "\n".join(f"{key}: {dump(value)}" for key, value in meta)
    return f"---\n{head}\n---\n{note.body.strip()}\n"


# --------------------------------------------------------------------------- baza

def _locked(method):
    """Sprawdzanie notatek w tle zapisuje je z innego wątku niż ten, który właśnie szuka."""
    @functools.wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return call


class KnowledgeBase:
    """Notatki w pamięci + pliki na dysku. Wszystkie metody są synchroniczne i szybkie."""

    def __init__(
        self,
        user_dir: Path,
        *,
        seed_dir: Path | None = SEED_DIR,
        retriever_factory: Callable[[], Retriever] = BM25Retriever,
        today: Callable[[], date] = date.today,
        game_version: str = GAME_VERSION,
    ) -> None:
        self.user_dir = Path(user_dir)
        self.game_version = canonical_version(game_version)
        self.seed_dir = seed_dir
        self._retriever_factory = retriever_factory
        self._today = today
        self._lock = threading.RLock()
        self._notes: dict[str, Note] = {}
        self._uses: Counter[str] = Counter()
        self._retriever: Retriever | None = None
        self._disk: frozenset[tuple[str, int, int]] = frozenset()
        self.user_dir.mkdir(parents=True, exist_ok=True)
        self.reload()

    @classmethod
    def open_default(cls) -> "KnowledgeBase":
        from eu4_supporter.config import data_dir
        from eu4_supporter.knowledge.version import current_game_version
        return cls(data_dir() / "wiedza", game_version=current_game_version())

    # ------------------------------------------------------------------ odczyt

    @_locked
    def reload(self) -> None:
        notes: dict[str, Note] = {}
        if self.seed_dir is not None and self.seed_dir.is_dir():
            for note in self._read_dir(self.seed_dir, seed=True):
                notes[note.id] = note
        for note in self._read_dir(self.user_dir, seed=False):
            notes[note.id] = note  # własna przesłania wbudowaną
        self._uses = Counter(self._read_uses())
        self._notes = {nid: replace(n, uses=self._uses.get(nid, 0)) for nid, n in notes.items()}
        self._retriever = None
        self._disk = self._disk_state()

    def _disk_state(self) -> frozenset[tuple[str, int, int]]:
        """(nazwa, czas zmiany, rozmiar) własnych notatek: tani podpis folderu."""
        try:
            with os.scandir(self.user_dir) as entries:
                return frozenset((e.name, e.stat().st_mtime_ns, e.stat().st_size)
                                 for e in entries if e.name.endswith(".md") and e.is_file())
        except OSError:
            return self._disk

    @_locked
    def refresh(self) -> bool:
        """Wczytuje notatki ponownie, gdy zmienił je inny proces (np. ``harvest`` przy włączonym
        Supporterze); inaczej nowe rady byłyby niewidoczne do restartu. Zwraca, czy wczytał."""
        if self._disk_state() == self._disk:
            return False
        self.reload()
        return True

    @staticmethod
    def _read_dir(folder: Path, *, seed: bool) -> Iterable[Note]:
        for path in sorted(folder.glob("*.md")):
            try:
                yield parse_note(path.read_text(encoding="utf-8"), fallback_id=path.stem, seed=seed)
            except (OSError, UnicodeDecodeError, KnowledgeError) as exc:
                log.warning("Pomijam notatkę %s: %s", path.name, exc)

    def _read_uses(self) -> dict[str, int]:
        try:
            raw = json.loads((self.user_dir / USES_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): int(v) for k, v in raw.items() if isinstance(v, int)} if isinstance(raw, dict) else {}

    def notes(self) -> list[Note]:
        return sorted(self._notes.values(), key=lambda n: n.id)

    def get(self, note_id: str) -> Note | None:
        return self._notes.get(note_id)

    def find_by_title(self, title: str) -> Note | None:
        wanted = normalize_title(title)
        return next((n for n in self._notes.values() if normalize_title(n.title) == wanted), None)

    @_locked
    def search(
        self, query: str, *, kind: str | None = None, tag: str | None = None, limit: int = 5,
        count_use: bool = True, shelf: str | None = None, include_stale: bool = False,
    ) -> list[SearchHit]:
        """``shelf``: tylko jedna półka. Notatki z półki zapisane dla innej wersji gry są pomijane
        (``include_stale`` je pokazuje, oznaczone w ``Note.label``)."""
        self.refresh()
        if self._retriever is None:
            self._retriever = self._retriever_factory()
            self._retriever.index((n.id, n.search_text()) for n in self._notes.values())
        # ta sama normalizacja co przy zapisie ("wolne miejsce" -> "wolne_miejsce"), potem bez wielkości liter
        wanted_tag = fold(normalize_tag(tag)) if tag and tag.strip() else None
        hits = []
        for note_id, score in self._retriever.scores(query).items():
            note = self._notes.get(note_id)
            if note is None or (kind and note.kind != kind) or (shelf and note.shelf != shelf):
                continue
            if not include_stale and not note.is_current(self.game_version):
                continue
            if wanted_tag and wanted_tag not in {fold(t) for t in note.tags}:
                continue
            hits.append(SearchHit(note, score))
        hits.sort(key=lambda h: (-h.score, h.note.id))
        hits = hits[:max(1, limit)]
        if count_use and hits:
            self._count_uses([h.note.id for h in hits])
            hits = [SearchHit(self._notes[h.note.id], h.score) for h in hits]
        return hits

    @_locked
    def index(self, country_tag: str | None) -> tuple[dict[str, list[Note]], int]:
        """``({nagłówek: notatki}, ile pominięto)``: notatki o kraju gracza i zasady dla wszystkich."""
        self.refresh()
        fit = [n for n in self.notes() if n.is_current(self.game_version)
               and (not n.countries or country_tag in n.countries)]
        recipes = [n for n in fit if n.kind == "jak_w_grze"]
        rest = sorted((n for n in fit if n.kind != "jak_w_grze"), key=lambda n: n.updated or n.created, reverse=True)
        kept = sorted(rest[:max(0, MAX_INDEX - len(recipes))], key=lambda n: fold(n.title))
        advice = [n for n in kept if n.shelf != SHELF_FACTS]
        groups = {
            f"Rady o kraju gracza ({country_tag})": [n for n in advice if n.countries],
            "Rady dla każdego kraju": [n for n in advice if not n.countries],
            "Fakty z plików gry": [n for n in kept if n.shelf == SHELF_FACTS],
            "Jak coś zrobić w grze": sorted(recipes, key=lambda n: fold(n.title)),
        }
        return {name: notes for name, notes in groups.items() if notes}, len(fit) - len(kept) - len(recipes)

    @_locked
    def use(self, note_id: str) -> Note | None:
        """Notatka otwarta przez model (liczy użycie)."""
        self.refresh()
        if note_id in self._notes:
            self._count_uses([note_id])
        return self._notes.get(note_id)

    def _count_uses(self, ids: list[str]) -> None:
        for note_id in ids:
            self._uses[note_id] += 1
            self._notes[note_id] = replace(self._notes[note_id], uses=self._uses[note_id])
        try:
            self._write_atomic(self.user_dir / USES_FILE, json.dumps(dict(self._uses), ensure_ascii=False))
        except OSError:
            log.exception("Nie można zapisać liczników użyć notatek")

    # ------------------------------------------------------------------ zapis

    @_locked
    def save(
        self,
        *,
        title: str,
        kind: str,
        body: str,
        tags: Iterable[str] = (),
        sources: Iterable[dict[str, Any] | NoteSource] = (),
        confidence: str = "prawdopodobne",
        patch: str = DEFAULT_PATCH,
        shelf: str | None = None,
        game_version: str | None = None,
        question: str = "",
        asked_in: int | None = None,
    ) -> SaveResult:
        """Zapisuje nową notatkę albo łączy ją z istniejącą o tym samym tytule.
        Rzuca ``KnowledgeError`` z powodem, gdy notatka nie spełnia zasad.

        ``shelf``: ``None`` -> z rodzaju, tagów i źródeł (``derive_shelf``). Status zawsze zaczyna
        od „do sprawdzenia”; zostaje poprzedni tylko wtedy, gdy treść się nie zmieniła."""
        title = " ".join(str(title).split())
        body = strip_tracking_links(str(body).strip())
        clean_tags = _clean_tags(tags)
        clean_sources = _clean_sources(sources)
        _validate(title, kind, body, clean_tags, clean_sources, confidence)
        if shelf is not None and shelf not in ("", *SHELVES):
            raise KnowledgeError(f"Nieznana półka: {shelf!r}. Dozwolone: {', '.join(SHELVES)}.")
        if shelf == SHELF_FACTS and kind != "fakt_z_plikow":
            raise KnowledgeError("Na półce „fakty z plików gry” są tylko notatki rodzaju fakt_z_plikow.")
        self.refresh()  # notatka o tym tytule mogła powstać w innym procesie: łączymy, nie dublujemy
        if kind == "fakt_z_plikow" and not clean_sources:
            clean_sources = (NoteSource("pliki gry", GAME_SOURCE),)
        version = canonical_version(game_version or self.game_version)

        today = self._today().isoformat()
        existing = self.find_by_title(title)
        if existing is None:
            note = Note(
                id=self._free_id(slugify(title)), title=title, kind=kind, body=body, tags=clean_tags,
                patch=patch, sources=clean_sources, confidence=confidence, created=today, updated=today,
                history=({"date": today, "change": "utworzona", "sources": [s.url for s in clean_sources]},),
                shelf=shelf if shelf is not None else derive_shelf(kind, clean_tags, clean_sources),
                game_version=version, question=question, asked_in=asked_in,
            )
            created = True
        else:
            known = {s.url for s in existing.sources}
            added = tuple(s for s in clean_sources if s.url not in known)
            change = "zaktualizowana" if not existing.seed else "zaktualizowana (na bazie notatki wbudowanej)"
            history = (*existing.history, {"date": today, "change": change, "sources": [s.url for s in added]})
            merged_tags = tuple(dict.fromkeys((*existing.tags, *clean_tags)))
            merged_sources = (*existing.sources, *added)[-MAX_SOURCES * 2:]
            new_shelf = shelf if shelf is not None else (
                existing.shelf or derive_shelf(kind, merged_tags, merged_sources))
            same = body == existing.body and new_shelf == existing.shelf and version == existing.game_version
            note = replace(
                existing, title=title, kind=kind, body=body, tags=merged_tags, sources=merged_sources,
                confidence=confidence, patch=patch, updated=today, seed=False,
                history=history[-MAX_HISTORY:], created=existing.created or today,
                shelf=new_shelf, game_version=version,
                question=question or existing.question, asked_in=asked_in if question else existing.asked_in,
                # nowa treść nie jest sprawdzona: status i zapis weryfikacji wracają do początku
                status=existing.status if same else STATUS_UNCHECKED,
                verification=existing.verification if same else {},
            )
            created = False
        self._write_atomic(self.user_dir / f"{note.id}.md", format_note(note))
        self._notes[note.id] = note
        self._retriever = None
        self._disk = self._disk_state()
        return SaveResult(note, created)

    @_locked
    def apply_verification(
        self, note_id: str, *, expected_body: str, status: str, body: str | None = None,
        verification: dict[str, Any] | None = None, change: str | None = None,
    ) -> Note | None:
        """Zapisuje wynik sprawdzenia w plikach gry (status, ewentualnie poprawioną treść).
        ``None``, gdy notatki nie ma albo jej treść zmieniła się od początku sprawdzania (inny proces
        albo nowa odpowiedź pod tym samym tytułem): wynik dotyczyłby innej treści."""
        if status not in STATUSES:
            raise KnowledgeError(f"Nieznany status: {status!r}.")
        self.refresh()
        current = self._notes.get(note_id)
        if current is None or current.body != expected_body:
            return None
        today = self._today().isoformat()
        entry = {"date": today, "change": change or f"sprawdzona w plikach gry: {status}", "sources": []}
        note = replace(
            current, status=status, body=(body if body is not None else current.body).strip(),
            verification=dict(verification or {}), updated=today, seed=False,
            history=(*current.history, entry)[-MAX_HISTORY:],
        )
        self._write_atomic(self.user_dir / f"{note.id}.md", format_note(note))
        self._notes[note.id] = note
        self._retriever = None
        self._disk = self._disk_state()
        return note

    @_locked
    def remove(self, note_id: str, *, expected_body: str) -> bool:
        """Usuwa notatkę, z której po sprawdzeniu nic nie zostało. Wbudowanej ani zmienionej w międzyczasie nie rusza."""
        self.refresh()
        note = self._notes.get(note_id)
        if note is None or note.seed or note.body != expected_body:
            return False
        (self.user_dir / f"{note_id}.md").unlink(missing_ok=True)
        del self._notes[note_id]
        self._retriever = None
        self._disk = self._disk_state()
        log.info("Usuwam notatkę %s: był w niej tylko stan jednej kampanii", note_id)
        return True

    def _free_id(self, base: str) -> str:
        note_id, n = base, 2
        while note_id in self._notes or (self.user_dir / f"{note_id}.md").exists():
            note_id = f"{base}-{n}"
            n += 1
        return note_id

    @staticmethod
    def _write_atomic(path: Path, text: str) -> None:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        replace_file(tmp, path)


def _clean_tags(tags: Iterable[str]) -> tuple[str, ...]:
    if isinstance(tags, str):
        tags = [tags]
    out = []
    for tag in tags:
        tag = normalize_tag(str(tag))
        if tag:
            out.append(tag)
    return tuple(dict.fromkeys(out))


def _clean_sources(sources: Iterable[dict[str, Any] | NoteSource]) -> tuple[NoteSource, ...]:
    out: dict[str, NoteSource] = {}
    for source in sources or ():
        if isinstance(source, NoteSource):
            url, title = source.url, source.title
        elif isinstance(source, dict):
            url, title = str(source.get("url") or "").strip(), str(source.get("title") or "").strip()
        else:
            continue
        if url:
            out.setdefault(url, NoteSource(title or url, url))
    return tuple(out.values())


def _validate(
    title: str, kind: str, body: str, tags: tuple[str, ...], sources: tuple[NoteSource, ...], confidence: str
) -> None:
    if kind not in KINDS:
        raise KnowledgeError(f"Nieznany rodzaj notatki: {kind!r}. Dozwolone: {', '.join(KINDS)}.")
    if confidence not in CONFIDENCES:
        raise KnowledgeError(f"Nieznana pewność: {confidence!r}. Dozwolone: {', '.join(CONFIDENCES)}.")
    if not MIN_TITLE <= len(title) <= MAX_TITLE:
        raise KnowledgeError(f"Tytuł musi mieć od {MIN_TITLE} do {MAX_TITLE} znaków.")
    if not body:
        raise KnowledgeError("Pusta treść notatki.")
    if len(body) > MAX_BODY:
        raise KnowledgeError(f"Treść ma {len(body)} znaków; limit to {MAX_BODY}. Skróć ją do sedna.")
    if len(tags) > MAX_TAGS or any(len(t) > MAX_TAG for t in tags):
        raise KnowledgeError(f"Najwyżej {MAX_TAGS} tagów, każdy do {MAX_TAG} znaków.")
    if len(sources) > MAX_SOURCES:
        raise KnowledgeError(f"Najwyżej {MAX_SOURCES} źródeł.")
    bad = [s.url for s in sources if not (is_web_source(s.url) or is_game_source(s.url))]
    if bad:
        raise KnowledgeError(f"Źródło musi być adresem http(s) albo 'gra' / 'gra:ścieżka': {bad[0]!r}.")
    if kind == "strategia" and not sources:
        raise KnowledgeError(
            "Strategii bez źródła nie zapisuję. Podaj adres wątku/strony (Reddit, wiki, forum) "
            "albo 'gra:ścieżka', jeśli rada wynika z plików gry."
        )
