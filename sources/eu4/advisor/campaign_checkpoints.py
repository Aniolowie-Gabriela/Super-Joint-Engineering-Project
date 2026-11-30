"""Durable checkpoints of saves created by the game and verified against its session."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from decimal import Decimal
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Annotated, Any
from unicodedata import normalize
from uuid import uuid4

from mcp_types import ToolAnnotations
from pydantic import Field

from campaign_save_driver import SaveDriverError, request_game_save
from campaign_ui_driver import GameInputError
from country_briefing import _date, _group, _number, _save_budget, _save_wars, _value
from saves import MAX_PAGE_SIZE, SaveError, _SAVE_NAME, _ZIP_ERRORS, _stamp


Label = Annotated[str, Field(min_length=1, max_length=100)]
Offset = Annotated[int, Field(ge=0)]
PageSize = Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)]
_POINT_NAME = re.compile(r"luna_[a-z0-9-]{1,10}_[0-9a-f]{32}\.eu4", re.IGNORECASE)
_PLAYER_TAG = re.compile(r"[A-Z0-9]{3}")
_SESSION_KEYS = ("pid", "process_start_ms", "session")
_SAVE_WAIT_SECONDS = 40
_POLL_SECONDS = 0.3
_RETRY_CODES = {
    "invalid_save", "save_changing", "save_unreadable", "save_identity_unavailable",
    "missing_path", "country_unavailable",
}
_RESOURCE_KEYS = {
    "treasury_ducats": "treasury", "manpower_thousands": "manpower",
    "max_manpower_thousands": "max_manpower", "stability": "stability",
    "war_exhaustion": "war_exhaustion",
}


def _marker(path: Path) -> Path:
    return path.with_suffix(".eu4.checkpoint.json")


def _label_stem(label: str) -> str:
    ascii_label = normalize("NFKD", label.lower().replace("ł", "l")).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_label).strip("-")[:10].rstrip("-")
    return f"luna_{slug or 'punkt'}_{uuid4().hex}"


def _files(saves, name=None, root_index=None):
    if name is not None and not _SAVE_NAME.fullmatch(name):
        raise SaveError("invalid_request", "Podaj nazwę pliku .eu4 z listy zapisów.")
    files = saves._files(root_index)
    if name is None:
        return files
    matches = [file for file in files if file.path.name.casefold() == name.casefold()]
    if len(matches) > 1:
        raise SaveError("ambiguous_save", "Kilka plików ma tę nazwę. Wskaż indeks katalogu z listy zapisów.")
    return matches


def _find(saves, name, root_index):
    files = _files(saves, name, root_index)
    if not files:
        raise SaveError("save_not_found", "Nie znaleziono wskazanego pliku .eu4.")
    return files[0]


def _require_stamp(file, stat_result):
    if _stamp(stat_result) != file.stamp:
        raise SaveError("save_changing", "Plik zapisu zmienił się podczas odczytu.")


def _digest(file):
    with file.path.open("rb") as handle:
        _require_stamp(file, os.fstat(handle.fileno()))
        digest = file_digest(handle, "sha256").hexdigest()
        _require_stamp(file, os.fstat(handle.fileno()))
    _require_stamp(file, file.path.stat(follow_symlinks=False))
    return digest


def _read_marker(file):
    if not _POINT_NAME.fullmatch(file.path.name):
        return None
    marker = _marker(file.path)
    try:
        if marker.resolve() != marker or not marker.is_file():
            return None
        with marker.open("rb") as handle:
            raw = handle.read(4097)
        record = json.loads(raw) if len(raw) <= 4096 else None
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(record, dict) or record.get("version") != 1:
        return None
    strings = ("label", "sha256", "campaign_id", "player", "game_date", "format")
    if any(not isinstance(record.get(key), str) or not record[key] for key in strings):
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", record["sha256"]):
        return None
    return record


def _write_marker(file, info, label, digest):
    record = {
        "version": 1, "label": label, "stamp": list(file.stamp), "sha256": digest,
        **{key: info[key] for key in ("game_date", "player", "campaign_id", "format")},
    }
    temp_path = None
    try:
        with NamedTemporaryFile(dir=file.path.parent, prefix=file.path.name + ".", suffix=".tmp", delete=False) as temp:
            temp_path = Path(temp.name)
            temp.write(json.dumps(record, ensure_ascii=False).encode("utf-8"))
            temp.flush()
            os.fsync(temp.fileno())
        _require_stamp(file, file.path.stat(follow_symlinks=False))
        temp_path.replace(_marker(file.path))
    except OSError as error:
        raise SaveError("checkpoint_marker_unwritable", "Gra zapisała plik, ale nie udało się oznaczyć punktu.") from error
    finally:
        if temp_path is not None:
            with suppress(OSError):
                temp_path.unlink(missing_ok=True)


def _load(saves, file, marker=None):
    # Pin the exact observed file and reuse the provider's parser and stability checks.
    _require_stamp(file, file.path.stat(follow_symlinks=False))
    with saves._lock:
        snapshot = saves._snapshot(file)
    info = {**file.info(), **snapshot.metadata, "format": snapshot.format}
    if (_date(info["game_date"]) is None or not info["campaign_id"]
            or not _PLAYER_TAG.fullmatch(info["player"] or "")):
        raise SaveError("save_identity_unavailable", "W zapisie brak wiarygodnej daty, tagu gracza lub ID kampanii.")
    if marker is not None and (
        any(marker[key] != info[key] for key in ("game_date", "player", "campaign_id", "format"))
        or _digest(file) != marker["sha256"]
    ):
        raise SaveError("checkpoint_changed", "Zawartość zapisu różni się od zweryfikowanego punktu.")
    _require_stamp(file, file.path.stat(follow_symlinks=False))
    return snapshot, info


def _player_country(snapshot, tag):
    country = snapshot.section(["countries", tag])
    if not country.container:
        raise SaveError("country_unavailable", "W zapisie brak czytelnej sekcji państwa gracza.")
    return country


def _live_identity(state):
    identity = tuple(state.get(key) for key in _SESSION_KEYS)
    if (not state.get("available") or state.get("in_game") is not True
            or any(type(value) is not int or value <= 0 for value in identity) or _date(state.get("date")) is None):
        raise SaveError("live_campaign_unavailable", "Otwórz kampanię, aby sprawdzić sesję i datę gry.")
    return identity


def _live_player(player, identity):
    if any(player.get(key) not in (None, value) for key, value in zip(_SESSION_KEYS, identity)):
        raise SaveError("live_session_changed", "Gra zmieniła sesję podczas tworzenia punktu.")
    tag = player.get("tag")
    if not player.get("available") or player.get("observer") or not isinstance(tag, str) or not _PLAYER_TAG.fullmatch(tag):
        raise SaveError("player_tag_unavailable", "W otwartej kampanii nie udało się ustalić państwa gracza.")
    return tag


async def _wait_for_save(saves, name):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + _SAVE_WAIT_SECONDS
    previous = None
    error = None
    while loop.time() < deadline:
        matches = await asyncio.to_thread(_files, saves, name)
        file = matches[0] if matches else None
        if file is not None and file == previous:
            try:
                snapshot, info = await asyncio.to_thread(_load, saves, file)
                await asyncio.to_thread(_player_country, snapshot, info["player"])
                return file, info, await asyncio.to_thread(_digest, file)
            except SaveError as exc:
                if exc.code not in _RETRY_CODES:
                    raise
                error = exc
            except (OSError, *_ZIP_ERRORS):
                error = SaveError("save_unreadable", "Nie udało się odczytać zapisu utworzonego przez grę.")
        previous = file
        await asyncio.sleep(_POLL_SECONDS)
    raise error or SaveError("save_not_created", "Gra nie utworzyła oczekiwanego pliku w katalogach zapisów.")


def _checkpoint_info(info, label):
    return {**info, "checkpoint": info["save"], "label": label}


async def _create(server, saves, label, check_input):
    name = None
    save_may_exist = False
    try:
        label = label.strip()
        if not label or any(ord(char) < 32 for char in label):
            raise SaveError("invalid_label", "Podaj krótką etykietę punktu w jednym wierszu.")
        if not saves.roots:
            raise SaveError("save_dir_unavailable", "Brak lokalnego katalogu zapisów EU4.")
        start = await server.read_live("tongs_state", {})
        identity = _live_identity(start)
        tag = _live_player(await server.read_live("tongs_player", {}), identity)
        stem = _label_stem(label)
        candidate = stem + ".eu4"
        if any(os.path.lexists(root / candidate) or os.path.lexists(_marker(root / candidate)) for root in saves.roots):
            raise SaveError("checkpoint_name_conflict", "Nazwa nowego punktu jest już zajęta. Spróbuj ponownie.")
        name = candidate
        uncertain_click = None
        try:
            await request_game_save(server, stem, expected_state=start, check_input=check_input)
        except SaveDriverError as error:
            if not error.save_may_exist:
                raise
            uncertain_click = error
        save_may_exist = True
        try:
            file, info, digest = await _wait_for_save(saves, name)
        except SaveError as error:
            if uncertain_click is not None and error.code == "save_not_created":
                raise uncertain_click from error
            raise
        end_player = await server.read_live("tongs_player", {})
        end = await server.read_live("tongs_state", {})
        if (not end.get("available") or end.get("in_game") is not True
                or _live_identity(end) != identity or _live_player(end_player, identity) != tag):
            raise SaveError("live_session_changed", "Sesja lub państwo gracza zmieniły się podczas zapisywania.")
        if (info["player"] != tag or not _date(start["date"]) <= _date(info["game_date"]) <= _date(end["date"])
                or any(state.get("campaign_id") not in (None, info["campaign_id"]) for state in (start, end))):
            raise SaveError("live_save_mismatch", "Data, gracz lub ID nowego zapisu nie pasuje do otwartej kampanii.")
        if await asyncio.to_thread(_find, saves, name, None) != file:
            raise SaveError("save_changing", "Oczekiwany plik zapisu zmienił się przed oznaczeniem punktu.")
        await asyncio.to_thread(_write_marker, file, info, label, digest)
        return {"available": True, **_checkpoint_info(info, label)}
    except SaveDriverError as error:
        save_may_exist = error.save_may_exist
        return _error(error, expected_save=name if save_may_exist else None, save_may_exist=save_may_exist)
    except SaveError as error:
        return _error(error, expected_save=name if save_may_exist else None, save_may_exist=save_may_exist)
    except OSError:
        error = SaveError("save_unreadable", "Nie udało się sprawdzić pliku zapisu.")
        return _error(error, expected_save=name if save_may_exist else None, save_may_exist=save_may_exist)


def _list(saves, campaign_id, offset, limit):
    items = []
    for file in _files(saves):
        marker = _read_marker(file)
        if marker is None or campaign_id not in (None, marker["campaign_id"]):
            continue
        if marker.get("stamp") != list(file.stamp):
            try:
                if _digest(file) != marker["sha256"]:
                    continue
            except (OSError, SaveError):
                continue
        info = {**file.info(), **{key: marker[key] for key in ("campaign_id", "game_date", "player", "format")}}
        items.append(_checkpoint_info(info, marker["label"]))
    return {
        "available": True, "source": "save", "items": items[offset:offset + limit],
        "total": len(items), "offset": offset,
        "next_offset": offset + limit if offset + limit < len(items) else None,
    }


def _metrics(snapshot, tag):
    path = ["countries", tag]
    country = _player_country(snapshot, tag)
    fields = _group(country, {"loan", *_RESOURCE_KEYS.values()})
    budget = _save_budget(fields, path)
    wars = _save_wars(snapshot.section().children("active_war"), tag)
    values = {key: _number(_value(fields, field)) for key, field in _RESOURCE_KEYS.items()}
    loans = budget["loans"]
    values.update({
        "loans": loans["count"] if loans is not None else None,
        "debt_ducats": loans["principal"] if loans is not None else None,
        "active_wars": wars["count"] if not wars["unclassified"] else None,
    })
    return values, wars


def _load_target(saves, candidate, base):
    marker = _read_marker(candidate)
    if _POINT_NAME.fullmatch(candidate.path.name) and marker is None:
        raise SaveError("checkpoint_unverified", "Ten plik nie jest potwierdzonym punktem kontrolnym.")
    snapshot, info = _load(saves, candidate, marker)
    if info["campaign_id"] != base["campaign_id"]:
        raise SaveError("different_campaign", "Punkt i wskazany zapis mają różne identyfikatory kampanii.")
    if _date(info["game_date"]) < _date(base["game_date"]):
        raise SaveError("earlier_save", "Wskazany zapis ma datę gry wcześniejszą niż punkt.")
    values, wars = _metrics(snapshot, info["player"])
    return _checkpoint_info(info, marker["label"]) if marker else info, values, wars


def _latest(saves, root_index, before, base_file):
    for candidate in _files(saves, root_index=root_index):
        if candidate == base_file:
            continue
        try:
            with saves._lock:
                preview = saves._preview(candidate)
            if preview["campaign_id"] not in (None, before["campaign_id"]):
                continue
            date = _date(preview["game_date"])
            if date is not None and date <= _date(before["game_date"]):
                continue
            result = _load_target(saves, candidate, before)
        except (SaveError, OSError, *_ZIP_ERRORS):
            continue
        if _date(result[0]["game_date"]) > _date(before["game_date"]):
            return result
    raise SaveError("later_save_not_found", "Brak czytelnego zapisu tej kampanii z późniejszą datą gry. Wskaż plik lub utwórz drugi punkt.")


def _error(error, **details):
    return {"source": "save", "available": False, "error_code": error.code, "error": str(error), **details}


def _compare(saves, checkpoint, save, checkpoint_root_index, root_index):
    try:
        if not _POINT_NAME.fullmatch(checkpoint):
            raise SaveError("invalid_checkpoint", "Podaj pełną nazwę punktu z eu4_checkpoint_list.")
        file = _find(saves, checkpoint, checkpoint_root_index)
        marker = _read_marker(file)
        if marker is None:
            raise SaveError("checkpoint_unverified", "Nie znaleziono potwierdzenia dla tego pliku punktu.")
        snapshot, before = _load(saves, file, marker)
        before = _checkpoint_info(before, marker["label"])
        before_values, before_wars = _metrics(snapshot, before["player"])
        if save is None:
            after, after_values, after_wars = _latest(saves, root_index, before, file)
        else:
            candidate = _find(saves, save, root_index)
            if candidate == file:
                raise SaveError("same_save", "Wybierz drugi zapis do porównania.")
            after, after_values, after_wars = _load_target(saves, candidate, before)
    except SaveError as error:
        return _error(error)
    except (OSError, *_ZIP_ERRORS):
        return _error(SaveError("save_unreadable", "Jeden z plików zapisu jest niedostępny lub nieczytelny."))

    changes = {}
    for key, first in before_values.items():
        last = after_values[key]
        delta = _number(str(Decimal(str(last)) - Decimal(str(first)))) if None not in (first, last) else None
        changes[key] = {"before": first, "after": last, "delta": delta}
    return {
        "source": "save", "available": True, "before": before, "after": after,
        "selection": "named" if save is not None else "latest_later_save",
        "same_game_date": _date(before["game_date"]) == _date(after["game_date"]),
        "player_changed": before["player"] != after["player"], "changes": changes,
        "wars": {"before": before_wars, "after": after_wars},
    }


def register_checkpoints(server, world, saves, read_only):
    creation_lock = asyncio.Lock()
    writes = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    @server.tool(annotations=writes)
    async def eu4_checkpoint_create(label: Label) -> dict[str, Any]:
        """Na wyraźną prośbę gracza utwórz nowy zapis EU4 i oznacz go etykietą jako punkt kontrolny."""
        try:
            check_input = server.ui_control.begin()
        except GameInputError as error:
            return _error(error, expected_save=None, save_may_exist=False)
        async with creation_lock:
            return await _create(server, saves, label, check_input)

    @server.tool(annotations=read_only)
    async def eu4_checkpoint_list(campaign_id: str | None = None, offset: Offset = 0, limit: PageSize = 30) -> dict[str, Any]:
        """Wyświetl zweryfikowane punkty. Przy porównaniu użyj `checkpoint` i indeksu katalogu jako `checkpoint_root_index`."""
        return await asyncio.to_thread(_list, saves, campaign_id, offset, limit)

    @server.tool(annotations=read_only)
    async def eu4_checkpoint_compare(
        checkpoint: str, save: str | None = None, checkpoint_root_index: Offset | None = None,
        root_index: Offset | None = None,
    ) -> dict[str, Any]:
        """Porównaj punkt z zapisem tej samej kampanii. Podaj `checkpoint` z listy punktów.

        Bez `save` wybiera ostatnio modyfikowany czytelny zapis o późniejszej dacie gry.
        Możesz wskazać konkretny późniejszy zapis albo inny zapis z tego samego dnia.
        Przy powtórzeniu nazw podaj `checkpoint_root_index` dla punktu i `root_index` dla zapisu.
        Daty i nazwy obu plików są w wyniku. `null` oznacza brak odczytu wartości lub różnicy.
        """
        return await asyncio.to_thread(_compare, saves, checkpoint, save, checkpoint_root_index, root_index)
