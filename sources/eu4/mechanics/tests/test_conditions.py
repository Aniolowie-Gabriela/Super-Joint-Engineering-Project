import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import sqlite3
import unittest

import conditions as c

BASELINE = Path(__file__).resolve().parents[4] / "outputs/eu4-gameplay/baseline/knowledge.sqlite3"


def make_db(records):
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE record(id INTEGER PRIMARY KEY, chunk_id TEXT UNIQUE, symbol TEXT COLLATE NOCASE, "
               "document_id TEXT, family TEXT, json TEXT)")
    for record in records:
        db.execute("INSERT INTO record(chunk_id, symbol, document_id, family, json) VALUES (?, ?, ?, ?, ?)",
                   (record["chunk_id"], record["symbol"], record["document_id"], record["family"], json.dumps(record)))
    return db


def record(symbol, family, text, offset=0, parent="", source="missions/test.txt"):
    return {"chunk_id": f"game:{source}:{symbol}:{offset}", "document_id": f"game:{source}:{symbol}",
            "symbol": symbol, "family": family, "text": text, "parent_conditions": parent,
            "source_path": source, "title": symbol, "scope": "", "section": "", "lines": [1, 2],
            "source_type": "game_script", "game_version": "1.37.5.0"}


class ParseTest(unittest.TestCase):
    def test_comments_quotes_operators_and_lists(self):
        entries = c.parse('a=1 # comment = { \nb = "Rights of Man"\nc > 3 d < 2\nl = { x y }\n')
        self.assertEqual([(e.key, e.op, e.value) for e in entries[:4]],
                         [("a", "=", "1"), ("b", "=", "Rights of Man"), ("c", ">", "3"), ("d", "<", "2")])
        self.assertEqual([child.key for child in entries[4].children], ["x", "y"])
        self.assertIsNone(entries[4].children[0].op)
        self.assertEqual(entries[1].line, 2)

    def test_unparse_requotes_values_with_spaces(self):
        text = c.unparse(c.parse('has_dlc = "Rights of Man"'))
        self.assertEqual(c.parse(text)[0].value, "Rights of Man")

    def test_lenient_on_unbalanced_braces(self):
        self.assertEqual(c.parse("a = { b = 1")[0].children[0].key, "b")
        self.assertEqual(c.parse("a = 1 } b = 2")[-1].key, "b")


class BuildTest(unittest.TestCase):
    def test_node_kinds(self):
        root = c.build("""
            NOT = { a = yes } NOR = { b = yes } OR = { c = 1 } AND = { d = 1 }
            if = { limit = { tag = POL } e = 1 } else = { f = 1 }
            custom_trigger_tooltip = { tooltip = tt g = yes }
            calc_true_if = { desc = x amount = 2 h = yes i = yes }
            num_of_owned_provinces_with = { value = 5 culture = polish }
            POL = { j = yes } 262 = { k = yes } capital_scope = { l = 1 } any_owned_province = { m = 1 }
            silesia_area = { type = all owned_by = ROOT } trade_share = { country = ROOT share = 20 }
        """)
        kinds = [node.kind for node in root.children]
        self.assertEqual(kinds, ["none", "none", "any", "all", "if", "else", "tooltip", "calc", "count",
                                 "scope", "scope", "scope", "iter", "area", "leaf"])
        self.assertEqual(root.children[4].limit.children[0].key, "tag")
        self.assertEqual(root.children[6].params["tooltip"], "tt")
        self.assertEqual(root.children[7].params["amount"], "2")
        self.assertEqual(len(root.children[7].children), 2)
        self.assertEqual(root.children[8].value, "5")
        self.assertEqual(root.children[13].params["type"], "all")
        self.assertEqual(root.children[14].params, {"country": "ROOT", "share": "20"})


