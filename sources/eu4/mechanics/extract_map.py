"""Map geography for the EU4 index: provinces, their borders, straits and the 1444 start state.

Build-time extension (see extensions.py). Everything is derived from the local game files:

- map/provinces.bmp + map/definition.csv: every province is one RGB colour. Two provinces are
  neighbours when a pixel of one touches a pixel of the other to the right or below. The map is a
  cylinder, so the last pixel column also touches the first one (the Pacific).
- map/adjacencies.csv adds straits (type sea), lake crossings (type lake) and canals.
- map/default.map (sea_starts, lakes) and map/climate.txt (impassable) classify provinces.
- map/area.txt, region.txt, superregion.txt, continent.txt, climate.txt, terrain.txt,
  common/tradenodes/00_tradenodes.txt give the groupings.
- history/provinces/*.txt give owner, culture, religion, goods and development on 11.11.1444.

Tables: `province` and `adjacency` (stored in both directions). Cards: family `provinces`
(one per land province) and `map_areas` (one per area). Coordinates `cx`, `cy` are pixel
centroids in game map coordinates (x from the left, y from the bottom, like positions.txt).
"""

import bisect
import collections
import re
import sqlite3
import unicodedata
from contextlib import closing
from pathlib import Path

from build_index import MAX_CHARS, between, blocks, decode, localization

START = (1444, 11, 11)
START_LABEL = "11.11.1444"
HISTORY_KEYS = ("owner", "controller", "culture", "religion", "trade_goods",
                "base_tax", "base_production", "base_manpower")
DEVELOPMENT = ("base_tax", "base_production", "base_manpower")
CSV_KINDS = {"sea": "strait", "lake": "strait", "canal": "canal"}
NOT_CONTINENTS = {"island_check_provinces", "new_world"}
TAGS = ["prowincja", "sąsiedztwo", "granica", "obszar", "region", "sąsiad", "sąsiedzi", "graniczy",
        "province", "neighbours", "border"]
KIND_PL = {"land": "prowincja lądowa", "sea": "strefa morska", "lake": "jezioro",
           "wasteland": "pustkowie (nieprzejezdne)"}
EDGE_PL = {
    "land": "Sąsiedzi lądowi (wspólna granica)",
    "strait": "Przez cieśninę (armia przechodzi przez morze)",
    "canal": "Przez kanał",
    "coast": "Sąsiednie strefy morskie (wybrzeże)",
    "lake": "Sąsiednie jeziora",
    "sea": "Sąsiednie strefy morskie",
    "impassable": "Granica z nieprzejezdnym pustkowiem",
}
EDGE_ORDER = ("land", "strait", "canal", "coast", "lake", "sea", "impassable")
FOLD = str.maketrans({"ø": "o", "æ": "ae", "ł": "l", "đ": "d", "ß": "ss", "œ": "oe", "þ": "th",
                      "ı": "i", "ð": "d"})


# ---------------------------------------------------------------- generic helpers

def fold(text):
    """Lowercase, strip diacritics and punctuation, for name matching."""
    text = unicodedata.normalize("NFKD", str(text).casefold().translate(FOLD))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


class Lines:
    """Offset -> 1-based line number."""

    def __init__(self, text):
        self.offsets = [match.start() for match in re.finditer("\n", text)]

    def __call__(self, offset):
        return bisect.bisect_left(self.offsets, offset) + 1

    def span(self, block):
        return [self(block.start), self(block.end - 1)]


def words(text):
    return re.sub(r"#[^\n]*", "", text).split()


def numbers(text):
    return [int(word) for word in words(text) if word.isdigit()]


def direct(text, block):
    return between(text, block.opening, block.end - 1, block.children)


def child(block, key):
    return next((item for item in block.children if item.key == key), None)


def read(game, relative):
    path = Path(game) / relative
    return decode(path)[0] if path.is_file() else ""


# ---------------------------------------------------------------- text definitions

