"""Fragmenty plików gry dla weryfikatora rad przez lokalną bazę RAG (``eu4_supporter.rag``).

Baza wskazuje tylko MIEJSCE (``source_path`` + ``lines``) definicji decyzji, budynku, idei, stałej z
``common/defines.lua``…; treść czytamy na nowo z plików gry (``GameFiles``), żeby numery linii, które
sędzia cytuje jako ``plik:linia``, były dokładnie takie jak w grze. Długie bloki (np. decyzja
Rzeczypospolitej, linie 3–156) przycinamy do okna wokół linii ze słowami twierdzenia, w limitach
``MAX_BLOCK_LINES``/``MAX_OTHER_BLOCK_LINES`` jak w ``GameFileSnippets``.

``CombinedSnippets`` bierze najpierw fragmenty z bazy, a pozostały budżet dopełnia starym
przeszukiwaniem plików (``GameFileSnippets``: linie lokalizacji, rzadkie słowa); gdy baza zawiedzie,
działa samo stare przeszukiwanie. Wszystko synchroniczne: wołać przez ``asyncio.to_thread``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from eu4_supporter.community.verify import (
    _DEFINE_FRAGMENT, _IDENT, CONTEXT_ID, CONTEXT_LINES, LOC_ROOT, MAX_BLOCK_LINES,
    MAX_CONTEXT_KEYWORDS, MAX_KEYWORDS, MAX_OTHER_BLOCK_LINES, MAX_SNIPPETS_PER_CLAIM, SNIPPET_BUDGET, Snippet,
    _root_weight,
)
from eu4_supporter.knowledge.search import fold
from eu4_supporter.rag import is_game_file

log = logging.getLogger("eu4_supporter.community.rag_snippets")

SEARCH_LIMIT = 6
"""Rekordów z jednego wyszukiwania hybrydowego (ok. 0,4–1 s na zapytanie)."""
SYMBOL_SCORE = 10.0
SEARCH_SCORE = 6.0
"""Dokładny symbol/alias jest pewniejszy niż wynik wyszukiwania (który traci 1 punkt za każde miejsce)."""
TERM_SCORE = 2.0


@dataclass
class _Candidate:
    claim_id: int
    score: float
    snippet: Snippet
    header: Snippet | None = None
    """Pierwsza linia bloku (``nazwa = {``), gdy okno jej nie obejmuje: sędzia widzi, czego dotyczy okno."""


def _cap(path: str) -> int:
    return MAX_BLOCK_LINES if path.startswith(("decisions/", "missions/")) else MAX_OTHER_BLOCK_LINES


def _size(snippet: Snippet) -> int:
    return len(snippet.render()) + 2  # jak w ``verify._select``: fragmenty łączone pustą linią


def _clean(word: Any) -> str:
    return " ".join(str(word).split()).strip("\"'„”")


def _terms(word: str) -> set[str]:
    """Słowa do szukania w liniach bloku: całe słowo i jego zapis ``snake_case`` (bez części fraz:
    „nation” z „Form Spanish Nation” trafiało w ``normal_or_historical_nations`` na początku bloku)."""
    out = {word.lower()}
    snake = re.sub(r"[^a-z0-9]+", "_", fold(word).lower()).strip("_")
    if len(snake) >= 4:
        out.add(snake)
    return {t for t in out if len(t) >= 3}


def _is_identifier(word: str) -> bool:
    return bool(_IDENT.fullmatch(word) and ("_" in word or word.islower()))


class RagSnippets:
    """Fragmenty plików gry wskazane przez bazę RAG (``index``: ``eu4_supporter.rag.RagIndex`` albo
    obiekt z ``symbol``/``search``), treść z ``files`` (``eu4_supporter.game.files.GameFiles``)."""

    def __init__(self, index: Any, files: Any) -> None:
        self.index = index
        self.files = files

    # ------------------------------------------------------------------ odczyt plików

    def _lines(self, rel: str, cache: dict[str, list[str] | None]) -> list[str] | None:
        if rel not in cache:
            from eu4_supporter.game.files import GameFileError, decode
            try:
                _rel, full = self.files.resolve(rel)
                cache[rel] = decode(full.read_bytes()).splitlines()
            except (GameFileError, OSError, ValueError):
                cache[rel] = None
        return cache[rel]

    # ------------------------------------------------------------------ zapytania do bazy

    def _records(self, words: list[str]) -> list[tuple[float, int, dict[str, Any]]]:
        """Rekordy plików gry dla słów jednego twierdzenia: ``(ocena bazowa, miejsce w wyszukiwaniu albo -1
        dla dokładnego symbolu, rekord)``."""
        found: list[tuple[float, int, dict[str, Any]]] = []
        query: list[str] = []
        unresolved: list[str] = []
        for word in words:
            # dokładny symbol/alias jest tani (ok. 0,01 s): też dla nazw z gry („Temple”, „Workshop”)
            exact = [(SYMBOL_SCORE, -1, r) for r in self.index.symbol(word) or [] if is_game_file(r)]
            found += exact
            if not _is_identifier(word) or _DEFINE_FRAGMENT.fullmatch(word):
                query.append(word)  # nazwa z gry albo fragment nazwy stałej (INTEGRATE_UNION)
            elif not exact:
                unresolved.append(word)  # identyfikator bez własnej definicji (adm_tech, owns_core_province)
        if not query and not found:
            query = unresolved  # same identyfikatory bez definicji: niech szuka baza
        if query:
            hits = self.index.search(" ".join(query), limit=SEARCH_LIMIT, game_files_only=True) or []
            found += [(SEARCH_SCORE - rank, rank, r) for rank, r in enumerate(r for r in hits if is_game_file(r))]
        return found

    # ------------------------------------------------------------------ okna

    def _window(self, lines: list[str], record: dict[str, Any], terms: set[str]
                ) -> tuple[Snippet, Snippet | None, int] | None:
        """Okno bloku z rekordu, linia nagłówka bloku (gdy okno jej nie obejmuje) i liczba różnych słów
        twierdzenia w całym bloku."""
        path = str(record["source_path"])
        first, last = (int(n) for n in record["lines"])
        last = min(last, len(lines))
        if first < 1 or first > last:
            return None
        own = str(record.get("symbol") or "").lower()
        wanted = [t for t in terms if t != own]
        matches: list[tuple[int, set[str]]] = []
        for number in range(first, last + 1):
            low = lines[number - 1].lower()
            hit = {t for t in wanted if t in low}
            if hit:
                matches.append((number, hit))
        cap = _cap(path)
        start, end = first, last
        if last - first + 1 > cap:
            if not matches:
                end = first + cap - 1  # słów nie ma w bloku: początek definicji (koszt, warunki)
            else:
                start, end = _best_cluster(matches, first, last, cap)
        chunk = tuple(lines[start - 1:end])
        snippet = Snippet(path, start, start + len(chunk) - 1, chunk)
        header = Snippet(path, first, first, (lines[first - 1],)) if start > first else None
        return snippet, header, len(set().union(*(m[1] for m in matches))) if matches else 0

    # ------------------------------------------------------------------ zbieranie

    def gather(self, claims: Sequence[tuple[int, Sequence[str]]], *, budget: int = SNIPPET_BUDGET,
               context: Sequence[str] = ()) -> list[Snippet]:
        """Fragmenty dla twierdzeń ``(id, słowa)``; razem najwyżej ``budget`` znaków. Słowa tematu
        (``context``) to twierdzenie nr 0: jego bloki idą pierwsze, przycięte wokół słów twierdzeń."""
        groups: list[tuple[int, list[str]]] = []
        if context:
            groups.append((CONTEXT_ID, [w for w in map(_clean, list(context)[:MAX_CONTEXT_KEYWORDS]) if len(w) >= 3]))
        groups += [(claim_id, [w for w in map(_clean, list(words)[:MAX_KEYWORDS]) if len(w) >= 3])
                   for claim_id, words in claims]
        terms: dict[int, set[str]] = {}
        for claim_id, words in groups:
            if claim_id != CONTEXT_ID:
                terms[claim_id] = set().union(*(_terms(w) for w in words)) if words else set()
        all_terms = set().union(*terms.values()) if terms else set()
        cache: dict[str, list[str] | None] = {}
        candidates: list[_Candidate] = []
        for claim_id, words in groups:
            if not words:
                continue
            own = all_terms if claim_id == CONTEXT_ID else terms.get(claim_id, set())
            best: dict[tuple[str, int, int], _Candidate] = {}
            records = self._records(words)
            if claim_id == CONTEXT_ID:
                # temat rady: tylko jego własna definicja (dokładny symbol albo najlepszy wynik i inne
                # części tego samego bloku), nie dalsze podobne decyzje, które zjadałyby budżet
                top = next((str(r.get("symbol") or "") for _b, rank, r in records if rank == 0), None)
                records = [x for x in records if x[1] < 0 or str(x[2].get("symbol") or "") == top]
                if top:  # długie definicje są w bazie w kilku częściach (np. german_nation 3–150, 150–276)
                    records += [(SYMBOL_SCORE, -1, r) for r in self.index.symbol(top) or [] if is_game_file(r)]
            for base, rank, record in records:
                lines = self._lines(str(record["source_path"]), cache)
                if lines is None:
                    continue
                window = self._window(lines, record, own)
                if window is None:
                    continue
                snippet, header, in_block = window
                if rank > 0 and own and not in_block:
                    continue  # dalszy wynik wyszukiwania bez żadnego słowa twierdzenia: szum
                region = "\n".join(snippet.lines).lower()
                score = base + _root_weight(snippet.path) + sum(TERM_SCORE for t in own if t in region)
                key = (snippet.path, snippet.start, snippet.end)
                if key not in best or best[key].score < score:
                    best[key] = _Candidate(claim_id, score, snippet, header)
            candidates += best.values()
        return _select(candidates, budget)


def _best_cluster(matches: list[tuple[int, set[str]]], first: int, last: int, cap: int) -> tuple[int, int]:
    """Zakres linii w limicie ``cap`` z największą liczbą RÓŻNYCH słów twierdzenia (potem: trafień),
    od pierwszego do ostatniego trafienia w nim, z marginesem ``CONTEXT_LINES``."""
    best: tuple[int, int, int, int] | None = None  # (różne słowa, trafienia, początek, koniec)
    for i, (anchor, _hit) in enumerate(matches):
        start = max(first, anchor - CONTEXT_LINES)
        if start - first <= CONTEXT_LINES:
            start = first  # okno prawie od początku: weź też nagłówek definicji
        inside = [m for m in matches[i:] if m[0] - start < cap]
        distinct = len(set().union(*(m[1] for m in inside)))
        end = min(last, inside[-1][0] + CONTEXT_LINES, start + cap - 1)
        if best is None or (distinct, len(inside)) > best[:2]:
            best = (distinct, len(inside), start, end)
    assert best is not None
    return best[2], best[3]


def _select(candidates: list[_Candidate], budget: int) -> list[Snippet]:
    """Po kolei najlepsze okno każdego twierdzenia (najpierw temat), do budżetu i
    ``MAX_SNIPPETS_PER_CLAIM``; okno już pokazane w całości liczy się jako pokazane, częściowo nakładające
    się okna z tego samego bloku łączymy (w limicie linii bloku)."""
    chosen: list[Snippet] = []
    used = 0

    def take(candidate: _Candidate) -> bool:
        nonlocal used
        snippet = candidate.snippet
        if any(s.path == snippet.path and s.start <= snippet.start and snippet.end <= s.end for s in chosen):
            return True  # te linie sędzia już widzi
        header = candidate.header
        touching = [s for s in chosen if s.overlaps(snippet)]
        if touching:
            start = min([snippet.start, *(s.start for s in touching)])
            end = max([snippet.end, *(s.end for s in touching)])
            lines = _merged_lines(snippet, touching, start, end)
            if end - start + 1 <= _cap(snippet.path) and lines is not None:
                merged = Snippet(snippet.path, start, end, lines)
                freed = sum(_size(s) for s in touching)
                if used - freed + _size(merged) <= budget:
                    at = chosen.index(touching[0])
                    for s in touching:
                        chosen.remove(s)
                    chosen.insert(at, merged)
                    used += _size(merged) - freed
                    return True
            # za długie po złączeniu: tylko niepokazana część okna (np. sąsiednie części jednego bloku)
            rest = _uncovered(snippet, touching)
            if rest is None:
                return False
            snippet, header = rest, None
        size = _size(snippet)
        if header is not None and (any(s.overlaps(header) for s in chosen) or used + size + _size(header) > budget):
            header = None
        if used + size + (_size(header) if header else 0) > budget:
            return False
        if header is not None:
            chosen.append(header)
            used += _size(header)
        chosen.append(snippet)
        used += size
        return True

    per_claim: dict[int, list[_Candidate]] = {}
    for candidate in sorted(candidates, key=lambda c: (-c.score, c.snippet.path, c.snippet.start)):
        per_claim.setdefault(candidate.claim_id, []).append(candidate)
    queues = [list(v) for _k, v in sorted(per_claim.items())]
    taken = [0] * len(queues)
    while any(q and n < MAX_SNIPPETS_PER_CLAIM for q, n in zip(queues, taken)):
        for index, queue in enumerate(queues):
            while queue and taken[index] < MAX_SNIPPETS_PER_CLAIM:
                if take(queue.pop(0)):
                    taken[index] += 1
                    break
    return chosen


def _uncovered(snippet: Snippet, shown: list[Snippet]) -> Snippet | None:
    """Najdłuższy ciągły kawałek ``snippet``, którego nie ma w ``shown``."""
    covered = {n for s in shown for n in range(s.start, s.end + 1)}
    best: tuple[int, int] | None = None
    run_start: int | None = None
    for number in range(snippet.start, snippet.end + 2):
        if number <= snippet.end and number not in covered:
            run_start = number if run_start is None else run_start
            continue
        if run_start is not None and (best is None or number - run_start > best[1] - best[0] + 1):
            best = (run_start, number - 1)
        run_start = None
    if best is None:
        return None
    first, last = best
    return Snippet(snippet.path, first, last, snippet.lines[first - snippet.start:last - snippet.start + 1])


def _merged_lines(snippet: Snippet, others: list[Snippet], start: int, end: int) -> tuple[str, ...] | None:
    """Linie złączonego zakresu z fragmentów, które go razem pokrywają (bez dziur)."""
    known: dict[int, str] = {}
    for part in [*others, snippet]:
        for offset, line in enumerate(part.lines):
            known[part.start + offset] = line
    if any(n not in known for n in range(start, end + 1)):
        return None
    return tuple(known[n] for n in range(start, end + 1))


class CombinedSnippets:
    """Najpierw fragmenty z bazy RAG (``primary``), potem stare przeszukiwanie plików (``fallback``,
    ``GameFileSnippets``) w pozostałym budżecie, bez nakładających się fragmentów. Błąd bazy: sam zapas."""

    def __init__(self, primary: Any, fallback: Any) -> None:
        self.primary = primary
        self.fallback = fallback

    def gather(self, claims: Sequence[tuple[int, Sequence[str]]], *, budget: int = SNIPPET_BUDGET,
               context: Sequence[str] = ()) -> list[Snippet]:
        try:
            first = list(self.primary.gather(claims, budget=budget, context=context))
        except Exception:  # noqa: BLE001 - baza RAG nie może zatrzymać weryfikacji
            log.exception("Fragmenty z bazy RAG nie wyszły; szukam tylko w plikach gry")
            return self.fallback.gather(claims, budget=budget, context=context)
        used = sum(_size(s) for s in first)
        chosen = list(first)
        for snippet in self.fallback.gather(claims, budget=budget, context=context):
            touching = [s for s in chosen if s.overlaps(snippet)]
            if touching:  # bez powtórzeń: tylko linie, których baza nie pokazała
                rest = _uncovered(snippet, touching)
                if rest is None:
                    continue
                snippet = rest
            size = _size(snippet)
            if used + size > budget:
                continue
            chosen.append(snippet)
            used += size
        # jak w ``verify._select``: kod w kolejności wyboru, linie lokalizacji na końcu
        code = [s for s in chosen if not s.path.startswith(LOC_ROOT)]
        return code + sorted((s for s in chosen if s.path.startswith(LOC_ROOT)), key=lambda s: (s.path, s.start))