class ExplainTest(unittest.TestCase):
    def test_polish_structure(self):
        lines = c.explain("""
            is_at_war = no
            OR = { tag = POL adm_tech = 10 }
            NOT = { has_country_flag = a has_country_flag = b }
            capital_scope = { development = 15 }
            any_owned_province = { culture = polish }
        """, labels={"POL": "Poland"})
        text = "\n".join(lines)
        self.assertEqual(lines[0], "Wszystkie poniższe:")
        for phrase in ("Kraj nie prowadzi wojny", "Co najmniej jeden z:", "Kraj to Poland (POL)",
                       "Technologia administracyjna co najmniej 10", "Żaden z:", "Dla stolicy:",
                       "Rozwój prowincji co najmniej 15", "Dla dowolnej posiadanej prowincji:",
                       "Kultura prowincji: `polish`"):
            self.assertIn(phrase, text)
        self.assertTrue(lines[3].startswith("    - "))

    def test_not_around_single_numeric_leaf_reads_as_less_than(self):
        self.assertEqual(c.explain("NOT = { stability = 2 }"), ["- Stabilność mniej niż 2"])

    def test_fallbacks_terms_then_raw(self):
        terms = {"fancy_trigger": [{"kind": "trigger", "description": "Checks fancy things", "scopes": ["country"]}]}
        self.assertIn("Checks fancy things", c.explain("fancy_trigger = yes", terms=terms, as_text=True))
        self.assertEqual(c.explain("unknown_trigger = 5"), ["- `unknown_trigger` = 5"])

    def test_labels_for_provinces_tooltips_and_areas(self):
        labels = {"PROV262": "Krakow", "tt": ("§YDo it§!", "x.yml", 1), "silesia_area": "Silesia"}
        text = c.explain("owns = 262 custom_trigger_tooltip = { tooltip = tt a = yes } "
                         "silesia_area = { type = all owned_by = ROOT }", labels=labels, as_text=True)
        self.assertIn("Krakow (262)", text)
        self.assertIn("„Do it”", text)
        self.assertIn("Dla wszystkich prowincji obszaru Silesia (`silesia_area`):", text)

    def test_scripted_expansion_in_explain(self):
        scripted = {"my_trigger": "my_trigger = { is_subject = no }"}
        text = c.explain("my_trigger = yes", scripted=scripted, as_text=True)
        self.assertIn("warunek skryptowy `my_trigger`", text)
        self.assertIn("Kraj nie jest poddanym", text)


