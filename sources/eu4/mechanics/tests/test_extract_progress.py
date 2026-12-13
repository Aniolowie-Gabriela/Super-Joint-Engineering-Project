import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing

import extensions
import extract_progress

GAME = Path("K:/Program Files/steamc/steamapps/common/Europa Universalis IV")

MISSIONS = """\
test_main_slot = {
\tslot = 1
\tgeneric = no
\tai = yes
\tpotential_on_load = {
\t\tNOT = { has_dlc = "Lions of the North" }
\t}
\tpotential = {
\t\tOR = { tag = POL tag = PLC }
\t\tNOT = { tag = LIT }
\t}
\thas_country_shield = yes

\tfirst_mission = {
\t\ticon = mission_alliances
\t\trequired_missions = { }
\t\ttrigger = { adm_tech = 3 }
\t\teffect = { add_prestige = 10 }
\t}
\tthird_mission = {
\t\ticon = mission_conquer
\t\trequired_missions = { first_mission other_mission } # comment
\t\tposition = 3
\t\ttrigger = { }
\t\teffect = { }
\t}
\tsecond_mission = {
\t\ticon = mission_x
\t\trequired_missions = { first_mission }
\t\tposition = 2
\t\ttrigger = { }
\t\teffect = { }
\t}
}

test_side_slot = {
\tslot = 2
\tgeneric = no
\tai = yes
\tpotential = { tag = POL }
\tother_mission = {
\t\ticon = mission_y
\t\trequired_missions = { }
\t\ttrigger = { }
\t\teffect = { }
\t}
\tfinal_mission = {
\t\ticon = mission_z
\t\trequired_missions = { third_mission }
\t\ttrigger = { }
\t\teffect = { }
\t}
}
"""

ACHIEVEMENTS = """\
#############################
# 2 VERY EASY ACHIEVEMENTS
#############################
achievement_one = {
\tid = 1
\tlocalization = NEW_ACHIEVEMENT_1_2
\tpossible = {
\t\tironman = yes
\t\tstart_date = 1444.11.11
\t}
\thappened = {
\t\tcustom_trigger_tooltip = {
\t\t\ttooltip = achievement_one_tooltip
\t\t\thas_country_flag = have_diploannexed
\t\t}
\t}
}

achievement_two = {
\tid = 2
\tlocalization = NEW_ACHIEVEMENT_1_3
\tpossible = { ironman = yes NOT = { has_dlc = "Rule Britannia" } }
\thappened = { army_size_percentage = 0.99 }
}

###################################
# New for 1.3
###################################

# Hard
achievement_three = {
\tid = 3
\tlocalization = NEW_ACHIEVEMENT_2_1
\tpossible = { has_dlc = "Mandate of Heaven" tag = MNG }
\tprovinces_to_highlight = { province_id = 1 }
\thappened = { owns = 1 }
}

achievement_four = {
\tid = 4
\tlocalization = NEW_ACHIEVEMENT_2_2
\tpossible = { ironman = yes }
\thappened = { owns = 2 }
}
"""

LOCALISATION = """\
l_english:
 first_mission_title:0 "First Steps"
 second_mission_title:0 "§YSecond§! Step"
 third_mission_title:0 "Third Step"
 final_mission_title:0 "The End"
 POL:0 "Poland"
 PLC:0 "Commonwealth"
 NEW_ACHIEVEMENT_1_2_NAME:0 "For the Glory"
 NEW_ACHIEVEMENT_1_2_DESC:0 "Diplo-annex a vassal."
 NEW_ACHIEVEMENT_1_3_NAME:0 "Grand Army"
 NEW_ACHIEVEMENT_2_1_NAME:0 "Ming Thing"
 achievement_one_tooltip:0 "Have diplomatically annexed a vassal."
"""


def make_game(root):
    game = Path(root) / "game"
    for folder in ("missions", "common", "localisation", "dlc/dlc010_conquest_of_paradise",
                   "builtin_dlc/dlc039_common_sense"):
        (game / folder).mkdir(parents=True)
    (game / "missions/Test_Missions.txt").write_text(MISSIONS, encoding="utf-8")
    (game / "common/achievements.txt").write_text(ACHIEVEMENTS, encoding="utf-8")
    (game / "localisation/test_l_english.yml").write_text(LOCALISATION, encoding="utf-8-sig")
    (game / "launcher-settings.json").write_text(json.dumps({
        "gameId": "eu4", "version": "EU4 v1.37.5.0 Inca (491d)", "rawVersion": "v1.37.5.0"}), encoding="utf-8")
    (game / "eu4_rev.txt").write_text("abc123\n", encoding="utf-8")
    (game / "eu4_branch.txt").write_text("release_1.37.5\n", encoding="utf-8")
    (game / "dlc/dlc010_conquest_of_paradise/dlc010.dlc").write_text(
        'name = "Conquest of Paradise"\nsteam_id = "241369"\ncategory = "expansion"', encoding="utf-8")
    (game / "builtin_dlc/dlc039_common_sense/dlc039.dlc").write_text(
        'name = "Common Sense"\ncategory = "expansion"', encoding="utf-8")
    return game


