import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest import mock

import script_terms
from extensions import REQUIRED

TRIGGERS = """\
## scope = country
###Returns true if country's treasury contains at least X ducats.
alias[trigger:treasury] = int

## scope = country
###Returns true if country's treasury contains at least X ducats.
alias[trigger:treasury] = scope[country]

## scope = { country province }
###Returns true if the specified variable is at least X.
alias[trigger:check_variable] = {
\t## cardinality = 0..2
\t###Inner description must not leak.
\twhich = value[variable] # comment
\tvalue = float
}

## scope = country
###Dangling description separated by a blank line.

alias[trigger:no_description] = bool

## scope = country
###Generic advisor trigger.
alias[trigger:<advisor_type>] = int[1..5]

alias[trigger:scope_field] = { alias_name[trigger] = alias_match_left[trigger] }
"""

SCOPE_LINKS = """\
## scope = country
## push_scope = province
###Scopes to one province owned by the current scope.
alias[trigger:any_owned_province] = {
\talias_name[trigger] = alias_match_left[trigger]
}

## scope = { country province }
## push_scope = country
###Refers to the country tags.
alias[effect:enum[country_tags]] = {
\talias_name[effect] = alias_match_left[effect]
}
"""

EFFECTS = """\
## scope = country
###Adds ducats to the current scope. Can also subtract.
alias[effect:add_treasury] = float
"""

MODIFIERS = """\
modifiers = {
\tdiscipline = country
\tlocal_tax_modifier = province
}

## scope = country
###Modifies the warscore cost.
alias[modifier:discipline] = float
"""

SCOPES = """
scopes = {
    Country = {
        aliases = { country }
    }
    "Trade Node" = {
        aliases = { trade_node tradenode }
        is_subscope_of = { province }
    }
}
"""

LOCALISATION = """\
l_english:
 MODIFIER_DISCIPLINE:0 "Discipline"
 LOCAL_TAX_MODIFIER:0 "§YLocal Tax Modifier§!"
"""

GAME_SCRIPT = """\
mission = {
\ttrigger = {
\t\ttreasury = 500 # treasury = 1 in a comment does not count
\t\tany_owned_province = { base_tax = 5 }
\t}
\teffect = { add_treasury = 100 }
}
"""


def write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def make_config(root):
    write(root, "triggers.cwt", TRIGGERS)
    write(root, "scope_links.cwt", SCOPE_LINKS)
    write(root, "effects.cwt", EFFECTS)
    write(root, "modifiers.cwt", MODIFIERS)
    write(root, "scopes.cwt", SCOPES)
    write(root, ".git/HEAD", "ref: refs/heads/master\n")
    write(root, ".git/packed-refs", "# pack-refs with: peeled\n" + "ab" * 20 + " refs/remotes/origin/master\n")


def make_game(root):
    write(root, "localisation/text_l_english.yml", "﻿" + LOCALISATION)
    write(root, "missions/test_missions.txt", GAME_SCRIPT)


class ParserTest(unittest.TestCase):
    def test_split_alias_handles_brackets_in_name(self):
        self.assertEqual(script_terms.split_alias("alias[trigger:enum[country_tags]] = { a = b }"),
                         ("trigger", "enum[country_tags]", "{ a = b }"))
        self.assertEqual(script_terms.split_alias("alias[effect:add_treasury] = float"),
                         ("effect", "add_treasury", "float"))
        self.assertIsNone(script_terms.split_alias("types = {"))

    def test_triggers_variants_options_and_descriptions(self):
        rows = script_terms.parse_cwt("triggers.cwt", TRIGGERS)
        treasury = [row for row in rows if row["name"] == "treasury"]
        self.assertEqual([row["value_syntax"] for row in treasury], ["int", "scope[country]"])
        self.assertEqual(treasury[0]["scopes"], ["country"])
        self.assertEqual((treasury[0]["source_line"], treasury[0]["source_end"]), (1, 3))
        variable = next(row for row in rows if row["name"] == "check_variable")
        self.assertEqual(variable["scopes"], ["country", "province"])
        self.assertEqual(variable["description"], "Returns true if the specified variable is at least X.")
        self.assertEqual(variable["value_syntax"], "{ which = value[variable] value = float }")
        self.assertEqual(variable["source_end"], 16)
        lonely = next(row for row in rows if row["name"] == "no_description")
        self.assertEqual((lonely["description"], lonely["scopes"]), ("", []))
        self.assertFalse(any(row["name"] == "which" for row in rows))

    def test_scope_links_get_own_kind(self):
        rows = script_terms.parse_cwt("scope_links.cwt", SCOPE_LINKS)
        link = rows[0]
        self.assertEqual((link["kind"], link["context"], link["push_scope"]), ("scope_link", "trigger", "province"))
        self.assertEqual(rows[1]["name"], "enum[country_tags]")
        self.assertTrue(script_terms.is_generic(rows[1]["name"]))

    def test_modifiers_block_and_alias_merge(self):
        rows = script_terms.parse_cwt("modifiers.cwt", MODIFIERS)
        self.assertEqual(len(rows), 3)
        entries = {entry["name"]: entry for entry in script_terms.group_terms(rows)}
        self.assertEqual(entries["discipline"]["descriptions"], ["Modifies the warscore cost."])
        self.assertEqual(entries["discipline"]["options"]["category"], "country")
        self.assertEqual(entries["local_tax_modifier"]["scopes"], ["province"])
        self.assertEqual(entries["local_tax_modifier"]["rows"][0]["source_line"], 3)

    def test_scopes_file(self):
        rows = script_terms.parse_cwt("scopes.cwt", SCOPES)
        self.assertEqual([row["name"] for row in rows], ["Country", "Trade Node"])
        self.assertEqual(rows[1]["scopes"], ["trade_node", "tradenode"])
        self.assertEqual(rows[1]["options"], {"is_subscope_of": ["province"]})

    def test_value_gloss(self):
        self.assertEqual(script_terms.value_gloss("int[1..5]"), "liczba całkowita od 1 do 5")
        self.assertEqual(script_terms.value_gloss("enum[country_tags]"), "tag kraju")
        self.assertIn("kraj", script_terms.value_gloss("scope[country]"))
        self.assertEqual(script_terms.value_gloss("<culture>"), "identyfikator typu culture z plików gry")
        self.assertEqual(script_terms.value_gloss("something_odd"), "")

    def test_commit_from_packed_refs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            make_config(root)
            with mock.patch.dict(os.environ, {"EU4_CWTOOLS_COMMIT": ""}):
                self.assertEqual(script_terms.commit_of(root), "ab" * 20)
            self.assertIsNone(script_terms.commit_of(root / "missing"))


