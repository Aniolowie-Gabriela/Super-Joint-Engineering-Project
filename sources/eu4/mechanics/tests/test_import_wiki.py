import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import inspect
import json
import subprocess
import tempfile
import unittest

import mwparserfromhell as mw

import build_index
import import_wiki as wiki

ROOT = Path(__file__).resolve().parents[4]
DUMP = ROOT / "outputs/eu4-wiki-pilot/input/wiki-20260410.xml.zst"
SCRIPT = Path(wiki.__file__).resolve()


def render(text, **data):
    return wiki.clean_block(wiki.wiki_text(mw.parse(text), wiki.Render(**data)))


def page(title, text, pageid, namespace=0, redirect=None):
    redirect_tag = f'<redirect title="{redirect}" />' if redirect else ""
    return (f"<page><title>{title}</title><ns>{namespace}</ns><id>{pageid}</id>{redirect_tag}"
            f"<revision><id>{pageid * 10}</id><timestamp>2026-01-01T00:00:00Z</timestamp>"
            f"<text>{text}</text></revision></page>")


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


TRADE = escape("""{{Version|1.37}}
{{icon|trade}} '''Trade''' moves {{icon|ducats}} {{green|+5}} income.
== Trade power ==
{{SVersion|1.36}}
Trade power comes from provinces, merchants, light ships and many modifiers; it decides who collects the value of a node.
=== Merchants ===
{{Expansion|dom}}
Merchants add {{green|+2}} {{icon|trade power}}.
{| class="wikitable"
! Source !! Power
|-
| Merchant || {{green|+2}}
|-
| {{anchor|Caravan}} Caravan power || {{red|−1}}
|}
== Trade nodes ==
Nodes are linked.
[[Category:Economy]]
[[Category:Game concepts]]""")

TEMPLATES = {
    "Template:Icon/t": escape("""<includeonly>{{#switch:{{{1}}}
| trade = [[File:Trade.png|link=Trade|{{{w|28px}}}]]
| trade power = [[File:Trade power.png|link=Trade power|{{{w|28px}}}]]
}}</includeonly>"""),
    "Template:Icon/d": escape("""<includeonly>{{#switch:{{{1}}}
| ducats = [[File:Ducats.png|link=Ducats|{{{w|28px}}}]]
| dom
| domination = [[File:Domination.png|link=Domination|{{{w|28px}}}]]
}}</includeonly>"""),
    "Template:Gain power": escape("<includeonly>gains {{{1|10}}} {{#if:{{{mil|}}}|military|diplomatic}} power</includeonly>"
                                  "<noinclude>[[Category:Text templates]]</noinclude>"),
}


def fixture_dump(folder):
    pages = [
        page("Trade", TRADE, 1),
        page("AE", "#REDIRECT [[Aggressive expansion]]", 2, redirect="Aggressive expansion"),
        page("Aggressive expansion", "#REDIRECT [[Trade#Trade_power]]", 3, redirect="Trade"),
        page("Caravan", "#REDIRECT [[Trade#Caravan]]", 4, redirect="Trade"),
        page("Commerce", "#REDIRECT [[Trade]]", 5, redirect="Trade"),
        page("Trade (disambiguation)", escape("'''Trade''' may mean many things, see [[Trade]] and [[Trade nodes]]. "
                                              * 4 + "{{disambiguation}}"), 6),
        page("Cool Mod", escape("{{Mod header|Cool Mod}}" + "Mod text that is long enough to keep. " * 20), 7),
        page("Cool Mod/Ideas", escape("Mod ideas text that is long enough to keep. " * 20), 8),
        page("Old thing", escape("{{version|1.20}}\n" + "Old mechanic text described here for testing. " * 20
                                 + "\n{{gain power|5}} and {{gain power|mil=yes}}."), 9),
        page("Stub", "Tiny.", 10),
    ]
    pages += [page(title, text, 100 + number, namespace=10) for number, (title, text) in enumerate(TEMPLATES.items())]
    path = Path(folder) / "dump.xml"
    path.write_text('<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/">' + "".join(pages) + "</mediawiki>",
                    encoding="utf-8")
    return path


