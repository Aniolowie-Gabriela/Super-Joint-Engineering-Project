"""Kontrakty między modułami Supportera.

Moduły rozmawiają ze sobą tylko przez typy z tego pliku:

- ``eu4_supporter.game``    -> ``GameBridge``   (oczy i ręce: Tongs, pliki gry, zrzut ekranu)
- ``eu4_supporter.agent``   -> ``ModelClient``  (Claude) i ``Agent`` (pętla rozmowy)
- ``eu4_supporter.ui``      -> słucha ``SupporterEvent`` i woła ``AgentControl``

Wszystkie teksty przeznaczone dla gracza są po polsku i mieszczą się w jednej linijce,
chyba że pole mówi inaczej (np. ``answer_markdown``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, Literal, Protocol, Union


# --------------------------------------------------------------------------- narzędzia

ToolKind = Literal["read", "act", "propose"]
"""read: niczego w grze nie zmienia. act: zmienia grę albo kamerę/widok gracza. propose: zmieniłoby grę, więc
model może to tylko zaproponować: ``GameBridge.plan`` zapisuje wywołanie, a ``perform`` uruchamia je dopiero
po zgodzie gracza."""

Changed = Literal["no", "yes", "unknown"]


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
    ``summary`` to jedna linijka po polsku do dziennika działań (tylko dla narzędzi, które zmieniają grę),
    np. "Otworzyłem prowincję Kraków".
    ``changed`` mówi, czy gra się zmieniła (tylko ``GameBridge.perform``). To nie to samo co ``is_error``:
    "unknown" znaczy, że kliknięcie zgody poszło, ale skutku nie widać.
    ``values``: pola stanu kraju, które ten odczyt podał (nazwy z ``state.FIELDS``), do historii kampanii.
    """

    content: list[dict[str, Any]]
    is_error: bool = False
    summary: str = ""
    changed: Changed = "no"
    values: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PlannedCall:
    """Jedna zmiana w grze, na którą gracz ma się zgodzić. Opis układa kod z odczytów gry, nigdy model."""

    tool: str
    args_json: str                   # dokładne argumenty (JSON); tekst, bo po pokazaniu graczowi nic ich nie zmienia
    key: str                         # czego dotyczy, np. "advisor:adm"; druga propozycja o tym samym zastępuje pierwszą
    line_pl: str                     # "Zatrudnić doradcę administracyjnego: Jan Judycki (15 dukatów, potem 1 co miesiąc)"
    spoken_pl: str                   # to samo krócej, do przeczytania na głos
    expect: tuple[tuple[str, str], ...] = ()   # co gracz widział (cena, kto tam siedzi); ``perform`` sprawdza to od nowa


@dataclass(frozen=True)
class Proposal:
    """Zmiany czekające na zgodę gracza. Żyje w wątku agenta; okno zna tylko numer i gotowe zdania."""

    id: int                          # numer tury, w której powstała
    calls: tuple[PlannedCall, ...]
    run: str | None
    player_tag: str | None
    made_at: float                   # time.monotonic()
    plain_yes: bool = True           # False: w odpowiedzi było też inne pytanie, więc samo „tak” nie wystarcza
    date: str | None = None          # w grze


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
    run: str | None = None           # jedna ciągła gra: zmienia się po każdym wczytaniu i starcie EU4


