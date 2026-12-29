"""Read-only access to the game's own text files (scripts, events, localisation).

Everything here is synchronous and may take a moment on a cold disk: callers run it in a
worker thread. Paths given by the model are relative to the install folder and are checked
before anything is opened.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from eu4_supporter.contracts import ToolSpec

SEARCH_ROOTS = ("common", "events", "decisions", "missions", "history", "localisation", "map", "interface")
SUFFIXES = frozenset({".txt", ".yml", ".csv", ".gui", ".gfx", ".lua"})

MAX_FILE_BYTES = 8 * 1024 * 1024        # bigger files are skipped by search
MAX_SCAN_BYTES = 96 * 1024 * 1024       # one search reads at most this much
MAX_RESULTS = 200
DEFAULT_RESULTS = 30
MAX_NAMED = 15   # files with further matches, named under a shortened result
MAX_LINE_CHARS = 240
MAX_READ_LINES = 400
DEFAULT_READ_LINES = 200
MAX_QUERY_CHARS = 200
EVENT_BLOCK_CHARS = 8000
READ_THREADS = 16
"""Files read at once. Windows checks every file on its first read (about 9 ms each, measured 2026-12-27):
one by one the first search of the game's files took 70 s, sixteen at a time is ten times faster."""
READ_BATCH = 256
SEARCH_SECONDS = 15.0       # the player waits: stop there and say what was not searched
HISTORY = "history/"

SEARCH_TOOL = "game_files_search"
READ_TOOL = "game_file_read"


class GameFileError(ValueError):
    """A request the model can fix (bad path, bad regex...). The message is for the model."""


# --------------------------------------------------------------------------- tool specs

SEARCH_SPEC = ToolSpec(
    name=SEARCH_TOOL,
    kind="read",
    description=(
        "Search the text files of the installed EU4 game (the game's own data, not the running "
        "campaign): common/ (buildings, ideas, governments, modifiers, static_modifiers, defines, "
        "estates, policies, ...), events/, decisions/, missions/, history/ (countries, provinces; only with "
        "path_prefix \"history\"), "
        "localisation/ (English only unless path_prefix names another language file), map/ and "
        "interface/. Use it to find exact costs, modifiers, triggers, conditions and effects instead "
        "of guessing, and to map ids to names: English localisation lines look like "
        'KEY:0 "Name" (e.g. "marketplace" under common/buildings, "PROV262:" or "POL:" under localisation/). '
        "Case-insensitive substring match; set regex=true for a Python regular expression. Returns "
        "'path:line: text' lines, spread over the matching files when there are too many; then read the surrounding block with game_file_read. "
        "Narrow with path_prefix (e.g. \"events/\", \"common/buildings\") - whole-game searches are slow."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_QUERY_CHARS,
                "description": "Text to find (case-insensitive), or a regex with regex=true.",
            },
            "path_prefix": {
                "type": "string",
                "description": "Only files whose relative path starts with this, e.g. \"events/\", "
                "\"common/buildings\", \"localisation/countries_l_english.yml\".",
            },
            "max_results": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_RESULTS,
                "default": DEFAULT_RESULTS,
                "description": f"Matching lines to return (default {DEFAULT_RESULTS}).",
            },
            "regex": {"type": "boolean", "default": False, "description": "Treat query as a regex."},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
)

READ_SPEC = ToolSpec(
    name=READ_TOOL,
    kind="read",
    description=(
        "Read lines of one text file of the installed EU4 game by its relative path, as returned by "
        "game_files_search (e.g. \"common/buildings/00_buildings.txt\"). Lines come numbered; "
        f"read at most {MAX_READ_LINES} lines per call and continue with start_line. Use it to see a "
        "whole definition (a building, an event with its options, a decision with its trigger) once "
        "search found where it starts."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "path": {"type": "string", "minLength": 1, "description": "Relative path inside the game folder."},
            "start_line": {"type": "integer", "minimum": 1, "default": 1, "description": "First line, from 1."},
            "max_lines": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_READ_LINES,
                "default": DEFAULT_READ_LINES,
                "description": f"Lines to return (default {DEFAULT_READ_LINES}).",
            },
        },
        "required": ["path"],
        "additionalProperties": False,
    },
)


