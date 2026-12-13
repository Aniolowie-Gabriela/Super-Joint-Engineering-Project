"""Retrieval-only evaluation of the EU4 index against a Polish golden question set.

No language model is involved: every retriever is a callable
`(db_path, question, limit) -> list[record dict]` and the harness checks whether the
returned records (`document_id`, `chunk_id`, `symbol`, `family`, `title`, ...) match the
expected targets of each golden item.

Target types (all keys present in one target must match the same record):
    {"document_id": ...}   {"chunk_id": ...}   {"source_path": ...}
    {"symbol": ..., "family": ...}             {"family": ...}
    {"title": ..., "family": ...}              {"alias": ..., "family": ...}
`symbol_alias` is a synonym of `alias`. An alias matches the `alias` table, the symbol,
the title or the record's own `aliases` list (case-insensitive). Each target has `grade`
1-3 (3 = ideal source). Targets that resolve to no record in the evaluated index are
unavailable and ignored; an item without any available target, or whose
`requires_family` is missing, is skipped and reported.
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import importlib
import json
import math
from pathlib import Path
import sqlite3
import sys
from time import perf_counter

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

DEFAULT_GOLDEN = HERE / "eval" / "retrieval-golden.json"
DEFAULT_RETRIEVERS = ("search:context",)
CATEGORIES = ("mechanic", "number", "conditions", "unlock_path", "country", "modifier_source",
              "geography", "achievement", "strategy", "script_term", "wiki")
TARGET_KEYS = ("document_id", "chunk_id", "source_path", "symbol", "family", "title", "alias", "symbol_alias")
MAX_LIMIT = 20
# The baseline wiki holds 12 articles; a full import is assumed above this many titles.
WIKI_FULL_MIN_TITLES = 50
PSEUDO_FAMILIES = {"wiki_full"}


def fold(value):
    return str(value or "").strip().casefold()


def load_items(path=DEFAULT_GOLDEN):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data["items"] if isinstance(data, dict) else data


def validate_items(items):
    """Return a list of structural problems in the golden set (empty when valid)."""
    problems = []
    seen = set()
    for index, item in enumerate(items):
        key = item.get("id") or f"#{index}"
        if not item.get("id"):
            problems.append(f"{key}: brak id")
        elif item["id"] in seen:
            problems.append(f"{key}: powtórzone id")
        seen.add(item.get("id"))
        if not str(item.get("question", "")).strip():
            problems.append(f"{key}: brak pytania")
        if item.get("category") not in CATEGORIES:
            problems.append(f"{key}: nieznana kategoria {item.get('category')!r}")
        expected = item.get("expected")
        if not isinstance(expected, list) or not expected:
            problems.append(f"{key}: brak oczekiwanych źródeł")
            continue
        for target in expected:
            keys = [name for name in TARGET_KEYS if name in target]
            if not keys:
                problems.append(f"{key}: cel bez klucza dopasowania {target}")
            if target.get("grade") not in (1, 2, 3):
                problems.append(f"{key}: ocena celu musi wynosić 1–3 {target}")
            if not str(target.get("note", "")).strip():
                problems.append(f"{key}: cel bez uzasadnienia {target}")
    return problems


def requirements(item):
    value = item.get("requires_family") or ()
    return [value] if isinstance(value, str) else list(value)


class Catalog:
    """In-memory index of record identity fields used to resolve golden targets."""

    def __init__(self, db_path):
        self.rows = []
        self.index = {name: {} for name in ("document_id", "chunk_id", "source_path", "symbol", "family", "title")}
        self.aliases = {}
        with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            by_id = {}
            for row_id, chunk, document, symbol, family, payload in db.execute(
                    "SELECT id, chunk_id, document_id, symbol, family, json FROM record"):
                data = json.loads(payload)
                title, source, aliases = data.get("title"), data.get("source_path"), data.get("aliases")
                position = len(self.rows)
                self.rows.append(chunk)
                by_id[row_id] = position
                values = {"document_id": document, "chunk_id": chunk, "source_path": source,
                          "symbol": symbol, "family": family, "title": title}
                for name, value in values.items():
                    if value is not None:
                        self.index[name].setdefault(fold(value), set()).add(position)
                for alias in aliases if isinstance(aliases, list) else ():
                    self.aliases.setdefault(fold(alias), set()).add(position)
            try:
                for alias, row_id in db.execute("SELECT symbol, record_id FROM alias"):
                    if row_id in by_id:
                        self.aliases.setdefault(fold(alias), set()).add(by_id[row_id])
            except sqlite3.OperationalError:
                pass
        self.families = set(self.index["family"])
        wiki_rows = self.index["family"].get("wiki", set())
        self.wiki_titles = len({title for title, positions in self.index["title"].items() if positions & wiki_rows})

    def has_family(self, family):
        if family == "wiki_full":
            return self.wiki_titles >= WIKI_FULL_MIN_TITLES
        return fold(family) in self.families

    def resolve(self, target):
        """Return chunk_ids of all records matching the target."""
        sets = []
        for name in ("document_id", "chunk_id", "source_path", "symbol", "family", "title"):
            if name in target:
                sets.append(self.index[name].get(fold(target[name]), set()))
        alias = target.get("alias", target.get("symbol_alias"))
        if alias is not None:
            key = fold(alias)
            sets.append(self.aliases.get(key, set()) | self.index["symbol"].get(key, set())
                        | self.index["title"].get(key, set()))
        if not sets:
            return set()
        positions = set.intersection(*sets)
        return {self.rows[position] for position in positions}


def target_matches(target, record, resolved):
    """Match a retrieved record against one target, by chunk id or by its identity fields."""
    chunk = record.get("chunk_id")
    if chunk is not None and resolved is not None and chunk in resolved:
        return True
    for name in ("document_id", "chunk_id", "source_path", "symbol", "family", "title"):
        if name in target and fold(record.get(name)) != fold(target[name]):
            return False
    alias = target.get("alias", target.get("symbol_alias"))
    if alias is not None:
        names = {fold(record.get("symbol")), fold(record.get("title"))}
        names.update(fold(value) for value in record.get("aliases") or ())
        if fold(alias) not in names:
            return False
    return any(name in target for name in TARGET_KEYS)


def prepare(item, catalog):
    """Resolve targets of one item. Returns (available targets with chunk sets, skip reason)."""
    missing = [family for family in requirements(item) if not catalog.has_family(family)]
    if missing:
        return [], "brak rodziny: " + ", ".join(missing)
    available = []
    for target in item["expected"]:
        own = target.get("requires_family")
        if own and not catalog.has_family(own):
            continue
        resolved = catalog.resolve(target)
        if resolved:
            available.append((target, resolved))
    if not available:
        return [], "żaden oczekiwany cel nie istnieje w indeksie"
    return available, None


def judge(results, available):
    """Graded relevance of each rank; each target is credited at most once (for nDCG)."""
    consumed = set()
    gains = []
    matched_grades = []
    for record in results:
        hits = [index for index, (target, resolved) in enumerate(available)
                if target_matches(target, record, resolved)]
        matched_grades.append(max((available[index][0]["grade"] for index in hits), default=0))
        fresh = [index for index in hits if index not in consumed]
        if fresh:
            best = max(fresh, key=lambda index: available[index][0]["grade"])
            consumed.add(best)
            gains.append(available[best][0]["grade"])
        else:
            gains.append(0)
    return gains, matched_grades


def dcg(gains):
    return sum((2 ** gain - 1) / math.log2(rank + 2) for rank, gain in enumerate(gains))


def score_item(results, available, k_values):
    gains, grades = judge(results, available)
    top_grade = max(target["grade"] for target, _ in available)
    first = next((rank + 1 for rank, grade in enumerate(grades) if grade > 0), None)
    ideal = next((rank + 1 for rank, grade in enumerate(grades) if grade == top_grade), None)
    ideal_gains = sorted((target["grade"] for target, _ in available), reverse=True)[:10]
    best = dcg(ideal_gains)
    top_targets = [index for index, (target, _) in enumerate(available) if target["grade"] == top_grade]
    recall = {}
    for k in k_values:
        found = {index for index in top_targets
                 if any(target_matches(available[index][0], record, available[index][1]) for record in results[:k])}
        recall[k] = len(found) / len(top_targets)
    return {
        "first_rank": first,
        "ideal_rank": ideal,
        "rr": 1 / first if first else 0.0,
        "ndcg10": dcg(gains[:10]) / best if best else 0.0,
        "hit": {k: bool(first and first <= k) for k in k_values},
        "recall": recall,
        "grades": grades,
    }


def percentile(values, share):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(share * len(ordered)) - 1))]


def summarize(rows, k_values):
    count = len(rows)
    if not count:
        return {"evaluated": 0}
    latencies = [row["latency_ms"] for row in rows]
    summary = {
        "evaluated": count,
        "mrr": sum(row["rr"] for row in rows) / count,
        "ndcg10": sum(row["ndcg10"] for row in rows) / count,
        "latency_p50_ms": percentile(latencies, 0.5),
        "latency_p95_ms": percentile(latencies, 0.95),
        "errors": sum(1 for row in rows if row.get("error")),
    }
    for k in k_values:
        summary[f"hit@{k}"] = sum(row["hit"][k] for row in rows) / count
        summary[f"recall@{k}"] = sum(row["recall"][k] for row in rows) / count
    summary["ideal_hit@3"] = sum(1 for row in rows if row["ideal_rank"] and row["ideal_rank"] <= 3) / count
    return summary


def evaluate(db_path, retriever, items, k_values=(1, 3, 6, 10), limit=None, catalog=None):
    """Run one retriever over golden items and compute retrieval metrics."""
    k_values = tuple(sorted(set(k_values)))
    limit = min(MAX_LIMIT, limit or max(k_values))
    catalog = catalog or Catalog(db_path)
    rows, skipped = [], []
    for item in items:
        available, reason = prepare(item, catalog)
        if reason:
            skipped.append({"id": item["id"], "category": item["category"], "reason": reason})
            continue
        start = perf_counter()
        error = None
        try:
            results = list(retriever(str(db_path), item["question"], limit) or ())
        except Exception as problem:  # a failing query must not stop the evaluation
            results, error = [], f"{type(problem).__name__}: {problem}"
        latency = (perf_counter() - start) * 1000
        scored = score_item(results, available, k_values)
        rows.append({
            "id": item["id"],
            "category": item["category"],
            "question": item["question"],
            "latency_ms": round(latency, 2),
            "error": error,
            "available_targets": len(available),
            "dropped_targets": len(item["expected"]) - len(available),
            "expected_best": next(describe_target(target) for target, _ in
                                  sorted(available, key=lambda pair: -pair[0]["grade"])),
            "top": [
                {"rank": rank + 1, "family": record.get("family"), "symbol": record.get("symbol"),
                 "document_id": record.get("document_id"), "grade": grade}
                for rank, (record, grade) in enumerate(zip(results, scored.pop("grades")))
            ],
            **scored,
        })
    categories = {}
    for category in CATEGORIES:
        subset = [row for row in rows if row["category"] == category]
        if subset or any(entry["category"] == category for entry in skipped):
            categories[category] = summarize(subset, k_values)
            categories[category]["skipped"] = sum(1 for entry in skipped if entry["category"] == category)
    summary = summarize(rows, k_values)
    summary["skipped"] = len(skipped)
    summary["dropped_targets"] = sum(row["dropped_targets"] for row in rows)
    return {"summary": summary, "by_category": categories, "items": rows, "skipped": skipped,
            "k_values": list(k_values), "limit": limit}


def describe_target(target):
    parts = [f"{name}={target[name]}" for name in TARGET_KEYS if name in target]
    return " ".join(parts) + f" (g{target['grade']})"


def load_retriever(spec):
    """Import `module:function`. Returns (callable, None) or (None, reason)."""
    module_name, _, function_name = spec.partition(":")
    if not module_name or not function_name:
        return None, "oczekiwano formatu moduł:funkcja"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name == module_name:
            return None, f"brak modułu {module_name}"
        return None, f"{type(error).__name__}: {error}"
    except Exception as error:
        return None, f"{type(error).__name__}: {error}"
    function = getattr(module, function_name, None)
    if not callable(function):
        return None, f"moduł {module_name} nie ma funkcji {function_name}"
    return adapt(function), None


def adapt(function):
    """Call retrievers positionally; `search.context` and `retrieve.hybrid_context` share this order."""
    def call(db_path, question, limit):
        return function(db_path, question, min(MAX_LIMIT, limit))
    call.__name__ = getattr(function, "__name__", "retriever")
    return call


def semantic_state(db_path):
    folder = Path(db_path).resolve().parent / "semantic"
    return {"folder": str(folder), "manifest": (folder / "manifest.json").is_file()}


def run(db_path, specs, items, k_values=(1, 3, 6, 10), limit=10):
    catalog = Catalog(db_path)
    report = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "db": str(db_path),
        "semantic": semantic_state(db_path),
        "items_total": len(items),
        "families_present": len(catalog.families),
        "wiki_titles": catalog.wiki_titles,
        "retrievers": {},
    }
    for spec in specs:
        retriever, reason = load_retriever(spec)
        if retriever is None:
            report["retrievers"][spec] = {"status": "unavailable", "reason": reason}
            continue
        # Warm caches and lazy imports outside the measured latency.
        try:
            retriever(str(db_path), items[0]["question"], 1)
        except Exception:
            pass
        result = evaluate(db_path, retriever, items, k_values, limit, catalog)
        report["retrievers"][spec] = {"status": "ok", **result}
    return report


def fmt(value, percent=True):
    if value is None:
        return "–"
    return f"{value * 100:.1f}" if percent else f"{value:.0f}"


def markdown(report, worst=15):
    k_values = next((entry["k_values"] for entry in report["retrievers"].values() if entry["status"] == "ok"),
                    [1, 3, 6, 10])
    lines = [
        "# Ewaluacja wyszukiwania (bez LLM)",
        "",
        f"- Indeks: `{report['db']}`",
        f"- Wygenerowano: {report['generated']}",
        f"- Pytania w zbiorze: {report['items_total']}; rodziny w indeksie: {report['families_present']}; "
        f"artykuły wiki: {report['wiki_titles']}",
        f"- Wektory semantyczne: {'tak' if report['semantic']['manifest'] else 'brak'} "
        f"(`{report['semantic']['folder']}`)",
        "",
        "Wartości w procentach. hit@k: pierwsze trafne źródło w top-k. recall@k: odsetek celów z najwyższą "
        "oceną znalezionych w top-k. nDCG@10 z ocenami 1–3, każdy cel liczony raz.",
        "",
        "## Porównanie",
        "",
    ]
    header = ["Retriever", "Ocenione", "Pominięte"] + [f"hit@{k}" for k in k_values] + \
             [f"recall@{k_values[-1]}", "MRR", "nDCG@10", "p50 ms", "p95 ms", "Błędy"]
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "---|" * len(header))
    for spec, entry in report["retrievers"].items():
        if entry["status"] != "ok":
            lines.append(f"| `{spec}` | niedostępny: {entry['reason']} |" + " |" * (len(header) - 2))
            continue
        summary = entry["summary"]
        cells = [f"`{spec}`", str(summary["evaluated"]), str(summary["skipped"])]
        cells += [fmt(summary.get(f"hit@{k}")) for k in k_values]
        cells += [fmt(summary.get(f"recall@{k_values[-1]}")), fmt(summary.get("mrr")), fmt(summary.get("ndcg10")),
                  fmt(summary.get("latency_p50_ms"), False), fmt(summary.get("latency_p95_ms"), False),
                  str(summary.get("errors", 0))]
        lines.append("| " + " | ".join(cells) + " |")
    active = [(spec, entry) for spec, entry in report["retrievers"].items() if entry["status"] == "ok"]
    if active:
        lines += ["", "## Kategorie (hit@3 / MRR / nDCG@10)", ""]
        header = ["Kategoria", "N"] + [f"`{spec}`" for spec, _ in active]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("|" + "---|" * len(header))
        for category in CATEGORIES:
            stats = [entry["by_category"].get(category) for _, entry in active]
            if not any(stats):
                continue
            count = next((stat.get("evaluated", 0) for stat in stats if stat), 0)
            skipped = next((stat.get("skipped", 0) for stat in stats if stat), 0)
            cells = [category, f"{count}" + (f" (+{skipped} pom.)" if skipped else "")]
            for stat in stats:
                if not stat or not stat.get("evaluated"):
                    cells.append("–")
                else:
                    cells.append(f"{fmt(stat['hit@3'])} / {fmt(stat['mrr'])} / {fmt(stat['ndcg10'])}")
            lines.append("| " + " | ".join(cells) + " |")
    for spec, entry in active:
        rows = sorted(entry["items"], key=lambda row: (row["ndcg10"], row["rr"], row["id"]))[:worst]
        lines += ["", f"## {worst} najsłabszych pytań: `{spec}`", "",
                  "| id | kat. | pytanie | 1. trafienie | zwrócone top-3 | oczekiwane |", "|---|---|---|---|---|---|"]
        for row in rows:
            top = "<br>".join(f"{item['family']}:{item['symbol']}" for item in row["top"][:3]) or "(nic)"
            if row.get("error"):
                top = "błąd: " + row["error"]
            question = row["question"].replace("|", "/")
            lines.append(f"| {row['id']} | {row['category']} | {question} | {row['first_rank'] or '–'} | "
                         f"{top} | {row['expected_best'].replace('|', '/')} |")
        skipped = entry["skipped"]
        if skipped:
            lines += ["", f"Pominięte ({len(skipped)}): " + ", ".join(
                f"{item['id']} ({item['reason']})" for item in skipped)]
    return "\n".join(lines) + "\n"


def check(db_path, items):
    """List targets that do not resolve although their family exists (golden-set errors)."""
    catalog = Catalog(db_path)
    report = {"unresolved": [], "pending": [], "skipped_items": []}
    for item in items:
        available, reason = prepare(item, catalog)
        if reason:
            report["skipped_items"].append({"id": item["id"], "reason": reason})
        for target in item["expected"]:
            if catalog.resolve(target):
                continue
            family = target.get("requires_family") or target.get("family")
            pending = (family and not catalog.has_family(family)) or any(
                not catalog.has_family(name) for name in requirements(item))
            entry = {"id": item["id"], "target": describe_target(target)}
            report["pending" if pending else "unresolved"].append(entry)
    return report


def main():
    parser = argparse.ArgumentParser(description="Oceń wyszukiwanie źródeł EU4 na złotym zbiorze pytań.")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--golden", default=DEFAULT_GOLDEN, type=Path)
    parser.add_argument("--retriever", action="append", help="moduł:funkcja (można podać wiele razy)")
    parser.add_argument("--limit", default=10, type=int)
    parser.add_argument("--category", action="append", choices=CATEGORIES)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    parser.add_argument("--check", action="store_true", help="tylko sprawdź, czy cele istnieją w indeksie")
    args = parser.parse_args()
    items = load_items(args.golden)
    problems = validate_items(items)
    if problems:
        parser.exit(2, "Błędy w zbiorze pytań:\n" + "\n".join(problems) + "\n")
    if args.category:
        items = [item for item in items if item["category"] in args.category]
    if not items:
        parser.exit(2, "Brak pytań do oceny.\n")
    if not 1 <= args.limit <= MAX_LIMIT:
        parser.exit(2, f"Limit musi wynosić od 1 do {MAX_LIMIT}.\n")
    if args.check:
        print(json.dumps(check(args.db, items), ensure_ascii=False, indent=2))
        return
    k_values = tuple(k for k in (1, 3, 6, 10) if k <= args.limit) or (args.limit,)
    report = run(args.db, args.retriever or list(DEFAULT_RETRIEVERS), items, k_values, args.limit)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    if args.markdown:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(markdown(report), encoding="utf-8")
    for spec, entry in report["retrievers"].items():
        if entry["status"] != "ok":
            print(f"{spec}: niedostępny ({entry['reason']})")
            continue
        summary = entry["summary"]
        metrics = " ".join(f"hit@{k}={summary[f'hit@{k}']:.3f}" for k in k_values)
        print(f"{spec}: ocenione={summary['evaluated']} pominięte={summary['skipped']} {metrics} "
              f"MRR={summary['mrr']:.3f} nDCG@10={summary['ndcg10']:.3f} "
              f"p50={summary['latency_p50_ms']:.0f}ms p95={summary['latency_p95_ms']:.0f}ms")


if __name__ == "__main__":
    main()
