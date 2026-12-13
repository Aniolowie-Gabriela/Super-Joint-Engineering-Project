"""Klient oficjalnego Reddit Data API (tylko odczyt r/eu4).

- Token aplikacji (``grant_type=client_credentials``, aplikacja typu „script”) z
  ``https://www.reddit.com/api/v1/access_token``; trzymany do wygaśnięcia (minus minuta),
  odnawiany raz po odpowiedzi 401.
- Zapytania do ``https://oauth.reddit.com`` z ``Authorization: bearer`` i User-Agentem w formacie
  wymaganym przez Reddit: ``<platforma>:<aplikacja>:<wersja> (by /u/<konto>)``.
- Limity: nagłówki ``X-Ratelimit-Remaining`` / ``X-Ratelimit-Reset``. Gdy limit się skończył,
  czekamy najwyżej ``MAX_WAIT`` sekund; dłużej gracz nie czeka: od razu krótki błąd po polsku.

Parametry ``/search`` i ``/comments`` pochodzą z dokumentacji reddit.com/dev/api, której nie dało
się sprawdzić na żywo; parsowanie jest więc tolerancyjne (brak pola = wartość domyślna).
"""

from __future__ import annotations

import asyncio
import logging
import math
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any

import httpx2 as httpx

from eu4_supporter.reddit.credentials import RedditCredentials
from eu4_supporter.reddit.models import (
    COMMENT_CHARS, EXCERPT_CHARS, Post, Thread, parse_comments, parse_listing, parse_post, parse_post_id,
    to_timestamp,
)

log = logging.getLogger("eu4_supporter.reddit")

APP_ID = "eu4-supporter"
APP_VERSION = "0.1.0"
"""Podbijaj przy każdej zmianie klienta: Reddit może blokować stare, wadliwe wersje po User-Agencie."""

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_URL = "https://oauth.reddit.com"
TIMEOUT = 10.0
MAX_WAIT = 5.0
"""Najdłuższe czekanie na limit Reddita, zanim zwrócimy błąd (gracz nie może czekać)."""
TOKEN_MARGIN = 60.0
DEFAULT_TOKEN_LIFETIME = 3600.0
DEFAULT_RESET = 60.0

SORTS = ("relevance", "top", "new", "comments", "hot")
TIMES = ("all", "year", "month", "week", "day", "hour")
MAX_LIMIT = 100
QUERY_CHARS = 512

SETUP_HINT = "python -m eu4_supporter.reddit setup"
MESSAGES = {
    "no_credentials": f"Reddit nie jest skonfigurowany. Gracz może to zrobić poleceniem: {SETUP_HINT}",
    "bad_credentials": f"Reddit odrzucił dane aplikacji (401). Wpisz je ponownie: {SETUP_HINT}",
    "forbidden": "Reddit odmówił dostępu (403). Aplikacja chyba nie ma zgody Reddita na API.",
    "not_found": "Nie ma takiego wątku na Reddicie.",
    "removed": "Ten wątek usunięto z Reddita.",
    "network": "Brak połączenia z Redditem. Spróbuj za chwilę.",
    "server": "Reddit ma chwilowe kłopoty. Spróbuj za chwilę.",
    "bad_response": "Reddit zwrócił nieczytelną odpowiedź.",
    "bad_input": "Podaj id posta (np. 1abc2d) albo adres wątku z Reddita.",
}


class RedditError(Exception):
    """Błąd Reddita; ``message_pl`` to jedna krótka linijka po polsku."""

    def __init__(self, code: str, message_pl: str | None = None, detail: str = "") -> None:
        self.code = code
        self.message_pl = message_pl or MESSAGES.get(code, MESSAGES["server"])
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def rate_limited(seconds: float) -> RedditError:
    return RedditError("rate_limited", f"Reddit chwilowo ogranicza zapytania. Spróbuj za {max(1, math.ceil(seconds))} s.")


def platform_name() -> str:
    return "windows" if sys.platform.startswith("win") else sys.platform


