"""Typed reference graph between index records, for multi-hop retrieval.

Post-build extension: `post_build(db, version, log)` reads `record` and fills

    edge(src, dst, kind, via, src_doc)

* `src` is the record (chunk) id where the reference is written, so a path can cite the exact lines.
  References read from `parent_conditions` (mission series potential, split-block triggers) are
  attributed to the first chunk of the document, because those conditions are shared by all chunks.
* `dst` is always the first chunk id (lowest record.id) of the target document.
* `src_doc` is the first chunk id of the source document. Traversal works on documents: a node is the
  first chunk of a document, its out-edges are `src_doc = node` and its in-edges are `dst = node`.
* `via` explains the edge: the script command (`add_country_modifier`, `required_missions`, ...), the
  flag or variable name for `flag`/`clears_flag`/`variable`, the matched token for `mentions`.

Flags and variables are not nodes. A setter chunk gets an edge `flag` to each checker document
(via = flag name, fan-out capped), a clearer gets `clears_flag`. `search.trace_flag` stays the exact,
line-level listing; this graph only links documents.

Retrieval helpers: `expand` (personalized PageRank around seed records) and `why_path` (cheapest typed
path between two symbols). `explain` turns a path into short Polish lines for the prompt.
"""

import collections
import heapq
import json
import re
import time

from build_index import blocks

GAME_TYPES = {"game_script", "game_history"}
# Families whose symbols are not definitions other records refer to by name.
NOT_DEFINITIONS = {
    "history", "map", "province_names", "game_tooltips", "customizable_localization", "countries",
    "bookmarks", "defines", "patchnotes",
}
NOTE_FAMILIES = {"wiki", "checked_rules", "strategy_notes"}
HUB_DOCUMENTS = 300       # a `mentions` token referenced by more documents is a hub and is skipped
MENTION_TARGETS = 4       # one token links to at most this many documents
FLAG_SETTERS = 25         # setters (and clearers) kept per flag/variable
FLAG_CHECKERS = 100       # checker documents kept per flag/variable (mission series share potentials)
NOTE_TARGETS = 40         # wiki_about edges per note chunk
TITLE_NOTE_LIMIT = 15     # a localized title found in more wiki chunks is too generic
TITLE_DOCUMENTS = 2       # a localized title naming more definitions is ambiguous

KIND_WEIGHT = {
    "fires_event": 1.0, "requires_mission": 1.0, "flag": 1.0, "grants": 0.9, "checks_mission": 0.9,
    "applies_modifier": 0.8, "variable": 0.7, "checks_modifier": 0.7, "uses_scripted": 0.7,
    "checks_reform": 0.6, "checks_idea_group": 0.6, "checks_estate_privilege": 0.6, "checks_policy": 0.6,
    "wiki_about": 0.6, "history_of": 0.5, "clears_flag": 0.4, "checks_tag": 0.4, "checks_government": 0.3,
    "checks_religion": 0.3, "checks_culture": 0.3, "mentions": 0.25,
}
KIND_PL = {
    "fires_event": "wywołuje wydarzenie", "requires_mission": "wymaga misji", "flag": "ustawia flagę sprawdzaną przez",
    "clears_flag": "usuwa flagę sprawdzaną przez", "variable": "zmienia zmienną sprawdzaną przez",
    "grants": "nadaje", "checks_mission": "sprawdza misję", "applies_modifier": "nakłada modyfikator",
    "checks_modifier": "sprawdza modyfikator", "uses_scripted": "używa skryptu",
    "checks_reform": "sprawdza reformę", "checks_idea_group": "sprawdza grupę idei",
    "checks_estate_privilege": "sprawdza przywilej", "checks_policy": "sprawdza politykę",
    "checks_government": "sprawdza ustrój", "checks_religion": "sprawdza religię",
    "checks_culture": "sprawdza kulturę", "checks_tag": "sprawdza kraj", "history_of": "historia kraju",
    "wiki_about": "opisuje", "mentions": "wspomina",
}

