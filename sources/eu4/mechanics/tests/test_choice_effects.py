import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from unittest import mock

import build_index
import modifiers_index
import tools

REPO = Path(__file__).resolve().parents[4]
FULL = Path(os.environ.get("EU4_RAG_FULL_DB") or os.environ.get("EU4_RAG_DB")
            or REPO / "outputs/eu4-gameplay/agent-v3/knowledge.sqlite3")

# Excerpts of EU4 1.37.5 files (values unchanged; ai_will_do and some blocks shortened).
BASIC_IDEAS = """\
offensive_ideas = {
\tcategory = MIL

\tbonus = {
\t\trecover_army_morale_speed = 0.1
\t}

\tbayonet_leaders = {
\t\tleader_land_shock = 1
\t}
\tnational_conscripts = {
\t\tglobal_regiment_recruit_speed = -0.1
\t}
\tsuperior_firepower = {
\t\tleader_land_fire = 1
\t}
\tglorious_arms = {
\t\tprestige_from_land = 1.0
\t}
\tengineer_corps = {
\t\tsiege_ability = 0.20
\t}
\tgrand_army = {
\t\tland_forcelimit_modifier = 0.15
\t}
\tnapoleonic_warfare = {
\t\tdiscipline = 0.05
\t}

\tai_will_do = {
\t\tfactor = 1
\t}
}

quality_ideas = {
\tcategory = MIL

\tbonus = {
\t\tdiscipline = 0.05
\t}

\tprivate_to_marshal = {
\t\tinfantry_power = 0.1
\t}
\tquality_education = {
\t\tarmy_tradition = 0.5
\t\tnavy_tradition = 0.5
\t}
\tfinest_of_horses = {
\t\tcavalry_power = 0.1
\t}
\tescort_ships = {
\t\tship_durability = 0.05
\t}
\tnaval_drill = {
\t\tnaval_morale = 0.10
\t}
\tcopper_bottoms = {
\t\tnaval_attrition = -0.25
\t}
\tmassed_battery = {
\t\tartillery_power = 0.1
\t}

\tai_will_do = {
\t\tfactor = 3.5
\t\tmodifier = {
\t\t\tfactor = 2
\t\t\tdiscipline = 0.5
\t\t}
\t}
}
"""

COUNTRY_IDEAS = """\
POL_ideas = {
\tstart = {
\t\tcavalry_cost = -0.1
\t\tnum_accepted_cultures = 1
\t}

\tbonus = {
\t\tdiplomatic_annexation_cost = -0.25
\t}

\ttrigger = {
\t\ttag = POL
\t}
\tfree = yes

\tfolwark_system = {
\t\tproduction_efficiency = 0.1
\t}
\twinged_hussars = {
\t\tcavalry_power = 0.20
\t}
}
"""

POLICIES = """\
the_combination_act = {
\tmonarch_power = ADM

\tpotential = {
\t\thas_idea_group = aristocracy_ideas
\t\thas_idea_group = innovativeness_ideas
\t}
\tallow = {
\t\tfull_idea_group = aristocracy_ideas
\t\tfull_idea_group = innovativeness_ideas
\t}
\t
\tproduction_efficiency = 0.20

\teffect = {}
\tremoved_effect = {}
\tai_will_do = {
\t\tfactor = 1
\t}
}
"""

ADVISORS = """\
philosopher = {
\tmonarch_power = ADM
\tskill_scaled_modifier = {
\t\ttrigger = { owner = {  has_country_modifier = mam_adm_advisors_generate_idea_cost_modifier  } }
\t\tmodifier = { idea_cost = -0.01 }
\t}
\t
\t# Bonus
\tprestige = 1
\tchance = {
\t\tfactor = 1
\t}
}
"""

PRIVILEGES = """\
estate_nobles_land_rights = {
\ticon = privilege_grant_autonomy
\tland_share = 5
\tmax_absolutism = -5
\tloyalty = 0.05
\tinfluence = 0.05
\tbenefits = {
\t\tgoverning_capacity = 100
\t}
}
estate_nobles_strong_duchies = {
\ticon = privilege_royal_authority
\tmax_absolutism = -10
\tconditional_modifier = { trigger = { has_absolutism_reduction_for_estate_privileges = yes } modifier = { max_absolutism = 2 } }
\tinfluence = 0.1
\tloyalty = 0.05
\tis_valid = {
\t\tany_subject_country = {
\t\t\tis_subject_of_type = vassal
\t\t}
\t}
\tpenalties = {
\t}
\tbenefits = {
\t\tdiplomatic_upkeep = 2
\t\treduced_liberty_desire = 10
\t}
\tai_will_do = {
\t\tfactor = 2
\t}
}
"""

