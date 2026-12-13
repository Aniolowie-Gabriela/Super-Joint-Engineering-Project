"""Wątki badań w jednej sesji: id badania (``r-3f9a``) -> co trzeba do dopytania.

Agent może dopytać badacza jak w trybie AI Google'a: każde badanie dostaje krótkie id, a
``community_research`` z ``follow_up_of`` kontynuuje ten wątek. Stan jest tylko w pamięci
procesu i jednej rozmowy: „Nowa rozmowa” (``clear``) i restart je kasują, a stare id są wtedy
nieznane. Na jedno pytanie wyjściowe przypadają najwyżej ``MAX_FOLLOW_UPS`` dopytania; licznik
jest wspólny dla wszystkich wątków tego samego pytania (``limit_key``), więc ponowne zadanie
tego samego pytania (z pamięci, za darmo) nie daje nowych dopytań.
"""

from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from eu4_supporter.community.base import Source

MAX_FOLLOW_UPS = 3
MAX_THREADS = 200
THREAD_TTL = 12 * 3600.0
"""Sekundy, po których id badania wygasa (dłużej i tak nie trwa jedna sesja gry)."""
MAX_ANSWER_KEPT = 2000

LIMIT_MESSAGE = f"Limit dopytań w tym wątku ({MAX_FOLLOW_UPS}) — zadaj nowe pytanie."
UNKNOWN_MESSAGE = "Nie znam badania {id} (nieznane albo wygasłe) — zadaj nowe pytanie bez follow_up_of."


@dataclass(frozen=True)
class ThreadNode:
    """Jedno badanie w wątku (korzeń albo dopytanie)."""

    research_id: str
    root_id: str
    parent_id: str | None
    root_question: str
    question: str
    country_tag: str | None
    provider: str
    """Dostawca, który odpowiedział (``""``: odpowiedź z notatek, bez dostawcy)."""
    response_id: str | None
    """OpenAI: id zapisanej odpowiedzi do ``previous_response_id``."""
    answer: str
    sources: tuple[Source, ...]
    created: float
    path: tuple[str, ...] = ()
    """Dopytania od korzenia do tego badania (korzeń: puste). Klucz pamięci dopytania: samo ostatnie
    dopytanie („A co z tym?”) znaczy co innego w każdym wątku."""
    limit_key: str = ""
    """Klucz licznika dopytań (wspólny dla wątków tego samego pytania wyjściowego)."""

    @property
    def is_root(self) -> bool:
        return self.parent_id is None


def new_research_id(taken: Callable[[str], bool]) -> str:
    for _ in range(100):
        candidate = f"r-{secrets.token_hex(2)}"
        if not taken(candidate):
            return candidate
    return f"r-{secrets.token_hex(4)}"


class ThreadRegistry:
    """Wątki badań w pamięci (najwyżej ``MAX_THREADS`` węzłów, każdy ważny ``THREAD_TTL`` s)."""

    def __init__(self, *, max_threads: int = MAX_THREADS, ttl: float = THREAD_TTL,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._nodes: OrderedDict[str, ThreadNode] = OrderedDict()
        self._used: dict[str, int] = {}
        self._max = max(1, max_threads)
        self._ttl = ttl
        self._clock = clock
        self._lock = threading.Lock()

    def add(self, *, parent: ThreadNode | None, question: str, country_tag: str | None, provider: str,
            response_id: str | None, answer: str, sources: Sequence[Source] = (),
            limit_key: str | None = None) -> ThreadNode:
        """``limit_key`` tylko dla korzenia (domyślnie jego id); dopytanie dziedziczy klucz rodzica."""
        with self._lock:
            research_id = new_research_id(lambda rid: rid in self._nodes)
            node = ThreadNode(
                research_id=research_id,
                root_id=parent.root_id if parent else research_id,
                parent_id=parent.research_id if parent else None,
                root_question=parent.root_question if parent else question,
                question=question, country_tag=country_tag, provider=provider, response_id=response_id,
                answer=answer.strip()[:MAX_ANSWER_KEPT], sources=tuple(sources), created=self._clock(),
                path=(*parent.path, question) if parent else (),
                limit_key=parent.limit_key if parent else (limit_key or research_id),
            )
            self._nodes[research_id] = node
            while len(self._nodes) > self._max:
                self._nodes.popitem(last=False)
            # liczniki dopytań żyją dłużej niż węzły (dziecko może przeżyć korzeń), ale też z limitem
            while len(self._used) > 4 * self._max:
                self._used.pop(next(iter(self._used)))
            return node

    def get(self, research_id: str) -> ThreadNode | None:
        key = research_id.strip().strip("[]").lower()
        if key.startswith("badanie "):
            key = key[len("badanie "):].strip()
        with self._lock:
            node = self._nodes.get(key)
            if node is None:
                return None
            if self._clock() - node.created > self._ttl:
                del self._nodes[key]
                return None
            self._nodes.move_to_end(key)  # LRU: używany wątek nie wypada pierwszy
            return node

    def chain(self, node: ThreadNode) -> list[ThreadNode]:
        """Od korzenia do ``node`` (bez węzłów, które już wypadły z pamięci)."""
        out = [node]
        with self._lock:
            parent_id = node.parent_id
            while parent_id is not None and (parent := self._nodes.get(parent_id)) is not None:
                out.append(parent)
                parent_id = parent.parent_id
        return out[::-1]

    def used(self, limit_key: str) -> int:
        with self._lock:
            return self._used.get(limit_key, 0)

    def try_reserve(self, limit_key: str) -> bool:
        """Zajmuje jedno dopytanie pytania wyjściowego (``ThreadNode.limit_key``); ``False``, gdy
        limit już wyczerpany."""
        with self._lock:
            count = self._used.get(limit_key, 0)
            if count >= MAX_FOLLOW_UPS:
                return False
            self._used[limit_key] = count + 1
            return True

    def release(self, limit_key: str) -> None:
        """Oddaje dopytanie, które się nie udało (błąd dostawcy nie zjada limitu)."""
        with self._lock:
            if self._used.get(limit_key, 0) > 0:
                self._used[limit_key] -= 1

    def clear(self) -> None:
        """Nowa rozmowa: stare id badań i liczniki dopytań przestają obowiązywać."""
        with self._lock:
            self._nodes.clear()
            self._used.clear()


def thread_context(chain: Sequence[ThreadNode]) -> str:
    """Poprzednia rozmowa jako tekst (dla dostawcy bez wątku po swojej stronie). Pierwsza linia to
    pytanie wyjściowe: ``prompt.cap_context`` zostawia ją przy przycinaniu."""
    if not chain:
        return ""
    lines = [f"Original question: {chain[0].root_question}"]
    for node in chain:
        if not node.is_root:
            lines.append(f"Follow-up question: {node.question}")
        lines.append(f"Answer: {node.answer}")
    return "\n".join(lines)
