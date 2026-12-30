"""Narzędzie ``community_research`` dla modelu: rady doświadczonych graczy z pamięcią.

Obsługuje je agent lokalnie, jak ``knowledge_*``; typ ``read`` (niczego w grze nie zmienia, nie
pauzuje gry). Wystawiamy je tylko wtedy, gdy jakiś dostawca (OpenAI albo Gemini) ma klucz;
klucze dodane później działają po ponownym uruchomieniu Supportera.

Każdy wynik dla modelu zaczyna się linią ``[badanie r-3f9a]``; ``follow_up_of`` z tym id to
dopytanie w tym samym wątku (najwyżej 3 na pytanie wyjściowe, ``threads.py``). Wątki żyją do
„Nowej rozmowy” (``new_conversation``, woła je ``Agent.reset``).

Postęp: agent pokazuje „Sprawdzam w pamięci…” przed wywołaniem, a „Pytam społeczność…”
dopiero wtedy, gdy pamięć nic nie ma i idzie płatne zapytanie (``progress`` w ``call``).

Widżety „Sugestie wyszukiwania” Google zbieramy per tura: interfejs pobiera je przez
``SupporterRuntime.search_suggestions(turn_id)`` i musi pokazać obok odpowiedzi (warunki Google).
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from eu4_supporter import tester
from eu4_supporter.community import credentials
from eu4_supporter.community.researcher import NO_KEYS, CommunityResearcher, provider_order
from eu4_supporter.community.service import MAX_QUESTION, CommunityService, build_service
from eu4_supporter.community.situation import Situation
from eu4_supporter.community.subject import ABOUT_PATTERN
from eu4_supporter.contracts import ToolOutcome, ToolSpec
from eu4_supporter.knowledge.store import KnowledgeBase

log = logging.getLogger("eu4_supporter.community.tools")

COMMUNITY_TOOL = "community_research"
MAX_TURNS_KEPT = 50

COMMUNITY_SPEC = ToolSpec(
    name=COMMUNITY_TOOL,
    kind="read",
    description=(
        "Asks what experienced EU4 players recommend (Reddit r/eu4, the EU4 wiki, the Paradox forum) through a web search, and "
        "answers with short advice in Polish plus sources. Use it when the decision hangs on strategy or experience and "
        "none of your notes covers it: whom to ally, what to grant, which idea group, when to go to war. Do not use it for "
        "exact numbers and conditions (game files), for the state of the campaign (the game), or for a small event nobody "
        "writes about. The answers are saved as notes by themselves, so do not save them with knowledge_save. Ask, in Polish or "
        "English, about the decision the player really faces: name what is already chosen or done and what the choice is "
        "between. The country's state that you have read in this answer goes along by itself (screenshots do not), so read "
        "what the decision depends on first and do not retell it. Pass the player's country tag, and about whenever the question is about "
        "one thing in the game: a later question about the same thing, up to about ten game years away, then comes from "
        "memory at once and for free. about only labels the question, it does not replace it. about is "
        "kind:id with the id from the game files: event:flavor_pol.5 (name the event's title and options in the "
        "question), advisor:adm, advisor:dip or advisor:mil (one answer ranks every type of that slot, so ask "
        "once and compare all candidates with it), privilege:<id>, policy:<id>, reform:<id>, mission:<id>, "
        "building:<id>, edict:<id>, decision:<id>. Ideas, rivals, alliances and wars are topics, not one thing: ask "
        "about them without about. The answer starts with the note's shelf and status label: a new answer is "
        "\"[rada graczy · do sprawdzenia]\" and its facts are checked against the game files in the background (a later "
        "lookup shows \"fakty sprawdzone w plikach\" or \"fakty poprawione — patrz Poprawka\" with the correct values "
        "and file:line). "
        "Until then treat its numbers as hints and take exact numbers from the game files. Set force_fresh only "
        "when the player asks for fresh information or the cached answer "
        "turned out wrong. A result marked \"BEZ ŹRÓDEŁ\" is not knowledge: do not rely on it. Every result "
        "starts with a research id line, e.g. \"[badanie r-3f9a]\". To ask the researcher a follow-up in the "
        "same thread (the answer was generic, contradictory or not about the player's situation), pass "
        "follow_up_of with that id and the new question; at most 3 follow-ups per original question."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "question": {"type": "string", "minLength": 1, "maxLength": MAX_QUESTION},
            "country_tag": {"type": "string", "pattern": "^[A-Z][A-Z0-9]{2}$"},
            "about": {"type": "string", "pattern": ABOUT_PATTERN, "maxLength": 80},
            "force_fresh": {"type": "boolean", "default": False},
            "follow_up_of": {"type": "string", "minLength": 1, "maxLength": 40},
        },
        "required": ["question"],
        "additionalProperties": False,
    },
)
COMMUNITY_SPECS: tuple[ToolSpec, ...] = (COMMUNITY_SPEC,)
COMMUNITY_NAMES = frozenset({COMMUNITY_TOOL})

MEMORY_NOTE = "Sprawdzam w pamięci…"
NETWORK_NOTE = "Pytam społeczność (Reddit, wiki)…"
SEEN = ("To pytanie było już zadane, a odpowiedzią jest notatka „{title}”, którą masz wyżej w tej samej odpowiedzi. "
        "Gdy nie odpowiada na pytanie gracza, dopytaj przez follow_up_of.")
PROGRESS_NOTES = {COMMUNITY_TOOL: MEMORY_NOTE}
"""Linijka przed wywołaniem: najpierw zawsze pamięć; ``NETWORK_NOTE`` dopiero przed płatnym zapytaniem."""


def _text(text: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": text}]


def has_any_key() -> bool:
    """Czy któryś dostawca ma zapisany klucz (keyring albo zmienna środowiskowa)."""
    return any(credentials.load_key(name) for name in provider_order())


def not_configured() -> ToolOutcome:
    """Wynik dla wywołania bez kluczy: jedna linijka z poleceniem konfiguracji."""
    return ToolOutcome(_text(NO_KEYS), is_error=True)


class CommunityTools:
    """Obsługa ``community_research`` na danym serwisie (pamięć + badacz)."""

    def __init__(self, service: CommunityService) -> None:
        self.service = service
        self._lock = threading.Lock()
        self._suggestions: OrderedDict[int, list[str]] = OrderedDict()
        self.situation = Situation()

    @classmethod
    def from_saved(cls, kb: KnowledgeBase | None) -> "CommunityTools | None":
        """Narzędzie z zapisanymi kluczami albo ``None``, gdy żaden dostawca nie ma klucza."""
        if not has_any_key():
            return None
        from eu4_supporter.community.__main__ import country_name_for
        return cls(build_service(kb, CommunityResearcher.from_config(), country_name=country_name_for))

    def specs(self) -> list[ToolSpec]:
        return list(COMMUNITY_SPECS)

    def new_conversation(self) -> None:
        """„Nowa rozmowa”: id badań z poprzedniej rozmowy (``follow_up_of``) przestają działać."""
        self.service.new_conversation()
        self.situation.new_conversation()

    async def call(self, name: str, args: dict[str, Any], *, turn_id: int | None = None,
                   progress: Callable[[str], None] | None = None, seen: set[str] | None = None) -> ToolOutcome:
        """``progress`` dostaje ``NETWORK_NOTE`` tuż przed płatnym zapytaniem (pamięć nic nie miała). ``seen``: notatki,
        które model widział już przy tym pytaniu; ich treści nie powtarzamy."""
        if name != COMMUNITY_TOOL:
            return ToolOutcome(_text(f"Unknown tool: {name}"), is_error=True)
        on_network = (lambda: progress(NETWORK_NOTE)) if progress is not None else None
        question = str(args.get("question") or "")
        force_fresh = bool(args.get("force_fresh"))
        parent = str(args.get("follow_up_of") or "").strip()
        asked_tag = args.get("country_tag")
        tag = asked_tag or self.situation.country_tag
        known = {"situation": self.situation.text(tag), "game_year": self.situation.year_for(tag)}
        if parent:
            answer = await self.service.follow_up(question, parent, asked_tag, force_fresh=force_fresh,
                                                  on_network=on_network, **known)
        else:
            answer = await self.service.ask(question, tag, force_fresh=force_fresh, on_network=on_network,
                                            about=args.get("about"), **known)
        if answer.search_entry_html and turn_id is not None:
            self._remember(turn_id, answer.search_entry_html)
        text = answer.text
        if answer.note_id and answer.from_memory and (opinion := tester.opinion(answer.note_id)):
            text += "\n" + opinion
        if seen is not None and answer.note_id:
            if answer.from_memory and answer.note_id in seen:
                text = SEEN.format(title=self._title(answer.note_id))
            seen.add(answer.note_id)
        if answer.research_id and not answer.is_error:
            text = f"[badanie {answer.research_id}]\n{text}"
        nothing_found = answer.extra.get("kind") == "empty"  # to wynik, nie awaria: nie ma czego ponawiać
        return ToolOutcome(_text(text), is_error=answer.is_error and not nothing_found)

    def _title(self, note_id: str) -> str:
        note = self.service.kb.get(note_id) if self.service.kb is not None else None
        return note.title if note is not None else note_id

    def _remember(self, turn_id: int, html: str) -> None:
        with self._lock:
            found = self._suggestions.setdefault(turn_id, [])
            if html not in found:
                found.append(html)
            self._suggestions.move_to_end(turn_id)
            while len(self._suggestions) > MAX_TURNS_KEPT:
                self._suggestions.popitem(last=False)

    def suggestions(self, turn_id: int) -> list[str]:
        """Widżety „Sugestie wyszukiwania” (HTML od Google) z danej tury, bez duplikatów."""
        with self._lock:
            return list(self._suggestions.get(turn_id, ()))

    def usage_snapshot(self) -> dict[str, Any]:
        return self.service.usage.snapshot()
