"""Dostęp Supportera do lokalnej bazy RAG z ``sources/eu4/mechanics`` (tylko odczyt).

Baza powstaje u gracza z jego instalacji gry (``python -m eu4_supporter.rag build``), bo zawiera
treść plików gry. Moduły RAG importują się nawzajem bez pakietu (``from search import …``), więc
ich folder trafia na KONIEC ``sys.path`` dopiero przy pierwszym użyciu: import ``eu4_supporter`` ich
nie ładuje. Baza obowiązuje tylko przy tej samej wersji gry co przy budowie (jak notatki z półek).

Wszystkie metody są synchroniczne (SQLite): z pętli zdarzeń wołaj je przez ``asyncio.to_thread``.
"""

from __future__ import annotations

import importlib
import logging
import os
import sqlite3
import sys
import threading
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from eu4_supporter.knowledge.version import canonical_version

log = logging.getLogger("eu4_supporter.rag")

ENV_DB = ("SUPPORTER_RAG_DB", "EU4_RAG_DB")
DB_NAME = "knowledge.sqlite3"
REPO_ROOT = Path(__file__).resolve().parents[2]
MECHANICS_DIR = REPO_ROOT / "sources" / "eu4" / "mechanics"
REPO_DBS = ("outputs/eu4-gameplay/agent-v3", "outputs/eu4-gameplay/rag2b", "outputs/eu4-gameplay/rag2",
            "outputs/eu4-gameplay/mechanics")
"""Bazy zbudowane w repozytorium (dla zespołu); gracz ma bazę w folderze danych Supportera."""

GAME_SOURCE_TYPES = frozenset({"game_script", "game_history", "engine_parameter", "game_map"})
"""``source_type`` rekordów, które są fragmentem pliku gry z dokładnymi wierszami."""
DERIVED_FAMILIES = frozenset({"mission_series", "achievements", "modifier_sources", "provinces", "map_areas",
                              "game_version"})
"""Karty pochodne zbudowane z wielu miejsc (nie jeden ciągły fragment pliku)."""

_import_lock = threading.Lock()


class RagUnavailable(RuntimeError):
    """Brak bazy, inna wersja gry albo brak modułów RAG; ``reason`` po polsku dla gracza."""


def mechanics() -> dict[str, ModuleType]:
    """Moduły RAG (``search``, ``retrieve``, ``tools``, ``conditions``) ładowane raz, leniwie."""
    with _import_lock:
        folder = str(MECHANICS_DIR)
        if not MECHANICS_DIR.is_dir():
            raise RagUnavailable(f"brak modułów RAG w {MECHANICS_DIR}")
        if folder not in sys.path:
            sys.path.append(folder)  # na końcu: nie zasłania pakietów Supportera ani bibliotek
        loaded = {}
        for name in ("search", "retrieve", "tools", "conditions"):
            try:
                module = importlib.import_module(name)
            except ImportError as exc:  # brak zależności albo niepełny folder modułów RAG
                raise RagUnavailable(f"nie udało się wczytać modułu RAG {name}: {exc}") from exc
            origin = Path(getattr(module, "__file__", "") or "").resolve()
            if origin.parent != MECHANICS_DIR.resolve():
                raise RagUnavailable(f"moduł {name} pochodzi z {origin}, nie z {MECHANICS_DIR}")
            loaded[name] = module
        return loaded


def default_db_candidates(env: dict[str, str] | None = None) -> list[Path]:
    """Kolejność szukania bazy: zmienna środowiskowa (tylko ona), folder danych Supportera, bazy repozytorium."""
    env = os.environ if env is None else env
    for key in ENV_DB:
        if env.get(key, "").strip():
            path = Path(env[key].strip()).expanduser()
            return [path / DB_NAME if path.is_dir() else path]  # wskazana wprost: tylko ta (plik albo folder)
    from eu4_supporter.config import data_dir
    found = [data_dir() / "rag" / DB_NAME]
    found += [REPO_ROOT / folder / DB_NAME for folder in REPO_DBS]
    return found


def db_game_version(path: Path) -> str | None:
    """Wersja gry zapisana w bazie (tabela ``game_version`` z ``extract_progress``)."""
    try:
        # as_uri() koduje '#', '?', '%' i spacje: bez tego '#' w ścieżce ucina ``mode=ro`` i SQLite tworzy plik
        uri = Path(path).expanduser().resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute("SELECT value FROM game_version WHERE key = 'raw_version'").fetchone()
    except (sqlite3.Error, OSError, ValueError):
        return None
    return canonical_version(row[0]) if row and row[0] else None


