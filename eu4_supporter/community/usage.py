"""Liczniki płatnego wyszukiwania (``data_dir()/wiedza/uzycie_wyszukiwarki.json``).

Google liczy Gemini 3+ za każde wykonane zapytanie wyszukiwarki: 5000 darmowych w miesiącu
(wspólne dla projektu), potem ok. 14 USD za 1000, i najwyżej 1500 zapytań z wyszukiwaniem dziennie
na projekt. Liczymy ``len(webSearchQueries)``, ale co najmniej 1 za odpowiedź ze źródłami
(Google nie zawsze pokazuje wszystkie zapytania). To SZACUNEK: rachunek jest w konsoli Google.

Powyżej 1400 wyszukiwań dziennie odmawiamy (zapas przed twardym limitem 1500). Po 5000 w miesiącu
dalej pytamy (właściciel ma przedpłatę i zgodził się na nadwyżkę), ale dopisujemy jedną linijkę.

Sprawdzanie rad w plikach gry (``verify.py``) ma osobne pola ``verify_calls``, ``verify_tokens``,
``verify_usd``: to tani model bez wyszukiwarki, więc nie liczy się do wyszukiwań ani do limitu dziennego.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from eu4_supporter.community.base import CommunityError, ResearchResult, is_grounded
from eu4_supporter.config import replace_file

log = logging.getLogger("eu4_supporter.community.usage")

USAGE_FILE = "uzycie_wyszukiwarki.json"
DAILY_LIMIT = 1400
GOOGLE_DAILY_CAP = 1500
FREE_MONTHLY = 5000
OVERAGE_USD_PER_1000 = 14.0
KEEP_DAYS = 62
KEEP_MONTHS = 24
IO_TRIES = 5
"""Windows: plik chwilowo zajęty (antywirus, drugi proces Supportera) -> kilka prób co 50 ms."""

DAILY_REFUSAL = (f"Dziś wykonałem już {{count}} wyszukiwań Google (dzienny limit Google to {GOOGLE_DAILY_CAP}). "
                 "Nowe rady graczy dopiero jutro; korzystaj z notatek, wiki i forum.")
MONTHLY_NOTE = (f"Przekroczyłem darmowe {FREE_MONTHLY} wyszukiwań w miesiącu — kolejne kosztują ok. "
                f"{OVERAGE_USD_PER_1000:.0f} $/1000 (z twojej przedpłaty).")

_EMPTY = {"searches": 0, "calls": 0, "tokens": 0, "usd": 0.0, "verify_calls": 0, "verify_tokens": 0,
          "verify_usd": 0.0}


def searches_of(result: ResearchResult) -> int:
    """Wykonane zapytania wyszukiwarki w jednej odpowiedzi (co najmniej 1, gdy ma źródła), razem
    z opłaconymi wcześniej próbami innego dostawcy (``earlier_searches``).

    ``searches_exact`` (OpenAI): liczba wywołań ``web_search_call`` jest dokładna i to za nie OpenAI
    liczy opłatę (jedno wywołanie może mieć kilka zapytań w ``queries``; pomiar 2026-12-10: 3 zapytania
    w 1 wywołaniu), także 0, gdy model w wątku nie szukał, a cytuje wyniki poprzedniego wyszukiwania."""
    if result.usage.get("searches_exact"):
        counted = int(result.usage.get("searches") or 0)
    else:
        counted = max(len(result.queries), int(result.usage.get("searches") or 0))
        if is_grounded(result) or result.sources:
            counted = max(1, counted)
    return counted + int(result.usage.get("earlier_searches") or 0)


def tokens_of(result: ResearchResult) -> int:
    usage = result.usage
    total = int(usage.get("total_tokens") or 0)
    total = total or int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
    return total + int(usage.get("earlier_tokens") or 0)


def usd_of(result: ResearchResult) -> float:
    total = 0.0
    for key in ("estimated_usd", "earlier_usd"):
        value = result.usage.get(key)
        total += float(value) if isinstance(value, (int, float)) else 0.0
    return total


class SearchUsage:
    """Liczniki dzienne i miesięczne. Synchroniczne (mały plik JSON, zapis atomowy)."""

    def __init__(self, path: Path, *, today: Callable[[], date] = date.today) -> None:
        self.path = Path(path)
        self._today = today
        self._lock = _lock_for(self.path)  # wspólna dla wszystkich obiektów na tym samym pliku
        self._last: dict[str, Any] | None = None

    def _read(self) -> tuple[dict[str, Any], bool]:
        """(dane, czy wiarygodne). Plik chwilowo zajęty -> kilka prób, potem ostatni znany stan
        z flagą ``False``: wtedy ``record`` nie nadpisuje pliku (inaczej wyzerowałby liczniki)."""
        raw: Any = None
        for attempt in range(IO_TRIES):
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                break
            except FileNotFoundError:
                raw = {}
                break
            except ValueError:
                self._set_aside_broken()
                raw = {}
                break
            except OSError:
                if attempt + 1 == IO_TRIES:
                    log.warning("Plik liczników wyszukiwania jest zajęty; używam ostatniego znanego stanu")
                    last = self._last or {"days": {}, "months": {}}
                    return {"days": dict(last["days"]), "months": dict(last["months"])}, False
                time.sleep(0.05)
        if not isinstance(raw, dict):
            raw = {}
        days = raw.get("days") if isinstance(raw.get("days"), dict) else {}
        months = raw.get("months") if isinstance(raw.get("months"), dict) else {}
        self._last = {"days": dict(days), "months": dict(months)}
        return {"days": days, "months": months}, True

    def _set_aside_broken(self) -> None:
        """Uszkodzony JSON: odkładamy go obok (``.bad``) i liczymy od zera, bez cichej utraty."""
        log.warning("Uszkodzony plik liczników wyszukiwania; odkładam go jako .bad i zaczynam od zera")
        try:
            os.replace(self.path, self.path.with_name(self.path.name + ".bad"))
        except OSError:
            pass

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # własna nazwa tymczasowa: dwa procesy (aplikacja i ``harvest``) nie piszą do jednego .tmp
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
        for attempt in range(IO_TRIES):
            try:
                replace_file(tmp, self.path)
                return
            except PermissionError:
                if attempt + 1 == IO_TRIES:
                    tmp.unlink(missing_ok=True)
                    raise
                time.sleep(0.05)

    @staticmethod
    def _bucket(data: dict[str, Any], kind: str, key: str) -> dict[str, Any]:
        bucket = data[kind].get(key)
        return {**_EMPTY, **bucket} if isinstance(bucket, dict) else dict(_EMPTY)

    def snapshot(self) -> dict[str, Any]:
        """Stan dla interfejsu i raportów: dziś, ten miesiąc, limity."""
        with self._lock:
            data, _ = self._read()
        today = self._today()
        day = self._bucket(data, "days", today.isoformat())
        month = self._bucket(data, "months", today.strftime("%Y-%m"))
        return {
            "date": today.isoformat(),
            "searches_today": int(day["searches"]), "searches_month": int(month["searches"]),
            "calls_today": int(day["calls"]), "calls_month": int(month["calls"]),
            "tokens_today": int(day["tokens"]), "tokens_month": int(month["tokens"]),
            "usd_today": round(float(day["usd"]), 4), "usd_month": round(float(month["usd"]), 4),
            "daily_limit": DAILY_LIMIT, "google_daily_cap": GOOGLE_DAILY_CAP, "free_monthly": FREE_MONTHLY,
            "over_free": int(month["searches"]) >= FREE_MONTHLY,
            "verify_calls_today": int(day["verify_calls"]), "verify_calls_month": int(month["verify_calls"]),
            "verify_tokens_today": int(day["verify_tokens"]), "verify_tokens_month": int(month["verify_tokens"]),
            "verify_usd_today": round(float(day["verify_usd"]), 4),
            "verify_usd_month": round(float(month["verify_usd"]), 4),
        }

    def refusal(self) -> str | None:
        """Polska linijka odmowy, gdy dziś wyczerpaliśmy bezpieczny limit; inaczej ``None``."""
        count = self.snapshot()["searches_today"]
        return DAILY_REFUSAL.format(count=count) if count >= DAILY_LIMIT else None

    def monthly_note(self) -> str | None:
        return MONTHLY_NOTE if self.snapshot()["over_free"] else None

    def record(self, result: ResearchResult) -> int:
        """Dolicza jedno zapytanie do dostawcy; zwraca policzone wyszukiwania."""
        searches = searches_of(result)
        self._add(searches, tokens_of(result), usd_of(result))
        return searches

    def record_error(self, error: CommunityError) -> int:
        """Dolicza opłacone zużycie nieudanego zapytania (np. „BRAK” po wyszukiwaniach); zwraca wyszukiwania."""
        usage = error.usage
        searches = int(usage.get("searches") or 0)
        tokens = int(usage.get("total_tokens") or 0)
        usd = usage.get("estimated_usd")
        usd = float(usd) if isinstance(usd, (int, float)) else 0.0
        if searches or tokens or usd:
            self._add(searches, tokens, usd)
        return searches

    def record_verification(self, calls: int, tokens: int, usd: float) -> None:
        """Sprawdzenie notatki w plikach gry (osobne pola, bez wyszukiwań i bez limitu dziennego)."""
        if calls or tokens or usd:
            self._add(0, tokens, usd, verify=calls)

    def _add(self, searches: int, tokens: int, usd: float, *, verify: int | None = None) -> None:
        today = self._today()
        with self._lock:
            data, reliable = self._read()
            for kind, key in (("days", today.isoformat()), ("months", today.strftime("%Y-%m"))):
                bucket = self._bucket(data, kind, key)
                if verify is not None:
                    bucket["verify_calls"] += verify
                    bucket["verify_tokens"] += tokens
                    bucket["verify_usd"] = round(float(bucket["verify_usd"]) + usd, 6)
                else:
                    bucket["searches"] += searches
                    bucket["calls"] += 1
                    bucket["tokens"] += tokens
                    bucket["usd"] = round(float(bucket["usd"]) + usd, 6)
                data[kind][key] = bucket
            oldest_day = (today - timedelta(days=KEEP_DAYS)).isoformat()
            data["days"] = {k: v for k, v in data["days"].items() if k >= oldest_day}
            data["months"] = dict(sorted(data["months"].items())[-KEEP_MONTHS:])
            self._last = {"days": dict(data["days"]), "months": dict(data["months"])}
            if not reliable:
                log.warning("Nie zapisuję liczników wyszukiwania: pliku nie dało się odczytać")
                return
            try:
                self._write(data)
            except OSError:
                log.exception("Nie można zapisać liczników wyszukiwania")


_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    """Jedna blokada na plik w procesie (agent i ``community_usage()`` z wątku UI to różne obiekty)."""
    key = os.path.normcase(os.path.abspath(path))
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())