MODIFIERS = ("event_modifiers", "static_modifiers", "triggered_modifiers", "province_triggered_modifiers")
SCRIPTED = ("scripted_triggers", "scripted_effects", "scripted_functions")
SIMPLE_KEYS = {
    "has_reform": ("checks_reform", ("government_reforms",)),
    "have_had_reform": ("checks_reform", ("government_reforms",)),
    "add_government_reform": ("grants", ("government_reforms",)),
    "has_idea_group": ("checks_idea_group", ("ideas",)),
    "full_idea_group": ("checks_idea_group", ("ideas",)),
    "has_idea": ("checks_idea_group", ("idea",)),  # resolved through the idea -> group map
    "government": ("checks_government", ("governments",)),
    "change_government": ("grants", ("governments",)),
    "has_estate_privilege": ("checks_estate_privilege", ("estate_privileges",)),
    "set_estate_privilege": ("grants", ("estate_privileges",)),
    "has_active_policy": ("checks_policy", ("policies",)),
    "religion": ("checks_religion", ("religions",)),
    "dominant_religion": ("checks_religion", ("religions",)),
    "secondary_religion": ("checks_religion", ("religions",)),
    "ruler_religion": ("checks_religion", ("religions",)),
    "change_religion": ("grants", ("religions",)),
    "culture": ("checks_culture", ("cultures",)),
    "primary_culture": ("checks_culture", ("cultures",)),
    "accepted_culture": ("checks_culture", ("cultures",)),
    "ruler_culture": ("checks_culture", ("cultures",)),
    "change_primary_culture": ("grants", ("cultures",)),
    "add_accepted_culture": ("grants", ("cultures",)),
    "change_culture": ("grants", ("cultures",)),
    "tag": ("checks_tag", ("country_tags",)),
    "was_tag": ("checks_tag", ("country_tags",)),
    "exists": ("checks_tag", ("country_tags",)),
    "change_tag": ("grants", ("country_tags",)),
    "mission_completed": ("checks_mission", ("missions",)),
    "has_mission": ("checks_mission", ("missions",)),
    "has_country_modifier": ("checks_modifier", MODIFIERS),
    "has_province_modifier": ("checks_modifier", MODIFIERS),
    "has_ruler_modifier": ("checks_modifier", MODIFIERS),
    "add_province_triggered_modifier": ("applies_modifier", MODIFIERS),
    "add_triggered_modifier": ("applies_modifier", MODIFIERS),
}
FLAG_SCOPES = ("country", "province", "global", "ruler", "heir", "consort")
FLAG_KEYS = {f"{operation}_{scope}_flag": ({"set": "set", "clr": "clear"}.get(operation, "check"), scope + "_flag")
             for operation in ("set", "has", "clr", "had") for scope in FLAG_SCOPES}
VARIABLE_KEYS = {key: "set" for key in ("set_variable", "change_variable", "add_variable", "subtract_variable",
                                       "multiply_variable", "divide_variable", "export_to_variable")}
VARIABLE_KEYS.update(check_variable="check", is_variable_equal="check")
OPINION_KEYS = {"has_opinion_modifier", "add_opinion", "reverse_add_opinion", "add_mutual_opinion_modifier_effect"}
EVENT_KEYS = {"country_event", "province_event"}
LIST_KEYS = {"required_missions", "events", "random_events"}
# One pass finds every `key = value` and `key = {`; values carrying @, [ or $ are dynamic and skipped.
ASSIGN = re.compile(r'(?<![\w.:@$])([A-Za-z_]\w*)[ \t\r\n]*=[ \t\r\n]*'
                    r'(?:"?([A-Za-z0-9_.\-]+)"?(?![\w@\[$.\-])|(\{))')
INNER = {key: re.compile(rf'\b{key}\s*=\s*"?([A-Za-z0-9_.\-]+)"?(?![\w@\[$.\-])')
         for key in ("flag", "which", "name", "modifier", "id")}
