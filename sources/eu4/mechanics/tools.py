"""Read-only tool functions over the EU4 index for MCP and other clients.

Each function opens the index read-only and returns plain JSON-serialisable data. When the table an
extension builds is missing (an index built with --no-extensions or --shared-only), the function says so
instead of failing.
"""

import json
import re
from contextlib import closing
from functools import lru_cache

from search import open_index

MISSING = "Ta baza nie ma danych `{table}`. Zbuduj ją z instalacji gry bez --no-extensions."


def has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None


def missing(table):
    return {"error": MISSING.format(table=table)}


def card(db, family, symbol):
    row = db.execute("SELECT json FROM record WHERE family = ? AND symbol = ? ORDER BY id LIMIT 1",
                     (family, symbol)).fetchone()
    if not row:
        return None
    record = json.loads(row[0])
    return {key: record[key] for key in ("chunk_id", "title", "text", "source_path", "lines", "source_url")
            if key in record}


@lru_cache(maxsize=2)
def condition_context(db_path):
    """Geography, scripted triggers and script terms used by the condition explainer, cached per index."""
    import conditions
    with closing(open_index(db_path)) as db:
        terms = {}
        if has_table(db, "script_term"):
            import script_terms
            terms = script_terms.load_terms(db)
        return conditions.geography(db), conditions.scripted_triggers(db), terms


def explain_conditions(db_path, symbol, facts=None):
    """Polish explanation of a mission/decision/event's conditions; with facts, a three-state check."""
    import conditions
    geo, scripted, terms = condition_context(str(db_path))
    with closing(open_index(db_path)) as db:
        blocks = conditions.conditions_for(db, symbol)
        if not blocks:
            return {"error": f"Nie znaleziono warunków dla `{symbol}`."}
        if facts:
            report = conditions.why_not(db, symbol, facts, geo=geo, scripted=scripted, terms=terms)
            return {"symbol": symbol, "mode": "evaluation", "report": report,
                    "note": "Nieznane warunki to brak danych w podanym stanie gry, a nie niespełnienie."}
        return {"symbol": symbol, "mode": "explanation",
                "blocks": {name: conditions.explain(body, terms=terms, scripted=scripted, as_text=True)
                           for name, body in blocks.items()}}


def modifier_sources(db_path, name, limit=25, choices_only=True):
    """Every source that grants a modifier, sorted by absolute value."""
    import modifiers_index
    with closing(open_index(db_path)) as db:
        if not has_table(db, "modifier_source"):
            return missing("modifier_source")
        key = modifiers_index.resolve(db, name)
        if not key:
            return {"error": f"Nie rozpoznano modyfikatora „{name}”."}
        exclude = ("static_modifiers", "event_modifiers") if choices_only else ()
        rows = modifiers_index.modifier_sources(db, key, limit=limit, exclude=exclude)
        return {"modifier": key, "choices_only": choices_only, "sources": rows,
                "card": card(db, "modifier_sources", key)}


def province(db_path, name_or_id):
    """Province card with neighbours grouped by edge kind."""
    import extract_map
    with closing(open_index(db_path)) as db:
        if not has_table(db, "province"):
            return missing("province")
        province_id = extract_map.resolve_province(db, name_or_id)
        if province_id is None:
            return {"error": f"Nie znaleziono prowincji „{name_or_id}”."}
        row = db.execute("SELECT * FROM province WHERE id = ?", (province_id,)).fetchone()
        columns = [item[0] for item in db.execute("SELECT * FROM province LIMIT 0").description]
        return {"province": dict(zip(columns, row)), "neighbors": extract_map.neighbors(db, province_id),
                "card": card(db, "provinces", f"PROV{province_id}")}


def province_route(db_path, origin, destination, allow_sea=False):
    """Shortest path between two provinces over land and straits (optionally also by sea)."""
    import extract_map
    with closing(open_index(db_path)) as db:
        if not has_table(db, "adjacency"):
            return missing("adjacency")
        a, b = extract_map.resolve_province(db, origin), extract_map.resolve_province(db, destination)
        if a is None or b is None:
            return {"error": "Nie rozpoznano jednej z prowincji."}
        kinds = ("land", "strait", "coast", "sea", "canal") if allow_sea else ("land", "strait")
        path = extract_map.shortest_path(db, a, b, kinds=kinds)
        names = {row[0]: row[1] for row in db.execute(
            f"SELECT id, name FROM province WHERE id IN ({','.join('?' for _ in path)})", path)} if path else {}
        return {"origin": a, "destination": b, "steps": len(path) - 1 if path else None,
                "path": [{"id": item, "name": names.get(item)} for item in path]}


