import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import re
import sqlite3
import unittest

import lexicon_pl
from lexicon_pl import expand, families_for, fts_query, normalize, tags_for

ROOT = Path(__file__).resolve().parents[4]
BASELINE = ROOT / "outputs/eu4-gameplay/baseline/knowledge.sqlite3"


def english(question):
    return [entry["en"] for entry in expand(question, max_terms=40)]


class LexiconDataTest(unittest.TestCase):
    def test_size_and_shape(self):
        self.assertGreaterEqual(len(lexicon_pl.CONCEPTS), 400)
        for concept in lexicon_pl.CONCEPTS:
            self.assertTrue(concept["pattern"].isascii(), concept["pattern"])
            self.assertTrue(concept["en"] and all(term.strip() for term in concept["en"]), concept)
            self.assertTrue(concept["gloss"], concept)
            for tag in concept["tags"]:
                self.assertRegex(tag, r"^[A-Z][A-Z0-9]{2}$")

    def test_patterns_do_not_match_empty_text(self):
        for concept in lexicon_pl.CONCEPTS:
            self.assertIsNone(concept["regex"].search(""), concept["pattern"])

    def test_normalize_matches_search(self):
        import search
        for text in ("Zmęczenie wojną", "Łódź, Kraków", "RZECZPOSPOLITĄ"):
            self.assertEqual(normalize(text), search.normalize(text))
        self.assertEqual(lexicon_pl.MORPH_END.pattern, search.MORPH_END.pattern)


class InflectionTest(unittest.TestCase):
    def test_war_exhaustion_forms(self):
        for question in ("Jak zmniejszyć zmęczenie wojną?", "walka ze zmęczeniem wojną",
                         "zmeczenie wojna", "ZMĘCZENIA WOJNĄ"):
            self.assertEqual(english(question)[0], "war exhaustion", question)
        self.assertIn("war_exhaustion", expand("zmęczeniem wojną")[0]["symbols"])

    def test_coring(self):
        for question in ("ile kosztuje rdzeniowanie", "koszt rdzeniowania prowincji", "rdzeniowaniem"):
            self.assertIn("core creation", english(question), question)
        self.assertIn("core", english("czy mam rdzeń na tej prowincji"))

    def test_merchants(self):
        for question in ("skąd wziąć więcej kupców", "kupiec", "kupcy w węźle", "kupca"):
            self.assertIn("merchant", english(question), question)
        self.assertIn("tradenodes", families_for("skąd wziąć więcej kupców"))

    def test_commonwealth(self):
        for question in ("nie mogę uformować Rzeczpospolitej", "sojusz z Rzecząpospolitą",
                         "Rzeczypospolita Obojga Narodów", "rzeczpospolita"):
            self.assertIn("PLC", tags_for(question), question)
        self.assertNotIn("POL", tags_for("Rzeczpospolita"))

    def test_trade_center_beats_generic_trade(self):
        found = expand("co daje centrum handlu")
        self.assertEqual(found[0]["en"], "center of trade")
        self.assertEqual(found[0]["matched"], "centrum handlu")
        self.assertNotIn("trade", [entry["en"] for entry in found])

    def test_compound_head_keeps_neighbour(self):
        terms = english("jak zmniejszyć wpływ szlachty")
        self.assertIn("estate influence", terms)
        self.assertIn("nobility", terms)

    def test_countries_and_tags(self):
        self.assertEqual(tags_for("Jak Osmanowie mają walczyć z Mamelukami?"), ["TUR", "MAM"])
        self.assertEqual(tags_for("Węgry, Litwa i Moskwa"), ["HUN", "LIT", "MOS"])
        self.assertEqual(tags_for("Gram Turcją"), ["TUR"])
        self.assertIn("UKR", tags_for("Czy Ruś może być wasalem?"))
        self.assertIn("POL", tags_for("jak grać POL"))
        self.assertEqual(tags_for("ABC XYZ"), [])


