"""Warunki oceniane na żywym stanie kraju z Supportera: klucze z game_country_overview
(punkty ADM/DIP/MIL, skarbiec, siła robocza, legitymizacja, prestiż, stabilność) i przedziały
[min, max] dla wartości zaokrąglanych przez interfejs."""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import importlib.util
import os
import sqlite3
import unittest
from collections import Counter
from contextlib import closing

import conditions as c

FACTS_MODULE = Path(__file__).resolve().parents[4] / "eu4_supporter/rag/facts.py"
FULL_DB = os.environ.get("EU4_RAG_FULL_DB") or os.environ.get("EU4_RAG_DB")

# Wynik game_country_overview dla Polski 1445 (format CountrySetup.overview).
OVERVIEW = """Stan kraju POL, 1445.1.1:
Kraj: złoto 46, siła robocza 9,140, stabilność +1, prestiż +6, legitymizacja 100, korupcja 1; punkty ADM 50 / DIP 48 / MIL 48; dyplomaci 2/3, kupcy 0/2.
Rywale: DAN (Dania); wolne miejsca: 2 z 3.
Doradcy: wolne miejsca: DIP, MIL (zajęte — ADM: Jan Judycki).
Stany: Clergy (duchowieństwo): lojalność 49%, wpływ 18%, przywileje 0 / 6; Szlachta: lojalność 50%, wpływ 56%, przywileje 1 / 6; Burghers (mieszczanie): lojalność 49%, wpływ 14%, przywileje 0 / 6.
Ziemie korony: 30%; akcje: brak.
Wydarzenia: brak."""


def state(text, facts):
    return c.evaluate(text, facts).state


