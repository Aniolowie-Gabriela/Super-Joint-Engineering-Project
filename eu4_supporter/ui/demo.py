"""Tryb pokazowy: ``python -m eu4_supporter --demo`` — UI na atrapie rdzenia (bez gry i bez API).

``FakeControl`` spełnia ``AgentControl`` i wysyła zdarzenia ze skryptu z osobnego wątku, tak jak
prawdziwy rdzeń (UI musi je przerzucić do wątku Qt).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime

from eu4_supporter.contracts import (
    ActionDone, AnswerDelta, EventDecided, GameStatus, JournalEntry, Progress, Source, StatusChanged, SupporterEvent,
    TurnFailed, TurnFinished, TurnStarted, TurnStopped,
)

DEMO_BUSY_TEXT = "Supporter jeszcze pracuje. Poczekaj albo go zatrzymaj."

GAME_OK = GameStatus("ok", "Gra połączona.", "1444.11.11", "POL", "Polska", True)

SETUP_STEPS = [
    ("Sprawdzam skarbiec…", "Ustawiłem alerty: bunty, długi, wojna"),
    ("Szukam rywali…", "Wybrałem rywali: Zakon Krzyżacki, Moskwa, Węgry"),
    ("Przeglądam doradców…", "Zatrudniłem doradcę: dyplomatę 2★"),
    ("Sprawdzam Sejm…", "Otworzyłem Sejm i wybrałem „Wzmocnij szlachtę”"),
    ("Ustawiam stany…", "Dałem przywilej szlachcie: Szlachta w wojsku"),
    ("Liczę budżet…", "Obniżyłem utrzymanie floty do 50%"),
]

SETUP_ANSWER = (
    "Ustawiłem kraj na start — możesz grać.\n\n"
    "- **Rywale:** Zakon, Moskwa, Węgry (dają moc za rywalizację i pasują do ekspansji).\n"
    "- **Doradca:** dyplomata 2★, bo masz mało ludzi do anektowania Litwy.\n"
    "- **Sejm:** „Wzmocnij szlachtę” — tani i daje stabilność.\n"
    "- **Budżet:** flota na 50%, oszczędzasz 0,8 dukata miesięcznie.\n\n"
    "Następny krok: popraw relacje z Litwą przed unią."
)

GENERIC_ANSWER = (
    "Najpierw popraw relacje z Litwą i zbierz 100 pkt. dyplomatycznych na unię.\n\n"
    "Do tego czasu nie wypowiadaj wojny Zakonowi — przegrasz bez sojusznika. "
    "Szczegóły: [poradnik Polski](https://eu4.paradoxwikis.com/Poland)."
)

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
        self.auto_events = False
        self._turn = 0
        self._busy = threading.Event()
        self._cancel = threading.Event()
        self._lock = threading.Lock()
        self._suggestions: dict[int, list[str]] = {}
        self._threads: list[threading.Thread] = []

    # ------------------------------------------------------------------ AgentControl

    def start(self) -> None:
        if self.start_status == "no_key":
            self._emit(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć.", GAME_OK))
        elif self.start_status == "no_game":
            self._emit(StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."))
        else:
            self._emit(StatusChanged("ready", "Gotowy.", GAME_OK))

    def ask(self, text: str) -> None:
        self.calls.append(("ask", text))
        if self._busy.is_set():
            self._emit(StatusChanged("working", DEMO_BUSY_TEXT, GAME_OK))
            return
        with self._lock:
            self._turn += 1
            turn_id = self._turn
        self._busy.set()
        self._cancel.clear()
        self._run(lambda: self._script(turn_id, text))

    def stop(self) -> None:
        self.calls.append(("stop", None))
        self._cancel.set()

    def new_conversation(self) -> None:
        self.calls.append(("new_conversation", None))
        self._cancel.set()

    def set_auto_events(self, enabled: bool) -> None:
        self.calls.append(("set_auto_events", enabled))
        self.auto_events = enabled
        if enabled and self.threaded:
            self._run(self._event_script)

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
        actions: list[JournalEntry] = []
        try:
            self._emit(TurnStarted(turn_id, text))
            self._emit(StatusChanged("working", "Pracuję w Twojej grze…", GAME_OK))
            if "błąd" in text.lower():
                self._sleep(1.0)
                self._emit(TurnFailed(turn_id, "Brak połączenia z internetem. Spróbuj za chwilę.", "demo"))
                return
            steps = SETUP_STEPS if text.startswith("Ustaw mój kraj") else SETUP_STEPS[:1]
            for progress, action in steps:
                self._emit(Progress(turn_id, progress))
                if not self._sleep(1.2):
                    raise InterruptedError
                if text.startswith("Ustaw mój kraj"):
                    e = entry(action)
                    actions.append(e)
                    self._emit(ActionDone(turn_id, e))
                    if not self._sleep(0.6):
                        raise InterruptedError
            answer = SETUP_ANSWER if text.startswith("Ustaw mój kraj") else GENERIC_ANSWER
            self._emit(Progress(turn_id, "Szukam na wiki i forum…"))
            for i in range(0, len(answer), 24):
                self._emit(AnswerDelta(turn_id, answer[i:i + 24]))
                if not self._sleep(0.05):
                    raise InterruptedError
            sources = () if text.startswith("Ustaw mój kraj") else SOURCES
            if sources:
                self._suggestions[turn_id] = [SAMPLE_SUGGESTIONS_HTML]
            self._emit(TurnFinished(turn_id, answer, sources, tuple(actions)))
        except InterruptedError:
            self._emit(TurnStopped(turn_id, tuple(actions)))
        finally:
            self._busy.clear()
            self._emit(StatusChanged("ready", "Gotowy.", GAME_OK))

    def _event_script(self) -> None:
        if not self._sleep(4.0):
            return
        self._emit(EventDecided(entry("Wybrałem w wydarzeniu „Sejm walny”: Wzmocnij szlachtę", who="auto"),
                                "Sejm walny", "Wzmocnij szlachtę", "bo daje stabilność, a masz jej mało"))

    def join(self, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        for t in self._threads:
            t.join(max(0.0, deadline - time.monotonic()))