class EvaluateTest(unittest.TestCase):
    FACTS = {"tag": "POL", "religion": "catholic", "stability": 1, "adm_tech": 10, "is_at_war": False,
             "owned_provinces": [262, 263], "core_provinces": [262], "flags": ["f1"], "dlc": ["Rights of Man"],
             "year": 1460, "capital": 262, "is_subject": False,
             "provinces": {262: {"owner": "POL", "development": 20, "culture": "polish", "religion": "catholic"}}}

    def state(self, text, facts=None):
        return c.evaluate(text, self.FACTS if facts is None else facts).state

    def test_numeric_at_least_and_less_than(self):
        self.assertTrue(self.state("adm_tech = 10"))
        self.assertFalse(self.state("adm_tech = 11"))
        self.assertTrue(self.state("NOT = { stability = 2 }"))
        self.assertTrue(self.state("stability < 2"))
        self.assertIsNone(self.state("stability > 1"))  # equality under `>` is not documented
        self.assertTrue(self.state("is_year = 1450"))

    def test_missing_fact_is_unknown_not_false(self):
        result = c.evaluate("prestige = 10", self.FACTS)
        self.assertIsNone(result.state)
        self.assertEqual(result.leaves[0].reason, "brak danych: prestige")
        self.assertIsNone(self.state("NOT = { prestige = 10 }"))

    def test_kleene_and_or(self):
        self.assertFalse(self.state("prestige = 10 stability = 3"))
        self.assertIsNone(self.state("prestige = 10 stability = 1"))
        self.assertTrue(self.state("OR = { prestige = 10 stability = 1 }"))
        self.assertIsNone(self.state("OR = { prestige = 10 stability = 3 }"))
        self.assertFalse(self.state("NOT = { stability = 1 prestige = 10 }"))

    def test_lists_tags_and_booleans(self):
        self.assertTrue(self.state('has_dlc = "Rights of Man" has_country_flag = f1 tag = POL is_at_war = no'))
        self.assertFalse(self.state("owns_core_province = 263"))
        self.assertTrue(self.state("owns = 263 religion = catholic"))
        self.assertIsNone(self.state("has_reform = x"))

    def test_scopes(self):
        self.assertTrue(self.state("capital_scope = { development = 15 culture = polish religion = ROOT }"))
        self.assertIsNone(self.state("263 = { development = 5 }"))
        self.assertIsNone(self.state("LIT = { exists = yes }"))
        facts = dict(self.FACTS, countries={"LIT": {"exists": True}})
        self.assertTrue(self.state("LIT = { exists = yes }", facts))

    def test_any_and_all_owned_province_with_partial_data(self):
        self.assertTrue(self.state("any_owned_province = { culture = polish }"))
        self.assertIsNone(self.state("all_owned_province = { culture = polish }"))
        self.assertFalse(self.state("all_owned_province = { culture = czech }"))
        self.assertIsNone(self.state("any_owned_province = { culture = czech }"))

    def test_area_scope_uses_geography(self):
        geo = {"areas": {"test_area": [262, 263]}}
        result = c.evaluate("test_area = { type = all owned_by = ROOT }", self.FACTS, geo=geo)
        self.assertIsNone(result.state)
        self.assertIn("provinces[263]", result.leaves[0].reason)
        facts = dict(self.FACTS, provinces={262: {"owner": "POL"}, 263: {"owner": "BOH"}})
        self.assertFalse(c.evaluate("test_area = { type = all owned_by = ROOT }", facts, geo=geo).state)
        self.assertIsNone(c.evaluate("test_area = { type = all owned_by = ROOT }", facts).state)

    def test_calc_true_if_bounds(self):
        self.assertTrue(self.state("calc_true_if = { amount = 2 adm_tech = 5 stability = 1 prestige = 1 }"))
        self.assertIsNone(self.state("calc_true_if = { amount = 2 adm_tech = 5 stability = 5 prestige = 1 }"))
        self.assertFalse(self.state("calc_true_if = { amount = 3 adm_tech = 50 stability = 5 prestige = 1 }"))
        facts = dict(self.FACTS, allies=["A", "B"], countries={"A": {"religion": "catholic"},
                                                               "B": {"religion": "catholic"}})
        self.assertTrue(self.state("calc_true_if = { amount = 2 all_ally = { religion = catholic } }", facts))

    def test_counting_provinces(self):
        self.assertIsNone(self.state("num_of_owned_provinces_with = { value = 2 culture = polish }"))
        self.assertTrue(self.state("num_of_owned_provinces_with = { value = 1 culture = polish }"))
        facts = dict(self.FACTS, provinces={262: {"culture": "polish"}, 263: {"culture": "czech"}})
        self.assertFalse(self.state("num_of_owned_provinces_with = { value = 2 culture = polish }", facts))

    def test_if_else_chain(self):
        text = "if = { limit = { tag = POL } stability = 1 } else = { stability = 3 }"
        self.assertTrue(self.state(text))
        self.assertFalse(self.state(text, dict(self.FACTS, tag="LIT")))
        self.assertIsNone(self.state("if = { limit = { prestige = 5 } stability = 1 } else = { stability = 3 }"))
        self.assertTrue(self.state("if = { limit = { prestige = 5 } stability = 1 } else = { adm_tech = 3 }"))

    def test_builtin_scripted_trigger(self):
        self.assertTrue(self.state("is_free_or_tributary_trigger = yes"))
        self.assertFalse(self.state("is_free_or_tributary_trigger = no"))
        facts = dict(self.FACTS, is_subject=True, subject_type="vassal")
        self.assertFalse(self.state("is_free_or_tributary_trigger = yes", facts))

    def test_custom_scripted_trigger_with_parameters(self):
        scripted = {"my_check": "my_check = { stability = $level$ }"}
        self.assertTrue(c.evaluate("my_check = { level = 1 }", self.FACTS, scripted=scripted).state)
        self.assertFalse(c.evaluate("my_check = { level = 2 }", self.FACTS, scripted=scripted).state)

    def test_unsupported_is_unknown(self):
        result = c.evaluate("trade_share = { country = ROOT share = 20 }", self.FACTS)
        self.assertIsNone(result.state)
        self.assertTrue(result.leaves[0].reason.startswith("brak danych:"))


