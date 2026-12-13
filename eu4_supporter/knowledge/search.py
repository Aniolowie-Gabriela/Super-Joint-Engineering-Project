"""Wyszukiwanie w notatkach: czysty BM25 w Pythonie, bez zależności.

Tokenizacja dla polskiego i angielskiego: małe litery, zdjęte znaki diakrytyczne (ł -> l),
lekki stemming przez przycięcie końcówki. ``Retriever`` to interfejs, za który można później
podstawić wyszukiwanie po embeddingach bez zmiany ``KnowledgeBase``.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from typing import Protocol

STEM_LENGTH = 6
VOWELS = frozenset("aeiouy")
STOPWORDS = frozenset("""
a i o u w z ze na do od po za ze sie się to ten ta te tym tego jak co czy nie tak juz już by być byc jest sa są
oraz lub albo ale gdy jesli jeśli dla przy pod nad przez bez mam masz ma moze może jaki jaka jakie ktory który
the of and or to in on at for is are be with by an as it this that what which how do does
""".split())
_TOKEN = re.compile(r"[a-z0-9]+")
_FOLD_EXTRA = str.maketrans({"ł": "l", "Ł": "L", "đ": "d", "ø": "o", "ß": "ss"})


def fold(text: str) -> str:
    """Małe litery bez znaków diakrytycznych: 'Doradców Łódź' -> 'doradcow lodz'."""
    text = text.translate(_FOLD_EXTRA)
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def stem(token: str) -> str:
    """Lekki stemming przez prefiks: 'doradców' i 'doradcy' -> 'doradc', 'rywali' -> 'rywal'."""
    if len(token) <= 3 or token.isdigit():
        return token
    if len(token) > 4 and token.endswith("s") and not token.endswith("ss"):
        token = token[:-1]  # angielska liczba mnoga: advisors -> advisor
    token = token[:STEM_LENGTH]
    while len(token) > 3 and token[-1] in VOWELS:
        token = token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    return [stem(t) for t in _TOKEN.findall(fold(text)) if len(t) > 1 and t not in STOPWORDS]


class Retriever(Protocol):
    """Ranking dokumentów po zapytaniu. BM25 dziś, embeddingi kiedyś."""

    def index(self, docs: Iterable[tuple[str, str]]) -> None:
        """Buduje indeks od nowa z par (id, tekst)."""

    def scores(self, query: str) -> dict[str, float]:
        """Wynik dla każdego dokumentu, który ma cokolwiek wspólnego z zapytaniem (> 0)."""


class BM25Retriever:
    """Okapi BM25 (k1=1.5, b=0.75) z IDF w wersji nieujemnej."""

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._docs: dict[str, Counter[str]] = {}
        self._lengths: dict[str, int] = {}
        self._df: Counter[str] = Counter()
        self._avg = 0.0

    def index(self, docs: Iterable[tuple[str, str]]) -> None:
        self._docs = {doc_id: Counter(tokenize(text)) for doc_id, text in docs}
        self._lengths = {doc_id: sum(c.values()) for doc_id, c in self._docs.items()}
        self._df = Counter()
        for counts in self._docs.values():
            self._df.update(counts.keys())
        self._avg = (sum(self._lengths.values()) / len(self._docs)) if self._docs else 0.0

    def scores(self, query: str) -> dict[str, float]:
        terms = set(tokenize(query))
        total = len(self._docs)
        if not terms or not total:
            return {}
        result: dict[str, float] = {}
        for doc_id, counts in self._docs.items():
            norm = self.k1 * (1 - self.b + self.b * self._lengths[doc_id] / (self._avg or 1.0))
            score = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if not tf:
                    continue
                df = self._df[term]
                idf = math.log(1 + (total - df + 0.5) / (df + 0.5))
                score += idf * tf * (self.k1 + 1) / (tf + norm)
            if score > 0:
                result[doc_id] = score
        return result
