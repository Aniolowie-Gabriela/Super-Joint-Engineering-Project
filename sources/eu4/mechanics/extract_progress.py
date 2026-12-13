"""Mission trees, achievements and game version metadata derived from a local EU4 installation.

Build-time extension (see extensions.py): `contribute(db, game, version, emit, log)` fills the tables
`mission`, `achievement`, `game_version` and emits cards of the families `mission_series`,
`achievements` and `game_version`. Everything comes from local game files only.

Query helpers for the finished index: `mission_path`, `mission_unlocks`, `mission_info`.
"""

import bisect
import datetime
import hashlib
import json
import re
import struct
from pathlib import Path

from build_index import MAX_CHARS, between, blocks, decode, localization, scalar

SERIES_FLAGS = ("slot", "generic", "ai", "has_country_shield")
SERIES_SCOPES = {"potential", "potential_on_load"}
NEGATIONS = {"NOT", "NOR"}
ASSIGNMENT = re.compile(r'(?<![\w.:@"-])([\w.:@-]+)\s*(?:=|\?=)\s*("[^"\n]*"|[^\s#{}"=]+)')
COLOR_CODE = re.compile(r"§[A-Za-z!]|£\w+£?")
DIFFICULTY = re.compile(r"\b(very\s+easy|very\s+hard|easy|normal|medium|hard|insane)\b", re.I)
VERSION_HEADER = re.compile(r"new for|achievements|\d+\.\d+", re.I)
DIFFICULTY_PL = {
    "very_easy": "bardzo łatwe", "easy": "łatwe", "medium": "średnie", "hard": "trudne",
    "very_hard": "bardzo trudne", "insane": "ekstremalnie trudne",
}
EXCERPT = 900
STEAM_APP = "236850"

SCHEMA = """
CREATE TABLE IF NOT EXISTS mission (
    symbol TEXT PRIMARY KEY, series TEXT, file TEXT, line INTEGER, slot INTEGER, position INTEGER,
    required TEXT, unlocks TEXT, potential TEXT, dlc TEXT, title TEXT,
    icon TEXT, position_explicit INTEGER, end_line INTEGER
);
CREATE INDEX IF NOT EXISTS mission_series_index ON mission(series);
CREATE TABLE IF NOT EXISTS achievement (
    symbol TEXT PRIMARY KEY, title TEXT, description TEXT, difficulty TEXT, dlc TEXT,
    file TEXT, line INTEGER, achievement_id INTEGER, end_line INTEGER
);
CREATE TABLE IF NOT EXISTS game_version (key TEXT PRIMARY KEY, value TEXT);
"""


# ---------------------------------------------------------------- generic helpers

def line_index(text):
    return [match.start() for match in re.finditer("\n", text)]


def line_of(newlines, offset):
    return bisect.bisect_left(newlines, offset) + 1


def clean_label(value):
    return COLOR_CODE.sub("", value or "").strip()


def label(labels, key):
    entry = labels.get(key) if key else None
    return clean_label(entry[0]) if entry and entry[0].strip() else None


def child(block, key):
    return next((node for node in block.children if node.key == key), None)


def conditions(text, block, negated=False):
    """Yield (key, value, negated) for scalar conditions anywhere below `block`."""
    direct = re.sub(r"#[^\n]*", "", between(text, block.opening, block.end - 1, block.children))
    for match in ASSIGNMENT.finditer(direct):
        yield match[1], match[2].strip('"'), negated
    for node in block.children:
        yield from conditions(text, node, negated ^ (node.key in NEGATIONS))


def excerpt(text, block, limit=EXCERPT):
    """Block text with leading indentation normalised, cut to `limit` characters."""
    lines = text[block.start:block.end].split("\n")
    indent = min((len(line) - len(line.lstrip()) for line in lines[1:] if line.strip()), default=0)
    body = "\n".join([lines[0].strip()] + [line[indent:].rstrip().replace("\t", "  ")
                                            for line in lines[1:] if line.strip()])
    return body if len(body) <= limit else body[:limit].rstrip() + "\n  … (skrócono, pełny tekst w pliku)"