LIST_ITEM = re.compile(r"[A-Za-z0-9_.\-]+")
MENTION = re.compile(r"(?<![\w.@$])[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]*(?![\w.])")
KEY_TOKEN = re.compile(r"(?<![\w.@$])([A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]*)[ \t]*[<>=]")
# Static modifier names equal trigger and modifier keys (`army_tradition = 50`); only values count for them.
KEY_COLLISIONS = {"static_modifiers"}
IDENTIFIER = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:[_.][A-Za-z0-9]+)+\b")
COMMENT = re.compile(r"#[^\n]*")
WORD = re.compile(r"[A-Za-z][A-Za-z'\-]*")
IDEA_SECTIONS = {"start", "bonus", "trigger", "free", "ai_will_do", "category", "important"}
TITLE_FAMILIES = {
    "government_reforms", "ideas", "policies", "estate_privileges", "estates", "buildings", "institutions",
    "tradegoods", "ages", "great_projects", "religions", "subject_types", "cb_types", "trade_companies",
    "advisortypes", "decrees", "state_edicts", "holy_orders", "church_aspects", "naval_doctrines", "factions",
    "disasters", "imperial_reforms", "government_mechanics", "parliament_issues", "centers_of_trade",
    "static_modifiers", "diplomatic_actions", "new_diplomatic_actions", "peace_treaties", "units",
    "governments", "government_ranks", "professionalism", "golden_bulls", "defender_of_faith", "hegemons",
    "federation_advancements", "tradecompany_investments", "trading_policies", "colonial_regions",
    "powerprojection", "flagship_modifications", "rebel_types", "personal_deities", "fetishist_cults",
}


def schema(db):
    db.executescript("""
        DROP TABLE IF EXISTS edge;
        CREATE TABLE edge (
            src INTEGER NOT NULL, dst INTEGER NOT NULL, kind TEXT NOT NULL, via TEXT NOT NULL,
            src_doc INTEGER NOT NULL,
            PRIMARY KEY (src, dst, kind, via)
        ) WITHOUT ROWID;
    """)


def indexes(db):
    db.executescript("""
        CREATE INDEX IF NOT EXISTS edge_src ON edge(src);
        CREATE INDEX IF NOT EXISTS edge_dst ON edge(dst, kind);
        CREATE INDEX IF NOT EXISTS edge_src_doc ON edge(src_doc, kind);
    """)


class Graph:
    """Edges collected in memory before one batched insert."""

    def __init__(self):
        self.edges = {}  # (src, dst, kind, via) -> src_doc
        self.pairs = set()  # (src_doc, dst) of typed edges, to suppress duplicate `mentions`

    def add(self, src, src_doc, dst, kind, via):
        if dst == src_doc:
            return
        self.edges.setdefault((src, dst, kind, via), src_doc)
        if kind != "mentions":
            self.pairs.add((src_doc, dst))


def load(db):
    """Read records once: id, document first chunk, family, symbol and parsed JSON."""
    rows = []
    first = {}
    for record_id, document, family, symbol, payload in db.execute(
            "SELECT id, document_id, family, symbol, json FROM record ORDER BY id"):
        data = json.loads(payload)
        doc = first.setdefault(document, record_id)
        rows.append((record_id, doc, family, symbol, data))
    return rows


def symbol_index(rows):
    """family -> lower-case symbol -> ordered list of document first chunks."""
    index = collections.defaultdict(dict)
    paths = {}
    for record_id, doc, family, symbol, data in rows:
        if record_id != doc:
            continue
        paths[doc] = data.get("source_path", "")
        if data.get("source_type") not in GAME_TYPES:
            continue
        index[family].setdefault(symbol.lower(), []).append(doc)
    return index, paths


def idea_groups(rows):
    """Idea name -> idea group document, read from the group blocks."""
    result = {}
    for record_id, doc, family, symbol, data in rows:
        if family != "ideas":
            continue
        try:
            roots = blocks(data["text"])
        except ValueError:
            continue
        for root in roots:
            for child in root.children:
                if child.key and child.key not in IDEA_SECTIONS:
                    result.setdefault(child.key.lower(), [doc])
    return result


class Resolver:
    """Symbol lookups merged per family tuple; the first family that knows a symbol wins."""

    def __init__(self, index, paths, ideas):
        self.index, self.paths, self.ideas = index, paths, ideas
        self.tables = {}

    def table(self, families):
        if families == ("idea",):
            return self.ideas
        table = self.tables.get(families)
        if table is None:
            table = {}
            for family in families:
                for symbol, docs in self.index.get(family, {}).items():
                    table.setdefault(symbol, docs)
            self.tables[families] = table
        return table

    def __call__(self, families, name, path=None):
        found = self.table(families).get(name.lower())
        if not found:
            return ()
        if len(found) > 1 and path:
            same = [doc for doc in found if self.paths.get(doc) == path]
            if same:
                return same
        return found[:3]