class TemplateRendering(unittest.TestCase):
    def test_color_and_flag_templates_keep_their_text(self):
        self.assertEqual(render("Gain {{green|+5}} and {{red|−1}} for {{flag|France}}."),
                         "Gain +5 and −1 for France.")
        self.assertEqual(render("{{flag|France|0}} France"), "France")

    def test_icon_names_unit_only_when_text_does_not(self):
        icons = {"adm": "Administrative power", "stability": "Stability"}
        self.assertEqual(render("Gain {{icon|adm}} 50.", icons=icons), "Gain Administrative power 50.")
        self.assertEqual(render("Gain {{green|+1}} {{icon|adm}} per month", icons=icons),
                         "Gain +1 Administrative power per month")
        self.assertEqual(render("* {{icon|stability}} {{green|+1}} stability", icons=icons), "* +1 stability")
        self.assertEqual(render("the {{icon|stability}} stability cost", icons=icons), "the stability cost")

    def test_data_boxes_become_labelled_lines(self):
        text = render("{{Event|version=1.37|event_id=x.1|event_name=Big Event|event_text=Something happens."
                      "|mtth=12 months|options={{Option|option_text=Accept|effect=* gains {{green|10}} prestige}}}}")
        self.assertIn("Event: Big Event", text)
        self.assertIn("Mean time to happen: 12 months", text)
        self.assertIn("Option: Accept\n* gains 10 prestige", text)
        self.assertNotIn("1.37", text)

    def test_unknown_template_keeps_plain_arguments(self):
        context = wiki.Render()
        text = wiki.clean_block(wiki.wiki_text(mw.parse("A {{mystery|first|second|image=x.png}} B"), context))
        self.assertEqual(text, "A first second B")
        self.assertEqual(context.unhandled["mystery"], 1)

    def test_navigation_and_layout_templates_are_dropped(self):
        self.assertEqual(render("{{box wrapper}}{{Country navbox|Europe}}{{mpos|x=1|y=1|name=A}}Text{{clear}}"),
                         "Text")

    def test_template_body_is_expanded_with_parameters(self):
        bodies = {"gain power": "gains {{{1|10}}} {{#if:{{{mil|}}}|military|diplomatic}} power"}
        self.assertEqual(render("{{gain power|5}}; {{gain power|mil=yes}}", bodies=bodies),
                         "gains 5 diplomatic power; gains 10 military power")

    def test_parser_functions_pick_branches(self):
        self.assertEqual(render("{{#if:|yes|no}} {{#ifeq:a|a|same|diff}} {{#switch:b|a=1|b|c=2|#default=3}}"),
                         "no same 2")

    def test_table_rows_become_header_value_lines(self):
        table = "{|\n! Name !! Tax !! Note\n|-\n| rowspan=2 | Paris || 5 || big\n|-\n| 3 || small\n|}"
        self.assertEqual(render(table), "Name: Paris; Tax: 5; Note: big\nName: Paris; Tax: 3; Note: small")


class Sections(unittest.TestCase):
    def test_sections_keep_path_versions_dlc_and_tables(self):
        context = wiki.Render(icons={"dom": "Domination"})
        article_version, sections = wiki.xml_sections(TRADE.replace("&lt;", "<").replace("&gt;", ">")
                                                      .replace("&amp;", "&"), context)
        self.assertEqual(article_version, "1.37")
        headings = [section.heading for section in sections]
        self.assertEqual(headings, ["", "Trade power", "Merchants", "Trade nodes"])
        merchants = sections[2]
        self.assertEqual(merchants.path, "Trade power > Merchants")
        self.assertEqual(sections[1].version, "1.36")
        self.assertEqual(merchants.dlc_notes, ["DLC: Domination"])
        self.assertIn("Source: Merchant; Power: +2", merchants.lines)
        self.assertIn("Caravan", merchants.anchors)
        self.assertIn("Nodes are linked.", sections[3].lines)

    def test_long_sections_split_on_line_boundaries(self):
        body = "\n".join(f"Line {number} " + "x" * 300 for number in range(40))
        parts = wiki.split_text(body, 3600)
        self.assertGreater(len(parts), 3)
        self.assertTrue(all(len(part) <= 3600 for part in parts))
        self.assertEqual("\n".join(parts), body)
        self.assertTrue(all(wiki.split_text("y" * 9000, 3600)) and
                        all(len(part) <= 3600 for part in wiki.split_text("y. " * 3000, 3600)))

    def test_records_mark_old_versions_stale_and_prefix_nested_paths(self):
        sections = [wiki.Section(lines=["Lead text."]),
                    wiki.Section("Merchants", "Merchants", "1.36", [], ["Merchant text."], 3, "Trade power > Merchants")]
        records = list(wiki.article_records("Trade", 1, 2, "xml", sections, "1.24"))
        self.assertEqual([record["chunk_id"] for record in records], ["1:2:0", "1:2:1"])
        self.assertTrue(records[0]["stale"])
        self.assertFalse(records[1]["stale"])
        self.assertEqual(records[1]["text"], "Trade power > Merchants\nMerchant text.")
        self.assertEqual(records[1]["source_url"], "https://eu4.paradoxwikis.com/Trade#Merchants")