def mission_path(db_path, symbol):
    """Prerequisite missions in the order they must be completed, plus what the mission unlocks."""
    import extract_progress
    with closing(open_index(db_path)) as db:
        if not has_table(db, "mission"):
            return missing("mission")
        info = extract_progress.mission_info(db, symbol)
        if info is None:
            return {"error": f"Nie znaleziono misji `{symbol}`."}
        titles = dict(db.execute("SELECT symbol, title FROM mission"))
        path = extract_progress.mission_path(db, symbol)
        unlocks = extract_progress.mission_unlocks(db, symbol)
        return {"mission": info,
                "requires_in_order": [{"symbol": item, "title": titles.get(item)} for item in path],
                "unlocks": [{"symbol": item, "title": titles.get(item)} for item in unlocks]}


def script_term(db_path, name, kind=None):
    """Meaning, scopes and value syntax of a trigger, effect, modifier or scope link (cwtools, MIT)."""
    import script_terms
    with closing(open_index(db_path)) as db:
        if not has_table(db, "script_term"):
            return missing("script_term")
        return script_terms.lookup_term(db, name, kind)


def why_connected(db_path, source, target, max_hops=4):
    """Shortest typed chain of script references from one symbol to another, explained in Polish."""
    import ref_graph
    with closing(open_index(db_path)) as db:
        if not has_table(db, "edge"):
            return missing("edge")
        path = ref_graph.why_path(db, source, target, max_hops=max_hops)
        if not path:
            return {"found": False, "note": f"Brak powiązania do {max_hops} kroków w skryptach gry."}
        return {"found": True, "steps": path, "explanation": ref_graph.explain(db, path)}


def game_version(db_path):
    with closing(open_index(db_path)) as db:
        if not has_table(db, "game_version"):
            return missing("game_version")
        return dict(db.execute("SELECT key, value FROM game_version"))


# ---------------------------------------------------------------------------
# Choice screens: compare idea groups, policies, advisors, estate privileges and government reforms

