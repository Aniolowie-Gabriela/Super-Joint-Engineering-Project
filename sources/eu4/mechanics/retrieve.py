"""Hybrid retrieval for the EU4 assistant.

Pipeline (each stage is optional and degrades gracefully when its data is missing):

1. Intent: rule-based classification of the Polish question into intents with family priors.
2. Query understanding: Polish→English terms from `lexicon_pl`, explicit identifiers, n-gram entity linking
   against `alias` and `record.symbol`.
3. Candidate generators, each a ranked list of record ids:
   legacy cascade from `search.context`, exact entities, BM25 over the Polish question, BM25 over English
   terms, BM25 restricted to intent families, dense E5 neighbours, and specialised indexes
   (modifier sources, provinces). A second stage expands the best seeds through the reference graph.
4. Weighted Reciprocal Rank Fusion at document level, multiplied by intent/family priors.
5. Maximal Marginal Relevance to avoid near-duplicate sources, then `search.for_context` for output.

`hybrid_context(db_path, question, limit)` returns the same record shape as `search.context` with an
extra `retrieval` field describing why each record was chosen.
"""

import argparse
from functools import lru_cache
import json
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import search
from search import STOP_WORDS, for_context, normalize, open_index

try:
    import lexicon_pl
except ImportError:  # the lexicon is optional
    lexicon_pl = None

RRF_K = 60
GRAPH_FOR_ALL = False  # expand every question through the reference graph, not only conditions/unlocks
INTENT_FTS_ANY = True  # OR (broad) instead of AND (precise) over Polish words in the intent-family search
ENGLISH_IN_BODY = True  # match English lexicon terms in the text body too, not only titles and symbols
MMR_LAMBDA = 0.78
GENERATOR_WEIGHTS = {
    "legacy": 2.2,
    "title": 1.2,
    "country": 1.3,
    "entity": 1.15,
    "intent_fts": 0.8,
    "fts_en": 0.85,
    "fts_pl": 0.4,
    "dense": 0.75,
    "special": 1.25,
    "graph": 0.45,
}
WORD = re.compile(r"[\w]+")

# (pattern over normalised question, intent, {family: prior})
INTENTS = (
    (r"osiagniec|osiagnie|achiev|acziw", "achievement", {"achievements": 0.9, "wiki": 0.2}),
    (r"warunk|wymag|dlaczego nie (?:moge|moz|da)|nie moge|nie moz|co musze|requirement|\btrigger",
     "conditions", {"missions": 0.35, "decisions": 0.35, "mission_series": 0.3, "events": 0.15,
                    "script_terms": 0.1}),
    (r"jak (?:uformowa|utworzy|odblokowa|zdoby|dosta|uzyska)|formowa|odblok|unlock",
     "unlock_path", {"decisions": 0.4, "mission_series": 0.35, "missions": 0.3, "government_reforms": 0.15}),
    (r"(?:skad|gdzie|jak|czym) .{0,40}(?:wiecej|wieksz|zwieksz|zmniejsz|mniej|obniz|podnies|dostac|wziac|bonus)"
     r"|zrodl\w* (?:modyfik|bonus)|co daje (?:\+|-)",
     "modifier_source", {"modifier_sources": 0.8, "ideas": 0.2, "policies": 0.2, "government_reforms": 0.15,
                         "estate_privileges": 0.1}),
    (r"granicz|sasiad|gdzie (?:lezy|jest)|lezy w|w ktorym (?:regionie|obszarze|wezle)|\bobszar\w* |\bregion\w* "
     r"|wezl\w* handl\w* (?:jest|lezy|nalezy)|ciesnin|droga (?:z|do|lad)",
     "geography", {"provinces": 0.7, "map_areas": 0.5, "history": 0.2, "tradenodes": 0.15}),
    (r"co (?:znaczy|oznacza)|\bscope\b|zakres skrypt|efekt skrypt|komend\w* skrypt",
     "script_term", {"script_terms": 0.8}),
    (r"jak grac|strategi|porad|od czego zacz|co (?:robic|zrobic) (?:na|w) (?:start|pocz)|otwarci|opening|build",
     "strategy", {"strategy_notes": 0.6, "checked_rules": 0.3, "wiki": 0.2}),
    (r"\bile\b|koszt|wartosc|procent|o ile|jak (?:duz|wiel)|maksym|minim|limit",
     "number", {"checked_rules": 0.25, "defines": 0.3, "static_modifiers": 0.2, "modifier_sources": 0.15,
                "buildings": 0.15, "prices": 0.2}),
    (r"jak dziala|po co|co daje|czym jest|co to jest|na czym polega|wyjasn|objasn|how does",
     "mechanic", {"checked_rules": 0.35, "wiki": 0.35, "strategy_notes": 0.05}),
)
# Derived families carry Polish aliases ("inflacja", "rdzeń"), so exact matches pull them up for any question
# that names the concept. Outside their own intent they should support, not lead.
OFF_INTENT_PRIORS = {"modifier_sources": -0.55, "provinces": -0.35, "map_areas": -0.35, "script_terms": -0.35,
                     "achievements": -0.3, "game_tooltips": -0.15, "customizable_localization": -0.3,
                     "province_names": -0.3}
