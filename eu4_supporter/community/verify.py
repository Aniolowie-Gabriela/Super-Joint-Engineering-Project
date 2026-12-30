"""Sprawdzanie rad graczy w plikach gry (decyzja właściciela 2026-12-10).

Rada graczy to trzy rodzaje zdań i każdy sprawdza się inaczej:

- **fakt** (liczba, koszt, warunek, modyfikator, nazwa): w plikach gry;
- **stan** jednej kampanii (rozejm, skarbiec, data): tylko w bieżącej grze, więc znika z notatki;
- **porada** (co zrobić i czy warto): w plikach jej nie ma. O jej wadze mówią liczba źródeł, wersja gry i oceny
  testera (``Note.for_model``, ``tester.opinion``).

Po każdej odpowiedzi społeczności zapisanej jako notatka:

1. tani model dzieli radę na twierdzenia tych trzech rodzajów i do faktów podaje słowa do szukania (identyfikatory
   skryptów albo angielskie nazwy z gry);
2. LOKALNIE szukamy tych słów w plikach gry (``GameFiles`` z ``eu4_supporter.game.files``, tylko odczyt): angielskie
   nazwy -> klucze z ``localisation/*_l_english.yml`` -> definicje w ``common/``, ``decisions/``, ``missions/``,
   ``events/``, ``history/countries|diplomacy``. Fragment to cały blok, w którym stoi słowo;
3. główny model ocenia każdy fakt WYŁĄCZNIE na podstawie podanych fragmentów: „zgodne”, „sprzeczne” (z poprawną
   wartością i ``plik:linia``) albo „nie znalezione”. Werdykt zgodne/sprzeczne bez linii, która naprawdę była w
   pokazanych fragmentach, zamieniamy na „nie znalezione” (model nie może oceniać z pamięci). Dla nieznalezionych
   podaje inne słowa; gdy prowadzą do nowych fragmentów, jest drugie podejście;
4. status notatki: „sprawdzone w plikach” (wszystkie fakty zgodne), „poprawione” (jest sprzeczny: treść dostaje
   sekcję „Poprawka z plików gry:”, a błędne linie są oznaczone, nie usunięte), „porada” (nie ma w niej faktów),
   inaczej „do sprawdzenia”; poprawne fakty trafiają też jako osobne notatki z półki „fakty z plików gry”.

Koszt: podział (Haiku) ok. 0,001 USD, ocena (Sonnet) zwykle 0,02–0,04 USD, razem najwyżej ``MAX_VERIFY_USD``.
Rada bez faktów kosztuje tylko podział. Koszt idzie do osobnych pól liczników (``SearchUsage.record_verification``).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from eu4_supporter.community.pricing import estimate_cost_usd
from eu4_supporter.community.verify_models import CallUsage, JsonModel, VerifyModelError
from eu4_supporter.knowledge.general import country_bound
from eu4_supporter.knowledge.search import fold
from eu4_supporter.knowledge.store import (
    CHECKED_TAG, COMMUNITY_TAG, CORRECTION_HEADER, SHELF_FACTS, STATUS_CORRECTED, STATUS_UNCHECKED, STATUS_VERIFIED,
    STATUS_ADVICE, KnowledgeBase, KnowledgeError, Note,
)

log = logging.getLogger("eu4_supporter.community.verify")

AGREE = "zgodne"
CONTRADICT = "sprzeczne"
NOT_FOUND = "nie znalezione"
VERDICTS = (AGREE, CONTRADICT, NOT_FOUND)
FACT, STATE, ADVICE = CLAIM_TYPES = ("fakt", "stan", "porada")

MAX_CLAIMS = 8
MAX_KEYWORDS = 4
SNIPPET_BUDGET = 20_000
"""Znaków fragmentów plików gry dla modelu."""
RETRY_BUDGET = 8000
EXTRACT_MAX_TOKENS = 2000
JUDGE_MAX_TOKENS = 4000
JUDGE_EFFORT = "medium"
RETRY_MAX_TOKENS = 2500
"""Drugie podejście dotyczy tylko kilku nieznalezionych faktów."""
MAX_VERIFY_USD = 0.08
"""Górny koszt jednej weryfikacji. Pierwsze dwa wywołania mieszczą się w nim przy limitach tokenów; drugie podejście
jest tylko wtedy, gdy zmieści się i jego najgorszy koszt."""
CHARS_PER_TOKEN = 3
MAX_FACTS = 5
MAX_CORRECTION = 700
MARK = " [sprzeczne z plikami gry — patrz Poprawka {n}]"

CODE_ROOTS = ("decisions/", "missions/", "common/", "events/", "history/countries/", "history/diplomacy/")
LOC_ROOT = "localisation/"
MAX_FILES_PER_NEEDLE = 40
"""Słowo, które jest w większej liczbie plików, jest za ogólne (np. „stability”): bierzemy z niego
tylko definicje (``słowo = {``)."""
MAX_LOC_KEYS = 3
CONTEXT_LINES = 6
MAX_BLOCK_LINES = 120
"""Definicja decyzji, misji albo przywileju bywa długa; puste linie i komentarze i tak pomijamy."""
MAX_CLIMB_LINES = 60
"""Słowo użyte w środku bloku: bierzemy największy blok wokół niego, który ma najwyżej tyle linii."""
LOW_VALUE_ROOTS = ("common/cultures/", "common/countries/", "common/country_colors/", "history/diplomacy/")
"""Listy imion, kolory i historyczne sojusze: nazwa kraju trafia tam zawsze, a do sprawdzania rad nic nie
wnoszą. Idą na koniec kolejki (zwykle nie mieszczą się w budżecie)."""
MAX_CONTEXT_KEYWORDS = 3
CONTEXT_ID = 0
"""Słowa tematu całej rady (np. decyzja, o której mowa) szukamy jako twierdzenia nr 0, przed innymi."""
DEFINES_FILE = "common/defines.lua"
MAX_DEFINES_PER_CLAIM = 3
_LOOKS = re.compile(r"_(?:COLOR|[RGBA])(?:_|$)")   # kolory interfejsu mają w nazwach te same słowa co zasady
_DEFINE_LINE = re.compile(r"^\s*([A-Z][A-Z0-9_]+)\s*=")
_DEFINE_FRAGMENT = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z]{4,}")
_TOKEN_STOP = frozenset({"with", "from", "that", "this", "years", "year", "country", "nation", "province",
                         "provinces", "game", "tech", "level", "need", "needs", "required", "requirement"})
MAX_SNIPPETS_PER_CLAIM = 3
MAX_LINE = 200
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_.]{2,}")
_LOC_LINE = re.compile(r'^\s*([\w.\-]+):\d*\s*"(.*)"\s*(?:#.*)?$')
_REF = re.compile(r"^\s*([\w./\- ]+?\.(?:txt|yml|csv|lua))\s*:\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*$")
"""``plik:linia`` z werdyktu; ``.lua`` dla ``common/defines.lua`` (bez tego werdykt o stałych silnika
nigdy nie dawał wyniku). Zakres ``plik:58-61`` też: przy liście prowincji czy warunku
``if``/``else`` gpt-6-luna często tak podaje dowód, a odrzucony zakres kasował poprawny werdykt."""
_LOC_SUFFIX = re.compile(r"_(?:title|desc|name|tooltip|tt)$")


# --------------------------------------------------------------------------- fragmenty plików gry

@dataclass(frozen=True)
class Snippet:
    path: str
    start: int
    end: int
    lines: tuple[str, ...]
    inside: str = ""
    """Bloki, w których stoi fragment, od zewnętrznego, np. „age_of_absolutism”."""
    """Linie od ``start`` do ``end`` (puste i same komentarze pomijamy przy pokazywaniu)."""

    def render(self) -> str:
        shown = []
        for offset, line in enumerate(self.lines):
            code = line.strip()
            if not code or code.startswith("#"):
                continue
            indent = len(line) - len(line.lstrip("\t "))
            shown.append(f"{self.start + offset}: {' ' * min(indent, 8)}{code[:MAX_LINE]}")
        where = f" (inside {self.inside})" if self.inside else ""
        return f"### {self.path}:{self.start}-{self.end}{where}\n" + "\n".join(shown)

    def covers(self, path: str, line: int) -> bool:
        return path == self.path and self.start <= line <= self.end

    def overlaps(self, other: "Snippet") -> bool:
        return other.path == self.path and other.start <= self.end and self.start <= other.end


@dataclass
class _Hit:
    needle: str
    path: str
    line: int  # od 1
    definition: bool


class GameFileSnippets:
    """Wyszukiwanie słów i identyfikatorów w plikach gry jednym przejściem (synchroniczne:
    wołać przez ``asyncio.to_thread``). ``files`` to ``eu4_supporter.game.files.GameFiles``."""

    def __init__(self, files: Any, *, language: str = "english") -> None:
        self.files = files
        self.language = language

    @classmethod
    def for_dir(cls, game_dir: Path) -> "GameFileSnippets":
        from eu4_supporter.game.files import GameFiles
        return cls(GameFiles(Path(game_dir)))

    def _read(self, rel: str) -> str | None:
        from eu4_supporter.game.files import decode
        try:
            return decode((Path(self.files.game_dir) / rel).read_bytes())
        except OSError:
            return None

    def gather(self, claims: Sequence[tuple[int, Sequence[str]]], *, budget: int = SNIPPET_BUDGET,
               context: Sequence[str] = ()) -> list[Snippet]:
        """Fragmenty dla twierdzeń ``(id, słowa)``; razem najwyżej ``budget`` znaków. ``context`` to słowa
        tematu całej rady (np. nazwa decyzji): ich fragmenty idą pierwsze (twierdzenie nr 0)."""
        needles: dict[int, list[str]] = {}
        phrases: dict[str, set[int]] = {}
        defines: dict[int, list[str]] = {}
        tokens: dict[int, set[str]] = {}
        groups = [(CONTEXT_ID, list(context)[:MAX_CONTEXT_KEYWORDS])] if context else []
        groups += [(claim_id, list(words)[:MAX_KEYWORDS]) for claim_id, words in claims]
        for claim_id, words in groups:
            for word in words:
                word = " ".join(str(word).split()).strip("\"'„”")
                if len(word) < 3:
                    continue
                if claim_id != CONTEXT_ID:
                    tokens.setdefault(claim_id, set()).update(
                        t for t in re.split(r"[^a-z0-9]+", fold(word).lower()) if len(t) >= 4 and t not in _TOKEN_STOP)
                if _DEFINE_FRAGMENT.fullmatch(word):  # INTEGRATE_UNION: fragment nazwy z defines.lua
                    defines.setdefault(claim_id, []).append(word)
                    continue
                if _IDENT.fullmatch(word) and ("_" in word or word.islower()):
                    needles.setdefault(claim_id, []).append(word.lower())
                else:
                    phrases.setdefault(word.lower(), set()).add(claim_id)
                    snake = re.sub(r"[^a-z0-9]+", "_", fold(word)).strip("_")
                    if len(snake) >= 4:
                        needles.setdefault(claim_id, []).append(snake)
        loc_snippets: list[tuple[int, Snippet]] = []
        if phrases:
            for claim_id, key, snippet in self._localised(phrases):
                needles.setdefault(claim_id, []).append(key)
                loc_snippets.append((claim_id, snippet))
        candidates = self._code(needles) if needles else []
        candidates += self._defines(defines, tokens)
        if not candidates and not loc_snippets:
            return []
        return _select(candidates, loc_snippets, budget)

    def _defines(self, fragments: dict[int, list[str]], tokens: dict[int, set[str]]) -> list[tuple[int, float, Snippet]]:
        """Stałe silnika z ``common/defines.lua`` (lata unii, progi, limity): po fragmencie nazwy
        (``INTEGRATE_UNION``) albo po co najmniej dwóch słowach twierdzenia w nazwie stałej."""
        if not fragments and not any(len(t) >= 2 for t in tokens.values()):
            return []
        text = self._read(DEFINES_FILE)
        if text is None:
            return []
        lines = text.splitlines()
        names: list[tuple[int, str, set[str]]] = []
        for number, line in enumerate(lines, 1):
            match = _DEFINE_LINE.match(line)
            if match and not _LOOKS.search(match.group(1)):
                name = match.group(1)
                names.append((number, name, set(name.lower().split("_"))))
        out: list[tuple[int, float, Snippet]] = []
        for claim_id in sorted(set(fragments) | set(tokens)):
            scored: dict[int, float] = {}
            for fragment in fragments.get(claim_id, []):
                for number, name, _parts in names:
                    if fragment in name:
                        scored[number] = max(scored.get(number, 0.0), 14.0 - min(len(name) - len(fragment), 20) / 10)
            words = tokens.get(claim_id, set())
            if len(words) >= 2:
                for number, _name, parts in names:
                    common = len(words & parts)
                    if common >= 2:
                        scored[number] = max(scored.get(number, 0.0), 5.0 + common)
            best = sorted(scored.items(), key=lambda item: (-item[1], item[0]))[:MAX_DEFINES_PER_CLAIM]
            for number, score in best:
                out.append((claim_id, score, Snippet(DEFINES_FILE, number, number, (lines[number - 1],))))
        return out

    def _localised(self, phrases: dict[str, set[int]]) -> list[tuple[int, str, Snippet]]:
        """Klucze lokalizacji, których angielski tekst zawiera frazę (najpierw dokładne trafienia)."""
        found: dict[str, list[tuple[int, str, str, int, str]]] = {p: [] for p in phrases}
        suffix = f"_l_{self.language}"
        for rel in self.files.files():
            low_rel = rel.lower()
            if not low_rel.startswith(LOC_ROOT) or suffix not in low_rel:
                continue
            text = self._read(rel)
            if text is None:
                continue
            low = text.lower()
            present = [p for p in phrases if p in low]
            if not present:
                continue
            for number, line in enumerate(text.splitlines(), 1):
                match = _LOC_LINE.match(line)
                if not match:
                    continue
                value = match.group(2).lower()
                for phrase in present:
                    if phrase in value:
                        exact = 0 if value.strip() == phrase else 1
                        found[phrase].append((exact, match.group(1), rel, number, line.strip()))
        out: list[tuple[int, str, Snippet]] = []
        for phrase, hits in found.items():
            hits.sort(key=lambda h: (h[0], len(h[4])))
            seen: set[str] = set()
            for _exact, key, rel, number, line in hits:
                base = _LOC_SUFFIX.sub("", key.lower())
                if base in seen:
                    continue
                seen.add(base)
                for claim_id in sorted(phrases[phrase]):
                    out.append((claim_id, base, Snippet(rel, number, number, (line,))))
                if len(seen) >= MAX_LOC_KEYS:
                    break
        return out

    def _code(self, needles: dict[int, list[str]]) -> list[tuple[int, float, Snippet]]:
        """Kandydaci (twierdzenie, ocena, fragment) z plików skryptów."""
        wanted = sorted({n for words in needles.values() for n in words})
        hits: dict[str, list[_Hit]] = {n: [] for n in wanted}
        files_with: dict[str, int] = {n: 0 for n in wanted}
        texts: dict[str, list[str]] = {}
        for rel in self.files.files():
            low_rel = rel.lower()
            if not low_rel.startswith(CODE_ROOTS) or not low_rel.endswith(".txt"):
                continue
            text = self._read(rel)
            if text is None:
                continue
            low = text.lower()
            present = [n for n in wanted if n in low]
            if not present:
                continue
            lines = text.splitlines()
            kept = False
            for needle in present:
                files_with[needle] += 1
                pattern = re.compile(rf"(?<![\w.]){re.escape(needle)}(?![\w])")
                definition = re.compile(rf"^\s*(?:{re.escape(needle)}\s*=\s*\{{|key\s*=\s*{re.escape(needle)}\s*(?:#|$))")
                for number, line in enumerate(lines, 1):
                    low_line = line.lower()
                    if needle in low_line and pattern.search(low_line):
                        hits[needle].append(_Hit(needle, rel, number, bool(definition.match(low_line))))
                        kept = True
            if kept:
                texts[rel] = lines
        candidates: list[tuple[int, float, Snippet]] = []
        outlines: dict[str, _Outline] = {}
        for claim_id, words in needles.items():
            others = set(words)
            for needle in dict.fromkeys(words):
                generic = files_with.get(needle, 0) > MAX_FILES_PER_NEEDLE
                for hit in hits.get(needle, [])[:200]:
                    if generic and not hit.definition:
                        continue
                    if hit.path not in outlines:
                        outlines[hit.path] = _Outline(texts[hit.path])
                    snippet = outlines[hit.path].around(hit)
                    region = " ".join(snippet.lines).lower()
                    score = (10.0 if hit.definition else 0.0) + _root_weight(hit.path)
                    score += sum(2.0 for other in others if other != needle and other in region)
                    candidates.append((claim_id, score, snippet))
        return candidates


def _root_weight(path: str) -> float:
    for weight, root in ((-12.0, LOW_VALUE_ROOTS), (3.0, "decisions/"), (3.0, "missions/"), (2.0, "common/"),
                         (1.0, "history/")):
        if path.startswith(root):
            return weight
    return 0.0


class _Outline:
    """Bloki ``{ }`` jednego pliku skryptu."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines
        self.blocks: list[list[int]] = []   # pierwsza linia, ostatnia linia, blok wokół (-1: brak)
        self.at: list[int] = []             # blok, w którym jest linia; przy linii otwierającej ten, który otwiera
        current = -1
        for number, line in enumerate(lines):
            code = line.split("#", 1)[0]
            before, known = current, len(self.blocks)
            for brace in re.findall(r"[{}]", code):
                if brace == "{":
                    self.blocks.append([number, len(lines) - 1, current])
                    current = len(self.blocks) - 1
                elif current >= 0:
                    self.blocks[current][1] = number
                    current = self.blocks[current][2]
            self.at.append(known if len(self.blocks) > known else before)

    def around(self, hit: _Hit) -> Snippet:
        """Cały blok definicji albo największy nieduży blok wokół użytego słowa."""
        index = hit.line - 1
        block = self.at[index]
        if block < 0:
            start, end, outer = max(0, index - CONTEXT_LINES), min(len(self.lines) - 1, index + CONTEXT_LINES), -1
        else:
            while not hit.definition and (parent := self.blocks[block][2]) >= 0 \
                    and self.blocks[parent][1] - self.blocks[parent][0] < MAX_CLIMB_LINES:
                block = parent
            start, end, outer = self.blocks[block]
            if index - start >= MAX_BLOCK_LINES:   # słowo daleko w bardzo długim bloku
                start = index - MAX_BLOCK_LINES // 2
            end = min(end, start + MAX_BLOCK_LINES - 1)
        names: list[str] = []
        while outer >= 0:
            names.insert(0, self.lines[self.blocks[outer][0]].split("=", 1)[0].strip()[:60])
            outer = self.blocks[outer][2]
        return Snippet(hit.path, start + 1, end + 1, tuple(self.lines[start:end + 1]), " > ".join(n for n in names if n))


def _select(candidates: list[tuple[int, float, Snippet]], loc: list[tuple[int, Snippet]],
            budget: int) -> list[Snippet]:
    """Najlepsze fragmenty po kolei dla każdego twierdzenia, aż do budżetu znaków, bez nakładania się."""
    chosen: list[Snippet] = []
    used = 0

    def take(snippet: Snippet) -> bool:
        nonlocal used
        if any(s.overlaps(snippet) for s in chosen):
            return False
        size = len(snippet.render()) + 2
        if used + size > budget:
            return False
        chosen.append(snippet)
        used += size
        return True

    for _claim, snippet in loc:  # krótkie: nazwa z gry <-> identyfikator
        take(snippet)
    per_claim: dict[int, list[Snippet]] = {}
    for claim_id, _score, snippet in sorted(candidates, key=lambda c: (-c[1], c[2].path, c[2].start)):
        per_claim.setdefault(claim_id, []).append(snippet)
    queues = [list(v) for _k, v in sorted(per_claim.items())]
    taken = [0] * len(queues)
    while any(q and n < MAX_SNIPPETS_PER_CLAIM for q, n in zip(queues, taken)):
        for index, queue in enumerate(queues):
            while queue and taken[index] < MAX_SNIPPETS_PER_CLAIM:
                if take(queue.pop(0)):
                    taken[index] += 1
                    break
    # dla modelu: najpierw kod w kolejności wyboru (temat rady, potem najlepsze trafienia twierdzeń),
    # na końcu krótkie linie lokalizacji; w kalibracji blok decyzji zgubiony między liniami z
    # ``localisation/`` i misjami częściej kończył się bez werdyktu
    code = [s for s in chosen if not s.path.startswith(LOC_ROOT)]
    return code + sorted((s for s in chosen if s.path.startswith(LOC_ROOT)), key=lambda s: (s.path, s.start))


# --------------------------------------------------------------------------- twierdzenia i werdykty

EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "context_keywords": {"type": "array", "items": {"type": "string"}},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "quote": {"type": "string"},
                    "claim": {"type": "string"},
                    "type": {"type": "string", "enum": list(CLAIM_TYPES)},
                    "keywords": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "quote", "claim", "type", "keywords"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["context_keywords", "claims"],
    "additionalProperties": False,
}

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "evidence": {"type": "string"},  # najpierw dowód, potem werdykt (kolejność pól)
                    "ref": {"type": "string"},
                    "verdict": {"type": "string", "enum": list(VERDICTS)},
                    "correct": {"type": "string"},
                    "fact_title": {"type": "string"},
                    "fact": {"type": "string"},
                    "search": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["id", "evidence", "ref", "verdict", "correct", "fact_title", "fact", "search"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdicts"],
    "additionalProperties": False,
}