def inner(text, start):
    """Direct content of the block opened at `start` (up to the first nested or closing brace)."""
    cut = len(text)
    for mark in ("{", "}"):
        position = text.find(mark, start + 1)
        if position >= 0:
            cut = min(cut, position)
    return text[start + 1:cut], text[cut:cut + 1] == "}"


def typed_edges(graph, resolve, record_id, doc, family, text, path, flags):
    """Extract every typed reference from one script text in a single scan."""
    scripted = resolve.table(SCRIPTED)
    for match in ASSIGN.finditer(text):
        key, value = match[1], match[2]
        targets = scripted.get(key) or scripted.get(key.lower())
        if targets:
            for target in targets[:3]:
                graph.add(record_id, doc, target, "uses_scripted", key)
            continue
        if value is not None:
            if key in SIMPLE_KEYS:
                kind, families = SIMPLE_KEYS[key]
                for target in resolve(families, value):
                    graph.add(record_id, doc, target, kind, key)
            elif key in FLAG_KEYS:
                role, scope = FLAG_KEYS[key]
                flags[(scope, value)][role].append((record_id, doc))
            continue
        if key in FLAG_KEYS:
            role, scope = FLAG_KEYS[key]
            name = INNER["flag"].search(inner(text, match.start(3))[0])
            if name:
                flags[(scope, name[1])][role].append((record_id, doc))
        elif key in VARIABLE_KEYS:
            name = INNER["which"].search(inner(text, match.start(3))[0])
            if name:
                flags[("variable", name[1])][VARIABLE_KEYS[key]].append((record_id, doc))
        elif key in EVENT_KEYS:
            name = INNER["id"].search(inner(text, match.start(3))[0])
            if name:
                for target in resolve(("events",), name[1]):
                    graph.add(record_id, doc, target, "fires_event", key)
        elif key in OPINION_KEYS or (key.startswith("add_") and key.endswith("modifier")):
            body, closed = inner(text, match.start(3))
            name = INNER["modifier" if key in OPINION_KEYS else "name"].search(body) if closed else None
            if name:
                families = ("opinion_modifiers",) if key in OPINION_KEYS else MODIFIERS
                kind = "checks_modifier" if key.startswith("has_") else "applies_modifier"
                for target in resolve(families, name[1]):
                    graph.add(record_id, doc, target, kind, key)
        elif key in LIST_KEYS:
            body, closed = inner(text, match.start(3))
            if not closed:
                continue
            if key == "required_missions":
                for name in LIST_ITEM.findall(body):
                    for target in resolve(("missions",), name, path):
                        graph.add(record_id, doc, target, "requires_mission", key)
            elif family == "on_actions":
                for name in LIST_ITEM.findall(body):
                    if not name.isdigit():
                        for target in resolve(("events",), name):
                            graph.add(record_id, doc, target, "fires_event", "on_actions:" + key)


def drop_localization_helpers(graph, localization):
    """Remove scripted triggers/effects used only by customizable_localization (and by each other)."""
    candidates = {dst for (src, dst, kind, via) in localization.edges if kind == "uses_scripted"}
    helpers = set()
    calls = [(src_doc, dst) for (src, dst, kind, via), src_doc in graph.edges.items() if kind == "uses_scripted"]
    while True:
        used = {dst for src_doc, dst in calls if src_doc not in helpers}
        nested = {dst for src_doc, dst in calls if src_doc in helpers}
        grown = helpers | ((candidates | nested) - used)
        if grown == helpers:
            break
        helpers = grown
    if helpers:
        graph.edges = {key: src_doc for key, src_doc in graph.edges.items()
                       if src_doc not in helpers and key[1] not in helpers}
        graph.pairs = {(src_doc, dst) for (src, dst, kind, via), src_doc in graph.edges.items()
                       if kind != "mentions"}
    return helpers