SPECIAL_FAMILIES = ("modifier_sources", "provinces", "achievements", "mission_series", "script_terms")


def has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None


def families_in_index(db):
    return {row[0] for row in db.execute("SELECT DISTINCT family FROM record")}


def classify(question):
    """Return intents with merged family priors. More than one intent can apply."""
    text = normalize(question)
    intents, priors = [], {}
    for pattern, intent, families in INTENTS:
        if re.search(pattern, text):
            intents.append(intent)
            for family, prior in families.items():
                priors[family] = max(priors.get(family, 0.0), prior)
    return intents or ["general"], priors


def lexicon_terms(question):
    if lexicon_pl is None:
        return [], [], []
    try:
        entries = lexicon_pl.expand(question)
    except Exception:  # noqa: BLE001 - a lexicon problem must not break retrieval
        return [], [], []
    terms = list(dict.fromkeys(entry["en"] for entry in entries if entry.get("en")))
    symbols = list(dict.fromkeys(symbol for entry in entries for symbol in entry.get("symbols", ())))
    families = list(dict.fromkeys(family for entry in entries for family in entry.get("families", ())))
    return terms, symbols, families


def quoted(term):
    words = WORD.findall(term)
    return '"' + " ".join(words) + '"' if words else ""


def fts(db, query, limit, family=None, families=None):
    if not query:
        return []
    sql = ("SELECT record.id FROM lookup JOIN record ON lookup.rowid = record.id WHERE lookup MATCH ? ")
    params = [query]
    if family:
        sql += "AND record.family = ? "
        params.append(family)
    elif families:
        sql += f"AND record.family IN ({','.join('?' for _ in families)}) "
        params.extend(families)
    sql += "ORDER BY bm25(lookup, 8, 5, 0.5, 1) LIMIT ?"
    params.append(limit)
    try:
        return [row[0] for row in db.execute(sql, params)]
    except sqlite3.OperationalError:
        return []


QUESTION_WORDS = frozenset("jakie jaki jaka jak gdzie skad kiedy dlaczego czemu ile czy mozna moge musze "
                           "warto lepiej mam mnie mojego moja moj sobie bardzo daje dziala".split())


def polish_terms(question):
    """Distinctive Polish words as FTS prefix terms; endings are trimmed so inflected forms match."""
    words = []
    for word in WORD.findall(normalize(question)):
        if len(word) <= 2 or word in STOP_WORDS or word in QUESTION_WORDS:
            continue
        stem = search.MORPH_END.sub("", word) if len(word) > 5 else word
        words.append(f'"{stem}"*' if len(stem) >= 4 else f'"{word}"')
    return list(dict.fromkeys(words[:24]))