class SummaryTest(unittest.TestCase):
    def test_order_and_buckets(self):
        facts = {"tag": "POL", "stability": 0, "is_at_war": False}
        result = c.evaluate("stability = 1 prestige = 10 is_at_war = no OR = { tag = LIT tag = POL }", facts)
        summary = c.summary_pl(result)
        self.assertTrue(summary.startswith("Wynik: niespełniony."))
        failing, unknown, satisfied = (summary.index("Niespełnione"), summary.index("Nieznane"),
                                       summary.index("Spełnione"))
        self.assertLess(failing, unknown)
        self.assertLess(unknown, satisfied)
        self.assertIn("Stabilność co najmniej 1 – obecnie 0", summary)
        self.assertNotIn("Kraj to Lithuania", summary)  # failed option of a satisfied OR
        self.assertEqual([leaf.bucket for leaf in result.leaves if leaf.key == "prestige"], ["nieznane"])

    def test_negated_leaf_wording_and_scope_prefix(self):
        facts = {"tag": "POL", "flags": ["x"], "countries": {"MAZ": {"exists": True}}}
        result = c.evaluate("NOT = { has_country_flag = x } MAZ = { exists = no }", facts)
        texts = [leaf.text for leaf in result.leaves if leaf.bucket == "niespełnione"]
        self.assertEqual(texts, ["Kraj nie ma flagi `x`", "Dla kraju MAZ: Kraj nie istnieje"])

    def test_to_dict(self):
        data = c.evaluate("stability = 1", {"stability": 2}).to_dict()
        self.assertEqual(data["state"], "spełniony")
        self.assertEqual(data["leaves"][0]["bucket"], "spełnione")


class DatabaseTest(unittest.TestCase):
    def test_conditions_for_mission_with_series_and_split_chunks(self):
        first = "my_mission = {\n\ticon = x\n\ttrigger = {\n\t\tstability = 1"
        second = "\t\tadm_tech = 5\n\t}\n\teffect = { add_prestige = 5 }\n}"
        db = make_db([record("my_mission", "missions", first, 10, parent="potential = {\n\ttag = POL\n}"),
                      record("my_mission", "missions", second, 90, parent="potential = {\n\ttag = POL\n}")])
        blocks = c.conditions_for(db, "my_mission")
        self.assertEqual(set(blocks), {"trigger", "series_potential"})
        self.assertIn("adm_tech = 5", blocks["trigger"])
        self.assertEqual(blocks["series_potential"].strip(), "tag = POL")

    def test_conditions_for_decision_and_event_options(self):
        db = make_db([
            record("my_decision", "decisions", "my_decision = { potential = { tag = POL } allow = { stability = 1 } "
                   "effect = { } }", source="decisions/x.txt"),
            record("my.1", "events", "country_event = { id = my.1 trigger = { tag = POL } "
                   "option = { name = a trigger = { stability = 1 } } }", source="events/x.txt"),
        ])
        self.assertEqual(set(c.conditions_for(db, "my_decision")), {"potential", "allow"})
        self.assertEqual(set(c.conditions_for(db, "my.1")), {"trigger", "option[1]/trigger"})
        self.assertEqual(c.conditions_for(db, "my_decision", block="allow"), {"allow": "stability = 1"})
        self.assertEqual(c.conditions_for(db, "missing"), {})

    def test_geography_and_scripted_triggers(self):
        def map_record(symbol, text, path):
            item = record(symbol, "map", text, source=path)
            return item
        db = make_db([
            map_record("a_area", "a_area = {\n\t1 2 3\n}", "map/area.txt"),
            map_record("b_area", "b_area = { color = { 1 2 3 } 4 }", "map/area.txt"),
            map_record("r_region", "r_region = { areas = { a_area b_area } }", "map/region.txt"),
            map_record("s_superregion", "s_superregion = { r_region }", "map/superregion.txt"),
            record("t_trigger", "scripted_triggers", "t_trigger = { stability = 1 }",
                   source="common/scripted_triggers/x.txt"),
        ])
        geo = c.geography(db)
        self.assertEqual(geo["areas"], {"a_area": [1, 2, 3], "b_area": [4]})
        self.assertEqual(c.province_set("s_superregion", geo), [1, 2, 3, 4])
        self.assertEqual(c.scripted_triggers(db), {"t_trigger": "t_trigger = { stability = 1 }"})

    @unittest.skipUnless(BASELINE.exists(), "baseline index not built")
    def test_baseline_commonwealth_decision(self):
        with sqlite3.connect(BASELINE) as db:
            blocks = c.conditions_for(db, "pol_commonwealth")
            self.assertIn("allow", blocks)
            self.assertIn("potential", blocks)
            result = c.evaluate(blocks["allow"], {"tag": "POL", "stability": 0}, scripted=c.scripted_triggers(db))
            self.assertFalse(result.state)
            self.assertIn("Stabilność co najmniej 1", c.summary_pl(result))


if __name__ == "__main__":
    unittest.main()
