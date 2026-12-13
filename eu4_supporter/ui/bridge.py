"""Most zdarzeń: rdzeń woła ``sink`` ze swojego wątku, UI dostaje zdarzenia w wątku Qt.

``sink`` robi wyłącznie ``emit``. Sygnał jest połączony ``Qt.QueuedConnection``, więc odbiorca
(obiekt żyjący w wątku GUI) zawsze dostaje zdarzenie w wątku GUI — żaden widżet nie jest
dotykany z wątku rdzenia.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from eu4_supporter.contracts import SupporterEvent


class EventBridge(QObject):
    event_received = Signal(object)
    suggestions_received = Signal(int, list)

    def sink(self, event: SupporterEvent) -> None:
        """``EventSink`` dla ``SupporterRuntime``; bezpieczne z każdego wątku."""
        self.event_received.emit(event)

    def push_suggestions(self, turn_id: int, html: list[str]) -> None:
        """Sugestie Google z dowolnego wątku."""
        self.suggestions_received.emit(int(turn_id), list(html))

    def connect_to(self, on_event: Callable[[object], None],
                   on_suggestions: Callable[[int, list], None] | None = None) -> None:
        self.event_received.connect(on_event, Qt.ConnectionType.QueuedConnection)
        if on_suggestions is not None:
            self.suggestions_received.connect(on_suggestions, Qt.ConnectionType.QueuedConnection)
