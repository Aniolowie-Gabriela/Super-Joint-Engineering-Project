"""Dictionary of Clausewitz script terms (triggers, effects, scope links, modifiers, scopes) for EU4.

Source: the MIT-licensed rule files of CWTools (https://github.com/cwtools/cwtools-eu4-config).
The `.cwt` files are read as plain text only. Each definition looks like:

    ## scope = country
    ## push_scope = province
    ###Human readable description.
    alias[trigger:treasury] = int

`modifiers.cwt` also holds a `modifiers = { name = category }` block and `scopes.cwt` lists the scopes.

Build time: `contribute(db, game, version, emit, log)` fills table `script_term` (one row per definition
variant) and emits one record per term name and kind (family `script_terms`).
Run time: `lookup_term(db, name, kind=None)` and `load_terms(db)` read the table.
"""

import collections
import json
import os
import re
import sqlite3
from contextlib import closing
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DEFAULT_DIR = REPO / "outputs" / "sources" / "cwtools-eu4-config"
REPO_URL = "https://github.com/cwtools/cwtools-eu4-config"
FAMILY = "script_terms"
SOURCE_TYPE = "cwtools_config"
LICENSE = "MIT"
MAX_TEXT = 3600
MAX_SYNTAX = 400
TERM_KINDS = ("trigger", "effect", "modifier")
# Scope links (iterators, scope changes) live in their own file and get their own kind.
SCOPE_LINK_FILES = {"scope_links.cwt"}
# Game folders scanned to count how often a key is written in the game scripts (history is skipped:
# 5000+ small files that would triple the time for little gain).
USAGE_ROOTS = ("common", "decisions", "events", "missions", "customizable_localization")

KIND_LABEL = {
    "trigger": "Warunek (trigger)",
    "effect": "Efekt (effect)",
    "modifier": "Modyfikator",
    "scope_link": "Zmiana zakresu (scope link)",
    "scope": "Zakres (scope)",
}
KIND_TAGS = {
    "trigger": ["warunek", "warunki", "trigger", "wyzwalacz"],
    "effect": ["efekt", "efekty", "effect", "skutek"],
    "modifier": ["modyfikator", "modyfikatory", "modifier", "bonus"],
    "scope_link": ["zakres", "zmiana zakresu", "scope", "iterator"],
    "scope": ["zakres", "scope"],
}
SCOPE_PL = {
    "country": "kraj", "province": "prowincja", "trade_node": "węzeł handlowy", "unit": "jednostka",
    "monarch": "monarcha", "heir": "następca tronu", "consort": "małżonek władcy",
    "mercenary_company": "kompania najemników", "rebel_faction": "frakcja rebeliantów", "religion": "religia",
    "culture": "kultura", "advisor": "doradca", "leader": "dowódca", "trade_company": "kompania handlowa",
    "any": "dowolny zakres", "all": "dowolny zakres",
}
VALUE_PL = {
    "int": "liczba całkowita", "float": "liczba", "bool": "yes/no", "yes": "stała wartość yes",
    "scalar": "dowolny identyfikator", "date_field": "data", "localisation": "klucz lokalizacji",
    "localisation_synced": "klucz lokalizacji", "filepath": "ścieżka pliku", "variable_field": "liczba lub zmienna",
    "value_field": "liczba lub zmienna", "scope_field": "zakres", "percentage_field": "procent",
}

TOKEN = re.compile(r'"[^"\n]*"|[{}]|<>|[<>]=?|=|[^\s{}=<>"]+')
OPTION = re.compile(r"^##(?!#)\s*([A-Za-z_]+)\s*(=|<>)\s*(.*?)\s*$")
DESCRIPTION = re.compile(r"^###\s?(.*?)\s*$")
GAME_KEY = re.compile(r"(?<![\w.$@:\[])([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|<|>)")
LANGUAGE_LINE = re.compile(r'^\s*([^\s:#]+):\d*\s+"(.*)"(?:\s*#.*)?\s*$')
COMMENT = re.compile(r"#[^\n]*")
FORMATTING = re.compile(r"§[A-Za-z!]|£\w+£?")