EXTRACT_SYSTEM = """\
You check Europa Universalis IV (game version {version}) advice against the game files. You do NOT judge \
the advice now: only split it and say what to search for.
context_keywords: up to {max_context} search terms for the thing the whole advice is about (the decision, \
building, mission, government reform or mechanic), as exact English in-game names \
(e.g. "Form Polish-Lithuanian Commonwealth", "Temple") or script identifiers; empty if it is pure strategy.
Split the advice (Polish) into separate claims, at most {max_claims}, skipping filler. The three types are \
checked in different ways, so never mix them in one claim: a sentence such as "take X, because it costs 5" is \
a porada and a fakt. Each number, cost, modifier and condition is its own claim, but a list of things for one \
requirement (e.g. the provinces you must own) stays one claim. No claim only because something is named (no \
"X is a building"). For each claim:
- id: 1, 2, 3...;
- quote: the exact fragment copied from the advice (at most 200 characters);
- claim: what the ADVICE says, in one short Polish sentence, with the advice's own numbers and names, even \
if you think they are wrong; never correct, complete or comment on it;
- type: "fakt" = a rule, number, cost, condition, modifier or name that is written in the game files and is the \
same in every campaign (also the start of the game in 1444: borders, rulers, wars); "stan" = something true only \
in this player's campaign at some moment: how much money, manpower or prestige they have, who their allies are, \
when their truce ends, whom they employ; "porada" = what to do, in what order, whether it is worth it, what \
usually happens, what the AI likes to do. When you hesitate between fakt and porada, ask if a line in a script \
file could prove it: if not, it is a porada;
- keywords: up to {max_keywords} search terms that find it in the game files: script identifiers in \
lower case (e.g. adm_tech, local_tax_modifier, temple, owns_core_province), exact English in-game names \
(e.g. "Krakow", "Workshop", "Union of Lublin"), and for engine rules (years, thresholds, limits) a fragment of \
the likely constant name in common/defines.lua in UPPER_CASE plus two plain English words of the rule \
(e.g. INTEGRATE_UNION, "integrate", "union"); empty for stan and porada.
Answer only with the JSON object."""

