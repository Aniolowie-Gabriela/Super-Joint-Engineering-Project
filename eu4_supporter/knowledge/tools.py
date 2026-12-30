"""Narzędzia wiedzy dla modelu. Obsługuje je agent lokalnie (nie most do gry); są typu
``read``, więc nie pauzują gry."""

from __future__ import annotations

import json
from typing import Any

from eu4_supporter import tester
from eu4_supporter.contracts import ToolOutcome, ToolSpec
from eu4_supporter.knowledge.general import MAX_SHORT_TITLE, good_title, without_campaign
from eu4_supporter.knowledge.store import (
    CONFIDENCES, KINDS, MAX_BODY, MAX_SOURCES, MAX_TAG, MAX_TAGS, MAX_TITLE, MIN_TITLE, KnowledgeBase, KnowledgeError,
)

OPEN_TOOL = "knowledge_open"
SAVE_TOOL = "knowledge_save"
MAX_OPEN = 4

KIND_SCHEMA = {
    "type": "string", "enum": list(KINDS),
    "description": ("strategia: how to play well (needs a source); jak_w_grze: how to do something in the "
                    "game's interface; fakt_z_plikow: a number or rule read from the 1.37.5 game files."),
}

KNOWLEDGE_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name=OPEN_TOOL,
        kind="read",
        description=(
            "Opens your own notes (Polish) by their numbers from the list of titles that stands before the player's "
            "question. Use it when a title is about what the player asks or about the choice you are weighing, before you "
            "ask community_research or search the web; open all the notes you need in one call. Do not use it to look "
            "around: a title that is not about the question means there is no note. Every note starts with a label: "
            "\"[fakt z plików gry]\" (read from the game files: certain), \"[rada graczy · fakty sprawdzone w plikach]\", "
            "\"[rada graczy · fakty poprawione — patrz Poprawka]\" (the body has a correction from the game files: trust "
            "the correction, not the marked lines), \"[rada graczy · same porady]\" (no numbers or conditions in it) or "
            "\"[rada graczy · do sprawdzenia]\" (check numbers and conditions before relying on them)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "numbers": {"type": "array", "items": {"type": "integer", "minimum": 1}, "minItems": 1,
                            "maxItems": MAX_OPEN},
            },
            "required": ["numbers"],
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name=SAVE_TOOL,
        kind="read",
        description=(
            "Saves a short, actionable note (Polish) for later games. You will pick it from a list by its title alone, "
            f"so make the title short, complete and about one thing (at most {MAX_SHORT_TITLE} characters). A note with "
            "the same title is updated: its body is replaced and the new sources are added to the old ones. Add a "
            "country tag only when the note does not hold for other countries. kind=strategia needs at least "
            "one source: a web address (Reddit, the EU4 wiki, the Paradox forum) or \"gra:<file path>\" when "
            "the advice follows from the game files. Never save one campaign's state (amounts of money, dates, names of "
            "advisors, what this player has) or "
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
)
KNOWLEDGE_NAMES = frozenset(spec.name for spec in KNOWLEDGE_SPECS)

PROGRESS_NOTES = {
    OPEN_TOOL: "Sprawdzam swoje notatki…",
    SAVE_TOOL: "Zapisuję notatkę na przyszłość…",
}


def _text(value: Any) -> list[dict[str, Any]]:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return [{"type": "text", "text": text}]


class KnowledgeTools:
    """Spis notatek przed pytaniem i obsługa narzędzi ``knowledge_*`` na danej bazie."""

    def __init__(self, kb: KnowledgeBase) -> None:
        self.kb = kb
        self.opened: set[str] = set()
        """Notatki, które model widział już przy tym pytaniu. Przy następnym mogą wrócić: odczytów wtedy nie ma."""
        self._numbers: list[str] = []   # numer w spisie - 1 -> id notatki
        self._country: str | None = None
        self._state = ""

    def index(self, country_tag: str | None, state: str = "") -> str:
        """Spis tytułów na nowe pytanie. ``state``: stan gry, którego nie wolno zapisać w notatce. Gdy gra nie podaje
        kraju, zostaje ostatni znany."""
        self._country = country_tag or self._country
        self._state, self._numbers = state, []
        self.opened.clear()
        groups, left_out = self.kb.index(self._country)
        lines = []
        for name, notes in groups.items():
            lines.append(f"{name}:")
            for note in notes:
                self._numbers.append(note.id)
                lines.append(f"{len(self._numbers)}. {note.title}")
        if not lines:
            return ""
        if left_out:
            lines.append(f"(Najstarszych notatek, których tu nie ma: {left_out}.)")
        return f"[Twoje notatki, spis tytułów. Treść otwiera {OPEN_TOOL} po numerze.]\n" + "\n".join(lines)

    def specs(self) -> list[ToolSpec]:
        return list(KNOWLEDGE_SPECS)

    def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        try:
            if name == OPEN_TOOL:
                return self._open(args)
            if name == SAVE_TOOL:
                return self._save(args)
        except KnowledgeError as exc:
            return ToolOutcome(_text(f"Notatka odrzucona: {exc}"), is_error=True)
        except OSError as exc:
            return ToolOutcome(_text(f"Nie udało się zapisać notatki na dysku: {exc}"), is_error=True)
        return ToolOutcome(_text(f"Unknown tool: {name}"), is_error=True)

    def _open(self, args: dict[str, Any]) -> ToolOutcome:
        parts, found = [], False
        for number in dict.fromkeys(args["numbers"]):
            note_id = self._numbers[number - 1] if number <= len(self._numbers) else ""
            if note_id and note_id in self.opened:
                found = True
                parts.append(f"{number}. Tę notatkę masz już wyżej, w tej samej odpowiedzi.")
            elif note_id and (note := self.kb.use(note_id)) is not None:
                found = True
                self.opened.add(note_id)
                parts.append("\n".join(filter(None, (f"{number}. {note.for_model(self.kb.game_version)}",
                                                     tester.opinion(note_id)))))
            else:
                parts.append(f"{number}. Nie ma takiego numeru w spisie.")
        return ToolOutcome(_text("\n\n".join(parts)), is_error=not found)

    def _save(self, args: dict[str, Any]) -> ToolOutcome:
        if any(str(args[name]).lstrip().startswith("Gracz ") for name in ("title", "body")):
            # notatki obowiązują we wszystkich kampaniach, a to są słowa z jednej
            return ToolOutcome(_text("Nie zapisano: to ustalenie z graczem, a nie wiedza o grze."), is_error=True)
        if not good_title(str(args["title"])) and self.kb.find_by_title(str(args["title"])) is None:   # starą poprawia się pod jej tytułem
            return ToolOutcome(_text("Nie zapisano: tytuł ma być krótki, pełny i bez dat ani kwot z tej kampanii."),
                               is_error=True)
        _, state = without_campaign(str(args["body"]), self._state)
        if state:
            return ToolOutcome(_text("Nie zapisano: notatka ma obowiązywać w każdej kampanii, a to jest stan tej jednej: "
                                     + " / ".join(state) + ". Zapisz zasadę bez tych kwot i dat."), is_error=True)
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