def link_flags(graph, flags, log):
    truncated = []
    for (scope, name), roles in flags.items():
        checkers = sorted({doc for _, doc in roles["check"]})
        if not checkers:
            continue
        setters = sorted(set(roles["set"]))
        clearers = sorted(set(roles["clear"]))
        if len(checkers) > FLAG_CHECKERS or len(setters) > FLAG_SETTERS:
            truncated.append((name, len(setters), len(checkers)))
        kind = "variable" if scope == "variable" else "flag"
        for source, source_doc in setters[:FLAG_SETTERS]:
            for target in checkers[:FLAG_CHECKERS]:
                graph.add(source, source_doc, target, kind, name)
        for source, source_doc in clearers[:FLAG_SETTERS]:
            for target in checkers[:FLAG_CHECKERS]:
                graph.add(source, source_doc, target, "clears_flag", name)
    truncated.sort(key=lambda item: -(item[1] * item[2]))
    log["flags_truncated"] = len(truncated)
    log["flags_truncated_top"] = [f"{name} ({setters}x{checkers})" for name, setters, checkers in truncated[:12]]


def mention_edges(graph, rows, index, log):
    """Fallback: underscore identifiers equal to a definition symbol of another document."""
    definitions = collections.defaultdict(list)
    for family, symbols in index.items():
        if family in NOT_DEFINITIONS:
            continue
        for symbol, docs in symbols.items():
            if len(symbol) >= 6 and "_" in symbol:
                definitions[symbol].extend((doc, family) for doc in docs)
    candidates = []
    referrers = collections.defaultdict(set)
    for record_id, doc, family, symbol, data in rows:
        if family in NOT_DEFINITIONS or data.get("source_type") != "game_script":
            continue
        text = COMMENT.sub("", data["text"])
        if record_id == doc and data.get("parent_conditions"):
            text += "\n" + COMMENT.sub("", data["parent_conditions"])
        keyed = set(KEY_TOKEN.findall(text))
        values = set(MENTION.findall(KEY_TOKEN.sub("=", text)))
        for token in keyed | values:
            key = token.lower()
            if len(key) < 6 or key not in definitions:
                continue
            targets = [item for item, kind in definitions[key] if token in values or kind not in KEY_COLLISIONS]
            if targets:
                referrers[key].add(doc)
                candidates.append((record_id, doc, key, targets))
    hubs = {key for key, docs in referrers.items() if len(docs) > HUB_DOCUMENTS}
    for record_id, doc, key, targets in candidates:
        if key in hubs:
            continue
        for target in targets[:MENTION_TARGETS]:
            if (doc, target) not in graph.pairs:
                graph.add(record_id, doc, target, "mentions", key)
    ranked = sorted(hubs, key=lambda key: -len(referrers[key]))
    log["mention_hubs_skipped"] = len(hubs)
    log["mention_hubs_top"] = [f"{key} ({len(referrers[key])})" for key in ranked[:30]]


def title_index(rows):
    """Localized multi-word titles of conceptual definitions -> documents, for wiki prose."""
    titles = collections.defaultdict(list)
    for record_id, doc, family, symbol, data in rows:
        if record_id != doc or family not in TITLE_FAMILIES:
            continue
        title = data.get("title", "").strip()
        words = WORD.findall(title)
        if title.lower() == symbol.lower() or not 2 <= len(words) <= 6 or title != " ".join(words):
            continue
        titles[tuple(word.lower() for word in words)].append(doc)
    # A title shared by several definitions (e.g. one name for many modifiers) is ambiguous.
    return {key: docs for key, docs in titles.items() if len(docs) <= TITLE_DOCUMENTS}