JUDGE_SYSTEM = """\
You compare claims about Europa Universalis IV {version} with excerpts from its game files. Use ONLY the \
excerpts below, never your own memory of the game. Each excerpt starts with "### path:first-last", with the \
names of the blocks around it in brackets, and every line starts with its line number. Judge what the advice quote says, not what it should say. Reading the \
script: in a decision "allow" lists what is required to take it and "potential" only when it is shown; \
OR = one of them is enough; NOT = must not be true; "if = {{ limit = ... }} else = ..." is a conditional \
requirement: a claim matching the else (default) branch is zgodne, a claim matching only the special \
branch (behind a flag or condition the advice does not mention) is sprzeczne; "adm_tech = 10" means at least 10; "owns_core_province = 262 # Krakow" \
names the province in the comment; "num_of_cities" counts owned provinces (what players call provinces); \
modifiers are fractions (0.4 = +40%); a modifier with the same name as the thing (e.g. seat_in_parliament) \
is what the thing gives; common/defines.lua holds engine \
rules (e.g. "SOME_RULE_MIN_YEARS = 20" = 20 years). A claim the excerpts do not mention is "nie \
znalezione", never "sprzeczne". The advice is in Polish: Polish names are translations of the English \
in-game names (Świątynia = Temple, Gdańsk = Danzig), never a contradiction; "aneksja dyplomatyczna" of a \
personal union partner is integration. General rules (defines, building definitions) apply to every \
country, so they confirm or contradict a claim about a specific country. Compare a list (e.g. provinces) as \
a whole. For every claim, in this order:
- evidence: first look for the excerpt lines about the claim and copy the most relevant one (or two) \
exactly, with its "path:line"; "" if no excerpt is about it;
- ref: the "path:line" of the excerpt line that proves the verdict (it must be shown in the excerpts), \
"" for nie znalezione;
- verdict: "zgodne" if the evidence confirms the claim, "sprzeczne" if it shows a different value, \
condition or list, "nie znalezione" if there is no evidence. Be neither timid nor bold: evidence that settles \
the claim gives a verdict even when the advice words it differently, and a guess never does;
- correct: for sprzeczne the full correct value or condition from the files (the whole list, both \
branches of a conditional) in one short Polish sentence, otherwise "";
- fact_title and fact: for zgodne and sprzeczne a short Polish title that starts with what the fact is \
about (at most 80 characters, e.g. "Rzeczpospolita (decyzja): technologia administracyjna", "Świątynia: \
koszt") and the fact from the files in one Polish sentence that names it too; otherwise "";
- search: for nie znalezione up to 3 other search terms that would lead to the rule in the game files (script \
identifiers in lower case, exact English in-game names, constant names from defines.lua), different from the \
excerpts you see; otherwise [].
Answer only with the JSON object."""


