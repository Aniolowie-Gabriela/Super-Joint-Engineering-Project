"""Rdzeń Supportera w osobnym wątku z pętlą asyncio. UI woła metody ``AgentControl``,
a wyniki dostaje przez ``sink`` (z tego wątku; UI sam przerzuca je do wątku Qt)."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Any

from eu4_supporter import credentials
from eu4_supporter.agent.claude import ClaudeClient
from eu4_supporter.agent.events import EventResolver
from eu4_supporter.agent.loop import Agent
from eu4_supporter.community.tools import CommunityTools
from eu4_supporter.config import Settings, data_dir
from eu4_supporter.contracts import (
    ActionDone, EventDecided, GameBridge, GameStatus, SupporterEvent, ModelClient, StatusChanged,
    TurnFailed, TurnFinished, TurnStopped,
)
from eu4_supporter.knowledge.store import KnowledgeBase
from eu4_supporter.rag.tools import RagTools
from eu4_supporter.reddit.tools import RedditTools

if TYPE_CHECKING:
    from eu4_supporter.game.input_guard import InputGuard

log = logging.getLogger("eu4_supporter.runtime")

STATUS_POLL_SECONDS = 3.0

READY_TEXT = "Gotowy. Napisz, co mam zrobić."
WORKING_TEXT = "Pracuję w Twojej grze…"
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
        rag_factory: Callable[[], RagTools | None] | None = None,
        input_guard: InputGuard | None = None,
    ) -> None:
        self._ui_sink = sink
        self._bridge_factory = bridge_factory or _default_bridge
        self._model_factory = model_factory or (lambda key: ClaudeClient(api_key=key))
        self.settings = settings or Settings.load()
        self._knowledge_factory = knowledge_factory or _default_knowledge
        self._reddit_factory = reddit_factory or RedditTools.from_saved
        self._community_factory = community_factory or CommunityTools.from_saved
        # Baza plików gry jak blokada myszy: domyślnie przy prawdziwej grze, przy atrapie mostu (testy)
        # tylko wstrzyknięta, żeby testy nie szukały bazy na dysku.
        if rag_factory is None:
            rag_factory = _default_rag if bridge_factory is None else (lambda: None)
        self._rag_factory = rag_factory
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
        self.resolver: EventResolver | None = None
        self.knowledge: KnowledgeBase | None = None
        self.reddit: RedditTools | None = None
        self.community: CommunityTools | None = None
        self.rag: RagTools | None = None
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
        try:
            # Baza plików gry tylko dla wersji zainstalowanej gry; nowa baza działa po restarcie.
            self.rag = self._rag_factory()
        except Exception:  # noqa: BLE001 - bez bazy Supporter dalej czyta pliki gry wprost
            log.exception("Nie udało się otworzyć bazy plików gry")
            self.rag = None
        self._build_model()
        self._background.append(asyncio.create_task(self._watch_status()))

    def _build_model(self) -> None:
        key = credentials.load_api_key()
        if key is None and not credentials.has_cli_login():
            self.model = None
        else:
            self.model = self._model_factory(key)
        if self.resolver is not None:
            self.resolver.set_enabled(False)
        for task in self._background[1:]:
            task.cancel()
        del self._background[1:]
        if self.model is None:
            self.agent = None
            self.resolver = None
            return
        self.agent = Agent(self.bridge, self.model, self._emit, knowledge=self.knowledge, reddit=self.reddit,
                           community=self.community, rag=self.rag)
        self.resolver = EventResolver(
            self.bridge, self.model, self._emit, is_agent_busy=lambda: bool(self.agent and self.agent.busy)
        )
        self.resolver.set_enabled(self.settings.auto_events)
        self._background.append(asyncio.create_task(self.resolver.run()))

    def _call(self, fn: Callable[[], Any]) -> None:
        if not self._loop.is_closed():
            self._loop.call_soon_threadsafe(fn)

    # ------------------------------------------------------------------ AgentControl

    def ask(self, text: str) -> None:
        text = text.strip()
        if text:
            self._call(lambda: self._start_turn(text))

    def stop(self) -> None:
        self._call(self._stop_turn)

    def new_conversation(self) -> None:
        def reset() -> None:
            self._stop_turn()
            if self.agent:
                self.agent.reset()
        self._call(reset)

    def set_auto_events(self, enabled: bool) -> None:
        def apply() -> None:
            self.settings.auto_events = enabled
            self.settings.save()
            if self.resolver:
                self.resolver.set_enabled(enabled)
        self._call(apply)

    def save_api_key(self, key: str) -> None:
        def apply() -> None:
            credentials.save_api_key(key)
            self._build_model()
            self._last_status = None
            self._background.append(asyncio.create_task(self._refresh_status()))
        self._call(apply)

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
        if self._turn_task and not self._turn_task.done():
            self._emit(StatusChanged("working", BUSY_TEXT, self._last_game))
            return
        if self.agent is None:
            self._turn_counter += 1
            self._emit(TurnFailed(self._turn_counter, NO_KEY_TEXT))
            return
        self._turn_counter += 1
        self._turn_task = asyncio.create_task(self.agent.ask(self._turn_counter, text))
        self._turn_task.add_done_callback(lambda _t: self._after_turn())
        self._emit_status("working", WORKING_TEXT, self._last_game)

    def _stop_turn(self) -> None:
        if self._turn_task and not self._turn_task.done():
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
        if isinstance(event, (ActionDone, EventDecided)):
            _append_journal(event)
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


def _default_rag() -> RagTools | None:
    """Baza RAG z plików gry (folder danych Supportera albo repo); ``None``, gdy jej nie ma."""
    from eu4_supporter.rag.index import RagIndex
    index = RagIndex.try_open()
    return RagTools(index) if index is not None else None


def _append_journal(event: ActionDone | EventDecided) -> None:
    """Trwały dziennik zmian w grze (%LOCALAPPDATA%\\EU4 Supporter\\dziennik.jsonl)."""
    entry = event.entry
    record = {**asdict(entry), "at": entry.at.isoformat()}
    if isinstance(event, EventDecided):
        record["reason_pl"] = event.reason_pl
    try:
        with (data_dir() / "dziennik.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("Nie można zapisać dziennika")