class FalsePositiveTest(unittest.TestCase):
    def test_common_sentences_have_no_concepts(self):
        for question in (
            "Mam wrażenie, że gra jest za trudna, jak zacząć?",
            "W tym stanie rzeczy nie wiem, co robić dalej",
            "Z góry dzięki za pomoc",
            "Rozwiń proszę odpowiedź",
            "jak zamknąć okno i przejrzeć dane?",
            "nie działa mi zapis gry, dziwny błąd",
            "Daj mi listę opcji w tym menu",
        ):
            self.assertEqual(expand(question), [], question)

    def test_word_start_anchor(self):
        self.assertNotIn("peace", english("niepokoje w prowincji"))
        self.assertNotIn("Ruthenia", english("Prusy"))
        self.assertNotIn("Portugal", english("port w Lizbonie"))
        self.assertNotIn("copper", english("między nami"))
        self.assertNotIn("holy order", english("zakończyć wojnę"))
        self.assertNotIn("government", english("rzadko"))


class QueryTest(unittest.TestCase):
    QUESTIONS = (
        "Jak zmniejszyć zmęczenie wojną?", "ile kosztuje rdzeniowanie", "skąd wziąć więcej kupców",
        "co daje centrum handlu", "nie mogę uformować Rzeczpospolitej", 'cudzysłów " i gwiazdka * oraz (nawias)',
        "AND OR NOT NEAR", "Czy -1 + 2 = 3? ^^ :: {title}", "ąęśćż", "x", "Defender of the Faith: obrońca wiary",
        "kolumna: title : body", "a" * 300,
    )

    def test_fts_query_is_valid_fts5(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE VIRTUAL TABLE lookup USING fts5(title, symbol, location, body, "
                   "tokenize='unicode61 remove_diacritics 2')")
        db.execute("INSERT INTO lookup VALUES ('War exhaustion', 'war_exhaustion', '', 'monthly war exhaustion')")
        db.execute("INSERT INTO lookup VALUES ('Center of Trade', 'center_of_trade', '', 'trade node')")
        for question in self.QUESTIONS:
            query = fts_query(question)
            if query:
                db.execute("SELECT count(*) FROM lookup WHERE lookup MATCH ?", (query,)).fetchone()
        rows = db.execute("SELECT title FROM lookup WHERE lookup MATCH ?",
                          (fts_query("Jak zmniejszyć zmęczenie wojną?"),)).fetchall()
        self.assertEqual(rows, [("War exhaustion",)])

    def test_fts_query_shape(self):
        query = fts_query("Jak zmniejszyć zmęczenie wojną w Kastylii pod Grenadą Mameluków?")
        self.assertIn('"war exhaustion"', query)
        self.assertIn('"castile"', query)
        for part in query.split(" OR "):
            self.assertRegex(part, r'^"[a-z0-9 ]+"\*?$')

    def test_leftover_polish_words_become_prefix_terms(self):
        query = fts_query("Jak działa kontrabanda w Hormuzie")
        self.assertIn('"kontraband"*', query)
        self.assertIn('"hormuz"', query)

    def test_expand_contract(self):
        found = expand("Jak działa agresywna ekspansja i koalicja we Francji?", max_terms=3)
        self.assertEqual(len(found), 3)
        self.assertEqual([entry["en"] for entry in found], ["aggressive expansion", "coalition", "France"])
        for entry in found:
            self.assertEqual(set(entry) >= {"en", "symbols", "families", "matched", "weight"}, True)
            self.assertIsInstance(entry["weight"], float)
        self.assertEqual(expand("koalicja", max_terms=0), [])

    def test_generic_terms_come_after_specific(self):
        terms = english("Czy w czasie wojny podatki wojenne zmniejszają zmęczenie wojną?")
        self.assertLess(terms.index("war taxes"), terms.index("war"))
        self.assertLess(terms.index("war exhaustion"), terms.index("war"))


@unittest.skipUnless(BASELINE.is_file(), "baseline index not built")
class BaselineValidationTest(unittest.TestCase):
    def test_every_term_symbol_and_tag_exists(self):
        report = lexicon_pl.validate(BASELINE)
        self.assertEqual(report["zero_hit_terms"], [])
        self.assertEqual(report["missing_symbols"], [])
        self.assertEqual(report["missing_tags"], [])
        self.assertEqual(report["families_unknown"], [])
        self.assertEqual(report["tag_name_mismatch"], [])


if __name__ == "__main__":
    unittest.main()
