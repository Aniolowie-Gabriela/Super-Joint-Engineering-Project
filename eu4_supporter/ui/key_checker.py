"""Sprawdza klucz poza wątkiem okna. Liczy się ostatnio wklejony klucz danej usługi."""

from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from eu4_supporter.key_check import KeyResult, check_key


class KeyChecker(QObject):
    _done = Signal(str, int, str)

    def __init__(self, check: Callable[[str, str], KeyResult] = check_key) -> None:
        super().__init__()
        self._check = check
        self._number = 0
        self._waiting: dict[str, tuple[int, Callable[[KeyResult], None]]] = {}   # usługa -> (numer, co dalej)
        self._done.connect(self._finish)

    def run(self, kind: str, key: str, then: Callable[[KeyResult], None]) -> None:
        self._number += 1
        self._waiting[kind] = (self._number, then)
        threading.Thread(target=self._work, args=(self._number, kind, key), name="supporter-klucz", daemon=True).start()

    def _work(self, number: int, kind: str, key: str) -> None:
        try:
            result = self._check(kind, key)
        except Exception:  # noqa: BLE001 - bez śladu wyjątku w logu: mógłby zawierać klucz
            result = "unknown"
        try:
            self._done.emit(kind, number, result)
        except RuntimeError:   # program zamknięto w trakcie
            pass

    def _finish(self, kind: str, number: int, result: str) -> None:
        if self._waiting.get(kind, (0, None))[0] == number:
            self._waiting.pop(kind)[1](result)
