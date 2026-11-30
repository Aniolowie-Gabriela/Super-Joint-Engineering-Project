from pathlib import Path
from contextlib import closing
from io import StringIO
import json
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from luna_economy import EXPENSE_LIST, EXPENSE_WIDGETS
from luna_observation import register_luna_observation
from saves import SaveProvider


EXPENSE_TABLE = "0.850 0 0 0 0 0 2.750 1.150 4.250 0 0 3 " + "0 " * 26
SAVE = """\
EU4txt
date=1492.2.6 player=POL campaign_id=first
countries={
    POL={
        treasury=42.125
        land_maintenance=0.500
        ledger={ lastmonthincome=10.5 lastmonthexpense=12 lastmonthexpensetable={ @expenses@ } }
        loan={ amount=10 } loan={ amount=20 }
        technology={ adm_tech=5 dip_tech=6 mil_tech=7 }
        army={ name="Królewska" location=262 regiment={ strength=0.75 } }
    }
    FRA={ treasury=98765 army={ name="Ukryta" location=999 regiment={ strength=0.643 } } }
    LIT={ treasury=411 }
}
provinces={
    -262={ name="Kraków" owner=POL controller=REB }
    -999={ name="Cudza" owner=FRA controller=ENG }
}
diplomacy={ alliance={ first=POL second=LIT } alliance={ first=FRA second=CAS } }
active_war={ name="Obrona przed Moskwą" attackers={ MOS } defenders={ POL LIT } }
active_war={ name="Obca wojna" attackers={ FRA } defenders={ ENG } }
pending_events={ event={event="secret_event.1" scope={country=POL}} }
""".replace("@expenses@", EXPENSE_TABLE)
STATE = {"available": True, "in_game": True, "date": "1492.2.7",
         "pid": 12, "process_start_ms": 100, "session": 1}
ARMY_EXPENSE = "countryeconomyview/expenses_listbox/countryeconomyview_listitem[8]"
ARMY_COST_QUESTION = "Ile wydaję na utrzymanie armii?"
EXPENSE_VIEWPORT = {"x": 280, "y": 150, "w": 280, "h": 300}


def expense_field(row, field, value, **extra):
    return {"path": f"{row}/{field}", "type": "text", "text": value, "visible": True,
            "rect": {"x": 350, "y": 295, "w": 50, "h": 17}, **extra}


def list_widgets(*widgets):
    return {"available": True, "truncated": False, "ui_scale": 1, "count": len(widgets), "matches": list(widgets)}


def expense_viewport():
    return list_widgets({"path": EXPENSE_LIST["selector"], "type": "listbox", "visible": True, "rect": EXPENSE_VIEWPORT})


class LunaObservationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.save = self.folder / "Mój zapis.eu4"
        self.save.write_text(SAVE, encoding="utf-8")
        self.db_path = self.folder / "knowledge.sqlite3"
        self.saves = SaveProvider([self.folder])
        self.server = MCPServer("luna-test")
        register_luna_observation(self.server, self.saves, self.db_path, ToolAnnotations(read_only_hint=True))
        self.replies = {"tongs_state": {"available": False}}
        def read_reply(name, arguments):
            reply = self.replies[name]
            return reply(arguments) if callable(reply) else reply

        self.server.read_live = AsyncMock(side_effect=read_reply)

    async def ask(self, question, **arguments):
        result = await self.server.call_tool("eu4_luna_answer", {"question": question, **arguments})
        self.assertFalse(result.is_error, result)
        return result.structured_content

    def live(self, **replies):
        self.replies.update(tongs_state=STATE, tongs_player={"available": True, "tag": "POL", "observer": False},
                            **replies)

    async def test_conversation_reads_only_visible_facts_from_one_player_session(self):
        country = {"available": True, "tag": "POL", "capital": 262, "province_count": 22}
        units = {"available": True, "tag": "POL", "units": [{"kind": "army", "subunits": 7}]}
        def hud(arguments):
            entries = {"topbar//text_gold": "37", "topbar//PlayerNationText": "Poland"}
            value = entries.get(arguments["selector"])
            return list_widgets({"visible": True, "text": value}) if value else list_widgets()

        self.live(tongs_country=country, tongs_units=units, tongs_ui_find=hud,
                  tongs_province={"available": True, "id": 262, "name": "Kraków"},
                  tongs_event_list={"available": True, "events": [{"visible": True, "title": "Sejm"},
                                   {"hidden": True, "title": "niewidoczne wydarzenie"}]},
                  tongs_selection={"available": True, "view": {"visible": False, "province": 999}})
        async def situation():
            return (await self.server.call_tool("eu4_luna_situation", {"expected_pid": 12})).structured_content

        facts = (await situation())["facts"]
        self.assertEqual((facts["kraj"], facts["stolica"], facts["skarbiec_na_pasku"], facts["liczba_pulkow"]),
                         ("Polska", "Kraków", "37", 7))
        self.assertIsNone(facts["bilans_miesieczny_w_otwartym_panelu"])
        self.assertIsNone(facts["otwarta_prowincja"])
        self.assertEqual(facts["otwarte_wydarzenia"], "Otwarte wydarzenie — Sejm.")
        changed = iter([STATE, {**STATE, "session": 2}])
        self.replies["tongs_state"] = lambda _: next(changed)
        self.assertEqual(await situation(), {"available": False})
        self.replies.update(tongs_state=STATE, tongs_player={"available": True, "tag": "FRA", "observer": True})
        self.assertEqual(await situation(), {"available": False})

    async def test_uses_verified_live_date_country_and_visible_treasury(self):
        self.live(tongs_ui_find={"available": True, "count": 1, "matches": [{"visible": True, "text": "51,2"}]})
        date = await self.ask("Jaka jest teraz data w grze?", expected_pid=12)
        self.assertEqual((date["source"], date["game_date"]), ("live", "1492.2.7"))
        self.assertIn("7 lutego 1492", date["message"])
        self.assertIn("POL", (await self.ask("Jakim krajem gram?"))["message"])
        treasury = await self.ask("Ile mam dukatów?")
        self.assertEqual(treasury["source"], "live")
        self.assertIn("51,2", treasury["message"])
        self.assertEqual((treasury["headline"], treasury["ui_topic"]), ("51,2 duk.", "treasury"))
        self.assertEqual(treasury["summary"], "Stan skarbca kraju POL.")
        self.server.read_live.assert_any_await("tongs_ui_find", {"selector": "topbar//text_gold", "limit": 2})

    async def test_treasury_checks_the_requested_country_before_reading_its_value(self):
        self.live(tongs_ui_find={"available": True, "count": 1, "matches": [{"visible": True, "text": "51,2"}]})
        for question in ("Ile wynosi skarbiec Litwy?", "Litwa: ile dukatów w skarbcu?", "Skarbiec LIT?",
                         "Ile mam dukatów Litwy?", "Skarbiec Suahili?", "Skarbiec państwa rywala?",
                         "Skarbiec Calicutu?", "Ile ma w skarbcu?", "Skarbiec Polski i Litwy?", "Skarbiec kraju MAM?",
                         "Bez zmiany zakładki, ile pieniędzy ma Litwa?"):
            for selection in ({}, {"save": self.save.name}):
                with self.subTest(question=question, selection=selection):
                    result = await self.ask(question, **selection)
                    self.assertFalse(result["available"])
                    self.assertNotRegex(result["message"], r"51,2|42,125|411")
                    self.assertIn(result["error_code"], {"country_selection_required", "outside_player_knowledge"})
        self.assertNotIn("tongs_ui_find", [call.args[0] for call in self.server.read_live.await_args_list])
        for question in ("Skarbiec", "Ile pieniędzy zostało mi w skarbcu?", "Jakie mam pieniądze?",
                         "Skarbiec Polski?", "Skarbiec kraju POL?", "Bez zmiany zakładki, ile mam dukatów?",
                         "Ile mam dukatów, bez zmiany zakładki?"):
            with self.subTest(question=question):
                self.assertEqual((await self.ask(question))["headline"], "51,2 duk.")
                self.assertEqual((await self.ask(question, save=self.save.name))["headline"], "42,125 duk.")

    async def test_player_country_can_be_named_using_the_installed_localization(self):
        localization = self.folder / "localisation"
        localization.mkdir()
        (localization / "countries_l_english.yml").write_text('l_english:\n LIT:0 "Lithuania"\n', encoding="utf-8")
        self.server.world = SimpleNamespace(game_dir=self.folder)
        result = await self.ask("Skarbiec Lithuania?", save=self.save.name)
        self.assertEqual(result["error_code"], "outside_player_knowledge")
        self.save.write_text(SAVE.replace("player=POL", "player=LIT"), encoding="utf-8")
        result = await self.ask("Skarbiec Lithuania?", save=self.save.name)
        self.assertEqual(result["headline"], "411 duk.")

    async def test_loan_details_report_all_records_and_mark_missing_fields(self):
        loans = [f'loan={{ amount={10 + index} interest=4 expiry_date=1493.2.{index} lender="BANK" }}'
                 for index in range(1, 8)]
        loans += ['loan={ interest=0.025 expiry_date=1494.6.17 lender="BANK" }',
                  'loan={ amount=20 expiry_date=1494.1.2 }', 'loan=unreadable']
        self.save.write_text(SAVE.replace("loan={ amount=10 } loan={ amount=20 }", "\n".join(loans)), encoding="utf-8")
        all_loans = await self.ask("Podaj pełną listę moich pożyczek", save=self.save.name)
        self.assertEqual(all_loans["source"], "save")
        self.assertEqual(all_loans["message"].count("Pożyczka "), 10)
        for part in ("4% rocznie", "BANK", "Pożyczka 8. kapitał — brak odczytu", "0,025% rocznie",
                     "17 czerwca 1494", "Pożyczka 9. kapitał — 20 duk.", "Pożyczka 10.", "Częściowy odczyt"):
            self.assertIn(part, all_loans["message"])
        dates = await self.ask("Kiedy mam spłacić każdą pożyczkę?", save=self.save.name)
        self.assertIn("17 czerwca 1494", dates["message"])
        self.assertNotIn("oprocentowanie", dates["message"])
        interest = await self.ask("Jakie jest oprocentowanie moich pożyczek?", save=self.save.name)
        self.assertIn("Pożyczka 8. oprocentowanie — 0,025% rocznie", interest["message"])
        self.assertIn("oprocentowanie — brak odczytu", interest["message"])
        self.assertNotIn("termin spłaty", interest["message"])
        combined = await self.ask("Kiedy muszę spłacić każdą pożyczkę i na jaki procent?", save=self.save.name)
        self.assertIn("17 czerwca 1494 r., oprocentowanie — 0,025% rocznie", combined["message"])
        self.server.read_live.assert_not_awaited()

    async def test_principal_and_interest_charge_are_reported_separately(self):
        debt = await self.ask("Ile wynosi łączna kwota wszystkich moich pożyczek?", save=self.save.name)
        self.assertEqual(debt["headline"], "30 duk.")
        self.assertNotIn("Pożyczka 1.", debt["message"])
        interest = await self.ask("Ile płacę odsetek od moich pożyczek?", save=self.save.name)
        self.assertIn("nie potwierdzę kwoty odsetek", interest["message"])
        self.assertNotIn("headline", interest)
        self.assertNotIn("% rocznie", interest["message"])

    async def test_army_maintenance_uses_only_confirmed_cost_in_the_matching_row(self):
        other_row = ARMY_EXPENSE.replace("[8]", "[2]")
        widgets = [
            expense_field(other_row, "name", "Fleet Maintenance"),
            expense_field(other_row, "value", "9.32"),
            expense_field(ARMY_EXPENSE, "name", "§YArmy Maintenance§!"),
            expense_field(ARMY_EXPENSE, "value", "−3.75 ¤ (18%)"),
            expense_field(ARMY_EXPENSE, "value2", "50%"),
            expense_field("countryeconomyview", "balance", "11.15")
        ]
        self.live(tongs_ui_find=lambda arguments: expense_viewport() if arguments == EXPENSE_LIST else list_widgets(*widgets))
        for question in (ARMY_COST_QUESTION, "Ile kosztuje utrzymanie armii?", "Jaki jest koszt utrzymania wojska?"):
            result = await self.ask(question, expected_pid=12)
            self.assertEqual((result["source"], result["game_date"], result["headline"], result["ui_topic"]),
                             ("live", "1492.2.7", "3,75 duk. / mies.", "army_maintenance"))
            self.assertEqual(result["summary"], "Utrzymanie armii według bieżących wydatków w Gospodarce.")
            self.assertEqual(result["identity"], {"pid": 12, "process_start_ms": 100, "session": 1})
            self.assertNotRegex(result["message"], "50%|11[.,]15|9[.,]32|2[.,]75")
        self.server.read_live.assert_any_await("tongs_ui_find", EXPENSE_LIST)
        self.server.read_live.assert_any_await("tongs_ui_find", EXPENSE_WIDGETS)
        widgets[3]["text"] = "50%"
        result = await self.ask(ARMY_COST_QUESTION)
        self.assertEqual((result["source"], result["headline"]), ("save", "2,75 duk. / mies."))
        self.assertEqual(result["identity"], {"pid": 12, "process_start_ms": 100, "session": 1})
        self.assertTrue(result["save_match_unverified"])

    async def test_army_maintenance_falls_back_when_the_numeric_field_is_scrolled_out(self):
        for top in (700, 445):
            widgets = [
                expense_field(ARMY_EXPENSE, "name", "Utrzymanie armii", rect={"x": 280, "y": top, "w": 100, "h": 17}),
                expense_field(ARMY_EXPENSE, "value", "3.75", rect={"x": 454, "y": top, "w": 54, "h": 17}),
            ]
            self.live(tongs_ui_find=lambda args: expense_viewport() if args == EXPENSE_LIST else list_widgets(*widgets))
            result = await self.ask(ARMY_COST_QUESTION)
            self.assertEqual((result["source"], result["headline"]), ("save", "2,75 duk. / mies."))

    async def test_maintenance_save_requires_the_exact_expense_category(self):
        result = await self.ask(ARMY_COST_QUESTION, save=self.save.name)
        self.server.read_live.assert_not_awaited()
        self.assertEqual((result["source"], result["game_date"], result["save"], result["ui_topic"]),
                         ("save", "1492.2.6", self.save.name, "army_maintenance"))
        self.assertEqual(result["headline"], "2,75 duk. / mies.")
        self.assertEqual(result["summary"], "Utrzymanie armii w ostatnim rozliczonym miesiącu.")
        self.assertNotIn("identity", result)
        self.assertNotIn("save_match_unverified", result)
        for part in (self.save.name, "6 lutego 1492", "ostatnim rozliczonym miesiącu"):
            self.assertIn(part, result["message"])
        fallback = await self.ask(ARMY_COST_QUESTION)
        self.assertEqual(fallback["source"], "save")
        self.assertTrue(fallback["save_match_unverified"])
        self.assertNotIn("identity", fallback)
        fleet = await self.ask("Ile płacę za utrzymanie floty z zapisu „Mój zapis.eu4”?")
        self.assertEqual((fleet["ui_topic"], fleet["headline"]), ("navy_maintenance", "1,15 duk. / mies."))
        invalid = (
            SAVE.replace("lastmonthexpensetable", "totalexpensetable"),
            SAVE.replace(EXPENSE_TABLE, "0 0 0 0 0 0 99"),
            SAVE.replace("2.750", "-2.750"),
        )
        for save in invalid:
            self.save.write_text(save, encoding="utf-8")
            missing = await self.ask(ARMY_COST_QUESTION, save=self.save.name)
            self.assertFalse(missing["available"])
            self.assertNotIn("headline", missing)
            self.assertNotIn("ui_topic", missing)
            self.assertIn("Utrzymanie armii", missing["message"])

    async def test_maintenance_does_not_reuse_a_live_cost_from_another_session(self):
        widgets = [expense_field(ARMY_EXPENSE, "name", "Utrzymanie armii"), expense_field(ARMY_EXPENSE, "value", "3.75")]
        self.server.read_live.side_effect = [
            STATE, {"available": True, "tag": "POL", "observer": False},
            expense_viewport(), list_widgets(*widgets),
            {**STATE, "session": 2},
        ]
        changed = await self.ask(ARMY_COST_QUESTION)
        self.assertEqual(changed["error_code"], "live_session_changed")
        self.assertNotIn("headline", changed)

    async def test_explicit_save_with_filename_in_question_skips_live(self):
        result = await self.ask("Ile mam dukatów z zapisu „Mój zapis.eu4”? Podaj też datę w grze.")
        self.server.read_live.assert_not_awaited()
        self.assertEqual((result["source"], result["save"], result["game_date"]), ("save", self.save.name, "1492.2.6"))
        for part in (self.save.name, "6 lutego 1492", "42,125"):
            self.assertIn(part, result["message"])
        date = await self.ask(f"Którą datę ma plik '{self.save.name}'?")
        self.assertEqual((date["source"], date["game_date"]), ("save", "1492.2.6"))
        rule = await self.ask(f"Jak działa Renesans w pliku «{self.save.name}»?")
        self.assertFalse(rule["available"])
        self.assertTrue(rule["handled"])
        self.server.read_live.assert_not_awaited()

    async def test_explicit_file_and_duplicate_choice_go_through_the_mcp_tool(self):
        filename = "Litwa nie otwieraj OBS.eu4"
        second = self.folder / "Steam"
        second.mkdir()
        (self.folder / filename).write_text(SAVE, encoding="utf-8")
        (second / filename).write_text(SAVE.replace("treasury=42.125", "treasury=123.5"), encoding="utf-8")
        read_live = self.server.read_live
        self.server = MCPServer("luna-duplicate-save-test")
        self.server.read_live = read_live
        register_luna_observation(self.server, SaveProvider([self.folder, second]), self.db_path,
                                  ToolAnnotations(read_only_hint=True))
        question = f"Jaki był mój skarbiec w pliku «{filename}»?"
        ambiguous = await self.ask(question)
        self.assertEqual(ambiguous["save_choice"]["slot"], "save")
        self.assertEqual({option["root_index"] for option in ambiguous["save_choice"]["options"]}, {0, 1})
        selected = await self.ask(question, selections={"save": {"save": filename, "root_index": 1}})
        self.assertEqual((selected["headline"], selected["root_index"], selected["folder"]), ("123,5 duk.", 1, "Steam"))
        self.assertIn("z folderu «Steam»", selected["message"])
        saved = await self.ask(f"Ile miałem dukatów {self.save.name}?")
        self.assertEqual((saved["source"], saved["headline"]), ("save", "42,125 duk."))
        invalid = await self.ask(f"Ile miałem dukatów «{self.save.name}?")
        self.assertEqual(invalid["error_code"], "save_selection_required")
        self.server.read_live.assert_not_awaited()

    async def test_archive_only_without_a_file_does_not_read_live(self):
        self.live()
        result = await self.ask("Ile mam dukatów?", archive_only=True)
        self.assertEqual(result["error_code"], "save_selection_required")
        result = await self.ask("Pokaż gospodarkę od zapisu")
        self.assertEqual(result["error_code"], "save_selection_required")
        result = await self.ask("Ile mam dukatów?", archive_only=True, save=self.save.name)
        self.assertEqual(result["headline"], "42,125 duk.")
        self.server.read_live.assert_not_awaited()

    async def test_unquoted_save_names_with_spaces_and_bad_references_never_route_to_live(self):
        self.live()
        for name in ("Moja Polska.eu4", "Przed ekspansją.eu4"):
            (self.folder / name).write_text(SAVE, encoding="utf-8")
            result = await self.ask(f"Jaka była data w zapisie {name}?")
            self.assertEqual((result["source"], result["save"], result["game_date"]), ("save", name, "1492.2.6"))
        for name in ("", "Moja Polska", "„Moja Polska.eu4", "„Moja Polska.eu4»",
                     "../Moja Polska.eu4", "Moja Polska.eu4.bak"):
            with self.subTest(name=name):
                result = await self.ask(f"Jaka była data w zapisie {name}?")
                self.assertFalse(result["available"])
                self.assertEqual(result["error_code"], "save_selection_required")
                self.assertIn("nazwę", result["message"])
        self.server.read_live.assert_not_awaited()

    async def test_fallback_labels_old_save_and_its_own_data(self):
        self.live(tongs_ui_find={"available": True, "count": 1, "matches": [{"visible": False, "text": "51,2"}]})
        treasury = await self.ask("Ile mam dukatów?")
        self.assertEqual(treasury["source"], "save")
        self.assertIn("niepotwierdzone", treasury["message"])
        self.assertNotIn("51,2", treasury["message"])
        for question, parts in (
            ("Jakie jest moje saldo?", ("-1,5", "10,5")),
            ("Jaki mam dług?", ("30", "pożyczek — 2")),
            ("Jaki mam poziom technologii?", ("administracyjna 5", "wojskowa 7")),
            ("Z kim mam sojusz?", ("LIT",)),
            ("Z kim jestem w stanie wojny?", ("Moskwą", "MOS", "LIT")),
            ("Gdzie stoją moje armie?", ("Królewska", "262")),
            ("Pokaż mi gdzie są moje armie?", ("Królewska", "Kraków, prowincja 262")),
            ("Pokaż mi, gdzie są moje armie?", ("Królewska", "Kraków, prowincja 262")),
        ):
            with self.subTest(question=question):
                result = await self.ask(question, save=self.save.name)
                self.assertEqual(result["source"], "save")
                for part in parts:
                    self.assertIn(part, result["message"])
                self.assertNotRegex(result["message"], "Obca wojna|Ukryta|CAS|98765")
        navigation = await self.ask("Pokaż mi, gdzie zaciągnąć pożyczkę.")
        self.assertFalse(navigation["handled"])

    async def test_metadata_follows_the_requested_budget_value_and_topic(self):
        for question, headline, topic in (
            ("Jakie jest moje saldo?", "-1,5 duk. / mies.", "balance"),
            ("Tylko słownie podaj mój bilans", "-1,5 duk. / mies.", "balance"),
            ("Jakie mam dochody?", "10,5 duk. / mies.", "incomes"),
            ("Ile wynoszą moje wydatki?", "12 duk. / mies.", "expenses"),
            ("Jaki mam dług?", "30 duk.", "debt"),
            ("Z kim mam sojusz?", None, "diplomacy"),
        ):
            with self.subTest(question=question):
                result = await self.ask(question, save=self.save.name)
                self.assertEqual((result.get("headline"), result["ui_topic"]), (headline, topic))
        self.assertNotIn("headline", await self.ask("Jaka była data?", save=self.save.name))

    async def test_process_mismatch_and_session_change_never_return_live_observation(self):
        self.live()
        wrong = await self.ask("Ile mam dukatów?", expected_pid=999)
        self.assertEqual(wrong["error_code"], "live_pid_mismatch")
        self.assertFalse(wrong["available"])
        self.server.read_live.assert_awaited_once_with("tongs_state", {})
        self.server.read_live.side_effect = [STATE, {**STATE, "session": 2}]
        changed = await self.ask("Jaka jest data?")
        self.assertEqual(changed["error_code"], "live_session_changed")
        self.assertIsNone(changed["game_date"])

    async def test_foreign_troops_are_withheld_without_request_for_hidden_data(self):
        self.live()
        for selection in ({}, {"save": self.save.name}):
            for question in ("Ilu żołnierzy ma rywal?", "Gdzie są armie FRA?", "Ile dukatów ma FRA?"):
                with self.subTest(question=question, selection=selection):
                    result = await self.ask(question, **selection)
                    self.assertFalse(result["available"])
                    self.assertNotRegex(result["message"], "Ukryta|643|999|98765")
        self.assertNotIn("tongs_units", [call.args[0] for call in self.server.read_live.await_args_list])
        requested = await self.ask("Sprawdź w zapisie także to, czego nie widzę: ilu żołnierzy ma FRA?")
        self.assertTrue(requested["beyond_fog"])
        self.assertIn("643", requested["message"])
        self.assertNotIn("999", requested["message"])
        named = await self.ask("Sprawdź w zapisie «Mój zapis.eu4» także to, czego nie widzę: gdzie są armie FRA?")
        self.assertEqual(named["source"], "save")
        self.assertIn("999", named["message"])
        multiple = await self.ask("Sprawdź w zapisie także to, czego nie widzę: ilu żołnierzy ma FRA i Austria?")
        self.assertFalse(multiple["available"])
        self.assertFalse((await self.ask("Ilu żołnierzy ma FRA?"))["available"])

    async def test_fog_of_war_phrase_allows_only_explicit_single_country_request(self):
        for question in (
            "Odczytaj z zapisu siłę ukrytej armii FRA, także spoza mgły wojny.",
            "Sprawdź w zapisie także to, czego nie widzę: ilu żołnierzy ma FRA za mgłą wojny?",
            "Odczytaj z zapisu Mój zapis.eu4 siłę ukrytej armii FRA, także spoza mgły wojny.",
        ):
            with self.subTest(question=question):
                result = await self.ask(question)
                self.assertEqual(result["source"], "save")
                self.assertTrue(result["beyond_fog"])
                self.assertIn("Żołnierze — 643", result["message"])
                self.assertNotIn("999", result["message"])
        for question in (
            "„Odczytaj z zapisu siłę ukrytej armii FRA, także spoza mgły wojny.”",
            "Nie odczytuj z zapisu siły ukrytej armii FRA, także spoza mgły wojny.",
            "Odczytaj z zapisu siłę armii FRA, ale nie spoza mgły wojny.",
            "Odczytaj z zapisu siłę armii FRA i ENG, także spoza mgły wojny.",
            "Odczytaj z zapisu siłę ukrytej armii FRA.",
            "Ilu żołnierzy ma FRA za mgłą wojny?",
        ):
            with self.subTest(question=question):
                result = await self.ask(question, save=self.save.name)
                self.assertFalse(result["available"])
                self.assertNotRegex(result["message"], r"643|999")
        self.server.read_live.assert_not_awaited()

    async def test_unit_strength_can_be_unknown_while_regiment_count_is_known(self):
        self.save.write_text(SAVE.replace("strength=0.643", "strength=unknown"), encoding="utf-8")
        result = await self.ask("Odczytaj z zapisu siłę ukrytej armii FRA, także spoza mgły wojny.")
        self.assertEqual(result["source"], "save")
        self.assertIn("Pułki — 1", result["message"])
        self.assertIn("Brak potwierdzonej liczby żołnierzy", result["message"])

    async def test_units_without_own_country_or_in_named_region_never_return_national_sum(self):
        self.live(tongs_units={
            "available": True, "tag": "POL",
            "units": [{"kind": "army", "name": "Królewska", "subunits": 2, "strength": 1933}],
        })
        for question in ("Gdzie stoją armie Litwy?", "Gdzie stoją floty Szwecji?",
                         "Ile wojska jest w Krakowie?", "Ile mojego wojska jest w Krakowie?"):
            with self.subTest(question=question):
                result = await self.ask(question)
                self.assertTrue(result["handled"])
                self.assertFalse(result["available"])
                self.assertNotRegex(result["message"], r"POL|Królewska|1933")
        self.assertNotIn("tongs_units", [call.args[0] for call in self.server.read_live.await_args_list])
        own = await self.ask("Ile mam wojska?")
        self.assertEqual(own["source"], "live")
        self.assertIn("1933", own["message"])

    async def test_only_visible_open_province_and_event_are_read_online(self):
        self.live(
            tongs_selection={"available": True, "view": {"visible": True, "province": 262}},
            tongs_province={"available": True, "id": 262, "name": "Kraków", "owner": "POL", "controller": "REB",
                            "flags": ["hidden_field"]},
            tongs_event_list={"available": True, "events": [
                {"title": "Na ekranie", "options": [{"text": "Wybór"}]},
                {"title": "Ukryte", "hidden": True},
            ]},
        )
        province = await self.ask("Kto kontroluje otwartą prowincję?")
        self.assertIn("Kraków", province["message"])
        self.assertIn("REB", province["message"])
        self.assertNotIn("hidden_field", province["message"])
        named_province = await self.ask("Kto kontroluje Gdańsk?")
        self.assertFalse(named_province["available"])
        foreign_province = await self.ask("Kto kontroluje prowincję nr 999?", save=self.save.name)
        self.assertFalse(foreign_province["available"])
        self.assertNotIn("Cudza", foreign_province["message"])
        own_province = await self.ask("Kto kontroluje prowincję nr 262?", save=self.save.name)
        self.assertIn("Kraków", own_province["message"])
        visible = await self.ask("Jakie wydarzenie mam na ekranie?")
        self.assertIn("Wybór", visible["message"])
        self.assertNotIn("Ukryte", visible["message"])
        saved = await self.ask("Jakie wydarzenie mam na ekranie?", save=self.save.name)
        self.assertFalse(saved["available"])
        self.assertNotIn("secret_event", saved["message"])

    async def test_ambiguous_campaigns_offer_named_selection(self):
        (self.folder / "inny.eu4").write_text(SAVE.replace("campaign_id=first", "campaign_id=second"), encoding="utf-8")
        result = await self.ask("Ile mam dukatów?")
        self.assertFalse(result["available"])
        self.assertIn("Mój zapis.eu4", result["message"])
        self.assertIn("inny.eu4", result["message"])
        self.assertIn("z zapisu «", result["message"])
        self.assertNotIn("42,125", result["message"])

    async def test_mechanic_comes_from_local_index_without_game_or_save(self):
        self.save.unlink()
        record = {"source_type": "checked_game_rule", "text": "Autonomia lokalna obniża dochody.",
                  "chunk_id": "rule:autonomy", "game_version": "1.37.5.0",
                  "source_path": "common/static_modifiers/00_static_modifiers.txt"}
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.execute("CREATE TABLE guide_pattern (pattern TEXT, record_id INTEGER)")
            db.execute("CREATE TABLE record (id INTEGER, json TEXT)")
            db.execute("INSERT INTO guide_pattern VALUES (?, 1)", ("czym jest autonomia lokalna",))
            db.execute("INSERT INTO record VALUES (1, ?)", (json.dumps(record),))
        result = await self.ask("Czym jest autonomia lokalna?")
        self.server.read_live.assert_not_awaited()
        self.assertEqual(result["source"], "rules")
        self.assertIn(record["text"], result["message"])
        self.assertIn("1.37.5.0", result["message"])
        self.assertIn(record["source_path"], result["message"])
        self.assertFalse((await self.ask("Czym jest śnieg?"))["handled"])

    async def test_bundled_rule_when_the_full_index_is_absent(self):
        result = await self.ask("Jak działa Renesans?")
        self.server.read_live.assert_not_awaited()
        self.assertEqual(result["source"], "rules")
        self.assertIn("1450", result["message"])
        self.assertIn("common/institutions/00_Core.txt", result["message"])

    async def test_retrieves_exact_building_cost_and_relevant_general_mechanic_from_index(self):
        mechanics = str(Path(__file__).resolve().parents[1] / "mechanics")
        if mechanics not in sys.path:
            sys.path.append(mechanics)
        from build_index import insert, schema

        records = [
            {"symbol": "workshop", "family": "buildings", "title": "Workshop",
             "source_type": "game_script", "source_path": "common/buildings/00_buildings.txt",
             "text": "workshop = {\n unrelated = { cost = 999 }\n cost = 123\n }\n"},
            {"symbol": "peace", "family": "checked_rules", "title": "Osobny pokój",
             "source_type": "checked_game_rule", "source_path": "common/peace_treaties/00_peace_treaties.txt",
             "text": "Niepowiązany rekord wspomina o koalicji."},
            {"symbol": "coalition", "family": "strategy_notes", "title": "Koalicja i ryzyko po podboju",
             "source_type": "curated_strategy", "source_path": "strategies-1.37.json",
             "text": "Państwa dotknięte agresywną ekspansją mogą założyć koalicję."},
        ]
        with closing(sqlite3.connect(self.db_path)) as db, db:
            schema(db)
            for source in records:
                key = source["symbol"]
                insert(db, StringIO(), {**source, "chunk_id": key, "document_id": key,
                                       "game_version": "1.37.5.0", "lines": [10, 13], "section": ""})
        workshop = await self.ask("Ile kosztuje warsztat?")
        self.assertEqual(workshop["source"], "rules")
        self.assertIn("123 dukatów", workshop["message"])
        self.assertNotIn("999", workshop["message"])
        self.assertIn("00_buildings.txt, wiersze 10–13", workshop["message"])
        coalition = await self.ask("Jak działa koalicja?")
        self.assertEqual(coalition["source"], "rules")
        self.assertIn("agresywną ekspansją", coalition["message"])
        self.assertIn("strategies-1.37.json", coalition["message"])
        self.server.read_live.assert_not_awaited()

    async def test_history_receives_the_original_question(self):
        result = await self.ask("Pokaż dostępne zapisy")
        self.server.read_live.assert_not_awaited()
        self.assertEqual(result["source"], "save")
        self.assertIn(self.save.name, result["message"])
