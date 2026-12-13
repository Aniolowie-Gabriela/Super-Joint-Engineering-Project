import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing

import build_index
import tools

REPO = Path(__file__).resolve().parents[4]
FULL = Path(os.environ.get("EU4_RAG_FULL_DB", REPO / "outputs/eu4-gameplay/rag2b/knowledge.sqlite3"))


class MissingTablesTest(unittest.TestCase):
    def test_reports_missing_extension_tables(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "knowledge.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                build_index.schema(db)
                db.commit()
            for result in (tools.modifier_sources(path, "discipline"), tools.province(path, "Krakow"),
                           tools.mission_path(path, "x"), tools.script_term(path, "treasury"),
                           tools.why_connected(path, "a", "b"), tools.game_version(path)):
                self.assertIn("error", result)


@unittest.skipUnless(FULL.is_file(), "pełna baza z rozszerzeniami nie jest zbudowana")
class FullIndexTest(unittest.TestCase):
    def test_modifier_sources_resolve_polish_name(self):
        result = tools.modifier_sources(FULL, "dyscyplina", limit=5)
        self.assertEqual(result["modifier"], "discipline")
        self.assertTrue(result["sources"])

    def test_province_neighbours(self):
        result = tools.province(FULL, "Kraków")
        self.assertEqual(result["province"]["id"], 262)
        self.assertIn(263, {item["id"] for item in result["neighbors"]})

    def test_route_over_land(self):
        result = tools.province_route(FULL, "Kraków", "Sandomierz")
        self.assertEqual(result["steps"], 1)

    def test_mission_path_orders_prerequisites(self):
        result = tools.mission_path(FULL, "polish_navy_mission")
        order = [item["symbol"] for item in result["requires_in_order"]]
        self.assertIn("vassalize_the_teutonic_order", order)

    def test_script_term(self):
        self.assertTrue(any(item["kind"] == "trigger" for item in tools.script_term(FULL, "treasury")))

    def test_conditions_explained_and_evaluated(self):
        explained = tools.explain_conditions(FULL, "pol_commonwealth")
        self.assertEqual(explained["mode"], "explanation")
        evaluated = tools.explain_conditions(FULL, "pol_commonwealth", {"tag": "POL", "adm_tech": 3})
        self.assertIn("report", evaluated)

    def test_why_connected(self):
        result = tools.why_connected(FULL, "NED_unification_of_low_countries", "netherlands_nation")
        self.assertTrue(result["found"])

    def test_game_version(self):
        self.assertIn("1.37.5", str(tools.game_version(FULL)))


if __name__ == "__main__":
    unittest.main()
