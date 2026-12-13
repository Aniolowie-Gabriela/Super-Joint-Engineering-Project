"""Posty i komentarze z r/eu4 w zwięzłej postaci, daty patchy i tekst dla modelu.

Z odpowiedzi API bierzemy tylko to, czego potrzeba do rady: tytuł, wynik, liczby, datę, flair,
permalink i przycięty tekst. Autorów nie zapisujemy w ogóle, a wzmianki ``u/nazwa`` w treści
zamieniamy na ``u/…``. Treści usunięte (``[deleted]``/``[removed]``) pomijamy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlparse

SITE = "https://www.reddit.com"
GONE = frozenset({"[deleted]", "[removed]"})
SKIPPED_AUTHORS = frozenset({"AutoModerator"})
EXCERPT_CHARS = 300
COMMENT_CHARS = 700

PATCHES: tuple[tuple[str, date], ...] = (
    ("1.37", date(2024, 5, 8)),
    ("1.36", date(2023, 11, 6)),
    ("1.35", date(2023, 4, 18)),
)
"""Daty wydania patchy (UTC). 1.35 wywnioskowane z dziennika deweloperów (~90% pewności)."""
PATCH_1_35 = PATCHES[-1][1]
OLD_PATCH_LABEL = "stary patch (sprzed 1.35)"

_MENTION = re.compile(r"(?<![A-Za-z0-9_])/?(?:u|user)/[A-Za-z0-9_-]{3,20}", re.IGNORECASE)
_POST_URL = re.compile(r"/comments/([a-z0-9]{2,12})(?:[/?#]|$)", re.IGNORECASE)
_POST_ID = re.compile(r"(?:t3_)?([a-z0-9]{2,12})", re.IGNORECASE)


@dataclass(frozen=True)
class Post:
    id: str
    title: str
    score: int
    num_comments: int
    created_utc: float
    flair: str
    permalink: str        # pełny adres https://www.reddit.com/r/eu4/comments/...
    selftext: str         # przycięty, bez wzmianek o użytkownikach


@dataclass(frozen=True)
class Comment:
    id: str
    score: int
    body: str             # przycięty, bez wzmianek o użytkownikach
    created_utc: float
    permalink: str


@dataclass(frozen=True)
class Thread:
    post: Post
    comments: tuple[Comment, ...]


# --------------------------------------------------------------------------- daty i patche

def to_timestamp(value: date | datetime | float | int) -> float:
    if isinstance(value, datetime):
        return value.timestamp() if value.tzinfo else value.replace(tzinfo=UTC).timestamp()
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC).timestamp()
    return float(value)


PATCH_1_35_UTC = to_timestamp(PATCH_1_35)


def patch_of(created_utc: float) -> str | None:
    """Patch, w którym powstał wpis; ``None`` dla wpisów sprzed 1.35."""
    day = datetime.fromtimestamp(created_utc, UTC).date()
    return next((name for name, released in PATCHES if day >= released), None)


def patch_label(created_utc: float) -> str:
    patch = patch_of(created_utc)
    return f"patch {patch}" if patch else OLD_PATCH_LABEL


def day_of(created_utc: float) -> str:
    return datetime.fromtimestamp(created_utc, UTC).date().isoformat()


# --------------------------------------------------------------------------- czyszczenie tekstu

def scrub(text: str) -> str:
    """Usuwa wzmianki o użytkownikach (``u/nazwa``, ``/user/nazwa`` -> ``u/…``)."""
    return _MENTION.sub("u/…", text)


def clip(text: str, limit: int) -> str:
    text = " ".join(scrub(text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def full_permalink(permalink: str) -> str:
    permalink = (permalink or "").strip()
    if permalink.startswith("http"):
        return permalink
    return SITE + ("" if permalink.startswith("/") else "/") + permalink


def is_reddit_url(url: str) -> bool:
    """Adres na reddit.com (z subdomenami) albo redd.it; nie łapie np. ``notreddit.com``."""
    host = (urlparse((url or "").strip()).hostname or "").lower()
    return host in ("reddit.com", "redd.it") or host.endswith(".reddit.com")


def normalize_url(url: str) -> str:
    """Do porównań: bez protokołu, ``www.``/``old.``, parametrów i końcowego ``/``, małe litery."""
    url = url.strip().lower().split("#")[0].split("?")[0]
    url = re.sub(r"^https?://", "", url)
    url = re.sub(r"^(www|old|new)\.", "", url)
    return url.rstrip("/")


def parse_post_id(value: str) -> str | None:
    """Id posta z id (``1abc2d``, ``t3_1abc2d``), permalinku albo pełnego adresu."""
    value = (value or "").strip()
    match = _POST_URL.search(value)
    if match:
        return match.group(1).lower()
    match = _POST_ID.fullmatch(value)
    return match.group(1).lower() if match else None


# --------------------------------------------------------------------------- parsowanie API

def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def post_is_gone(data: dict[str, Any]) -> bool:
    return bool(
        data.get("removed_by_category")
        or str(data.get("author") or "") in GONE
        or str(data.get("selftext") or "").strip() in GONE
        or str(data.get("title") or "").strip() in GONE
    )


def parse_post(data: dict[str, Any], *, excerpt: int = EXCERPT_CHARS) -> Post | None:
    """Post (t3) albo ``None``, gdy usunięty, NSFW albo bez id."""
    if not isinstance(data, dict) or not data.get("id") or post_is_gone(data) or data.get("over_18"):
        return None
    return Post(
        id=str(data["id"]).lower(),
        title=clip(str(data.get("title") or ""), 300),
        score=_int(data.get("score")),
        num_comments=_int(data.get("num_comments")),
        created_utc=_float(data.get("created_utc")),
        flair=clip(str(data.get("link_flair_text") or ""), 60),
        permalink=full_permalink(str(data.get("permalink") or f"/comments/{data['id']}/")),
        selftext=clip(str(data.get("selftext") or ""), excerpt),
    )


def parse_listing(payload: Any) -> list[dict[str, Any]]:
    """``data.children[].data`` z odpowiedzi typu Listing (z rodzajem w kluczu ``_kind``)."""
    if not isinstance(payload, dict):
        raise ValueError("odpowiedź nie jest obiektem Listing")
    children = (payload.get("data") or {}).get("children")
    if not isinstance(children, list):
        raise ValueError("brak data.children")
    out = []
    for child in children:
        if isinstance(child, dict) and isinstance(child.get("data"), dict):
            out.append({**child["data"], "_kind": child.get("kind")})
    return out


def comment_is_skipped(data: dict[str, Any]) -> bool:
    author = str(data.get("author") or "")
    body = str(data.get("body") or "").strip()
    return (
        data.get("_kind") != "t1"
        or not body or body in GONE or author in GONE or author in SKIPPED_AUTHORS
        or bool(data.get("stickied"))
    )


def parse_comments(items: list[dict[str, Any]], *, top: int, chars: int = COMMENT_CHARS) -> tuple[Comment, ...]:
    """Najlepsze komentarze pierwszego poziomu po wyniku, bez usuniętych, przypiętych i AutoModeratora."""
    comments = [
        Comment(
            id=str(item.get("id") or ""),
            score=_int(item.get("score")),
            body=clip(str(item["body"]), chars),
            created_utc=_float(item.get("created_utc")),
            permalink=full_permalink(str(item.get("permalink") or "")),
        )
        for item in items if not comment_is_skipped(item)
    ]
    comments.sort(key=lambda c: -c.score)
    return tuple(comments[:max(0, top)])


# --------------------------------------------------------------------------- tekst dla modelu

def render_post(number: int, post: Post) -> str:
    meta = [f"{post.score} pkt", f"{post.num_comments} kom.", day_of(post.created_utc), patch_label(post.created_utc)]
    if post.flair:
        meta.append(f"flair: {post.flair}")
    lines = [f"[{number}] {post.title}", " · ".join(meta), post.permalink, f"id: {post.id}"]
    if post.selftext:
        lines.append(post.selftext)
    return "\n".join(lines)


def render_posts(posts: list[Post]) -> str:
    if not posts:
        return ("Brak wyników na r/eu4. Spróbuj innych słów (po angielsku, np. nazwa kraju i temat) "
                "albo poszukaj na wiki.")
    return "\n\n".join(render_post(i, post) for i, post in enumerate(posts, 1))


def render_thread(thread: Thread) -> str:
    head = render_post(1, thread.post).split("\n", 1)[1]  # bez numeru
    parts = [thread.post.title, head]
    if not thread.comments:
        parts.append("(brak komentarzy do pokazania)")
    for i, comment in enumerate(thread.comments, 1):
        parts.append(f"- komentarz {i} ({comment.score} pkt): {comment.body}")
    return "\n".join(parts)
