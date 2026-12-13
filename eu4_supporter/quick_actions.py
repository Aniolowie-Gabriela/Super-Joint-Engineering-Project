"""Szybkie akcje: polecenia gracza zapisane jako przyciski.

To nie są nagrane kliknięcia. Przycisk wysyła zapisane polecenie do Supportera, a on za każdym
razem planuje kroki od nowa na aktualnym stanie gry.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path

from eu4_supporter.config import data_dir, replace_file

log = logging.getLogger("eu4_supporter.quick_actions")

MAX_ACTIONS = 8
MAX_LABEL = 28


@dataclass(frozen=True)
class QuickAction:
    label: str     # napis na przycisku, np. "Przygotuj do wojny"
    prompt: str    # pełne polecenie dla Supportera


DEFAULT_ACTIONS = (
    QuickAction(
        "Co teraz?",
        "Sprawdź moją sytuację w grze i podaj 3 najważniejsze rzeczy, które warto teraz zrobić, "
        "każdą z krótkim uzasadnieniem. Niczego nie zmieniaj w grze.",
    ),
)


class QuickActions:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or data_dir() / "szybkie-akcje.json"
        self.items: list[QuickAction] = self._load()

    def _load(self) -> list[QuickAction]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = [QuickAction(str(i["label"]), str(i["prompt"])) for i in raw]
            return items[:MAX_ACTIONS]
        except FileNotFoundError:
            return list(DEFAULT_ACTIONS)
        except (OSError, ValueError, KeyError, TypeError):
            log.exception("Nie można wczytać szybkich akcji, używam domyślnych")
            return list(DEFAULT_ACTIONS)

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps([asdict(i) for i in self.items], ensure_ascii=False, indent=2),
                       encoding="utf-8")
        replace_file(tmp, self.path)

    def add(self, label: str, prompt: str) -> QuickAction:
        label = " ".join(label.split())[:MAX_LABEL] or " ".join(prompt.split())[:MAX_LABEL]
        action = QuickAction(label, prompt.strip())
        self.items = [i for i in self.items if i.label != action.label]
        self.items.append(action)
        self.items = self.items[-MAX_ACTIONS:]
        self._save()
        return action

    def remove(self, label: str) -> QuickAction | None:
        removed = next((i for i in self.items if i.label == label), None)
        if removed:
            self.items = [i for i in self.items if i.label != label]
            self._save()
        return removed

    def restore(self, action: QuickAction, index: int | None = None) -> None:
        """Cofnięcie usunięcia."""
        if any(i.label == action.label for i in self.items):
            return
        position = len(self.items) if index is None else max(0, min(index, len(self.items)))
        self.items.insert(position, action)
        self._save()