CHOICE_KINDS = {
    # kind: (index family, condition blocks shown to the player)
    "idea_groups": ("ideas", ("trigger",)),
    "policies": ("policies", ("potential", "allow")),
    "advisors": ("advisortypes", ("allow", "potential")),
    "estate_privileges": ("estate_privileges", ("is_valid", "can_select", "can_revoke")),
    "government_reforms": ("government_reforms", ("potential", "trigger")),
}
KIND_ALIASES = {
    "ideas": "idea_groups", "idea_group": "idea_groups", "idee": "idea_groups", "policy": "policies",
    "polityki": "policies", "advisor": "advisors", "advisortypes": "advisors", "doradcy": "advisors",
    "privileges": "estate_privileges", "estate_privilege": "estate_privileges", "przywileje": "estate_privileges",
    "reforms": "government_reforms", "government_reform": "government_reforms", "reformy": "government_reforms",
}
MAX_CHOICES = 8
CONDITION_LABELS = {
    "trigger": "Dostępne, gdy", "potential": "Widoczne, gdy", "allow": "Można wybrać, gdy",
    "is_valid": "Przywilej istnieje, gdy", "can_select": "Można nadać, gdy", "can_revoke": "Można odebrać, gdy",
}
# Part segments whose modifiers apply only under a condition or scale with something.
CONDITIONAL_PARTS = {
    "conditional_modifier": "tylko gdy spełniony warunek",
    "conditional": "tylko gdy spełniony warunek",
    "skill_scaled_modifier": "tylko gdy spełniony warunek; wartość rośnie z poziomem doradcy",
    "loyalty_scaled_conditional_modifier": "skaluje się z lojalnością stanu (pełna wartość przy 100%)",
    "influence_scaled_conditional_modifier": "skaluje się z wpływem stanu (pełna wartość przy 100%)",
    "modifier_by_land_ownership": "mnożone przez udział ziemi stanu",
}
IDEA_STRUCTURE = {"category", "trigger", "ai_will_do", "important", "free", "start", "bonus"}
# Words that only name the kind of choice; dropped before matching names.
GENERIC_WORDS = {
    "idea_groups": {"ideas", "idea", "group", "idee", "idei", "ideami", "grupa", "grupy", "grupe"},
    "policies": {"policy", "polityka", "polityki", "polityke"},
    "advisors": {"advisor", "doradca", "doradcy", "doradce"},
    "estate_privileges": {"privilege", "przywilej", "przywileje", "estate", "name"},
    "government_reforms": {"reform", "reforma", "reformy", "reforme"},
}
# Polish names used by players (no official Polish localisation exists). Normalised later.
POLISH_NAMES = {
    "idea_groups": {
        "administrative_ideas": ("administracja", "administracyjne"),
        "aristocracy_ideas": ("arystokracja", "arystokratyczne"),
        "court_ideas": ("dwór", "dworskie"),
        "defensive_ideas": ("obrona", "defensywa", "defensywne", "obronne"),
        "diplomatic_ideas": ("dyplomacja", "dyplomatyczne"),
        "economic_ideas": ("ekonomia", "ekonomiczne", "gospodarka", "gospodarcze"),
        "expansion_ideas": ("ekspansja", "ekspansywne"),
        "exploration_ideas": ("eksploracja", "odkrywanie", "odkrywcze"),
        "horde_gov_ideas": ("horda", "hordy"),
        "humanist_ideas": ("humanizm", "humanistyczne"),
        "indigenous_ideas": ("rdzenne", "tubylcze"),
        "influence_ideas": ("wpływy", "wpływ"),
        "infrastructure_ideas": ("infrastruktura",),
        "innovativeness_ideas": ("innowacyjność", "innowacyjne", "innowacje"),
        "maritime_ideas": ("morskie", "żegluga"),
        "mercenary_ideas": ("najemnicy", "najemnicze"),
        "naval_ideas": ("flota", "marynarka wojenna", "wojenno-morskie"),
        "offensive_ideas": ("ofensywa", "ofensywne", "atak"),
        "plutocracy_ideas": ("plutokracja", "plutokratyczne"),
        "quality_ideas": ("jakość",),
        "quantity_ideas": ("ilość",),
        "religious_ideas": ("religia", "religijne"),
        "spy_ideas": ("szpiegostwo", "wywiad"),
        "theocracy_gov_ideas": ("boskie", "teokracja"),
        "trade_ideas": ("handel", "handlowe"),
    },
    "advisors": {
        "army_organiser": ("organizator armii",), "army_reformer": ("reformator armii",),
        "artist": ("artysta",), "colonial_governor": ("gubernator kolonialny", "gubernator kolonii"),
        "commandant": ("komendant",), "diplomat": ("dyplomata",),
        "fortification_expert": ("inżynier wojskowy", "ekspert fortyfikacji"), "grand_captain": ("wielki kapitan",),
        "inquisitor": ("inkwizytor",), "master_of_mint": ("mincerz", "mistrz mennicy"),
        "natural_scientist": ("przyrodnik", "naukowiec"), "naval_reformer": ("reformator floty",),
        "navigator": ("nawigator",), "philosopher": ("filozof",), "quartermaster": ("kwatermistrz",),
        "recruitmaster": ("werbownik", "mistrz rekrutacji"), "spymaster": ("mistrz szpiegów", "szpieg"),
        "statesman": ("mąż stanu", "polityk"), "theologian": ("teolog",), "trader": ("kupiec", "handlarz"),
        "treasurer": ("skarbnik",),
    },
}
# Polish and English words that name an estate (narrow down "Land Rights" and similar shared titles).
ESTATE_HINTS = {
    "nobles": ("szlacht", "nobles", "noble", "nobility"), "church": ("duchow", "kler", "church", "clergy"),
    "burghers": ("mieszcz", "burgher"), "cossacks": ("kozac", "cossack"), "brahmins": ("bramin", "brahmin"),
    "dhimmi": ("dhimmi",), "maratha": ("marath",), "rajput": ("radzput", "rajput"), "vaisyas": ("vaisya",),
    "nomadic_tribes": ("koczow", "nomad"), "jains": ("dzajn", "jain"), "eunuchs": ("eunuch",),
    "janissaries": ("janczar", "janissar"), "qizilbash": ("qizilbash", "kizilbasz"), "ghulams": ("ghulam", "gulam"),
}
POLICY_COST = 1  # common/defines.lua:664 (1.37.5): POLICY_COST = 1, monthly cost per policy
PRIVILEGE_NOTES = {"influence": ("Wpływ stanu", "%"), "loyalty": ("Równowaga lojalności stanu", "%"),
                   "land_share": ("Ziemia przekazana stanowi", "land"), "cooldown_years": ("Nie można odebrać przez", "years")}
FLAT_PREFIXES = ("monthly_", "yearly_", "leader_", "num_of_", "years_of_", "free_", "possible_", "max_", "min_",
                 "monarch_", "country_", "candidate_", "reverse_relation", "placed_merchant", "siege_blockade",
                 "own_coast", "election_cycle", "tolerance_of_", "global_colonial_growth")
FLAT_SUFFIXES = ("_slots", "_pool")
LEVEL_PATTERN = re.compile(r"(\w+)\s*=\s*\{\s*reforms\s*=\s*\{([^{}]*)\}", re.S)


