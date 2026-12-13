import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import sqlite3
import tempfile
import unittest

import eval_retrieval as ev

REPO = Path(__file__).resolve().parents[4]
BASELINE = REPO / "outputs/eu4-gameplay/baseline/knowledge.sqlite3"

RECORDS = [
    {"chunk_id": "rule:a", "document_id": "rule:a", "symbol": "a", "family": "checked_rules", "title": "Karta A"},
    {"chunk_id": "game:x.txt:POL_ideas:1", "document_id": "game:x.txt:POL_ideas", "symbol": "POL_ideas",
     "family": "ideas", "title": "Polish Ideas", "source_path": "common/ideas/00_country_ideas.txt"},
    {"chunk_id": "game:x.txt:POL_ideas:2", "document_id": "game:x.txt:POL_ideas", "symbol": "POL_ideas",
     "family": "ideas", "title": "Polish Ideas", "source_path": "common/ideas/00_country_ideas.txt"},
    {"chunk_id": "wiki:1", "document_id": "wiki:1", "symbol": "Trade", "family": "wiki", "title": "Trade"},
    {"chunk_id": "prov:43", "document_id": "prov:43", "symbol": "43", "family": "provinces", "title": "Gdańsk",
     "aliases": ["Danzig"]},
    {"chunk_id": "note:1", "document_id": "eu4:video", "symbol": "video", "family": "strategy_notes", "title": "Rada"},
]


def build_db(folder, records=RECORDS, aliases=()):
    path = Path(folder) / "knowledge.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE record(id INTEGER PRIMARY KEY, chunk_id TEXT UNIQUE, symbol TEXT COLLATE NOCASE, "
               "document_id TEXT, family TEXT, json TEXT)")
    db.execute("CREATE TABLE alias(symbol TEXT COLLATE NOCASE, record_id INTEGER)")
    for record in records:
        db.execute("INSERT INTO record(chunk_id, symbol, document_id, family, json) VALUES (?,?,?,?,?)",
                   (record["chunk_id"], record["symbol"], record["document_id"], record["family"],
                    json.dumps(record)))
    for name, chunk in aliases:
        row = db.execute("SELECT id FROM record WHERE chunk_id = ?", (chunk,)).fetchone()
        db.execute("INSERT INTO alias VALUES (?, ?)", (name, row[0]))
    db.commit()
    db.close()
    return path


def item(item_id, expected, category="country", requires=None):
    data = {"id": item_id, "question": "pytanie " + item_id, "category": category, "expected": expected}
    if requires:
        data["requires_family"] = requires
    return data


def target(grade=3, **keys):
    return {**keys, "grade": grade, "note": "test"}


class FixtureCase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.db = build_db(self.folder.name, aliases=[("Polskie idee", "game:x.txt:POL_ideas:1")])
        self.catalog = ev.Catalog(self.db)

    def tearDown(self):
        self.folder.cleanup()


class TargetTests(FixtureCase):
    def test_resolve_types(self):
        cases = {
            "document_id": ({"document_id": "game:x.txt:POL_ideas"}, 2),
            "chunk_id": ({"chunk_id": "rule:a"}, 1),
            "symbol_family": ({"symbol": "pol_ideas", "family": "ideas"}, 2),
            "wrong_family": ({"symbol": "POL_ideas", "family": "missions"}, 0),
            "family": ({"family": "wiki"}, 1),
            "title": ({"title": "trade", "family": "wiki"}, 1),
            "source_path": ({"source_path": "common/ideas/00_country_ideas.txt"}, 2),
            "record_alias": ({"family": "provinces", "symbol_alias": "Danzig"}, 1),
            "table_alias": ({"alias": "polskie idee"}, 1),
            "title_alias": ({"family": "provinces", "alias": "gdańsk"}, 1),
        }
        for name, (keys, count) in cases.items():
            with self.subTest(name):
                self.assertEqual(len(self.catalog.resolve(keys)), count)

    def test_match_falls_back_to_fields(self):
        record = {"chunk_id": "unknown", "document_id": "d", "symbol": "Discipline", "family": "modifier_sources"}
        self.assertTrue(ev.target_matches({"symbol": "discipline", "family": "modifier_sources"}, record, set()))
        self.assertFalse(ev.target_matches({"symbol": "discipline", "family": "ideas"}, record, set()))

    def test_requirements_and_skips(self):
        available, reason = ev.prepare(item("a", [target(family="script_terms", symbol="x")]), self.catalog)
        self.assertEqual(available, [])
        self.assertIn("żaden", reason)
        _, reason = ev.prepare(item("b", [target(chunk_id="rule:a")], requires="script_terms"), self.catalog)
        self.assertIn("script_terms", reason)
        _, reason = ev.prepare(item("c", [target(chunk_id="rule:a")], requires="wiki_full"), self.catalog)
        self.assertIn("wiki_full", reason)
        available, reason = ev.prepare(item("d", [target(chunk_id="rule:a"),
                                                  target(family="mission_series", symbol="s")]), self.catalog)
        self.assertIsNone(reason)
        self.assertEqual(len(available), 1)


