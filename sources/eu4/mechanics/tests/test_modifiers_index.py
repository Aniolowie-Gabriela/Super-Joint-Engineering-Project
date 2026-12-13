import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing

import build_index
import extensions
import modifiers_index

BASELINE = Path(__file__).resolve().parents[4] / "outputs/eu4-gameplay/baseline/knowledge.sqlite3"
GAME = Path("K:/Program Files/steamc/steamapps/common/Europa Universalis IV")

IDEAS = """\
FRA_ideas = {
\tstart = {
\t\tdiplomatic_reputation = 1
\t\tcavalry_power = 0.1
\t}
\tbonus = {
\t\tdiscipline = 0.05
\t}
\ttrigger = {
\t\ttag = FRA
\t}
\tfree = yes
\tfrench_army = {
\t\tdiscipline = 0.05
\t\tland_morale = 0.10
\t}
\tai_will_do = {
\t\tfactor = 1
\t\tmodifier = {
\t\t\tfactor = 2
\t\t\tdiscipline = 0.5
\t\t}
\t}
}
"""

EVENT_MODIFIERS = """\
brilliant_diplomat = {
\tdiplomatic_upkeep = 1
\tae_impact = -0.05
}
drilled_army = {
\tdiscipline = 0.025
\treligion = yes
}
"""

PRIVILEGES = """\
estate_nobles_officers = {
\ticon = privilege_officers
\tmax_absolutism = -10
\tloyalty = 0.05
\tinfluence = 0.1
\tis_valid = { has_estate = estate_nobles }
\tconditional_modifier = { trigger = { is_at_war = yes } modifier = { discipline = 0.025 } }
\tconditional_modifier = { trigger = { is_at_war = no } modifier = { land_morale = 0.05 } }
\tbenefits = {
\t\tleader_land_shock = 1
\t}
\ton_granted = {
\t\tadd_prestige = 10
\t}
\tai_will_do = {
\t\tfactor = 10
\t\tmodifier = { factor = 0 discipline = 1 }
\t}
}
"""

PROJECTS = """\
test_wonder = {
\tbuild_trigger = { religion = catholic }
\ttier_0 = {
\t\tupgrade_time = { months = 0 }
\t\tcost_to_upgrade = { factor = 0 }
\t\tcountry_modifiers = { }
\t}
\ttier_1 = {
\t\tupgrade_time = { months = 120 }
\t\tcountry_modifiers = {
\t\t\tcore_creation = -0.05
\t\t}
\t\ton_upgraded = { add_prestige = 5 }
\t}
}
"""

TECH = """\
technology = {
\tyear = 1350
\tland_morale = 2.0
\tmilitary_tactics = 0.5
}
technology = {
\tyear = 1420
\texpects_institution = { feudalism = 0.5 }
\tdiscipline = 0.05
}
"""

TIMED = """\
scutage_disable = {
\tliberty_desire = {
\t\tvalue = 25
\t\tyearly_decay = 1
\t}
}
"""

LOCALISATION = """\
l_english:
 MODIFIER_DISCIPLINE:0 "Discipline"
 MODIFIER_LAND_MORALE:0 "Morale of Armies"
 MODIFIER_CORE_CREATION:0 "Core-Creation Cost"
 MODIFIER_MILITARY_TACTICS:0 "Military Tactics"
 MODIFIER_LIBERTY_DESIRE:0 "Liberty Desire"
 french_army:0 "French Army"
"""

FILES = {
    "common/ideas/00_country_ideas.txt": IDEAS,
    "common/event_modifiers/00_event_modifiers.txt": EVENT_MODIFIERS,
    "common/estate_privileges/01_nobles.txt": PRIVILEGES,
    "common/great_projects/01_monuments.txt": PROJECTS,
    "common/technologies/mil.txt": TECH,
    "common/timed_modifiers/00_timed_modifiers.txt": TIMED,
    "localisation/test_l_english.yml": LOCALISATION,
}


def build(folder, files=FILES):
    game = Path(folder) / "game"
    for relative, content in files.items():
        path = game / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    labels, _ = build_index.localization(game)
    db = sqlite3.connect(":memory:")
    build_index.schema(db)
    for relative in files:
        if relative.startswith("common/"):
            for record in build_index.file_records(game / relative, relative, "1.37.5.0", labels):
                modifiers_index.insert_record(db, record)
    return db, game


class ModifiersIndexTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db, self.game = build(self.temp.name)
        self.log = {}
        modifiers_index.post_build(self.db, "1.37.5.0", self.log, game=self.game)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def sources(self, key):
        return self.db.execute("SELECT family, source_symbol, part, value, raw, conditions, line "
                               "FROM modifier_source WHERE modifier = ? ORDER BY family, part", (key,)).fetchall()

    def test_ideas_keep_idea_names_and_trigger(self):
        rows = [row for row in self.sources("discipline") if row[0] == "ideas"]
        self.assertEqual([row[2] for row in rows], ["bonus", "french_army"])
        self.assertTrue(all("tag = FRA" in row[5] for row in rows))
        self.assertNotIn(0.5, [row[3] for row in rows])  # ai_will_do weights are not modifiers
        cavalry = self.sources("cavalry_power")
        self.assertEqual(cavalry[0][2], "start")

    def test_privileges_conditional_and_parameters(self):
        rows = [row for row in self.sources("discipline") if row[0] == "estate_privileges"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], "conditional_modifier/modifier")
        self.assertIn("is_at_war = yes", rows[0][5])
        morale = [row for row in self.sources("land_morale") if row[0] == "estate_privileges"]
        self.assertEqual(morale[0][2], "conditional_modifier#2/modifier")
        self.assertEqual(self.sources("loyalty"), [])
        self.assertEqual(self.sources("influence"), [])
        self.assertEqual(self.sources("factor"), [])
        self.assertEqual(self.sources("add_prestige"), [])

    def test_great_project_tiers_and_technology_levels(self):
        (row,) = self.sources("core_creation")
        self.assertEqual((row[0], row[2], row[3]), ("great_projects", "tier_1/country_modifiers", -0.05))
        self.assertIn("religion = catholic", row[5])
        tech = [row for row in self.sources("discipline") if row[0] == "technologies"]
        self.assertEqual(tech[0][1], "mil:1")
        self.assertIn("year = 1420", tech[0][5])
        self.assertEqual(self.sources("feudalism"), [])

    def test_line_numbers_point_at_the_block(self):
        lines = IDEAS.splitlines()
        row = next(row for row in self.sources("discipline") if row[2] == "french_army")
        self.assertIn("french_army", lines[row[6] - 1])
        row = next(row for row in self.sources("ae_impact"))
        self.assertIn("brilliant_diplomat", EVENT_MODIFIERS.splitlines()[row[6] - 1])

    def test_timed_modifier_value_block(self):
        (row,) = self.sources("liberty_desire") or [None]
        self.assertIsNotNone(row)
        self.assertEqual((row[0], row[3]), ("timed_modifiers", 25.0))
        self.assertIn("yearly_decay = 1", row[5])

    def test_vocabulary_rejects_flags(self):
        self.assertEqual(self.sources("religion"), [])
        self.assertEqual(self.sources("free"), [])
        self.assertGreater(self.log["rejected_keys"], 0)

    def test_cards(self):
        records = [json.loads(row[0]) for row in self.db.execute(
            "SELECT json FROM record WHERE family = 'modifier_sources' AND symbol = 'discipline'")]
        self.assertEqual(len(records), 1)
        card = records[0]
        for key in extensions.REQUIRED:
            self.assertIn(key, card)
        self.assertEqual(card["source_type"], "derived_index")
        self.assertIn("Discipline", card["title"])
        self.assertIn("dyscyplina", card["aliases"])
        self.assertIn("+0.05 (+5%)", card["text"])
        self.assertIn("French Army", card["text"])  # localised idea name
        self.assertIn("ambicja", card["text"])
        tech = next(line for line in card["text"].splitlines() if "technologia MIL 1" in line)
        self.assertTrue(tech.startswith("- +0.05 · "), tech)  # technology values are not percentages
        self.assertEqual(card["source_path"], "localisation/test_l_english.yml")
        alias = self.db.execute("SELECT count(*) FROM alias JOIN record ON record.id = alias.record_id "
                                "WHERE alias.symbol = 'dyscyplina'").fetchone()[0]
        self.assertEqual(alias, 1)
        hits = self.db.execute("SELECT count(*) FROM lookup WHERE lookup MATCH 'dyscyplina'").fetchone()[0]
        self.assertEqual(hits, 1)

    def test_helper_resolves_polish_and_english_names(self):
        for query in ("discipline", "Discipline", "dyscyplina", "skąd wziąć więcej dyscypliny"):
            rows = modifiers_index.modifier_sources(self.db, query)
            self.assertTrue(rows, query)
            self.assertEqual(rows[0]["modifier"], "discipline")
        self.assertEqual(modifiers_index.resolve(self.db, "jak obniżyć koszt rdzeniowania"), "core_creation")
        self.assertEqual(modifiers_index.resolve(self.db, "Morale of Armies"), "land_morale")
        rows = modifiers_index.modifier_sources(self.db, "discipline", limit=2)
        self.assertEqual(len(rows), 2)
        self.assertGreaterEqual(abs(rows[0]["value"]), abs(rows[1]["value"]))
        self.assertEqual(modifiers_index.modifier_sources(self.db, "zupełnie nic"), [])
        only = modifiers_index.modifier_sources(self.db, "discipline", families=["ideas"])
        self.assertEqual({row["family"] for row in only}, {"ideas"})
        rest = modifiers_index.modifier_sources(self.db, "discipline", exclude=["ideas", "event_modifiers"])
        self.assertEqual({row["family"] for row in rest}, {"estate_privileges", "technologies"})

    def test_rerun_is_idempotent(self):
        before = self.db.execute("SELECT count(*) FROM record").fetchone()[0]
        modifiers_index.post_build(self.db, "1.37.5.0", {}, game=self.game)
        self.assertEqual(self.db.execute("SELECT count(*) FROM record").fetchone()[0], before)