def choice_effects(db_path, kind, names):
    """Porównanie opcji z ekranu wyboru: modyfikatory z wartościami jak w grze, warunki po polsku,
    część wspólna i różnice.

    `kind`: idea_groups, policies, advisors, estate_privileges, government_reforms; `names`: do 8
    identyfikatorów skryptu albo nazw angielskich lub polskich. Każda opcja ma `modifiers`
    ({key, label_pl, value, shown, format, line, part?, condition?}); grupa idei ma też `parts`
    (tradycje, idea 1–7, ambicja), a jej `modifiers` to suma całej grupy. `shared` i `differences`
    porównują tylko modyfikatory bezwarunkowe; warunkowe mają pole `condition`.
    """
    import modifiers_index
    kind = KIND_ALIASES.get(str(kind).strip().lower(), str(kind).strip().lower())
    if kind not in CHOICE_KINDS:
        return {"error": f"Nieznany rodzaj wyboru „{kind}”. Dozwolone: {', '.join(CHOICE_KINDS)}."}
    if isinstance(names, str):
        names = [names]
    names = [str(name).strip() for name in names or [] if str(name).strip()]
    if not names:
        return {"error": "Podaj co najmniej jedną nazwę opcji."}
    if len(names) > MAX_CHOICES:
        return {"error": f"Naraz można porównać najwyżej {MAX_CHOICES} opcji."}
    family, blocks = CHOICE_KINDS[kind]
    with closing(open_index(db_path)) as db:
        for table in ("modifier_source", "modifier_label"):
            if not has_table(db, table):
                return missing(table)
        catalog = _choice_catalog(str(db_path), kind)
        labels = _ModifierLabels(db)
        options, unresolved = [], []
        for name in names:
            found = _resolve_choice(db, kind, family, name, catalog)
            if not found:
                unresolved.append(name)
                continue
            symbol, also = found
            same = next((option for option in options if option["symbol"] == symbol), None)
            if same:  # the same option named twice ("Quality" and "Jakość")
                same.setdefault("also_named", []).append(name)
                continue
            option = _choice_option(db, db_path, kind, family, blocks, symbol, labels, modifiers_index)
            if option is None:
                unresolved.append(name)
                continue
            option = {"name": name, **option}
            if also:
                option["also_matches"] = also
            options.append(option)
    shared, differences = _compare_options(options)
    result = {"kind": kind, "options": options, "shared": shared, "differences": differences,
              "unresolved": unresolved}
    if any(item.get("format_guessed") for option in options for item in _all_modifiers(option)):
        result["note"] = ("Przy modyfikatorach z format_guessed format (procent czy punkty) zgadnięto z nazwy "
                          "i wartości; gra może pokazywać go inaczej.")
    return result


def _all_modifiers(option):
    yield from option.get("modifiers", [])
    for part in option.get("parts", []):
        yield from part["modifiers"]


def _words(text, kind=None):
    import modifiers_index
    words = modifiers_index._normal(re.sub(r"\$[^$]*\$", " ", text.replace("_", " ")))
    generic = GENERIC_WORDS.get(kind, set())
    kept = [word for word in words if word not in generic]
    return kept or words


@lru_cache(maxsize=8)
def _choice_catalog(db_path, kind):
    """((symbol, [word lists of the title and Polish names]), ...) of a family, first document per symbol."""
    family = CHOICE_KINDS[kind][0]
    with closing(open_index(db_path)) as db:
        rows = db.execute("SELECT symbol, json_extract(json, '$.title') FROM record WHERE family = ? "
                          "ORDER BY id", (family,)).fetchall()
    seen = {}
    for symbol, title in rows:
        seen.setdefault(symbol, title or symbol)
    polish = POLISH_NAMES.get(kind, {})
    return tuple((symbol, tuple(tuple(_words(item, kind)) for item in (title, *polish.get(symbol, ()))))
                 for symbol, title in seen.items())


