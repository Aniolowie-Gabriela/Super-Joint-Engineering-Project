"""Stałe i ustawienia Supportera zapisywane między uruchomieniami."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

EXDEV_ERRORS = {17, 18}  # WinError 17 / errno EXDEV: „nie można przenieść pliku na inny dysk”


def replace_file(tmp: Path | str, path: Path | str) -> None:
    """``os.replace`` z wyjściem awaryjnym. Wirtualizacja AppData (np. aplikacja z pakietu MSIX)
    potrafi odmówić zamiany pliku w tym samym folderze błędem „inny dysk”; wtedy kopiujemy
    treść na miejsce i usuwamy plik tymczasowy (zapis już nie jest atomowy, ale się udaje)."""
    try:
        os.replace(tmp, path)
    except OSError as exc:
        if getattr(exc, "winerror", None) not in EXDEV_ERRORS and exc.errno not in EXDEV_ERRORS:
            raise
        import shutil
        shutil.copyfile(tmp, path)
        Path(tmp).unlink(missing_ok=True)

MAIN_MODEL = "claude-sonnet-5-6"
"""Model rozmowy i działań w grze. Zamiennie "claude-opus-5-6" (2x drożej; wymaga 30-dniowej
retencji danych na koncie). Zmieniaj tylko między rozmowami: bloki myślenia są związane z modelem."""

EFFORT = "medium"
"""Ile pracy model wkłada w odpowiedź: "low", "medium", "high", "xhigh" albo "max" (``output_config.effort``). Polecenie nie
ma żadnych limitów długości (decyzja właściciela 2026-12-30), więc zmienia się to tylko tutaj."""

FAST_MODEL = "claude-haiku-5-5"
"""Tani model do porządkowania zebranych wątków (``reddit/harvest.py``); z graczem nie rozmawia."""

COMMUNITY_DOMAINS = ("eu4.paradoxwikis.com", "forum.paradoxplaza.com")
"""Strony dla web_search/web_fetch. Bez reddit.com: robot Anthropic dostaje tam odmowę (400
"not accessible to our user agent"); Reddit idzie przez oficjalne API (narzędzia reddit_*)."""

MAX_AGENT_STEPS = 6
"""Ile razy w jednej odpowiedzi Supporter może sięgnąć po narzędzia (za jednym razem po kilka). U testera do trzech
kroków gracz czekał średnio 18 s, a powyżej sześciu minutę. Potem odpowiada z tego, co ma."""


def tester_mode() -> bool:
    """Wersja dla testera: osobne dane, oceny odpowiedzi i pełny zapis. Znacznik dokłada ``build-installer.py --tester``."""
    return os.environ.get("SUPPORTER_TESTER") == "1" or Path(__file__).with_name("tester.txt").is_file()


def data_dir() -> Path:
    """Folder danych Supportera: %LOCALAPPDATA%\\EU4 Supporter (albo SUPPORTER_DATA_DIR)."""
    override = os.environ.get("SUPPORTER_DATA_DIR")
    if override:
        root = Path(override)
    else:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        root = Path(base) / ("EU4 Supporter Test" if tester_mode() else "EU4 Supporter")
    root.mkdir(parents=True, exist_ok=True)
    return root


@dataclass
class Settings:
    window_x: int | None = None
    window_y: int | None = None
    game_dir: str = ""   # wskazany przez gracza, gdy gra nie jest ze Steam

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        path = path or data_dir() / "settings.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        known = {k: raw[k] for k in cls.__dataclass_fields__ if k in raw}
        try:
            return cls(**known)
        except TypeError:
            return cls()

    def save(self, path: Path | None = None) -> None:
        path = path or data_dir() / "settings.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")
        replace_file(tmp, path)


def setup_logging() -> Path:
    """Log techniczny do pliku; gracz go nie widzi, ale można go wysłać zespołowi."""
    path = data_dir() / "supporter.log"
    handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        root.addHandler(handler)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    return path
