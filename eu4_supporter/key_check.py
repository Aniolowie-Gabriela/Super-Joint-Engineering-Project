"""Czy klucz naprawdę działa: darmowe pytanie o listę modeli. Klucza nigdy nie logujemy.

Środków na koncie to nie sprawdza: ich brak wychodzi dopiero przy płatnym pytaniu."""

from __future__ import annotations

import logging
from typing import Literal

import httpx2

log = logging.getLogger("eu4_supporter.key_check")

TIMEOUT_S = 8.0
KeyResult = Literal["ok", "rejected", "unknown"]


def _request(kind: str, key: str) -> tuple[str, dict[str, str]]:
    if kind == "anthropic":
        return "https://api.anthropic.com/v1/models?limit=1", {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if kind == "openai":
        return "https://api.openai.com/v1/models", {"Authorization": f"Bearer {key}"}
    return "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", {"x-goog-api-key": key}


def check_key(kind: str, key: str, transport: httpx2.BaseTransport | None = None) -> KeyResult:
    """``unknown``: brak sieci albo odpowiedź, która nie mówi nic o samym kluczu. Wtedy klucza nie odrzucamy."""
    url, headers = _request(kind, key)
    try:
        with httpx2.Client(timeout=TIMEOUT_S, transport=transport) as client:
            answer = client.get(url, headers=headers)
    except (httpx2.HTTPError, UnicodeError, ValueError) as exc:
        log.info("Nie można sprawdzić klucza %s: %s", kind, type(exc).__name__)
        return "unknown"
    log.info("Sprawdzenie klucza %s: HTTP %s", kind, answer.status_code)
    if answer.status_code == 200:
        return "ok"
    if kind == "anthropic":
        rejected = answer.status_code == 401
    elif kind == "openai":   # klucz z ograniczonymi prawami też dostaje 401, ale z innym powodem
        rejected = answer.status_code == 401 and "Missing scopes" not in answer.text
    else:
        rejected = "API_KEY_INVALID" in answer.text
    return "rejected" if rejected else "unknown"