def polish_query(question):
    return " OR ".join(polish_terms(question))


def fts_polish(db, question, limit):
    """Conjunction of the distinctive words first, then pairs, then any word: precise before broad."""
    terms = polish_terms(question)
    ranked = []
    if len(terms) >= 2:
        ranked += fts(db, " AND ".join(terms[:5]), limit)
        if len(ranked) < limit // 2:
            pairs = [f"({a} AND {b})" for i, a in enumerate(terms[:5]) for b in terms[i + 1:5]]
            ranked += fts(db, " OR ".join(pairs), limit)
    if len(ranked) < limit // 2:
        ranked += fts(db, " OR ".join(terms), limit)
    return list(dict.fromkeys(ranked))[:limit]


def ngrams(question, longest=4):
    tokens = WORD.findall(question)
    for size in range(min(longest, len(tokens)), 0, -1):
        for start in range(len(tokens) - size + 1):
            yield " ".join(tokens[start:start + size])


def entity_ids(db, question, terms, symbols):
    """Exact matches of identifiers, English terms and question n-grams on symbols and aliases."""
    candidates = list(symbols) + list(search.explicit_symbols(question))
    for term in terms:
        candidates += [term, term.replace(" ", "_")]
    candidates += [gram for gram in ngrams(question)
                   if (len(gram) >= 4 or (len(gram) >= 2 and gram.isupper())) and normalize(gram) not in STOP_WORDS]
    ranked, seen = [], set()
    for candidate in dict.fromkeys(candidates):
        rows = db.execute(
            "SELECT id FROM record WHERE symbol = ? UNION "
            "SELECT record_id FROM alias WHERE symbol = ? LIMIT 12", (candidate, candidate)).fetchall()
        for (row_id,) in rows:
            if row_id not in seen:
                seen.add(row_id)
                ranked.append(row_id)
        if len(ranked) >= 60:
            break
    return ranked


def title_ids(db, question):
    """Names typed in the question ("One Faith", "Je maintiendrai") matched as phrases in titles."""
    ranked = []
    for gram in ngrams(question, 5):
        words = WORD.findall(gram)
        if len(words) < 2 or all(normalize(word) in STOP_WORDS or normalize(word) in QUESTION_WORDS
                                 for word in words):
            continue
        ranked += fts(db, "title : " + quoted(gram), 8)
        if len(ranked) >= 30:
            break
    return ranked


COUNTRY_CUES = (
    (r"ide[ia]|national idea|ideas", ("{tag}_ideas",), ("ideas",)),
    (r"misj|drzew|mission", (), ("mission_series", "missions")),
    (r"decyzj|decision|formowa|uformowa|utworz", (), ("decisions",)),
    (r"wydarz|event", (), ("events",)),
    (r"reform|ustroj|rzad", (), ("government_reforms",)),
)


def country_tags(question):
    tags = re.findall(r"\b([A-Z]{3})\b", question)
    if lexicon_pl is not None:
        try:
            tags += list(lexicon_pl.tags_for(question))
        except Exception:  # noqa: BLE001
            pass
    return list(dict.fromkeys(tags))


def country_ids(db, question, available):
    """Country-specific content: <TAG>_ideas, mission series and decisions whose conditions name the tag."""
    tags = country_tags(question)
    if not tags:
        return []
    text = normalize(question)
    ranked = []
    for tag in tags[:2]:
        if not db.execute("SELECT 1 FROM record WHERE symbol = ? AND family = 'country_tags' LIMIT 1",
                          (tag,)).fetchone():
            continue
        for pattern, symbols, families in COUNTRY_CUES:
            if not re.search(pattern, text):
                continue
            for symbol in symbols:
                ranked += [row[0] for row in db.execute(
                    "SELECT id FROM record WHERE symbol = ? ORDER BY id LIMIT 3", (symbol.format(tag=tag),))]
            for family in families:
                if family not in available:
                    continue
                if family == "mission_series":
                    ranked += fts(db, f'title : "{tag}"', 12, family=family)
                else:
                    ranked += fts(db, f'"{tag}"', 12, family=family)
    return list(dict.fromkeys(ranked))


