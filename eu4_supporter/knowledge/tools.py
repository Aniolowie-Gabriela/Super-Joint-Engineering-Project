"""Narzędzia wiedzy dla modelu. Obsługuje je agent lokalnie (nie most do gry); są typu
``read``, więc nie pauzują gry."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from eu4_supporter.contracts import ToolOutcome, ToolSpec
from eu4_supporter.knowledge.store import (
    CONFIDENCES, KINDS, MAX_BODY, MAX_SOURCES, MAX_TAG, MAX_TAGS, MAX_TITLE, MIN_TITLE, SHELF_FACTS, SHELVES,
    KnowledgeBase, KnowledgeError,
)

if TYPE_CHECKING:
    from eu4_supporter.rag.tools import RagTools

log = logging.getLogger("eu4_supporter.knowledge")

SEARCH_TOOL = "knowledge_search"
SAVE_TOOL = "knowledge_save"
TAGS_TOOL = "knowledge_list_tags"
MAX_LIMIT = 8
GAME_FILES_LIMIT = 3
"""Ile fragmentów plików gry z bazy RAG dokłada ``knowledge_search`` (półka faktów albo brak notatek)."""

KIND_SCHEMA = {
    "type": "string", "enum": list(KINDS),
    "description": ("strategia: how to play well (needs a source); jak_w_grze: how to do something in the "
                    "game's interface; fakt_z_plikow: a number or rule read from the 1.37.5 game files."),
}

KNOWLEDGE_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name=SEARCH_TOOL,
        kind="read",
        description=(
            "Searches your own knowledge notes (Polish) before you decide or click: strategy advice with "
            "sources, measured recipes for the game's interface, facts from the game files. Query in Polish "
            "or English keywords, e.g. \"doradca Polska\" or \"rywale\". Optional filters: kind, tag (a country "
            "tag like POL or a topic like doradcy, rywale, sejm, idee, handel, wojna). Answers with the best "
            "notes, their confidence, sources and date. Every note starts with a label: its shelf and status, "
            "e.g. \"[fakt z plików gry]\" (read from the game files: certain), \"[rada graczy · sprawdzone w "
            "plikach]\", \"[rada graczy · poprawione — patrz Poprawka]\" (the body has a correction from the game "
            "files: trust the correction, not the marked lines) or \"[rada graczy · do sprawdzenia]\" (a hint "
            "only: check numbers and conditions before relying on them). Filter with shelf=\"fakty z plików gry\" "
            "when you need an exact number or condition."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 300},
                "kind": KIND_SCHEMA,
                "tag": {"type": "string", "minLength": 1, "maxLength": MAX_TAG},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": 5},
                "shelf": {"type": "string", "enum": list(SHELVES)},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=SAVE_TOOL,
        kind="read",
        description=(
            "Saves a short, actionable note (Polish) for later games. A note with the same title is updated: "
            "its body is replaced and the new sources are added to the old ones. kind=strategia needs at least "
            "one source: a web address (Reddit, the EU4 wiki, the Paradox forum) or \"gra:<file path>\" when "
            "the advice follows from the game files. Do not save one campaign's state (gold, dates) or "
            f"guesses; use confidence \"do sprawdzenia\" when unsure. Body at most {MAX_BODY} characters."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": MIN_TITLE, "maxLength": MAX_TITLE},
                "kind": KIND_SCHEMA,
                "body": {"type": "string", "minLength": 1, "maxLength": MAX_BODY},
                "tags": {
                    "type": "array", "maxItems": MAX_TAGS,
                    "items": {"type": "string", "minLength": 1, "maxLength": MAX_TAG},
                },
                "sources": {
                    "type": "array", "maxItems": MAX_SOURCES,
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "maxLength": 200},
                            "url": {"type": "string", "minLength": 3, "maxLength": 500},
                        },
                        "required": ["url"],
                        "additionalProperties": False,
                    },
                },
                "confidence": {"type": "string", "enum": list(CONFIDENCES)},
            },
            "required": ["title", "kind", "body", "tags", "confidence"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=TAGS_TOOL,
        kind="read",
        description="Lists the tags used in your knowledge notes with counts, and how many notes of each kind exist.",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
)
KNOWLEDGE_NAMES = frozenset(spec.name for spec in KNOWLEDGE_SPECS)

PROGRESS_NOTES = {
    SEARCH_TOOL: "Sprawdzam swoje notatki…",
    SAVE_TOOL: "Zapisuję notatkę na przyszłość…",
}


def _text(value: Any) -> list[dict[str, Any]]:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return [{"type": "text", "text": text}]


class KnowledgeTools:
    """Obsługa narzędzi ``knowledge_*`` na danej bazie."""

    def __init__(self, kb: KnowledgeBase, rag: RagTools | None = None) -> None:
        self.kb = kb
        self.rag = rag  # None: bez bazy plików gry wyniki są dokładnie jak dawniej

    def specs(self) -> list[ToolSpec]:
        return list(KNOWLEDGE_SPECS)

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        try:
            if name == SEARCH_TOOL:
                return self._search(args)
            if name == SAVE_TOOL:
                return self._save(args)
            if name == TAGS_TOOL:
                return ToolOutcome(_text({"tags": self.kb.tags(), "kinds": self.kb.kinds()}))
        except KnowledgeError as exc:
            return ToolOutcome(_text(f"Notatka odrzucona: {exc}"), is_error=True)
        except OSError as exc:
            return ToolOutcome(_text(f"Nie udało się zapisać notatki na dysku: {exc}"), is_error=True)
        return ToolOutcome(_text(f"Unknown tool: {name}"), is_error=True)

    def _search(self, args: dict[str, Any]) -> ToolOutcome:
        limit = min(MAX_LIMIT, max(1, int(args.get("limit") or 5)))
        hits = self.kb.search(str(args["query"]), kind=args.get("kind"), tag=args.get("tag"), limit=limit,
                              shelf=args.get("shelf") or None)
        shelf = args.get("shelf") or None
        if not hits:
            result: dict[str, Any] = {
                "notes": [],
                "hint": ("Brak pasujących notatek. Przy decyzji strategicznej poszukaj w sieci (Reddit, wiki, "
                         "forum; wpisy z 1.35+) i zapisz krótką notatkę ze źródłami."),
            }
        else:
            result = {"notes": [{**hit.note.to_dict(game_version=self.kb.game_version), "score": round(hit.score, 2)}
                                for hit in hits]}
        if self.rag is not None and (shelf == SHELF_FACTS or not hits):
            game_files = self._game_files(str(args["query"]))
            if game_files:
                result["game_files"] = game_files
        return ToolOutcome(_text(result))

    def _game_files(self, query: str) -> list[dict[str, Any]]:
        """Do 3 fragmentów plików gry z bazy RAG (etykieta, ``plik:linia``, przycięty tekst)."""
        from eu4_supporter.rag.tools import format_record  # leniwie: pakiet rag importuje wersję z wiedzy
        try:
            records = self.rag.index.search(query, GAME_FILES_LIMIT, game_files_only=True)
        except Exception:  # noqa: BLE001 - notatki wracają i bez bazy plików gry
            log.warning("Baza plików gry nie odpowiedziała na %r", query, exc_info=True)
            return []
        return [format_record(record) for record in records[:GAME_FILES_LIMIT]]

    def _save(self, args: dict[str, Any]) -> ToolOutcome:
        result = self.kb.save(
            title=str(args["title"]), kind=str(args["kind"]), body=str(args["body"]),
            tags=args.get("tags") or [], sources=args.get("sources") or [],
            confidence=str(args["confidence"]),
        )
        note = result.note
        return ToolOutcome(_text({
            "status": "zapisana" if result.created else "zaktualizowana",
            "id": note.id, "title": note.title, "kind": note.kind, "confidence": note.confidence,
            "label": note.label(self.kb.game_version), "sources": [s.url for s in note.sources],
        }))