def contribute(game):
    db = sqlite3.connect(":memory:")
    records, log = [], {}
    extract_progress.contribute(db, game, "1.37.5.0", lambda record: records.append(
        extensions.checked(record, "extract_progress")), log)
    return db, records, log


class MissionParsingTest(unittest.TestCase):
    def test_series_structure_and_default_positions(self):
        series, missions = extract_progress.parse_missions(MISSIONS, "missions/Test_Missions.txt")
        self.assertEqual([item["symbol"] for item in series], ["test_main_slot", "test_side_slot"])
        main = series[0]
        self.assertEqual(main["slot"], 1)
        self.assertEqual(main["tags"], ["POL", "PLC"])  # LIT is negated
        self.assertEqual(main["dlc"], ["NOT Lions of the North"])
        self.assertEqual(main["flags"]["has_country_shield"], "yes")
        by_name = {item["symbol"]: item for item in missions}
        self.assertEqual(by_name["first_mission"]["position"], 1)
        self.assertFalse(by_name["first_mission"]["position_explicit"])
        self.assertEqual(by_name["third_mission"]["required"], ["first_mission", "other_mission"])
        self.assertEqual(by_name["third_mission"]["line"], 20)
        self.assertEqual(by_name["final_mission"]["position"], 2)  # previous (1) + 1

    def test_split_card_respects_limit(self):
        parts = extract_progress.split_card("H" * 100, ["x" * 1000] * 10 + ["y" * 9000], limit=3600)
        self.assertGreater(len(parts), 3)
        for part in parts:
            self.assertLessEqual(100 + 1 + len("\n".join(part)), 3600)
        self.assertEqual("".join("".join(part) for part in parts), "x" * 10000 + "y" * 9000)

    def test_achievement_difficulty_from_comments(self):
        items = {item["symbol"]: item for item in extract_progress.parse_achievements(ACHIEVEMENTS, {})}
        self.assertEqual(items["achievement_one"]["difficulty"], "very_easy")
        self.assertEqual(items["achievement_two"]["difficulty"], "very_easy")
        self.assertEqual(items["achievement_three"]["difficulty"], "hard")
        self.assertIsNone(items["achievement_four"]["difficulty"])  # version header resets the block
        self.assertEqual(items["achievement_three"]["dlc"], ["Mandate of Heaven"])
        self.assertEqual(items["achievement_two"]["dlc"], [])  # excluded DLC is not a requirement


