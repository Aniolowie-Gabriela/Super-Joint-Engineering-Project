"""Wspólne typy badacza społeczności: wynik, źródło, błąd i protokół dostawcy.

Dostawca (Gemini z wyszukiwarką Google, OpenAI z web_search) dostaje pytanie gracza, sam szuka
w sieci i oddaje krótkie podsumowanie po polsku ze źródłami. Tu są też pomocnicze funkcje do
źródeł (normalizacja adresu, usuwanie duplikatów, kolejność: r/eu4, wiki, forum, reszta).
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

ErrorKind = Literal["no_key", "bad_key", "quota", "rate_limit", "network", "empty", "api"]

REDDIT_HOSTS = ("reddit.com",)
WIKI_HOST = "eu4.paradoxwikis.com"
FORUM_HOST = "forum.paradoxplaza.com"
PREFERRED_DOMAINS = ("reddit.com", WIKI_HOST, FORUM_HOST)
"""Domeny, z których chcemy rady (filtr OpenAI, kolejność źródeł)."""

ATTEMPT_DEADLINE: ContextVar[float | None] = ContextVar("community_attempt_deadline", default=None)
"""``time.monotonic()``, po którym badacz przerwie bieżącego dostawcę. Dostawca skraca wtedy
dodatkową pracę (np. rozwijanie linków Google), żeby nie wyrzucić już opłaconej odpowiedzi."""

STRICT_SEARCH: ContextVar[bool] = ContextVar("community_strict_search", default=False)
"""True: ponowne pytanie po odpowiedzi bez wyszukiwania. Polecenie dla modelu każe wtedy
koniecznie szukać w sieci (Gemini nie ma parametru, który wymusza wyszukiwarkę)."""

_TRACKING = re.compile(r"^(utm_.*|ref|ref_source|share_id|context|rdt|sh|fbclid|gclid)$", re.IGNORECASE)
_REDDIT_POST = re.compile(r"^/r/([^/]+)/comments/([a-z0-9]+)", re.IGNORECASE)


class CommunityError(Exception):
    """Błąd badacza; ``message_pl`` to jedna krótka linijka dla gracza/modelu.

    ``status`` to kod HTTP (gdy był), ``detail`` idzie tylko do logu (bez kluczy). ``usage`` to
    zużycie już opłaconej odpowiedzi (np. „BRAK” po wyszukiwaniach): liczniki muszą je doliczyć.
    ``conclusive``: dostawca szukał do końca i nic nie znalazł. Taki wynik warto pamiętać, w odróżnieniu
    od odpowiedzi uciętej, zablokowanej albo błędu sieci."""

    def __init__(self, kind: ErrorKind, message_pl: str, *, provider: str = "", status: int | None = None,
                 detail: str = "", usage: dict[str, Any] | None = None, conclusive: bool = False) -> None:
        self.kind = kind
        self.conclusive = conclusive
        self.message_pl = message_pl
        self.provider = provider
        self.status = status
        self.detail = detail
        self.usage: dict[str, Any] = dict(usage or {})
        super().__init__(f"{provider or 'community'} {kind}" + (f" HTTP {status}" if status else ""))


@dataclass(frozen=True)
class Source:
    url: str
    title: str
    redirect: bool = False
    """True: adres pośredni Google (nie udało się go rozwinąć), może wygasnąć."""


@dataclass
class ResearchResult:
    summary_pl: str
    sources: list[Source]
    provider: str
    model: str
    queries: list[str] = field(default_factory=list)
    patch_note: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    corroborated: bool = False
    """Ten sam fragment odpowiedzi popierają co najmniej dwa różne wątki/strony."""
    search_entry_html: str | None = None
    """Gemini: widżet „Sugestie wyszukiwania” (HTML). Warunki Google każą go pokazać obok wyniku."""
    response_id: str | None = None
    """OpenAI: id odpowiedzi (``store: true``); dopytanie w tym samym wątku idzie z
    ``previous_response_id`` równym temu id."""
    note: "ResearchNote | None" = None
    """Ta sama rada ułożona przez badacza dla innych kampanii: tylko to trafia do notatek i pamięci."""


@dataclass(frozen=True)
class ResearchNote:
    title: str
    country: str | None
    """Tag kraju, gdy rada nie działa dla innych; "" dla każdego kraju, ``None``: badacz nie powiedział."""
    body: str


@runtime_checkable
class CommunityProvider(Protocol):
    name: str
    model: str

    async def research(
        self, question: str, *, country_tag: str | None = None, country_name: str | None = None,
        max_sources: int = 6, situation: str = "",
    ) -> ResearchResult: ...


# --------------------------------------------------------------------------- źródła

def host_of(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    for prefix in ("www.", "old.", "new.", "np.", "m."):
        if host.startswith(prefix) and host.count(".") >= 2:
            host = host[len(prefix):]
    return host


def is_reddit(url: str) -> bool:
    host = host_of(url)
    return any(host == h or host.endswith("." + h) for h in REDDIT_HOSTS)


def normalize_url(url: str) -> str:
    """Adres do porównań i zapisu: bez śledzących parametrów, fragmentu i końcowego ``/``."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return url.strip()
    host = host_of(url)
    if is_reddit(url):
        host = "www.reddit.com"
        query = ""
    else:
        query = urlencode([(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                           if not _TRACKING.match(k)])
    path = parsed.path.rstrip("/") or ""
    if is_reddit(url):
        path += "/"  # kanoniczny permalink Reddita kończy się ukośnikiem
    port = f":{parsed.port}" if parsed.port and parsed.port not in (80, 443) else ""
    return urlunparse(("https", host + port, path, "", query, ""))


def thread_key(url: str) -> str:
    """Wątek Reddita (id posta) albo cały adres: do oceny, czy źródła są niezależne."""
    if is_reddit(url):
        match = _REDDIT_POST.match(urlparse(url).path)
        if match:
            return f"reddit:{match.group(2).lower()}"
    return normalize_url(url)


def source_rank(url: str) -> int:
    """0 = r/eu4, 1 = wiki/forum Paradoxu, 2 = inny Reddit, 3 = reszta sieci."""
    host = host_of(url)
    if is_reddit(url):
        match = _REDDIT_POST.match(urlparse(url).path) or re.match(r"^/r/([^/]+)", urlparse(url).path)
        return 0 if match and match.group(1).lower() == "eu4" else 2
    if host in (WIKI_HOST, FORUM_HOST):
        return 1
    return 3


def title_from_url(url: str) -> str | None:
    """Czytelny tytuł z adresu, gdy dostawca dał tylko domenę (np. Gemini: „reddit.com”)."""
    parsed = urlparse(url)
    path = unquote(parsed.path)
    if is_reddit(url):
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 5 and parts[2] == "comments":
            return parts[4].replace("_", " ").strip() or None
        return None
    host = host_of(url)
    if host == WIKI_HOST:
        last = path.rstrip("/").rsplit("/", 1)[-1]
        return last.replace("_", " ").strip() or None
    if host == FORUM_HOST:
        match = re.search(r"/threads/([^/]+?)(?:\.\d+)?/?$", path)
        if match:
            return match.group(1).replace("-", " ").strip() or None
    return None


def looks_like_domain(title: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", title.strip().lower()))


def better_title(url: str, title: str) -> str:
    title = " ".join((title or "").split())
    if not title or looks_like_domain(title):
        return title_from_url(url) or title or host_of(url) or url
    return title


def select_sources(sources: Iterable[Source], max_sources: int) -> list[Source]:
    """Bez duplikatów (po znormalizowanym adresie), najpierw r/eu4, wiki i forum, najwyżej ``max_sources``."""
    seen: dict[str, Source] = {}
    for source in sources:
        if not source.url:
            continue
        key = source.url if source.redirect else normalize_url(source.url)
        if key in seen:
            continue
        url = source.url if source.redirect else normalize_url(source.url)
        seen[key] = Source(url=url, title=better_title(url, source.title) if not source.redirect
                           else (source.title or host_of(url)), redirect=source.redirect)
    ordered = sorted(enumerate(seen.values()),
                     key=lambda item: (source_rank(item[1].url) if not item[1].redirect
                                       else _title_rank(item[1].title), item[0]))
    return [s for _, s in ordered][:max(0, max_sources)]


def is_trusted(source: Source) -> bool:
    """Źródło z Reddita, wiki EU4 albo forum Paradoxu. YouTube, fandom, namu.wiki, eu4db,
    Steam itp. nie. Niezrozwinięty adres Google oceniamy po tytule-domenie."""
    if source.redirect:
        return _title_rank(source.title) <= 1
    return source_rank(source.url) <= 2


def is_grounded(result: "ResearchResult") -> bool:
    """Odpowiedź oparta na wyszukiwaniu: są zapytania wyszukiwarki i źródła. Bez tego model
    mógł odpowiedzieć z pamięci (Gemini bez ``groundingMetadata`` potrafi zmyślać)."""
    searched = bool(result.queries) or int(result.usage.get("searches") or 0) > 0
    return searched and bool(result.sources)


def _title_rank(title: str) -> int:
    """Ranga niezrozwiniętego adresu Google po tytule (u Gemini tytuł to domena)."""
    title = title.lower()
    if "reddit" in title:
        return 0
    if WIKI_HOST in title or FORUM_HOST in title:
        return 1
    return 3


# --------------------------------------------------------------------------- tekst

_PATCH_LINE = re.compile(r"^\s*[-*]?\s*patch\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_PATCH_VERSION = re.compile(r"\b1\.\d{1,2}(?:\.\d+)?\b")
_UNKNOWN = ("nieznany", "nieznana", "unknown", "brak", "?")
EMPTY_MARKER = "BRAK"


def split_patch(text: str) -> tuple[str, str | None]:
    """Odcina ostatnią linię ``Patch: …`` z odpowiedzi; zwraca (tekst, patch albo None)."""
    matches = list(_PATCH_LINE.finditer(text))
    if not matches:
        return text.strip(), None
    last = matches[-1]
    value = last.group(1).strip().strip(".")
    body = (text[:last.start()] + text[last.end():]).strip()
    if not value or value.lower() in _UNKNOWN:
        return body, None
    return body, value[:40]


_NOTE_START = re.compile(r"^[ \t]*Notatka[ \t]*:[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)
_NOTE_COUNTRY = re.compile(r"^[ \t]*Dotyczy[ \t]*:[ \t]*(.*)$", re.IGNORECASE | re.MULTILINE)


_EVERYONE = re.compile(r"ka[żz]d|wszys|all\b|every|any\b", re.IGNORECASE)


def split_note(text: str) -> tuple[str, ResearchNote | None]:
    """Odcina od odpowiedzi część „Notatka: …” (``prompt.NOTE_RULES``). Bez niej zostaje sama odpowiedź."""
    start = _NOTE_START.search(text)
    if start is None:
        return text, None
    body = text[start.end():]
    country = None
    if found := _NOTE_COUNTRY.search(body):
        value = found[1].strip(" .\"")
        tags = set(re.findall(r"\b[A-Z][A-Z0-9]{2}\b", value))   # „CAS (Kastylia)”
        # dla wszystkich tylko wtedy, gdy badacz tak napisał; niejasne zostaje przy kraju gracza
        country = "" if _EVERYONE.match(value) else tags.pop() if len(tags) == 1 else None
        body = body[:found.start()] + body[found.end():]
    body = body.strip()
    return text[:start.start()].strip() or body, ResearchNote(start[1].strip(), country, body)


def patch_version(note: str | None) -> str | None:
    """``"1.35–1.37"`` -> ``"1.37"`` (najnowsza wersja w opisie), ``None`` gdy brak."""
    if not note:
        return None
    versions = _PATCH_VERSION.findall(note)
    if not versions:
        return None
    return max(versions, key=lambda v: tuple(int(p) for p in v.split(".")))


def clean_summary(text: str) -> str:
    """Zwykły tekst: bez pogrubień, nagłówków markdown, wtrąconych odnośników i pustych linii seriami.
    Odnośniki w treści („([reddit.com](https://…?utm_source=openai))”, e2e 2026-12-10) wypadają: źródła
    idą osobną listą, już bez parametrów śledzących."""
    text = text.replace("\r\n", "\n")
    text = re.sub(r"\s*\(\[[^\]\n]*\]\(https?://[^)\s]*\)\)", "", text)
    text = re.sub(r"\[([^\]\n]+)\]\(https?://[^)\s]*\)", r"\1", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[*•]\s+", "- ", text, flags=re.MULTILINE)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def is_empty_answer(text: str) -> bool:
    return not text.strip() or text.strip().strip(".").upper() == EMPTY_MARKER


def scrub(text: str, *secrets: str | None) -> str:
    """Usuwa klucze (także częściowo zamaskowane w komunikatach API) z tekstu do logu."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[klucz]")
    text = re.sub(r"(sk-|AIza)[A-Za-z0-9_\-*]{4,}", "[klucz]", text)
    return text[:300]
