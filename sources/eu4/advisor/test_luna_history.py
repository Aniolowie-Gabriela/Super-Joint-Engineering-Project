from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest

from campaign_checkpoints import _digest, _load, _write_marker
from luna_history import answer_history
from saves import SaveProvider


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.saves = SaveProvider([self.root])

    def _write(self, name, *, date="1444.11.11", player="POL", campaign="test-campaign",
               fields="treasury=17.2 loan={ amount=24.6 }", wars=""):
        campaign_field = f'campaign_id="{campaign}"' if campaign is not None else ""
        path = self.root / name
        path.write_text(f"EU4txt\ndate={date} player={player} {campaign_field}\n"
                        f"countries={{ {player}={{ {fields} }} }}\n{wars}\n", encoding="utf-8")
        return path

    def _point(self, label="Przed wojną"):
        path = self._write(f"luna_wojna_{'a' * 32}.eu4")
        file = self.saves._files()[0]
        _, info = _load(self.saves, file)
        _write_marker(file, info, label, _digest(file))
        return path

    async def _answer(self, text, *, save=None, selections=None):
        return await answer_history(text, self.saves, save, selections)

    async def test_list_existing_files_and_marked_points(self):
        marked = self._point()
        regular = self._write("Pokój toruński.eu4", date="1445.1.2")
        for question in ("Jakie mam zapisy?", "Pokaż dostępne zapisy", "Luna, jakie mam punkty porównania?"):
            result = await self._answer(question)
            self.assertTrue(result["available"])
            self.assertIn(marked.name, result["message"])
            self.assertIn(regular.name, result["message"])
            self.assertIn("1445.1.2", result["message"])
            self.assertNotIn("test-campaign", result["message"])
            if "punkty porównania" in question:
                self.assertIn("Przed wojną", result["message"])
        result = await self._answer("Pokaż listę punktów kontrolnych.")
        self.assertIn("Przed wojną", result["message"])
        self.assertNotIn(regular.name, result["message"])

    async def test_empty_list_and_unrelated_questions(self):
        result = await self._answer("Jakie mam zapisy?")
        self.assertEqual(result, {"handled": True, "available": False, "source": "unavailable",
                                  "message": "Brak lokalnych zapisów EU4 do porównania.", "game_date": None, "save": None})
        self.assertIsNone(await self._answer("Ile mam dukatów w zapisie «gra.eu4»?"))
        self.assertIsNone(await self._answer("Co się zmieniło w aktualizacji?"))
        self.assertIsNone(await self._answer("Porównaj Francję z Anglią."))

    async def test_empty_save_is_listed_without_a_date_and_cannot_be_compared(self):
        (self.root / "pusty.eu4").touch()
        self._write("gra.eu4")
        listing = await self._answer("Jakie mam zapisy?")
        self.assertIn("«pusty.eu4» (brak daty gry)", listing["message"])
        result = await self._answer("Porównaj pusty.eu4 z gra.eu4")
        self.assertFalse(result["available"], result)
        self.assertIsNone(result["game_date"])

    async def test_normal_saves_show_visible_deltas_and_both_dates(self):
        first = self._write("Przed wojną.eu4")
        second = self._write("Po wojnie.eu4", date="1445.1.2", fields="treasury=23.5",
                             wars='active_war={ name="Wojna gracza" attackers={ POL } defenders={ TEU } }\n'
                                  'active_war={ name="Obca wojna" attackers={ ENG } defenders={ FRA } }')
        contents = {path.name: path.read_bytes() for path in (first, second)}
        for text in (
            'Porównaj «Przed wojną.eu4» z «Po wojnie.eu4».',
            'Luna, porównaj proszę zapis „Przed wojną.eu4” z zapisem "Po wojnie.eu4".',
            'Porownaj Przed wojną.eu4 z Po wojnie.eu4',
            'Porównaj „Po wojnie.eu4” z „Przed wojną.eu4”',
        ):
            result = await self._answer(text)
            self.assertEqual((result["handled"], result["available"], result["source"], result["game_date"], result["save"]),
                             (True, True, "save", "1445.1.2", second.name), result)
            message = result["message"]
            self.assertIn("«Przed wojną.eu4» (1444.11.11) → «Po wojnie.eu4» (1445.1.2)", message)
            self.assertIn("17,2 → 23,5 (+6,3)", message)
            self.assertIn("Liczba pożyczek — 1 → 0 (-1)", message)
            self.assertIn("Aktywne wojny — 0 → 1 (+1)", message)
            self.assertIn("Wojna gracza", message)
            self.assertIn("rozgałęzień rozgrywki", message)
            self.assertNotIn("Obca wojna", message)
            self.assertNotIn("test-campaign", message)
        self.assertEqual({path.name: path.read_bytes() for path in self.root.iterdir()}, contents)

    async def test_missing_field_preserves_known_side_with_no_delta(self):
        self._write("przed.eu4", fields="treasury=0 loan={ amount=24.6 }")
        self._write("po.eu4", fields="loan={ interest=2 }", date="1445.1.2")
        result = await self._answer("Porównaj przed.eu4 z po.eu4")
        self.assertTrue(result["available"], result)
        self.assertIn("Skarbiec (dukaty) — 0 → brak danych.", result["message"])
        self.assertIn("Dług (dukaty) — 24,6 → brak danych.", result["message"])
        self.assertIn("Brak danych w obu zapisach", result["message"])

    async def test_compare_marked_label_and_require_its_verified_contents(self):
        marked = self._point()
        self._write("Po wojnie.eu4", date="1445.1.2")
        result = await self._answer('Co się zmieniło od punktu „Przed wojną”?')
        self.assertTrue(result["available"], result)
        self.assertIn(marked.name, result["message"])
        self.assertIn("Przed wojną", result["message"])
        marked.write_bytes(marked.read_bytes().replace(b"treasury=17.2", b"treasury=18.2"))
        result = await self._answer('Porównaj «Przed wojną» z «Po wojnie.eu4».')
        self.assertFalse(result["available"], result)
        self.assertIn("różni się od zweryfikowanego punktu", result["message"])

    async def test_distinct_files_same_campaign_and_same_country_are_required(self):
        self._write("przed.eu4")
        self._write("inne.eu4", date="1445.1.2", campaign="another")
        self._write("nieznany.eu4", date="1445.1.3", campaign=None)
        self._write("inny-kraj.eu4", date="1445.1.4", player="FRA")
        for name, text in (
            ("inne.eu4", "różnych kampanii"),
            ("nieznany.eu4", "Brak potwierdzonej daty, kampanii lub kraju"),
            ("inny-kraj.eu4", "POL i FRA"),
            ("przed.eu4", "Wskaż dwa różne pliki"),
        ):
            result = await self._answer(f"Porównaj przed.eu4 z {name}")
            self.assertFalse(result["available"], result)
            self.assertIn(text, result["message"])
            self.assertNotIn("Skarbiec", result["message"])

    async def test_since_requires_a_later_game_date_regardless_of_modified_time(self):
        base = self._write("przed.eu4", date="1444.11.11")
        older = self._write("starszy.eu4", date="1444.11.10")
        self._write("ta-sama-data.eu4", date="1444.11.11")
        self._write("inna-kampania.eu4", date="1445.1.2", campaign="another")
        self._write(f"luna_bez-opisu_{'b' * 32}.eu4", date="1446.1.2")
        os.utime(base, (10, 10))
        os.utime(older, (20, 20))
        question = "Co się zmieniło od zapisu «przed.eu4»?"
        result = await self._answer(question)
        self.assertFalse(result["available"], result)
        self.assertIn("Brak potwierdzonego późniejszego zapisu", result["message"])
        result = await self._answer(question, save="starszy.eu4")
        self.assertFalse(result["available"], result)
        self.assertIn("późniejszą datą gry", result["message"])
        result = await self._answer("Porównaj przed.eu4 z ta-sama-data.eu4")
        self.assertTrue(result["available"], result)

    async def test_since_offers_a_choice_of_later_files(self):
        self._write("przed.eu4")
        later = self._write("po.eu4", date="1445.1.2")
        question = "Co zmieniło się od zapisu «przed.eu4»?"
        result = await self._answer(question)
        self.assertTrue(result["available"], result)
        self.assertEqual(result["save"], later.name)
        other = self._write("druga wersja.eu4", date="1445.1.3")
        result = await self._answer(question)
        self.assertFalse(result["available"], result)
        self.assertIn("Wybierz drugi zapis", result["message"])
        self.assertIn("«po.eu4» (1445.1.2)", result["message"])
        self.assertIn("«druga wersja.eu4» (1445.1.3)", result["message"])
        result = await self._answer(question, save=other.name)
        self.assertTrue(result["available"], result)
        self.assertEqual(result["save"], other.name)
        result = await self._answer("Co się zmieniło od zapisu «przed.eu4» do «druga wersja.eu4»?")
        self.assertEqual(result["save"], other.name)

    async def test_ambiguous_requests_offer_an_example_and_paths_are_not_opened(self):
        self._write("dla-testu.eu4")
        for question in ("Porównaj zapisy", "Porównaj dla-testu.eu4", "Porównaj trzy zapisy"):
            result = await self._answer(question)
            self.assertFalse(result["available"], result)
            self.assertIn("Podaj dwie nazwy", result["message"])
        result = await self._answer("Porównaj «../dla-testu.eu4» z «dla-testu.eu4»")
        self.assertFalse(result["available"], result)

    async def test_same_filename_gets_two_independent_slots_and_folder_suffixes(self):
        self._write("autosave.eu4")
        documents = self.root
        self.root = self.root / "Steam"
        self.root.mkdir()
        self.saves = SaveProvider([documents, self.root])
        copy = self._write("autosave.eu4", date="1445.1.2", fields="treasury=23.5")
        question = "Porównaj autosave.eu4 z autosave.eu4"
        first_choice = (await self._answer(question))["save_choice"]
        self.assertEqual(first_choice["slot"], "first")
        first = {"save": "autosave.eu4", "root_index": 0}
        second_choice = (await self._answer(question, selections={"first": first}))["save_choice"]
        self.assertEqual(second_choice["slot"], "second")
        self.assertEqual(first_choice["options"], second_choice["options"])
        second = {"save": "autosave.eu4", "root_index": 1}
        result = await self._answer(question, selections={"first": second, "second": first})
        self.assertTrue(result["available"], result)
        self.assertIn("Skarbiec (dukaty) — 17,2 → 23,5", result["message"])
        folders = {option["root_index"]: option["folder"] for option in first_choice["options"]}
        self.assertIn(f'z folderu «{folders[0]}» → «{copy.name}» (1445.1.2) z folderu «Steam»', result["message"])
        typed = await self._answer(f'Porównaj «{copy.name}» z folderu «Steam» z «{copy.name}» z folderu «{folders[0]}»')
        listed = await self._answer("Porównaj zapisy", selections={"first": first, "second": second})
        self.assertEqual(typed, result)
        self.assertEqual(listed, result)
        same = await self._answer(question, selections={"first": first, "second": first})
        self.assertFalse(same["available"])
        self.assertIn("Wskaż dwa różne pliki", same["message"])
        self._write("autosave.eu4", date="1445.1.2", campaign="inna-kampania", fields="treasury=23.5")
        different = await self._answer(question, selections={"first": first, "second": second})
        self.assertFalse(different["available"])
        self.assertIn("różnych kampanii", different["message"])

    async def test_removed_second_copy_prompts_again_without_changing_first(self):
        self._write("autosave.eu4", date="1444.11.11")
        roots = [self.root]
        for folder, date in (("przenośny", "1445.1.2"), ("archiwum", "1445.1.3")):
            self.root = roots[0] / folder
            self.root.mkdir()
            roots.append(self.root)
            self._write("autosave.eu4", date=date)
        self.saves = SaveProvider(roots)
        question = "Porównaj autosave.eu4 z autosave.eu4"
        picks = {"first": {"save": "autosave.eu4", "root_index": 0},
                 "second": {"save": "autosave.eu4", "root_index": 1}}
        (roots[1] / "autosave.eu4").unlink()
        result = await self._answer(question, selections=picks)
        self.assertFalse(result["available"])
        self.assertIn("nie ma już w tym folderze", result["message"])
        self.assertEqual(result["save_choice"]["slot"], "second")
        self.assertEqual([option["root_index"] for option in result["save_choice"]["options"]], [2])
        picks["second"]["root_index"] = 2
        result = await self._answer(question, selections=picks)
        self.assertTrue(result["available"], result)
        self.assertEqual(result["game_date"], "1445.1.3")


if __name__ == "__main__":
    unittest.main()