def _resolve_choice(db, kind, family, name, catalog):
    """(symbol, other equally good symbols) for a script key, alias, English or Polish name."""
    import modifiers_index
    raw = name.strip()
    key = re.sub(r"\s+", "_", raw.lower())
    variants = [raw, key]
    if kind == "idea_groups":
        variants.append(f"{key}_ideas")
    elif kind == "government_reforms":
        variants.append(f"{key}_reform")
    elif kind == "estate_privileges":
        variants.append(f"estate_{key}")
    for variant in variants:
        row = db.execute("SELECT symbol FROM record WHERE symbol = ? AND +family = ? ORDER BY id LIMIT 1",
                         (variant, family)).fetchone()
        if row:
            return row[0], []
    row = db.execute("SELECT record.symbol FROM alias JOIN record ON record.id = alias.record_id "
                     "WHERE alias.symbol = ? AND record.family = ? ORDER BY record.id LIMIT 1",
                     (raw, family)).fetchone()
    if row:
        return row[0], []
    query = _words(raw, kind)
    estate = None
    if kind == "estate_privileges":
        for candidate, stems in ESTATE_HINTS.items():
            if any(word.startswith(stem) for word in query for stem in stems):
                estate = candidate
                query = [word for word in query if not any(word.startswith(stem) for stem in stems)] or query
                break
    if not query:
        return None
    scored = []
    query = tuple(query)
    for symbol, aliases in catalog:
        if estate and f"estate_{estate}_" not in symbol:
            continue
        best = 0
        for alias in aliases:
            if not alias:
                continue
            if alias == query:
                best = max(best, 100)
            elif len(alias) <= len(query):
                best = max(best, modifiers_index._window(query, alias))
            elif modifiers_index._window(alias, query):
                best = max(best, 1)  # the name is only a part of a longer title
        if best:
            scored.append((best, symbol))
    if not scored:
        english = _lexicon_terms(raw, kind)
        if english:
            for symbol, aliases in catalog:
                if aliases[0] in english:
                    scored.append((50, symbol))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    top = scored[0][0]
    tied = [symbol for score, symbol in scored if score == top]
    return tied[0], tied[1:5]


def _lexicon_terms(name, kind):
    """English game terms for a Polish name (lexicon_pl), as word lists."""
    try:
        import lexicon_pl
    except ImportError:
        return []
    return [tuple(_words(entry["en"], kind)) for entry in lexicon_pl.expand(name, max_terms=6)]


class _ModifierLabels:
    """Name, Polish label and value format of modifier keys from modifier_label, cached per call."""

    def __init__(self, db):
        self.db = db
        self.cache = {}

    def get(self, key):
        if key not in self.cache:
            row = self.db.execute("SELECT name, polish, value_format FROM modifier_label WHERE modifier = ?",
                                  (key,)).fetchone()
            self.cache[key] = row or (key.replace("_", " ").capitalize(), None, None)
        return self.cache[key]


def _number(value):
    text = f"{value:.4f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") if text not in ("-0", "") else "0"


def _guess_format(key, raw):
    if raw == "yes":
        return None
    if key.startswith(FLAT_PREFIXES) or key.endswith(FLAT_SUFFIXES) or "." not in raw:
        return "pkt"
    return "%"  # fractions such as 0.1 or 1.0 are percentages for most modifiers


def _modifier_entry(key, raw, labels):
    """{"key", "label_pl", "label_en", "value", "shown", "format"} with the value shown like the game."""
    from interpret import PERCENTAGES, POINTS
    name, polish, fmt = labels.get(key)
    guessed = False
    if fmt is None:
        fmt, guessed = _guess_format(key, raw), raw != "yes"
    label = (polish.split(", ")[0] if polish else None) or PERCENTAGES.get(key) or POINTS.get(key) or name
    entry = {"key": key, "label_pl": label}
    if name != label:
        entry["label_en"] = name
    if raw == "yes":
        entry.update(value=True, shown="tak", format=None)
        return entry
    value = float(raw)
    sign = "+" if value > 0 else ""
    shown = f"{sign}{_number(value * 100)}%" if fmt == "%" else f"{sign}{_number(value)}"
    entry.update(value=round(value, 6), shown=shown, format=fmt)
    if guessed:
        entry["format_guessed"] = True
    return entry


def _definition(db, family, symbol):
    """First definition of a symbol: (first record, full text, record ids, [first line, last line], chunks).

    `chunks` is ([text offset of each chunk], [first line of each chunk]) for exact line numbers."""
    rows = db.execute("SELECT id, document_id, chunk_id, json FROM record WHERE symbol = ? AND +family = ? "
                      "ORDER BY id", (symbol, family)).fetchall()
    if not rows:
        return None
    document = sorted({row[1] for row in rows})[0]
    chunks = sorted((row for row in rows if row[1] == document), key=lambda row: _chunk_offset(row[2]))
    records = [json.loads(row[3]) for row in chunks]
    spans = [record["lines"] for record in records if record.get("lines")]
    lines = [min(span[0] for span in spans), max(span[1] for span in spans)] if spans else None
    starts, firsts, cursor = [], [], 0
    for record in records:
        starts.append(cursor)
        firsts.append((record.get("lines") or [1])[0])
        cursor += len(record.get("text", "")) + 1
    text = "\n".join(record.get("text", "") for record in records)
    return records[0], text, [row[0] for row in chunks], lines, (starts, firsts)


