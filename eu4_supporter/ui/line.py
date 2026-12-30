"""Model linii zmian: kilka źródeł komunikatów, wygrywa najwyższy priorytet (docs/ux-spec.md, p. 4).

Priorytet: pytanie głosem (gracz właśnie mówi) → błąd → „Zatrzymuję się…” → Supporter mówi („Ucisz”) →
postęp pracy → przypomnienie → odpowiedź → potwierdzenia (Cofnij, 8 s) → stan gry → „Gotowy…”.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal

SLOTS = ("voice", "error", "stopping", "speech", "progress", "reminder", "answer", "confirm", "game", "recent")


@dataclass
class LineMessage:
    text: str
    suffix: str = ""                          # „ ›”, gdy klik coś otwiera
    link: str = ""                            # np. „Cofnij”, „Wyślij jeszcze raz”
    on_link: Callable[[], None] | None = None
    on_click: Callable[[], None] | None = None
    tooltip: str = ""
    pinned: bool = False                      # linia się nie zwija, dopóki to widać
    flash: bool = False                       # błysk 600 ms przy pokazaniu
    full: str = ""                            # cały tekst do pokazania w rzędzie nad linią


class ChangeLine(QObject):
    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._slots: dict[str, LineMessage] = {}
        self._generation: dict[str, int] = {}

    def set(self, slot: str, message: LineMessage, timeout_ms: int | None = None) -> None:
        assert slot in SLOTS, slot
        self._slots[slot] = message
        gen = self._generation.get(slot, 0) + 1
        self._generation[slot] = gen
        if timeout_ms:
            QTimer.singleShot(timeout_ms, self, lambda: self._expire(slot, gen))
        self.changed.emit()

    def clear(self, slot: str) -> None:
        if slot in self._slots:
            del self._slots[slot]
            self._generation[slot] = self._generation.get(slot, 0) + 1
            self.changed.emit()

    def get(self, slot: str) -> LineMessage | None:
        return self._slots.get(slot)

    def _expire(self, slot: str, gen: int) -> None:
        if self._generation.get(slot) == gen:
            self.clear(slot)

    def current(self) -> LineMessage | None:
        for slot in SLOTS:
            if slot in self._slots:
                return self._slots[slot]
        return None

    def current_slot(self) -> str | None:
        for slot in SLOTS:
            if slot in self._slots:
                return slot
        return None

    def pinned(self) -> bool:
        return any(m.pinned for m in self._slots.values())