CHURCH_PRIVILEGES = """\
estate_church_land_rights = {
\tland_share = 5
\tmax_absolutism = -5
\tbenefits = {
\t\tgoverning_capacity = 100
\t}
}
"""

REFORMS = """\
feudalism_reform = {
\ticon = "castle"
\tallow_normal_conversion = yes
\tmodifiers = {
\t\tvassal_income = 0.25
\t\tnobles_influence_modifier = 0.05
\t}
\tai = {
\t\tfactor = 0.5 #generic
\t}
}

autocracy_reform = {
\ticon = "crown"
\tallow_normal_conversion = yes
\tmodifiers = {
\t\tunjustified_demands = -0.1
\t\tharsh_treatment_cost = -0.1
\t\tglobal_rebel_suppression_efficiency = 0.1
\t}
\tai = {
\t\tfactor = 0.5 #generic
\t}
}
"""

GOVERNMENTS = """\
monarchy = {
\treform_levels = {
\t\tfeudalism_vs_autocracy = {
\t\t\treforms = {
\t\t\t\tfeudalism_reform
\t\t\t\tautocracy_reform
\t\t\t}
\t\t}
\t\thereditary_vs_nobility = {
\t\t\treforms = {
\t\t\t\tenforce_privileges_reform
\t\t\t}
\t\t}
\t}
}
"""

LOCALISATION = """\
l_english:
 MODIFIER_PRODUCTION_EFFICIENCY:0 "Production Efficiency"
 MODIFIER_INFANTRY_POWER:0 "Infantry Combat Ability"
 MODIFIER_PRESTIGE:0 "Prestige"
 MODIFIER_IDEA_COST:0 "Idea Cost"
 MODIFIER_MAX_ABSOLUTISM:0 "Maximum Absolutism"
 MODIFIER_DIPLOMATIC_UPKEEP:0 "Diplomatic Relations"
 MODIFIER_REDUCED_LIBERTY_DESIRE:0 "Liberty Desire in Subjects"
 MODIFIER_GOVERNING_CAPACITY:0 "Governing Capacity"
 MODIFIER_VASSAL_INCOME:0 "Income from Vassals"
 MODIFIER_NOBLES_INFLUENCE_MODIFIER:0 "Nobility Influence"
 MODIFIER_UNJUSTIFIED_DEMANDS:0 "Unjustified Demands"
 MODIFIER_HARSH_TREATMENT_COST:0 "Harsh Treatment Cost"
 MODIFIER_GLOBAL_REBEL_SUPPRESSION_EFFICIENCY:0 "Rebel Suppression Efficiency"
 offensive_ideas:0 "Offensive Ideas"
 quality_ideas:0 "Quality Ideas"
 private_to_marshal:0 "Private to Marshal"
 napoleonic_warfare:0 "Esprit de Corps"
 POL_ideas:0 "Polish Ideas"
 the_combination_act:0 "The Combination Act"
 philosopher:0 "Philosopher"
 estate_nobles_land_rights:0 "$ESTATE_NAME$ Land Rights"
 estate_church_land_rights:0 "$ESTATE_NAME$ Land Rights"
 estate_nobles_strong_duchies:0 "Strong Duchies"
 feudalism_reform:0 "Feudal Nobility"
 autocracy_reform:0 "Autocracy"
"""

FILES = {
    "common/ideas/00_basic_ideas.txt": BASIC_IDEAS,
    "common/ideas/00_country_ideas.txt": COUNTRY_IDEAS,
    "common/policies/00_adm.txt": POLICIES,
    "common/advisortypes/00_advisortypes.txt": ADVISORS,
    "common/estate_privileges/01_church_privileges.txt": CHURCH_PRIVILEGES,
    "common/estate_privileges/02_noble_privileges.txt": PRIVILEGES,
    "common/government_reforms/01_government_reforms_monarchies.txt": REFORMS,
    "common/governments/00_governments.txt": GOVERNMENTS,
    "localisation/powers_and_ideas_l_english.yml": LOCALISATION,
}


def build(folder):
    """Small index with records, modifier_source and modifier_label built like the real one."""
    game = Path(folder) / "game"
    for relative, content in FILES.items():
        path = game / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    labels, _ = build_index.localization(game)
    path = Path(folder) / "knowledge.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        build_index.schema(db)
        for relative in FILES:
            if relative.startswith("common/"):
                for record in build_index.file_records(game / relative, relative, "1.37.5.0", labels):
                    modifiers_index.insert_record(db, record)
        modifiers_index.post_build(db, "1.37.5.0", {}, game=game)
        db.commit()
    return path, game


