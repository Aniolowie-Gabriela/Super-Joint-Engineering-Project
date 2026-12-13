"""Dane aplikacji Reddita w Menedżerze poświadczeń Windows (keyring), jak klucz Claude.

Trzy pozycje w usłudze ``EU4 Supporter``: ``reddit_client_id``, ``reddit_client_secret`` i
``reddit_username`` (nazwa konta tylko do nagłówka User-Agent, którego wymaga Reddit). Gdy w
keyringu czegoś brak, bierzemy zmienne środowiskowe ``SUPPORTER_REDDIT_CLIENT_ID`` / ``_SECRET`` /
``_USERNAME``. Sekretu nigdy nie logujemy ani nie wypisujemy.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from eu4_supporter.credentials import SERVICE

log = logging.getLogger("eu4_supporter.reddit")

ACCOUNT_CLIENT_ID = "reddit_client_id"
ACCOUNT_SECRET = "reddit_client_secret"
ACCOUNT_USERNAME = "reddit_username"
ENV_CLIENT_ID = "SUPPORTER_REDDIT_CLIENT_ID"
ENV_SECRET = "SUPPORTER_REDDIT_CLIENT_SECRET"
ENV_USERNAME = "SUPPORTER_REDDIT_USERNAME"

_FIELDS = (
    ("client_id", ACCOUNT_CLIENT_ID, ENV_CLIENT_ID),
    ("client_secret", ACCOUNT_SECRET, ENV_SECRET),
    ("username", ACCOUNT_USERNAME, ENV_USERNAME),
)
_USERNAME = re.compile(r"[A-Za-z0-9_-]{3,20}")
_CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{10,40}")


@dataclass(frozen=True)
class RedditCredentials:
    client_id: str
    client_secret: str = field(repr=False)  # nigdy w logach ani w repr
    username: str


def clean_username(value: str) -> str:
    """'u/Gracz', '/u/Gracz' i 'Gracz' -> 'Gracz'."""
    value = value.strip()
    for prefix in ("/u/", "u/"):
        if value.lower().startswith(prefix):
            value = value[len(prefix):]
    return value


def valid_username(value: str) -> bool:
    return bool(_USERNAME.fullmatch(clean_username(value)))


def valid_client_id(value: str) -> bool:
    return bool(_CLIENT_ID.fullmatch(value.strip()))


def _keyring_get(account: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, account)
    except KeyringError:
        log.exception("Nie można odczytać %s z Menedżera poświadczeń", account)
        return None


def load_credentials() -> RedditCredentials | None:
    """Zapisane dane albo zmienne środowiskowe; ``None``, gdy czegoś brakuje."""
    values: dict[str, str] = {}
    for name, account, env in _FIELDS:
        value = (_keyring_get(account) or os.environ.get(env) or "").strip()
        if not value:
            return None
        values[name] = value
    values["username"] = clean_username(values["username"])
    # Nazwa i id idą do nagłówków (User-Agent, Basic auth): bez walidacji zmienna środowiskowa ze
    # spacją, polskim znakiem albo nową linią wysadziłaby zapytanie poza RedditError. Wartości nie logujemy.
    if not valid_username(values["username"]) or not valid_client_id(values["client_id"]):
        log.warning("Zapisane dane Reddita mają zły format; Reddit wyłączony do ponownego setup")
        return None
    return RedditCredentials(**values)


def save_credentials(client_id: str, client_secret: str, username: str) -> None:
    client_id, client_secret, username = client_id.strip(), client_secret.strip(), clean_username(username)
    if not valid_client_id(client_id):
        raise ValueError("zły identyfikator aplikacji")
    if not client_secret:
        raise ValueError("pusty sekret")
    if not valid_username(username):
        raise ValueError("zła nazwa konta")
    keyring.set_password(SERVICE, ACCOUNT_CLIENT_ID, client_id)
    keyring.set_password(SERVICE, ACCOUNT_SECRET, client_secret)
    keyring.set_password(SERVICE, ACCOUNT_USERNAME, username)


def delete_credentials() -> int:
    """Usuwa dane Reddita z Menedżera poświadczeń. Zwraca, ile pozycji usunięto."""
    removed = 0
    for _name, account, _env in _FIELDS:
        try:
            keyring.delete_password(SERVICE, account)
            removed += 1
        except PasswordDeleteError:
            pass
    return removed