class MetricTests(FixtureCase):
    def run_eval(self, items, results_by_question):
        def retriever(db_path, question, limit):
            self.assertLessEqual(limit, ev.MAX_LIMIT)
            return results_by_question[question][:limit]
        return ev.evaluate(self.db, retriever, items, k_values=(1, 3), catalog=self.catalog)

    def test_ranks_and_metrics(self):
        records = {record["chunk_id"]: record for record in RECORDS}
        items = [
            item("first", [target(3, symbol="POL_ideas", family="ideas"), target(1, family="strategy_notes")]),
            item("second", [target(3, chunk_id="rule:a")], category="mechanic"),
            item("missing", [target(3, chunk_id="wiki:1")], category="wiki"),
        ]
        results = {
            "pytanie first": [records["game:x.txt:POL_ideas:1"], records["game:x.txt:POL_ideas:2"],
                              records["note:1"]],
            "pytanie second": [records["note:1"], records["rule:a"]],
            "pytanie missing": [records["note:1"]],
        }
        report = self.run_eval(items, results)
        rows = {row["id"]: row for row in report["items"]}
        self.assertEqual(rows["first"]["first_rank"], 1)
        self.assertEqual(rows["second"]["first_rank"], 2)
        self.assertIsNone(rows["missing"]["first_rank"])
        # Both POL_ideas chunks match, but the target is credited once; the note gains at rank 3.
        self.assertEqual([entry["grade"] for entry in rows["first"]["top"]], [3, 3, 1])
        ideal = ev.dcg([3, 1])
        self.assertAlmostEqual(rows["first"]["ndcg10"], ev.dcg([3, 0, 1]) / ideal)
        summary = report["summary"]
        self.assertAlmostEqual(summary["mrr"], (1 + 0.5 + 0) / 3)
        self.assertAlmostEqual(summary["hit@1"], 1 / 3)
        self.assertAlmostEqual(summary["hit@3"], 2 / 3)
        self.assertEqual(report["by_category"]["wiki"]["evaluated"], 1)
        self.assertIsNotNone(summary["latency_p95_ms"])

    def test_retriever_errors_are_recorded(self):
        def broken(db_path, question, limit):
            raise ValueError("zepsute")
        report = ev.evaluate(self.db, broken, [item("x", [target(chunk_id="rule:a")])], catalog=self.catalog)
        self.assertEqual(report["summary"]["errors"], 1)
        self.assertEqual(report["summary"]["mrr"], 0)

    def test_ndcg_bounded_with_repeated_family_target(self):
        records = [r for r in RECORDS if r["family"] in ("ideas", "strategy_notes")] * 3
        report = self.run_eval([item("f", [target(1, family="ideas")])], {"pytanie f": records})
        self.assertAlmostEqual(report["items"][0]["ndcg10"], 1.0)


class RunnerTests(FixtureCase):
    def test_missing_retriever_is_reported(self):
        retriever, reason = ev.load_retriever("no_such_module_xyz:hybrid_context")
        self.assertIsNone(retriever)
        self.assertIn("no_such_module_xyz", reason)
        self.assertIsNone(ev.load_retriever("eval_retrieval:missing_function")[0])
        self.assertIsNone(ev.load_retriever("bad-spec")[0])

    def test_run_and_markdown(self):
        module = type(sys)("fake_retriever_for_eval")
        module.context = lambda db_path, question, limit: [RECORDS[0]]
        sys.modules[module.__name__] = module
        try:
            items = [item("x", [target(chunk_id="rule:a")], category="mechanic"),
                     item("y", [target(family="provinces", alias="Danzig")], category="geography")]
            report = ev.run(self.db, ["fake_retriever_for_eval:context", "absent_module_xyz:hybrid_context"], items)
        finally:
            del sys.modules[module.__name__]
        self.assertEqual(report["retrievers"]["absent_module_xyz:hybrid_context"]["status"], "unavailable")
        entry = report["retrievers"]["fake_retriever_for_eval:context"]
        self.assertEqual(entry["summary"]["hit@1"], 0.5)
        text = ev.markdown(report)
        self.assertIn("| `fake_retriever_for_eval:context` | 2 | 0 |", text)
        self.assertIn("niedostępny", text)
        self.assertIn("najsłabszych", text)
        json.dumps(report)

    def test_check_flags_unresolved_targets(self):
        items = [item("x", [target(symbol="nonexistent", family="ideas"), target(family="script_terms", symbol="q")])]
        result = ev.check(self.db, items)
        self.assertEqual([entry["id"] for entry in result["unresolved"]], ["x"])
        self.assertEqual(len(result["pending"]), 1)


class GoldenSetTests(unittest.TestCase):
    def test_golden_set_is_valid(self):
        items = ev.load_items()
        self.assertEqual(ev.validate_items(items), [])
        self.assertGreaterEqual(len(items), 100)
        categories = {entry["category"] for entry in items}
        self.assertEqual(categories, set(ev.CATEGORIES))
        for category in ev.CATEGORIES:
            self.assertGreaterEqual(sum(entry["category"] == category for entry in items), 8, category)

    def test_validation_reports_problems(self):
        problems = ev.validate_items([
            {"id": "a", "question": "q", "category": "nope", "expected": [{"grade": 4}]},
            {"id": "a", "question": "", "category": "wiki", "expected": []},
        ])
        self.assertTrue(any("kategoria" in problem for problem in problems))
        self.assertTrue(any("powtórzone" in problem for problem in problems))
        self.assertTrue(any("1–3" in problem for problem in problems))
        self.assertTrue(any("brak oczekiwanych" in problem for problem in problems))


@unittest.skipUnless(BASELINE.is_file(), "brak bazowego indeksu")
class BaselineTests(unittest.TestCase):
    def test_baseline_targets_resolve(self):
        result = ev.check(BASELINE, ev.load_items())
        self.assertEqual(result["unresolved"], [])


if __name__ == "__main__":
    unittest.main()