def ids_for_chunks(db, chunk_ids):
    result = []
    for chunk_id in chunk_ids:
        row = db.execute("SELECT id FROM record WHERE chunk_id = ?", (chunk_id,)).fetchone()
        if row:
            result.append(row[0])
    return result


def dense_ids(db_path, question, terms):
    if not (Path(db_path).resolve().parent / "semantic/manifest.json").is_file():
        return []
    try:
        from semantic import neighbors
        return [row_id for row_id, _ in neighbors(db_path, question, terms, limit=40)]
    except Exception:  # noqa: BLE001 - stale or missing vectors only disable this generator
        return []


@lru_cache(maxsize=4)
def province_names(db_path):
    """Folded province name → id, land provinces first; built once per index."""
    import extract_map
    names = {}
    with closing(open_index(db_path)) as db:
        rows = db.execute("SELECT id, name, definition_name, kind FROM province ORDER BY kind != 'land', id")
        for number, name, other, _ in rows:
            for item in (name, other):
                if item:
                    names.setdefault(extract_map.fold(item), number)
    return names


def mentioned_provinces(db_path, question):
    names = province_names(str(db_path))
    found = []
    for gram in ngrams(question, 3):
        if len(gram) < 4 or normalize(gram) in STOP_WORDS:
            continue
        folded = normalize(gram)
        for variant in (folded, search.MORPH_END.sub("", folded)):
            if len(variant) >= 4 and variant in names and names[variant] not in found:
                found.append(names[variant])
                break
    return found


def special_ids(db_path, db, question, intents, terms, available):
    """Ask specialised indexes built by extensions."""
    ranked = []
    if "modifier_source" in intents and "modifier_sources" in available:
        try:
            import modifiers_index
            for phrase in [question] + list(terms):
                key = modifiers_index.resolve(db, phrase)
                if key:
                    ranked += [row[0] for row in db.execute(
                        "SELECT id FROM record WHERE family = 'modifier_sources' AND symbol = ? ORDER BY id", (key,))]
                    break
        except Exception:  # noqa: BLE001
            pass
        for term in terms:
            ranked += fts(db, quoted(term), 3, family="modifier_sources")
    if "geography" in intents and "provinces" in available:
        try:
            for province in mentioned_provinces(db_path, question)[:3]:
                ranked += [row[0] for row in db.execute(
                    "SELECT id FROM record WHERE family = 'provinces' AND symbol = ?", (f"PROV{province}",))]
        except Exception:  # noqa: BLE001
            pass
    for family in SPECIAL_FAMILIES:
        if family in available and family not in ("modifier_sources", "provinces"):
            if (family == "achievements" and "achievement" in intents) or \
               (family == "script_terms" and "script_term" in intents) or \
               (family == "mission_series" and {"conditions", "unlock_path"} & set(intents)):
                phrases = [quoted(term) for term in terms[:6]] + [quoted(gram) for gram in ngrams(question, 3)
                                                                  if len(WORD.findall(gram)) >= 2][:12]
                query = " OR ".join(filter(None, phrases))
                ranked += fts(db, "{title symbol} : (" + query + ")" if query else "", 8, family=family)
    return list(dict.fromkeys(ranked))


def graph_ids(db, seeds):
    if not seeds or not has_table(db, "edge"):
        return []
    try:
        import ref_graph
        expanded = ref_graph.expand(db, seeds, max_hops=2, limit=12, max_nodes=1200)
    except Exception:  # noqa: BLE001
        return []
    return [item[0] for item in expanded if item[0] not in seeds]


def load(db, row_id, cache):
    if row_id not in cache:
        row = db.execute("SELECT json FROM record WHERE id = ?", (row_id,)).fetchone()
        cache[row_id] = json.loads(row[0]) if row else None
    return cache[row_id]