def _exact_line(text, chunks, block_line, key, raw):
    """Line of `key = raw` at or after the line of its block (modifier_source keeps the block line)."""
    starts, firsts = chunks
    if block_line is None or not starts:
        return block_line
    index = max((i for i, first in enumerate(firsts) if first <= block_line), default=0)
    position = starts[index]
    for _ in range(block_line - firsts[index]):
        position = text.find("\n", position) + 1
        if position == 0:
            return block_line
    match = re.compile(rf"(?<![\w.]){re.escape(key)}\s*=\s*{re.escape(raw)}(?![\w.])").search(text, position)
    if not match:
        return block_line
    index = max(i for i, start in enumerate(starts) if start <= match.start())
    return firsts[index] + text.count("\n", starts[index], match.start())


def _chunk_offset(chunk_id):
    tail = chunk_id.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def _root_entries(text, symbol):
    import conditions
    entries = conditions.parse(text)
    for entry in entries:
        if entry.key == symbol and entry.children is not None:
            return entry.children
    return entries[0].children if entries and entries[0].children is not None else []


def _base_conditions(text, symbol, modifiers_index):
    """Definition-level condition strings exactly as modifier_source stores them."""
    import build_index
    try:
        roots = build_index.blocks(text)
    except ValueError:
        return []
    root = next((block for block in roots if block.key == symbol), roots[0] if roots else None)
    return modifiers_index.conditions(text, root) if root else []


def _row_condition(part, conditions_text, base):
    """Polish note for a modifier that applies only sometimes, else None."""
    segments = [piece.split("#")[0] for piece in part.split("/") if piece]
    kinds = [CONDITIONAL_PARTS[segment] for segment in segments if segment in CONDITIONAL_PARTS]
    extra = [piece for piece in (conditions_text or "").split(" | ") if piece and piece not in base]
    if not kinds and not extra:
        return None
    note = kinds[0] if kinds else "tylko gdy spełniony warunek"
    if extra:
        note += ": " + "; ".join(extra)
    return note


@lru_cache(maxsize=8)
def _family_rows(db_path, family):
    """modifier_source rows of one family grouped by record id (the table has no record index)."""
    result = {}
    with closing(open_index(db_path)) as db:
        for row in db.execute("SELECT record_id, modifier, raw, part, conditions, line, rowid "
                              "FROM modifier_source WHERE family = ?", (family,)):
            result.setdefault(row[0], []).append(row[1:])
    return result


def _choice_option(db, db_path, kind, family, blocks, symbol, labels, modifiers_index):
    found = _definition(db, family, symbol)
    if not found:
        return None
    record, text, record_ids, lines, chunks = found
    by_record = _family_rows(str(db_path), family)
    rows = sorted((row for record_id in record_ids for row in by_record.get(record_id, ())),
                  key=lambda row: (row[4], row[5]))
    rows = [(key, raw, part, conds, _exact_line(text, chunks, line, key, raw), line)
            for key, raw, part, conds, line, _ in rows]
    base = _base_conditions(text, symbol, modifiers_index)
    entries = _root_entries(text, symbol)
    option = {"symbol": symbol, "title": record.get("title") or symbol, "source_path": record.get("source_path"),
              "lines": lines}
    if kind == "idea_groups":
        option.update(_idea_parts(db, record, symbol, entries, rows, base, labels))
    else:
        option["modifiers"] = []
        for key, raw, part, conds, line, _ in rows:
            entry = _modifier_entry(key, raw, labels)
            entry["line"] = line
            if part:
                entry["part"] = part
            condition = _row_condition(part, conds, base)
            if condition:
                entry["condition"] = condition
            option["modifiers"].append(entry)
    option["conditions"] = _choice_conditions(db_path, text, blocks)
    cost, notes = _choice_notes(db_path, kind, symbol, entries)
    if cost:
        option["cost"] = cost
    if notes:
        option["notes"] = notes
    return option


