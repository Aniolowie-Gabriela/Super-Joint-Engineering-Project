import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing

import build_index
import extensions
import retrieve


def record(chunk_id, family, symbol, title, text, **extra):
    return {"chunk_id": chunk_id, "document_id": chunk_id, "title": title, "symbol": symbol, "scope": "",
            "section": "", "family": family, "text": text, "source_path": f"test/{family}.txt", "lines": [1, 2],
            "source_type": extra.pop("source_type", "game_script"), "game_version": "1.37.5.0", **extra}


RECORDS = [
    record("r1", "checked_rules", "ae-basics", "Agresywna ekspansja i koalicje",
           "Agresywna ekspansja (aggressive expansion) rośnie przy podboju i prowadzi do koalicji.",
           source_type="checked_game_rule", aliases=["aggressive expansion", "AE"]),
    record("r2", "ideas", "diplomatic_ideas", "Diplomatic Ideas", "ae_impact = -0.1 improve_relation_modifier = 0.25"),
    record("r3", "decisions", "pol_commonwealth", "Form the Commonwealth",
           "pol_commonwealth = { potential = { tag = POL } allow = { adm_tech = 10 } }"),
    record("r4", "strategy_notes", "note", "Notatka", "Holandia gra handlem i nie lubi wojen."),
    record("r5", "wiki", "Trade", "Trade", "Merchants collect or steer trade value in trade nodes.",
           source_type="wiki"),
]


def make_index(folder):
    path = Path(folder) / "knowledge.sqlite3"
    with closing(sqlite3.connect(path)) as db, open(Path(folder) / "chunks.jsonl", "w", encoding="utf-8") as handle:
        build_index.schema(db)
        for item in RECORDS:
            build_index.insert(db, handle, item)
        db.commit()
    return path


class ClassifyTest(unittest.TestCase):
    def test_intents(self):
        self.assertIn("modifier_source", retrieve.classify("Skąd wziąć więcej dyscypliny?")[0])
        self.assertIn("conditions", retrieve.classify("Jakie są warunki tej decyzji?")[0])
        self.assertIn("geography", retrieve.classify("Z kim graniczy Kraków?")[0])
        self.assertIn("achievement", retrieve.classify("Jak zdobyć osiągnięcie?")[0])
        self.assertEqual(retrieve.classify("xyz")[0], ["general"])

    def test_priors_merge_max(self):
        _, priors = retrieve.classify("Jakie są warunki i jak odblokować misję?")
        self.assertGreaterEqual(priors["missions"], 0.3)


class QueryTest(unittest.TestCase):
    def test_polish_terms_trim_and_skip_question_words(self):
        terms = retrieve.polish_terms("Jak działa agresywna ekspansja?")
        self.assertTrue(all(term.startswith('"') for term in terms))
        self.assertFalse(any("jak" == term.strip('"*') for term in terms))

    def test_fts_never_raises_on_odd_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = make_index(folder)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(retrieve.fts(db, 'AND OR "(', 5), [])


class HybridTest(unittest.TestCase):
    def test_returns_context_records_with_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder:
            path = make_index(folder)
            results = retrieve.hybrid_context(path, "Jak działa agresywna ekspansja?", limit=3)
            self.assertTrue(results)
            self.assertEqual(results[0]["chunk_id"], "r1")
            self.assertIn("retrieval", results[0])
            self.assertEqual(len({item["document_id"] for item in results}), len(results))

    def test_entity_alias_match(self):
        with tempfile.TemporaryDirectory() as folder:
            path = make_index(folder)
            results, diagnostics = retrieve.candidates(path, "co to jest AE", 3)
            self.assertIn("entity", diagnostics["generators"])
            self.assertEqual(results[0]["chunk_id"], "r1")

    def test_limits_are_validated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = make_index(folder)
            with self.assertRaises(ValueError):
                retrieve.hybrid_context(path, "", 3)
            with self.assertRaises(ValueError):
                retrieve.hybrid_context(path, "handel", 50)


class ExtensionsTest(unittest.TestCase):
    def test_missing_module_is_skipped_and_errors_are_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = make_index(folder)
            module = type(sys)("broken_extension")
            module.post_build = lambda db, version, log: (_ for _ in ()).throw(RuntimeError("boom"))
            sys.modules["broken_extension"] = module
            original = extensions.POST_BUILDERS
            extensions.POST_BUILDERS = ("broken_extension", "does_not_exist_anywhere")
            try:
                with closing(sqlite3.connect(path)) as db:
                    summary = {}
                    extensions.run(db, None, "1.37.5.0", lambda item: None, summary, stage="post_build")
            finally:
                extensions.POST_BUILDERS = original
                del sys.modules["broken_extension"]
            self.assertIn("boom", summary["extensions"]["broken_extension"]["error"])
            self.assertNotIn("does_not_exist_anywhere", summary["extensions"])

    def test_emitted_records_are_checked(self):
        with self.assertRaises(ValueError):
            extensions.checked({"chunk_id": "x"}, "test")


if __name__ == "__main__":
    unittest.main()