def fuse(db, rankings, priors, cache):
    """Weighted RRF on documents; the best-ranked chunk represents its document."""
    documents = {}
    for name, ids in rankings.items():
        weight = GENERATOR_WEIGHTS.get(name, 0.5)
        for rank, row_id in enumerate(ids, start=1):
            record = load(db, row_id, cache)
            if record is None:
                continue
            entry = documents.setdefault(record["document_id"], {"score": 0.0, "best": (rank, row_id),
                                                                 "sources": {}})
            entry["score"] += weight / (RRF_K + rank)
            entry["sources"].setdefault(name, rank)
            if rank < entry["best"][0]:
                entry["best"] = (rank, row_id)
    for document, entry in documents.items():
        record = load(db, entry["best"][1], cache)
        factor = 1.0 + priors.get(record["family"], OFF_INTENT_PRIORS.get(record["family"], 0.0))
        if record.get("stale"):
            factor *= 0.8
        if record["source_type"] == "checked_game_rule":
            factor *= 1.08
        # Agreement of independent generators is the strongest relevance signal.
        factor *= 1.0 + 0.06 * (len(entry["sources"]) - 1)
        entry["score"] *= factor
    return documents


def token_set(record):
    return set(WORD.findall(normalize(record["title"] + " " + record["text"][:700]))) - STOP_WORDS


def mmr(documents, cache, db, limit):
    ordered = sorted(documents.values(), key=lambda entry: entry["score"], reverse=True)[: limit * 6]
    if not ordered:
        return []
    top = ordered[0]["score"]
    pool = [(entry, load(db, entry["best"][1], cache)) for entry in ordered]
    tokens = {id(entry): token_set(record) for entry, record in pool}
    chosen = []
    while pool and len(chosen) < limit:
        best, best_value = None, None
        for entry, record in pool:
            similarity = 0.0
            for picked, picked_record in chosen:
                a, b = tokens[id(entry)], tokens[id(picked)]
                jaccard = len(a & b) / max(1, len(a | b))
                if record["source_path"] == picked_record["source_path"] and record["family"] == picked_record["family"]:
                    jaccard += 0.15
                similarity = max(similarity, jaccard)
            value = MMR_LAMBDA * entry["score"] / top - (1 - MMR_LAMBDA) * similarity
            if best_value is None or value > best_value:
                best, best_value = (entry, record), value
        chosen.append(best)
        pool.remove(best)
    return chosen


def pin_legacy_first(chosen, documents, rankings, cache, db):
    """Keep the cascade's first answer first unless independent generators agree on another document.

    The cascade's top-1 is precise on the question types it was tuned for; fusion mostly helps ranks 2-10.
    """
    legacy = rankings.get("legacy")
    if not legacy or not chosen:
        return chosen
    first = load(db, legacy[0], cache)
    entry = documents.get(first["document_id"]) if first else None
    if entry is None:
        return chosen
    leader = chosen[0][0]
    strong = {name for name in leader["sources"] if name in ("entity", "title", "country", "special")}
    if leader is entry or (len(leader["sources"]) >= 3 and strong and "legacy" not in leader["sources"]):
        return chosen
    rest = [item for item in chosen if item[0] is not entry]
    return [(entry, load(db, entry["best"][1], cache))] + rest[: len(chosen) - 1]


def formatted(db, record, original):
    # Atlas-line search.py takes `original` (raw text without added context); older versions do not.
    return for_context(db, record, original=True) if original else for_context(db, record)