def by_key(entries):
    return {entry["key"]: entry for entry in entries}


class ChoiceEffectsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.db, cls.game = build(cls.temp.name)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"EU4_GAME_DIR": "", "SUPPORTER_EU4_DIR": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def compare(self, kind, names):
        return tools.choice_effects(self.db, kind, names)

    def test_names_resolve_by_symbol_english_and_polish(self):
        result = self.compare("idea_groups", ["quality_ideas", "Offensive", "Idee jakości", "xyz"])
        self.assertEqual([option["symbol"] for option in result["options"]], ["quality_ideas", "offensive_ideas"])
        self.assertEqual(result["options"][0]["also_named"], ["Idee jakości"])
        self.assertEqual(result["unresolved"], ["xyz"])
        self.assertEqual(self.compare("advisors", ["Filozof"])["options"][0]["symbol"], "philosopher")
        self.assertEqual(self.compare("ideas", ["Jakość"])["kind"], "idea_groups")

    def test_idea_group_parts_values_and_lines(self):
        option = self.compare("idea_groups", ["quality_ideas"])["options"][0]
        self.assertEqual([part["part"] for part in option["parts"]],
                         [f"idea {number}" for number in range(1, 8)] + ["ambicja"])
        first = option["parts"][0]
        self.assertEqual(first["symbol"], "private_to_marshal")
        self.assertEqual(first["modifiers"][0]["shown"], "+10%")
        totals = by_key(option["modifiers"])
        self.assertEqual(totals["discipline"]["shown"], "+5%")
        self.assertEqual(totals["army_tradition"]["shown"], "+0,5")
        self.assertEqual(totals["naval_attrition"]["shown"], "-25%")
        self.assertTrue(totals["naval_attrition"]["format_guessed"])
        self.assertEqual(option["source_path"], "common/ideas/00_basic_ideas.txt")
        self.assertEqual(option["lines"][0], 35)
        self.assertEqual(option["notes"], ["Kategoria: MIL"])
        self.assertIsNone(option["conditions"])

    def test_idea_titles_from_game_localisation(self):
        with mock.patch.dict(os.environ, {"EU4_GAME_DIR": str(self.game)}):
            option = self.compare("idea_groups", ["offensive_ideas"])["options"][0]
        self.assertEqual(option["parts"][6]["title"], "Esprit de Corps")
        without = self.compare("idea_groups", ["offensive_ideas"])["options"][0]
        self.assertEqual(without["parts"][6]["title"], "Esprit de Corps")  # from the modifier card
        self.assertEqual(without["parts"][0]["title"], "Bayonet leaders")  # readable key, no label

    def test_national_ideas_traditions_ambition_and_trigger(self):
        option = self.compare("idea_groups", ["POL_ideas"])["options"][0]
        self.assertEqual([part["part"] for part in option["parts"]], ["tradycje", "idea 1", "idea 2", "ambicja"])
        self.assertIn("POL", option["conditions"])
        self.assertEqual(by_key(option["parts"][0]["modifiers"])["num_accepted_cultures"]["shown"], "+1")

    def test_shared_and_differences(self):
        result = self.compare("idea_groups", ["quality_ideas", "offensive_ideas"])
        self.assertEqual([(item["key"], item["shown"]) for item in result["shared"]], [("discipline", "+5%")])
        differences = {item["key"]: item["by_option"] for item in result["differences"]}
        self.assertEqual(differences["infantry_power"], {"quality_ideas": "+10%", "offensive_ideas": None})
        self.assertEqual(differences["siege_ability"]["offensive_ideas"], "+20%")

    def test_policy_conditions_cost_and_exact_line(self):
        option = self.compare("policies", ["The Combination Act"])["options"][0]
        (modifier,) = option["modifiers"]
        self.assertEqual((modifier["key"], modifier["shown"], modifier["line"]), ("production_efficiency", "+20%", 13))
        self.assertIn("aristocracy_ideas", option["conditions"])
        self.assertIn("Można wybrać, gdy", option["conditions"])
        self.assertEqual(option["cost"]["power"], "ADM")
        self.assertEqual(option["cost"]["monthly"], 1)

    def test_advisor_fixed_and_skill_scaled_modifiers(self):
        modifiers = by_key(self.compare("advisors", ["philosopher"])["options"][0]["modifiers"])
        self.assertEqual(modifiers["prestige"]["shown"], "+1")
        self.assertEqual(modifiers["prestige"]["line"], 9)
        self.assertNotIn("condition", modifiers["prestige"])
        self.assertIn("poziomem doradcy", modifiers["idea_cost"]["condition"])
        self.assertIn("mam_adm_advisors_generate_idea_cost_modifier", modifiers["idea_cost"]["condition"])

    def test_privileges_conditional_modifiers_notes_and_estate_hint(self):
        result = self.compare("estate_privileges", ["Strong Duchies", "Land Rights szlachty"])
        duchies, land = result["options"]
        self.assertEqual(land["symbol"], "estate_nobles_land_rights")
        rows = duchies["modifiers"]
        self.assertEqual([(row["key"], row["shown"], "condition" in row) for row in rows[:2]],
                         [("max_absolutism", "-10", False), ("max_absolutism", "+2", True)])
        self.assertIn("Wpływ stanu: +10%", duchies["notes"])
        self.assertIn("Kraj jest poddanym typu `vassal`", duchies["conditions"])
        self.assertEqual(land["cost"], {"land_share": 5.0})
        differences = {item["key"]: item["by_option"] for item in result["differences"]}
        self.assertEqual(differences["max_absolutism"],
                         {"estate_nobles_strong_duchies": "-10", "estate_nobles_land_rights": "-5"})
        ambiguous = self.compare("estate_privileges", ["Land Rights"])["options"][0]
        self.assertEqual(ambiguous["symbol"], "estate_church_land_rights")
        self.assertEqual(ambiguous["also_matches"], ["estate_nobles_land_rights"])

    def test_reforms_level_note(self):
        result = self.compare("government_reforms", ["Feudal Nobility", "autocracy"])
        self.assertEqual([option["symbol"] for option in result["options"]], ["feudalism_reform", "autocracy_reform"])
        self.assertEqual(result["options"][0]["notes"], ["Poziom reform 1 (feudalism_vs_autocracy) w rządzie monarchy"])
        self.assertEqual(by_key(result["options"][0]["modifiers"])["vassal_income"]["shown"], "+25%")

    def test_errors(self):
        self.assertIn("error", self.compare("buildings", ["x"]))
        self.assertIn("error", self.compare("policies", []))
        self.assertIn("error", self.compare("policies", [f"p{number}" for number in range(9)]))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "knowledge.sqlite3"
            with closing(sqlite3.connect(path)) as db:
                build_index.schema(db)
                db.commit()
            self.assertIn("error", tools.choice_effects(path, "policies", ["x"]))


