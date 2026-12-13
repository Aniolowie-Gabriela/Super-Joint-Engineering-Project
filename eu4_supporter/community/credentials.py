"""Klucze Gemini i OpenAI w Menedżerze poświadczeń Windows (keyring), jak klucz Claude.

Usługa ``EU4 Supporter``, konta ``gemini`` i ``openai``. Gdy w keyringu nic nie ma, bierzemy
zmienne ``SUPPORTER_GEMINI_API_KEY`` / ``SUPPORTER_OPENAI_API_KEY``. Kluczy nigdy nie logujemy
ani nie wypisujemy. Konta ``anthropic`` ten moduł nie dotyka.
"""

from __future__ import annotations

import logging
import os

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from eu4_supporter.credentials import SERVICE

log = logging.getLogger("eu4_supporter.community")

PROVIDERS = ("gemini", "openai")
ACCOUNTS = {"gemini": "gemini", "openai": "openai"}
ENV = {"gemini": "SUPPORTER_GEMINI_API_KEY", "openai": "SUPPORTER_OPENAI_API_KEY"}
LABELS = {"gemini": "Gemini", "openai": "OpenAI"}


def _account(provider: str) -> str:
    try:
        return ACCOUNTS[provider]
    except KeyError:
        raise ValueError(f"nieznany dostawca: {provider!r}") from None


def load_key(provider: str) -> str | None:
    """Zapisany klucz albo zmienna środowiskowa; ``None``, gdy brak."""
    account = _account(provider)
    try:
        key = keyring.get_password(SERVICE, account)
    except KeyringError:
        log.warning("Nie można odczytać klucza %s z Menedżera poświadczeń", provider)
        key = None
    key = (key or os.environ.get(ENV[provider]) or "").strip()
    return key or None


def looks_like_key(provider: str, key: str) -> bool:
    """Wstępne sprawdzenie, żeby nie zapisać przypadkowo wklejonego tekstu albo klucza Claude."""
    key = key.strip()
    if not 20 <= len(key) <= 300 or any(c.isspace() for c in key) or not key.isascii():
        return False
    if key.startswith("sk-ant-"):
        return False  # klucz Claude, nie tego dostawcy
    if provider == "openai":
        return key.startswith("sk-")
    return not key.startswith("sk-")


def save_key(provider: str, key: str) -> None:
    key = key.strip()
    if not key:
        raise ValueError("pusty klucz")
    keyring.set_password(SERVICE, _account(provider), key)


def delete_key(provider: str) -> bool:
    try:
        keyring.delete_password(SERVICE, _account(provider))
    except PasswordDeleteError:
        return False
    return True
