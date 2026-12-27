"""Pierwszy start: jedno okno z tym, czego jeszcze brakuje, żeby grać z Supporterem.

Rozwinięta jest tylko pierwsza brakująca rzecz, z jednym przyciskiem. Co 1,5 s okno samo sprawdza, co się
zmieniło, więc gracz niczego nie odhacza. Klucze zapisuje przed startem rdzenia, więc działają od razu."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from eu4_supporter import credentials, setup_check
from eu4_supporter.community import credentials as community_credentials
from eu4_supporter.setup_check import SetupState
from eu4_supporter.ui import texts, theme
from eu4_supporter.ui.keys import classify_key, clean_key
from eu4_supporter.ui.widgets import KeyField, gold_button, label, link_button, open_external, set_prop

log = logging.getLogger("eu4_supporter.ui.welcome")

ANVIL_PAGE = "https://anvil.happydwarf.dev/docs/install/"
OPENAI_PAGE = "https://platform.openai.com/api-keys"
WIDTH = 400
CHECK_MS = 1500

TITLE = "Cześć, jestem Supporter"
SUBTITLE = "Zobacz, czego mi jeszcze brakuje. Zmiany zauważę sam."
READY_TITLE = "Wszystko gotowe"
READY = "Włącz EU4, wczytaj kampanię i kliknij Zapytaj na moim pasku."
START = "Zaczynamy"
LATER = "Dokończę później"
SKIP = "Pomiń"
PLACEHOLDER = "albo wklej tutaj (Ctrl+V)"

GAME = "Gra EU4"
GAME_MISSING = "Nie widzę EU4. Zainstaluj grę w Steam albo pokaż mi jej folder."
GAME_CHOOSE = "Pokaż folder gry"
GAME_WRONG_FOLDER = "Tu nie ma EU4. Wybierz folder, w którym leży eu4.exe."
GAME_OLD = "Masz EU4 {version}, a ja działam tylko z wersją {wanted}. Zmień ją w Steam."
ADDON = "Dodatek do gry: Anvil i Tongs"
NO_ANVIL = "Dzięki niemu widzę Twoją grę. Pobierz Anvil, uruchom go i kliknij Install Anvil."
GET_ANVIL = "Otwórz stronę Anvil"
NO_TONGS = "Anvil już jest. Teraz otwórz go, wejdź w Catalog i przy Tongs kliknij Install."
OPEN_MANAGER = "Otwórz Anvil"
TONGS_OFF = "Tongs jest wyłączony. Włączę go, żeby czytać grę i otwierać jej okna."
TURN_ON = "Włącz Tongs"
TURNED_ON = "Włączyłem Tongs. Jeśli gra już działa, uruchom ją jeszcze raz."
TURN_ON_FAILED = "Nie udało mi się. Otwórz Anvil, wejdź w Plugins, Tongs i włącz „enabled” oraz „input”."
MAIN_KEY = "Klucz Claude"
MAIN_KEY_LINE = "Skopiuj klucz ze strony, wkleję go sam. Doładuj tam konto: pytanie kosztuje ok. 5 centów."
VOICE_KEY = "Klucz OpenAI: głos i rady graczy"
VOICE_KEY_LINE = "Skopiuj klucz ze strony, wkleję go sam. Bez niego pytasz, pisząc."
OPEN_OPENAI = "Otwórz stronę z kluczem OpenAI"
KEY_SAVED = "Klucz zapisany ✓"


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    done: bool
    line: str = ""
    button: str = ""
    field: bool = False
    optional: bool = False


def steps(state: SetupState, skipped: bool = False) -> list[Step]:
    if state.game == "missing":
        game = Step("game", GAME, False, GAME_MISSING, GAME_CHOOSE)
    elif state.game == "old":
        game = Step("game", GAME, False, GAME_OLD.format(version=state.game_version, wanted=setup_check.GAME_VERSION))
    else:
        game = Step("game", GAME, True)
    line, button = {"no_anvil": (NO_ANVIL, GET_ANVIL), "no_tongs": (NO_TONGS, OPEN_MANAGER),
                    "off": (TONGS_OFF, TURN_ON), "ok": ("", "")}[state.addon]
    return [
        game,
        Step("addon", ADDON, state.addon == "ok", line, button),
        Step("main_key", MAIN_KEY, state.main_key, MAIN_KEY_LINE, texts.KEY_OPEN_PAGE, field=True),
        Step("voice_key", VOICE_KEY, state.voice_key or skipped, VOICE_KEY_LINE, OPEN_OPENAI, field=True, optional=True),
    ]


class StepRow(QWidget):
    """Jedna rzecz: znaczek i nazwa, a pod nimi, gdy jest na nią pora, zdanie i przycisk."""

    clicked = Signal(str)
    skipped = Signal()
    key_entered = Signal(str, str)

    def __init__(self, number: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.number = number
        self.step: Step | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.mark = label(str(number), parent=self)
        self.mark.setFixedWidth(20)
        self.mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(self.mark)
        self.name = label("", parent=self)
        head.addWidget(self.name, 1)
        lay.addLayout(head)
        self.body = QWidget(self)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(28, 0, 0, 6)
        body.setSpacing(8)
        self.line = label("", wrap=True, parent=self.body)
        body.addWidget(self.line)
        self.button = gold_button("", self.body)
        self.button.setFixedHeight(40)
        self.button.clicked.connect(lambda: self.step and self.clicked.emit(self.step.id))
        body.addWidget(self.button)
        row = QHBoxLayout()
        self.field = KeyField(self.body)
        self.field.setPlaceholderText(PLACEHOLDER)
        self.field.setAccessibleName("Klucz")
        self.field.key_entered.connect(self.key_entered)
        row.addWidget(self.field, 1)
        self.skip = link_button(SKIP, parent=self.body)
        self.skip.clicked.connect(self.skipped)
        row.addWidget(self.skip)
        body.addLayout(row)
        self.hint = label("", "hint", wrap=True, parent=self.body)
        set_prop(self.hint, "warn", True)
        self.hint.hide()
        body.addWidget(self.hint)
        lay.addWidget(self.body)

    def show_step(self, step: Step, active: bool) -> None:
        if step != self.step:
            self.hint.hide()
        self.step = step
        self.mark.setText("✓" if step.done else str(self.number))
        mark = theme.DONE if step.done else theme.GOLD if active else theme.TEXT2
        self.mark.setStyleSheet(f"color: {mark}; font-weight: 600;")
        self.name.setText(step.title)
        self.name.setStyleSheet(f"font-weight: {600 if active else 400}; color: {theme.TEXT if active else theme.TEXT2};")
        self.line.setText(step.line)
        self.button.setText(step.button)
        self.button.setVisible(bool(step.button))
        self.field.setVisible(step.field)
        self.skip.setVisible(step.optional)
        self.body.setVisible(active)

    def show_hint(self, text: str) -> None:
        self.hint.setText(text)
        self.hint.setVisible(bool(text))


class Welcome(QWidget):
    """Zwykłe okno (z przyciskiem na pasku zadań), na wierzchu: stoi obok strony, z której gracz kopiuje klucz."""

    finished = Signal()

    def __init__(self, check: Callable[[], SetupState] = setup_check.check, key_checker=None) -> None:
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowMinimizeButtonHint)
        from eu4_supporter.ui.main_window import seal_icon
        self._check = check
        self.key_checker = key_checker
        self.state = check()
        self.voice_skipped = False
        self._closed = False
        self.setWindowTitle(texts.APP_NAME)
        self.setWindowIcon(seal_icon())
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(f"Welcome {{ background: {theme.BG}; }}")
        self.setFixedWidth(WIDTH)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 14)
        lay.setSpacing(10)
        self.title = label(TITLE, "keyTitle", wrap=True, parent=self)
        lay.addWidget(self.title)
        self.subtitle = label(SUBTITLE, wrap=True, parent=self)
        lay.addWidget(self.subtitle)
        lay.addSpacing(4)
        self.rows: list[StepRow] = []
        for number, step in enumerate(steps(self.state), 1):
            row = StepRow(number, self)
            row.clicked.connect(self._act)
            row.skipped.connect(self._skip_voice)
            row.key_entered.connect(lambda key, _source, which=step.id: self._take_key(key, which))
            lay.addWidget(row)
            self.rows.append(row)
        self.note: QLabel = label("", "hint", wrap=True, parent=self)
        self.note.hide()
        lay.addWidget(self.note)
        self.start = gold_button(START, self)
        self.start.setFixedHeight(44)
        self.start.clicked.connect(self.close)
        lay.addWidget(self.start)
        self.later = link_button(LATER, parent=self)
        self.later.clicked.connect(self.close)
        lay.addWidget(self.later, 0, Qt.AlignmentFlag.AlignRight)
        self._timer = QTimer(self)
        self._timer.setInterval(CHECK_MS)
        self._timer.timeout.connect(self.refresh)
        self._show_state()

    # ------------------------------------------------------------------ stan

    @property
    def active(self) -> StepRow | None:
        return next((row for row in self.rows if row.step and not row.step.done), None)

    def refresh(self) -> None:
        state = self._check()
        if state != self.state:
            self.state = state
            self._show_state()
            QApplication.alert(self)   # gracz może mieć przed sobą przeglądarkę: mignij na pasku zadań

    def _show_state(self) -> None:
        todo = steps(self.state, self.voice_skipped)
        first = next((i for i, step in enumerate(todo) if not step.done), None)
        for i, (row, step) in enumerate(zip(self.rows, todo, strict=True)):
            row.show_step(step, i == first)
        self.title.setText(READY_TITLE if first is None else TITLE)
        self.subtitle.setText(READY if first is None else SUBTITLE)
        self.start.setVisible(first is None)
        self.later.setVisible(first is not None and not todo[first].optional)   # tam wystarczy „Pomiń”
        self._fit()

    def _fit(self) -> None:
        self.layout().activate()
        self.setFixedHeight(self.layout().totalHeightForWidth(WIDTH))

    def _say(self, text: str) -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))
        self._fit()

    def _hint(self, text: str) -> None:
        if self.active:
            self.active.show_hint(text)
            self._fit()

    # ------------------------------------------------------------------ przyciski

    def _act(self, step: str) -> None:
        if step == "game":
            folder = QFileDialog.getExistingDirectory(self, GAME_CHOOSE)
            if folder and not setup_check.save_game_dir(Path(folder)):
                self._hint(GAME_WRONG_FOLDER)
        elif step == "addon":
            self._fix_addon()
        else:
            open_external(texts.KEY_PAGE_URL if step == "main_key" else OPENAI_PAGE)
        self.refresh()

    def _fix_addon(self) -> None:
        game_dir = self.state.game_dir
        if game_dir is None or self.state.addon == "no_anvil":
            open_external(ANVIL_PAGE)
        elif self.state.addon == "no_tongs":
            self._open_manager(game_dir)
        elif setup_check.turn_on_tongs(game_dir):
            self._say(TURNED_ON)
        else:
            self._hint(TURN_ON_FAILED)
            self._open_manager(game_dir)

    @staticmethod
    def _open_manager(game_dir: Path) -> None:
        try:
            os.startfile(game_dir / setup_check.MANAGER)
        except OSError:
            log.exception("Nie można otworzyć Anvil Manager")
            open_external(ANVIL_PAGE)

    def _skip_voice(self) -> None:
        self.voice_skipped = True
        self._show_state()

    # ------------------------------------------------------------------ klucze

    def _take_key(self, key: str, which: str) -> None:
        """Klucz wklejony w pole. Klucz do drugiej usługi też przyjmuje: gracz pomylił kolejność, nie klucz."""
        kind = classify_key(key)
        if kind in ("anthropic", "openai"):
            self._save(kind, key)
        elif kind == "anthropic_truncated":
            self._hint(texts.KEY_TRUNCATED.format(n=len(key)))
        else:
            self._hint(texts.KEY_NO_CLIPBOARD if kind == "empty" else texts.KEY_UNKNOWN)

    def _clipboard_changed(self) -> None:
        key = clean_key(QApplication.clipboard().text())
        kind = classify_key(key) if key.startswith("sk-") else "unknown"
        if kind == "anthropic" and not self.state.main_key or kind == "openai" and not self.state.voice_key:
            self._save(kind, key)

    def _save(self, kind: str, key: str) -> None:
        if self.key_checker is None:
            self._store(kind, key)
            return
        self._say(texts.KEY_CHECKING)
        self.key_checker.run(kind, key, lambda result: self._checked(kind, key, result))

    def _checked(self, kind: str, key: str, result: str) -> None:
        if self._closed:
            return
        if result == "rejected":
            self._say("")
            self._hint(texts.KEY_REJECTED.format(name="Claude" if kind == "anthropic" else "OpenAI"))
            return
        self._store(kind, key, texts.KEY_WORKS if result == "ok" else texts.KEY_UNCHECKED)

    def _store(self, kind: str, key: str, note: str = "") -> None:
        try:
            if kind == "anthropic":
                credentials.save_api_key(key)
            else:
                community_credentials.save_key("openai", key)
        except Exception:  # noqa: BLE001 - klucza nie logujemy, tylko sam fakt
            log.error("Nie można zapisać klucza w Menedżerze poświadczeń")
            self._hint(texts.KEY_STORE_FAILED)
            return
        self._say(KEY_SAVED + ("." + note if note else ""))
        self.refresh()

    # ------------------------------------------------------------------ okno

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._timer.isActive():
            return
        screen = QGuiApplication.primaryScreen().availableGeometry()   # z prawej: strona z kluczem zostaje widoczna
        self.move(screen.right() - WIDTH - 40, screen.top() + max(20, (screen.height() - self.height()) // 3))
        self._timer.start()
        QApplication.clipboard().dataChanged.connect(self._clipboard_changed)
        self._clipboard_changed()

    def show_again(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:  # noqa: N802
        super().closeEvent(event)
        if self._closed:
            return
        self._closed = True
        if self._timer.isActive():
            self._timer.stop()
            QApplication.clipboard().dataChanged.disconnect(self._clipboard_changed)
        self.finished.emit()