def note_edges(graph, rows, index, paths, log):
    """`wiki_about`: wiki, checked rules and strategy notes -> game definitions they discuss."""
    every = collections.defaultdict(list)
    for family, symbols in index.items():
        for symbol, docs in symbols.items():
            every[symbol].extend(docs)
    titles = title_index(rows)
    matches = []
    title_hits = collections.Counter()
    for record_id, doc, family, symbol, data in rows:
        if family not in NOTE_FAMILIES:
            continue
        targets = []
        named = [(ref.get("symbol") or ref.get("locator") or "", ref.get("path")) for ref in data.get("game_refs") or ()]
        named += [(alias, None) for alias in data.get("aliases") or ()]
        named += [(token, None) for token in IDENTIFIER.findall(data.get("text", ""))]
        for name, path in named:
            docs = every.get(name.lower(), [])
            if path and len(docs) > 1:
                docs = [item for item in docs if paths.get(item) == path] or docs
            targets.extend((item, name) for item in docs[:MENTION_TARGETS])
        if family == "wiki":
            words = [word.lower() for word in WORD.findall(data.get("text", "") + " " + data.get("section", ""))]
            found = set()
            for size in range(1, 7):
                for start in range(len(words) - size + 1):
                    key = tuple(words[start:start + size])
                    if key in titles:
                        found.add(key)
            for key in found:
                title_hits[key] += 1
            matches.append((record_id, doc, targets, found))
        else:
            matches.append((record_id, doc, targets, set()))
    generic = {key for key, count in title_hits.items() if count > TITLE_NOTE_LIMIT}
    for record_id, doc, targets, found in matches:
        for key in sorted(found - generic):
            targets.extend((item, " ".join(key)) for item in titles[key][:MENTION_TARGETS])
        seen = set()
        for target, name in targets:
            if target in seen:
                continue
            seen.add(target)
            if len(seen) > NOTE_TARGETS:
                break
            graph.add(record_id, doc, target, "wiki_about", name)
    log["wiki_generic_titles"] = sorted(" ".join(key) for key in generic)[:30]


def history_edges(graph, rows, resolve):
    for record_id, doc, family, symbol, data in rows:
        path = data.get("source_path", "")
        if record_id == doc and family == "history" and path.startswith("history/countries/"):
            tag = path.rsplit("/", 1)[-1][:3]
            for target in resolve(("country_tags",), tag):
                graph.add(record_id, doc, target, "history_of", "history/countries")


def post_build(db, version, log):
    started = time.perf_counter()
    rows = load(db)
    index, paths = symbol_index(rows)
    resolve = Resolver(index, paths, idea_groups(rows))
    log["seconds_load"] = round(time.perf_counter() - started, 2)
    graph = Graph()
    localization = Graph()  # customizable_localization only selects text; kept out of the graph
    flags = collections.defaultdict(lambda: {"set": [], "check": [], "clear": []})
    for record_id, doc, family, symbol, data in rows:
        if data.get("source_type") not in GAME_TYPES:
            continue
        target = localization if family == "customizable_localization" else graph
        found = flags if target is graph else collections.defaultdict(lambda: {"set": [], "check": [], "clear": []})
        path = data.get("source_path")
        typed_edges(target, resolve, record_id, doc, family, COMMENT.sub("", data["text"]), path, found)
        if record_id == doc and data.get("parent_conditions"):
            typed_edges(target, resolve, record_id, doc, family, COMMENT.sub("", data["parent_conditions"]),
                        path, found)
    helpers = drop_localization_helpers(graph, localization)
    log["localization_helpers_dropped"] = len(helpers)
    flags = {key: {role: [item for item in items if item[1] not in helpers] for role, items in roles.items()}
             for key, roles in flags.items()}
    link_flags(graph, flags, log)
    history_edges(graph, rows, resolve)
    note_edges(graph, rows, index, paths, log)
    log["seconds_typed"] = round(time.perf_counter() - started, 2)
    mention_edges(graph, rows, index, log)
    log["seconds_extract"] = round(time.perf_counter() - started, 2)
    schema(db)
    items = ((src, dst, kind, via, src_doc) for (src, dst, kind, via), src_doc in graph.edges.items())
    db.executemany("INSERT INTO edge(src, dst, kind, via, src_doc) VALUES (?, ?, ?, ?, ?)", items)
    indexes(db)
    counts = collections.Counter(kind for _, _, kind, _ in graph.edges)
    log["edges"] = len(graph.edges)
    log["edges_by_kind"] = dict(sorted(counts.items(), key=lambda item: -item[1]))
    log["flags_and_variables"] = len(flags)
    log["seconds_total"] = round(time.perf_counter() - started, 2)


# ---------------------------------------------------------------- retrieval

