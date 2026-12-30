"""Karta jednej tury rozmowy: pytanie, praca na żywo, odpowiedź, źródła, błąd (docs/ux-spec.md, stany 5–8, 13)."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from eu4_supporter.contracts import JournalEntry, Source
from eu4_supporter.ui import texts, theme
from eu4_supporter.ui.suggestions import SuggestionsView
from eu4_supporter.ui.rating import NoteBox, RateRow
from eu4_supporter.ui.widgets import (
    discard, AutoHeightBrowser, NoteRow, label, link_button, open_external, outline_button,
)

MAX_SOURCES = 5
SOURCE_TEXT_WIDTH = 290   # szerokość tekstu linku źródła w zwoju 340 px (bez marginesów i paska)

# stany tury po stronie UI
PENDING = "pending"     # wysłana do rdzenia, czeka na TurnStarted
QUEUED = "queued"       # w kolejce UI
RUNNING = "running"
FINISHED = "finished"
FAILED = "failed"
STOPPED = "stopped"
UNSENT = "unsent"       # zdjęta z kolejki (Zatrzymaj / Nowa rozmowa)


def split_verdict(markdown: str) -> tuple[str, str]:
    """Pierwszy akapit = werdykt (bez znaczników), reszta = treść markdown."""
    text = markdown.strip()
    if not text:
        return "", ""
    parts = re.split(r"\n\s*\n", text, maxsplit=1)
    first = parts[0].strip()
    rest = parts[1].strip() if len(parts) > 1 else ""
    if first.startswith(("- ", "* ", "1. ")) and rest == "":
        return "", text
    verdict = re.sub(r"^#+\s*", "", first)
    verdict = re.sub(r"(\*\*|__|`)", "", verdict)
    verdict = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", verdict)
    return " ".join(verdict.split()), rest


def source_text(source: Source, width: int | None = None) -> str:
    """„Poland guide 1.37 · reddit.com ↗”: tytuł do 40 znaków (i do szerokości), domena zawsze cała."""
    title = texts.shorten(source.title or source.url, 40)
    domain = urlparse(source.url).netloc.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    tail = f" · {domain} ↗" if domain else " ↗"
    if width is not None:
        fm = QFontMetrics(theme.font(13))
        title = fm.elidedText(title, Qt.TextElideMode.ElideRight, max(40, width - fm.horizontalAdvance(tail)))
    return title + tail


class Bubble(QLabel):
    """Dymek gracza (tło #2B241C)."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setFont(theme.font(15))
        self.setContentsMargins(10, 7, 10, 7)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 3, 3)
        p.fillPath(path, QColor(theme.BUBBLE))
        p.end()
        super().paintEvent(event)


