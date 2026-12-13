"""Kontrakty między modułami Supportera.

Moduły rozmawiają ze sobą tylko przez typy z tego pliku:

- ``eu4_supporter.game``    -> ``GameBridge``   (oczy i ręce: Tongs, pliki gry, zrzut ekranu)
- ``eu4_supporter.agent``   -> ``ModelClient``  (Claude) i ``Agent`` (pętla rozmowy)
- ``eu4_supporter.agent.events`` -> ``EventResolver`` (automatyczne decyzje w wydarzeniach)
- ``eu4_supporter.ui``      -> słucha ``SupporterEvent`` i woła ``AgentControl``

Wszystkie teksty przeznaczone dla gracza są po polsku i mieszczą się w jednej linijce,
chyba że pole mówi inaczej (np. ``answer_markdown``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Literal, Protocol, Union


# --------------------------------------------------------------------------- narzędzia

ToolKind = Literal["read", "act"]
"""read: niczego w grze nie zmienia. act: zmienia grę albo kamerę/widok gracza."""


@dataclass(frozen=True)
class ToolSpec:
    """Narzędzie wystawione modelowi (format Anthropic: name/description/input_schema)."""

    name: str
    description: str
    input_schema: dict[str, Any]
    kind: ToolKind


@dataclass
class ToolOutcome:
    """Wynik narzędzia gotowy do włożenia w blok ``tool_result``.

    ``content`` to lista bloków treści API Anthropic: ``{"type": "text", "text": ...}``
    i/lub ``{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": ...}}``.
    ``summary`` to jedna linijka po polsku do dziennika działań (tylko dla narzędzi ``act``),
    np. "Otworzyłem prowincję Kraków".
    """

    content: list[dict[str, Any]]
    is_error: bool = False
    summary: str = ""


# --------------------------------------------------------------------------- gra

GameStatusCode = Literal[
    "ok",            # gra działa, kampania wczytana, sterowanie włączone
    "menu",          # gra działa, ale gracz jest w menu (brak kampanii)
    "no_game",       # brak gry / brak potoku Tongs
    "no_input",      # Tongs działa, ale sterowanie (input = true) jest wyłączone
    "suspended",     # Anvil zawiesił Tongs (ironman/multiplayer bez zgody)
    "unsupported",   # wersja gry inna niż 1.37.5
]


@dataclass(frozen=True)
class GameStatus:
    code: GameStatusCode
    message_pl: str
    date: str | None = None          # data w grze, np. "1444.11.11"
    player_tag: str | None = None    # np. "POL"
    player_name: str | None = None   # np. "Polska"
    paused: bool | None = None


class GameBridge(Protocol):
    """Jedyny dostęp agenta do gry. Implementacja: ``eu4_supporter.game.bridge.TongsGameBridge``."""

    async def tool_specs(self) -> list[ToolSpec]:
        """Narzędzia dla modelu: wybrane narzędzia Tongs + własne (zrzut ekranu, pliki gry).
        Lista ma stałą kolejność (sortowana po nazwie), żeby nie psuć cache promptu."""

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        """Wywołuje narzędzie. Nigdy nie rzuca wyjątku za błąd gry: zwraca ``is_error=True``
        z czytelnym dla modelu opisem. Wyniki tekstowe dłuższe niż ~24 000 znaków przycina
        z dopiskiem, ile ucięto."""

    async def status(self) -> GameStatus:
        """Szybki stan gry (tongs_state + ustawienia Tongs). Nie rzuca wyjątków."""

    async def pause_for_agent(self) -> bool:
        """Pauzuje grę, jeśli biegnie. Zwraca True, gdy to Supporter ją zapauzował."""

    async def resume_after_agent(self) -> None:
        """Wznawia grę zapauzowaną przez ``pause_for_agent``."""

    async def stop_input(self) -> None:
        """Przerywa trwające oczekiwania Tongs i oddaje kursor graczowi (cancel + release)."""

    async def open_events(self) -> list[dict[str, Any]]:
        """Otwarte wydarzenia (wynik tongs_event_list: id, title, description, options...)."""

    async def choose_event(self, event_number: int, option_number: int) -> ToolOutcome:
        """Wybiera opcję wydarzenia (numeracja z ``open_events``, od 1)."""

    async def event_definition(self, event_id: str) -> str | None:
        """Tekst definicji wydarzenia z plików gry (events/*.txt), np. dla 'flavor_pol.5'."""


# --------------------------------------------------------------------------- model

@dataclass(frozen=True)
class Source:
    title: str
    url: str


@dataclass(frozen=True)
class ToolUse:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class ModelTurn:
    """Jedna odpowiedź modelu w pętli."""

    content: list[Any]               # bloki odpowiedzi, do dopisania do historii bez zmian
    stop_reason: str | None
    tool_uses: list[ToolUse]
    text: str                        # sklejony tekst odpowiedzi (bloki "text")
    sources: list[Source] = field(default_factory=list)  # z wyszukiwania w sieci


class ModelClient(Protocol):
    """Dostęp do Claude. Implementacja: ``eu4_supporter.agent.claude.ClaudeClient``."""

    async def stream_turn(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_progress: Callable[[str], None],
        on_text: Callable[[str], None],
    ) -> ModelTurn:
        """Jedno zapytanie strumieniowe (model rozmowy). ``on_progress`` dostaje krótkie
        notatki modelu między narzędziami, ``on_text`` fragmenty odpowiedzi."""

    async def decide_json(
        self, *, system: str, content: list[dict[str, Any]], schema: dict[str, Any]
    ) -> dict[str, Any]:
        """Szybka decyzja (model szybki, np. wybór opcji wydarzenia) zwracająca JSON
        zgodny ze ``schema``. Rzuca ``ModelError`` przy błędzie."""


class ModelError(Exception):
    """Błąd po stronie modelu/API. ``message_pl`` to jedna linijka dla gracza."""

    def __init__(self, message_pl: str, detail: str = "") -> None:
        super().__init__(detail or message_pl)
        self.message_pl = message_pl
        self.detail = detail


# --------------------------------------------------------------------------- zdarzenia dla UI

@dataclass(frozen=True)
class JournalEntry:
    """Jedna zmiana w grze wykonana przez Supportera."""

    at: datetime
    who: Literal["supporter", "auto"]     # auto = automatyczna decyzja w wydarzeniu
    text_pl: str                     # "Otworzyłem prowincję Kraków"
    game_date: str | None = None
    tool: str = ""


@dataclass(frozen=True)
class TurnStarted:
    turn_id: int
    question: str


@dataclass(frozen=True)
class Progress:
    turn_id: int
    text_pl: str                     # "Sprawdzam skarbiec…"


@dataclass(frozen=True)
class ActionDone:
    turn_id: int
    entry: JournalEntry


@dataclass(frozen=True)
class AnswerDelta:
    turn_id: int
    text: str                        # kolejny fragment odpowiedzi (markdown)


@dataclass(frozen=True)
class TurnFinished:
    turn_id: int
    answer_markdown: str
    sources: tuple[Source, ...] = ()
    actions: tuple[JournalEntry, ...] = ()


@dataclass(frozen=True)
class TurnFailed:
    turn_id: int
    message_pl: str                  # jedna linijka: co się stało i co zrobić
    detail: str = ""                 # do logu


@dataclass(frozen=True)
class TurnStopped:
    turn_id: int
    actions: tuple[JournalEntry, ...] = ()


@dataclass(frozen=True)
class EventDecided:
    """Automatyczna decyzja w wydarzeniu."""

    entry: JournalEntry
    event_title: str
    option_text: str
    reason_pl: str                   # "bo daje stabilność, a masz jej mało"


@dataclass(frozen=True)
class EventDecisionFailed:
    event_title: str
    message_pl: str


AppStatusCode = Literal["ready", "working", "no_key", "no_game", "menu", "no_input",
                        "suspended", "unsupported", "offline", "api_error"]


@dataclass(frozen=True)
class StatusChanged:
    code: AppStatusCode
    message_pl: str                  # jedna linijka: co zrobić
    game: GameStatus | None = None


SupporterEvent = Union[TurnStarted, Progress, ActionDone, AnswerDelta, TurnFinished, TurnFailed,
                  TurnStopped, EventDecided, EventDecisionFailed, StatusChanged]
EventSink = Callable[[SupporterEvent], None]
"""Odbiorca zdarzeń. Wywoływany z wątku agenta; UI sam przerzuca je do wątku Qt."""


class AgentControl(Protocol):
    """Co UI może zlecić rdzeniowi. Implementacja: ``eu4_supporter.runtime.SupporterRuntime``.
    Metody są bezpieczne do wołania z wątku Qt (nie blokują)."""

    def ask(self, text: str) -> None: ...
    def stop(self) -> None: ...
    def new_conversation(self) -> None: ...
    def set_auto_events(self, enabled: bool) -> None: ...
    def save_api_key(self, key: str) -> None: ...
    def retry_connection(self) -> None: ...
    def shutdown(self) -> None: ...


AsyncCallable = Callable[..., Awaitable[Any]]
