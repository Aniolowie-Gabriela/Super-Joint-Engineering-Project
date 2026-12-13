import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import io
import sqlite3
import unittest
from contextlib import closing
from unittest import mock

import build_index
import ref_graph

BASELINE = Path(__file__).resolve().parents[4] / "outputs/eu4-gameplay/baseline/knowledge.sqlite3"


def record(family, symbol, text, path=None, chunk=0, source_type="game_script", **extra):
    path = path or f"test/{family}.txt"
    return {"chunk_id": f"game:{path}:{symbol}:{chunk}", "document_id": f"game:{path}:{symbol}",
            "title": extra.pop("title", symbol), "symbol": symbol, "scope": "", "section": "", "family": family,
            "text": text, "source_path": path, "lines": [1 + chunk, 2 + chunk], "source_type": source_type,
            "game_version": "1.37.5.0", **extra}


RECORDS = [
    record("missions", "ned_start", "ned_start = { icon = x effect = { add_prestige = 5 } }", "missions/ned.txt"),
    record("missions", "ned_unify",
           "ned_unify = {\n required_missions = { ned_start }\n effect = {\n"
           "  set_country_flag = ned_flag\n  # set_country_flag = commented_flag\n"
           "  set_country_flag = ned_dyn_@ROOT\n"
           "  add_country_modifier = { duration = 10 name = \"ned_mod\" }\n } }",
           "missions/ned.txt", parent_conditions="potential = { tag = NED }"),
    record("decisions", "ned_form", "ned_form = {\n potential = { NOT = { exists = NED } }\n allow = {\n"
           "  has_country_flag = ned_flag\n  my_check_trigger = yes\n }", "decisions/ned.txt"),
    record("decisions", "ned_form", " effect = {\n  change_tag = NED\n  add_government_reform = ned_special_reform\n"
           "  country_event = { id = ned_events.1 days = 3 }\n } }", "decisions/ned.txt", chunk=200),
    record("events", "ned_events.1", "country_event = {\n id = ned_events.1\n option = {\n"
           "  country_event = { id = ned_events.2 }\n  clr_country_flag = ned_flag\n  set_variable = { which = ned_var value = 1 }\n }\n}"),
    record("events", "ned_events.2", "country_event = {\n id = ned_events.2\n trigger = {\n"
           "  had_country_flag = { flag = ned_flag days = 10 }\n  check_variable = { which = ned_var value = 1 }\n }\n"
           " option = { custom_tooltip = ned_special_reform }\n}"),
    record("event_modifiers", "ned_mod", "ned_mod = { global_tax_modifier = 0.1 }"),
    record("scripted_triggers", "my_check_trigger", "my_check_trigger = { religion = catholic }"),
    record("scripted_triggers", "loc_helper_trigger", "loc_helper_trigger = { tag = NED }"),
    record("customizable_localization", "loc_text", "defined_text = { text = { trigger = { loc_helper_trigger = yes } } }"),
    record("religions", "catholic", "catholic = { color = { 1 1 1 } }"),
    record("country_tags", "NED", 'NED = "countries/Netherlands.txt"', title="Netherlands"),
    record("government_reforms", "ned_special_reform", "ned_special_reform = { icon = x }", title="Dutch Special Reform"),
    record("on_actions", "on_startup", "on_startup = {\n events = { ned_events.2 }\n random_events = { 100 = ned_events.1 }\n}"),
    record("history", "NED - Netherlands", "government = monarchy\nprimary_culture = dutch",
           "history/countries/NED - Netherlands.txt", source_type="game_history"),
    record("wiki", "Government", "The Dutch Special Reform is only for the Netherlands.", "https://wiki/Government",
           source_type="wiki"),
    record("checked_rules", "ned-forming", "Formowanie Niderlandów.", "missions/ned.txt",
           source_type="checked_game_rule", game_refs=[{"path": "decisions/ned.txt", "symbol": "ned_form", "line": 1}]),
]


def make_db(records=RECORDS):
    db = sqlite3.connect(":memory:")
    build_index.schema(db)
    handle = io.StringIO()
    for item in records:
        build_index.insert(db, handle, item)
    return db


def first(db, symbol):
    return db.execute("SELECT MIN(id) FROM record WHERE symbol = ?", (symbol,)).fetchone()[0]