@unittest.skipUnless(FULL.is_file(), "pełna baza z rozszerzeniami nie jest zbudowana")
class FullIndexChoiceTest(unittest.TestCase):
    def test_three_idea_groups(self):
        result = tools.choice_effects(FULL, "idea_groups", ["Quality", "Ilość", "offensive_ideas"])
        self.assertEqual([option["symbol"] for option in result["options"]],
                         ["quality_ideas", "quantity_ideas", "offensive_ideas"])
        quality = result["options"][0]
        self.assertEqual(quality["source_path"], "common/ideas/00_basic_ideas.txt")
        self.assertEqual(by_key(quality["parts"][0]["modifiers"])["infantry_power"]["shown"], "+10%")
        self.assertEqual(by_key(quality["modifiers"])["discipline"]["shown"], "+5%")
        differences = {item["key"]: item["by_option"] for item in result["differences"]}
        self.assertEqual(differences["global_manpower_modifier"]["quantity_ideas"], "+33%")
        self.assertEqual(differences["land_forcelimit_modifier"],
                         {"quality_ideas": None, "quantity_ideas": "+33%", "offensive_ideas": "+15%"})

    def test_other_kinds(self):
        policy = tools.choice_effects(FULL, "policies", ["the_combination_act"])["options"][0]
        self.assertEqual(by_key(policy["modifiers"])["production_efficiency"]["shown"], "+20%")
        advisor = tools.choice_effects(FULL, "advisors", ["Filozof"])["options"][0]
        self.assertEqual(by_key(advisor["modifiers"])["prestige"]["line"], 45)
        privilege = tools.choice_effects(FULL, "estate_privileges", ["estate_nobles_strong_duchies"])["options"][0]
        self.assertEqual(privilege["modifiers"][0]["shown"], "-10")
        reform = tools.choice_effects(FULL, "government_reforms", ["feudalism_reform"])["options"][0]
        self.assertIn("feudalism_vs_autocracy", reform["notes"][0])

    def test_one_call_under_a_second(self):
        tools.choice_effects(FULL, "policies", ["the_combination_act"])  # warm imports and caches
        start = time.perf_counter()
        tools.choice_effects(FULL, "idea_groups", ["quality_ideas", "quantity_ideas", "offensive_ideas"])
        self.assertLess(time.perf_counter() - start, 1.0)


if __name__ == "__main__":
    unittest.main()