class DumpImport(unittest.TestCase):
    def test_all_mode_maps_redirects_skips_pages_and_reports(self):
        with tempfile.TemporaryDirectory() as folder:
            stats = {}
            records = wiki.import_dump(fixture_dump(folder), stats=stats, license_name="CC BY-SA 3.0")
        titles = {record["title"] for record in records}
        self.assertEqual(titles, {"Trade", "Old thing"})
        self.assertEqual(stats["skipped_by_reason"],
                         {"mod": 2, "disambiguation": 1, "too_short": 1})
        by_heading = {record["heading"]: record for record in records if record["title"] == "Trade"}
        self.assertIn("AE", by_heading["Trade power"]["aliases"])
        self.assertIn("Aggressive expansion", by_heading["Trade power"]["aliases"])
        self.assertIn("Caravan", by_heading["Merchants"]["aliases"])
        self.assertTrue(all("Commerce" in record["aliases"] for record in by_heading.values()))
        self.assertIn("Commerce", by_heading[""]["tags"])
        self.assertEqual(by_heading[""]["categories"], ["Economy", "Game concepts"])
        self.assertIn("Economy", by_heading["Trade nodes"]["tags"])
        self.assertEqual(by_heading[""]["text"], "Trade moves Ducats +5 income.")
        old = next(record for record in records if record["title"] == "Old thing")
        self.assertTrue(old["stale"] and old["article_stale"])
        self.assertIn("gains 5 diplomatic power and gains 10 military power.", old["text"])
        self.assertEqual(stats["redirects"]["mapped"], 4)
        self.assertIn("top_unhandled_templates", stats)

    def test_records_are_accepted_by_build_index(self):
        with tempfile.TemporaryDirectory() as folder:
            dump = fixture_dump(folder)
            output = Path(folder) / "wiki.jsonl"
            result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--xml", str(dump), "--all",
                                     "--workers", "2", "--output", str(output)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            stats = json.loads(wiki.stats_path(output).read_text(encoding="utf-8"))
            self.assertEqual(stats["articles_imported"], 2)
            # Atlas-line build_index takes the game version as a second argument.
            needs_version = len(inspect.signature(build_index.wiki_records).parameters) > 1
            built = list(build_index.wiki_records(output, "1.37.5.0") if needs_version
                         else build_index.wiki_records(output))
        self.assertEqual(len(built), stats["chunks"])
        self.assertTrue(all(record["family"] == "wiki" and len(record["text"]) <= 3600 for record in built))

    def test_page_mode_still_requires_existing_titles(self):
        with tempfile.TemporaryDirectory() as folder:
            dump = fixture_dump(folder)
            records = list(wiki.from_xml(dump, ["Trade"], None, None))
            self.assertEqual({record["title"] for record in records}, {"Trade"})
            with self.assertRaises(ValueError):
                list(wiki.from_xml(dump, ["Missing page"], None, None))


@unittest.skipUnless(DUMP.is_file(), "brak lokalnego zrzutu EU4 Wiki")
class RealDump(unittest.TestCase):
    def test_relations_section_gets_ae_alias(self):
        records = wiki.import_dump(DUMP, ["Relations"])
        section = next(record for record in records if record["heading"] == "Aggressive expansion")
        self.assertIn("AE", section["aliases"])
        self.assertTrue(all(len(record["text"]) <= 3600 for record in records))


if __name__ == "__main__":
    unittest.main()