@dataclass
class ClaimResult:
    id: int
    quote: str
    claim: str
    type: str
    keywords: list[str]
    verdict: str = ""
    """Tylko fakt: ``VERDICTS``."""
    ref: str = ""
    correct: str = ""
    fact_title: str = ""
    fact: str = ""
    search: list[str] = field(default_factory=list)


@dataclass
class VerificationReport:
    claims: list[ClaimResult]
    usage: CallUsage = field(default_factory=CallUsage)
    provider: str = ""
    model: str = ""
    game_version: str = ""
    snippets: int = 0

    def of(self, kind: str) -> list[ClaimResult]:
        return [c for c in self.claims if c.type == kind]

    def count(self, verdict: str) -> int:
        return sum(1 for c in self.claims if c.verdict == verdict)

    def counts(self) -> dict[str, int]:
        return {**{v: self.count(v) for v in VERDICTS}, **{kind: len(self.of(kind)) for kind in (STATE, ADVICE)}}

    @property
    def status(self) -> str:
        """„poprawione”, gdy cokolwiek jest sprzeczne; „sprawdzone w plikach” tylko wtedy, gdy KAŻDY fakt jest zgodny.
        Fakt, którego nie znaleziono, zostawia radę „do sprawdzenia”: inaczej błędna liczba dostałaby etykietę
        „sprawdzone” obok jednej prawdziwej (kalibracja 2026-12-10: rada o Rzeczpospolitej z błędnymi rdzeniami i
        technologią raz tak wyszła). Porady nic tu nie zmieniają, a rada z samych porad ma własny status."""
        if self.count(CONTRADICT):
            return STATUS_CORRECTED
        facts = self.of(FACT)
        if not facts:
            return STATUS_ADVICE if self.of(ADVICE) else STATUS_UNCHECKED
        return STATUS_VERIFIED if all(c.verdict == AGREE for c in facts) else STATUS_UNCHECKED


