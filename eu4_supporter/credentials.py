"""Klucz Anthropic w Menedżerze poświadczeń Windows (keyring)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import keyring
from keyring.errors import KeyringError

SERVICE = "EU4 Supporter"
ACCOUNT = "anthropic"

log = logging.getLogger("eu4_supporter.credentials")


def load_api_key() -> str | None:
    """Zapisany klucz albo ANTHROPIC_API_KEY ze środowiska."""
    try:
        key = keyring.get_password(SERVICE, ACCOUNT)
    except KeyringError:
        log.exception("Nie można odczytać klucza z Menedżera poświadczeń")
        key = None
    return key or os.environ.get("ANTHROPIC_API_KEY") or None


def has_cli_login() -> bool:
    """Czy jest profil z `ant auth login` (SDK użyje go sam, bez klucza)."""
    if os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_PROFILE"):
        return True
    config = Path(os.environ.get("ANTHROPIC_CONFIG_DIR") or Path.home() / ".config" / "anthropic")
    return config.is_dir() and any(config.iterdir())


def save_api_key(key: str) -> None:
    key = key.strip()
    if not key:
        raise ValueError("pusty klucz")
    keyring.set_password(SERVICE, ACCOUNT, key)


def looks_like_api_key(key: str) -> bool:
    """Wstępne sprawdzenie, żeby nie zapisać przypadkowo wklejonego tekstu."""
    key = key.strip()
    return key.startswith("sk-ant-") and len(key) > 40 and " " not in key
