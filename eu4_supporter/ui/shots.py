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
CROP = (940, 60, 680, 960)   # x, y, w, h — pas nad minimapą, także przy najszerszym oknie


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
        if name in ("ask", "stop", "new_conversation", "save_api_key", "retry_connection", "approve", "decline",
                    "undo_memory", "forget", "remember", "shutdown"):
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

    from dataclasses import replace

    from eu4_supporter.contracts import (
        AnswerDelta, ConversationReset, GameStatus, MemoryChanged, MemoryNote, Progress, ProposalClosed, ProposalShown, Reminder,
        Spoken, StatusChanged, TurnFailed, TurnFinished, TurnStarted, TurnStopped,
    )
    from eu4_supporter.quick_actions import QuickActions
    from eu4_supporter.ui import texts
    from eu4_supporter.ui.line import LineMessage
    from eu4_supporter.ui.voice import VoiceInput
    from eu4_supporter.voice import BAD_KEY
    from eu4_supporter.ui.app import create_app
    from eu4_supporter.ui.demo import (
        CHOICE_ANSWER, GENERIC_ANSWER, MEMORY, MEMORY_NOTE, PLAN, PROPOSAL_ANSWER, PROPOSAL_LINES, SOURCES,
    )
    from eu4_supporter.ui.main_window import UI_DEFAULT_ACTIONS, MainWindow, load_quick_actions
    from eu4_supporter.ui.scroll import CONVERSATION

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
              quick: QuickActions | None = None, voice: VoiceInput | None = None) -> MainWindow:
        counter[0] += 1   # każda scena ma własne pliki i klucze (bez przecieków między zrzutami)
        community_credentials.keyring = MemoryKeyring()
        quick = quick or load_quick_actions(data / f"szybkie-akcje-{counter[0]}.json")
        w = MainWindow(Recorder(), tray=False, track_game=False, quick_actions=quick, voice=voice,
                       ui_settings_path=data / f"ui-{counter[0]}.json")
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
        w.handle_event(Progress(5, "Czytam wydarzenie…"))
        w.handle_event(Progress(5, "Sprawdzam sytuację kraju…"))
        if deltas:
            w.handle_event(AnswerDelta(5, CHOICE_ANSWER[:70]))
            w.scroll.cards[-1]._render_answer()   # w aplikacji robi to zegar co 100 ms
        if open_scroll:
            w.open_scroll(CONVERSATION)
        settle(w)

    def answered(w: MainWindow) -> None:
        q = "Jak najszybciej zrobić unię z Litwą?"
        w.submit(q)
        w.handle_event(TurnStarted(7, q))
        w.handle_event(AnswerDelta(7, GENERIC_ANSWER))
        w.handle_event(TurnFinished(7, GENERIC_ANSWER, SOURCES))

    def scroll_down(w: MainWindow) -> None:
        settle(w)
        bar = w.scroll.conversation.verticalScrollBar()
        bar.setValue(bar.maximum())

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

    @scene("10-karta-zwinieta")
    def _():
        w = fresh(StatusChanged("suspended", msg_suspended))
        w.fold()
        return w

    @scene("11-tryb-doradcy-zwoj")
    def _():
        w = fresh(StatusChanged("no_game", "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."))
        w.open_scroll(CONVERSATION)
        return w

    @scene("12-spoczynek")
    def _():
        return fresh()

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
        w.handle_event(TurnStopped(5))
        w.handle_event(StatusChanged("ready", "Gotowy.", game_ok))
        return w

    @scene("23-zatrzymany-zwoj")
    def _():
        w = fresh()
        working(w, open_scroll=True)
        w.submit("Co z Litwą?")
        w.stop()
        w.handle_event(TurnStopped(5))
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

    @scene("26-co-wybrac-odpowiedz")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        a = UI_DEFAULT_ACTIONS[0]
        w.submit(a.prompt, a.label, quick=True)
        w.handle_event(TurnStarted(9, a.prompt))
        w.handle_event(TurnFinished(9, CHOICE_ANSWER, SOURCES))
        return w

    @scene("27-zapisz-jako-przycisk")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        answered(w)
        w._on_save_link(w.scroll.cards[-1])
        scroll_down(w)
        return w

    @scene("28-przycisk-dodany")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        answered(w)
        w._save_as_button(w.scroll.cards[-1], "Unia z Litwą")
        scroll_down(w)
        return w

    @scene("29-pelna-lista-przyciskow")
    def _():
        store = QuickActions(data / "pelna-lista.json")
        for label in ("Co wybrać?", "Którego doradcę?", "Co teraz?", "Przygotuj wojnę z Zakonem",
                      "Sprawdź skarbiec i długi", "Wybierz ideę", "Rozwiń prowincje"):
            store.add(label, label)
        w = fresh(quick=store)
        w.open_scroll(CONVERSATION)
        answered(w)
        w._on_save_link(w.scroll.cards[-1])
        scroll_down(w)   # gracz kliknął link na końcu tury
        return w

    @scene("30-nowa-rozmowa")
    def _():
        w = fresh()
        w.open_scroll(CONVERSATION)
        answered(w)
        w.new_conversation()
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
        w = with_voice()
        w.open_settings()
        return w

    @scene("56-ustawienia-zapis-rozmow")
    def _():
        w = with_voice()
        w.open_settings()
        w.scroll.settings_view.save_talks.setChecked(True)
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
        w._remove_quick("Którego doradcę?")
        return w

    @scene("44-klucz-nowy-po-bledzie")
    def _():
        w = fresh()
        w.submit("Jak zarobić więcej dukatów?")
        w.handle_event(TurnStarted(3, "Jak zarobić więcej dukatów?"))
        w.handle_event(TurnFailed(3, "Klucz Claude nie działa. Wklej nowy klucz.", "401"))
        w._paste_new_key(w.scroll.cards[-1])   # schowek jest pusty
        w._handle_key("sk-ant-api03-" + "A1b2" * 20, "clipboard", "settings")
        w.close_scroll()
        return w

    def with_voice() -> MainWindow:
        w = fresh(voice=VoiceInput(key=lambda: "sk-atrapa"))
        w.voice.start = lambda: None   # bez prawdziwego mikrofonu
        w.voice.stop = lambda: None
        return w

    def listening(w: MainWindow) -> MainWindow:
        w.talk()
        for i in range(17):
            w.ribbon.ask.push_level((0.1, 0.35, 0.8, 0.55, 0.95, 0.3, 0.6)[i % 7])
        return w

    @scene("45-glos-spoczynek")
    def _():
        w = with_voice()
        w._collapse_line()
        return w

    @scene("46-glos-slucham")
    def _():
        return listening(with_voice())

    @scene("47-glos-zapisuje")
    def _():
        w = listening(with_voice())
        w.talk()
        return w

    @scene("48-glos-pytanie-wyslane")
    def _():
        w = listening(with_voice())
        w._on_voice_heard("Kogo wybrać: commandant czy army reformer?")
        return w

    @scene("55-glos-dlugie-pytanie")
    def _():
        w = listening(with_voice())
        w._on_voice_heard("Mam trzech doradców do wyboru, jeden daje dyscyplinę, drugi morale, a trzeci tańszych "
                          "najemników, i za chwilę zaczynam wojnę z sąsiadem, który ma trochę większą armię, więc "
                          "którego z nich powinienem wziąć?")
        w.handle_event(TurnStarted(5, w.scroll.cards[-1].prompt))
        w.handle_event(Progress(5, "Myślę…"))
        return w

    @scene("49-glos-odpowiedz")
    def _():
        w = with_voice()
        working(w, open_scroll=False)
        w.handle_event(TurnFinished(5, "**commandant**\n\n- da dyscyplinę", ()))
        w._show_speech()
        return w

    @scene("50-glos-zly-klucz")
    def _():
        w = listening(with_voice())
        w._on_voice_failed(BAD_KEY)
        return w

    @scene("51-odpowiedz-czeka")
    def _():
        w = with_voice()
        working(w, open_scroll=False)
        w.handle_event(TurnFinished(5, "**commandant**\n\n- da dyscyplinę", ()))
        w._collapse_line()
        return w

    @scene("52-glos-rozmowa")
    def _():
        w = with_voice()
        answered(w)
        w.on_seal_clicked()
        return w

    @scene("53-ustawienia-pamiec-pusta")
    def _():
        w = with_voice()
        w.handle_event(MemoryChanged(True))
        w.open_settings()
        return w

    @scene("54-pasek-przesuniety")
    def _():
        w = with_voice()
        w.ui_settings.bar_position = (0.68, 0.32)
        w.on_seal_clicked()
        return w

    question = "Co jeszcze mam zrobić?"
    spoken = ("Nadaj gildiom kupieckim przywilej Land of Commerce. Co miesiąc dostaniesz za to dodatkowy punkt "
              "dyplomatyczny, a za te punkty kupujesz technologie i idee, więc szybciej się rozwiniesz. Płacisz ziemią: "
              "prowincje będą z czasem oddawać Ci trochę mniej.")
    long_answer = PROPOSAL_ANSWER.replace("Nadam", "Nadaj") + (
        "\n\n- **Małżeństwo z Ashikagą:** masz dwóch wolnych dyplomatów, a to Twój senior.\n"
        "- **Przed pierwszą wojną:** podnieś suwak utrzymania armii, bo stoi na 0%.\n\n"
        "Jeśli pilniej potrzebujesz złota, sprzedaj zamiast tego tytuły (**Sale of Titles**). Liczby są z gry, wybór to "
        "moja ocena.")

    def told(w: MainWindow, answer: str = long_answer, *, memory: bool = False,
             lines: tuple[str, ...] = ()) -> MainWindow:
        w.submit(question)
        w.handle_event(TurnStarted(11, question))
        w.handle_event(Spoken(11, spoken))
        if memory:
            w.handle_event(MemoryNote(11, MEMORY_NOTE))
        if lines:
            w.handle_event(ProposalShown(11, lines))
        w.handle_event(TurnFinished(11, answer, ()))
        return w

    @scene("57-zwiniety-w-pracy")
    def _():
        w = with_voice()
        working(w, open_scroll=False)
        w.ribbon.fold.click()
        return w

    @scene("58-zwiniety-odpowiedz-czeka")
    def _():
        w = with_voice()
        w.fold()
        return told(w)

    @scene("59-odpowiedz-z-pamiecia")
    def _():
        return told(with_voice(), memory=True)

    @scene("60-odpowiedz-na-glos")
    def _():
        w = told(with_voice())
        w._show_speech()
        return w

    @scene("61-zgoda-jedna-zmiana")
    def _():
        return told(with_voice(), PROPOSAL_ANSWER, lines=PROPOSAL_LINES[:1])

    @scene("62-zgoda-piec-zmian")
    def _():
        w = told(with_voice(), PROPOSAL_ANSWER, lines=PROPOSAL_LINES)
        w._approve(11)
        w.handle_event(TurnStarted(12, texts.DO_IT))
        w.handle_event(ProposalShown(11, PROPOSAL_LINES, note="Zatrzymaj grę spacją i powiedz jeszcze raz: zrób to."))
        w.handle_event(TurnFailed(12, "Zatrzymaj grę spacją i powiedz jeszcze raz: zrób to."))
        return w

    @scene("63-zgoda-przy-rozmowie")
    def _():
        w = told(with_voice(), PROPOSAL_ANSWER, lines=PROPOSAL_LINES[:1])
        w.ribbon.line.link.click()
        return w

    @scene("64-zatrzymany-w-trakcie-zmian")
    def _():
        w = told(with_voice(), PROPOSAL_ANSWER, lines=PROPOSAL_LINES[:3])
        w._approve(11)
        w.handle_event(TurnStarted(12, texts.DO_IT))
        w.handle_event(ProposalClosed(11))
        w.stop()
        w.handle_event(TurnStopped(12, (), "Zrobione:\n\n- Nadałem gildiom kupieckim przywilej Land of Commerce\n\n"
                                           "Tego nie zacząłem:\n\n- " + "\n- ".join(PROPOSAL_LINES[1:3])))
        return w

    @scene("65-dluga-odpowiedz-od-poczatku")
    def _():
        w = with_voice()
        answered(w)
        w.open_scroll(CONVERSATION)
        return told(w)

    @scene("66-pamiec-w-rozmowie")
    def _():
        w = told(with_voice(), PROPOSAL_ANSWER, memory=True)
        w.open_scroll(CONVERSATION)
        scroll_down(w)
        return w

    @scene("67-ustawienia-pamiec")
    def _():
        w = with_voice()
        w.handle_event(MemoryChanged(True, (MEMORY[0], replace(MEMORY[1], removed=True), MEMORY[2])))
        w.open_settings()
        return w

    @scene("68-ustawienia-klucze-rozwiniete")
    def _():
        w = with_voice()
        community_credentials.save_key("openai", "sk-proj-" + "a1B2c3D4" * 6)
        w.handle_event(MemoryChanged(True, MEMORY))
        w.open_settings("keys")
        return w

    @scene("69-inna-kampania")
    def _():
        w = told(with_voice())
        w.open_scroll(CONVERSATION)
        w.handle_event(ConversationReset("To inna kampania, więc zaczynam nową rozmowę."))
        return w

    @scene("71-przypomnienie")
    def _():
        w = told(with_voice())
        w.handle_event(MemoryChanged(True, (*MEMORY, PLAN)))
        w.handle_event(Reminder("Przypominam: Wojna z Granadą. Od 1447.9.1 kończy im się rozejm z Kastylią i zostają sami."))
        return w

    @scene("72-ustawienia-plany")
    def _():
        w = with_voice()
        w.handle_event(MemoryChanged(True, (*MEMORY, PLAN, replace(PLAN, id="plan-2", text_pl="Spłata pożyczek, gdy złoto od 400", removed=True))))
        w.open_settings()
        w.scroll.settings.show_from(w.scroll.settings_view.plans_title)
        return w

    @scene("73-skrot-zajety")
    def _():
        w = with_voice()
        w.line.set("confirm", LineMessage(texts.STOP_KEY_TAKEN.format(key="X"), suffix=" ›"))
        return w

    @scene("74-ustawienia-nowy-skrot")
    def _():
        w = with_voice()
        w.open_settings("stop_key")
        w.scroll.settings_view.stop_key.start()
        w.scroll.settings_view.stop_key.busy("Q")
        return w

    @scene("70-pasek-po-lewej")
    def _():
        w = with_voice()
        w.ui_settings.bar_position = (0.36, 0.8)
        return told(w)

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