class GameBridge(Protocol):
    """Jedyny dostęp agenta do gry. Implementacja: ``eu4_supporter.game.bridge.TongsGameBridge``."""

    async def tool_specs(self) -> list[ToolSpec]:
        """Narzędzia dla modelu: wybrane narzędzia Tongs + własne (zrzut ekranu, pliki gry).
        Lista ma stałą kolejność (sortowana po nazwie), żeby nie psuć cache promptu."""

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        """Wywołuje narzędzie. Nigdy nie rzuca wyjątku za błąd gry: zwraca ``is_error=True``
        z czytelnym dla modelu opisem. Wyniki tekstowe dłuższe niż ~24 000 znaków przycina
        z dopiskiem, ile ucięto. Narzędzia ``propose`` odrzuca: te idą przez ``plan`` i ``perform``."""

    async def plan(self, name: str, args: dict[str, Any]) -> PlannedCall | ToolOutcome:
        """Przygotowuje zmianę do pokazania graczowi. Niczego nie klika i niczego nie czyta z gry na nowo:
        bierze liczby z ostatniego odczytu. Gdy czegoś brakuje, zwraca ``ToolOutcome`` z ``is_error``
        i wskazówką dla modelu, co najpierw przeczytać."""

    async def perform(self, call: PlannedCall) -> ToolOutcome:
        """Jedyna droga do zmiany w grze; wołana tylko po zgodzie gracza. Sprawdza od nowa to, co gracz
        widział (``expect``), i odmawia, gdy coś się zmieniło. Nie rzuca wyjątków poza przerwaniem."""

    async def status(self) -> GameStatus:
        """Szybki stan gry (tongs_state + ustawienia Tongs). Nie rzuca wyjątków."""

    async def state(self, whole: bool) -> ToolOutcome:
        """Stan kraju doklejany do każdego pytania. Bez ``whole`` tylko to, co widać bez otwierania okien (ułamek
        sekundy); ``whole`` to pełny ``game_country_overview``. Nie rzuca wyjątków."""

    async def glance(self, truces: Sequence[str] = ()) -> ToolOutcome:
        """Górny pasek, przypomnienia gry i wojny między pytaniami, tylko w ``values``; ``rozejm TAG``: „tak” albo „nie”.
        Niczego nie otwiera i nie rusza myszy. Nie rzuca wyjątków."""

    async def pause_for_agent(self) -> bool:
        """Pauzuje grę, jeśli biegnie. Zwraca True, gdy to Supporter ją zapauzował."""

    async def resume_after_agent(self) -> None:
        """Wznawia grę zapauzowaną przez ``pause_for_agent``."""

    async def stop_input(self) -> None:
        """Przerywa trwające oczekiwania Tongs i oddaje kursor graczowi (cancel + release)."""

    async def open_events(self) -> list[dict[str, Any]]:
        """Otwarte wydarzenia (wynik tongs_event_list: id, title, description, options...)."""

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
    context_tokens: int = 0          # ile tokenów ma rozmowa po tej odpowiedzi (0: nie wiadomo)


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

    async def compact(
        self, *, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> list[Any] | None:
        """Streszcza całą rozmowę. Zwraca bloki, które zastępują ``messages``, albo None, gdy się nie udało."""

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
class Spoken:
    """Co przeczytać graczowi na głos; najwyżej raz na turę, zwykle zanim skończy się odpowiedź."""

    turn_id: int
    text: str                        # zwykły tekst, jedno albo dwa zdania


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
    message_pl: str = ""             # co zostało zrobione, a co nie, gdy gracz przerwał zmiany w grze


@dataclass(frozen=True)
class ProposalShown:
    """Czekam na zgodę gracza. Przychodzi tuż przed ``TurnFinished`` tej samej tury. Drugi raz z tym samym
    ``id``: zmieniło się tylko ``note`` (np. "Zatrzymaj grę spacją i kliknij jeszcze raz.")."""

    id: int
    lines: tuple[str, ...]           # po jednej na zmianę; pokazać w całości, bez skracania
    plain_yes: bool = True           # False: w odpowiedzi było inne pytanie, więc samo „tak” nie wystarczy
    note: str = ""


@dataclass(frozen=True)
class ProposalClosed:
    """Propozycja nie czeka już na zgodę (zgoda, odmowa, nowe pytanie, inna kampania)."""

    id: int
    message_pl: str = ""             # powód do pokazania graczowi; pusty: nic nie mówić


@dataclass(frozen=True)
class MemoryEntry:
    """Jedno ustalenie z graczem w tej kampanii albo plan, o którym program przypomni."""

    id: str                          # stały numer w kampanii, nigdy pozycja na liście
    text_pl: str                     # "Gracz nie chce kolonii, stawia na podboje na lądzie."
    game_date: str | None = None
    removed: bool = False            # gracz właśnie usunął; „Cofnij” przywraca
    plan: bool = False


@dataclass(frozen=True)
class MemoryNote:
    """Supporter coś zapamiętał albo zapomniał w tej turze. Przychodzi po zapisie na dysk, przed ``TurnFinished``.
    Drugi raz dla tej samej tury (po „Cofnij”) zastępuje poprzednie zdanie."""

    turn_id: int
    text_pl: str                     # gotowe zdanie, okno pokazuje je bez zmian
    undo: bool = True                # False: nie ma czego cofnąć


@dataclass(frozen=True)
class MemoryChanged:
    """Cała lista ustaleń tej kampanii. ``known`` False: nie widzę kampanii."""

    known: bool
    entries: tuple[MemoryEntry, ...] = ()
    problem_pl: str = ""             # "Nie mogę tego zapisać. Spróbuj jeszcze raz."


@dataclass(frozen=True)
class Reminder:
    """Program sam coś przypomina między pytaniami: spełnił się plan z terminem albo zaraz coś przepadnie."""

    text_pl: str                     # gotowe zdania, do pokazania i przeczytania na głos


@dataclass(frozen=True)
class ConversationReset:
    """Rdzeń sam zaczął nową rozmowę (gracz wczytał inną kampanię)."""

    message_pl: str


AppStatusCode = Literal["ready", "working", "no_key", "no_game", "menu", "no_input",
                        "suspended", "unsupported", "offline", "api_error"]


@dataclass(frozen=True)
class StatusChanged:
    code: AppStatusCode
    message_pl: str                  # jedna linijka: co zrobić
    game: GameStatus | None = None


SupporterEvent = Union[TurnStarted, Progress, ActionDone, AnswerDelta, Spoken, TurnFinished, TurnFailed,
                  TurnStopped, StatusChanged, ProposalShown, ProposalClosed, MemoryNote, MemoryChanged,
                  ConversationReset, Reminder]
EventSink = Callable[[SupporterEvent], None]
"""Odbiorca zdarzeń. Wywoływany z wątku agenta; UI sam przerzuca je do wątku Qt."""


class AgentControl(Protocol):
    """Co UI może zlecić rdzeniowi. Implementacja: ``eu4_supporter.runtime.SupporterRuntime``.
    Metody są bezpieczne do wołania z wątku Qt (nie blokują)."""

    def ask(self, text: str) -> None: ...
    def stop(self) -> None: ...
    def new_conversation(self) -> None: ...
    def save_api_key(self, key: str) -> None: ...
    def retry_connection(self) -> None: ...
    def approve(self, proposal_id: int) -> None:
        """Gracz zgodził się na propozycję. Dalej jak przy pytaniu: TurnStarted, Progress, ActionDone, TurnFinished."""
    def decline(self, proposal_id: int) -> None: ...
    def undo_memory(self, turn_id: int) -> None: ...
    def forget(self, entry_id: str) -> None: ...
    def remember(self, entry_id: str) -> None:
        """Przywraca wpis usunięty przez ``forget``."""
    def shutdown(self) -> None: ...


AsyncCallable = Callable[..., Awaitable[Any]]