# --------------------------------------------------------------------------- helpers

def decode(raw: bytes) -> str:
    """Localisation is UTF-8 with BOM; scripts are Windows-1252."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


_DRIVE = re.compile(r"^[A-Za-z]:")


def normalize_relative(path: str) -> str:
    """Safe relative POSIX path, or GameFileError. Empty string means the whole game."""
    text = path.strip().replace("\\", "/")
    if not text:
        return ""
    if text.startswith("/") or _DRIVE.match(text) or "\0" in text:
        raise GameFileError(f"path must be relative to the game folder, got {path!r}")
    parts = [p for p in PurePosixPath(text).parts if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise GameFileError(f"path must not contain '..', got {path!r}")
    if not parts:
        return ""
    if parts[0].lower() not in SEARCH_ROOTS:
        raise GameFileError(f"path must start with one of: {', '.join(SEARCH_ROOTS)}; got {path!r}")
    normalized = "/".join(parts)
    return normalized + "/" if text.endswith("/") else normalized


@dataclass(frozen=True)
class _EventLocation:
    path: str
    start: int
    end: int


# comment | quoted string | brace | `id = value`
_EVENT_TOKENS = re.compile(
    r'(?P<comment>#[^\n]*)|(?P<string>"(?:[^"\\\n]|\\.)*")|(?P<brace>[{}])'
    r"|(?<![\w.])id\s*=\s*(?P<id>[\w.\-]+)"
)
_LOC_LINE = re.compile(r'^\s*([\w.\-]+):\d*\s*"(.*)"\s*(?:#.*)?$')


def _line_start(text: str, pos: int) -> int:
    return text.rfind("\n", 0, pos) + 1


def _block_start(text: str, brace: int) -> int:
    """Start of the line with `key = {`; a lone `{` line takes the line above."""
    start = _line_start(text, brace)
    if text[start:brace].strip() == "" and start > 0:
        start = _line_start(text, start - 1)
    return start


def index_event_blocks(path: str, text: str) -> dict[str, _EventLocation]:
    """Ids defined at the top level of each block (`country_event = { id = x.1 ... }`)."""
    found: dict[str, _EventLocation] = {}
    depth = 0
    start = 0
    pending: list[str] = []
    for match in _EVENT_TOKENS.finditer(text):
        brace = match.group("brace")
        if brace == "{":
            if depth == 0:
                start = _block_start(text, match.start())
                pending = []
            depth += 1
        elif brace == "}":
            if depth == 0:
                continue  # stray brace: ignore, as the game would after an error
            depth -= 1
            if depth == 0:
                for event_id in pending:
                    found.setdefault(event_id, _EventLocation(path, start, match.end()))
        elif match.group("id") and depth == 1:
            pending.append(match.group("id").lower())
    return found


_AI_CHANCE = re.compile(r"[ \t]*\bai_chance\s*=\s*\{")
_OPTION = re.compile(r"[ \t]*\boption\s*=\s*\{")
_OPTION_TOKENS = re.compile(r'#[^\n]*|(?<![\w.])name\s*=\s*"?(?P<name>[\w.\-]+)"?|"(?:[^"\\\n]|\\.)*"|(?P<brace>[{}])')


def _blocks(text: str, opening: re.Pattern[str]) -> list[tuple[int, int]]:
    """(start, end) of every block `opening` starts, with its closing brace; comments and strings are skipped."""
    found: list[tuple[int, int]] = []
    for match in opening.finditer(text):
        if found and match.start() < found[-1][1] or "#" in text[_line_start(text, match.start()):match.start()]:
            continue
        depth = 1
        for token in _EVENT_TOKENS.finditer(text, match.end()):
            depth += {"{": 1, "}": -1}.get(token.group("brace"), 0)
            if depth == 0:
                found.append((match.start(), token.end()))
                break
    return found


def _option_name(block: str, start: int, end: int) -> str | None:
    """The option's own name, not one of a modifier or an effect inside it."""
    depth = 0
    for token in _OPTION_TOKENS.finditer(block, start, end):
        depth += {"{": 1, "}": -1}.get(token.group("brace"), 0)
        if depth == 1 and token.group("name"):
            return token.group("name")
    return None