class ContributeTest(unittest.TestCase):
    def test_full_contribution(self):
        with tempfile.TemporaryDirectory() as temp:
            game = make_game(temp)
            db, records, log = contribute(game)
            with closing(db):
                self.assertEqual(log["mission_series"], 2)
                self.assertEqual(log["missions"], 5)
                self.assertEqual(log["achievements"], 4)
                families = [record["family"] for record in records]
                self.assertEqual(families.count("mission_series"), 2)
                self.assertEqual(families.count("achievements"), 4)
                self.assertEqual(families.count("game_version"), 1)
                self.assertEqual(len({record["chunk_id"] for record in records}), len(records))

                main = next(record for record in records if record["symbol"] == "test_main_slot")
                self.assertEqual(main["lines"], [1, 34])
                self.assertIn("Kraje (tag w potential): POL (Poland), PLC (Commonwealth)", main["text"])
                self.assertIn("Third Step [third_mission] – pozycja 3, l. 20; Wymaga: First Steps [first_mission], "
                              "other_mission [other_mission, kolumna test_side_slot]", main["text"])
                self.assertIn("Second Step [second_mission]", main["text"])  # colour codes removed
                self.assertLess(main["text"].index("second_mission"), main["text"].index("third_mission"))
                self.assertIn("Third Step", main["aliases"])
                self.assertIn("drzewo misji", main["tags"])

                row = db.execute("SELECT series, slot, position, required, unlocks, dlc, title FROM mission "
                                 "WHERE symbol = 'first_mission'").fetchone()
                self.assertEqual(row[:3], ("test_main_slot", 1, 1))
                self.assertEqual(json.loads(row[4]), ["third_mission", "second_mission"])
                self.assertEqual(json.loads(row[5]), ["NOT Lions of the North"])
                self.assertEqual(row[6], "First Steps")

                glory = next(record for record in records if record["symbol"] == "achievement_one")
                self.assertEqual(glory["title"], "For the Glory")
                self.assertIn("Opis w grze: Diplo-annex a vassal.", glory["text"])
                self.assertIn("Have diplomatically annexed a vassal.", glory["text"])
                self.assertEqual(glory["lines"], [4, 17])
                self.assertEqual(db.execute("SELECT difficulty, line FROM achievement WHERE symbol = "
                                            "'achievement_three'").fetchone(), ("hard", 31))

                values = dict(db.execute("SELECT key, value FROM game_version"))
                self.assertEqual(values["raw_version"], "v1.37.5.0")
                self.assertEqual(values["checksum"], "491d")
                self.assertEqual(values["version_name"], "Inca")
                self.assertEqual(values["eu4_rev"], "abc123")
                self.assertNotIn("steam_buildid", values)
                self.assertEqual(json.loads(values["dlc_folders"])[0]["name"], "Conquest of Paradise")
                version = next(record for record in records if record["family"] == "game_version")
                self.assertIn("491d", version["aliases"])
                self.assertIn("Common Sense", version["text"])

    def test_paths_and_unlocks(self):
        with tempfile.TemporaryDirectory() as temp:
            db, _, _ = contribute(make_game(temp))
            with closing(db):
                path = extract_progress.mission_path(db, "final_mission")
                self.assertEqual(set(path), {"first_mission", "other_mission", "third_mission"})
                self.assertLess(path.index("first_mission"), path.index("third_mission"))
                self.assertEqual(path[-1], "third_mission")
                self.assertEqual(extract_progress.mission_path(db, "first_mission"), [])
                self.assertEqual(extract_progress.mission_path(db, "unknown"), [])
                self.assertEqual(extract_progress.mission_unlocks(db, "third_mission"), ["final_mission"])
                self.assertEqual(extract_progress.mission_unlocks(db, "first_mission", transitive=True),
                                 ["third_mission", "second_mission", "final_mission"])
                self.assertEqual(extract_progress.mission_info(db, "final_mission")["series"], "test_side_slot")

    def test_long_series_is_split(self):
        names = [f"mission_number_{index:03d}" for index in range(120)]
        body = "".join(f"\t{name} = {{\n\t\ticon = i\n\t\trequired_missions = {{ {previous} }}\n"
                       f"\t\ttrigger = {{ }}\n\t\teffect = {{ }}\n\t}}\n"
                       for name, previous in zip(names, ["", *names]))
        text = f"long_slot = {{\n\tslot = 3\n\tpotential = {{ tag = SWE }}\n{body}}}\n"
        series, missions = extract_progress.parse_missions(text, "missions/Long.txt")
        for mission in missions:
            mission["title"], mission["unlocks"] = mission["symbol"], []
        records = extract_progress.series_card(series[0], {}, {m["symbol"]: m for m in missions}, "0", "1.37.5.0")
        self.assertGreater(len(records), 1)
        self.assertEqual(len({record["document_id"] for record in records}), 1)
        self.assertEqual(len({record["chunk_id"] for record in records}), len(records))
        self.assertTrue(all(len(record["text"]) <= 3600 for record in records))
        listed = sum(len(record["missions"]) for record in records)
        self.assertEqual(listed, 120)
        self.assertEqual(records[1]["section"], f"część 2/{len(records)}")

    def test_without_game(self):
        log = {}
        extract_progress.contribute(sqlite3.connect(":memory:"), None, "1.37.5.0", lambda record: None, log)
        self.assertIn("note", log)


@unittest.skipUnless((GAME / "missions/Polish_Missions.txt").is_file(), "brak instalacji EU4")
class RealGameTest(unittest.TestCase):
    def test_polish_missions(self):
        text = extract_progress.decode(GAME / "missions/Polish_Missions.txt")[0]
        series, missions = extract_progress.parse_missions(text, "missions/Polish_Missions.txt")
        self.assertTrue(series)
        self.assertIn("POL", series[0]["tags"])
        self.assertTrue(any(mission["required"] for mission in missions))


if __name__ == "__main__":
    unittest.main()
