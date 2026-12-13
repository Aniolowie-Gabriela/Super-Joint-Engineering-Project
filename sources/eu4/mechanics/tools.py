"""Read-only tool functions over the EU4 index for MCP and other clients.

Each function opens the index read-only and returns plain JSON-serialisable data. When the table an
extension builds is missing (an index built with --no-extensions or --shared-only), the function says so
instead of failing.
"""

import json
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