def for_player(block: str, shown: Iterable[str] = ()) -> str:
    """An event's definition without what the player cannot use: how the AI picks an option and, when every key
    in `shown` is known here, the options the game does not offer him now."""
    for start, end in reversed(_blocks(block, _AI_CHANCE)):
        block = block[:start].rstrip(" \t") + block[end:].removeprefix("\n")
    options = [(start, end, _option_name(block, start, end)) for start, end in _blocks(block, _OPTION)]
    offered = {key.lower() for key in shown}
    if offered and offered <= {name.lower() for _, _, name in options if name}:
        for start, end, name in reversed(options):
            if name and name.lower() not in offered:
                block = f"{block[:start]}\t# option {name}: not offered now{block[end:]}"
    return block


# --------------------------------------------------------------------------- GameFiles

def _share(counts: dict[str, int], limit: int) -> dict[str, int]:
    """How many lines each file may show: one each in turn, so that a file with a hundred matches does not
    hide the one that defines the thing."""
    shown = dict.fromkeys(list(counts)[:limit], 0)
    left = limit
    while left > 0:
        open_files = [rel for rel in shown if shown[rel] < counts[rel]]
        if not open_files:
            break
        for rel in open_files[:left]:
            shown[rel] += 1
        left -= min(left, len(open_files))
    return shown