def dlc_names(found):
    """has_dlc names in order; excluded DLC are prefixed with 'NOT '."""
    names = []
    for key, value, negated in found:
        if key == "has_dlc":
            name = f"NOT {value}" if negated else value
            if name not in names:
                names.append(name)
    return names


def split_card(header, lines, limit=MAX_CHARS):
    """Pack body lines into texts <= limit; every part starts with the header."""
    parts, current = [], []
    size = len(header) + 1
    for line in lines:
        while len(header) + len(line) + 2 > limit:  # one huge line: hard cut
            cut = limit - len(header) - 2
            lines_left = line[cut:]
            if current:
                parts.append(current)
                current, size = [], len(header) + 1
            parts.append([line[:cut]])
            line = lines_left
        if current and size + len(line) + 1 > limit:
            parts.append(current)
            current, size = [], len(header) + 1
        current.append(line)
        size += len(line) + 1
    if current or not parts:
        parts.append(current)
    return parts


def base_record(document_id, index, title, symbol, scope, section, family, text, path, lines, sha256, version):
    return {
        "chunk_id": f"{document_id}:{index}", "document_id": document_id, "title": title, "symbol": symbol,
        "scope": scope, "section": section, "family": family, "text": text, "source_path": path,
        "lines": lines, "source_type": "game_script", "game_version": version, "source_sha256": sha256,
    }


# ---------------------------------------------------------------- missions

def parse_missions(text, relative):
    """Return (series list, mission list) of one missions/*.txt file."""
    newlines = line_index(text)
    series_list, missions = [], []
    for root in blocks(text):
        flags = {key: scalar(text, root, key) for key in SERIES_FLAGS}
        scopes = [node for node in root.children if node.key in SERIES_SCOPES]
        found = [item for node in scopes for item in conditions(text, node, node.key in NEGATIONS)]
        tags = []
        for key, value, negated in found:
            if key == "tag" and not negated and re.fullmatch(r"[A-Z][A-Z0-9]{2}", value) and value not in tags:
                tags.append(value)
        slot = int(flags["slot"]) if (flags["slot"] or "").lstrip("-").isdigit() else None
        series = {
            "symbol": root.key, "file": relative, "slot": slot, "flags": flags, "tags": tags,
            "dlc": dlc_names(found), "potential": "\n".join(excerpt(text, node) for node in scopes),
            "lines": [line_of(newlines, root.start), line_of(newlines, root.end - 1)], "missions": [],
        }
        previous = 0
        for order, node in enumerate(node for node in root.children if node.key and node.key not in SERIES_SCOPES):
            required_block = child(node, "required_missions")
            required = []
            if required_block:
                inner = between(text, required_block.opening, required_block.end - 1, required_block.children)
                inner = re.sub(r"#[^\n]*", "", inner)
                required = list(dict.fromkeys(word.strip('"') for word in inner.split()))
            raw_position = scalar(text, node, "position")
            explicit = raw_position is not None and raw_position.lstrip("-").isdigit()
            position = int(raw_position) if explicit else previous + 1
            previous = position
            mission = {
                "symbol": node.key, "series": root.key, "file": relative, "order": order,
                "line": line_of(newlines, node.start), "end_line": line_of(newlines, node.end - 1),
                "slot": slot, "position": position, "position_explicit": explicit,
                "required": required, "icon": scalar(text, node, "icon"),
            }
            series["missions"].append(mission)
            missions.append(mission)
        series_list.append(series)
    return series_list, missions