def load_facts_module():
    """eu4_supporter/rag/facts.py bez importu pakietu Supportera (moduł używa tylko biblioteki standardowej)."""
    spec = importlib.util.spec_from_file_location("supporter_rag_facts", FACTS_MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class MonarchPowerTest(unittest.TestCase):
    def test_power_points_are_at_least(self):
        for key in ("adm_power", "dip_power", "mil_power"):
            self.assertIs(state(f"{key} = 50", {key: 50}), True)
            self.assertIs(state(f"{key} = 50", {key: 49}), False)
            self.assertIs(state(f"{key} < 50", {key: 49}), True)
            self.assertIs(state(f"NOT = {{ {key} = 50 }}", {key: 10}), True)

    def test_missing_power_is_unknown_with_reason(self):
        result = c.evaluate("adm_power = 50", {"tag": "POL"})
        self.assertIsNone(result.state)
        self.assertEqual(result.leaves[0].reason, "brak danych: adm_power")
        self.assertEqual(result.leaves[0].bucket, "nieznane")

    def test_power_points_have_polish_phrases(self):
        self.assertEqual(c.explain("adm_power = 50"), ["- Punkty administracyjne (ADM) co najmniej 50"])
        self.assertEqual(c.explain("NOT = { mil_power = 100 }"), ["- Punkty wojskowe (MIL) mniej niż 100"])
        self.assertTrue(c.evaluator_supported("dip_power") and c.phrase_supported("dip_power"))


class OverviewKeysTest(unittest.TestCase):
    def test_exact_values_of_keys_read_from_the_topbar(self):
        facts = {"treasury": 150, "manpower": 9.14, "stability": 1, "prestige": 50, "legitimacy": 80,
                 "legitimacy_equivalent": 80, "corruption": 1}
        for text, expected in (("treasury = 100", True), ("treasury = 200", False), ("manpower = 10", False),
                               ("manpower = 9", True), ("stability = 1", True), ("stability = 2", False),
                               ("prestige = 50", True), ("legitimacy = 80", True), ("legitimacy = 81", False),
                               ("legitimacy_equivalent = 90", False), ("corruption = 2", False)):
            self.assertIs(state(text, facts), expected, text)


class RangeTest(unittest.TestCase):
    def test_range_is_known_only_when_every_value_agrees(self):
        facts = {"treasury": [45, 47]}
        self.assertIs(state("treasury = 45", facts), True)
        self.assertIs(state("treasury = 48", facts), False)
        self.assertIsNone(state("treasury = 46", facts))
        self.assertIs(state("treasury < 48", facts), True)
        self.assertIs(state("treasury < 45", facts), False)
        self.assertIsNone(state("treasury < 46", facts))
        self.assertIs(state("treasury > 44", facts), True)
        self.assertIs(state("treasury > 47", facts), None)  # równość na górnej granicy: nieznane
        self.assertIs(state("treasury > 50", facts), False)
        self.assertIs(state("NOT = { treasury = 50 }", facts), True)

    def test_range_reason_says_the_value_is_rounded(self):
        result = c.evaluate("legitimacy = 100", {"legitimacy": [99, 101]})
        self.assertIsNone(result.state)
        self.assertIn("zaokrąglona", result.leaves[0].reason)
        self.assertEqual(c.evaluate("stability = 1", {"stability": [2, 2]}).leaves[0].reason, "obecnie 2")

    def test_range_in_estate_mapping(self):
        facts = {"estate_loyalty": {"estate_church": [48, 50]}}
        self.assertIs(state("estate_loyalty = { estate = estate_church loyalty = 40 }", facts), True)
        self.assertIsNone(state("estate_loyalty = { estate = estate_church loyalty = 50 }", facts))
        self.assertIs(state("estate_loyalty = { estate = estate_church loyalty = 60 }", facts), False)

    def test_bad_range_is_not_a_number(self):
        result = c.evaluate("treasury = 10", {"treasury": [50, 10]})
        self.assertIsNone(result.state)
        self.assertIn("nieliczbowa", result.leaves[0].reason)


@unittest.skipUnless(FACTS_MODULE.is_file(), "brak eu4_supporter/rag/facts.py")
class OverviewFactsTest(unittest.TestCase):
    def test_overview_facts_drive_the_evaluator(self):
        facts = load_facts_module().facts_from_overview(OVERVIEW)
        text = ("tag = POL\nai = no\nstability = 1\nadm_power = 50\ntreasury = 40\nlegitimacy_equivalent = 90\n"
                "has_adm_advisor = yes\nestate_influence = { estate = estate_nobles influence = 50 }\n"
                "num_of_estate_privileges = { estate = estate_church value = 1 }\nis_year = 1444")
        result = c.evaluate(text, facts)
        self.assertEqual(Counter(leaf.bucket for leaf in result.leaves), Counter({"spełnione": 9, "niespełnione": 1}))
        self.assertEqual([leaf.key for leaf in result.leaves if leaf.bucket == "niespełnione"],
                         ["num_of_estate_privileges"])


@unittest.skipUnless(FULL_DB and Path(FULL_DB).is_file(), "brak pełnej bazy (EU4_RAG_FULL_DB)")
@unittest.skipUnless(FACTS_MODULE.is_file(), "brak eu4_supporter/rag/facts.py")
class PolishCommonwealthTest(unittest.TestCase):
    """Decyzja „Utwórz Rzeczpospolitą” (decisions/TheCommonwealth.txt) na faktach z samego overview."""

    @classmethod
    def setUpClass(cls):
        import tools
        cls.geo, cls.scripted, cls.terms = tools.condition_context(FULL_DB)
        with closing(sqlite3.connect(FULL_DB)) as db:
            cls.blocks = c.conditions_for(db, "pol_commonwealth")
        cls.module = load_facts_module()

    def buckets(self, facts):
        counts = {}
        for name, body in self.blocks.items():
            result = c.evaluate(body, facts, geo=self.geo, scripted=self.scripted, terms=self.terms)
            counts[name] = (result.state, Counter(leaf.bucket for leaf in result.leaves if leaf.bucket))
        return counts

    def test_overview_alone_settles_tag_ai_and_stability(self):
        counts = self.buckets(self.module.facts_from_overview(OVERVIEW))
        self.assertEqual(set(counts), {"potential", "allow"})
        potential_state, potential = counts["potential"]
        allow_state, allow = counts["allow"]
        # potential: tag = POL, NOT tag = HLR i trzy razy ai = no spełnione; flagi, PLC/LIT, ustawienia gry nieznane
        self.assertIsNone(potential_state)
        self.assertEqual(potential, Counter({"spełnione": 5, "nieznane": 5}))
        # allow: tylko stabilność (+1) wynika z overview; reszta (technologia, prowincje, unia z LIT…) nieznana
        self.assertIsNone(allow_state)
        self.assertEqual(allow, Counter({"spełnione": 1, "nieznane": 15}))

    def test_low_stability_blocks_the_decision(self):
        facts = self.module.facts_from_overview(OVERVIEW.replace("stabilność +1", "stabilność +0"))
        allow_state, allow = self.buckets(facts)["allow"]
        self.assertIs(allow_state, False)
        self.assertEqual(allow["niespełnione"], 1)

    def test_overview_merged_with_campaign_facts_is_fully_known(self):
        extra = {"adm_tech": 10, "flags": [], "is_subject": False, "is_nomad": False, "is_at_war": False,
                 "owned_provinces": [262, 257, 43, 1841], "core_provinces": [262, 257, 43, 1841],
                 "junior_partners": ["LIT"], "normal_or_historical_nations": True, "previous_tags": [],
                 "existing_tags": ["POL", "LIT"],
                 "countries": {"LIT": {"exists": True, "was_player": False, "num_of_cities": 30,
                                       "liberty_desire": 10},
                               "MAZ": {"exists": False}}}
        facts = self.module.merge_facts(self.module.facts_from_overview(OVERVIEW), extra)
        counts = self.buckets(facts)
        self.assertIs(counts["allow"][0], True)
        self.assertNotIn("nieznane", counts["allow"][1])


if __name__ == "__main__":
    unittest.main()