def _idea_parts(db, record, symbol, entries, rows, base, labels):
    """Traditions, ideas 1-7 and ambition of an idea group, plus totals of the full group."""
    order = [entry.key for entry in entries if entry.children is not None and entry.key not in IDEA_STRUCTURE]
    by_part = {}
    for row in rows:
        head = row[2].split("/")[0] if row[2] else ""
        by_part.setdefault(head, []).append(row)
    titles = _idea_titles(db, record, symbol, order, by_part)
    parts = []
    heads = (["start"] if "start" in by_part else []) + order + (["bonus"] if "bonus" in by_part else [])
    for head in heads:
        if head == "start":
            label = "tradycje"
        elif head == "bonus":
            label = "ambicja"
        else:
            label = f"idea {order.index(head) + 1}"
        modifiers = []
        for key, raw, part, conds, line, _ in by_part.get(head, []):
            entry = _modifier_entry(key, raw, labels)
            condition = _row_condition(part[len(head):].lstrip("/"), conds, base)
            if condition:
                entry["condition"] = condition
            modifiers.append(entry)
        item = {"part": label, "symbol": head, "modifiers": modifiers}
        if head not in ("start", "bonus"):
            item["title"] = titles.get(head) or head.replace("_", " ").capitalize()
        lines = [row[5] for row in by_part.get(head, [])]
        if lines:
            item["line"] = min(lines)
        parts.append(item)
    totals = {}
    for part in parts:
        for entry in part["modifiers"]:
            if entry.get("condition") or entry["value"] is True:
                continue
            totals.setdefault(entry["key"], []).append(entry)
    summed = []
    for key, items in totals.items():
        total = round(sum(item["value"] for item in items), 6)
        first = items[0]
        entry = {"key": key, "label_pl": first["label_pl"], "value": total, "shown": _reshow(first, total),
                 "format": first["format"]}
        if first.get("format_guessed"):
            entry["format_guessed"] = True
        summed.append(entry)
    flags = [entry for part in parts for entry in part["modifiers"] if entry["value"] is True]
    return {"parts": parts, "modifiers": summed + flags}


def _idea_titles(db, record, symbol, order, by_part):
    """English names of ideas: game localisation when the game folder is known, else modifier cards."""
    titles = {}
    label_ref = record.get("label_ref")
    if label_ref:
        titles.update({key: value for key, value in _localisation_file(label_ref[0]).items() if key in order})
    for head in order:
        if head in titles or not by_part.get(head):
            continue
        # The card of the rarest modifier is the least likely to be cut at MAX_PER_FAMILY lines.
        rows = sorted(by_part[head], key=lambda row: _modifier_count(db, row[0]))
        for key, _, _, _, _, block_line in rows[:2]:
            title = _card_part_label(db, key, symbol, block_line)
            if title and title != head:  # cards print the bare key when it has no label
                titles[head] = title
                break
    return titles


def _modifier_count(db, key):
    row = db.execute("SELECT sources FROM modifier_label WHERE modifier = ?", (key,)).fetchone()
    return row[0] if row else 0


def _card_part_label(db, key, symbol, line):
    """Part label (e.g. idea name) printed next to `[symbol]` in the modifier_sources card of `key`."""
    marker = f"[{symbol}] · "
    for (payload,) in db.execute("SELECT json FROM record WHERE symbol = ? AND +family = 'modifier_sources' "
                                 "AND json LIKE ?", (key, f"%[{symbol}]%")):
        card_record = json.loads(payload)
        entries = [text for text in card_record.get("text", "").splitlines()
                   if text.startswith("- ") and not text.startswith("- …")]
        for text, ref in zip(entries, card_record.get("refs", [])):
            if ref[2] == line and marker in text:
                piece = text.split(marker, 1)[1].split(" · ")[0]
                return None if piece.startswith("warunki:") else piece
    return None


def _localisation_file(relative):
    """{key: text} of one English localisation file of the game, when EU4_GAME_DIR/SUPPORTER_EU4_DIR is set."""
    import os
    from pathlib import Path
    for variable in ("EU4_GAME_DIR", "SUPPORTER_EU4_DIR"):
        folder = os.environ.get(variable)
        if folder and (Path(folder) / relative).is_file():
            return _read_localisation(str(Path(folder) / relative))
    return {}


@lru_cache(maxsize=16)
def _read_localisation(path):
    from pathlib import Path
    import build_index
    result = {}
    for line in build_index.decode(Path(path))[0].splitlines():
        match = build_index.LANGUAGE_LINE.match(line)
        if match:
            result[match[1]] = re.sub(r"§.", "", match[2]).strip()
    return result


def _choice_conditions(db_path, text, blocks):
    """Polish explanation of the definition's condition blocks, or None when it has none."""
    import conditions
    try:
        found = conditions.definition_blocks(text, block=blocks)
    except (ValueError, IndexError):
        return None
    found = {name: body for name, body in found.items() if body.strip()}
    if not found:
        return None
    scripted, terms = _explain_context(str(db_path))
    sections = []
    for name, body in found.items():
        label = CONDITION_LABELS.get(name.split("[")[0], name)
        try:
            explained = conditions.explain(body, terms=terms, scripted=scripted, as_text=True)
        except Exception:  # the explainer is best effort; fall back to the script text
            explained = body.strip()
        sections.append(f"{label}:\n{explained}")
    return "\n\n".join(sections)


