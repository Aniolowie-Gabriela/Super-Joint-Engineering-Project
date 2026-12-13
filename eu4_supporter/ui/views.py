"""Widoki zwoju poza rozmową: „Zmiany w grze” (stan 12) i „Ustawienia” (stan 14)."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from eu4_supporter.contracts import JournalEntry
from eu4_supporter.quick_actions import QuickAction
from eu4_supporter.ui import texts, theme
from eu4_supporter.ui.keys import clean_key
from eu4_supporter.ui.widgets import (
    discard,
    CheckBox, Divider, EventsToggle, KeyField, label, link_button, outline_button, set_prop,
)

MAX_JOURNAL = 200


@dataclass(frozen=True)
class JournalItem:
    entry: JournalEntry
    event_title: str = ""
    option_text: str = ""
    reason_pl: str = ""

    @property
    def is_event(self) -> bool:
        return bool(self.event_title)


def entry_when(entry: JournalEntry) -> str:
    return texts.game_date_pl(entry.game_date) or entry.at.strftime("%H:%M")


class JournalRow(QWidget):
    toggle_clicked = Signal(bool)

    def __init__(self, item: JournalItem, auto_events: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.item = item
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 3, 0, 3)
        lay.setSpacing(1)
        when = label(entry_when(item.entry), "muted", parent=self)
        lay.addWidget(when)
        text = item.entry.text_pl + (" ›" if item.is_event else "")
        self.text = label(text, wrap=True, parent=self)
        self.text.setFont(theme.font(14))
        lay.addWidget(self.text)
        self.details: QWidget | None = None
        if item.is_event:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.details = QWidget(self)
            dl = QVBoxLayout(self.details)
            dl.setContentsMargins(8, 2, 0, 2)
            dl.setSpacing(2)
            dl.addWidget(label(texts.JOURNAL_CHOSE.format(option=item.option_text), wrap=True, parent=self.details))
            why = label(texts.JOURNAL_WHY.format(reason=texts.shorten(item.reason_pl, 140)), "muted", wrap=True,
                        parent=self.details)
            dl.addWidget(why)
            self.toggle = EventsToggle(texts.EVENTS_LABEL, texts.EVENTS_YOU, texts.EVENTS_SUPPORTER, self.details)
            self.toggle.setFixedSize(122, 40)
            self.toggle.setChecked(auto_events)
            self.toggle.clicked.connect(lambda: self.toggle_clicked.emit(self.toggle.isChecked()))
            dl.addWidget(self.toggle)
            self.details.hide()
            lay.addWidget(self.details)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self.details is not None and event.button() == Qt.MouseButton.LeftButton:
            self.details.setVisible(not self.details.isVisible())
            self.text.setText(self.item.entry.text_pl + (" ▾" if self.details.isVisible() else " ›"))
        super().mouseReleaseEvent(event)


class JournalView(QWidget):
    toggle_clicked = Signal(bool)
    resized = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.items: list[JournalItem] = []
        self.auto_events = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(label(texts.JOURNAL_NOTE, "muted", wrap=True, parent=self))
        lay.addWidget(Divider(self))
        self.empty = label(texts.JOURNAL_EMPTY, wrap=True, parent=self)
        lay.addWidget(self.empty)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        lay.addLayout(self.rows)

    def add(self, item: JournalItem) -> None:
        self.items.insert(0, item)
        row = JournalRow(item, self.auto_events, self)
        row.toggle_clicked.connect(self.toggle_clicked)
        self.rows.insertWidget(0, row)
        while len(self.items) > MAX_JOURNAL:
            self.items.pop()
            old = self.rows.takeAt(self.rows.count() - 1).widget()
            if old:
                discard(old)
        self.empty.setVisible(not self.items)
        self.resized.emit()

    def set_auto_events(self, value: bool) -> None:
        self.auto_events = value
        for i in range(self.rows.count()):
            row = self.rows.itemAt(i).widget()
            if isinstance(row, JournalRow) and row.details is not None:
                row.toggle.setChecked(value)


class SettingsView(QWidget):
    """Jedna kolumna, bez zakładek i bez „Zapisz”: każda zmiana działa od razu."""

    toggle_clicked = Signal(bool)
    lock_mouse_changed = Signal(bool)
    key_entered = Signal(str, str)          # (klucz po clean_key, źródło)
    key_page_requested = Signal()
    delete_key_requested = Signal(str)      # "openai" | "gemini"
    quick_remove_requested = Signal(str)
    quick_undo_requested = Signal()
    quick_restore_requested = Signal()
    resized = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(4)

        # 1. Wydarzenia
        lay.addWidget(label(texts.SET_EVENTS, "section", parent=self))
        self.toggle = EventsToggle(texts.EVENTS_LABEL, texts.EVENTS_YOU, texts.EVENTS_SUPPORTER, self)
        self.toggle.setFixedSize(122, 40)
        self.toggle.clicked.connect(lambda: self.toggle_clicked.emit(self.toggle.isChecked()))
        lay.addWidget(self.toggle)
        lay.addSpacing(6)

        # 2. Mysz
        lay.addWidget(label(texts.SET_MOUSE, "section", parent=self))
        self.lock_mouse = CheckBox(texts.LOCK_MOUSE, self)
        self.lock_mouse.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_mouse.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.lock_mouse.toggled.connect(self.lock_mouse_changed)
        lay.addWidget(self.lock_mouse)
        self.mouse_stop = label(texts.LOCK_MOUSE_STOP, "muted", wrap=True, parent=self)
        lay.addWidget(self.mouse_stop)
        self.mouse_note = label("", "hint", wrap=True, parent=self)
        self.mouse_note.hide()
        lay.addWidget(self.mouse_note)
        lay.addSpacing(6)

        # 3. Klucze
        self.keys_anchor = label(texts.SET_KEYS, "section", parent=self)
        lay.addWidget(self.keys_anchor)
        self.main_key = label("", wrap=True, parent=self)
        lay.addWidget(self.main_key)
        lay.addWidget(label(texts.COMMUNITY_KEYS, parent=self))
        # Każdy klucz rad graczy we własnym wierszu, słowami jak główny klucz („zapisany ✓” / „brak”).
        # Jeden wiersz „OpenAI — · Gemini —” był szyfrem, a „Usuń klucz na zawsze” rozpychał go poza zwój.
        self.community_labels: dict[str, QLabel] = {}
        self.community_remove: dict[str, object] = {}
        for provider in ("openai", "gemini"):
            row = QWidget(self)
            cl = QHBoxLayout(row)
            cl.setContentsMargins(12, 0, 0, 0)
            cl.setSpacing(4)
            lab = label("", parent=row)
            self.community_labels[provider] = lab
            cl.addWidget(lab)
            rm = link_button(texts.REMOVE, parent=row)
            rm.clicked.connect(lambda _=False, p=provider: self._remove_clicked(p))
            self.community_remove[provider] = rm
            cl.addWidget(rm)
            cl.addStretch(1)
            row.setFixedHeight(28)
            lay.addWidget(row)
        self._armed: str | None = None
        self._arm_timer = QTimer(self)
        self._arm_timer.setSingleShot(True)
        self._arm_timer.setInterval(5000)
        self._arm_timer.timeout.connect(self._disarm)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.key_field = KeyField(self)
        self.key_field.setPlaceholderText(texts.KEY_FIELD_PLACEHOLDER)
        self.key_field.setFixedHeight(32)
        self.key_field.key_entered.connect(self.key_entered)
        key_row.addWidget(self.key_field, 1)
        self.paste = outline_button(texts.PASTE, self)
        self.paste.setFixedHeight(32)
        self.paste.clicked.connect(self._paste)
        key_row.addWidget(self.paste)
        lay.addLayout(key_row)
        self.key_result = label("", "hint", wrap=True, parent=self)
        self.key_result.hide()
        lay.addWidget(self.key_result)
        where = link_button(texts.KEY_WHERE, parent=self)
        where.clicked.connect(self.key_page_requested)
        lay.addWidget(where, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addSpacing(6)

        # 4. Szybkie akcje
        self.quick_anchor = label(texts.SET_QUICK, "section", parent=self)
        lay.addWidget(self.quick_anchor)
        self.quick_rows = QVBoxLayout()
        self.quick_rows.setSpacing(0)
        lay.addLayout(self.quick_rows)
        self.quick_note = QWidget(self)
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
        lay.addWidget(self.quick_note)
        restore = link_button(texts.QUICK_RESTORE, parent=self)
        restore.clicked.connect(self.quick_restore_requested)
        lay.addWidget(restore, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(label(texts.QUICK_HOW, "muted", wrap=True, parent=self))
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._hide_quick_note)
        self._key_timer = QTimer(self)
        self._key_timer.setSingleShot(True)
        self._key_timer.setInterval(10000)
        self._key_timer.timeout.connect(self.key_result.hide)

    # ------------------------------------------------------------------ klucze

    def set_key_status(self, main_saved: bool, community: dict[str, bool]) -> None:
        self.main_key.setText(texts.MAIN_KEY_SAVED if main_saved else texts.MAIN_KEY_MISSING)
        set_prop(self.main_key, "warn", not main_saved)
        self.main_key.setStyleSheet("" if main_saved else
                                    f"border-left: 3px solid {theme.ERROR}; padding-left: 6px;")
        names = {"openai": "OpenAI", "gemini": "Gemini"}
        for provider, lab in self.community_labels.items():
            saved = community.get(provider, False)
            lab.setText(texts.COMMUNITY_KEY_ROW.format(name=names[provider],
                                                       state=texts.KEY_STATE_SAVED if saved else texts.KEY_STATE_NONE))
            self.community_remove[provider].setVisible(saved)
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

    def _paste(self) -> None:
        self.key_entered.emit(clean_key(QApplication.clipboard().text()), "clipboard")

    def show_key_result(self, text: str, error: bool = False) -> None:
        self.key_result.setText(text)
        set_prop(self.key_result, "warn", error)
        self.key_result.show()
        self._key_timer.start()
        self.resized.emit()

    def focus_key_field(self) -> None:
        self.key_field.setFocus()

    # ------------------------------------------------------------------ szybkie akcje

    def set_quick_actions(self, items: list[QuickAction]) -> None:
        while self.quick_rows.count():
            w = self.quick_rows.takeAt(0).widget()
            if w:
                discard(w)
        for action in items:
            row = QWidget(self)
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

    def set_stop_hotkey_taken(self, taken: bool) -> None:
        self.mouse_note.setText(texts.STOP_HOTKEY_TAKEN if taken else "")
        self.mouse_note.setVisible(taken)