def has_graph(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='edge'").fetchone())


def document_nodes(db, record_ids):
    """Record id -> first chunk id of its document."""
    result = {}
    ids = list(dict.fromkeys(int(item) for item in record_ids))
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        marks = ",".join("?" * len(part))
        for record_id, doc in db.execute(f"""
            SELECT r.id, (SELECT MIN(x.id) FROM record x WHERE x.document_id = r.document_id)
            FROM record r WHERE r.id IN ({marks})""", part):
            result[record_id] = doc
    return result


def symbol_nodes(db, symbol):
    """Documents with this exact symbol; alias matches (e.g. checked rules) only when there is none."""
    rows = db.execute("SELECT id FROM record WHERE symbol = ?", (symbol,)).fetchall()
    if not rows:
        rows = db.execute("SELECT record_id FROM alias WHERE symbol = ?", (symbol,)).fetchall()
    return sorted(set(document_nodes(db, [row[0] for row in rows]).values()))


def neighbors(db, nodes, kinds=None, direction="both"):
    """node -> list of (other, weight, step). A step dict cites the edge as stored."""
    result = collections.defaultdict(list)
    nodes = list(nodes)
    kind_filter = ""
    kind_args = []
    if kinds:
        kind_filter = f" AND kind IN ({','.join('?' * len(kinds))})"
        kind_args = list(kinds)
    for start in range(0, len(nodes), 400):
        part = nodes[start:start + 400]
        marks = ",".join("?" * len(part))
        if direction in ("both", "out"):
            for src, dst, kind, via, src_doc in db.execute(
                    f"SELECT src, dst, kind, via, src_doc FROM edge WHERE src_doc IN ({marks}){kind_filter}",
                    part + kind_args):
                step = {"src": src, "dst": dst, "kind": kind, "via": via, "reverse": False}
                result[src_doc].append((dst, KIND_WEIGHT.get(kind, 0.3), step))
        if direction in ("both", "in"):
            for src, dst, kind, via, src_doc in db.execute(
                    f"SELECT src, dst, kind, via, src_doc FROM edge WHERE dst IN ({marks}){kind_filter}",
                    part + kind_args):
                step = {"src": src, "dst": dst, "kind": kind, "via": via, "reverse": True}
                result[dst].append((src_doc, KIND_WEIGHT.get(kind, 0.3), step))
    return result


def expand(db, seed_ids, kinds=None, max_hops=2, limit=20, direction="both",
           hub_degree=150, max_nodes=4000, restart=0.15, iterations=40):
    """Rank documents around the seeds with personalized PageRank on the typed graph.

    Returns [(record_id, score, path)], record_id being the first chunk of a document and path the list
    of edge steps from a seed (shortest in hops, strongest kind first). Seeds are not returned.
    Nodes with more than `hub_degree` edges are kept but not expanded further.
    """
    if not seed_ids or not has_graph(db):
        return []
    seeds = sorted(set(document_nodes(db, seed_ids).values()))
    if not seeds:
        return []
    parent = {seed: None for seed in seeds}
    depth = {seed: 0 for seed in seeds}
    links = collections.defaultdict(lambda: collections.defaultdict(float))
    seen = set()
    frontier = list(seeds)
    for hop in range(max_hops):
        found = neighbors(db, frontier, kinds, direction)
        following = []
        for node in frontier:
            options = sorted(found.get(node, ()), key=lambda item: (-item[1], item[0]))
            if len(options) > hub_degree:
                # A hub keeps links to known nodes; a hub seed also keeps its strongest neighbours.
                known = [item for item in options if item[0] in depth]
                options = known if depth[node] > 0 else (known + options)[:hub_degree * 2]
            for other, weight, step in options:
                identity = (step["src"], step["dst"], step["kind"], step["via"])
                if identity in seen:
                    continue
                seen.add(identity)
                if other not in depth:
                    if len(depth) >= max_nodes:
                        continue
                    depth[other] = hop + 1
                    parent[other] = (node, step)
                    following.append(other)
                links[node][other] = min(links[node][other] + weight, 1.5)
                if direction == "both":
                    links[other][node] = min(links[other][node] + weight, 1.5)
        frontier = following
        if not frontier:
            break
    nodes = list(depth)
    position = {node: index for index, node in enumerate(nodes)}
    personal = [0.0] * len(nodes)
    for seed in seeds:
        personal[position[seed]] = 1.0 / len(seeds)
    outgoing = []
    for node in nodes:
        targets = [(position[other], weight) for other, weight in links.get(node, {}).items()
                   if other in position and weight > 0]
        total = sum(weight for _, weight in targets)
        outgoing.append([(target, weight / total) for target, weight in targets] if total else [])
    rank = personal[:]
    for _ in range(iterations):
        following = [restart * value for value in personal]
        dangling = 0.0
        for source, value in enumerate(rank):
            if not outgoing[source]:
                dangling += value
                continue
            share = (1 - restart) * value
            for target, weight in outgoing[source]:
                following[target] += share * weight
        if dangling:
            for index, value in enumerate(personal):
                following[index] += (1 - restart) * dangling * value
        change = sum(abs(a - b) for a, b in zip(following, rank))
        rank = following
        if change < 1e-7:
            break
    results = []
    for node in nodes:
        if depth[node] == 0:
            continue
        path = []
        cursor = node
        while parent[cursor] is not None:
            previous, step = parent[cursor]
            path.append(step)
            cursor = previous
        results.append((node, round(rank[position[node]], 6), path[::-1]))
    results.sort(key=lambda item: (-item[1], item[0]))
    return results[:limit]


def why_path(db, src_symbol, dst_symbol, max_hops=4, kinds=None, hub_degree=150, max_expanded=6000):
    """Cheapest typed path between documents of two symbols (cost = 1/kind weight), or [].

    Steps keep the stored edge direction; `reverse` is True when the path walks an edge backwards.
    Hub documents (more than `hub_degree` edges) may end a path but are not walked through.
    """
    if not has_graph(db):
        return []
    sources = symbol_nodes(db, src_symbol)
    targets = set(symbol_nodes(db, dst_symbol)) - set(sources)
    if not sources or not targets:
        return []
    best = {node: 0.0 for node in sources}
    parent = {node: None for node in sources}
    hops = {node: 0 for node in sources}
    queue = [(0.0, node) for node in sources]
    heapq.heapify(queue)
    expanded = 0
    while queue and expanded < max_expanded:
        cost, node = heapq.heappop(queue)
        if cost > best.get(node, float("inf")):
            continue
        if node in targets:
            path = []
            while parent[node] is not None:
                node, step = parent[node]
                path.append(step)
            return path[::-1]
        if hops[node] >= max_hops:
            continue
        options = neighbors(db, [node], kinds, "both").get(node, [])
        expanded += 1
        if len(options) > hub_degree and hops[node] > 0:
            options = [item for item in options if item[0] in targets]
        for other, weight, step in options:
            total = cost + 1.0 / weight
            if total < best.get(other, float("inf")):
                best[other] = total
                parent[other] = (node, step)
                hops[other] = hops[node] + 1
                heapq.heappush(queue, (total, other))
    return []


def labels(db, record_ids):
    result = {}
    ids = list(set(record_ids))
    for start in range(0, len(ids), 500):
        part = ids[start:start + 500]
        marks = ",".join("?" * len(part))
        for record_id, family, symbol, path, lines in db.execute(f"""
            SELECT id, family, symbol, json_extract(json, '$.source_path'), json_extract(json, '$.lines')
            FROM record WHERE id IN ({marks})""", part):
            result[record_id] = (family, symbol, path, json.loads(lines) if lines else None)
    return result


def explain(db, path):
    """Polish one-line descriptions of path steps, citing the file and lines of each reference."""
    names = labels(db, [item for step in path for item in (step["src"], step["dst"])])
    lines = []
    for step in path:
        source = names.get(step["src"], ("?", "?", "?", None))
        target = names.get(step["dst"], ("?", "?", "?", None))
        where = source[2] + (f":{source[3][0]}-{source[3][1]}" if source[3] else "")
        via = f" ({step['via']})" if step["via"] else ""
        lines.append(f"{source[0]} {source[1]} {KIND_PL.get(step['kind'], step['kind'])}{via} "
                     f"{target[0]} {target[1]} [źródło: {where}]")
    return lines