class ContributeTest(unittest.TestCase):
    def run_contribute(self, config, game):
        db = sqlite3.connect(":memory:")
        records, log = [], {}
        with mock.patch.dict(os.environ, {"EU4_CWTOOLS_DIR": str(config), "EU4_CWTOOLS_COMMIT": ""}):
            script_terms.contribute(db, game, "1.37.5.0", records.append, log)
        return db, records, log

    def test_skips_without_game_or_config(self):
        with tempfile.TemporaryDirectory() as temp:
            db, records, log = self.run_contribute(Path(temp) / "none", Path(temp))
            db.close()
            self.assertIn("skipped", log)
            self.assertEqual(records, [])
            db, records, log = self.run_contribute(Path(temp), None)
            db.close()
            self.assertIn("skipped", log)

    def test_records_table_and_lookup(self):
        with tempfile.TemporaryDirectory() as temp:
            config, game = Path(temp) / "cwtools", Path(temp) / "game"
            make_config(config)
            make_game(game)
            db, records, log = self.run_contribute(config, game)
            with closing(db):
                self.assertEqual(log["commit"], "ab" * 20)
                by_id = {record["chunk_id"]: record for record in records}
                for record in records:
                    self.assertFalse([key for key in REQUIRED if key not in record], record["chunk_id"])
                    self.assertLessEqual(len(record["text"]), script_terms.MAX_TEXT)
                    self.assertEqual(record["license"], "MIT")
                self.assertNotIn("cwtools:trigger:scope_field", by_id)

                treasury = by_id["cwtools:trigger:treasury"]
                self.assertEqual(treasury["title"], "Warunek (trigger): treasury")
                self.assertEqual(treasury["lines"], [1, 7])
                self.assertEqual(treasury["source_url"], "https://github.com/cwtools/cwtools-eu4-config/blob/"
                                 + "ab" * 20 + "/triggers.cwt#L1-L7")
                self.assertIn("Zakresy, w których działa: country (kraj)", treasury["text"])
                self.assertIn("występuje ok. 1 razy", treasury["text"])
                self.assertIn("warunek", treasury["tags"])

                discipline = by_id["cwtools:modifier:discipline"]
                self.assertEqual(discipline["title"], "Modyfikator: discipline (Discipline)")
                self.assertIn("Discipline", discipline["aliases"])
                tax = by_id["cwtools:modifier:local_tax_modifier"]
                self.assertEqual(tax["title"], "Modyfikator: local_tax_modifier (Local Tax Modifier)")
                self.assertIn("nie występuje w skryptach gry", tax["text"])
                self.assertIn("przełącza zakres na: province", by_id["cwtools:scope_link:any_owned_province"]
                              ["text"].lower())
                self.assertIn("3 warunków i 1 efektów", by_id["cwtools:scope:Country"]["text"])

                found = script_terms.lookup_term(db, "TREASURY")
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0]["value_syntax"], ["int", "scope[country]"])
                self.assertEqual(found[0]["game_key_count"], 1)
                self.assertEqual(found[0]["variants"], 2)
                self.assertEqual(script_terms.lookup_term(db, "treasury", kind="effect"), [])
                self.assertEqual(script_terms.lookup_term(db, "any_owned_province")[0]["push_scope"], ["province"])
                terms = script_terms.load_terms(db)
                self.assertIn("add_treasury", terms)
                self.assertEqual(terms["discipline"][0]["display_name"], "Discipline")
                count = db.execute("SELECT count(*) FROM script_term").fetchone()[0]
                self.assertEqual(count, sum(log["definitions"].values()))

    def test_helpers_without_table(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.assertEqual(script_terms.lookup_term(db, "treasury"), [])
            self.assertEqual(script_terms.load_terms(db), {})
        self.assertEqual(script_terms.load_terms(Path("does/not/exist.sqlite3")), {})


REAL_CONFIG = script_terms.DEFAULT_DIR


@unittest.skipUnless((REAL_CONFIG / "triggers.cwt").is_file(), "brak klonu cwtools-eu4-config")
class RealConfigTest(unittest.TestCase):
    def test_counts_match_alias_lines(self):
        rows, _ = script_terms.collect(REAL_CONFIG)
        for name, kind in (("triggers.cwt", "trigger"), ("effects.cwt", "effect")):
            text = (REAL_CONFIG / name).read_text(encoding="utf-8-sig")
            expected = sum(1 for line in text.splitlines() if line.startswith(f"alias[{kind}:"))
            self.assertEqual(sum(1 for row in rows if row["source_file"] == name), expected)
        treasury = [row for row in rows if row["name"] == "treasury" and row["kind"] == "trigger"]
        self.assertTrue(treasury and treasury[0]["scopes"] == ["country"])
        self.assertTrue(json.dumps(treasury[0]["description"]).startswith('"Returns true'))


if __name__ == "__main__":
    unittest.main()
