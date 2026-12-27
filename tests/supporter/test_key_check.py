"""Sprawdzanie kluczy: co znaczy odpowiedź dostawcy (bez sieci)."""

from __future__ import annotations

import logging
import os
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import httpx2
import pytest
from PySide6.QtWidgets import QApplication

from eu4_supporter.key_check import check_key
from eu4_supporter.ui.key_checker import KeyChecker

KEY = "sekret-1234567890"


@pytest.mark.parametrize("kind, status, body, result", [
    ("anthropic", 200, "{}", "ok"), ("anthropic", 401, "authentication_error", "rejected"),
    ("anthropic", 529, "overloaded", "unknown"), ("openai", 200, "{}", "ok"),
    ("openai", 401, "invalid_api_key", "rejected"), ("openai", 401, "Missing scopes: api.model.read", "unknown"),
    ("openai", 403, "Missing scopes", "unknown"), ("gemini", 200, "{}", "ok"),
    ("gemini", 400, "API_KEY_INVALID", "rejected"), ("gemini", 403, "PERMISSION_DENIED", "unknown"),
])
def test_only_a_clear_no_rejects_the_key(caplog, kind, status, body, result):
    seen = []

    def answer(request):
        seen.append(request)
        return httpx2.Response(status, text=body)

    caplog.set_level(logging.DEBUG)
    assert check_key(kind, KEY, httpx2.MockTransport(answer)) == result
    assert KEY not in str(seen[0].url) and any(KEY in value for value in seen[0].headers.values())
    assert KEY not in caplog.text


def test_no_internet_is_not_a_bad_key():
    def fail(request):
        raise httpx2.ConnectError("brak sieci")

    assert check_key("openai", KEY, httpx2.MockTransport(fail)) == "unknown"
    assert check_key("anthropic", "klucz-z-ł", httpx2.MockTransport(fail)) == "unknown"


def test_only_the_last_pasted_key_of_a_service_counts():
    app = QApplication.instance() or QApplication([])

    def check(kind, key):
        time.sleep(0.2 if key == "pierwszy" else 0)
        return "ok"

    checker, got = KeyChecker(check), []
    checker.run("openai", "pierwszy", lambda result: got.append("pierwszy"))
    checker.run("anthropic", "klucz Claude", lambda result: got.append("claude"))
    checker.run("openai", "drugi", lambda result: got.append("drugi"))
    end = time.monotonic() + 0.6
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert sorted(got) == ["claude", "drugi"]