class SplitAndFallbackTest(unittest.TestCase):
    def test_large_definitions_and_cards_are_split(self):
        ideas = "BIG_ideas = {\n\ttrigger = { tag = BIG }\n" + "".join(
            f"\tidea_{index} = {{\n\t\tdiscipline = 0.0{index % 9 + 1}\n\t\t# {'x' * 90}\n\t}}\n"
            for index in range(60)) + "}\n"
        events = "".join(f"event_mod_{index} = {{\n\tdiscipline = 0.01\n}}\n" for index in range(120))
        files = {"common/ideas/00_big.txt": ideas, "common/event_modifiers/00_many.txt": events}
        with tempfile.TemporaryDirectory() as folder:
            db, _ = build(folder, files)
            with closing(db):
                chunks = db.execute("SELECT count(*) FROM record WHERE symbol = 'BIG_ideas'").fetchone()[0]
                self.assertGreater(chunks, 1)
                log = {}
                modifiers_index.post_build(db, "1.37.5.0", log)  # no localisation: still works
                self.assertFalse(log["localisation"])
                rows = db.execute("SELECT conditions, part FROM modifier_source "
                                  "WHERE family = 'ideas'").fetchall()
                self.assertEqual(len(rows), 60)
                self.assertTrue(all("tag = BIG" in row[0] for row in rows))
                cards = [json.loads(row[0]) for row in db.execute(
                    "SELECT json FROM record WHERE family = 'modifier_sources'")]
                self.assertGreater(len(cards), 1)
                self.assertTrue(all(len(card["text"]) <= build_index.MAX_CHARS for card in cards))
                self.assertTrue(cards[0]["text"].startswith("Źródła modyfikatora Discipline (discipline)"))
                self.assertEqual({card["section"] for card in cards},
                                 {f"{index}/{len(cards)}" for index in range(1, len(cards) + 1)})
                joined = "\n".join(card["text"] for card in cards)
                self.assertIn("i jeszcze 20 źródeł", joined)
                # The family with more sources comes first.
                self.assertLess(joined.index("event_modifiers –"), joined.index("ideas – idee"))


@unittest.skipUnless(BASELINE.is_file(), "brak bazowego indeksu")
class BaselineIntegrationTest(unittest.TestCase):
    def test_real_records(self):
        started = time.perf_counter()
        with closing(sqlite3.connect("file::memory:", uri=True)) as db:
            build_index.schema(db)
            db.execute("ATTACH DATABASE ? AS base", (f"file:{BASELINE.as_posix()}?mode=ro",))
            marks = ",".join("?" for _ in modifiers_index.SOURCE_FAMILIES)
            db.execute(f"INSERT INTO record SELECT * FROM base.record WHERE family IN ({marks})",
                       modifiers_index.SOURCE_FAMILIES)
            db.commit()
            db.execute("DETACH DATABASE base")
            log = {}
            modifiers_index.post_build(db, "1.37.5.0", log, game=GAME if GAME.is_dir() else None)
            self.assertGreater(log["modifier_keys"], 400)
            self.assertGreater(log["sources_per_family"]["ideas"], 3000)
            rows = modifiers_index.modifier_sources(db, "dyscyplina", limit=500)
            families = {row["family"] for row in rows}
            self.assertTrue({"ideas", "advisortypes", "event_modifiers"} <= families)
            commandant = [row for row in rows if row["source_symbol"] == "commandant"]
            self.assertEqual(commandant[0]["value"], 0.05)
            ae = modifiers_index.modifier_sources(db, "ae_impact", limit=500)
            self.assertTrue(any(row["source_symbol"] == "spy_ideas" for row in ae))
        self.assertLess(time.perf_counter() - started, 120)


if __name__ == "__main__":
    unittest.main()
