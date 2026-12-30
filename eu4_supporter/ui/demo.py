"""Tryb pokazowy: ``python -m eu4_supporter --demo`` — UI na atrapie rdzenia (bez gry i bez API).

``FakeControl`` spełnia ``AgentControl`` i wysyła zdarzenia ze skryptu z osobnego wątku, tak jak
prawdziwy rdzeń (UI musi je przerzucić do wątku Qt).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

from eu4_supporter.contracts import (
    ActionDone, AnswerDelta, GameStatus, JournalEntry, MemoryChanged, MemoryEntry, MemoryNote, Progress,
    ProposalClosed, ProposalShown, Source, Spoken, StatusChanged, SupporterEvent, TurnFailed, TurnFinished, TurnStarted,
    TurnStopped,
)

DEMO_BUSY_TEXT = "Supporter jeszcze pracuje. Poczekaj albo go zatrzymaj."

GAME_OK = GameStatus("ok", "Gra połączona.", "1444.11.11", "POL", "Polska", True)

CHOICE_STEPS = ("Czytam wydarzenie…", "Sprawdzam sytuację kraju…", "Sprawdzam w pamięci…")

CHOICE_ANSWER = (
    "Wybierz **Hire him as advisor**.\n\n"
    "- Dostajesz 100 punktów dyplomatycznych, a tych teraz brakuje Ci na idee.\n"
    "- Kosztuje dwa miesiące dochodu. Masz 214 dukatów, więc to udźwigniesz.\n\n"
    "**Ignore him** miałoby sens tylko tuż przed wojną, gdy liczy się każdy dukat. (z plików gry, moja ocena)"
)

GENERIC_ANSWER = (
    "Najpierw popraw relacje z Litwą i zbierz 100 pkt. dyplomatycznych na unię.\n\n"
    "Do tego czasu nie wypowiadaj wojny Zakonowi — przegrasz bez sojusznika. "
    "Szczegóły: [poradnik Polski](https://eu4.paradoxwikis.com/Poland)."
)

PROPOSAL_ANSWER = (
    "Nadam gildiom kupieckim przywilej **Land of Commerce**.\n\n"
    "Da Ci 1 punkt dyplomatyczny miesięcznie, a za te punkty kupujesz technologie i idee.\n\n"
    "Ziemia korony spadnie z 15% do 5%, więc prowincje będą z czasem oddawać Ci mniej."
)

PROPOSAL_LINES = (
    "Nadać gildiom kupieckim przywilej Land of Commerce: ziemia korony 15% → 5%",
    "Zatrudnić doradcę administracyjnego: Jan Judycki (15 dukatów, potem 1 co miesiąc)",
    "Ustawić utrzymanie armii: 0% → 100%",
    "Ogłosić rywalem: Krzyżacy (TEU)",
    "Włączyć edykt Encourage Development w stanie Kinai (utrzymanie stanu wzrośnie, nie do zdjęcia przez 12 miesięcy)",
)

MEMORY = (
    MemoryEntry("1", "Gracz chce unii personalnej z Litwą.", "1444.11.11"),
    MemoryEntry("2", "Gracz nie chce kolonii, stawia na podboje na lądzie.", "1445.2.3"),
    MemoryEntry("3", "Gracz woli krótkie wojny i pełny skarbiec.", "1446.5.8"),
)
PLAN = MemoryEntry("plan-1", "Wojna z Granadą, od 1447.9.1", plan=True)
MEMORY_NOTE = "Zapamiętałem: „Gracz woli krótkie wojny i pełny skarbiec.”"

SOURCES = (
    Source("Poland – Europa Universalis 4 Wiki", "https://eu4.paradoxwikis.com/Poland"),
    Source("Poland guide 1.37 – szybka unia z Litwą", "https://www.reddit.com/r/eu4/comments/abc/poland_guide"),
    Source("Forum: Commonwealth in 1.37", "https://forum.paradoxplaza.com/forum/threads/commonwealth.1/"),
)

SAMPLE_SUGGESTIONS_HTML = (
    '<style>.container{font-family:Roboto,Arial,sans-serif;background:#fff;border-radius:16px;padding:6px 8px}'
    '.chip{display:inline-block;border:1px solid #dadce0;border-radius:16px;padding:4px 10px;margin:2px;'
    'color:#5e5e5e;text-decoration:none;font-size:13px}</style>'
    '<div class="container"><span style="color:#5e5e5e;font-size:13px">Google</span> '
    '<a class="chip" href="https://www.google.com/search?q=eu4+poland+guide+1.37">eu4 poland guide 1.37</a>'
    '<a class="chip" href="https://www.google.com/search?q=eu4+commonwealth+union">eu4 commonwealth union</a>'
    '</div>'
)


def entry(text: str, game_date: str = "1444.11.11", who: str = "supporter") -> JournalEntry:
    return JournalEntry(at=datetime.now(), who=who, text_pl=text, game_date=game_date)  # type: ignore[arg-type]


class FakeControl:
    """Atrapa ``AgentControl`` dla trybu pokazowego i testów."""

    def __init__(self, sink: Callable[[SupporterEvent], None] | None = None, *, speed: float = 1.0,
                 start_status: str = "ready", threaded: bool = True) -> None:
        self.sink = sink or (lambda _e: None)
        self.speed = speed
        self.start_status = start_status
        self.threaded = threaded
        self.calls: list[tuple[str, object]] = []
        self._turn = 0
        self._busy = threading.Event()
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._suggestions: dict[int, list[str]] = {}
        self._proposal: int | None = None
        self._memory = MEMORY
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------------ AgentControl

    def start(self) -> None:
        if self.start_status == "no_key":
            self._emit(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć.", GAME_OK))
        elif self.start_status == "no_game":
            self._emit(StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."))
        else:
            self._emit(StatusChanged("ready", "Gotowy.", GAME_OK))
        self._emit(MemoryChanged(True, self._memory))

    def ask(self, text: str) -> None:
        self.calls.append(("ask", text))
        self._start(text, self._script)

    def approve(self, proposal_id: int) -> None:
        self.calls.append(("approve", proposal_id))
        self._start("Zrób to", self._carry_out)

    def decline(self, proposal_id: int) -> None:
        self.calls.append(("decline", proposal_id))
        self._close_proposal()

    def undo_memory(self, turn_id: int) -> None:
        self.calls.append(("undo_memory", turn_id))
        self._emit(MemoryNote(turn_id, "Cofnąłem, jest jak przedtem.", undo=False))

    def forget(self, entry_id: str) -> None:
        self.calls.append(("forget", entry_id))
        self._mark(entry_id, removed=True)

    def remember(self, entry_id: str) -> None:
        self.calls.append(("remember", entry_id))
        self._mark(entry_id, removed=False)

    def _mark(self, entry_id: str, removed: bool) -> None:
        self._memory = tuple(replace(e, removed=removed) if e.id == entry_id else e for e in self._memory)
        self._emit(MemoryChanged(True, self._memory))

    def _close_proposal(self) -> None:
        proposal, self._proposal = self._proposal, None
        if proposal is not None:
            self._emit(ProposalClosed(proposal))

    def _start(self, text: str, script: Callable[[int, str], None]) -> None:
        if self._busy.is_set():
            self._emit(StatusChanged("working", DEMO_BUSY_TEXT, GAME_OK))
            return
        with self._lock:
            self._turn += 1
            turn_id = self._turn
        self._busy.set()
        self._cancel.clear()
        self._run(lambda: self._play(turn_id, text, script))

    def stop(self) -> None:
        self.calls.append(("stop", None))
        self._cancel.set()

    def new_conversation(self) -> None:
        self.calls.append(("new_conversation", None))
        self._cancel.set()
        self._close_proposal()

    def save_api_key(self, key: str) -> None:
        self.calls.append(("save_api_key", len(key)))   # nigdy nie trzymamy samego klucza
        self._emit(StatusChanged("ready", "Gotowy.", GAME_OK))

    def retry_connection(self) -> None:
        self.calls.append(("retry_connection", None))
        self._run(lambda: (self._sleep(0.8), self._emit(StatusChanged("ready", "Gotowy.", GAME_OK))))

    def shutdown(self) -> None:
        self.calls.append(("shutdown", None))
        self._cancel.set()

    def search_suggestions(self, turn_id: int) -> list[str]:
        return list(self._suggestions.get(turn_id, ()))

    # ------------------------------------------------------------------ skrypt

    def _run(self, fn: Callable[[], object]) -> None:
        if not self.threaded:
            fn()
            return
        t = threading.Thread(target=fn, name="fake-core", daemon=True)
        self._threads.append(t)
        t.start()

    def _emit(self, event: SupporterEvent) -> None:
        self.sink(event)

    def _sleep(self, seconds: float) -> bool:
        """False, gdy przerwano (Zatrzymaj)."""
        if not self.threaded:
            return not self._cancel.is_set()
        return not self._cancel.wait(seconds / self.speed)

    def _script(self, turn_id: int, text: str) -> None:
        if "błąd" in text.lower():
            self._sleep(1.0)
            self._emit(TurnFailed(turn_id, "Brak połączenia z internetem. Spróbuj za chwilę.", "demo"))
            return
        proposes, choice = "ustaw" in text.lower(), "wybrać" in text or "wyborem" in text
        for progress in CHOICE_STEPS if choice else CHOICE_STEPS[:1]:
            self._emit(Progress(turn_id, progress))
            if not self._sleep(1.2):
                raise InterruptedError
        answer = PROPOSAL_ANSWER if proposes else CHOICE_ANSWER if choice else GENERIC_ANSWER
        self._emit(Progress(turn_id, "Szukam na wiki i forum…"))
        for i in range(0, len(answer), 24):
            self._emit(AnswerDelta(turn_id, answer[i:i + 24]))
            if not self._sleep(0.05):
                raise InterruptedError
        self._suggestions[turn_id] = [SAMPLE_SUGGESTIONS_HTML]
        self._emit(MemoryNote(turn_id, MEMORY_NOTE))
        if proposes:
            self._proposal = turn_id
            self._emit(ProposalShown(turn_id, PROPOSAL_LINES[:1]))
        self._emit(TurnFinished(turn_id, answer, SOURCES))

    def _carry_out(self, turn_id: int, _text: str) -> None:
        done = entry("Nadałem gildiom kupieckim przywilej Land of Commerce")
        self._emit(Progress(turn_id, PROPOSAL_LINES[0] + "…"))
        if not self._sleep(1.2):
            raise InterruptedError
        self._emit(ActionDone(turn_id, done))
        self._emit(Spoken(turn_id, "Zrobione."))
        self._emit(TurnFinished(turn_id, done.text_pl + ".", (), (done,)))

    def _play(self, turn_id: int, text: str, script: Callable[[int, str], None]) -> None:
        try:
            self._emit(TurnStarted(turn_id, text))
            self._close_proposal()   # zamyka ją i zgoda, i nowe pytanie, jak w rdzeniu
            self._emit(StatusChanged("working", "Sprawdzam w Twojej grze…", GAME_OK))
            script(turn_id, text)
        except InterruptedError:
            self._emit(TurnStopped(turn_id))
        finally:
            self._busy.clear()
            self._emit(StatusChanged("ready", "Gotowy.", GAME_OK))

    def join(self, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        for t in self._threads:
            t.join(max(0.0, deadline - time.monotonic()))