def groups(text, kind="numbers"):
    """Top-level `name = { ... }` blocks -> {name: (members, [first_line, last_line])}."""
    found = {}
    if not text:
        return found
    lines = Lines(text)
    for block in blocks(text):
        if not block.key:
            continue
        if kind == "areas":
            inner = child(block, "areas")
            members = words(direct(text, inner)) if inner else []
        elif kind == "regions":
            members = [word for word in words(direct(text, block)) if word.endswith("_region")]
        else:
            members = numbers(direct(text, block))
        found[block.key] = (members, lines.span(block))
    return found


def default_map(text):
    found = {}
    for block in blocks(text) if text else ():
        if block.key in {"sea_starts", "lakes", "only_used_for_random"}:
            found[block.key] = set(numbers(direct(text, block)))
    return found


def terrain_overrides(text):
    """{province: (terrain category, override lines)} from terrain_override lists in terrain.txt.

    Only explicit overrides: a majority vote over terrain.bmp agreed with the overrides for ~10%
    of provinces in 1.37.5.0, so the game's automatic assignment is not reproduced here.
    """
    overrides = {}
    if not text:
        return overrides
    lines = Lines(text)
    for block in blocks(text):
        if block.key == "categories":
            for category in block.children:
                override = child(category, "terrain_override")
                if override:
                    for number in numbers(direct(text, override)):
                        overrides.setdefault(number, (category.key, lines.span(override)))
    return overrides


def trade_nodes(text):
    members = {}
    paths = []
    if not text:
        return members, paths
    lines = Lines(text)
    for block in blocks(text):
        inner = child(block, "members")
        if inner:
            for number in numbers(direct(text, inner)):
                members.setdefault(number, (block.key, lines.span(block)))
        for outgoing in (item for item in block.children if item.key == "outgoing"):
            path = child(outgoing, "path")
            if path:
                paths.append(numbers(direct(text, path)))
    return members, paths


def adjacency_rows(text):
    """Rows of adjacencies.csv as dicts with their line number."""
    rows = []
    for line, row in enumerate(text.splitlines(), start=1):
        parts = [part.strip() for part in row.split(";")]
        if line == 1 or len(parts) < 4 or not parts[0].lstrip("-").isdigit():
            continue
        start, end = int(parts[0]), int(parts[1])
        if start < 0 or end < 0:
            continue
        through = int(parts[3]) if parts[3].lstrip("-").isdigit() and int(parts[3]) > 0 else None
        rows.append({"a": start, "b": end, "type": parts[2].lower(), "through": through,
                     "comment": parts[8] if len(parts) > 8 else "", "line": line})
    return rows


def definition_rows(text):
    rows = {}
    for line, row in enumerate(text.splitlines(), start=1):
        parts = row.split(";")
        if len(parts) >= 4 and parts[0].strip().isdigit():
            try:
                colour = tuple(int(part) for part in parts[1:4])
            except ValueError:
                continue
            rows[int(parts[0])] = {"colour": colour, "name": parts[4].strip() if len(parts) > 4 else "",
                                   "line": line}
    return rows


def history_state(text):
    """Province state on the start date: top-level values, then dated blocks up to START in order."""
    state = {}
    roots = blocks(text)

    def apply(chunk):
        for match in re.finditer(r"(?<![\w.])(add_)?(\w+)\s*=\s*([\w.\-]+)", re.sub(r"#[^\n]*", "", chunk)):
            added, key, value = match.groups()
            if key not in HISTORY_KEYS:
                continue
            if key in DEVELOPMENT:
                try:
                    number = float(value)
                except ValueError:
                    continue
                state[key] = state.get(key, 0) + number if added else number
            elif not added:
                state[key] = value

    apply(between(text, 0, len(text), roots))
    dated = []
    for order, block in enumerate(roots):
        match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", block.key)
        if match and tuple(map(int, match.groups())) <= START:
            dated.append((tuple(map(int, match.groups())), order, block))
    for _, _, block in sorted(dated, key=lambda item: item[:2]):
        apply(direct(text, block))
    return state