def series_card(series, labels, missions_by_symbol, sha256, version):
    """Records (one or more chunks) describing one mission series."""
    flags = series["flags"]
    countries = ", ".join(f"{tag} ({label(labels, tag) or tag})" for tag in series["tags"])
    first_titles = [mission["title"] for mission in series["missions"][:2]]
    title = f"Drzewo misji: {series['symbol']}"
    if countries:
        title += f" – {countries}"
    elif first_titles:
        title += f" – {', '.join(first_titles)}"
    header = [f"Seria misji (kolumna drzewa misji) {series['symbol']}."]
    if countries:
        header.append(f"Kraje (tag w potential): {countries}.")
    elif flags.get("generic") == "yes":
        header.append("Seria ogólna (generic = yes) dla krajów spełniających warunki potential.")
    header.append(
        f"Kolumna (slot): {series['slot'] if series['slot'] is not None else 'brak'}; generic: "
        f"{flags.get('generic') or 'brak'}; ai: {flags.get('ai') or 'brak'}; tarcza kraju "
        f"(has_country_shield): {flags.get('has_country_shield') or 'brak'}."
    )
    if series["dlc"]:
        header.append("DLC w warunkach (NOT = seria znika z tym DLC): " + ", ".join(series["dlc"]) + ".")
    header.append(f"Plik: {series['file']}, linie {series['lines'][0]}-{series['lines'][1]}.")
    body = []
    if series["potential"]:
        body += ["Warunki dostępności:", *series["potential"].split("\n"), ""]
    ordered = sorted(series["missions"], key=lambda item: (item["position"], item["order"]))
    body.append(f"Misje w kolejności pozycji ({len(ordered)}):")
    for mission in ordered:
        needs = []
        for name in mission["required"]:
            other = missions_by_symbol.get(name)
            where = "" if not other or other["series"] == series["symbol"] else f", kolumna {other['series']}"
            needs.append(f"{other['title'] if other else name} [{name}{where}]")
        position = f"pozycja {mission['position']}" + ("" if mission["position_explicit"] else " (domyślna)")
        body.append(f"- {mission['title']} [{mission['symbol']}] – {position}, l. {mission['line']}; "
                    f"Wymaga: {', '.join(needs) if needs else 'nic (misja startowa)'}.")
    head = "\n".join(header)
    parts = split_card(head, body)
    document_id = f"mission_series:{series['file']}:{series['symbol']}"
    records = []
    for index, part in enumerate(parts):
        listed = [mission for mission in ordered
                  if any(f"[{mission['symbol']}] – pozycja" in line for line in part)]
        lines = series["lines"] if index == 0 or not listed else [
            min(item["line"] for item in listed), max(item["end_line"] for item in listed)]
        section = f"część {index + 1}/{len(parts)}" if len(parts) > 1 else ""
        part_head = head if index == 0 else f"Seria misji {series['symbol']} ({section}), plik {series['file']}."
        record = base_record(document_id, index, title, series["symbol"], series["file"], section,
                             "mission_series", (part_head + "\n" + "\n".join(part)).strip(), series["file"],
                             lines, sha256, version)
        names = [mission["symbol"] for mission in (listed if len(parts) > 1 else ordered)]
        titles = [mission["title"] for mission in (listed if len(parts) > 1 else ordered)
                  if mission["title"] != mission["symbol"]]
        record["aliases"] = list(dict.fromkeys([series["symbol"], *names, *titles]))
        record["tags"] = ["misja", "misje", "drzewo misji", "seria misji", "kolumna misji", "mission tree",
                          *series["tags"], *(label(labels, tag) or tag for tag in series["tags"])]
        record["countries"] = series["tags"]
        record["slot"] = series["slot"]
        record["dlc"] = series["dlc"]
        record["missions"] = names
        records.append(record)
    return records


