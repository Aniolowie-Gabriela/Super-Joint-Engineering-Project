"""Widok zwoju poza rozmową: „Ustawienia” (docs/ux-spec.md, stan 14)."""

from __future__ import annotations

from collections.abc import Collection

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from eu4_supporter.config import tester_mode
from eu4_supporter.contracts import MemoryEntry
from eu4_supporter.quick_actions import QuickAction
from eu4_supporter.ui import texts, theme
from eu4_supporter.ui.keys import classify_key, clean_key
from eu4_supporter.ui.rating import NoteBox, Review
from eu4_supporter.ui.widgets import CheckBox, KeyField, NoteRow, discard, label, link_button, outline_button, set_prop


KEY_NAMES = {"anthropic": "Claude", "openai": "OpenAI", "gemini": "Gemini"}


class Fold(QWidget):
    """Wiersz „nazwa ›”: klik rozwija pod nim resztę („▾”)."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedHeight(28)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.name = link_button("", parent=self)
        self.name.setObjectName("fold")
        self.name.clicked.connect(lambda: self.open(self.body.isHidden()))
        self.row.addWidget(self.name)
        self.row.addStretch(1)
        self.body = QWidget(parent)
        self.inside = QVBoxLayout(self.body)
        self.inside.setContentsMargins(12, 0, 0, 4)
        self.inside.setSpacing(2)
        self.body.hide()
        self._text = ""

    def set_text(self, text: str) -> None:
        self._text = text
        self.name.setText(text + (" ›" if self.body.isHidden() else " ▾"))

    def open(self, opened: bool = True) -> None:
        self.body.setVisible(opened)
        self.set_text(self._text)
        self.parent().resized.emit()


class StopKeyRow(QWidget):
    """„Zatrzymywanie: Ctrl+Shift+X · Zmień”. Po „Zmień” czeka na jedną literę."""

    capture_started = Signal()
    chosen = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.name = label("", wrap=True, parent=self)
        lay.addWidget(self.name, 1)
        self.change = link_button(texts.STOP_KEY_CHANGE, parent=self)
        self.change.clicked.connect(self.start)
        lay.addWidget(self.change)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.waiting = False
        self.set_key("X")

    def set_key(self, key: str, *, saved: bool = False, taken: bool = False) -> None:
        self._key, self._taken, self.waiting = key, taken, False
        self.name.setText((texts.STOP_KEY_SAVED if saved else texts.STOP_KEY_DEAD if taken else texts.STOP_KEY).format(key=key))
        self.change.show()

    def start(self) -> None:
        self.waiting = True
        self.name.setText(texts.STOP_KEY_PRESS)
        self.change.hide()
        self.capture_started.emit()
        self.setFocus()

    def busy(self, key: str) -> None:
        self.name.setText(texts.STOP_KEY_BUSY.format(key=key))

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not self.waiting:
            super().keyPressEvent(event)
        elif event.key() == Qt.Key.Key_Escape:
            self.set_key(self._key, taken=self._taken)
        elif Qt.Key.Key_A <= event.key() <= Qt.Key.Key_Z:   # z Ctrl+Shift albo sama litera
            self.chosen.emit(chr(event.key()))

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        if self.waiting:
            self.set_key(self._key, taken=self._taken)


class SettingsView(QWidget):
    """Jedna krótka kolumna, bez zakładek i bez „Zapisz”: każda zmiana działa od razu."""

    read_aloud_changed = Signal(bool)
    save_talks_changed = Signal(bool)
    talks_folder_requested = Signal()
    talks_export_requested = Signal()
    test_export_requested = Signal()
    key_entered = Signal(str, str)          # (klucz po clean_key, źródło)
    key_page_requested = Signal()
    openai_page_requested = Signal()
    delete_key_requested = Signal(str)      # "openai" | "gemini"
    quick_remove_requested = Signal(str)
    quick_undo_requested = Signal()
    quick_restore_requested = Signal()
    forget_requested = Signal(str)
    remember_requested = Signal(str)
    resized = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(4)

        self.read_aloud = self._check(texts.READ_ALOUD, self.read_aloud_changed)   # tylko z kluczem OpenAI
        self.read_aloud.hide()
        lay.addWidget(self.read_aloud)
        self.save_talks = self._check(texts.SAVE_TALKS, self.save_talks_changed)
        lay.addWidget(self.save_talks)
        self.open_talks = link_button(texts.OPEN_TALKS, parent=self)
        self.open_talks.setStyleSheet("padding-left: 28px;")   # pod napisem pola wyboru, do którego należy
        self.open_talks.clicked.connect(self.talks_folder_requested)
        self.open_talks.hide()
        self.save_talks.toggled.connect(self.open_talks.setVisible)
        lay.addWidget(self.open_talks, 0, Qt.AlignmentFlag.AlignLeft)
        self.export_talks = link_button(texts.EXPORT_TALKS, parent=self)
        self.export_talks.setStyleSheet("padding-left: 28px;")
        self.export_talks.clicked.connect(self.talks_export_requested)
        self.export_talks.hide()
        self.save_talks.toggled.connect(self.export_talks.setVisible)
        self.save_talks.toggled.connect(self.resized)
        lay.addWidget(self.export_talks, 0, Qt.AlignmentFlag.AlignLeft)
        self.test_note: NoteBox | None = None
        if tester_mode():
            self.save_talks.hide()   # zapis i tak działa zawsze
            lay.addWidget(label(texts.TEST_TITLE, wrap=True, parent=self))
            self.test_note = NoteBox(texts.TEST_NOTE, self)
            lay.addWidget(self.test_note)
            self.test_export = outline_button(texts.TEST_EXPORT, self)
            self.test_export.clicked.connect(self.test_export_requested)
            lay.addWidget(self.test_export)
            self.review = Review(self)
            self.review.hide()
            self.review.marked.connect(self.resized)
            lay.addWidget(self.review)

        self.stop_key = StopKeyRow(self)
        lay.addWidget(self.stop_key)

        # klucze
        self.keys = Fold(self)
        self.paste_key = link_button(texts.PASTE_NEW_KEY, parent=self.keys)
        self.paste_key.clicked.connect(lambda: self.paste())
        self.keys.row.addWidget(self.paste_key)
        lay.addWidget(self.keys)
        self.key_result = label("", "hint", wrap=True, parent=self)
        self.key_result.hide()
        lay.addWidget(self.key_result)
        self._replace = None   # co zrobić po „Podmień klucz”; klucza nie trzymamy nigdzie indziej
        self.key_question = QWidget(self)
        asked = QVBoxLayout(self.key_question)
        asked.setContentsMargins(0, 0, 0, 4)
        asked.setSpacing(6)
        self.key_question_text = label("", wrap=True, parent=self.key_question)
        asked.addWidget(self.key_question_text)
        answers = QHBoxLayout()
        self.replace_key = outline_button(texts.REPLACE_KEY, self.key_question)
        self.replace_key.clicked.connect(lambda: self._answer_replace(True))
        self.keep_key = outline_button(texts.KEEP_KEY, self.key_question)
        self.keep_key.clicked.connect(lambda: self._answer_replace(False))
        answers.addWidget(self.replace_key)
        answers.addWidget(self.keep_key)
        answers.addStretch(1)
        asked.addLayout(answers)
        self.key_question.hide()
        lay.addWidget(self.key_question)
        lay.addWidget(self.keys.body)
        self.main_key = label("", wrap=True, parent=self.keys.body)
        self.keys.inside.addWidget(self.main_key)
        where = link_button(texts.KEY_WHERE, parent=self.keys.body)
        where.setStyleSheet("padding-left: 0;")
        where.clicked.connect(self.key_page_requested)
        self.keys.inside.addWidget(where, 0, Qt.AlignmentFlag.AlignLeft)
        self.keys.inside.addWidget(label(texts.COMMUNITY_KEYS, parent=self.keys.body))
        # Każdy klucz rad graczy we własnym wierszu, słowami jak główny klucz („zapisany ✓” / „brak”).
        # Jeden wiersz „OpenAI — · Gemini —” był szyfrem, a „Usuń klucz na zawsze” rozpychał go poza zwój.
        self.community_labels: dict[str, QLabel] = {}
        self.community_remove: dict[str, object] = {}
        self.community_paste: dict[str, object] = {}
        for provider in ("openai", "gemini"):
            row = QWidget(self.keys.body)
            cl = QHBoxLayout(row)
            cl.setContentsMargins(12, 0, 0, 0)
            cl.setSpacing(4)
            lab = label("", parent=row)
            self.community_labels[provider] = lab
            cl.addWidget(lab)
            paste = link_button(texts.PASTE_KEY, texts.PASTE_KEY_TIP.format(name=KEY_NAMES[provider]), parent=row)
            paste.clicked.connect(lambda _=False, p=provider: self.paste(p))
            self.community_paste[provider] = paste
            cl.addWidget(paste)
            rm = link_button(texts.REMOVE, parent=row)
            rm.clicked.connect(lambda _=False, p=provider: self._remove_clicked(p))
            self.community_remove[provider] = rm
            cl.addWidget(rm)
            cl.addStretch(1)
            row.setFixedHeight(28)
            self.keys.inside.addWidget(row)
        where_openai = link_button(texts.OPENAI_KEY_WHERE, parent=self.keys.body)
        where_openai.setStyleSheet("padding-left: 0;")
        where_openai.clicked.connect(self.openai_page_requested)
        self.keys.inside.addWidget(where_openai, 0, Qt.AlignmentFlag.AlignLeft)
        self.key_field = KeyField(self.keys.body)
        self.key_field.setPlaceholderText(texts.KEY_PLACEHOLDER)
        self.key_field.setAccessibleName("Klucz")
        self.key_field.key_entered.connect(self.key_entered)
        self.keys.inside.addWidget(self.key_field)
        self._armed: str | None = None
        self._arm_timer = QTimer(self)
        self._arm_timer.setSingleShot(True)
        self._arm_timer.setInterval(5000)
        self._arm_timer.timeout.connect(self._disarm)

        # przyciski w rozmowie
        self.quick = Fold(self)
        lay.addWidget(self.quick)
        lay.addWidget(self.quick.body)
        self.quick_rows = QVBoxLayout()
        self.quick_rows.setSpacing(0)
        self.quick.inside.addLayout(self.quick_rows)
        self.quick_note = QWidget(self.quick.body)
        nl = QHBoxLayout(self.quick_note)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(0)
        self.quick_note_label = label("", "hint", parent=self.quick_note)
        nl.addWidget(self.quick_note_label)
        self.quick_undo = link_button(texts.UNDO, parent=self.quick_note)
        self.quick_undo.clicked.connect(self.quick_undo_requested)
        nl.addWidget(self.quick_undo)
        nl.addStretch(1)
        self.quick_note.hide()
        self.quick.inside.addWidget(self.quick_note)
        restore = link_button(texts.QUICK_RESTORE, parent=self.quick.body)
        restore.setStyleSheet("padding-left: 0;")
        restore.clicked.connect(self.quick_restore_requested)
        self.quick.inside.addWidget(restore, 0, Qt.AlignmentFlag.AlignLeft)

        # pamięć kampanii
        lay.addSpacing(6)
        lay.addWidget(label(texts.SET_MEMORY, "section", parent=self))
        self.memory_rows = QVBoxLayout()
        self.memory_rows.setSpacing(0)
        lay.addLayout(self.memory_rows)
        self.plans_title = label(texts.SET_PLANS, "section", parent=self)
        lay.addWidget(self.plans_title)
        self.plan_rows = QVBoxLayout()
        self.plan_rows.setSpacing(0)
        lay.addLayout(self.plan_rows)
        self.set_memory(False, ())

        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._hide_quick_note)
        self._key_timer = QTimer(self)
        self._key_timer.setSingleShot(True)
        self._key_timer.setInterval(10000)
        self._key_timer.timeout.connect(self._hide_key_result)

    def _check(self, text: str, changed) -> CheckBox:
        box = CheckBox(text, self)
        box.setCursor(Qt.CursorShape.PointingHandCursor)
        box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        box.toggled.connect(changed)
        return box

    # ------------------------------------------------------------------ klucze

    def show_review(self, rows: list[dict]) -> None:
        self.review.show_rows(rows)
        self.review.setVisible(bool(rows))
        self.test_export.setVisible(not rows)
        self.resized.emit()

    def set_key_status(self, main_saved: bool, community: dict[str, bool], dead: Collection[str] = ()) -> None:
        self.keys.set_text(texts.KEYS_MISSING if not main_saved else texts.KEYS_SAVED if community.get("openai")
                           else texts.KEYS_NO_OPENAI)
        self.keys.name.setStyleSheet("" if main_saved else f"border-left: 3px solid {theme.ERROR}; padding-left: 6px;")
        if not main_saved:
            self.keys.open()
        self.main_key.setText(texts.MAIN_KEY_SAVED if main_saved else texts.MAIN_KEY_MISSING)
        names = {"openai": "OpenAI", "gemini": "Gemini"}
        for provider, lab in self.community_labels.items():
            saved = community.get(provider, False)
            lab.setText(texts.COMMUNITY_KEY_ROW.format(name=names[provider],
                                                       state=texts.KEY_STATE_SAVED if saved else texts.KEY_STATE_NONE))
            self.community_remove[provider].setVisible(saved)
        for kind in (k for k in ("openai", "anthropic") if k in dead):   # zapisany, ale dostawca go odrzuca
            self.keys.set_text(texts.KEY_DEAD_SHORT.format(name=KEY_NAMES[kind]))
            row = self.main_key if kind == "anthropic" else self.community_labels[kind]
            row.setText(texts.COMMUNITY_KEY_ROW.format(name=KEY_NAMES[kind], state=texts.KEY_STATE_DEAD))
        self._disarm()

    def _remove_clicked(self, provider: str) -> None:
        if self._armed == provider:
            self._disarm()
            self.delete_key_requested.emit(provider)
            return
        self._disarm()
        self._armed = provider
        button = self.community_remove[provider]
        button.setText(texts.REMOVE_KEY_FOREVER)
        set_prop(button, "danger", True)
        self._arm_timer.start()

    def _disarm(self) -> None:
        if self._armed:
            button = self.community_remove[self._armed]
            button.setText(texts.REMOVE)
            set_prop(button, "danger", False)
        self._armed = None

    def paste(self, wanted: str = "") -> None:
        """Ze schowka; ``wanted``: z wiersza jednej usługi, więc klucza innej tam nie bierzemy."""
        key = clean_key(QApplication.clipboard().text())
        found = classify_key(key)
        if isinstance(wanted, str) and wanted and found in KEY_NAMES and found != wanted:
            self.show_key_result(texts.WRONG_KEY.format(found=KEY_NAMES[found], wanted=KEY_NAMES[wanted]), True)
            return
        self.key_entered.emit(key, "clipboard")

    def ask_replace_key(self, name: str, replace) -> None:
        """Podmiana jest nieodwracalna, więc najpierw pytamy. Wyjście z Ustawień znaczy „zostaw stary”."""
        self._hide_key_result()
        self._replace = replace
        self.key_question_text.setText(texts.REPLACE_KEY_ASK.format(name=name))
        self.key_question.show()
        self.resized.emit()

    def _answer_replace(self, yes: bool) -> None:
        replace = self._forget_question()
        if yes and replace is not None:
            replace()
        elif not yes:
            self.show_key_result(texts.KEY_KEPT)

    def _forget_question(self):
        replace, self._replace = self._replace, None
        self.key_question.hide()
        self.resized.emit()
        return replace

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if self._replace is not None:
            self._forget_question()

    def show_key_result(self, text: str, error: bool = False) -> None:
        if self._replace is not None:   # nowe wklejenie z błędem: poprzednie pytanie już nie obowiązuje
            self._forget_question()
        self.key_result.setText(text)
        set_prop(self.key_result, "warn", error)
        self.key_result.show()
        self._key_timer.start()
        self.resized.emit()

    def _hide_key_result(self) -> None:
        self.key_result.hide()
        self.resized.emit()

    # ------------------------------------------------------------------ przyciski w rozmowie

    def set_quick_actions(self, items: list[QuickAction]) -> None:
        self.quick.set_text(texts.SET_QUICK.format(n=len(items)))
        while self.quick_rows.count():
            w = self.quick_rows.takeAt(0).widget()
            if w:
                discard(w)
        for action in items:
            row = QWidget(self.quick.body)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(4)
            name = label(action.label, parent=row)
            name.setFont(theme.font(14))
            name.setToolTip(action.prompt)
            rl.addWidget(name, 1)
            rm = link_button(texts.REMOVE, parent=row)
            rm.clicked.connect(lambda _=False, lab=action.label: self.quick_remove_requested.emit(lab))
            rl.addWidget(rm)
            self.quick_rows.addWidget(row)
        self.resized.emit()

    def show_quick_note(self, text: str, undo: bool = False, ms: int = 8000) -> None:
        self.quick_note_label.setText(text)
        self.quick_undo.setVisible(undo)
        self.quick_note.show()
        self._note_timer.start(ms)
        self.resized.emit()

    def _hide_quick_note(self) -> None:
        self.quick_note.hide()
        self.resized.emit()

    # ------------------------------------------------------------------ pamięć kampanii

    def set_memory(self, known: bool, entries: tuple[MemoryEntry, ...]) -> None:
        """Ustalenia z tej kampanii, najnowsze na górze. Usunięty wpis zostaje na swoim miejscu z „Cofnij”."""
        plans = [entry for entry in entries if entry.plan] if known else []
        entries = [entry for entry in entries if not entry.plan] if known else []
        for rows in (self.memory_rows, self.plan_rows):
            while rows.count():
                discard(rows.takeAt(0).widget())
        if not entries:
            self.memory_rows.addWidget(NoteRow(texts.MEMORY_EMPTY if known else texts.MEMORY_UNKNOWN, parent=self))
        self.plans_title.setVisible(bool(plans))   # bez planów nie ma o czym mówić
        for rows, items in ((self.memory_rows, reversed(entries)), (self.plan_rows, plans)):
            for entry in items:
                rows.addWidget(self._memory_row(entry))
        self.resized.emit()

    def _memory_row(self, entry: MemoryEntry) -> NoteRow:
        text = texts.with_dates(entry.text_pl)
        if entry.removed:
            row = NoteRow(texts.MEMORY_REMOVED.format(text=text), texts.UNDO, parent=self)
            row.link_clicked.connect(lambda: self.remember_requested.emit(entry.id))
            return row
        date = texts.game_date_pl(entry.game_date)
        row = NoteRow(text + (f" ({date})" if date else ""), texts.REMOVE, muted=False, parent=self)
        row.link_clicked.connect(lambda: self.forget_requested.emit(entry.id))
        return row