def province_histories(game):
    folder = Path(game) / "history/provinces"
    found = {}
    for path in sorted(folder.glob("*.txt")) if folder.is_dir() else ():
        match = re.match(r"\s*(\d+)", path.name)
        if match:
            found[int(match[1])] = (history_state(decode(path)[0]), f"history/provinces/{path.name}")
    return found


def great_project_lines(game, names):
    relative = "common/great_projects/00_great_projects.txt"
    text = read(game, relative)
    found = {}
    for name in names:
        match = re.search(rf"(?m)^{re.escape(name)}\s*=\s*\{{", text) if name else None
        if match:
            found[name] = [relative, text.count("\n", 0, match.start()) + 1]
    return found


# ---------------------------------------------------------------- bitmap

def province_ids(path, colours):
    """provinces.bmp -> 2-D array of province ids (0 = colour not in definition.csv)."""
    import numpy as np
    from PIL import Image

    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"))
    lookup = np.zeros(1 << 24, dtype=np.uint16)
    for number, (red, green, blue) in sorted(colours.items(), reverse=True):
        lookup[(red << 16) | (green << 8) | blue] = number  # lowest id wins on duplicate colours
    code = (rgb[..., 0].astype(np.uint32) << 16) | (rgb[..., 1].astype(np.uint32) << 8) | rgb[..., 2]
    return lookup[code]


def pixel_stats(ids):
    """Pixel count and centroid (game coordinates, wrap-aware) for every id."""
    import numpy as np

    height, width = ids.shape
    flat = ids.ravel().astype(np.int64)
    size = int(flat.max()) + 1
    columns = np.tile(np.arange(width, dtype=np.float64), height)
    rows = np.repeat(np.arange(height, dtype=np.float64), width)
    count = np.bincount(flat, minlength=size)
    with np.errstate(invalid="ignore", divide="ignore"):
        cx = np.bincount(flat, weights=columns, minlength=size) / count
        cy = np.bincount(flat, weights=rows, minlength=size) / count
        # A province cut by the map edge: average with the left part shifted one map width right.
        left = np.bincount(flat, weights=(columns < width / 4), minlength=size)
        right = np.bincount(flat, weights=(columns >= width * 3 / 4), minlength=size)
        split = (left > 0) & (right > 0)
        if split.any():
            shifted = np.where(columns < width / 2, columns + width, columns)
            cx = np.where(split, (np.bincount(flat, weights=shifted, minlength=size) / count) % width, cx)
    return count, cx, (height - 1) - cy


def pixel_borders(ids, wrap=True):
    """{(low_id, high_id): shared border pixels} for 4-neighbourhood, optionally across x edges."""
    import numpy as np

    pairs = [(ids[:, :-1], ids[:, 1:]), (ids[:-1, :], ids[1:, :])]
    if wrap:
        pairs.append((ids[:, -1], ids[:, 0]))
    chunks = []
    for first, second in pairs:
        mask = first != second
        a = first[mask].astype(np.int64)
        b = second[mask].astype(np.int64)
        chunks.append(np.minimum(a, b) * 65536 + np.maximum(a, b))
    keys, counts = np.unique(np.concatenate(chunks), return_counts=True)
    low, high = keys // 65536, keys % 65536
    keep = low > 0
    return {(int(a), int(b)): int(c) for a, b, c in zip(low[keep], high[keep], counts[keep])}


def edge_kind(first, second):
    kinds = {first, second}
    if "wasteland" in kinds:
        return "impassable"
    if "lake" in kinds:
        return "lake"
    if kinds == {"land"}:
        return "land"
    if kinds == {"sea"}:
        return "sea"
    return "coast"


# ---------------------------------------------------------------- tables