SCHEMA = """
CREATE TABLE IF NOT EXISTS script_term (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE,
    kind TEXT NOT NULL,            -- trigger | effect | modifier | scope_link | scope
    context TEXT,                  -- for scope links: trigger | effect
    scopes TEXT,                   -- JSON list of scopes the term works in
    push_scope TEXT,               -- scope the term switches to (scope links)
    description TEXT,
    value_syntax TEXT,             -- right-hand side as written in the .cwt rule
    options TEXT,                  -- JSON of other ## options (cardinality, severity, replace_scope ...)
    display_name TEXT,             -- English game name (modifiers, from localisation)
    display_key TEXT,
    game_key_count INTEGER,        -- approximate number of times the key is written in game scripts
    source_file TEXT,
    source_line INTEGER,
    source_end INTEGER,
    commit_hash TEXT
);
CREATE INDEX IF NOT EXISTS script_term_name ON script_term(name);
CREATE INDEX IF NOT EXISTS script_term_kind ON script_term(kind, name);
"""
COLUMNS = ("name", "kind", "context", "scopes", "push_scope", "description", "value_syntax", "options",
           "display_name", "display_key", "game_key_count", "source_file", "source_line", "source_end",
           "commit_hash")


# --- .cwt parsing -----------------------------------------------------------------------------------

def strip_comment(line):
    """Drop a `#` comment that is not inside quotes."""
    quoted = False
    for index, char in enumerate(line):
        if char == '"':
            quoted = not quoted
        elif char == "#" and not quoted:
            return line[:index]
    return line


def brace_delta(line):
    code = re.sub(r'"[^"\n]*"', "", strip_comment(line))
    return code.count("{") - code.count("}")


def parse_options(lines):
    options = {}
    for text in lines:
        match = OPTION.match(text.strip())
        if match:
            key, value = match[1], match[3]
            if match[2] == "<>":
                key += "_not"
            options[key] = value
    return options


def scope_list(value):
    """`country` or `{ country province }` -> ['country', 'province']."""
    if not value:
        return []
    return [word.lower() for word in re.findall(r'[^\s{}"]+', value)]


def compact(lines):
    """Rule body as one line without comments, for the value_syntax column."""
    parts = [strip_comment(line).strip() for line in lines]
    text = re.sub(r"\s+", " ", " ".join(part for part in parts if part)).strip()
    return text if len(text) <= MAX_SYNTAX else text[:MAX_SYNTAX - 1].rstrip() + "…"


def split_alias(line):
    """`alias[trigger:enum[x]] = value` -> ('trigger', 'enum[x]', 'value') or None."""
    if not line.startswith("alias["):
        return None
    kind_end = line.find(":", 6)
    if kind_end < 0:
        return None
    kind, depth = line[6:kind_end], 1
    for index in range(kind_end + 1, len(line)):
        if line[index] == "[":
            depth += 1
        elif line[index] == "]":
            depth -= 1
            if depth == 0:
                rest = line[index + 1:].lstrip()
                if not rest.startswith("="):
                    return None
                return kind, line[kind_end + 1:index], rest[1:].strip()
    return None