def edges(db):
    return set(db.execute("""
        SELECT s.symbol, e.kind, e.via, d.symbol FROM edge e
        JOIN record s ON s.id = e.src JOIN record d ON d.id = e.dst
    """))


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db = make_db()
        cls.log = {}
        ref_graph.post_build(cls.db, "1.37.5.0", cls.log)
        cls.edges = edges(cls.db)

    def test_typed_edges(self):
        expected = {
            ("ned_unify", "requires_mission", "required_missions", "ned_start"),
            ("ned_unify", "applies_modifier", "add_country_modifier", "ned_mod"),
            ("ned_unify", "checks_tag", "tag", "NED"),
            ("ned_unify", "flag", "ned_flag", "ned_form"),
            ("ned_unify", "flag", "ned_flag", "ned_events.2"),
            ("ned_events.1", "clears_flag", "ned_flag", "ned_form"),
            ("ned_events.1", "variable", "ned_var", "ned_events.2"),
            ("ned_form", "uses_scripted", "my_check_trigger", "my_check_trigger"),
            ("ned_form", "grants", "change_tag", "NED"),
            ("ned_form", "grants", "add_government_reform", "ned_special_reform"),
            ("ned_form", "fires_event", "country_event", "ned_events.1"),
            ("ned_events.1", "fires_event", "country_event", "ned_events.2"),
            ("on_startup", "fires_event", "on_actions:events", "ned_events.2"),
            ("on_startup", "fires_event", "on_actions:random_events", "ned_events.1"),
            ("my_check_trigger", "checks_religion", "religion", "catholic"),
            ("ned_events.2", "mentions", "ned_special_reform", "ned_special_reform"),
            ("NED - Netherlands", "history_of", "history/countries", "NED"),
            ("Government", "wiki_about", "dutch special reform", "ned_special_reform"),
            ("ned-forming", "wiki_about", "ned_form", "ned_form"),
        }
        self.assertEqual(expected - self.edges, set())

    def test_no_self_comment_or_dynamic_edges(self):
        self.assertFalse([edge for edge in self.edges if edge[0] == edge[3] and edge[1] != "uses_scripted"])
        vias = {edge[2] for edge in self.edges}
        self.assertNotIn("commented_flag", vias)
        self.assertFalse([via for via in vias if via.startswith("ned_dyn")])

    def test_localization_helpers_are_dropped(self):
        self.assertFalse([edge for edge in self.edges if "loc_helper_trigger" in (edge[0], edge[3])])
        self.assertFalse([edge for edge in self.edges if edge[0] == "loc_text"])
        self.assertEqual(self.log["localization_helpers_dropped"], 1)

    def test_chunk_source_and_document_target(self):
        second = self.db.execute("SELECT id FROM record WHERE chunk_id LIKE '%ned_form:200'").fetchone()[0]
        row = self.db.execute("SELECT src, src_doc, dst FROM edge WHERE kind = 'fires_event' AND src = ?",
                              (second,)).fetchone()
        self.assertEqual(row, (second, first(self.db, "ned_form"), first(self.db, "ned_events.1")))
        targets = {row[0] for row in self.db.execute("SELECT DISTINCT dst FROM edge")}
        documents = {row[0] for row in self.db.execute("SELECT MIN(id) FROM record GROUP BY document_id")}
        self.assertLessEqual(targets, documents)

    def test_log(self):
        self.assertEqual(self.log["edges"], sum(self.log["edges_by_kind"].values()))
        self.assertIn("seconds_total", self.log)

    def test_expand_inbound_finds_unlock_chain(self):
        results = ref_graph.expand(self.db, [first(self.db, "ned_events.2")], direction="in", max_hops=2)
        found = {record_id: path for record_id, score, path in results}
        self.assertNotIn(first(self.db, "ned_events.2"), found)
        self.assertEqual([step["kind"] for step in found[first(self.db, "ned_form")]], ["fires_event", "fires_event"])
        self.assertNotIn(first(self.db, "ned_start"), found)  # only reachable along an outgoing edge
        scores = [score for _, score, _ in results]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_expand_both_directions_keeps_path(self):
        results = ref_graph.expand(self.db, [first(self.db, "ned_events.2")], max_hops=2, limit=50)
        path = {record_id: path for record_id, score, path in results}[first(self.db, "ned_start")]
        self.assertEqual([(step["kind"], step["reverse"]) for step in path],
                         [("flag", True), ("requires_mission", False)])

    def test_expand_kind_filter_and_empty(self):
        results = ref_graph.expand(self.db, [first(self.db, "ned_form")], kinds=["fires_event"], direction="out")
        self.assertEqual({item[0] for item in results}, {first(self.db, "ned_events.1"), first(self.db, "ned_events.2")})
        self.assertEqual(ref_graph.expand(self.db, []), [])

    def test_why_path_and_explain(self):
        path = ref_graph.why_path(self.db, "ned_start", "ned_events.2")
        self.assertTrue(path)
        self.assertLessEqual(len(path), 3)
        self.assertEqual(path[0]["kind"], "requires_mission")
        lines = ref_graph.explain(self.db, path)
        self.assertIn("wymaga misji (required_missions) missions ned_start", lines[0])
        self.assertIn("missions/ned.txt", lines[0])
        self.assertEqual(ref_graph.why_path(self.db, "ned_start", "no_such_symbol"), [])

    def test_hub_tokens_are_skipped(self):
        extra = [record("events", f"hub.{number}", f"country_event = {{ id = hub.{number} x = ned_special_reform }}")
                 for number in range(3)]
        db = make_db(RECORDS + extra)
        log = {}
        with mock.patch.object(ref_graph, "HUB_DOCUMENTS", 2):
            ref_graph.post_build(db, "1.37.5.0", log)
        self.assertEqual(log["mention_hubs_skipped"], 1)
        self.assertFalse([edge for edge in edges(db) if edge[1] == "mentions"])

    def test_empty_index_and_no_graph(self):
        db = make_db([])
        self.assertEqual(ref_graph.expand(db, [1]), [])
        log = {}
        ref_graph.post_build(db, "1.37.5.0", log)
        self.assertEqual(log["edges"], 0)


@unittest.skipUnless(BASELINE.exists(), "brak bazy bazowej")
class BaselineTest(unittest.TestCase):
    def test_netherlands_flag_chain(self):
        with closing(sqlite3.connect(":memory:", uri=True)) as db:
            db.execute("ATTACH ? AS base", (BASELINE.resolve().as_uri() + "?mode=ro",))
            db.execute("CREATE TEMP VIEW record AS SELECT * FROM base.record")
            db.execute("CREATE TEMP VIEW alias AS SELECT * FROM base.alias")
            log = {}
            ref_graph.post_build(db, "1.37.5.0", log)
            self.assertGreater(log["edges"], 50000)
            path = ref_graph.why_path(db, "NED_unification_of_low_countries", "netherlands_nation")
            self.assertEqual([(step["kind"], step["via"]) for step in path],
                             [("flag", "ned_ignore_tech_requirement_netherlands")])


if __name__ == "__main__":
    unittest.main()