def mission_records(game, labels, version, log):
    paths = sorted((game / "missions").rglob("*.txt"))
    all_series, missions, hashes, errors = [], [], {}, []
    for path in paths:
        relative = path.relative_to(game).as_posix()
        text, _, sha256 = decode(path)
        try:
            series_list, found = parse_missions(text, relative)
        except ValueError as error:
            errors.append({"path": relative, "reason": str(error)})
            continue
        hashes[relative] = sha256
        all_series += series_list
        missions += found
    by_symbol = {}
    duplicates = []
    for mission in missions:
        mission["title"] = label(labels, mission["symbol"] + "_title") or mission["symbol"]
        mission["unlocks"] = []
        if mission["symbol"] in by_symbol:
            duplicates.append(mission["symbol"])
        by_symbol.setdefault(mission["symbol"], mission)
    missing = set()
    for mission in missions:
        for name in mission["required"]:
            if name in by_symbol:
                by_symbol[name]["unlocks"].append(mission["symbol"])
            else:
                missing.add(name)
    log.update(mission_files=len(paths), mission_series=len(all_series), missions=len(missions),
               mission_structure_errors=errors, mission_duplicates=sorted(set(duplicates)),
               missing_required_missions=sorted(missing)[:50],
               missions_default_position=sum(not item["position_explicit"] for item in missions))
    return all_series, by_symbol, hashes