@dataclass
class RagIndex:
    """Otwarta baza RAG dla jednej wersji gry."""

    db_path: Path
    game_version: str

    # ------------------------------------------------------------------ otwieranie

    @classmethod
    def open(cls, *, game_version: str | None = None, candidates: list[Path] | None = None) -> "RagIndex":
        """Pierwsza istniejąca baza dla ``game_version`` (domyślnie zainstalowana gra). Rzuca ``RagUnavailable``."""
        if game_version is None:
            from eu4_supporter.knowledge.version import current_game_version
            game_version = current_game_version()
        wanted = canonical_version(game_version)
        problems = []
        for path in candidates if candidates is not None else default_db_candidates():
            if not path.is_file():
                continue
            version = db_game_version(path)
            if version != wanted:
                problems.append(f"{path} jest dla wersji {version or 'nieznanej'}, gra ma {wanted}")
                continue
            mechanics()
            return cls(path, wanted)
        if problems:
            raise RagUnavailable("baza RAG jest dla innej wersji gry; przebuduj ją: python -m eu4_supporter.rag build"
                                 f" ({'; '.join(problems)})")
        raise RagUnavailable("brak bazy RAG; zbuduj ją z instalacji gry: python -m eu4_supporter.rag build")

    @classmethod
    def try_open(cls, **kwargs: Any) -> "RagIndex | None":
        """Jak ``open``, ale ``None`` zamiast wyjątku (Supporter działa wtedy bez bazy)."""
        try:
            return cls.open(**kwargs)
        except RagUnavailable as exc:
            log.info("Bez bazy RAG: %s", exc)
        except Exception:  # noqa: BLE001 - uszkodzona baza nie może zatrzymać Supportera
            log.exception("Nie udało się otworzyć bazy RAG")
        return None

    # ------------------------------------------------------------------ zapytania

    def search(self, query: str, limit: int = 6, *, game_files_only: bool = False) -> list[dict[str, Any]]:
        """Wyszukiwanie hybrydowe (``retrieve.hybrid_context``). Rekord ma m.in. ``chunk_id``, ``title``,
        ``symbol``, ``family``, ``text``, ``source_path`` (względem folderu gry dla plików gry), ``lines``
        ([pierwszy, ostatni] od 1 albo ``None``), ``source_type``, ``source_url``.
        ``game_files_only`` zostawia tylko fragmenty plików gry z dokładnymi wierszami."""
        retrieve = mechanics()["retrieve"]
        pool = min(20, limit * 3) if game_files_only else limit
        records = retrieve.hybrid_context(self.db_path, query, limit=max(1, min(20, pool)))
        if game_files_only:
            records = [r for r in records if is_game_file(r)]
        return records[:limit]

    def symbol(self, name: str, family: str | None = None) -> list[dict[str, Any]]:
        """Rekordy o dokładnym identyfikatorze skryptu albo aliasie (np. ``pol_commonwealth``)."""
        try:
            return mechanics()["search"].find_symbol(self.db_path, name, family)
        except ValueError:
            return []

    def record(self, chunk_id: str) -> dict[str, Any] | None:
        try:
            return mechanics()["search"].read_record(self.db_path, chunk_id)
        except ValueError:
            return None

    def modifier_sources(self, name: str, limit: int = 25, choices_only: bool = True) -> dict[str, Any]:
        return mechanics()["tools"].modifier_sources(self.db_path, name, limit, choices_only)

    def conditions(self, symbol: str, facts: dict[str, Any] | None = None) -> dict[str, Any]:
        """Warunki misji/decyzji/wydarzenia po polsku. Zawsze z ``report`` (tekst); bez ``facts``
        (tryb ``explanation``) ``tools`` zwraca tylko ``blocks``, więc raport składamy z nich."""
        modules = mechanics()
        result = modules["tools"].explain_conditions(self.db_path, symbol, facts)
        if isinstance(result, dict) and "report" not in result and isinstance(result.get("blocks"), dict):
            titles = getattr(modules["conditions"], "BLOCK_TITLES", {})
            result["report"] = "\n\n".join(
                f"## {titles.get(name.split('/')[-1].split(':')[-1], name)}\n{text}"
                for name, text in result["blocks"].items())
            result.setdefault("note", "Opis warunków ze skryptu gry, bez sprawdzania stanu kampanii.")
        return result

    def mission_path(self, symbol: str) -> dict[str, Any]:
        return mechanics()["tools"].mission_path(self.db_path, symbol)

    def province(self, name_or_id: str) -> dict[str, Any]:
        return mechanics()["tools"].province(self.db_path, name_or_id)

    def province_route(self, origin: str, destination: str, allow_sea: bool = False) -> dict[str, Any]:
        return mechanics()["tools"].province_route(self.db_path, origin, destination, allow_sea)

    def script_term(self, name: str, kind: str | None = None) -> Any:
        return mechanics()["tools"].script_term(self.db_path, name, kind)

    def why_connected(self, source: str, target: str, max_hops: int = 4) -> dict[str, Any]:
        return mechanics()["tools"].why_connected(self.db_path, source, target, max_hops)

    def choice_effects(self, kind: str, names: list[str]) -> dict[str, Any]:
        """Porównanie opcji wyboru (grupy idei, polityki, doradcy, przywileje, reformy): modyfikatory
        z wartościami i warunki. Wymaga ``tools.choice_effects`` w modułach RAG."""
        tools = mechanics()["tools"]
        if not hasattr(tools, "choice_effects"):
            return {"error": "Ta wersja modułów RAG nie ma porównania opcji (tools.choice_effects)."}
        return tools.choice_effects(self.db_path, kind, names)


def is_game_file(record: dict[str, Any]) -> bool:
    """Fragment pliku gry z dokładnymi wierszami (do cytowania ``plik:linia``)."""
    lines = record.get("lines")
    path = str(record.get("source_path") or "")
    return (record.get("source_type") in GAME_SOURCE_TYPES and record.get("family") not in DERIVED_FAMILIES
            and isinstance(lines, (list, tuple)) and len(lines) == 2 and bool(path)
            and not path.startswith(("http://", "https://")))
