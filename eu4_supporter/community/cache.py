"""Pamięć odpowiedzi społeczności (RAG): to samo pytanie drugi raz nic nie kosztuje.

Trzy poziomy, wszystkie przed płatnym zapytaniem:

0. Rzecz z gry (``subject.py``): ``event:flavor_pol.5``, ``advisor:dip`` + kraj + wersja gry. Pytanie
   może brzmieć dowolnie, ważne, że dotyczy tego samego. Tu pamiętamy też „szukałem i nic nie ma”
   (``EMPTY_TTL_DAYS``), żeby drobne wydarzenie nie kosztowało za każdym razem.
1. Dokładny: znormalizowane pytanie (małe litery, bez polskich znaków i interpunkcji, pojedyncze
   spacje) + tag kraju + wersja gry -> zapisany wynik w ``odpowiedzi.jsonl``. Ważny, dopóki gra
   ma tę samą wersję (decyzja właściciela 2026-12-10: ważność po patchu, nie po dniach), z długim
   bezpiecznikiem ``TTL_DAYS`` (365 dni, uzasadnienie przy stałej). Stare wpisy z ``"1.37"`` czytamy
   jako 1.37.5 (``canonical_version``), więc działają dalej.
2. Podobny: wyszukiwanie BM25 w notatkach z tagiem ``spolecznosc`` (i tagiem kraju), a potem
   twardy warunek nakładania się słów pytania z pytaniem zapisanym w notatce. Sam BM25 nie
   wystarcza: jego wynik zależy od liczby notatek, więc decyduje nakładanie się słów.
   Błędne trafienie daje graczowi radę o innym kraju albo temacie, więc warunki są ostre:
   - co najmniej ``MIN_OVERLAP`` słów treści w obie strony (przy 2–3 słowach: wszystkie),
   - liczby (np. rok 1600) i nazwy innych krajów muszą się zgadzać co do jednej,
   - pytanie bez tagu kraju trafia w notatkę kraju tylko wtedy, gdy nazywa ten kraj.

Plik JSON-lines: jedna linia = jeden zapis, ostatni zapis o danym kluczu wygrywa. Gdy starych
linii jest dużo, plik jest przepisywany (atomowo) tylko z ważnymi wpisami.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from eu4_supporter.community.base import ResearchResult, Source
from eu4_supporter.community.researcher import COMMUNITY_TAG
from eu4_supporter.community.subject import opening_year, still_valid
from eu4_supporter.knowledge.general import FOLLOW_UP_ARROW, without_campaign
from eu4_supporter.knowledge.search import fold, tokenize
from eu4_supporter.knowledge.store import SHELF_ADVICE, KnowledgeBase, Note
from eu4_supporter.knowledge.version import canonical_version
from eu4_supporter.config import replace_file

log = logging.getLogger("eu4_supporter.community.cache")

CACHE_FILE = "odpowiedzi.jsonl"
TTL_DAYS = 365
"""Bezpiecznik, nie reguła ważności (tą jest wersja gry). Pamięć dokładna trzyma surową odpowiedź
dostawcy: linki pośrednie Google (wygasają), widżet sugestii Google i tekst sprzed sprawdzenia w plikach
gry. EU4 1.37.5 może już nie dostać łatki, więc bez limitu taki wpis żyłby wiecznie; po roku wolimy
jedno płatne pytanie (ok. 0,01 USD) niż wieczny wpis. Notatki (sprawdzone, z poprawkami) limitu dni nie mają."""
EMPTY_TTL_DAYS = 30
"""Jak długo pamiętamy, że gracze o czymś nie piszą. Krócej niż radę: wyszukiwarka mogła źle trafić."""
COMPACT_SLACK = 100
"""Ile nadmiarowych (nadpisanych/wygasłych) linii tolerujemy przed przepisaniem pliku."""

# --------------------------------------------------------------------------- dopasowanie podobnych pytań
# Skalibrowane testami (tests/supporter/test_community_rag.py): parafrazy po polsku i angielsku
# trafiają, pytania o inny kraj albo inny temat nie.

MIN_BM25 = 0.5
"""Minimalny wynik BM25 kandydata (przy filtrze tagu). Odcina przypadkowe trafienia jednym
rzadkim słowem; właściwą decyzję podejmuje ``MIN_OVERLAP``."""
MIN_OVERLAP = 1.0
"""Słowa niosące temat muszą być te same w obu pytaniach: różnić wolno się tylko formą. Model opisuje
w pytaniu sytuację („mam Exploration, sojusz z Anglią: kogo zaatakować?”), więc przy 0,75 dwie różne
decyzje z tym samym opisem mieszały się w 48 z 168 prób (2026-12-29), a wszystkie skalibrowane parafrazy
(testy) i tak mają 1,0. Notatki o podobnym temacie model wybiera sam, ze spisu tytułów."""
CANDIDATES = 50
"""O trafieniu decydują słowa pytania, kraj i rok, więc kandydatów może być dużo."""

FILLER_WORDS = """
kogo kto jacy jakie jaki jakiej jakich jakim jakimi ktore ktorzy wybrac wybierac wziac brac najlepiej najlepsze
dobre warto powinien powinna powinno powinni grupa grajac grac gram graj gra gre gry grze zrobic robic moge mozna
eu4 europa universalis start startu starcie poczatek poczatku 1444 pierwsze pierwszych lata latach lat kolejnosc
kolejnosci kampania kampanii poradnik porady trzeba zeby aby spelnic spelniac potrzeba potrzebne
best choose choosing pick should who good get play playing playthrough group begin early first year years game
games order guide guides tips campaign need needed
dlaczego czemu krotko krotka krotki krotkie skrocie skrot jako ktorych ktory ktora ktorego ktorym jakiego
miec oplaca oplacalne oplacalny oplacac powod powodu powody sasiad sasiada sasiadow sasiadami sasiedzi
why reason reasons worth briefly short which take taking neighbor neighbors neighbour neighbours
"""
"""Słowa pytające i ogólne, które nie niosą tematu pytania (także „start”, „1444”, „pierwsze lata”:
prawie każde pytanie gracza dotyczy początku gry; „kolejność” to tylko odmiana pytania o to samo).
Pomiar na żywo 2026-12-10: bez „powinna”, „starcie” parafraza „jacy rywale dla Polski na start”
nie trafiała w notatkę „Kogo Polska powinna wziąć na rywali na starcie 1444?” i kosztowała wyszukiwanie.
E2E 2026-12-10: „dlaczego”, „krótko”, „których sąsiadów”, „opłaca się mieć”, „z jakiego powodu” to
też tylko forma pytania; z nimi „Kogo … na rywali jako Polska i dlaczego?” i jego parafraza szły dwa razy do sieci."""


def _stems(words: str) -> frozenset[str]:
    return frozenset(stem for word in words.split() for stem in tokenize(word))


FILLER_STEMS = _stems(FILLER_WORDS) | frozenset("kog jac jak ktor ktorz najlep dobr wart powin grup mog moz univer".split())
"""Rdzenie ``FILLER_WORDS`` z tego samego ``tokenize`` co w wyszukiwarce (ręczne rdzenie się rozjeżdżały)."""

SYNONYMS = {
    "rival": "rywal", "poland": "polsk", "polish": "polsk", "common": "rzeczp", "plc": "rzeczp",
    "union": "uni", "openin": "otwarc", "zaczac": "otwarc", "zaczyn": "otwarc", "estat": "stan", "stanow": "stan", "advis": "doradc",
    "missi": "misj", "lithu": "litw", "allian": "sojusz", "ottom": "osman",
    # wymagania / utworzenie: „Jakie warunki, żeby utworzyć X?” = „Jak założyć X? Jakie wymagania?”
    # parlament i Sejm to jedno; sejmik stanów (Diet) to co innego
    "parlam": "sejm", "parl": "sejm", "diet": "sejmik",
    "warunk": "wymag", "wymog": "wymag", "requir": "wymag",
    "utworz": "zaloz", "stworz": "zaloz", "formow": "zaloz", "sform": "zaloz", "form": "zaloz",
    "formin": "zaloz", "format": "zaloz", "creat": "zaloz",
}
"""Angielskie (i odmienione) rdzenie -> wspólny rdzeń, żeby „Poland rivals” trafiało w „rywale Polski”."""

COUNTRY_WORDS = {
    "POL": ("Polska", "Poland"), "LIT": ("Litwa", "Lithuania"), "PLC": ("Rzeczpospolita", "Commonwealth"),
    "FRA": ("Francja", "France"), "CAS": ("Kastylia", "Castile"), "ENG": ("Anglia", "England"),
    "TUR": ("Osmanowie", "Ottomans"), "MOS": ("Moskwa", "Muscovy"), "HAB": ("Austria", "Austria"),
    "BRA": ("Brandenburgia", "Brandenburg"), "POR": ("Portugalia", "Portugal"), "SWE": ("Szwecja", "Sweden"),
}
"""Polska i angielska nazwa kraju dla najczęstszych tagów (poza nimi nazwa angielska z plików gry)."""

TOPIC_STEMS = {
    "rywal": "rywale", "ide": "idee", "otwarc": "otwarcie", "uni": "unie", "rzeczp": "rzeczpospolita",
    "sejm": "sejm", "sejmik": "stany", "stan": "stany", "doradc": "doradcy", "sojusz": "sojusze", "misj": "misje",
    "wojn": "wojna", "war": "wojna",
}
"""Rdzeń (po ``SYNONYMS``) -> tag tematu notatki."""


def normalize_question(text: str) -> str:
    """„Kogo wybrać na rywali, Polską?!” -> „kogo wybrac na rywali polska”."""
    text = fold(str(text)).casefold()
    text = re.sub(r"[^\w\s]|_", " ", text)
    return " ".join(text.split())


def content_tokens(text: str, *, drop: Iterable[str] = ()) -> set[str]:
    """Rdzenie słów niosących temat: bez słów pytających, z angielskimi rdzeniami zamienionymi na polskie."""
    dropped = set(drop)
    out = set()
    text = re.sub(r"obojga narod[oó]w", " rzeczpospolita ", text, flags=re.IGNORECASE)   # jedna nazwa, nie dwa słowa tematu
    for token in tokenize(text):
        token = SYNONYMS.get(token, token)
        if token in FILLER_STEMS or token in dropped:
            continue
        out.add(token)
    return out


def country_tokens(tag: str | None, english_name: str | None = None) -> set[str]:
    """Rdzenie nazwy kraju: przy filtrze po tagu kraj jest już ustalony, więc te słowa nie liczą się do nakładania."""
    if not tag:
        return set()
    words = [tag, *COUNTRY_WORDS.get(tag, ()), english_name or ""]
    return content_tokens(" ".join(words))


def _all_country_tokens() -> frozenset[str]:
    return frozenset(t for tag in COUNTRY_WORDS for t in country_tokens(tag))


def distinctive(tokens: set[str]) -> set[str]:
    """Słowa, które muszą się zgadzać co do jednego: liczby (rok, liczba prowincji) i nazwy krajów."""
    return {t for t in tokens if t.isdigit() or t in ALL_COUNTRY_TOKENS}


def detect_topics(question: str, limit: int = 3) -> list[str]:
    """Tagi tematu z pytania, np. „Kogo na rywali?” -> ["rywale"]."""
    topics: list[str] = []
    for token in tokenize(question):
        topic = TOPIC_STEMS.get(SYNONYMS.get(token, token))
        if topic and topic not in topics:
            topics.append(topic)
    return topics[:limit]


def overlap(query: set[str], stored: set[str]) -> float:
    """Mniejsze z dwóch pokryć: ile słów nowego pytania jest w zapisanym i odwrotnie."""
    if not query or not stored:
        return 0.0
    common = len(query & stored)
    return min(common / len(query), common / len(stored))


def note_question(note: Note) -> str:
    """Pytanie zapisane w notatce, a gdy go brak: tytuł bez „Rady graczy (TAG): ”."""
    return note.question or re.sub(r"^Rady graczy(?: \([A-Z0-9, ]+\))?:\s*", "", note.title)


def note_year(note: Note) -> int | None:
    """Rok w grze, gdy gracz pytał; ``None``: rada ogólna."""
    return note.asked_in if note.asked_in is not None else opening_year(note_question(note))


@dataclass(frozen=True)
class NoteMatch:
    note: Note
    score: float
    overlap: float


def find_similar_note(
    kb: KnowledgeBase, question: str, country_tag: str | None, *, english_name: str | None = None,
    min_score: float = MIN_BM25, min_overlap: float = MIN_OVERLAP,
    name_of: Callable[[str], str | None] | None = None, accept: Callable[[Note], bool] | None = None,
    newest: Callable[[Note], str] = lambda note: str(note.updated or note.created),
) -> NoteMatch | None:
    """Notatka społeczności, która odpowiada na to samo pytanie, albo ``None``.

    Z tagiem kraju pasują notatki o tym kraju i ogólne; bez tagu wszystkie notatki społeczności,
    a słowo z nazwą kraju musi się wtedy zgadzać jak każde inne, a notatka kraju pasuje tylko
    do pytania, które ten kraj nazywa. ``name_of`` daje angielską nazwę kraju notatki (pliki gry),
    ``accept`` odrzuca kandydatów (np. przeterminowanych), nie kończąc szukania. Z kilku pasujących
    wygrywa najnowsza (``newest``): starszą gracz mógł już odrzucić i zapytać jeszcze raz."""
    drop = country_tokens(country_tag, english_name)
    wanted = content_tokens(question, drop=drop)
    if not wanted:
        return None
    # zapytanie BM25 z dopisanymi wspólnymi rdzeniami: „Poland rivals” szuka też „polsk rywal”
    query = " ".join([question, *sorted(content_tokens(question))])
    # tylko półka „rady graczy”: fakty z weryfikacji mają te same tagi kraju i tematu i wypychałyby
    # notatki społeczności z listy kandydatów; ``include_stale``: wersję gry ocenia ``accept``
    hits = kb.search(query, tag=COMMUNITY_TAG, limit=CANDIDATES, count_use=False,
                     shelf=SHELF_ADVICE, include_stale=True)
    found: list[NoteMatch] = []
    for hit in hits:
        if hit.score < min_score:
            break  # posortowane malejąco
        if country_tag and hit.note.countries and country_tag not in hit.note.countries:
            continue
        if country_tag is None and not _names_note_country(wanted, hit.note, name_of):
            continue  # „Jakie idee brać?” bez kraju nie może dostać rad dla Polski
        stored = content_tokens(note_question(hit.note), drop=drop)
        share = overlap(wanted, stored)
        if share < min_overlap or distinctive(wanted) != distinctive(stored):
            continue
        if accept is not None and not accept(hit.note):
            continue
        found.append(NoteMatch(hit.note, hit.score, share))
    return max(found, key=lambda match: newest(match.note), default=None)


def _names_note_country(wanted: set[str], note: Note, name_of: Callable[[str], str | None] | None) -> bool:
    """Pytanie bez tagu a notatka z tagiem kraju: pytanie musi nazwać jeden z jej krajów."""
    if not note.countries:
        return True
    for tag in note.countries:
        name = None
        if name_of is not None:
            try:
                name = name_of(tag)
            except Exception:  # noqa: BLE001 - nazwa z plików gry to tylko podpowiedź
                name = None
        if wanted & country_tokens(tag, name):
            return True
    return False


ALL_COUNTRY_TOKENS = _all_country_tokens()
"""Rdzenie nazw krajów z ``COUNTRY_WORDS`` (po polsku, po angielsku i tagi)."""


# --------------------------------------------------------------------------- zapis wyniku

def result_to_dict(result: ResearchResult) -> dict[str, Any]:
    return {
        "summary_pl": result.summary_pl,
        "sources": [{"url": s.url, "title": s.title, "redirect": s.redirect} for s in result.sources],
        "provider": result.provider, "model": result.model, "queries": list(result.queries),
        "patch_note": result.patch_note, "corroborated": result.corroborated,
        "search_entry_html": result.search_entry_html, "response_id": result.response_id,
        "usage": {k: v for k, v in result.usage.items() if isinstance(v, (int, float, str))},
    }


def result_from_dict(data: dict[str, Any]) -> ResearchResult:
    return ResearchResult(
        summary_pl=str(data.get("summary_pl") or ""),
        sources=[Source(url=str(s["url"]), title=str(s.get("title") or ""), redirect=bool(s.get("redirect")))
                 for s in data.get("sources") or [] if isinstance(s, dict) and s.get("url")],
        provider=str(data.get("provider") or ""), model=str(data.get("model") or ""),
        queries=[str(q) for q in data.get("queries") or []],
        patch_note=data.get("patch_note") or None,
        usage=dict(data.get("usage") or {}),
        corroborated=bool(data.get("corroborated")),
        search_entry_html=data.get("search_entry_html") or None,
        response_id=data.get("response_id") or None,
    )


@dataclass(frozen=True)
class CacheEntry:
    key: str
    question: str
    country_tag: str | None
    patch: str
    saved_at: datetime
    result: ResearchResult
    note_id: str | None = None
    game_year: int | None = None
    """Rok w grze, gdy gracz pytał; ``None``: rada ogólna albo sprzed zapisywania roku."""

    @property
    def about(self) -> str | None:
        """Rzecz z gry, gdy wpis jest zapisany pod nią (``subject.py``)."""
        return self.key[1:].partition("|")[0] if self.key.startswith(ABOUT_MARK) else None

    @property
    def empty(self) -> bool:
        """Badacz szukał i nic nie znalazł."""
        return not self.result.summary_pl.strip()

    def to_json(self) -> str:
        return json.dumps({
            "key": self.key, "question": self.question, "country_tag": self.country_tag, "patch": self.patch,
            "saved_at": self.saved_at.isoformat(timespec="seconds"), "note_id": self.note_id,
            "game_year": self.game_year, "result": result_to_dict(self.result),
        }, ensure_ascii=False)

    @classmethod
    def from_json(cls, line: str) -> "CacheEntry":
        data = json.loads(line)
        key, patch = str(data["key"]), str(data.get("patch") or "")
        version = canonical_version(patch)
        if version != patch:  # wpis sprzed ważności po wersji gry („1.37”): klucz z pełną wersją
            head, sep, _old = key.rpartition("|")
            key = f"{head}|{version}" if sep else key
        result = result_from_dict(data.get("result") or {})
        if result.summary_pl.strip():   # starsze wpisy trzymały odpowiedź razem ze stanem tamtej kampanii
            result.summary_pl, _ = without_campaign(result.summary_pl)
            if not result.summary_pl:
                raise ValueError("sama treść z jednej kampanii")
        return cls(
            key=key, question=str(data.get("question") or ""), country_tag=data.get("country_tag"),
            patch=version, saved_at=datetime.fromisoformat(str(data["saved_at"])),
            result=result, note_id=data.get("note_id"),
            game_year=year if isinstance(year := data.get("game_year"), int)
            else opening_year(str(data.get("question") or "")),
        )

    @property
    def day(self) -> date:
        return self.saved_at.date()


FollowUp = str | Sequence[str] | None
"""Dopytanie: jedno (``str``) albo cała ścieżka dopytań od pytania wyjściowego (dopytanie do dopytania)."""


def follow_up_path(follow_up: FollowUp) -> tuple[str, ...]:
    if follow_up is None:
        return ()
    return (follow_up,) if isinstance(follow_up, str) else tuple(follow_up)


def cache_key(question: str, country_tag: str | None, patch: str, follow_up: FollowUp = None) -> str:
    """Klucz pamięci dokładnej. Dopytanie: pytanie wyjściowe + ``>`` + każde dopytanie ze ścieżki
    (``>`` nie przeżywa ``normalize_question``, więc klucz dopytania nie zderzy się z kluczem zwykłego
    pytania, a „A co z tym?” po różnych dopytaniach to różne klucze)."""
    asked = normalize_question(question)
    for step in follow_up_path(follow_up):
        asked += ">" + normalize_question(step)
    return f"{asked}|{country_tag or '-'}|{canonical_version(patch)}"


ABOUT_MARK = "@"
"""Początek klucza rzeczy z gry; ``normalize_question`` usuwa ten znak, więc pytanie się z nim nie zderzy."""


def about_key(about: str, country_tag: str | None, patch: str) -> str:
    return f"{ABOUT_MARK}{about}|{country_tag or '-'}|{canonical_version(patch)}"


class ResultCache:
    """Dokładna pamięć wyników. Metody są synchroniczne (IO na dysku): agent woła je przez ``to_thread``."""

    def __init__(self, folder: Path, *, ttl_days: int = TTL_DAYS, now: Callable[[], datetime] = datetime.now) -> None:
        self.folder = Path(folder)
        self.path = self.folder / CACHE_FILE
        self.ttl = timedelta(days=ttl_days)
        self._now = now
        self._lock = threading.Lock()
        self._entries: dict[str, CacheEntry] | None = None
        self._lines = 0
        self._sig: tuple[int, int] | None = None

    def _stat(self) -> tuple[int, int] | None:
        try:
            st = os.stat(self.path)
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def _load(self) -> dict[str, CacheEntry]:
        """Wpisy z pliku; czyta go ponownie, gdy zmienił go inny proces (np. ``harvest`` przy
        włączonej aplikacji). Bez tego kompakcja nadpisałaby cudze wpisy, a nowe rady byłyby
        niewidoczne do restartu."""
        if self._entries is not None and self._stat() == self._sig:
            return self._entries
        entries: dict[str, CacheEntry] = {}
        lines = 0
        try:
            with self.path.open(encoding="utf-8") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    lines += 1
                    try:
                        entry = CacheEntry.from_json(line)
                    except (ValueError, KeyError, TypeError):
                        log.warning("Pomijam wpis pamięci odpowiedzi: uszkodzony albo tylko o jednej kampanii")
                        continue
                    entries[entry.key] = entry
        except FileNotFoundError:
            pass
        except OSError:
            log.exception("Nie można odczytać pamięci odpowiedzi")
            if self._entries is not None:
                return self._entries  # chwilowo zajęty: zostaje to, co już znamy
        self._entries, self._lines = entries, lines
        self._sig = self._stat()
        return entries

    def _fresh(self, entry: CacheEntry) -> bool:
        ttl = min(self.ttl, timedelta(days=EMPTY_TTL_DAYS)) if entry.empty else self.ttl
        return self._now() - entry.saved_at <= ttl

    def get(self, question: str, country_tag: str | None, patch: str, *,
            follow_up: FollowUp = None, year: int | None = None) -> CacheEntry | None:
        """``follow_up``: dopytanie (albo ścieżka dopytań) do pytania ``question`` (wyjściowego w wątku).
        ``year``: rok w grze; rada z innej epoki nie pasuje."""
        return self._pick(cache_key(question, country_tag, patch, follow_up), year)

    def get_about(self, about: str, country_tag: str | None, patch: str, *, year: int | None = None) -> CacheEntry | None:
        """Odpowiedź o tej samej rzeczy z gry, niezależnie od słów pytania."""
        return self._pick(about_key(about, country_tag, patch), year)

    def _pick(self, key: str, year: int | None) -> CacheEntry | None:
        """Najnowszy ważny wpis spod klucza; „nic nie znalazłem” tylko wtedy, gdy nie ma prawdziwej rady."""
        with self._lock:
            found = [e for k, e in self._load().items() if (k == key or k.startswith(key + "|"))
                     and self._fresh(e) and still_valid(e.game_year, year)]
        return max(found, key=lambda e: (not e.empty, e.saved_at)) if found else None

    def abouts_of(self, note_id: str) -> set[str]:
        """Rzeczy z gry, których dotyczy notatka (puste: nie wiadomo)."""
        with self._lock:
            return {e.about for e in self._load().values() if e.note_id == note_id and e.about}

    def for_note(self, note_id: str) -> CacheEntry | None:
        """Najnowszy zapis powiązany z notatką (np. po widżet sugestii Google)."""
        with self._lock:
            found = [e for e in self._load().values() if e.note_id == note_id]
            return max(found, key=lambda e: e.saved_at) if found else None

    def put(self, question: str, country_tag: str | None, patch: str, result: ResearchResult,
            note_id: str | None = None, *, follow_up: FollowUp = None, about: str | None = None,
            game_year: int | None = None) -> CacheEntry:
        """``about``: zapis pod rzeczą z gry zamiast pod treścią pytania. ``game_year`` jest częścią klucza:
        rada z 1533 nie nadpisuje rady z 1444, bo obie mogą się jeszcze przydać."""
        key = about_key(about, country_tag, patch) if about else cache_key(question, country_tag, patch, follow_up)
        asked = FOLLOW_UP_ARROW.join(" ".join(q.split()) for q in (question, *follow_up_path(follow_up)))
        entry = CacheEntry(
            key=key if game_year is None else f"{key}|{game_year}",
            question=asked,
            country_tag=country_tag, patch=canonical_version(patch), saved_at=self._now().replace(microsecond=0),
            result=result, note_id=note_id, game_year=game_year,
        )
        with self._lock:
            entries = self._load()
            entries[entry.key] = entry
            self.folder.mkdir(parents=True, exist_ok=True)
            if self._lines + 1 > len(entries) + COMPACT_SLACK:
                self._compact(entries)
            else:
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(entry.to_json() + "\n")
                self._lines += 1
            self._sig = self._stat()
        return entry

    def _compact(self, entries: dict[str, CacheEntry]) -> None:
        live = {k: e for k, e in entries.items() if self._fresh(e)}
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        tmp.write_text("".join(e.to_json() + "\n" for e in live.values()), encoding="utf-8")
        replace_file(tmp, self.path)
        entries.clear()
        entries.update(live)
        self._lines = len(live)

    def __len__(self) -> int:
        with self._lock:
            return sum(1 for e in self._load().values() if self._fresh(e))