def store_missions(db, all_series):
    rows = []
    for series in all_series:
        for mission in series["missions"]:
            rows.append((mission["symbol"], series["symbol"], series["file"], mission["line"], series["slot"],
                         mission["position"], json.dumps(mission["required"]),
                         json.dumps(mission["unlocks"]),
                         series["potential"], json.dumps(series["dlc"], ensure_ascii=False), mission["title"],
                         mission["icon"], int(mission["position_explicit"]), mission["end_line"]))
    db.executemany("INSERT OR REPLACE INTO mission VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)


# ---------------------------------------------------------------- achievements

def achievement_difficulties(text, roots):
    """Difficulty from comments in the script: block headers persist, single comments apply to the next item."""
    result, persistent, cursor = {}, None, 0
    for root in roots:
        gap = text[cursor:root.start]
        local = None
        for comment in re.findall(r"#([^\n]*)", gap):
            match = DIFFICULTY.search(comment)
            if match and re.search(r"achievements", comment, re.I):
                persistent, local = match[1], None
            elif match:
                local = match[1]
            elif VERSION_HEADER.search(comment):
                persistent, local = None, None
        value = local or persistent
        if value:
            value = re.sub(r"\s+", "_", value.lower())
            result[root.key] = "medium" if value == "normal" else value
        cursor = root.end
    return result


def parse_achievements(text, labels):
    newlines = line_index(text)
    roots = blocks(text)
    difficulties = achievement_difficulties(text, roots)
    items = []
    for root in roots:
        if not root.key:
            continue
        key = scalar(text, root, "localization")
        raw_id = scalar(text, root, "id")
        found = [item for name in ("visible", "possible", "happened")
                 for node in [child(root, name)] if node for item in conditions(text, node)]
        tooltips = []
        for name in ("possible", "happened"):
            node = child(root, name)
            for key_name, value, _ in conditions(text, node) if node else ():
                if key_name == "tooltip" and (english := label(labels, value)) and english not in tooltips:
                    tooltips.append(english)
        items.append({
            "symbol": root.key, "id": int(raw_id) if (raw_id or "").isdigit() else None, "localization": key,
            "title": label(labels, f"{key}_NAME") if key else None,
            "description": label(labels, f"{key}_DESC") if key else None,
            "difficulty": difficulties.get(root.key),
            "dlc": [name for name in dlc_names(found) if not name.startswith("NOT ")],
            "line": line_of(newlines, root.start), "end_line": line_of(newlines, root.end - 1),
            "parts": {name: excerpt(text, node, 1600) for name in
                      ("visible", "possible", "happened", "provinces_to_highlight")
                      if (node := child(root, name))},
            "tooltips": tooltips,
        })
    return items


def achievement_card(item, relative, sha256, version):
    title = item["title"] or item["symbol"]
    header = [f"Osiągnięcie (achievement) „{title}” [{item['symbol']}"
              + (f", id {item['id']}" if item["id"] is not None else "") + "]."]
    if item["description"]:
        header.append(f"Opis w grze: {item['description']}")
    if item["difficulty"]:
        header.append(f"Trudność (z komentarza w pliku): {item['difficulty'].replace('_', ' ')} – "
                      f"{DIFFICULTY_PL.get(item['difficulty'], item['difficulty'])}.")
    if item["dlc"]:
        header.append("Wymaga DLC: " + ", ".join(item["dlc"]) + ".")
    header.append(f"Plik: {relative}, linie {item['line']}-{item['end_line']}.")
    body = []
    labels_pl = {"visible": "Widoczność (visible)", "possible": "Warunki startowe (possible)",
                 "happened": "Cel do spełnienia (happened)",
                 "provinces_to_highlight": "Podświetlane prowincje (provinces_to_highlight)"}
    for name in ("possible", "happened", "visible", "provinces_to_highlight"):
        if name in item["parts"]:
            body += [f"{labels_pl[name]}:", *item["parts"][name].split("\n")]
    if item["tooltips"]:
        body += ["Opisy warunków z lokalizacji:", *(f"- {text}" for text in item["tooltips"])]
    head = "\n".join(header)
    parts = split_card(head, body)
    document_id = f"achievement:{relative}:{item['symbol']}"
    records = []
    for index, part in enumerate(parts):
        section = f"część {index + 1}/{len(parts)}" if len(parts) > 1 else ""
        part_head = head if index == 0 else f"Osiągnięcie „{title}” [{item['symbol']}] ({section})."
        record = base_record(document_id, index, title, item["symbol"], "achievements", section, "achievements",
                             (part_head + "\n" + "\n".join(part)).strip(), relative,
                             [item["line"], item["end_line"]], sha256, version)
        record["aliases"] = list(dict.fromkeys(
            name for name in (item["symbol"], item["title"], item["localization"],
                              item["symbol"].removeprefix("achievement_").replace("_", " ")) if name))
        record["tags"] = ["osiągnięcie", "osiągnięcia", "achievement", "ironman", *item["dlc"]]
        if item["difficulty"]:
            record["tags"] += [item["difficulty"].replace("_", " "), DIFFICULTY_PL[item["difficulty"]]]
        record["achievement_id"] = item["id"]
        record["difficulty"] = item["difficulty"]
        record["dlc"] = item["dlc"]
        records.append(record)
    return records


# ---------------------------------------------------------------- game version

def dlc_folders(game, folder):
    found = []
    for path in sorted((game / folder).glob("*/*.dlc")):
        text = decode(path)[0]
        values = dict(ASSIGNMENT.findall(text))
        found.append({"folder": f"{folder}/{path.parent.name}", "name": values.get("name", "").strip('"'),
                      "category": values.get("category", "").strip('"'),
                      "steam_id": values.get("steam_id", "").strip('"') or None})
    return found


def exe_timestamp(path):
    """Link time from the PE header of eu4.exe (UTC), or None."""
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
        offset = struct.unpack_from("<I", head, 0x3C)[0]
        if head[offset:offset + 4] != b"PE\0\0":
            return None
        stamp = struct.unpack_from("<I", head, offset + 8)[0]
    except (OSError, struct.error):
        return None
    return datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def steam_build(game):
    """Steam build id from the local app manifest next to the library (only appid and buildid are read)."""
    path = game.parent.parent / f"appmanifest_{STEAM_APP}.acf"
    if not path.is_file():
        return None
    text = decode(path)[0]
    build = re.search(r'"buildid"\s+"(\d+)"', text)
    return build[1] if build else None


def version_values(game):
    values = {}
    settings_path = game / "launcher-settings.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8-sig"))
    values["raw_version"] = settings.get("rawVersion", "")
    values["version_string"] = settings.get("version", "")
    if match := re.search(r"\(([0-9a-fA-F]{4})\)", values["version_string"]):
        values["checksum"] = match[1]
    if match := re.search(r"v[\d.]+\s+(.+?)\s*\(", values["version_string"]):
        values["version_name"] = match[1]
    for name in ("eu4_rev", "eu4_branch", "clausewitz_rev", "clausewitz_branch"):
        path = game / f"{name}.txt"
        if path.is_file():
            values[name] = path.read_text(encoding="utf-8", errors="replace").strip()
    if stamp := exe_timestamp(game / "eu4.exe"):
        values["exe_link_time"] = stamp
    if build := steam_build(game):
        values["steam_buildid"] = build
        values["steam_buildid_source"] = f"steamapps/appmanifest_{STEAM_APP}.acf"
    values["dlc_folders"] = json.dumps(dlc_folders(game, "dlc"), ensure_ascii=False)
    values["builtin_dlc_folders"] = json.dumps(dlc_folders(game, "builtin_dlc"), ensure_ascii=False)
    return values, settings_path