@lru_cache(maxsize=2)
def _explain_context(db_path):
    """Scripted triggers and script terms used to explain conditions, cached per index."""
    import conditions
    with closing(open_index(db_path)) as db:
        terms = {}
        if has_table(db, "script_term"):
            import script_terms
            terms = script_terms.load_terms(db)
        return conditions.scripted_triggers(db), terms


def _choice_notes(db_path, kind, symbol, entries):
    """(cost, notes) of one option from definition-level parameters."""
    scalars = {entry.key: entry.value for entry in entries if entry.children is None and entry.value is not None}
    cost, notes = None, []
    if kind == "idea_groups" and scalars.get("category"):
        notes.append(f"Kategoria: {scalars['category']}")
    elif kind == "policies" and scalars.get("monarch_power"):
        power = scalars["monarch_power"]
        cost = {"monthly": POLICY_COST, "power": power, "source": "common/defines.lua:664 (POLICY_COST)"}
        notes.append(f"Koszt: {POLICY_COST} pkt {power} miesięcznie, dopóki polityka jest aktywna.")
    elif kind == "advisors" and scalars.get("monarch_power"):
        notes.append(f"Doradca {scalars['monarch_power']}; koszt zależy od poziomu doradcy i modyfikatorów kraju.")
    elif kind == "estate_privileges":
        for key, (label, unit) in PRIVILEGE_NOTES.items():
            if key not in scalars:
                continue
            try:
                value = float(scalars[key])
            except ValueError:
                continue
            if unit == "%":
                notes.append(f"{label}: {'+' if value > 0 else ''}{_number(value * 100)}%")
            elif unit == "land":
                cost = {"land_share": value}
                notes.append(f"{label}: {_number(value)}% ziemi")
            else:
                notes.append(f"{label}: {_number(value)} lat")
    elif kind == "government_reforms":
        level = _reform_levels(str(db_path)).get(symbol)
        if level:
            government, tier, name = level
            notes.append(f"Poziom reform {tier} ({name}) w rządzie {government}")
        if scalars.get("lock_level_when_selected") == "yes":
            notes.append("Wybór blokuje ten poziom reform.")
    return cost, notes


@lru_cache(maxsize=2)
def _reform_levels(db_path):
    """{reform: (government, tier number, level key)} from reform_levels in common/governments."""
    with closing(open_index(db_path)) as db:
        rows = db.execute("SELECT symbol, chunk_id, json_extract(json, '$.text') FROM record "
                          "WHERE family = 'governments' ORDER BY id").fetchall()
    result, tiers = {}, {}
    for government, chunk_id, text in sorted(rows, key=lambda row: (row[0], _chunk_offset(row[1]))):
        for match in LEVEL_PATTERN.finditer(text or ""):
            levels = tiers.setdefault(government, [])
            if match[1] not in levels:
                levels.append(match[1])
            body = re.sub(r"#[^\n]*", "", match[2])
            for reform in body.split():
                result.setdefault(reform, (government, levels.index(match[1]) + 1, match[1]))
    return result


def _compare_options(options):
    """Modifiers common to every option (same value) and per-modifier differences, unconditional only."""
    if len(options) < 2:
        return [], []
    tables = []
    for option in options:
        table = {}
        for entry in option.get("modifiers", []):
            if entry.get("condition") or entry["value"] is True:
                continue
            if entry["key"] in table:
                previous = table[entry["key"]]
                total = previous["value"] + entry["value"]
                table[entry["key"]] = {**previous, "value": round(total, 6),
                                       "shown": _reshow(previous, total)}
            else:
                table[entry["key"]] = entry
        tables.append(table)
    keys = list(dict.fromkeys(key for table in tables for key in table))
    shared, differences = [], []
    for key in keys:
        values = [table.get(key) for table in tables]
        sample = next(item for item in values if item)
        if all(values) and len({item["value"] for item in values}) == 1:
            shared.append({field: sample[field] for field in ("key", "label_pl", "value", "shown")})
            continue
        differences.append({"key": key, "label_pl": sample["label_pl"],
                            "by_option": {option["symbol"]: (item["shown"] if item else None)
                                          for option, item in zip(options, values)}})
    differences.sort(key=lambda item: (-sum(value is not None for value in item["by_option"].values()),
                                       item["key"]))
    return shared, differences


def _reshow(entry, value):
    sign = "+" if value > 0 else ""
    return f"{sign}{_number(value * 100)}%" if entry.get("format") == "%" else f"{sign}{_number(value)}"