class VerifierUnavailable(Exception):
    """Brak modelu (klucza) albo plików gry: notatka zostaje „do sprawdzenia”."""


def advice_text(body: str) -> str:
    """Treść rady bez poprawki i bez znaczników."""
    return strip_correction(body).strip()


def strip_correction(text: str) -> str:
    """Bez sekcji „Poprawka z plików gry:” i bez znaczników sprzecznych linii (ponowne sprawdzenie)."""
    start = text.find(CORRECTION_HEADER)
    if start >= 0:
        text = text[:start].rstrip()
    return re.sub(r" \[sprzeczne z plikami gry — patrz Poprawka \d+\]", "", text)


def correction_section(body: str) -> str | None:
    """Sekcja „Poprawka z plików gry:” z treści notatki (do pokazania obok odpowiedzi z pamięci)."""
    start = body.find(CORRECTION_HEADER)
    return body[start:].strip() if start >= 0 else None


def _parse_ref(ref: str) -> tuple[str, int, int] | None:
    """``(plik, pierwsza, ostatnia linia)``; ``None`` dla złego zapisu albo odwróconego zakresu."""
    match = _REF.match(ref or "")
    if not match:
        return None
    first = int(match.group(2))
    last = int(match.group(3) or first)
    if last < first:
        return None
    return match.group(1).strip(), first, last