def version_record(values, settings_path, version):
    raw = settings_path.read_bytes()
    dlc = json.loads(values["dlc_folders"])
    builtin = json.loads(values["builtin_dlc_folders"])
    lines = [
        f"Wersja gry Europa Universalis IV w tej bazie: {values.get('raw_version', '')} "
        f"(pełny opis: {values.get('version_string', '')}).",
        f"Nazwa aktualizacji: {values.get('version_name', 'brak')}; suma kontrolna (checksum) w opisie wersji: "
        f"{values.get('checksum', 'brak')}.",
        f"Gałąź gry (eu4_branch.txt): {values.get('eu4_branch', 'brak')}; rewizja gry (eu4_rev.txt): "
        f"{values.get('eu4_rev', 'brak')}.",
        f"Silnik Clausewitz: gałąź {values.get('clausewitz_branch', 'brak')}, rewizja "
        f"{values.get('clausewitz_rev', 'brak')}.",
    ]
    if "exe_link_time" in values:
        lines.append(f"Data kompilacji eu4.exe (znacznik czasu w nagłówku PE): {values['exe_link_time']}.")
    if "steam_buildid" in values:
        lines.append(f"Numer kompilacji Steam (buildid z {values['steam_buildid_source']}): {values['steam_buildid']}.")
    lines.append(f"Foldery DLC w dlc/ ({len(dlc)}; to pliki zainstalowane lokalnie, nie lista posiadanych dodatków):")
    lines += [f"- {item['name']} ({item['category'] or 'brak kategorii'}) – {item['folder']}" for item in dlc]
    lines.append(f"Dodatki wbudowane w grę, builtin_dlc/ ({len(builtin)}):")
    lines += [f"- {item['name']} ({item['category'] or 'brak kategorii'}) – {item['folder']}" for item in builtin]
    lines.append("Gra bez modów; odpowiedzi dotyczą tej wersji.")
    record = base_record("game_version:launcher-settings.json", 0,
                         f"Wersja gry EU4 {values.get('raw_version', version).removeprefix('v')}"
                         + (f" {values['version_name']}" if values.get("version_name") else "")
                         + (f" ({values['checksum']})" if values.get("checksum") else ""),
                         "game_version", "game", "", "game_version", "\n".join(lines)[:MAX_CHARS],
                         "launcher-settings.json", [1, raw.count(b"\n") + 1], hashlib.sha256(raw).hexdigest(),
                         version)
    plain = values.get("raw_version", "").removeprefix("v")
    record["aliases"] = list(dict.fromkeys(name for name in (
        "game_version", values.get("raw_version"), plain, ".".join(plain.split(".")[:3]),
        values.get("version_name"), values.get("checksum"), values.get("steam_buildid")) if name))
    record["tags"] = ["wersja", "wersja gry", "patch", "łatka", "aktualizacja", "dlc", "dodatki", "checksum"]
    record["values"] = {key: value for key, value in values.items() if not key.endswith("dlc_folders")}
    return record