def candidates(db_path, question, limit=6, extra_terms=(), original=False):
    """Run all generators and return (fused documents, diagnostics, cache) without formatting."""
    started = time.perf_counter()
    intents, priors = classify(question)
    terms, symbols, lex_families = lexicon_terms(question)
    terms = list(dict.fromkeys(list(extra_terms) + terms))[:12]
    for family in lex_families:
        priors[family] = max(priors.get(family, 0.0), 0.15)
    rankings, timings = {}, {}
    cache = {}
    with closing(open_index(db_path)) as db:
        available = families_in_index(db)

        def timed(name, function):
            begin = time.perf_counter()
            try:
                ids = function()
            except Exception:  # noqa: BLE001 - one generator failing never loses the others
                ids = []
            timings[name] = round((time.perf_counter() - begin) * 1000, 1)
            if ids:
                rankings[name] = list(dict.fromkeys(ids))

        # The tuned cascade gets only caller-supplied terms: lexicon terms there fill slots with guesses.
        timed("legacy", lambda: ids_for_chunks(db, [item["chunk_id"] for item in search.context(
            db_path, question, limit=min(20, max(10, limit * 2)), extra_terms=tuple(extra_terms))]))
        timed("entity", lambda: entity_ids(db, question, terms, symbols))
        timed("title", lambda: title_ids(db, question))
        timed("country", lambda: country_ids(db, question, available))
        timed("fts_pl", lambda: fts_polish(db, question, 40))
        # English terms are matched in titles and symbols: body matches of common words are slow and noisy.
        english = " OR ".join(filter(None, (quoted(term) for term in terms)))
        timed("fts_en", lambda: fts(db, (english if ENGLISH_IN_BODY else "{title symbol} : (" + english + ")")
                                    if english else "", 40))
        intent_families = [family for family, prior in sorted(priors.items(), key=lambda item: -item[1])
                           if family in available][:4]
        timed("intent_fts", lambda: fts(db, " OR ".join(filter(None, [(" OR " if INTENT_FTS_ANY else " AND ").join(polish_terms(question)[:4])] +
                                                              ["{title symbol} : " + quoted(term) for term in terms])),
                                        30, families=intent_families))
        timed("dense", lambda: dense_ids(db_path, question, terms))
        timed("special", lambda: special_ids(db_path, db, question, intents, terms, available))
        first = fuse(db, rankings, priors, cache)
        seeds = [entry["best"][1] for entry in sorted(first.values(), key=lambda e: -e["score"])[:5]]
        if GRAPH_FOR_ALL or {"conditions", "unlock_path"} & set(intents):
            timed("graph", lambda: graph_ids(db, seeds[:3]))
        documents = fuse(db, rankings, priors, cache) if "graph" in rankings else first
        chosen = pin_legacy_first(mmr(documents, cache, db, limit), documents, rankings, cache, db)
        results = []
        for entry, record in chosen:
            item = formatted(db, record, original)
            item["retrieval"] = {"score": round(entry["score"], 5), "sources": entry["sources"]}
            results.append(item)
    diagnostics = {"intents": intents, "priors": priors, "terms": terms, "lexicon_symbols": symbols[:12],
                   "generators": {name: len(ids) for name, ids in rankings.items()},
                   "timings_ms": timings, "total_ms": round((time.perf_counter() - started) * 1000, 1)}
    return results, diagnostics


def hybrid_context(db_path, question, limit=6, extra_terms=(), original=False):
    question = question.strip()
    if not question or len(question) > 1200:
        raise ValueError("Wpisz pytanie o EU4 o długości do 1200 znaków.")
    if not isinstance(limit, int) or not 1 <= limit <= 20:
        raise ValueError("Liczba źródeł musi wynosić od 1 do 20.")
    results, _ = candidates(db_path, question, limit, extra_terms, original)
    return results


def explain(db_path, question, limit=6):
    results, diagnostics = candidates(db_path, question, limit)
    return {"diagnostics": diagnostics,
            "results": [{"chunk_id": item["chunk_id"], "family": item["family"], "symbol": item["symbol"],
                         "title": item["title"], **item["retrieval"]} for item in results]}


def main():
    parser = argparse.ArgumentParser(description="Hybrydowe wyszukiwanie źródeł EU4 z diagnostyką.")
    parser.add_argument("question")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=6)
    args = parser.parse_args()
    print(json.dumps(explain(args.db, args.question, args.limit), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
