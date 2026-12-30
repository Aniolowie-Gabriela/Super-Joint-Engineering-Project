"""Rdzeń Supportera w osobnym wątku z pętlą asyncio. UI woła metody ``AgentControl``,
a wyniki dostaje przez ``sink`` (z tego wątku; UI sam przerzuca je do wątku Qt)."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable, Coroutine
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from eu4_supporter import credentials
from eu4_supporter.agent.claude import ClaudeClient
from eu4_supporter.agent.loop import Agent
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.community.tools import CommunityTools
from eu4_supporter.config import Settings, data_dir, tester_mode
from eu4_supporter.contracts import (
    ActionDone, ConversationReset, GameBridge, GameStatus, SupporterEvent, ModelClient, StatusChanged,
    TurnFailed, TurnFinished, TurnStopped,
)
from eu4_supporter.knowledge.store import KnowledgeBase
from eu4_supporter.memory import CampaignMemory
from eu4_supporter.reddit.tools import RedditTools
from eu4_supporter import tester
from eu4_supporter.api_log import ApiLog
from eu4_supporter.talk_log import TalkLog

if TYPE_CHECKING:
    from eu4_supporter.game.input_guard import InputGuard

log = logging.getLogger("eu4_supporter.runtime")

STATUS_POLL_SECONDS = 3.0

READY_TEXT = "Gotowy. Zapytaj, co wybrać."
WORKING_TEXT = "Sprawdzam w Twojej grze…"
"""Supporter mówi o sobie w rodzaju męskim; teksty jak w ``ui/texts.py`` (READY, WORKING)."""
NO_KEY_TEXT = "Wklej klucz Claude, żeby zacząć."
BUSY_TEXT = "Supporter jeszcze pracuje. Poczekaj albo go zatrzymaj."


class SupporterRuntime:
    """Implementacja ``AgentControl``."""

    def __init__(
        self,
        sink: Callable[[SupporterEvent], None],
        *,
        bridge_factory: Callable[[], GameBridge] | None = None,
        model_factory: Callable[[str | None], ModelClient] | None = None,
        settings: Settings | None = None,
        knowledge_factory: Callable[[], KnowledgeBase | None] | None = None,
        reddit_factory: Callable[[], RedditTools | None] | None = None,
        community_factory: Callable[[KnowledgeBase | None], CommunityTools | None] | None = None,
        input_guard: InputGuard | None = None,
        memory: CampaignMemory | None = None,
    ) -> None:
        self._ui_sink = sink
        self.memory = memory or CampaignMemory(self._emit)
        self._talks = TalkLog(SYSTEM_PROMPT, self._notes_used)
        self._bridge_factory = bridge_factory or _default_bridge
        self._model_factory = model_factory or (
            lambda key: ClaudeClient(api_key=key, api_log=ApiLog() if tester_mode() else None))
        self.settings = settings or Settings.load()
        self._knowledge_factory = knowledge_factory or _default_knowledge
        self._reddit_factory = reddit_factory or RedditTools.from_saved
        self._community_factory = community_factory or CommunityTools.from_saved
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="supporter-core", daemon=True)
        self._ready = threading.Event()
        self._turn_task: asyncio.Task | None = None
        self._turn_counter = 0
        self._last_status: tuple[str, str] | None = None
        self._last_game: GameStatus | None = None
        self.bridge: GameBridge | None = None
        self.model: ModelClient | None = None
        self.agent: Agent | None = None
        self.knowledge: KnowledgeBase | None = None
        self.reddit: RedditTools | None = None
        self.community: CommunityTools | None = None
        self._background: list[asyncio.Task] = []
        # Blokada prawdziwej myszy na czas kliknięć procedur: wspólna dla prawdziwej gry (procedury
        # mostu jej używają), bez niej przy atrapie mostu (testy nigdy nie zakładają haka myszy).
        if input_guard is None and bridge_factory is None:
            from eu4_supporter.game.input_guard import shared  # jak _default_bridge: pakiet gry dopiero tu
            input_guard = shared()
        self.input_guard = input_guard

    # ------------------------------------------------------------------ cykl życia

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(timeout=10)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._setup())
        self._ready.set()
        self._loop.run_forever()

    async def _setup(self) -> None:
        self.bridge = self._bridge_factory()
        if self.input_guard is not None:
            self.input_guard.enable()
        try:
            self.knowledge = self._knowledge_factory()
        except Exception:  # noqa: BLE001 - bez notatek Supporter dalej działa
            log.exception("Nie udało się otworzyć notatek wiedzy")
            self.knowledge = None
        try:
            # Narzędzia Reddita tylko z zapisanymi danymi aplikacji; nowe dane działają po restarcie.
            self.reddit = self._reddit_factory()
        except Exception:  # noqa: BLE001 - bez Reddita Supporter dalej działa (wiki, forum)
            log.exception("Nie udało się przygotować Reddita")
            self.reddit = None
        try:
            # Rady graczy (Gemini/OpenAI) tylko z zapisanym kluczem; nowy klucz działa po restarcie.
            self.community = self._community_factory(self.knowledge)
        except Exception:  # noqa: BLE001 - bez rad graczy Supporter dalej działa
            log.exception("Nie udało się przygotować rad graczy")
            self.community = None
        self._build_model()
        self._background.append(asyncio.create_task(self._watch_status()))
        self._background.append(asyncio.create_task(self._warm_up()))

    async def _warm_up(self) -> None:
        """Pierwsze pytanie nie czeka na spis wydarzeń z plików gry (na zimnym dysku kilka sekund)."""
        warm = getattr(self.bridge, "warm_up", None)
        if warm is None:
            return
        try:
            await warm()
        except Exception:  # noqa: BLE001 - to tylko przyspieszenie; przy pytaniu i tak policzy się od nowa
            log.exception("Przygotowanie plików gry nie powiodło się")

    def _build_model(self) -> None:
        key = credentials.load_api_key()
        if key is None and not credentials.has_cli_login():
            self.model = None
        else:
            self.model = self._model_factory(key)
        if self.model is None:
            self.agent = None
            return
        self.agent = Agent(self.bridge, self.model, self._emit, knowledge=self.knowledge, reddit=self.reddit,
                           community=self.community, on_tool=self._talks.tool, on_note=self._talks.note,
                           memory=self.memory)

    def _call(self, fn: Callable[[], Any]) -> None:
        if not self._loop.is_closed():
            self._loop.call_soon_threadsafe(fn)

    # ------------------------------------------------------------------ AgentControl

    def ask(self, text: str) -> None:
        text = text.strip()
        if text:
            self._call(lambda: self._start_turn(text))

    def stop(self) -> None:
        def apply() -> None:
            self._stop_turn()
            if self.agent and self.agent.proposal and not self.agent.busy:
                self.agent.decline(self.agent.proposal.id)   # „stop” przy czekającej propozycji znaczy „nie”
        self._call(apply)

    def _notes_used(self) -> set[str]:
        notes = self.agent.knowledge if self.agent is not None else None
        return notes.opened if notes is not None else set()

    def new_conversation(self) -> None:
        tester.record("new_conversation")
        def reset() -> None:
            self._stop_turn()
            if self.agent:
                self.agent.reset()
        self._call(reset)

    def save_api_key(self, key: str) -> None:
        def apply() -> None:
            credentials.save_api_key(key)
            if self.agent:
                self._stop_turn()
                self.agent.reset()   # czekająca propozycja i streszczanie w tle nie mogą zostać po starej rozmowie
            self._build_model()
            self._last_status = None
            self._background.append(asyncio.create_task(self._refresh_status()))
        self._call(apply)

    def approve(self, proposal_id: int) -> None:
        self._call(lambda: self._start(lambda agent, turn_id: agent.carry_out(turn_id, proposal_id)))

    def decline(self, proposal_id: int) -> None:
        self._call(lambda: self.agent.decline(proposal_id) if self.agent else None)

    def undo_memory(self, turn_id: int) -> None:
        self._call(lambda: self.memory.undo(turn_id))

    def forget(self, entry_id: str) -> None:
        self._call(lambda: self.memory.forget(entry_id))

    def remember(self, entry_id: str) -> None:
        self._call(lambda: self.memory.remember(entry_id))

    def retry_connection(self) -> None:
        def apply() -> None:
            self._last_status = None
            self._background.append(asyncio.create_task(self._refresh_status()))
        self._call(apply)

    # ------------------------------------------------------------------ rady graczy (dla UI, bez zmiany kontraktu)

    def search_suggestions(self, turn_id: int) -> list[str]:
        """Widżety „Sugestie wyszukiwania” Google (HTML) z tury ``turn_id``. Warunki Google każą
        pokazać je obok odpowiedzi, która korzystała z rad graczy (docs/ux-spec.raw.md, p. 9).
        Można wołać z wątku UI."""
        return self.community.suggestions(turn_id) if self.community is not None else []

    def community_usage(self) -> dict[str, Any]:
        """Liczniki wyszukiwań Google (dziś, miesiąc, tokeny, szacunek USD, limity). Wątek UI też może."""
        if self.community is not None:
            return self.community.usage_snapshot()
        from eu4_supporter.community.service import default_usage
        return default_usage().snapshot()

    def shutdown(self) -> None:
        if self.input_guard is not None:
            self.input_guard.shutdown()  # najpierw mysz wolna i wątek haka zamknięty
        if self._loop.is_closed() or not self._thread.is_alive():
            return
        future = asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)
        try:
            future.result(timeout=5)
        except Exception:  # noqa: BLE001
            log.exception("Zamykanie rdzenia nie powiodło się")
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)

    async def _shutdown(self) -> None:
        self._stop_turn()
        if self._turn_task:
            await asyncio.gather(self._turn_task, return_exceptions=True)
        if self.agent:
            self.agent.reset()   # razem ze streszczaniem w tle
        self.memory.keep_date()
        for task in self._background:
            task.cancel()
        await asyncio.gather(*self._background, return_exceptions=True)
        close = getattr(self.model, "close", None)
        if close:
            await close()
        if self.reddit is not None:
            await self.reddit.aclose()

    # ------------------------------------------------------------------ tury

    def _start_turn(self, text: str) -> None:
        self._start(lambda agent, turn_id: agent.ask(turn_id, text))

    def _start(self, work: Callable[[Agent, int], Coroutine[Any, Any, None]]) -> None:
        """Pytanie albo wykonanie zmiany w grze: zawsze tylko jedno naraz."""
        if self._turn_task and not self._turn_task.done():
            self._emit(StatusChanged("working", BUSY_TEXT, self._last_game))
            return
        if self.agent is None:
            self._turn_counter += 1
            self._emit(TurnFailed(self._turn_counter, NO_KEY_TEXT))
            return
        self._turn_counter += 1
        self._turn_task = asyncio.create_task(work(self.agent, self._turn_counter))
        self._turn_task.add_done_callback(lambda _t: self._after_turn())
        self._emit_status("working", WORKING_TEXT, self._last_game)

    def _stop_turn(self) -> None:
        # drugie przerwanie urwałoby sprzątanie po pierwszym: bez raportu, co już zmienił, i z zepsutą rozmową
        if self._turn_task and not self._turn_task.done() and not self._turn_task.cancelling():
            self._turn_task.cancel()

    def _after_turn(self) -> None:
        self._last_status = None
        self._background.append(asyncio.create_task(self._refresh_status()))

    # ------------------------------------------------------------------ status

    async def _watch_status(self) -> None:
        while True:
            await self._refresh_status()
            await asyncio.sleep(STATUS_POLL_SECONDS)

    async def _refresh_status(self) -> None:
        try:
            game = await self.bridge.status()
        except Exception:  # noqa: BLE001
            log.exception("Odczyt stanu gry nie powiódł się")
            return
        self._last_game = game
        if self.agent:
            await self.agent.follow_campaign(game)
            await self.agent.look(game)
        if self.agent and self.agent.busy:
            self._emit_status("working", WORKING_TEXT, game)
        elif self.model is None:
            self._emit_status("no_key", NO_KEY_TEXT, game)
        elif game.code != "ok":
            self._emit_status(game.code, game.message_pl, game)
        else:
            self._emit_status("ready", READY_TEXT, game)

    def _emit_status(self, code: str, message: str, game: GameStatus | None) -> None:
        key = (code, message, game.date if game else None)
        if key == self._last_status:
            return
        self._last_status = key
        self._emit(StatusChanged(code, message, game))  # type: ignore[arg-type]

    # ------------------------------------------------------------------ zdarzenia

    def _emit(self, event: SupporterEvent) -> None:
        if isinstance(event, ActionDone):
            _append_journal(event)
        if isinstance(event, ConversationReset):
            tester.record("other_campaign")   # powtórka musi wiedzieć, gdzie program sam zaczął od nowa
        self._talks.event(event, self._last_game)
        try:
            self._ui_sink(event)
        except Exception:  # noqa: BLE001
            log.exception("UI nie przyjęło zdarzenia %s", type(event).__name__)
        if isinstance(event, (TurnFinished, TurnFailed, TurnStopped)):
            log.info("tura zakończona: %s", type(event).__name__)


def _default_bridge() -> GameBridge:
    from eu4_supporter.game.bridge import TongsGameBridge
    return TongsGameBridge()


def _default_knowledge() -> KnowledgeBase:
    """Notatki: wbudowane z repo + własne w %LOCALAPPDATA%\\EU4 Supporter\\wiedza."""
    return KnowledgeBase.open_default()


def _append_journal(event: ActionDone) -> None:
    """Trwały dziennik zmian w grze (%LOCALAPPDATA%\\EU4 Supporter\\dziennik.jsonl)."""
    entry = event.entry
    record = {**asdict(entry), "at": entry.at.isoformat()}
    try:
        with (data_dir() / "dziennik.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("Nie można zapisać dziennika")