def user_agent(username: str) -> str:
    """Format z Reddit Data API Wiki, np. ``windows:eu4-supporter:v0.1.0 (by /u/Gracz)``."""
    return f"{platform_name()}:{APP_ID}:v{APP_VERSION} (by /u/{username})"


def _header_float(response: httpx.Response, name: str) -> float | None:
    raw = response.headers.get(name)
    try:
        value = float(raw) if raw is not None else None
    except ValueError:
        return None
    # "inf"/"nan" w nagłówku: math.ceil w rate_limited rzucał OverflowError/ValueError zamiast RedditError
    return value if value is not None and math.isfinite(value) else None


class RedditClient:
    """Asynchroniczny klient tylko do odczytu. Bezpieczny dla kilku zadań naraz w jednej pętli."""

    def __init__(
        self,
        credentials: RedditCredentials | None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        timeout: float = TIMEOUT,
        max_wait: float = MAX_WAIT,
    ) -> None:
        self.credentials = credentials
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False)
        self._clock = clock
        self._sleep = sleep
        self._max_wait = max_wait
        self._token: str | None = None
        self._token_until = 0.0
        self._token_lock = asyncio.Lock()
        self._remaining: float | None = None
        self._reset_at = 0.0
        self.requests = 0  # liczba zapytań do API (bez tokenu), do podsumowań

    @property
    def configured(self) -> bool:
        return self.credentials is not None

    def user_agent(self) -> str:
        if self.credentials is None:
            raise RedditError("no_credentials")
        return user_agent(self.credentials.username)

    async def aclose(self) -> None:
        await self._http.aclose()

    # ------------------------------------------------------------------ token

    async def _access_token(self) -> str:
        async with self._token_lock:
            if self._token and self._clock() < self._token_until:
                return self._token
            creds = self.credentials
            if creds is None:
                raise RedditError("no_credentials")
            try:
                response = await self._http.post(
                    TOKEN_URL,
                    data={"grant_type": "client_credentials", "scope": "read"},
                    auth=(creds.client_id, creds.client_secret),
                    headers={"User-Agent": user_agent(creds.username)},
                )
            except httpx.HTTPError as exc:
                raise RedditError("network", detail=type(exc).__name__) from exc
            if response.status_code in (400, 401):
                raise RedditError("bad_credentials", detail=f"token HTTP {response.status_code}")
            self._check_status(response, "token")
            payload = self._json(response)
            token = payload.get("access_token") if isinstance(payload, dict) else None
            if not token:
                error = payload.get("error") if isinstance(payload, dict) else None
                raise RedditError("bad_credentials" if error else "bad_response", detail=f"token: {error}")
            try:
                lifetime = float(payload.get("expires_in") or DEFAULT_TOKEN_LIFETIME)
            except (TypeError, ValueError):
                lifetime = DEFAULT_TOKEN_LIFETIME
            self._token = str(token)
            self._token_until = self._clock() + max(0.0, lifetime - TOKEN_MARGIN)
            return self._token

    def forget_token(self) -> None:
        self._token = None
        self._token_until = 0.0

    # ------------------------------------------------------------------ limity

    async def _respect_limits(self) -> None:
        if self._remaining is None or self._remaining >= 1:
            return
        wait = self._reset_at - self._clock()
        if wait <= 0:
            self._remaining = None
            return
        if wait > self._max_wait:
            raise rate_limited(wait)
        await self._sleep(wait)
        self._remaining = None

    def _note_limits(self, response: httpx.Response) -> None:
        remaining = _header_float(response, "x-ratelimit-remaining")
        reset = _header_float(response, "x-ratelimit-reset")
        if remaining is not None:
            self._remaining = remaining
        if reset is not None:
            self._reset_at = self._clock() + reset

    def _retry_after(self, response: httpx.Response) -> float:
        for name in ("retry-after", "x-ratelimit-reset"):
            value = _header_float(response, name)
            if value is not None:
                return max(0.0, value)
        return DEFAULT_RESET

    # ------------------------------------------------------------------ zapytania

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            raise RedditError("bad_response", detail="nie JSON") from exc

    @staticmethod
    def _check_status(response: httpx.Response, what: str) -> None:
        status = response.status_code
        if status < 400:
            return
        if status == 401:
            raise RedditError("bad_credentials", detail=f"{what} HTTP 401")
        if status == 403:
            raise RedditError("forbidden", detail=f"{what} HTTP 403")
        if status == 404:
            raise RedditError("not_found", detail=f"{what} HTTP 404")
        if status == 429:
            raise rate_limited(DEFAULT_RESET)
        raise RedditError("server", detail=f"{what} HTTP {status}")

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET na oauth.reddit.com z tokenem; raz ponawia po 401 (nowy token) i po krótkim 429."""
        refreshed = waited = False
        while True:
            await self._respect_limits()
            token = await self._access_token()
            try:
                response = await self._http.get(
                    API_URL + path,
                    params={**(params or {}), "raw_json": 1},
                    headers={"User-Agent": self.user_agent(), "Authorization": f"bearer {token}"},
                )
            except httpx.HTTPError as exc:
                raise RedditError("network", detail=type(exc).__name__) from exc
            self.requests += 1
            self._note_limits(response)
            if response.status_code == 401 and not refreshed:
                refreshed = True
                self.forget_token()
                continue
            if response.status_code == 429:
                wait = self._retry_after(response)
                self._remaining, self._reset_at = 0.0, self._clock() + wait
                if waited or wait > self._max_wait:
                    raise rate_limited(wait)
                waited = True
                continue  # _respect_limits poczeka krótko
            self._check_status(response, path)
            return self._json(response)

    # ------------------------------------------------------------------ r/eu4

    async def search(
        self,
        query: str,
        subreddit: str = "eu4",
        sort: str = "relevance",
        time: str = "all",
        limit: int = 8,
        after_date: date | datetime | float | None = None,
        *,
        excerpt: int = EXCERPT_CHARS,
    ) -> list[Post]:
        """Posty z subreddita. ``after_date`` odrzuca starsze (filtr po stronie klienta,
        bo API nie ma zakresu dat), więc wtedy prosimy o więcej wyników."""
        query = " ".join(str(query).split())[:QUERY_CHARS]
        if not query:
            raise RedditError("bad_input", "Puste zapytanie.")
        limit = max(1, min(MAX_LIMIT, int(limit)))
        fetch = min(MAX_LIMIT, max(limit * 3, 25)) if after_date is not None else limit
        payload = await self.get(f"/r/{subreddit}/search", {
            "q": query, "restrict_sr": 1, "sort": sort if sort in SORTS else "relevance",
            "t": time if time in TIMES else "all", "limit": fetch, "type": "link",
        })
        try:
            items = parse_listing(payload)
        except ValueError as exc:
            raise RedditError("bad_response", detail=str(exc)) from exc
        since = to_timestamp(after_date) if after_date is not None else None
        posts = []
        for item in items:
            post = parse_post(item, excerpt=excerpt)
            if post is None or (since is not None and post.created_utc < since):
                continue
            posts.append(post)
        return posts[:limit]

    async def thread(
        self, post_id: str, top_comments: int = 6, *, comment_chars: int = COMMENT_CHARS,
        excerpt: int = EXCERPT_CHARS,
    ) -> Thread:
        """Post i jego najlepsze komentarze pierwszego poziomu (po wyniku)."""
        pid = parse_post_id(post_id)
        if pid is None:
            raise RedditError("bad_input")
        top_comments = max(0, min(20, int(top_comments)))
        payload = await self.get(f"/comments/{pid}", {
            "sort": "top", "limit": max(20, top_comments * 4), "depth": 1,
        })
        if not isinstance(payload, list) or len(payload) < 2:
            raise RedditError("bad_response", detail="komentarze: oczekiwano dwóch list")
        try:
            post_items = parse_listing(payload[0])
            comment_items = parse_listing(payload[1])
        except ValueError as exc:
            raise RedditError("bad_response", detail=str(exc)) from exc
        if not post_items:
            raise RedditError("not_found")
        post = parse_post(post_items[0], excerpt=excerpt)
        if post is None:
            raise RedditError("removed")
        return Thread(post, parse_comments(comment_items, top=top_comments, chars=comment_chars))