class NoteVerifier:
    """Sprawdza jedną notatkę: ``model_factory`` dzieli radę na twierdzenia, ``judge_factory`` ocenia fakty (bez niej
    ten sam model; ``None`` z fabryki = brak klucza), a fragmenty plików gry daje ``snippets_factory`` (``None`` = brak
    gry). Fabryki wołane leniwie przy pierwszym użyciu."""

    def __init__(self, model_factory: Callable[[], JsonModel | None],
                 snippets_factory: Callable[[], GameFileSnippets | None], *, game_version: str,
                 judge_factory: Callable[[], JsonModel | None] | None = None,
                 today: Callable[[], date] = date.today) -> None:
        self._model_factory = model_factory
        self._judge_factory = judge_factory
        self._snippets_factory = snippets_factory
        self.game_version = game_version
        self._today = today
        self._model: JsonModel | None = None
        self._judge: JsonModel | None = None
        self._snippets: GameFileSnippets | None = None
        self._resolved = False

    @classmethod
    def from_config(cls, *, game_version: str) -> "NoteVerifier":
        from eu4_supporter.community.verify_models import build_json_model, build_judge_model

        def snippets() -> GameFileSnippets | None:
            from eu4_supporter.game.install import find_game_dir
            game_dir = find_game_dir()
            return GameFileSnippets.for_dir(game_dir) if game_dir else None

        return cls(build_json_model, snippets, judge_factory=build_judge_model, game_version=game_version)

    def _resolve(self) -> None:
        if not self._resolved:
            self._model = self._model_factory()
            self._judge = self._judge_factory() if self._judge_factory is not None else self._model
            self._snippets = self._snippets_factory()
            self._resolved = True
        if self._model is None or self._judge is None:
            raise VerifierUnavailable("brak klucza Anthropic i OpenAI do sprawdzania rad")
        if self._snippets is None:
            raise VerifierUnavailable("nie znalazłem plików gry")

    async def verify(self, note: Note) -> VerificationReport:
        """Raport dla treści ``note.body``. Rzuca ``VerifierUnavailable`` albo ``VerifyModelError``."""
        await asyncio.to_thread(self._resolve)
        assert self._model is not None and self._judge is not None and self._snippets is not None
        model, judge, snippets = self._model, self._judge, self._snippets
        advice = advice_text(note.body)
        report = VerificationReport([], provider=judge.provider, model=judge.model, game_version=self.game_version)
        if not advice:
            return report
        try:
            reply = await model.complete_json(
                system=EXTRACT_SYSTEM.format(version=self.game_version, max_claims=MAX_CLAIMS,
                                             max_keywords=MAX_KEYWORDS, max_context=MAX_CONTEXT_KEYWORDS),
                user=f"Advice:\n{advice}", schema=EXTRACT_SCHEMA, name="claims", max_tokens=EXTRACT_MAX_TOKENS)
        except VerifyModelError as exc:
            report.usage.add(exc.usage)
            exc.usage = report.usage
            raise
        report.usage.add(reply.usage)
        report.claims = _claims(reply.data)
        facts = report.of(FACT)
        checkable = [(c.id, c.keywords) for c in facts if c.keywords]
        if not checkable:
            return report
        context = [str(w) for w in reply.data.get("context_keywords") or [] if str(w).strip()]
        found = await asyncio.to_thread(snippets.gather, checkable, context=context[:MAX_CONTEXT_KEYWORDS])
        report.snippets = len(found)
        if not found:
            return report
        try:
            judged = await judge.complete_json(
                system=JUDGE_SYSTEM.format(version=self.game_version), user=_to_judge(facts, found),
                schema=JUDGE_SCHEMA, name="verdicts", max_tokens=JUDGE_MAX_TOKENS, effort=JUDGE_EFFORT)
        except VerifyModelError as exc:
            report.usage.add(exc.usage)
            exc.usage = report.usage
            raise
        report.usage.add(judged.usage)
        _apply_verdicts(facts, judged.data, found)
        await self._second_look(judge, report, snippets, found)
        return report

    async def _second_look(self, judge: JsonModel, report: VerificationReport, snippets: GameFileSnippets,
                           shown: Sequence[Snippet]) -> None:
        """Drugie podejście do faktów, których nie było w pokazanych fragmentach: szukamy ich słowami, które podał
        oceniający. Bez nowych fragmentów nie ma czego oceniać drugi raz."""
        missing = [c for c in report.of(FACT) if c.verdict == NOT_FOUND and c.search]
        if not missing:
            return
        more = await asyncio.to_thread(snippets.gather, [(c.id, c.search) for c in missing], budget=RETRY_BUDGET)
        more = [s for s in more if not any(s.overlaps(old) for old in shown)]
        if not more:
            return
        system, user = JUDGE_SYSTEM.format(version=self.game_version), _to_judge(missing, more)
        worst = estimate_cost_usd(judge.provider, judge.model, {
            "input_tokens": (len(system) + len(user)) // CHARS_PER_TOKEN + 1, "output_tokens": RETRY_MAX_TOKENS})
        if worst is None or report.usage.usd + worst > MAX_VERIFY_USD:
            log.info("Bez drugiego podejścia: koszt %.4f + %s USD", report.usage.usd, worst)
            return
        try:
            again = await judge.complete_json(system=system, user=user, schema=JUDGE_SCHEMA, name="verdicts",
                                              max_tokens=RETRY_MAX_TOKENS, effort=JUDGE_EFFORT)
        except VerifyModelError as exc:  # pierwsza ocena jest ważna; płacimy tylko za próbę
            report.usage.add(exc.usage)
            log.info("Drugie podejście do weryfikacji nie wyszło: %s", exc)
            return
        report.usage.add(again.usage)
        _apply_verdicts(missing, again.data, more)


def _to_judge(facts: Sequence[ClaimResult], shown: Sequence[Snippet]) -> str:
    excerpts = "\n\n".join(s.render() for s in shown)
    listed = "\n".join(f"{c.id}. {c.claim}" + (f" (advice: „{c.quote}”)" if c.quote else "") for c in facts)
    return f"Game file excerpts:\n{excerpts}\n\nClaims to judge:\n{listed}"


def _claims(data: dict[str, Any]) -> list[ClaimResult]:
    out: list[ClaimResult] = []
    seen: set[int] = set()
    for raw in data.get("claims") or []:
        if not isinstance(raw, dict):
            continue
        try:
            claim_id = int(raw.get("id"))
        except (TypeError, ValueError):
            continue
        claim = " ".join(str(raw.get("claim") or "").split())
        if claim_id in seen or not claim:
            continue
        seen.add(claim_id)
        kind = raw.get("type") if raw.get("type") in CLAIM_TYPES else ADVICE
        words = [str(w) for w in raw.get("keywords") or [] if str(w).strip()][:MAX_KEYWORDS]
        out.append(ClaimResult(claim_id, str(raw.get("quote") or "")[:300], claim[:300],
                               kind, words, verdict=NOT_FOUND if kind == FACT else ""))
        if len(out) >= MAX_CLAIMS:
            break
    return out


def _apply_verdicts(facts: Sequence[ClaimResult], data: dict[str, Any], shown: Sequence[Snippet]) -> None:
    """Werdykty modelu; zgodne/sprzeczne bez linii z pokazanych fragmentów -> „nie znalezione”."""
    by_id = {c.id: c for c in facts}
    for raw in data.get("verdicts") or []:
        if not isinstance(raw, dict):
            continue
        try:
            claim = by_id.get(int(raw.get("id")))
        except (TypeError, ValueError):
            continue
        if claim is None:
            continue
        verdict = str(raw.get("verdict") or NOT_FOUND)
        ref = _parse_ref(str(raw.get("ref") or ""))
        if verdict not in (AGREE, CONTRADICT) or ref is None or not any(
                s.covers(ref[0], ref[1]) and s.covers(ref[0], ref[2]) for s in shown):
            claim.verdict = NOT_FOUND  # bez dowodu w pokazanych fragmentach nie ma werdyktu
            claim.search = [str(w) for w in raw.get("search") or [] if str(w).strip()][:MAX_KEYWORDS]
            continue
        correct = " ".join(str(raw.get("correct") or "").split())[:300]
        if verdict == CONTRADICT and not correct:
            claim.verdict = NOT_FOUND
            continue
        claim.verdict = verdict
        claim.ref = f"{ref[0]}:{ref[1]}" + (f"-{ref[2]}" if ref[2] != ref[1] else "")
        claim.correct = correct if verdict == CONTRADICT else ""
        claim.fact_title = " ".join(str(raw.get("fact_title") or "").split())[:100]
        claim.fact = " ".join(str(raw.get("fact") or "").split())[:400]


# --------------------------------------------------------------------------- zapis wyniku

def _line_with(lines: Sequence[str], quote: str) -> int | None:
    quote = fold(quote.strip()).lower()[:80]
    return next((n for n, line in enumerate(lines) if quote and quote in fold(line).lower()), None)


_BULLET = re.compile(r"\s*(?:(?:[-*•]|\d+[.)])\s+)?")
_NEXT_SENTENCE = re.compile(r"(?<=\w{4}[.!?])\s+(?=[^\W\d_])")   # po „np.” i „tys.” zdanie trwa dalej


def without_state(body: str, report: VerificationReport) -> str:
    """Treść bez zdań, które mówią o stanie jednej kampanii: w następnej byłyby nieprawdą."""
    lines = strip_correction(body).splitlines()
    useful = {_line_with(lines, claim.quote) for claim in report.claims if claim.type != STATE}
    state: dict[int, list[str]] = {}
    for claim in report.of(STATE):
        if (index := _line_with(lines, claim.quote)) is not None:
            state.setdefault(index, []).append(claim.quote)
    left = {index: _cut_out(lines[index], quotes) if index in useful else "" for index, quotes in state.items()}
    return "\n".join(text for index, line in enumerate(lines) if (text := left.get(index, line)) or index not in left).strip()


def _cut_out(line: str, quotes: Sequence[str]) -> str:
    """Linijka bez całych zdań ze stanem. Rada z tego samego zdania wypada razem z nim: „Nie atakuj Granady, bo macie
    rozejm” bez powodu byłoby zakazem na zawsze."""
    plain, spans = fold(line), []
    for quote in (fold(q.strip(" .,;:")) for q in quotes):
        at = plain.find(quote) if quote and len(plain) == len(line) else -1
        if at < 0:
            return ""
        spans.append((at, at + len(quote)))
    bullet = _BULLET.match(line).end()
    ends = [bullet, *(found.end() for found in _NEXT_SENTENCE.finditer(line, bullet)), len(line)]
    kept = [line[a:b].strip() for a, b in zip(ends, ends[1:]) if all(b <= start or a >= stop for start, stop in spans)]
    return line[:bullet] + " ".join(kept) if any(kept) else ""


def corrected_body(body: str, report: VerificationReport) -> str:
    """Treść z oznaczonymi sprzecznymi liniami i sekcją „Poprawka z plików gry:” na końcu."""
    lines = strip_correction(body).splitlines()
    items: list[str] = []
    for number, claim in enumerate((c for c in report.claims if c.verdict == CONTRADICT), 1):
        if (index := _line_with(lines, claim.quote)) is not None:
            lines[index] = lines[index].rstrip() + MARK.format(n=number)
        items.append(f"{number}. Rada: „{claim.claim}” — według plików gry {report.game_version}: "
                     f"{claim.correct} ({claim.ref}).")
    section = CORRECTION_HEADER
    for item in items:
        if len(section) + len(item) + 1 > MAX_CORRECTION:
            section += "\n(…kolejne sprzeczności w zapisie weryfikacji notatki)"
            break
        section += "\n" + item
    return "\n".join(lines).rstrip() + "\n\n" + section


def verification_record(report: VerificationReport, today: date) -> dict[str, Any]:
    return {
        "date": today.isoformat(), "game_version": report.game_version,
        "model": f"{report.provider}/{report.model}",
        "counts": report.counts(),
        "usd": round(report.usage.usd, 6),
        "claims": [{"claim": c.claim[:200], "type": c.type, **({"verdict": c.verdict} if c.verdict else {}),
                    **({"ref": c.ref} if c.ref else {}), **({"correct": c.correct[:200]} if c.correct else {})}
                   for c in report.claims],
    }


def save_facts(kb: KnowledgeBase, note: Note, report: VerificationReport) -> list[str]:
    """Poprawne fakty z weryfikacji jako notatki „fakty z plików gry” (bez duplikatów po tytule)."""
    saved: list[str] = []
    topics = [t for t in note.tags if t not in (COMMUNITY_TAG, "reddit", "wiki", "forum")]
    refs: set[str] = set()
    for claim in report.claims:
        if len(saved) >= MAX_FACTS:
            break
        if claim.verdict not in (AGREE, CONTRADICT) or not claim.fact or len(claim.fact_title) < 3:
            continue
        path = claim.ref.rpartition(":")[0]
        if path.startswith(LOC_ROOT):  # sama nazwa z lokalizacji to nie fakt o grze
            continue
        if claim.ref in refs or _fact_for_line(kb, claim.ref, claim.fact_title) is not None:
            continue  # ta linia pliku ma już fakt (inny tytuł od modelu to wciąż ten sam fakt)
        refs.add(claim.ref)
        title = _fact_title(kb, claim.fact_title[:120], claim.ref)
        if title is None:
            log.info("Fakt „%s” ma tytuł cudzej notatki; pomijam", claim.fact_title)
            continue
        body = f"{claim.fact}\nPlik: {claim.ref} (pliki gry {report.game_version})."
        same = kb.find_by_title(title)
        if same is not None and same.body == body and same.status == STATUS_VERIFIED:
            saved.append(same.id)  # ten sam fakt z ponownego sprawdzenia: bez zapisu i wpisu w historii
            continue
        try:
            result = kb.save(
                title=title, kind="fakt_z_plikow", body=body,
                tags=[*(t for t in topics if t not in note.countries or country_bound(path, t)), CHECKED_TAG], confidence="pewne", shelf=SHELF_FACTS,
                sources=[{"title": f"Pliki gry {report.game_version}: {path}", "url": f"gra:{path}"}],
                game_version=report.game_version,
            )
            # linia z pliku była we fragmentach pokazanych modelowi: status jak u sprawdzonej rady
            if result.note.status != STATUS_VERIFIED:
                kb.apply_verification(result.note.id, expected_body=result.note.body, status=STATUS_VERIFIED,
                                      verification={"ref": claim.ref, "game_version": report.game_version},
                                      change=f"fakt z plików gry ({claim.ref})")
        except (KnowledgeError, OSError) as exc:
            log.warning("Nie zapisałem faktu z weryfikacji: %s", exc)
            continue
        saved.append(result.note.id)
    return saved


def _fact_for_line(kb: KnowledgeBase, ref: str, title: str) -> Note | None:
    """Fakt z tej samej linii pliku pod INNYM tytułem (ten sam tytuł to zwykła aktualizacja)."""
    marker = f"Plik: {ref} "
    wanted = " ".join(title.split()).casefold()
    return next((n for n in kb.notes() if n.shelf == SHELF_FACTS and marker in n.body
                 and " ".join(n.title.split()).casefold() != wanted), None)


def _fact_title(kb: KnowledgeBase, title: str, ref: str) -> str | None:
    """Tytuł faktu bez kolizji. Ten sam tytuł i ta sama linia pliku to ten sam fakt (aktualizacja,
    bez duplikatu). Ten sam tytuł z innej linii to inny fakt (np. „Wymagana technologia” dwóch różnych
    decyzji): dostaje w tytule plik, a w razie potrzeby i linię, zamiast nadpisać tamten."""
    path, _sep, line = ref.rpartition(":")
    stem = Path(path).stem
    for candidate in (title, f"{title} ({stem})", f"{title} ({stem}:{line})"):
        existing = kb.find_by_title(candidate)
        if existing is None:
            return candidate
        if existing.shelf == SHELF_FACTS and f"Plik: {ref} " in existing.body:
            return candidate
        if existing.shelf != SHELF_FACTS and candidate == title:
            return None  # tytuł cudzej notatki (rada, przepis): nie podszywamy się
    return None


def apply_report(kb: KnowledgeBase, note: Note, report: VerificationReport, *, today: date) -> Note | None:
    """Status (i ewentualnie poprawiona treść) notatki + fakty. ``None``: treść zmieniła się w międzyczasie albo był w
    niej tylko stan jednej kampanii i notatki już nie ma."""
    status = report.status
    general = without_state(note.body, report)
    if not general:
        kb.remove(note.id, expected_body=note.body)
        return None
    body = corrected_body(general, report) if status == STATUS_CORRECTED else general
    updated = kb.apply_verification(note.id, expected_body=note.body, status=status, body=body,
                                    verification=verification_record(report, today))
    if updated is not None:
        save_facts(kb, updated, report)
    return updated