class Stripe(QWidget):
    """Kontener z paskiem 3 px z lewej (błąd tury)."""

    def __init__(self, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.color = color

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(0, 0, 3, self.height(), QColor(self.color))


class TurnCard(QWidget):
    remove_requested = Signal(object)
    resend_requested = Signal(object)
    stop_requested = Signal()
    save_requested = Signal(object, str)     # (karta, nazwa przycisku)
    save_link_clicked = Signal(object)
    paste_key_requested = Signal(object)
    settings_requested = Signal()
    undo_save_requested = Signal(object)
    undo_memory_requested = Signal(object)
    link_opened = Signal(str)
    resized = Signal()

    def __init__(self, prompt: str, display: str | None = None, *, quick: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.prompt = prompt                  # pełne polecenie dla rdzenia
        self.display = display or prompt      # co widzi gracz w dymku
        self.quick = quick                    # z szybkiej akcji (bez „Zapisz jako przycisk”)
        self.approves: int | None = None      # zgoda na propozycję o tym numerze, a nie pytanie do modelu
        self.said = ""                        # co z odpowiedzi przeczytać na głos (i pokazać nad paskiem)
        self.memory = ("", False)             # (co zapamiętałem w tej turze, czy da się cofnąć)
        self.turn_id: int | None = None
        self.state = PENDING
        self.actions: list[JournalEntry] = []
        self.answer = ""
        self.verdict = ""
        self.error = ""
        self.dimmed = False
        self._pending_render = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        self.bubble = Bubble(self.display, self)
        lay.addWidget(self.bubble)

        # ostatni wiersz karty: kolejka / nie wysłane / zapisz jako przycisk
        self.meta = QWidget(self)
        ml = QHBoxLayout(self.meta)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)
        self.meta_note = label("", "muted", parent=self.meta)
        ml.addWidget(self.meta_note)
        self.meta_link = link_button("", parent=self.meta)
        self.meta_link.clicked.connect(self._meta_clicked)
        ml.addWidget(self.meta_link)
        ml.addStretch(1)
        self.meta.hide()
        self._meta_action = ""

        # edycja nazwy przycisku
        self.name_row = QWidget(self)
        nl = QHBoxLayout(self.name_row)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(6)
        self.name_field = QLineEdit(self.name_row)
        self.name_field.setObjectName("nameField")
        self.name_field.setPlaceholderText(texts.BUTTON_NAME)
        self.name_field.setMaxLength(28)
        self.name_field.setMinimumHeight(32)
        self.name_field.returnPressed.connect(self._save_name)
        self.name_field.installEventFilter(self)
        nl.addWidget(self.name_field, 1)
        self.name_save = outline_button(texts.SAVE_BUTTON, self.name_row)
        self.name_save.clicked.connect(self._save_name)
        nl.addWidget(self.name_save)
        self.name_row.hide()

        # praca na żywo
        self.work = QWidget(self)
        wl = QVBoxLayout(self.work)
        wl.setContentsMargins(0, 2, 0, 0)
        wl.setSpacing(2)
        self.work_title = label(texts.WORKING_IN_TURN, "muted", parent=self.work)
        wl.addWidget(self.work_title)
        self.work_rows = QVBoxLayout()
        self.work_rows.setSpacing(1)
        wl.addLayout(self.work_rows)
        self.progress = label("", wrap=True, parent=self.work)
        self.progress.setFont(theme.font(14))
        wl.addWidget(self.progress)
        self.stop_button = QPushButton(texts.STOP_IN_TURN.format(key="X"), self.work)
        self.stop_button.setObjectName("stop")
        self.stop_button.setFixedHeight(32)
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stop_button.clicked.connect(self.stop_requested)
        stop_row = QHBoxLayout()
        stop_row.setContentsMargins(0, 4, 0, 0)
        stop_row.addWidget(self.stop_button)
        stop_row.addStretch(1)
        wl.addLayout(stop_row)
        self.work.hide()
        lay.addWidget(self.work)

        # „Zmieniłem w grze: N rzeczy ›” + rozwijana lista
        self.changed_link = link_button("", parent=self)
        self.changed_link.clicked.connect(self._toggle_changes)
        self.changed_link.hide()
        lay.addWidget(self.changed_link)
        self.changes = QWidget(self)
        self.changes_lay = QVBoxLayout(self.changes)
        self.changes_lay.setContentsMargins(6, 0, 0, 0)
        self.changes_lay.setSpacing(1)
        self.changes.hide()
        lay.addWidget(self.changes)

        # odpowiedź
        self.verdict_label = label("", "verdict", wrap=True, parent=self)
        self.verdict_label.setFont(theme.font(16, QFont.Weight.DemiBold))
        self.verdict_label.hide()
        lay.addWidget(self.verdict_label)
        self.body = AutoHeightBrowser(self)
        self.body.link_opened.connect(self.link_opened)
        self.body.height_changed.connect(self.resized)   # zmiana szerokości zawija tekst inaczej
        self.body.hide()
        lay.addWidget(self.body)
        self.memory_row = NoteRow(link=texts.UNDO, parent=self)
        self.memory_row.link.hide()
        self.memory_row.link_clicked.connect(lambda: self.undo_memory_requested.emit(self))
        self.memory_row.hide()
        lay.addWidget(self.memory_row)

        # zatrzymany
        self.stopped_row = QWidget(self)
        sl = QVBoxLayout(self.stopped_row)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        sl.addWidget(label(texts.STOPPED_IN_TURN, wrap=True, parent=self.stopped_row))
        self.stopped_resend = link_button(texts.RESEND, parent=self.stopped_row)
        self.stopped_resend.clicked.connect(lambda: self.resend_requested.emit(self))
        sl.addWidget(self.stopped_resend, 0, Qt.AlignmentFlag.AlignLeft)
        self.stopped_row.hide()
        lay.addWidget(self.stopped_row)

        # błąd
        self.error_box = Stripe(theme.ERROR, self)
        el = QVBoxLayout(self.error_box)
        el.setContentsMargins(12, 4, 0, 4)
        el.setSpacing(6)
        self.error_label = label("", wrap=True, parent=self.error_box)
        el.addWidget(self.error_label)
        self.error_button = outline_button(texts.RESEND, self.error_box)
        self.error_button.clicked.connect(self._error_clicked)
        el.addWidget(self.error_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.error_box.hide()
        lay.addWidget(self.error_box)

        # źródła
        self.sources_box = QWidget(self)
        srl = QVBoxLayout(self.sources_box)
        srl.setContentsMargins(0, 2, 0, 0)
        srl.setSpacing(0)
        srl.addWidget(label(texts.SOURCES, "muted", parent=self.sources_box))
        self.sources_lay = srl
        self.sources_box.hide()
        lay.addWidget(self.sources_box)

        # wyszukiwanie Google
        self.google_box = QWidget(self)
        gl = QVBoxLayout(self.google_box)
        gl.setContentsMargins(0, 2, 0, 0)
        gl.setSpacing(4)
        gl.addWidget(label(texts.SEARCH_MORE, "muted", parent=self.google_box))
        self.suggestions = SuggestionsView(self.google_box)
        self.suggestions.link_opened.connect(self.link_opened)
        gl.addWidget(self.suggestions)
        self.google_box.hide()
        lay.addWidget(self.google_box)
        self.own_view: NoteBox | None = None  # tylko w wersji dla testera
        self.rating: RateRow | None = None    # tylko w wersji dla testera, po zakończonej odpowiedzi
        lay.addWidget(self.meta)
        lay.addWidget(self.name_row)

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(100)
        self._render_timer.timeout.connect(self._render_answer)

    # ------------------------------------------------------------------ stan

    def set_queued(self) -> None:
        self.state = QUEUED
        self._set_meta(texts.QUEUED + " ·", texts.QUEUE_REMOVE, "remove")

    def set_pending(self) -> None:
        self.state = PENDING
        self._hide_meta()

    def set_unsent(self) -> None:
        self.state = UNSENT
        if self.approves is not None:   # zgody nie wysyła się drugi raz: wraca karta zgody albo już jej nie ma
            self._set_meta(texts.NOT_SENT, "", "")
        else:
            self._set_meta(texts.NOT_SENT + " ·", texts.RESEND, "resend")

    def start(self, turn_id: int) -> None:
        self.turn_id = turn_id
        self.state = RUNNING
        self._hide_meta()
        self.error_box.hide()
        self.work.show()
        self.stop_button.show()
        if not self.progress.text():
            self.progress.setText("… " + texts.READING)

    def set_progress(self, text: str) -> None:
        self.work.show()
        self.progress.setText("… " + text)

    def add_action(self, entry: JournalEntry) -> None:
        self.actions.append(entry)
        row = label("✓ " + entry.text_pl, "muted", wrap=True, parent=self.work)
        self.work_rows.addWidget(row)
        self.work.show()

    def add_delta(self, text: str) -> None:
        self.answer += text
        if not self._render_timer.isActive():
            self._render_timer.start()

    def finish(self, answer: str, sources, actions) -> None:
        self.state = FINISHED
        self._render_timer.stop()
        if actions:
            self.actions = list(actions)
        self.answer = answer or self.answer
        self.work.hide()
        self._show_changes()
        self._render_answer()
        self._set_sources(sources)

    def fail(self, message: str) -> None:
        self.state = FAILED
        self.error = message
        self._render_timer.stop()
        self.work.hide()
        self._show_changes()
        if self.answer:
            self._render_answer()
        self.error_label.setText(message)
        self.error_button.setText(texts.PASTE_NEW_KEY if self.is_key_error() else texts.RESEND)
        self.error_button.setVisible(self.approves is None or self.is_key_error())
        self.error_box.show()

    def is_key_error(self) -> bool:
        return self.state == FAILED and "klucz" in self.error.lower()

    def stopped(self, actions, message: str = "") -> None:
        """``message``: co z przerwanych zmian w grze już zrobiłem, a czego nie."""
        self.state = STOPPED
        self.answer = message or self.answer
        self._render_timer.stop()
        if actions:
            self.actions = list(actions)
            while self.work_rows.count():
                w = self.work_rows.takeAt(0).widget()
                if w:
                    discard(w)
            for entry in self.actions:
                self.work_rows.addWidget(label("✓ " + entry.text_pl, "muted", wrap=True, parent=self.work))
        self.progress.hide()
        self.stop_button.hide()
        self.work_title.setVisible(bool(self.actions))
        self.work.setVisible(bool(self.actions) and not message)
        if self.answer:
            self._render_answer()
        self.stopped_resend.setVisible(self.approves is None)
        self.stopped_row.show()

    def mark_stopping(self) -> None:
        self.progress.setText("… " + texts.STOPPING)
        self.stop_button.setEnabled(False)

    def set_stop_hint(self, key: str) -> None:
        """``key``: litera skrótu; pusta, gdy zajął go inny program."""
        self.stop_button.setText(texts.STOP_IN_TURN.format(key=key) if key else texts.STOP)

    def set_dimmed(self) -> None:
        self.dimmed = True
        effect = QGraphicsOpacityEffect(self)
        effect.setOpacity(0.45)
        self.setGraphicsEffect(effect)
        self.show_save_link(False)
        self.show_memory_undo(False)

    def show_save_link(self, show: bool) -> None:
        """„Zapisz jako przycisk” tylko pod ostatnią zakończoną turą (i nie dla szybkich akcji)."""
        if show and not self.quick and self.state == FINISHED and not self.dimmed:
            self._set_meta("", texts.SAVE_AS_BUTTON, "save")
        elif self._meta_action == "save":
            self._hide_meta()
            self.name_row.hide()

    def set_memory(self, text: str, undo: bool) -> None:
        """Co zapamiętałem w tej turze. „Cofnij” pokazuje dopiero ``show_memory_undo`` pod ostatnią odpowiedzią."""
        shown = not self.memory_row.link.isHidden()
        self.memory = (text, undo)
        self.memory_row.label.setText(texts.with_dates(text))
        self.memory_row.setVisible(bool(text))
        self.show_memory_undo(shown)

    def show_memory_undo(self, show: bool) -> None:
        self.memory_row.link.setVisible(show and self.memory[1] and not self.dimmed)
        self.resized.emit()

    def show_save_note(self, text: str, link: str = "", action: str = "") -> None:
        self.name_row.hide()
        self._set_meta(text, link, action)

    def set_suggestions(self, html: list[str]) -> None:
        self.suggestions.set_html(html)
        self.google_box.setVisible(bool(self.suggestions.html))

    def ask_own_view(self) -> NoteBox:
        """Zdanie testera, zanim zobaczy odpowiedź: po niej łatwo już tylko przytaknąć."""
        self.own_title = label(texts.OWN_VIEW, wrap=True, parent=self)
        self.own_view = NoteBox(texts.OWN_VIEW_FIELD, self)
        at = self.layout().indexOf(self.work) + 1
        self.layout().insertWidget(at, self.own_title)
        self.layout().insertWidget(at + 1, self.own_view)
        self.resized.emit()
        return self.own_view

    def close_own_view(self) -> None:
        if self.own_view is not None:
            self.own_view.lock()
            empty = not self.own_view.field.toPlainText().strip()
            self.own_title.setVisible(not empty)
            self.own_view.setVisible(not empty)
            self.resized.emit()

    def ask_for_rating(self) -> "RateRow":
        if self.rating is None:
            self.rating = RateRow(self)
            self.layout().insertWidget(self.layout().indexOf(self.meta), self.rating)
            self.resized.emit()
        return self.rating

    # ------------------------------------------------------------------ wnętrze

    def ready(self) -> bool:
        """Nic już się tu nie dopisze: odpowiedź jest cała albo jej nie będzie."""
        return self.state in (FINISHED, STOPPED, FAILED)

    def height_at(self, width: int) -> int:
        """Wysokość karty przy szerokości ``width``, zanim okno ją dostanie."""
        height = self.layout().totalHeightForWidth(width)
        return height if self.body.isHidden() else height - self.body.height() + self.body.height_at(width)

    def _set_meta(self, note: str, link: str, action: str) -> None:
        self._meta_action = action
        self.meta_note.setText(note)
        self.meta_note.setVisible(bool(note))
        self.meta_link.setText(link)
        self.meta_link.setVisible(bool(link))
        self.meta.show()

    def _hide_meta(self) -> None:
        self._meta_action = ""
        self.meta.hide()

    def _meta_clicked(self) -> None:
        action = self._meta_action
        if action == "remove":
            self.remove_requested.emit(self)
        elif action == "resend":
            self.resend_requested.emit(self)
        elif action == "save":
            self.save_link_clicked.emit(self)
        elif action == "settings":
            self.settings_requested.emit()
        elif action == "undo":
            self.undo_save_requested.emit(self)

    def open_name_editor(self) -> None:
        self._hide_meta()
        self.name_field.setText(texts.button_label(self.display))
        self.name_row.show()
        self.name_field.setFocus()
        self.name_field.selectAll()

    def _save_name(self) -> None:
        name = " ".join(self.name_field.text().split())
        if name:
            self.save_requested.emit(self, name)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.name_field and event.type() == event.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.name_row.hide()
            self.show_save_link(True)
            return True
        return super().eventFilter(obj, event)

    def _error_clicked(self) -> None:
        if self.is_key_error():
            self.paste_key_requested.emit(self)
        else:
            self.resend_requested.emit(self)

    def _show_changes(self) -> None:
        n = len(self.actions)
        if not n:
            self.changed_link.hide()
            return
        self.changed_link.setText(texts.CHANGED.format(n=n, word=texts.things(n)))
        self.changed_link.show()
        while self.changes_lay.count():
            w = self.changes_lay.takeAt(0).widget()
            if w:
                discard(w)
        for entry in self.actions:
            self.changes_lay.addWidget(label("✓ " + entry.text_pl, "muted", wrap=True, parent=self.changes))

    def _toggle_changes(self) -> None:
        opened = self.changes.isHidden()
        self.changes.setVisible(opened)
        text = self.changed_link.text().rstrip(" ›▾")
        self.changed_link.setText(text + (" ▾" if opened else " ›"))
        self.resized.emit()

    def _render_answer(self) -> None:
        verdict, rest = split_verdict(self.answer)
        self.verdict = verdict
        self.verdict_label.setText(verdict)
        self.verdict_label.setVisible(bool(verdict))
        if rest:
            self.body.set_markdown(rest)
        self.body.setVisible(bool(rest))
        self.resized.emit()

    def _set_sources(self, sources) -> None:
        while self.sources_lay.count() > 1:
            w = self.sources_lay.takeAt(1).widget()
            if w:
                discard(w)
        shown = 0
        for source in sources or ():
            if urlparse(source.url).scheme.lower() not in ("http", "https"):
                continue
            b = link_button(source_text(source, SOURCE_TEXT_WIDTH), tooltip=source.url, parent=self.sources_box)
            b.setFixedHeight(28)
            b.clicked.connect(lambda _=False, url=source.url: self._open_source(url))
            self.sources_lay.addWidget(b)
            shown += 1
            if shown >= MAX_SOURCES:
                break
        self.sources_box.setVisible(shown > 0)

    def _open_source(self, url: str) -> None:
        if open_external(url):
            self.link_opened.emit(url)