# ---------------------------------------------------------------- extension entry point

def contribute(db, game, version, emit, log):
    if game is None:
        log["note"] = "Brak katalogu gry – pominięto misje, osiągnięcia i wersję."
        return
    game = Path(game)
    db.executescript(SCHEMA)
    labels, _ = localization(game)

    all_series, by_symbol, hashes = mission_records(game, labels, version, log)
    store_missions(db, all_series)
    cards = 0
    for series in all_series:
        for record in series_card(series, labels, by_symbol, hashes[series["file"]], version):
            emit(record)
            cards += 1
    log["mission_series_chunks"] = cards

    path = game / "common/achievements.txt"
    if path.is_file():
        relative = path.relative_to(game).as_posix()
        text, _, sha256 = decode(path)
        items = parse_achievements(text, labels)
        db.executemany("INSERT OR REPLACE INTO achievement VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (item["symbol"], item["title"], item["description"], item["difficulty"],
             json.dumps(item["dlc"], ensure_ascii=False), relative, item["line"], item["id"], item["end_line"])
            for item in items])
        chunks = 0
        for item in items:
            for record in achievement_card(item, relative, sha256, version):
                emit(record)
                chunks += 1
        log.update(achievements=len(items), achievement_chunks=chunks,
                   achievements_without_title=sum(not item["title"] for item in items),
                   achievements_with_difficulty=sum(bool(item["difficulty"]) for item in items))
    else:
        log["achievements"] = 0
        log["achievements_note"] = "Brak pliku common/achievements.txt."

    if (game / "launcher-settings.json").is_file():
        values, settings_path = version_values(game)
        db.executemany("INSERT OR REPLACE INTO game_version VALUES (?, ?)", values.items())
        emit(version_record(values, settings_path, version))
        log["game_version"] = values.get("raw_version")


# ---------------------------------------------------------------- query helpers

def mission_info(db, symbol):
    row = db.execute("SELECT symbol, series, file, line, slot, position, required, unlocks, title "
                     "FROM mission WHERE symbol = ?", (symbol,)).fetchone()
    if row is None:
        return None
    keys = ("symbol", "series", "file", "line", "slot", "position", "required", "unlocks", "title")
    info = dict(zip(keys, row))
    info["required"] = json.loads(info["required"] or "[]")
    info["unlocks"] = json.loads(info["unlocks"] or "[]")
    return info


def _edges(db, symbol, column):
    row = db.execute(f"SELECT {column} FROM mission WHERE symbol = ?", (symbol,)).fetchone()
    return json.loads(row[0] or "[]") if row else []


def mission_path(db, symbol):
    """All prerequisite missions of `symbol` in topological order (prerequisites first), without `symbol`."""
    order, state = [], {}
    stack = [(symbol, iter(_edges(db, symbol, "required")))]
    state[symbol] = "open"
    while stack:
        name, pending = stack[-1]
        following = next(pending, None)
        if following is None:
            stack.pop()
            state[name] = "done"
            order.append(name)
        elif following not in state:  # cycles ("open") and finished nodes are skipped
            state[following] = "open"
            stack.append((following, iter(_edges(db, following, "required"))))
    return order[:-1]


def mission_unlocks(db, symbol, transitive=False):
    """Missions that list `symbol` in required_missions; with transitive=True all later missions (BFS order)."""
    direct = _edges(db, symbol, "unlocks")
    if not transitive:
        return direct
    seen, queue = [], list(direct)
    while queue:
        name = queue.pop(0)
        if name in seen or name == symbol:
            continue
        seen.append(name)
        queue += _edges(db, name, "unlocks")
    return seen