class GameFiles:
    """The game's text files under one install folder."""

    def __init__(self, game_dir: Path, languages: tuple[str, ...] = ("english",)) -> None:
        self.game_dir = Path(game_dir)
        self.languages = languages
        self._lock = threading.Lock()
        self._files: list[str] | None = None
        self._events: dict[str, _EventLocation] | None = None
        self._event_texts: dict[str, tuple[str, str] | None] = {}   # (file, whole block)
        self._loc: dict[str, dict[str, str]] = {}

    # ---- paths

    def resolve(self, relative: str) -> tuple[str, Path]:
        rel = normalize_relative(relative).rstrip("/")
        if not rel:
            raise GameFileError("give a file path, e.g. \"common/buildings/00_buildings.txt\"")
        if PurePosixPath(rel).suffix.lower() not in SUFFIXES:
            raise GameFileError(f"only text files can be read ({', '.join(sorted(SUFFIXES))}); got {relative!r}")
        root = self.game_dir.resolve()
        full = (root / rel).resolve()
        if not full.is_relative_to(root):
            raise GameFileError(f"path leaves the game folder: {relative!r}")
        if not full.is_file():
            raise GameFileError(f"no such file: {rel}; find paths with {SEARCH_TOOL}")
        return rel, full

    def files(self) -> list[str]:
        """Relative paths of all text files under the search roots, sorted."""
        with self._lock:
            if self._files is None:
                self._files = self._walk()
            return self._files

    def _walk(self) -> list[str]:
        found: list[str] = []
        for root_name in SEARCH_ROOTS:
            root = self.game_dir / root_name
            if not root.is_dir():
                continue
            for folder, dirs, names in os.walk(root):
                dirs.sort()
                base = Path(folder).relative_to(self.game_dir).as_posix()
                found.extend(f"{base}/{n}" for n in sorted(names) if Path(n).suffix.lower() in SUFFIXES)
        return found

    def _wanted(self, rel: str, prefix: str) -> bool:
        low = rel.lower()
        if prefix and not low.startswith(prefix):
            return False
        if low.startswith("localisation/") and "_l_" not in prefix:
            return any(f"_l_{lang}" in low for lang in self.languages)
        return True

    # ---- search / read

    def search(
        self, query: str, path_prefix: str = "", max_results: int = DEFAULT_RESULTS, regex: bool = False
    ) -> str:
        if not query or len(query) > MAX_QUERY_CHARS:
            raise GameFileError(f"query must have 1-{MAX_QUERY_CHARS} characters")
        prefix = normalize_relative(path_prefix).lower()
        limit = max(1, min(int(max_results), MAX_RESULTS))
        matches = _matcher(query, regex)
        found: dict[str, list[str]] = {}   # file -> its first ``limit`` matching lines
        counts: dict[str, int] = {}
        scanned = files_seen = 0
        budget_hit = late = False
        started = time.monotonic()
        # 5000 province and country files: only noise unless someone asks for them
        wanted = [rel for rel in self.files() if self._wanted(rel, prefix) and (prefix or not rel.startswith(HISTORY))]
        for rel, text, size in self._texts(wanted):
            if time.monotonic() - started > SEARCH_SECONDS:
                late = True
                break
            if scanned + size > MAX_SCAN_BYTES:
                budget_hit = True
                break
            scanned += size
            files_seen += 1
            if not matches(text):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if matches(line):
                    counts[rel] = counts.get(rel, 0) + 1
                    if counts[rel] <= limit:
                        found.setdefault(rel, []).append(f"{rel}:{number}: {_clip(line.strip())}")
        shown = _share(counts, limit)
        lines = [line for rel, count in shown.items() for line in found[rel][:count]]
        where = prefix or "the game files"
        if not lines:
            note = f"No matches for {query!r} under {where} ({files_seen} files scanned)."
            if files_seen == 0:
                note += " No text files match that path_prefix."
            elif not prefix:
                note += " history/ is not searched without path_prefix \"history\"."
            lines.append(note)
        total = sum(counts.values())
        if total > limit:
            rest = [f"{rel} ({count - shown.get(rel, 0)})" for rel, count in counts.items() if count > shown.get(rel, 0)]
            named = ", ".join(rest[:MAX_NAMED]) + (f" and {len(rest) - MAX_NAMED} more files" if len(rest) > MAX_NAMED else "")
            lines.append(f"[showing {limit} of {total} matches, spread over the files; more in: {named}. "
                         "Narrow path_prefix or the query for the rest]")
        if budget_hit:
            lines.append(f"[stopped after {scanned // (1024 * 1024)} MB read; narrow path_prefix]")
        if late:
            lines.append(f"[stopped after {SEARCH_SECONDS:.0f} s; narrow path_prefix]")
        return "\n".join(lines)

    def _texts(self, wanted: list[str]) -> Iterator[tuple[str, str, int]]:
        """(path, text, bytes) of the files, in order, read several at a time; unreadable and too big ones
        are left out."""
        def load(rel: str) -> tuple[str, str, int] | None:
            full = self.game_dir / rel
            try:
                size = full.stat().st_size
                return None if size > MAX_FILE_BYTES else (rel, decode(full.read_bytes()), size)
            except OSError:
                return None

        with ThreadPoolExecutor(READ_THREADS, thread_name_prefix="game-files") as pool:
            for at in range(0, len(wanted), READ_BATCH):
                yield from (found for found in pool.map(load, wanted[at:at + READ_BATCH]) if found is not None)

    def read(self, path: str, start_line: int = 1, max_lines: int = DEFAULT_READ_LINES) -> str:
        rel, full = self.resolve(path)
        start = max(1, int(start_line))
        count = max(1, min(int(max_lines), MAX_READ_LINES))
        try:
            all_lines = decode(full.read_bytes()).splitlines()
        except OSError as e:
            raise GameFileError(f"cannot read {rel}: {e}") from None
        total = len(all_lines)
        if start > total:
            return f"{rel} has {total} lines; start_line {start} is past the end."
        end = min(total, start + count - 1)
        body = [f"{n}: {all_lines[n - 1][:1000]}" for n in range(start, end + 1)]
        header = f"{rel} lines {start}-{end} of {total}"
        footer = [f"[more: start_line={end + 1}]"] if end < total else []
        return "\n".join([header, *body, *footer])

    def run_tool(self, name: str, args: dict[str, Any]) -> str:
        if name == SEARCH_TOOL:
            return self.search(
                str(args["query"]),
                str(args.get("path_prefix") or ""),
                int(args.get("max_results", DEFAULT_RESULTS)),
                bool(args.get("regex", False)),
            )
        if name == READ_TOOL:
            return self.read(
                str(args["path"]), int(args.get("start_line", 1)), int(args.get("max_lines", DEFAULT_READ_LINES))
            )
        raise GameFileError(f"unknown game files tool {name!r}")

    # ---- events

    def event_definition(self, event_id: str, shown: Iterable[str] = ()) -> str | None:
        """Text of the top-level block that defines `event_id` (e.g. 'flavor_pol.5'), cached; see `for_player`.
        `shown`: keys of the options on the player's screen."""
        key = event_id.strip().lower()
        if not key:
            return None
        with self._lock:
            known, found = key in self._event_texts, self._event_texts.get(key)
        if not known:
            location = self._event_index().get(key)
            found = self._extract(location) if location else None
            with self._lock:
                self._event_texts[key] = found
        if found is None:
            return None
        path, block = found
        block = for_player(block, shown)
        if len(block) > EVENT_BLOCK_CHARS:
            block = block[:EVENT_BLOCK_CHARS] + f"\n# [ucięto {len(block) - EVENT_BLOCK_CHARS} znaków]"
        return f"# {path}\n{block}"

    def _event_index(self) -> dict[str, _EventLocation]:
        if self._events is not None:
            return self._events
        index: dict[str, _EventLocation] = {}
        wanted = [rel for rel in self.files() if rel.lower().startswith("events/") and rel.lower().endswith(".txt")]
        for rel, text, _size in self._texts(wanted):
            for event_id, location in index_event_blocks(rel, text).items():
                index.setdefault(event_id, location)
        self._events = index
        return index

    def warm_up(self) -> None:
        """Index the events ahead of time, so the first question about one does not wait for it."""
        self._event_index()

    def _extract(self, location: _EventLocation) -> tuple[str, str] | None:
        try:
            text = decode((self.game_dir / location.path).read_bytes())
        except OSError:
            return None
        return location.path, text[location.start:location.end]

    # ---- localisation (English names for ids)

    def localised(self, file_name: str, key: str) -> str | None:
        table = self._loc_table(file_name)
        return table.get(key.lower())

    def country_name(self, tag: str) -> str | None:
        return self.localised(f"countries_l_{self.languages[0]}.yml", tag)

    def province_name(self, province_id: int | str) -> str | None:
        return self.localised(f"prov_names_l_{self.languages[0]}.yml", f"PROV{province_id}")

    def _loc_table(self, file_name: str) -> dict[str, str]:
        with self._lock:
            cached = self._loc.get(file_name)
        if cached is not None:
            return cached
        table: dict[str, str] = {}
        try:
            text = decode((self.game_dir / "localisation" / file_name).read_bytes())
        except OSError:
            text = ""
        for line in text.splitlines():
            match = _LOC_LINE.match(line)
            if match:
                table.setdefault(match.group(1).lower(), match.group(2))
        with self._lock:
            self._loc[file_name] = table
        return table


def _clip(text: str) -> str:
    return text if len(text) <= MAX_LINE_CHARS else text[:MAX_LINE_CHARS] + "…"


def _matcher(query: str, regex: bool):
    if regex:
        try:
            pattern = re.compile(query, re.IGNORECASE | re.MULTILINE)
        except re.error as e:
            raise GameFileError(f"bad regex {query!r}: {e}") from None
        return lambda text: pattern.search(text) is not None
    needle = query.lower()
    return lambda text: needle in text.lower()