def top_level(text):
    """Yield top-level definitions with the `##` options and `###` description lines right above them."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    pending, pending_start = [], None
    index = 0
    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        number = index + 1
        if not stripped:
            pending, pending_start = [], None
            index += 1
            continue
        if stripped.startswith("#"):
            if stripped.startswith("##"):
                if pending_start is None:
                    pending_start = number
                pending.append(stripped)
            index += 1
            continue
        depth = brace_delta(raw)
        body = [raw]
        end = index
        while depth > 0 and end + 1 < len(lines):
            end += 1
            body.append(lines[end])
            depth += brace_delta(lines[end])
        descriptions = [DESCRIPTION.match(line)[1] for line in pending if DESCRIPTION.match(line)]
        yield {
            "head": strip_comment(raw).strip(),
            "body": body,
            "line": number,
            "start": pending_start or number,
            "end": end + 1,
            "options": parse_options([line for line in pending if not line.startswith("###")]),
            "description": " ".join(part for part in descriptions if part).strip(),
        }
        pending, pending_start = [], None
        index = end + 1


def tokens(lines, first_line):
    for offset, line in enumerate(lines):
        for match in TOKEN.finditer(strip_comment(line)):
            yield match[0], first_line + offset


def parse_block(stream):
    """Tiny parser for `key = value` / `key = { ... }` / bare words. Returns [(key, value, line)]."""
    items = []
    for token, line in stream:
        if token == "}":
            break
        if token == "{":
            items.append((None, parse_block(stream), line))
            continue
        if token in ("=", "<>", "<", ">", "<=", ">="):
            following = next(stream, (None, line))[0]
            value = parse_block(stream) if following == "{" else (following or "").strip('"')
            if items and items[-1][0] is not None and items[-1][1] is None:
                key, _, key_line = items.pop()
                items.append((key, value, key_line))
            continue
        items.append((token.strip('"'), None, line))
    return items


def block_items(item):
    """Content of `name = { ... }` of a top-level definition as [(key, value, line)]."""
    stream = list(tokens(item["body"], item["line"]))
    for position, (token, _) in enumerate(stream):
        if token == "{":
            return parse_block(iter(stream[position + 1:]))
    return []


def parse_cwt(relative, text):
    """Return definition rows (dicts) found in one .cwt file."""
    rows = []
    name_of_file = relative.rsplit("/", 1)[-1]
    for item in top_level(text):
        alias = split_alias(item["head"])
        if alias:
            kind, name, value = alias
            if kind not in TERM_KINDS:
                continue
            options = dict(item["options"])
            scopes = scope_list(options.pop("scope", ""))
            push = options.pop("push_scope", "") or None
            if name_of_file in SCOPE_LINK_FILES:
                row_kind, context = "scope_link", kind
            else:
                row_kind, context = kind, None
            syntax = compact([value] + item["body"][1:])
            rows.append({
                "name": name, "kind": row_kind, "context": context, "scopes": scopes,
                "push_scope": push.lower() if push else None, "description": item["description"],
                "value_syntax": syntax, "options": options, "source_file": relative,
                "source_line": item["start"], "source_end": item["end"],
            })
        elif name_of_file == "modifiers.cwt" and re.match(r"^modifiers\s*=\s*\{", item["head"]):
            for key, value, line in block_items(item):
                if key and isinstance(value, str):
                    rows.append({
                        "name": key, "kind": "modifier", "context": None, "scopes": scope_list(value),
                        "push_scope": None, "description": "", "value_syntax": "", "options": {"category": value},
                        "source_file": relative, "source_line": line, "source_end": line,
                    })
        elif name_of_file == "scopes.cwt" and re.match(r"^scopes\s*=\s*\{", item["head"]):
            for key, value, line in block_items(item):
                if not key or not isinstance(value, list):
                    continue
                fields = {sub: [word for word, _, _ in val] for sub, val, _ in value if isinstance(val, list)}
                aliases = [word.lower() for word in fields.get("aliases", [])]
                rows.append({
                    "name": key, "kind": "scope", "context": None, "scopes": aliases,
                    "push_scope": None, "description": "", "value_syntax": "",
                    "options": {"is_subscope_of": fields["is_subscope_of"]} if "is_subscope_of" in fields else {},
                    "source_file": relative, "source_line": line,
                    "source_end": max([line] + [ln for _, _, ln in value]),
                })
    return rows


def config_files(root):
    for path in sorted(root.rglob("*.cwt")):
        if ".git" in path.relative_to(root).parts:
            continue
        yield path, path.relative_to(root).as_posix()


def commit_of(root):
    """Commit hash of a cloned config repo, read from .git files without running git."""
    override = os.environ.get("EU4_CWTOOLS_COMMIT")
    if override:
        return override.strip()
    git = root / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not head.startswith("ref:"):
        return head if re.fullmatch(r"[0-9a-f]{40}", head) else None
    ref = head[4:].strip()
    loose = git / ref
    if loose.is_file():
        return loose.read_text(encoding="utf-8").strip() or None
    packed = git / "packed-refs"
    if packed.is_file():
        for line in packed.read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1] in (ref, ref.replace("heads/", "remotes/origin/")):
                return parts[0]
    return None


def is_generic(name):
    """Placeholder names like `<building>` or `enum[country_tags]` stand for many keys."""
    return bool(re.search(r"[<>\[\]$]", name)) or name == "scope_field"


# --- game cross-checks ------------------------------------------------------------------------------

def read_game_text(path):
    """Same decoding rules as build_index.decode, without hashing the file."""
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def modifier_labels(game, names):
    """English display names for modifier keys: MODIFIER_<KEY>, <KEY>, then <key> (case-insensitive)."""
    wanted = {}
    for name in names:
        for key in (f"MODIFIER_{name}".upper(), name.upper()):
            wanted.setdefault(key, None)
    found = {}
    folder = game / "localisation"
    files = sorted(folder.rglob("*_l_english.yml"), key=lambda p: ("replace" in p.relative_to(folder).parts, p))
    for path in files:
        relative = path.relative_to(game).as_posix()
        for line, text in enumerate(read_game_text(path).splitlines(), start=1):
            match = LANGUAGE_LINE.match(text)
            if match and match[1].upper() in wanted:
                label = FORMATTING.sub("", match[2].replace(r"\n", " ")).strip()
                if label:
                    found[match[1].upper()] = (label, match[1], relative, line)
    result = {}
    for name in names:
        for key in (f"MODIFIER_{name}".upper(), name.upper()):
            if key in found:
                result[name.lower()] = found[key]
                break
    return result


def game_key_counts(game):
    """Approximate count of `key =`/`key <`/`key >` occurrences in game script files."""
    raw = collections.Counter()
    for root in USAGE_ROOTS:
        folder = game / root
        if not folder.is_dir():
            continue
        for path in folder.rglob("*.txt"):
            raw.update(GAME_KEY.findall(COMMENT.sub("", read_game_text(path))))
    counts = collections.Counter()
    for key, count in raw.items():
        counts[key.lower()] += count
    return counts


# --- record text --------------------------------------------------------------------------------------

def scope_label(scope):
    polish = SCOPE_PL.get(scope)
    return f"{scope} ({polish})" if polish and polish != scope else scope


def value_gloss(syntax):
    """Short Polish hint for a value syntax such as `int`, `scope[country]` or `<culture>`."""
    if not syntax:
        return ""
    if syntax.startswith("{"):
        return "blok z parametrami"
    match = re.fullmatch(r"(int|float)\[(-?[\w.]+)\.\.(-?[\w.]+)\]", syntax)
    if match:
        low, high = match[2], match[3].replace("inf", "∞")
        return f"{VALUE_PL[match[1]]} od {low} do {high}"
    if syntax in VALUE_PL:
        return VALUE_PL[syntax]
    match = re.fullmatch(r"scope\[(\w+)\]", syntax)
    if match:
        inner = match[1].lower()
        if inner == "any":
            return "dowolny zakres (np. ROOT, FROM, PREV)"
        return f"{SCOPE_PL.get(inner, inner)} jako zakres (tag/id albo ROOT, FROM, PREV)"
    if syntax == "enum[country_tags]":
        return "tag kraju"
    match = re.fullmatch(r"enum\[(\w+)\]", syntax)
    if match:
        return f"jedna z wartości listy {match[1]}"
    match = re.fullmatch(r"<([\w.]+)>", syntax)
    if match:
        return f"identyfikator typu {match[1]} z plików gry"
    match = re.fullmatch(r"value(?:_set)?\[(\w+)\]", syntax)
    if match:
        return f"nazwa ({match[1]})"
    return ""


def group_terms(rows):
    """Merge definition rows into one entry per (name, kind), keeping the first-seen order."""
    groups = collections.OrderedDict()
    for row in rows:
        key = (row["name"].lower(), row["kind"])
        entry = groups.get(key)
        if entry is None:
            entry = groups[key] = {
                "name": row["name"], "kind": row["kind"], "contexts": [], "scopes": [], "push_scopes": [],
                "descriptions": [], "value_syntax": [], "options": {}, "rows": [],
                "display_name": row.get("display_name"), "display_key": row.get("display_key"),
                "label_ref": row.get("label_ref"), "game_key_count": row.get("game_key_count"),
            }
        entry["rows"].append(row)
        for field, value in (("contexts", row.get("context")), ("push_scopes", row.get("push_scope")),
                             ("descriptions", row.get("description")), ("value_syntax", row.get("value_syntax"))):
            if value and value not in entry[field]:
                entry[field].append(value)
        for scope in row.get("scopes") or []:
            if scope not in entry["scopes"]:
                entry["scopes"].append(scope)
        for option, value in (row.get("options") or {}).items():
            entry["options"].setdefault(option, value)
    return list(groups.values())


def span(entry):
    """Source file and line span to cite for a merged term."""
    first = entry["rows"][0]
    same = [row for row in entry["rows"] if row["source_file"] == first["source_file"]]
    start = min(row["source_line"] for row in same)
    end = max(row["source_end"] for row in same)
    if end - start > 150:
        start, end = first["source_line"], first["source_end"]
    return first["source_file"], start, end


def blob_url(commit, path, start=None, end=None):
    url = f"{REPO_URL}/blob/{commit or 'master'}/{path}"
    if start:
        url += f"#L{start}" + (f"-L{end}" if end and end != start else "")
    return url


def term_title(entry):
    name = entry["name"]
    if entry["kind"] == "modifier":
        shown = f"Modyfikator: {name}"
        return f"{shown} ({entry['display_name']})" if entry.get("display_name") else shown
    if entry["kind"] == "scope":
        return f"Zakres (scope): {name}"
    return f"{KIND_LABEL[entry['kind']]}: {name}"


def term_text(entry, path, start, end, commit, version, scope_stats=None):
    kind, name = entry["kind"], entry["name"]
    lines = []
    if kind == "scope":
        aliases = ", ".join(f"`{alias}`" for alias in entry["scopes"]) or "brak"
        polish = [SCOPE_PL[a] for a in entry["scopes"] if a in SCOPE_PL]
        lines.append(f"Zakres (scope) `{name}` w skryptach EU4" + (f" ({polish[0]})." if polish else "."))
        lines.append(f"Nazwy zakresu w regułach: {aliases}.")
        parent = entry["options"].get("is_subscope_of")
        if parent:
            lines.append("Jest podzakresem: " + ", ".join(scope_label(p) for p in parent) + ".")
        if scope_stats:
            lines.append(scope_stats)
    else:
        head = f"{KIND_LABEL[kind]} `{name}`"
        if kind == "modifier" and entry.get("display_name"):
            head += f" (w grze: „{entry['display_name']}”, klucz lokalizacji {entry['display_key']})"
        if kind == "scope_link" and entry["contexts"]:
            used = {"trigger": "warunkach (trigger)", "effect": "efektach (effect)"}
            head += ", używana w " + " i ".join(used.get(c, c) for c in entry["contexts"])
        lines.append(head + ".")
        if is_generic(name):
            lines.append("To wzorzec, a nie dosłowny klucz: w skrypcie w jego miejscu stoi konkretna nazwa "
                         "(np. tag kraju, id prowincji albo nazwa obiektu danego typu).")
        if entry["scopes"]:
            label = "Kategoria (zakres)" if kind == "modifier" else "Zakresy, w których działa"
            lines.append(f"{label}: " + ", ".join(scope_label(s) for s in entry["scopes"]) + ".")
        if entry["push_scopes"]:
            lines.append("Przełącza zakres na: " + ", ".join(scope_label(s) for s in entry["push_scopes"]) + ".")
        replace = entry["options"].get("replace_scope")
        if replace:
            lines.append(f"Zakresy ROOT/THIS wewnątrz: {replace}.")
        if entry["value_syntax"]:
            forms = []
            for syntax in entry["value_syntax"][:8]:
                gloss = value_gloss(syntax)
                forms.append(f"`{syntax}`" + (f" ({gloss})" if gloss else ""))
            more = len(entry["value_syntax"]) - 8
            lines.append("Wartość: " + " | ".join(forms) + (f" | … i {more} innych form" if more > 0 else "") + ".")
        if entry["descriptions"]:
            lines.append("Opis (CWTools, ang.): " + " / ".join(entry["descriptions"]))
        else:
            lines.append("Brak opisu w regułach CWTools.")
        count = entry.get("game_key_count")
        if count is not None and not is_generic(name):
            if count:
                lines.append(f"W skryptach gry {version} klucz `{name}` występuje ok. {count} razy "
                             "(liczone jako `klucz =`, także w innych znaczeniach).")
            else:
                lines.append(f"Klucz `{name}` nie występuje w skryptach gry {version} (przeszukano: "
                             + ", ".join(USAGE_ROOTS) + ").")
    where = f"{path} w. {start}" + (f"–{end}" if end != start else "")
    lines.append(f"Źródło: cwtools-eu4-config ({LICENSE}), {where}, commit {(commit or 'nieznany')[:10]}. "
                 "Reguły walidatora modów, nie opis liczbowych skutków.")
    text = "\n".join(lines)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def term_record(entry, commit, version, scope_stats=None):
    path, start, end = span(entry)
    kind, name = entry["kind"], entry["name"]
    key = f"cwtools:{kind}:{name}"
    aliases = [name]
    if entry.get("display_name"):
        aliases.append(entry["display_name"])
    if kind == "scope":
        aliases += entry["scopes"] + [SCOPE_PL[a] for a in entry["scopes"] if a in SCOPE_PL]
    tags = list(KIND_TAGS[kind]) + [SCOPE_PL[s] for s in entry["scopes"] + entry["push_scopes"] if s in SCOPE_PL]
    record = {
        "chunk_id": key, "document_id": key, "title": term_title(entry), "symbol": name,
        "scope": kind, "section": "", "family": FAMILY,
        "text": term_text(entry, path, start, end, commit, version, scope_stats),
        "source_path": path, "source_url": blob_url(commit, path, start, end),
        "lines": [start, end], "source_type": SOURCE_TYPE, "game_version": version,
        "license": LICENSE, "license_url": blob_url(commit, "LICENSE"),
        "aliases": list(dict.fromkeys(a for a in aliases if a)), "tags": list(dict.fromkeys(tags)),
        "term_kind": kind, "term_scopes": entry["scopes"], "push_scope": entry["push_scopes"],
        "value_syntax": entry["value_syntax"], "cwtools_commit": commit,
    }
    if entry["contexts"]:
        record["term_context"] = entry["contexts"]
    if entry.get("label_ref"):
        record["label_ref"] = entry["label_ref"]
    if entry.get("game_key_count") is not None:
        record["game_key_count"] = entry["game_key_count"]
    return record


# --- build --------------------------------------------------------------------------------------------

def config_dir():
    return Path(os.environ.get("EU4_CWTOOLS_DIR") or DEFAULT_DIR)


def collect(root):
    rows, files = [], 0
    for path, relative in config_files(root):
        files += 1
        rows += parse_cwt(relative, path.read_text(encoding="utf-8-sig", errors="replace"))
    return rows, files


def scope_statistics(rows):
    """For each scope alias: how many distinct triggers and effects accept it."""
    stats = collections.defaultdict(lambda: {"trigger": set(), "effect": set()})
    for row in rows:
        if row["kind"] in ("trigger", "effect"):
            for scope in row["scopes"]:
                stats[scope][row["kind"]].add(row["name"].lower())
    return stats


def store_rows(db, rows, commit):
    db.executescript(SCHEMA)
    db.execute("DELETE FROM script_term")
    db.executemany(
        f"INSERT INTO script_term({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
        ((row["name"], row["kind"], row.get("context"), json.dumps(row["scopes"]), row.get("push_scope"),
          row.get("description") or None, row.get("value_syntax") or None,
          json.dumps(row.get("options") or {}, ensure_ascii=False), row.get("display_name"),
          row.get("display_key"), row.get("game_key_count"), row["source_file"], row["source_line"],
          row["source_end"], commit) for row in rows))


def contribute(db, game, version, emit, log):
    """Parse the CWTools rule files and add the script term dictionary to the index."""
    if game is None:
        log["skipped"] = "brak katalogu gry"
        return
    root = config_dir()
    if not (root / "triggers.cwt").is_file():
        log["skipped"] = f"brak reguł CWTools w {root}"
        return
    commit = commit_of(root)
    rows, files = collect(root)
    log["config_dir"] = str(root)
    log["commit"] = commit
    log["cwt_files"] = files

    modifier_names = sorted({row["name"] for row in rows if row["kind"] == "modifier" and not is_generic(row["name"])})
    labels = modifier_labels(Path(game), modifier_names) if (Path(game) / "localisation").is_dir() else {}
    counts = game_key_counts(Path(game))
    for row in rows:
        lowered = row["name"].lower()
        if row["kind"] == "modifier" and lowered in labels:
            label, key, path, line = labels[lowered]
            row["display_name"], row["display_key"], row["label_ref"] = label, key, [path, line]
        if row["kind"] != "scope" and not is_generic(row["name"]):
            row["game_key_count"] = counts.get(lowered, 0)
    store_rows(db, rows, commit)

    stats = scope_statistics(rows)
    entries = group_terms(rows)
    per_kind = collections.Counter()
    unused = collections.Counter()
    for entry in entries:
        if is_generic(entry["name"]) and not entry["descriptions"] and not entry["scopes"]:
            continue  # internal CWTools helpers such as scope_field carry no meaning for players
        summary = None
        if entry["kind"] == "scope":
            numbers = [(len(stats[a]["trigger"]), len(stats[a]["effect"])) for a in entry["scopes"] if a in stats]
            if numbers:
                triggers, effects = max(numbers)
                summary = f"Według reguł CWTools w tym zakresie działa {triggers} warunków i {effects} efektów."
        emit(term_record(entry, commit, version, summary))
        per_kind[entry["kind"]] += 1
        if entry.get("game_key_count") == 0 and not is_generic(entry["name"]):
            unused[entry["kind"]] += 1
    log["definitions"] = dict(collections.Counter(row["kind"] for row in rows))
    log["definitions_by_file"] = dict(collections.Counter(
        f"{row['source_file']}:{row.get('context') or row['kind']}" for row in rows
        if row["source_file"] in ("triggers.cwt", "effects.cwt", "scope_links.cwt", "modifiers.cwt")))
    log["terms"] = dict(per_kind)
    log["modifiers_with_display_name"] = sum(1 for e in entries if e["kind"] == "modifier" and e.get("display_name"))
    log["terms_not_in_game_scripts"] = dict(unused)


# --- run-time helpers ---------------------------------------------------------------------------------

def _rows(db, sql, params):
    if isinstance(db, (str, Path)):
        path = Path(db)
        if not path.is_file():
            return []
        with closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as connection:
            return _rows(connection, sql, params)
    try:
        cursor = db.execute(sql, params)
    except sqlite3.OperationalError:
        return []  # index built without this extension
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def _merge(rows):
    entries = []
    for row in rows:
        row = dict(row)
        row["scopes"] = json.loads(row["scopes"] or "[]")
        row["options"] = json.loads(row["options"] or "{}")
        entries.append(row)
    result = []
    for entry in group_terms(entries):
        first = entry["rows"][0]
        path, start, end = span(entry)
        commit = first.get("commit_hash")
        result.append({
            "name": entry["name"], "kind": entry["kind"], "context": entry["contexts"],
            "scopes": entry["scopes"], "push_scope": entry["push_scopes"],
            "description": " / ".join(entry["descriptions"]), "value_syntax": entry["value_syntax"],
            "options": entry["options"], "display_name": entry["display_name"],
            "game_key_count": entry["game_key_count"], "source_file": path, "source_line": start,
            "source_url": blob_url(commit, path, start, end), "commit": commit, "variants": len(entry["rows"]),
        })
    return result


SELECT = "SELECT * FROM script_term"


def lookup_term(db, name, kind=None):
    """Return merged entries (one per kind) for a script key, e.g. lookup_term(db, 'treasury').

    `db` is an open sqlite3 connection or a path to knowledge.sqlite3. Each entry has name, kind,
    context, scopes, push_scope, description, value_syntax (list of accepted forms), display_name,
    game_key_count, source_file, source_line, source_url, commit. Returns [] when nothing matches.
    """
    name = (name or "").strip()
    if not name:
        return []
    if kind:
        rows = _rows(db, f"{SELECT} WHERE name = ? AND kind = ? ORDER BY id", (name, kind))
    else:
        rows = _rows(db, f"{SELECT} WHERE name = ? ORDER BY id", (name,))
    return _merge(rows)


def load_terms(db):
    """All terms as {lower-case name: [entries as in lookup_term]}. Cached per file path and mtime."""
    if isinstance(db, (str, Path)):
        path = Path(db)
        if not path.is_file():
            return {}
        return _load_cached(str(path.resolve()), path.stat().st_mtime_ns)
    return _load(db)


def _load(db):
    terms = collections.defaultdict(list)
    for entry in _merge(_rows(db, f"{SELECT} ORDER BY id", ())):
        terms[entry["name"].lower()].append(entry)
    return dict(terms)


@lru_cache(maxsize=4)
def _load_cached(path, _mtime):
    return _load(path)
