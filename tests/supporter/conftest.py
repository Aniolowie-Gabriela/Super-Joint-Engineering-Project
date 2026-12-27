"""Wspólne zabezpieczenia testów."""

from __future__ import annotations

import sys

import pytest
from keyring.errors import PasswordDeleteError

from eu4_supporter.community import credentials as community_credentials
from eu4_supporter.reddit import credentials as reddit_credentials


class FakeKeyring:
    """Keyring w pamięci: testy nigdy nie czytają ani nie zapisują Menedżera poświadczeń Windows."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.store.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.store[(service, account)] = value

    def delete_password(self, service: str, account: str) -> None:
        if self.store.pop((service, account), None) is None:
            raise PasswordDeleteError("brak")


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch) -> FakeKeyring:
    """Dane Reddita i klucze Gemini/OpenAI zawsze z atrapy keyringa i bez zmiennych środowiskowych gracza."""
    fake = FakeKeyring()
    monkeypatch.setattr(reddit_credentials, "keyring", fake)
    monkeypatch.setattr(community_credentials, "keyring", fake)
    for env in (reddit_credentials.ENV_CLIENT_ID, reddit_credentials.ENV_SECRET, reddit_credentials.ENV_USERNAME,
                *community_credentials.ENV.values(), "SUPPORTER_COMMUNITY_PROVIDERS"):
        monkeypatch.delenv(env, raising=False)
    return fake


@pytest.fixture(autouse=True)
def isolated_data_dir(monkeypatch, tmp_path) -> None:
    """Żaden test nie pisze do prawdziwego folderu danych gracza (%LOCALAPPDATA%) (liczniki, notatki, dziennik).
    Test, który sam ustawia SUPPORTER_DATA_DIR, nadpisuje tę wartość."""
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path / "supporter-data"))


@pytest.fixture(autouse=True)
def _empty_clipboard():
    """Karta klucza sama bierze klucz ze schowka, więc jeden test nie może go zostawić następnemu."""
    yield
    widgets = sys.modules.get("PySide6.QtWidgets")
    if widgets is not None and widgets.QApplication.instance() is not None:
        widgets.QApplication.clipboard().clear()
