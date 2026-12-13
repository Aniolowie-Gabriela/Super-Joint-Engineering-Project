"""Zrzuty wszystkich stanów UI przy oknie gry 1920×1080 (bez gry, bez API, bez keyringa Windows).

Uruchom: ``python -m eu4_supporter.ui.shots [folder]``. Ustawia sam ``QT_QPA_PLATFORM=offscreen``.
Dla każdego stanu zapisuje ``<nn>-<stan>.png`` (cały ekran 1920×1080 z atrapą gry) i ``crop/<nn>-<stan>.png``
(wycinek z nakładką w skali 1:1).
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

DEFAULT_OUT = Path(tempfile.gettempdir()) / "eu4-supporter-ui-shots"
GAME = (0, 0, 1920, 1080)
CROP = (1160, 260, 460, 780)   # x, y, w, h — prawy dolny pas nad minimapą


class MemoryKeyring:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service, account):
        return self.store.get((service, account))

    def set_password(self, service, account, value):
        self.store[(service, account)] = value

    def delete_password(self, service, account):
        from keyring.errors import PasswordDeleteError
        if self.store.pop((service, account), None) is None:
            raise PasswordDeleteError("brak")


class Recorder:
    """AgentControl, który tylko zapisuje wywołania (zdarzenia podajemy ręcznie)."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def __getattr__(self, name):
        if name in ("ask", "stop", "new_conversation", "set_auto_events", "save_api_key", "retry_connection",
                    "shutdown"):
            return lambda *a: self.calls.append((name, *a))
        raise AttributeError(name)

    def search_suggestions(self, turn_id: int) -> list[str]:
        from eu4_supporter.ui.demo import SAMPLE_SUGGESTIONS_HTML
        return [SAMPLE_SUGGESTIONS_HTML] if turn_id == 7 else []


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    out = Path(argv[0]) if argv else DEFAULT_OUT
    only = tuple(argv[1:])   # opcjonalnie tylko wybrane stany, po prefiksie nazwy (np. „23” „41”)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["SUPPORTER_NO_WEBENGINE"] = "1"
    if sys.platform == "win32":   # offscreen nie widzi fontów systemu bez wskazania folderu
        os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
    data = Path(tempfile.mkdtemp(prefix="supporter-shots-"))
    os.environ["SUPPORTER_DATA_DIR"] = str(data)

    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter

    from eu4_supporter.community import credentials as community_credentials
    community_credentials.keyring = MemoryKeyring()   # nigdy prawdziwy Menedżer poświadczeń

    from eu4_supporter.contracts import (
        ActionDone, AnswerDelta, EventDecided, EventDecisionFailed, GameStatus, Progress, StatusChanged,
        TurnFailed, TurnFinished, TurnStarted, TurnStopped,
    )
    from eu4_supporter.quick_actions import QuickActions
    from eu4_supporter.ui import texts
    from eu4_supporter.ui.app import create_app
    from eu4_supporter.ui.demo import GENERIC_ANSWER, SETUP_ANSWER, SOURCES, entry
    from eu4_supporter.ui.main_window import UI_DEFAULT_ACTIONS, MainWindow, load_quick_actions
    from eu4_supporter.ui.scroll import CONVERSATION
    from eu4_supporter.ui.views import JournalItem

    app = create_app()
    out.mkdir(parents=True, exist_ok=True)
    (out / "crop").mkdir(exist_ok=True)
    game_ok = GameStatus("ok", "Gra połączona.", "1444.11.11", "POL", "Polska", True)
    msg_no_input = ("Włącz w panelu Anvil (Ctrl+Shift+F12) opcję „Polecenia klawiatury, myszy i nawigacji” "
                    "(Keyboard, mouse and navigation commands) i uruchom grę ponownie.")
    msg_suspended = ("W ironmanie i grze wieloosobowej Anvil blokuje Supportera; zezwól na niego "
                     "w ustawieniach Anvila.")

    def settle(w: MainWindow, rounds: int = 6) -> None:
        for _ in range(rounds):
            app.processEvents()
            w.scroll._emit_height()
            w._place()
        app.processEvents()

    def backdrop(p: QPainter) -> None:
        p.fillRect(0, 0, 1920, 1080, QColor("#33473F"))
        for i in range(0, 1920, 160):
            p.fillRect(i, 0, 80, 1080, QColor(60, 82, 70, 60))
        p.fillRect(0, 0, 1920, 70, QColor("#2A221A"))            # górny pasek gry
        p.fillRect(0, 70, 600, 900, QColor(42, 34, 26, 120))      # panele F1–F12
        p.fillRect(1590, 700, 330, 380, QColor("#2A221A"))        # minimapa / outliner
        p.fillRect(0, 990, 1590, 90, QColor("#2A221A"))           # dolny pasek
        p.fillRect(690, 300, 540, 460, QColor(40, 32, 24, 230))   # okno wydarzenia
        p.setPen(QColor("#C9B27A"))
        f = QFont("Georgia")
        f.setPixelSize(18)
        p.setFont(f)
        p.drawText(QRect(690, 310, 540, 30), Qt.AlignmentFlag.AlignCenter, "Atrapa okna wydarzenia EU4")

    def shot(w: MainWindow, name: str) -> Path:
        settle(w)
        img = QImage(1920, 1080, QImage.Format.Format_ARGB32)
        p = QPainter(img)
        backdrop(p)
        for window in (w.scroll, w.fix, w.key, w.ribbon):
            if window.isVisible():
                p.drawPixmap(window.geometry().topLeft(), window.grab())
        p.end()
        path = out / f"{name}.png"
        img.save(str(path))
        img.copy(*CROP).save(str(out / "crop" / f"{name}.png"))
        return path

    counter = [0]

    def fresh(status: StatusChanged | None = StatusChanged("ready", "Gotowy.", game_ok),
              quick: QuickActions | None = None) -> MainWindow:
        counter[0] += 1   # każda scena ma własne szybkie akcje (bez przecieków między zrzutami)
        quick = quick or load_quick_actions(data / f"szybkie-akcje-{counter[0]}.json")
        w = MainWindow(Recorder(), tray=False, track_game=False, quick_actions=quick)
        w.animations = False   # zrzut bez błysku w połowie animacji
        w.game_client = GAME
        w.start()
        if status is not None:
            w.handle_event(status)
        settle(w)
        return w

    def working(w: MainWindow, open_scroll: bool, *, deltas: bool = False) -> None:
        a = UI_DEFAULT_ACTIONS[0]
        w.submit(a.prompt, a.label, quick=True)
        w.handle_event(TurnStarted(5, a.prompt))
        w.handle_event(Progress(5, "Sprawdzam skarbiec…"))
        w.handle_event(ActionDone(5, entry("Ustawiłem alerty: bunty, długi, wojna")))
        w.handle_event(ActionDone(5, entry("Wybrałem rywali: Zakon Krzyżacki, Moskwa, Węgry")))
        w.handle_event(Progress(5, "Przeglądam doradców…"))
        if deltas:
            w.handle_event(AnswerDelta(5, SETUP_ANSWER[:70]))
            w.scroll.cards[-1]._render_answer()   # w aplikacji robi to zegar co 100 ms
        if open_scroll:
            w.open_scroll(CONVERSATION)
        settle(w)

    def answered(w: MainWindow) -> None:
        q = "Jak najszybciej zrobić unię z Litwą?"
        w.submit(q)
        w.handle_event(TurnStarted(7, q))
        w.handle_event(ActionDone(7, entry("Otworzyłem okno dyplomacji Litwy")))
        w.handle_event(AnswerDelta(7, GENERIC_ANSWER))
        w.handle_event(TurnFinished(7, GENERIC_ANSWER, SOURCES, (entry("Otworzyłem okno dyplomacji Litwy"),)))

    scenes: list[tuple[str, Callable[[], MainWindow]]] = []

    def scene(name: str):
        def deco(fn):
            scenes.append((name, fn))
            return fn
        return deco

    @scene("01-pierwsze-uruchomienie")
    def _():
        return fresh(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć.", game_ok))

    @scene("02-klucz-uciety")
    def _():
        w = fresh(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć.", game_ok))
        w._handle_key("sk-ant-api03-" + "x" * 24, "clipboard", "card")
        return w

    @scene("03-klucz-otwarta-strona")
    def _():
        w = fresh(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć.", game_ok))
        w.key.show_status(texts.KEY_PAGE_OPENED)
        return w

    @scene("04-bez-klucza-pozniej")
    def _():
        w = fresh(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć.", game_ok))
        w._key_later()
        return w

    @scene("05-klucz-zapisany-zwoj")
    def _():
        w = fresh(StatusChanged("no_key", "Wklej klucz Claude, żeby zacząć.", game_ok))
        w._handle_key("sk-ant-api03-" + "A1b2" * 20, "paste", "card")
        return w

    @scene("06-brak-gry")
    def _():
        return fresh(StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."))

    @scene("07-menu-gry")
    def _():
        return fresh(StatusChanged("menu", "Wczytaj kampanię w EU4."))

    @scene("08-sterowanie-wylaczone")
    def _():
        return fresh(StatusChanged("no_input", msg_no_input))

    @scene("09-anvil-blokuje")
    def _():
        return fresh(StatusChanged("suspended", msg_suspended))

    @scene("10-karta-schowana")
    def _():
        w = fresh(StatusChanged("suspended", msg_suspended))
        w._hide_fix_card("suspended")
        return w

    @scene("11-tryb-doradcy-zwoj")
    def _():
        w = fresh(StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."))
        w.open_scroll(CONVERSATION)
        return w

    @scene("12-spoczynek")
    def _():
        return fresh()

    @scene("13-spoczynek-ostatnio")
    def _():
        w = fresh()
        w._journal(JournalItem(entry("Otworzyłem prowincję Kraków")))
        import time as _t
        w.last_entry_at = _t.monotonic() - 125
        w._refresh_recent()
        return w

    @scene("14-linia-zwinieta")
    def _():
        w = fresh()
        w._collapse_line()
        return w

    @scene("15-pisanie")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        w.scroll.field.setPlainText("Kogo wybrać na rywali?")
        return w

    @scene("16-pusty-klik")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        w.on_ask_clicked()
        return w

    @scene("17-praca-linia")
    def _():
        w = fresh()
        working(w, open_scroll=False)
        return w

    @scene("18-praca-zwoj")
    def _():
        w = fresh()
        working(w, open_scroll=True, deltas=True)
        return w

    @scene("19-kolejka")
    def _():
        w = fresh()
        working(w, open_scroll=True)
        w.submit("Czy opłaca się teraz wojna z Zakonem?")
        return w

    @scene("20-kolejka-pelna")
    def _():
        w = fresh()
        working(w, open_scroll=True)
        for i in range(6):
            w.submit(f"Pytanie numer {i + 1}")
        return w

    @scene("21-zatrzymuje-sie")
    def _():
        w = fresh()
        working(w, open_scroll=False)
        w.stop()
        return w

    @scene("22-zatrzymany-linia")
    def _():
        w = fresh()
        working(w, open_scroll=False)
        w.stop()
        w.handle_event(TurnStopped(5, (entry("Ustawiłem alerty"), entry("Wybrałem rywali"))))
        w.handle_event(StatusChanged("ready", "Gotowy.", game_ok))
        return w

    @scene("23-zatrzymany-zwoj")
    def _():
        w = fresh()
        working(w, open_scroll=True)
        w.submit("Co z Litwą?")
        w.stop()
        w.handle_event(TurnStopped(5, (entry("Ustawiłem alerty: bunty, długi, wojna"),
                                       entry("Wybrałem rywali: Zakon Krzyżacki, Moskwa, Węgry"))))
        return w

    @scene("24-odpowiedz-zwoj")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        answered(w)
        return w

    @scene("25-odpowiedz-linia")
    def _():
        w = fresh()
        answered(w)
        return w

    @scene("26-ustaw-kraj-odpowiedz")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        a = UI_DEFAULT_ACTIONS[0]
        w.submit(a.prompt, a.label, quick=True)
        w.handle_event(TurnStarted(9, a.prompt))
        acts = tuple(entry(t) for t in ("Ustawiłem alerty", "Wybrałem rywali", "Zatrudniłem doradcę",
                                        "Otworzyłem Sejm", "Dałem przywilej szlachcie"))
        w.handle_event(TurnFinished(9, SETUP_ANSWER, (), acts))
        w.scroll.cards[-1]._toggle_changes()
        return w

    @scene("27-zapisz-jako-przycisk")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        answered(w)
        w._on_save_link(w.scroll.cards[-1])
        return w

    @scene("28-przycisk-dodany")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        answered(w)
        w._save_as_button(w.scroll.cards[-1], "Unia z Litwą")
        return w

    @scene("29-pelna-lista-przyciskow")
    def _():
        store = QuickActions(data / "pelna-lista.json")
        for label in ("Ustaw kraj", "Co teraz?", "Co byś wybrał?", "Przygotuj wojnę z Zakonem",
                      "Sprawdź skarbiec i długi", "Wybierz ideę", "Rozwiń prowincje", "Unia z Litwą"):
            store.add(label, label)
        w = fresh(quick=store)
        w.open_scroll(CONVERSATION)
        answered(w)
        settle(w)
        w._on_save_link(w.scroll.cards[-1])
        w.scroll.conversation.scroll_to_top()   # gracz kliknął link, więc widzi górę tury
        return w

    @scene("30-nowa-rozmowa")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        answered(w)
        w.new_conversation()
        return w

    @scene("31-wydarzenie-auto")
    def _():
        w = fresh()
        w.set_auto_events_initial(True)
        w.handle_event(EventDecided(entry("Sejm walny: wybrałem Wzmocnij szlachtę", who="auto"), "Sejm walny",
                                    "Wzmocnij szlachtę", "bo daje stabilność, a masz jej mało"))
        return w

    @scene("32-wydarzenia-wiele")
    def _():
        w = fresh()
        w.set_auto_events_initial(True)
        for title in ("Sejm walny", "Bunt chłopski", "Nowy kupiec"):
            w.handle_event(EventDecided(entry(f"{title}: wybrałem opcję 1", who="auto"), title, "Opcja 1", "bo tak"))
        return w

    @scene("33-wydarzenia-przelaczone")
    def _():
        w = fresh()
        w.set_auto_events(True)
        return w

    @scene("34-wydarzenie-nieudane")
    def _():
        w = fresh()
        w.set_auto_events_initial(True)
        w.handle_event(EventDecisionFailed("Sejm walny", "Nie udało się wybrać opcji. Zdecyduj sam w grze."))
        return w

    @scene("35-dziennik")
    def _():
        w = fresh()
        w.handle_event(ActionDone(1, entry("Otworzyłem prowincję Kraków", "1444.11.11")))
        w.handle_event(ActionDone(1, entry("Wybrałem rywali: Zakon, Moskwa, Węgry", "1444.11.12")))
        w.handle_event(EventDecided(entry("Sejm walny: wybrałem Wzmocnij szlachtę", "1445.2.3", who="auto"),
                                    "Sejm walny", "Wzmocnij szlachtę", "bo daje stabilność, a masz jej mało"))
        w.open_journal()
        settle(w)
        from eu4_supporter.ui.views import JournalRow
        rows = [w.scroll.journal_view.rows.itemAt(i).widget() for i in range(w.scroll.journal_view.rows.count())]
        for row in rows:
            if isinstance(row, JournalRow) and row.details is not None:
                row.details.show()
        w.scroll.request_fit()
        return w

    @scene("36-dziennik-pusty")
    def _():
        w = fresh()
        w.open_journal()
        return w

    @scene("37-blad-tury")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        w.submit("Jak zarobić więcej dukatów?")
        w.handle_event(TurnStarted(3, "Jak zarobić więcej dukatów?"))
        w.handle_event(TurnFailed(3, "Brak połączenia z internetem. Spróbuj za chwilę.", "ConnectError"))
        return w

    @scene("38-blad-klucza")
    def _():
        w = fresh()
        w.submit("Jak zarobić więcej dukatów?")
        w.handle_event(TurnStarted(3, "Jak zarobić więcej dukatów?"))
        w.handle_event(TurnFailed(3, "Klucz Claude nie działa. Wklej nowy klucz.", "401"))
        w.open_scroll(CONVERSATION)
        return w

    @scene("39-blad-linia")
    def _():
        w = fresh()
        w.submit("Jak zarobić więcej dukatów?")
        w.handle_event(TurnStarted(3, "Jak zarobić więcej dukatów?"))
        w.handle_event(TurnFailed(3, "Brak połączenia z internetem. Spróbuj za chwilę.", "ConnectError"))
        return w

    @scene("40-brak-internetu-karta")
    def _():
        return fresh(StatusChanged("offline", "Brak połączenia z internetem. Spróbuj za chwilę."))

    @scene("41-ustawienia")
    def _():
        w = fresh()
        w.open_settings()
        return w

    @scene("42-ustawienia-klucze")
    def _():
        w = fresh()
        w.open_settings(section="keys")
        w._handle_key("sk-proj-" + "a1B2c3D4" * 6, "clipboard", "settings")
        w.scroll.settings_view._remove_clicked("openai")
        return w

    @scene("43-ustawienia-szybkie-akcje")
    def _():
        w = fresh()
        w.open_settings(section="quick")
        w._remove_quick("Co byś wybrał?")
        return w

    @scene("44-klucz-nowy-po-bledzie")
    def _():
        w = fresh()
        w.submit("Jak zarobić więcej dukatów?")
        w.handle_event(TurnStarted(3, "Jak zarobić więcej dukatów?"))
        w.handle_event(TurnFailed(3, "Klucz Claude nie działa. Wklej nowy klucz.", "401"))
        w.open_settings(section="keys")
        w._handle_key("sk-ant-api03-" + "A1b2" * 20, "clipboard", "settings")
        w.close_scroll()
        return w

    written = []
    for name, build in scenes:
        if only and not name.startswith(only):
            continue
        w = build()
        written.append(shot(w, name))
        w.shutdown()
        for window in w.windows().values():
            window.deleteLater()
        w.deleteLater()
        app.processEvents()
    for path in written:
        print(path)
    import shutil
    shutil.rmtree(data, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