def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS province (
            id INTEGER PRIMARY KEY, name TEXT, kind TEXT, area TEXT, region TEXT, superregion TEXT,
            continent TEXT, trade_node TEXT, climate TEXT, terrain TEXT, owner_1444 TEXT, culture TEXT,
            religion TEXT, trade_goods TEXT, development INTEGER, cx REAL, cy REAL, pixels INTEGER,
            controller_1444 TEXT, base_tax REAL, base_production REAL, base_manpower REAL,
            definition_name TEXT
        );
        CREATE TABLE IF NOT EXISTS adjacency (
            a INTEGER, b INTEGER, kind TEXT, border INTEGER, through INTEGER,
            PRIMARY KEY(a, b, kind)
        );
        DELETE FROM province;
        DELETE FROM adjacency;
    """)


def build_tables(db, game, log):
    """Read the game files and fill `province` and `adjacency`. Returns data for the cards."""
    game = Path(game)
    definitions = definition_rows(read(game, "map/definition.csv"))
    special = default_map(read(game, "map/default.map"))
    climates = groups(read(game, "map/climate.txt"))
    wasteland = set(climates.get("impassable", ((), None))[0])
    colours = {number: row["colour"] for number, row in definitions.items()
               if number not in special.get("only_used_for_random", ())}
    ids = province_ids(game / "map/provinces.bmp", colours)
    count, cx, cy = pixel_stats(ids)
    on_map = [number for number in definitions if number < len(count) and count[number] > 0]

    def kind_of(number):
        if number in special.get("sea_starts", ()):
            return "sea"
        if number in special.get("lakes", ()):
            return "lake"
        return "wasteland" if number in wasteland else "land"

    kinds = {number: kind_of(number) for number in on_map}
    edges = {}
    for (a, b), border in pixel_borders(ids, wrap=True).items():
        if a in kinds and b in kinds:
            edges[(a, b, edge_kind(kinds[a], kinds[b]))] = [border, None, None]
    wrap_pairs = len({tuple(sorted(pair)) for pair in zip(ids[:, -1].tolist(), ids[:, 0].tolist())
                      if pair[0] != pair[1] and pair[0] in kinds and pair[1] in kinds})
    csv_rows = adjacency_rows(read(game, "map/adjacencies.csv"))
    for row in csv_rows:
        a, b = sorted((row["a"], row["b"]))
        if row["type"] == "impassable":
            for key in [key for key in edges if key[:2] == (a, b)]:
                del edges[key]
            edges[(a, b, "impassable")] = [0, row["through"], row]
        elif row["type"] in CSV_KINDS:
            edges[(a, b, CSV_KINDS[row["type"]])] = [0, row["through"], row]

    areas = groups(read(game, "map/area.txt"))
    regions = groups(read(game, "map/region.txt"), "areas")
    superregions = groups(read(game, "map/superregion.txt"), "regions")
    continents = groups(read(game, "map/continent.txt"))
    overrides = terrain_overrides(read(game, "map/terrain.txt"))
    nodes, node_paths = trade_nodes(read(game, "common/tradenodes/00_tradenodes.txt"))
    histories = province_histories(game)
    area_of = {number: name for name, (members, _) in areas.items() for number in members}
    region_of = {area: name for name, (members, _) in regions.items() for area in members}
    super_of = {region: name for name, (members, _) in superregions.items() for region in members}
    continent_of = {}
    for name, (members, _) in continents.items():
        if name not in NOT_CONTINENTS:
            for number in members:
                continent_of.setdefault(number, name)
    climate_of = collections.defaultdict(list)
    for name, (members, _) in climates.items():
        if name != "impassable":
            for number in members:
                climate_of[number].append(name)
    labels, _ = localization(game)

    provinces = {}
    for number in on_map:
        state = histories.get(number, ({}, None))[0]
        area = area_of.get(number)
        region = region_of.get(area)
        name = labels.get(f"PROV{number}", (definitions[number]["name"],))[0] or definitions[number]["name"]
        development = None
        if any(key in state for key in DEVELOPMENT):
            development = int(round(sum(state.get(key, 0) for key in DEVELOPMENT)))
        provinces[number] = {
            "id": number, "name": name, "kind": kinds[number], "area": area, "region": region,
            "superregion": super_of.get(region), "continent": continent_of.get(number),
            "trade_node": nodes.get(number, (None,))[0], "climate": ",".join(climate_of.get(number, [])) or None,
            "terrain": overrides.get(number, (None,))[0], "owner_1444": state.get("owner"), "culture": state.get("culture"),
            "religion": state.get("religion"), "trade_goods": state.get("trade_goods"),
            "development": development, "cx": round(float(cx[number]), 1), "cy": round(float(cy[number]), 1),
            "pixels": int(count[number]), "controller_1444": state.get("controller"),
            "base_tax": state.get("base_tax"), "base_production": state.get("base_production"),
            "base_manpower": state.get("base_manpower"), "definition_name": definitions[number]["name"],
        }
    columns = list(next(iter(provinces.values())).keys()) if provinces else []
    db.executemany(f"INSERT INTO province({','.join(columns)}) VALUES ({','.join('?' * len(columns))})",
                   ([row[key] for key in columns] for row in provinces.values()))
    db.executemany("INSERT OR IGNORE INTO adjacency VALUES (?, ?, ?, ?, ?)",
                   (row for (a, b, kind), (border, through, _) in edges.items()
                    for row in ((a, b, kind, border, through), (b, a, kind, border, through))))

    adjacent = {(a, b) for a, b, _ in edges} | {(b, a) for a, b, _ in edges}
    across = sum(1 for path in node_paths for a, b in zip(path, path[1:])
                 if (a, b) in adjacent and abs(cx[a] - cx[b]) > ids.shape[1] / 2)
    by_kind = collections.Counter(row["kind"] for row in provinces.values())
    log.update({
        "provinces": len(provinces), "province_kinds": dict(sorted(by_kind.items())),
        "adjacency_rows": 2 * len(edges),
        "edge_kinds": dict(sorted(collections.Counter(kind for _, _, kind in edges).items())),
        "wrap_pairs": wrap_pairs, "trade_path_steps_across_map_edge": across,
        "terrain_override": sum(1 for row in provinces.values() if row["terrain"]),
        "history_files": len(histories), "map_size": [int(ids.shape[1]), int(ids.shape[0])],
    })
    return {
        "provinces": provinces, "edges": edges, "labels": labels, "definitions": definitions,
        "areas": areas, "regions": regions, "superregions": superregions, "continents": continents,
        "nodes": nodes, "histories": histories, "overrides": overrides, "climates": climates,
        "canals": great_project_lines(game, {row["comment"] for row in csv_rows if row["type"] == "canal"}),
    }


# ---------------------------------------------------------------- cards

def label(labels, key, suffix=""):
    if not key:
        return "brak"
    text = labels.get(key, ("",))[0].strip()
    return f"{text} ({key}{suffix})" if text and text != key else key


def province_card(data, number, version):
    provinces, labels = data["provinces"], data["labels"]
    row = provinces[number]
    name = row["name"]
    refs = [{"path": "map/definition.csv", "lines": [data["definitions"][number]["line"]] * 2}]
    lines = [f"Prowincja {name} (id {number}, klucz PROV{number}) – {KIND_PL[row['kind']]}."]
    place = [f"obszar {label(labels, row['area'])}", f"region {label(labels, row['region'])}",
             f"superregion {label(labels, row['superregion'])}", f"kontynent {label(labels, row['continent'])}"]
    lines.append("Położenie: " + " → ".join(place) + ".")
    if row["area"]:
        refs.append({"path": "map/area.txt", "lines": data["areas"][row["area"]][1]})
    if row["region"]:
        refs.append({"path": "map/region.txt", "lines": data["regions"][row["region"]][1]})
    lines.append(f"Węzeł handlowy: {label(labels, row['trade_node'])}.")
    if row["trade_node"]:
        refs.append({"path": "common/tradenodes/00_tradenodes.txt", "lines": data["nodes"][number][1]})
    climate = ", ".join(label(labels, key) for key in (row["climate"] or "").split(",") if key)
    lines.append("Klimat: " + (climate or "umiarkowany (brak wpisu w map/climate.txt)") + ".")
    if row["terrain"]:
        lines.append(f"Teren: {label(labels, row['terrain'])} (terrain_override w map/terrain.txt).")
        refs.append({"path": "map/terrain.txt", "lines": data["overrides"][number][1]})
    else:
        lines.append("Teren: brak jawnego terrain_override w map/terrain.txt (gra wylicza teren z map "
                     "terenu; tu nieznany).")
    state, history_path = data["histories"].get(number, ({}, None))
    if history_path:
        refs.append({"path": history_path, "lines": None})
        start = [f"właściciel {label(labels, row['owner_1444'])}" if row["owner_1444"]
                 else "brak właściciela (ziemia niezasiedlona)"]
        if row["controller_1444"] and row["controller_1444"] != row["owner_1444"]:
            start.append(f"kontroler {label(labels, row['controller_1444'])}")
        for key, title in (("culture", "kultura"), ("religion", "religia"), ("trade_goods", "towar")):
            if row[key]:
                start.append(f"{title} {label(labels, row[key])}")
        if row["development"] is not None:
            parts = [f"{title} {state.get(key, 0):g}" for key, title in
                     (("base_tax", "podatek"), ("base_production", "produkcja"), ("base_manpower", "siła robocza"))]
            start.append(f"rozwój {row['development']} ({', '.join(parts)})")
        lines.append(f"Stan na {START_LABEL} (historia prowincji): " + "; ".join(start) + ".")
    grouped = collections.defaultdict(list)
    for other, kind, (border, through, csv_row) in data["incident"].get(number, ()):
        text = f"{provinces[other]['name']} ({other})" if other in provinces else f"id {other}"
        if through:
            text += f" przez {provinces[through]['name']} ({through})" if through in provinces else f" przez id {through}"
        if kind == "canal":
            text += " – kanał istnieje dopiero po zbudowaniu wielkiego projektu"
            if csv_row and csv_row["comment"] in data["canals"]:
                path, line = data["canals"][csv_row["comment"]]
                text += f" {csv_row['comment']}"
                refs.append({"path": path, "lines": [line, line]})
        if csv_row:
            refs.append({"path": "map/adjacencies.csv", "lines": [csv_row["line"]] * 2})
        grouped[kind].append((provinces.get(other, {}).get("name", ""), text))
    for kind in EDGE_ORDER:
        if grouped.get(kind):
            lines.append(f"{EDGE_PL[kind]}: " + ", ".join(text for _, text in sorted(grouped[kind])) + ".")
    for a, b, csv_row in data["canals_through"].get(number, ()):
        canal = csv_row["comment"] or "kanał"
        lines.append(f"Przez prowincję przebiega kanał {canal} między strefami {provinces.get(a, {}).get('name', a)} ({a}) "
                     f"i {provinces.get(b, {}).get('name', b)} ({b}); działa dopiero po zbudowaniu wielkiego projektu.")
        refs.append({"path": "map/adjacencies.csv", "lines": [csv_row["line"]] * 2})
        if canal in data["canals"]:
            path, line = data["canals"][canal]
            refs.append({"path": path, "lines": [line, line]})
    if not any(grouped.get(kind) for kind in ("coast", "sea")) and row["kind"] == "land":
        lines.append("Prowincja śródlądowa (bez dostępu do morza).")
    lines.append("Źródło granic: map/provinces.bmp (piksele stykające się bokiem, mapa zawija się na osi x) "
                 "i map/adjacencies.csv.")
    text = "\n".join(lines)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS - 1].rsplit(",", 1)[0] + "…"
    aliases = list(dict.fromkeys(item for item in (
        str(number), f"PROV{number}", name, fold(name), data["definitions"][number]["name"]) if item))
    tags = list(TAGS)
    if grouped.get("strait"):
        tags += ["cieśnina", "strait"]
    if grouped.get("coast"):
        tags += ["wybrzeże", "przybrzeżna", "coastal"]
    return {
        "chunk_id": f"map:province:{number}", "document_id": f"map:province:{number}",
        "title": f"{name} (prowincja {number})", "symbol": f"PROV{number}", "scope": "province",
        "section": "", "family": "provinces", "text": text, "source_path": "map/provinces.bmp",
        "lines": None, "source_type": "derived_index", "game_version": version,
        "aliases": aliases, "tags": tags, "province_id": number, "refs": refs,
        "source_files": list(dict.fromkeys(["map/provinces.bmp"] + [ref["path"] for ref in refs])),
    }


def area_cards(data, version):
    provinces, labels, edges = data["provinces"], data["labels"], data["edges"]
    neighbours = collections.defaultdict(collections.Counter)
    for (a, b, kind) in edges:
        first, second = provinces.get(a, {}).get("area"), provinces.get(b, {}).get("area")
        if first and second and first != second:
            neighbours[first][(second, kind)] += 1
            neighbours[second][(first, kind)] += 1
    for name, (members, span) in data["areas"].items():
        members = [number for number in members if number in provinces]
        if not members:
            continue
        title = labels.get(name, ("",))[0].strip() or name
        region = next((key for key, (areas, _) in data["regions"].items() if name in areas), None)
        superregion = next((key for key, (items, _) in data["superregions"].items() if region in items), None)
        continents = sorted({provinces[number]["continent"] for number in members if provinces[number]["continent"]})
        kinds = collections.Counter(provinces[number]["kind"] for number in members)
        lines = [f"Obszar {title} ({name}) – liczba prowincji: {len(members)} "
                 f"({', '.join(f'{KIND_PL[k]}: {v}' for k, v in sorted(kinds.items()))}).",
                 f"Region: {label(labels, region)}; superregion: {label(labels, superregion)}; "
                 f"kontynent: {', '.join(label(labels, key) for key in continents) or 'brak'}."]
        lines.append("Prowincje: " + ", ".join(
            f"{provinces[number]['name']} ({number}"
            + (f", właściciel {provinces[number]['owner_1444']}" if provinces[number]["owner_1444"] else "") + ")"
            for number in members) + ".")
        by_kind = collections.defaultdict(list)
        for (other, kind), _ in neighbours[name].items():
            by_kind[kind].append(other)
        for kind in EDGE_ORDER:
            if by_kind.get(kind):
                items = sorted(f"{labels.get(key, ('',))[0].strip() or key} ({key})" for key in by_kind[kind])
                lines.append(f"Sąsiednie obszary – {EDGE_PL[kind].split(' (')[0].lower()}: " + ", ".join(items) + ".")
        lines.append(f"Stan właścicieli na {START_LABEL} z history/provinces; sąsiedztwo z map/provinces.bmp "
                     "i map/adjacencies.csv.")
        text = "\n".join(lines)
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS - 1].rsplit(",", 1)[0] + "…"
        yield {
            "chunk_id": f"map:area:{name}", "document_id": f"map:area:{name}",
            "title": f"Obszar {title}", "symbol": name, "scope": "area", "section": "",
            "family": "map_areas", "text": text, "source_path": "map/area.txt", "lines": span,
            "source_type": "derived_index", "game_version": version,
            "aliases": list(dict.fromkeys(item for item in (name, title, fold(title)) if item)),
            "tags": TAGS + ["obszaru", "prowincje", "area"], "area": name, "region": region,
            "province_ids": members,
            "source_files": ["map/area.txt", "map/region.txt", "map/provinces.bmp", "map/adjacencies.csv"],
        }


def contribute(db, game, version, emit, log):
    """Build `province`/`adjacency` and emit province and area cards. No-op without the game."""
    if game is None or not (Path(game) / "map/provinces.bmp").is_file():
        log["skipped"] = "brak katalogu gry lub map/provinces.bmp"
        return
    schema(db)
    data = build_tables(db, game, log)
    incident = collections.defaultdict(list)
    for (a, b, kind), value in data["edges"].items():
        incident[a].append((b, kind, value))
        incident[b].append((a, kind, value))
    data["incident"] = incident
    data["canals_through"] = collections.defaultdict(list)
    for (a, b, kind), (_, through, csv_row) in data["edges"].items():
        if kind == "canal" and through:
            data["canals_through"][through].append((a, b, csv_row))
    cards = 0
    for number, row in sorted(data["provinces"].items()):
        if row["kind"] == "land":
            emit(province_card(data, number, version))
            cards += 1
    areas = 0
    for record in area_cards(data, version):
        emit(record)
        areas += 1
    log["province_cards"] = cards
    log["area_cards"] = areas


# ---------------------------------------------------------------- helpers for the coordinator

def _connect(db):
    if isinstance(db, (str, Path)):
        return closing(sqlite3.connect(db))
    return closing(_Borrowed(db))


class _Borrowed:
    """Wrap a caller-owned connection so closing() leaves it open."""

    def __init__(self, db):
        self.db = db

    def execute(self, *args):
        return self.db.execute(*args)

    def close(self):
        pass


def neighbors(db, province_id, kinds=None):
    """Neighbours of a province: [{id, name, kind, province_kind, border, through}], by kind then name."""
    with _connect(db) as connection:
        rows = connection.execute("""
            SELECT adjacency.b, province.name, adjacency.kind, province.kind, adjacency.border, adjacency.through
            FROM adjacency LEFT JOIN province ON province.id = adjacency.b
            WHERE adjacency.a = ?""", (int(province_id),)).fetchall()
    found = [{"id": b, "name": name, "kind": kind, "province_kind": province_kind, "border": border,
              "through": through} for b, name, kind, province_kind, border, through in rows
             if kinds is None or kind in kinds]
    order = {kind: index for index, kind in enumerate(EDGE_ORDER)}
    return sorted(found, key=lambda item: (order.get(item["kind"], 99), item["name"] or "", item["id"]))


def shortest_path(db, a, b, kinds=("land", "strait")):
    """Fewest-steps province path from a to b using only the given edge kinds (BFS). [] if none."""
    a, b = int(a), int(b)
    if a == b:
        return [a]
    kinds = tuple(kinds)
    with _connect(db) as connection:
        rows = connection.execute(
            f"SELECT a, b FROM adjacency WHERE kind IN ({','.join('?' * len(kinds))})", kinds).fetchall()
    graph = collections.defaultdict(set)
    for first, second in rows:
        graph[first].add(second)
    previous = {a: None}
    queue = collections.deque([a])
    while queue:
        current = queue.popleft()
        for other in sorted(graph[current]):
            if other in previous:
                continue
            previous[other] = current
            if other == b:
                path = [b]
                while previous[path[-1]] is not None:
                    path.append(previous[path[-1]])
                return path[::-1]
            queue.append(other)
    return []


def resolve_province(db, name_or_id):
    """Province id from an id, 'PROV<id>' or a name (case and diacritics insensitive). None if unknown."""
    text = str(name_or_id).strip()
    match = re.fullmatch(r"(?i)(?:prov)?\s*(\d+)", text)
    with _connect(db) as connection:
        if match:
            row = connection.execute("SELECT id FROM province WHERE id = ?", (int(match[1]),)).fetchone()
            return row[0] if row else None
        rows = connection.execute("SELECT id, name, kind, definition_name FROM province").fetchall()
    wanted = fold(text)
    if not wanted:
        return None
    exact = [(kind != "land", rank, number) for number, name, kind, other in rows
             for rank, item in enumerate((name, other)) if item and fold(item) == wanted]
    if exact:
        return min(exact)[2]
    prefix = list(dict.fromkeys(number for number, name, kind, other in rows
                                for item in (name, other) if item and fold(item).startswith(wanted)))
    return prefix[0] if len(prefix) == 1 else None
