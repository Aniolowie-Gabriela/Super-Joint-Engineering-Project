"""Czyszczenie i rozpoznawanie wklejonych kluczy (docs/ux-spec.md, stan 1 i 14).

Lekcja z terminala: klucz dwa razy rozpadł się na linijki. Dlatego każde wejście przechodzi
przez ``clean_key``, które usuwa WSZYSTKIE białe i niewidoczne znaki. Funkcje niczego nie logują
i nie zapamiętują klucza.
"""

from __future__ import annotations

import re
from typing import Literal

from eu4_supporter import credentials
from eu4_supporter.community import credentials as community_credentials

_INVISIBLE = re.compile(r"[\s​-‏ -  -⁤﻿ ­]+")
_NAME = re.compile(r"^(?:export|set)?[A-Za-z_]*API_?KEY[=:]", re.IGNORECASE)   # „OPENAI_API_KEY=sk-…” z pliku .env
_EDGE_QUOTES = "\"'`“”„‘’«»"

KeyKind = Literal["anthropic", "anthropic_truncated", "openai", "gemini", "unknown", "empty"]


def clean_key(text: str | None) -> str:
    """Usuwa białe znaki (także w środku: złamane linijki), znaki niewidoczne i cudzysłowy na brzegach."""
    if not text:
        return ""
    key = _NAME.sub("", _INVISIBLE.sub("", text))
    while key and key[0] in _EDGE_QUOTES:
        key = key[1:]
    while key and key[-1] in _EDGE_QUOTES:
        key = key[:-1]
    return key


def classify_key(key: str) -> KeyKind:
    """Czyj to klucz. ``key`` musi być już po ``clean_key``."""
    if not key:
        return "empty"
    if key.startswith("sk-ant-"):
        return "anthropic" if credentials.looks_like_api_key(key) else "anthropic_truncated"
    if key.startswith("sk-"):
        return "openai" if community_credentials.looks_like_key("openai", key) else "unknown"
    if len(key) >= 30 and "sk-" not in key and "=" not in key and community_credentials.looks_like_key("gemini", key):
        return "gemini"
    return "unknown"


_KEY_IN_TEXT = re.compile(r"sk-[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{30,}")
_KEY_PREFIXES = ("sk-", "AIza")

QuestionKey = Literal["none", "key", "contains"]


def key_in_question(text: str) -> tuple[QuestionKey, str]:
    """Czy w polu pytania jest klucz. Klucza nie wysyłamy do modelu i nie pokazujemy w rozmowie.

    ``("key", klucz)``: całe pole to sam klucz (także złamany na linijki) → UI go zapisuje.
    ``("contains", "")``: klucz w środku zdania → UI nie wysyła pytania. ``("none", "")``: zwykłe pytanie.
    Sam ``classify_key`` tu nie wystarcza: po usunięciu spacji każde dłuższe pytanie ASCII wygląda
    na klucz Gemini."""
    if not text or not text.strip():
        return "none", ""
    key = clean_key(text)
    single_token_lines = all(len(line.split()) <= 1 for line in text.splitlines())
    if single_token_lines and key.startswith(_KEY_PREFIXES) and classify_key(key) != "unknown":
        return "key", key
    if _KEY_IN_TEXT.search(text):
        return "contains", ""
    return "none", ""
