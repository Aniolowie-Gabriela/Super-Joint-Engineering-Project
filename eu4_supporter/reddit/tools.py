"""Narzędzia ``reddit_*`` dla modelu. Obsługuje je agent lokalnie, jak ``knowledge_*``; są typu
``read`` (niczego w grze nie zmieniają, nie pauzują gry).

Wystawiamy je tylko wtedy, gdy dane aplikacji Reddita są zapisane (``RedditTools.from_saved``
zwraca wtedy obiekt, inaczej ``None``). Bez danych model nie widzi tych narzędzi i nie traci
kroków na wywołanie, które i tak musi się nie udać.
"""

from __future__ import annotations

from typing import Any

from eu4_supporter.contracts import ToolOutcome, ToolSpec
from eu4_supporter.reddit.client import MESSAGES, SORTS, TIMES, RedditClient, RedditError
from eu4_supporter.reddit.credentials import load_credentials
from eu4_supporter.reddit.models import render_posts, render_thread

SEARCH_TOOL = "reddit_search"
THREAD_TOOL = "reddit_thread"
MAX_RESULTS = 10
MAX_COMMENTS = 10

REDDIT_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name=SEARCH_TOOL,
        kind="read",
        description=(
            "Searches r/eu4 through the official Reddit API: the best source of strategy advice from experienced "
            "players. Query in English, short: country and topic, e.g. \"Poland rivals\", \"Commonwealth idea "
            "groups\", \"Ottomans opening\". Returns posts with score, comment count, date, patch, permalink and "
            "id. Posts marked \"stary patch\" are older than 1.35: treat their numbers with caution. Then read "
            "the best one or two threads with reddit_thread."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 300},
                "sort": {"type": "string", "enum": [s for s in SORTS if s != "hot"], "default": "relevance"},
                "time": {"type": "string", "enum": list(TIMES[:4]), "default": "all"},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_RESULTS, "default": 6},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=THREAD_TOOL,
        kind="read",
        description=(
            "Reads one r/eu4 thread: the post and its top-voted comments (deleted, pinned and bot comments "
            "skipped, long ones trimmed). post_id is the id from reddit_search (e.g. 1abc2d) or the thread's "
            "permalink. Cite the permalink when you give advice from it."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "post_id": {"type": "string", "minLength": 2, "maxLength": 300},
                "comments": {"type": "integer", "minimum": 1, "maximum": MAX_COMMENTS, "default": 6},
            },
            "required": ["post_id"],
            "additionalProperties": False,
        },
    ),
)
REDDIT_NAMES = frozenset(spec.name for spec in REDDIT_SPECS)

PROGRESS_NOTES = {
    SEARCH_TOOL: "Szukam na Reddicie…",
    THREAD_TOOL: "Czytam wątek z Reddita…",
}


def _text(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text}]


class RedditTools:
    """Obsługa narzędzi ``reddit_*`` na danym kliencie."""

    def __init__(self, client: RedditClient) -> None:
        self.client = client

    @classmethod
    def from_saved(cls) -> "RedditTools | None":
        """Narzędzia na zapisanych danych albo ``None``, gdy Reddit nie jest skonfigurowany."""
        creds = load_credentials()
        return cls(RedditClient(creds)) if creds is not None else None

    def specs(self) -> list[ToolSpec]:
        return list(REDDIT_SPECS)

    async def aclose(self) -> None:
        await self.client.aclose()

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        try:
            if name == SEARCH_TOOL:
                posts = await self.client.search(
                    str(args["query"]), sort=str(args.get("sort") or "relevance"),
                    time=str(args.get("time") or "all"),
                    limit=min(MAX_RESULTS, max(1, int(args.get("limit") or 6))),
                )
                return ToolOutcome(_text(render_posts(posts)))
            if name == THREAD_TOOL:
                thread = await self.client.thread(
                    str(args["post_id"]), top_comments=min(MAX_COMMENTS, max(1, int(args.get("comments") or 6))))
                return ToolOutcome(_text(render_thread(thread)))
        except RedditError as exc:
            hint = " Korzystaj z wiki i forum." if exc.code != "bad_input" else ""
            return ToolOutcome(_text(exc.message_pl + hint), is_error=True)
        return ToolOutcome(_text(f"Unknown tool: {name}"), is_error=True)


def not_configured() -> ToolOutcome:
    """Wynik dla wywołania ``reddit_*``, gdy Reddit nie jest skonfigurowany."""
    return ToolOutcome(_text(MESSAGES["no_credentials"] + " Korzystaj z wiki i forum."), is_error=True)

