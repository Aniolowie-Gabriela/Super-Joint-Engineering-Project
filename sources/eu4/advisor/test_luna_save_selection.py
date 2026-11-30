import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from luna_history import answer_history
from luna_save_selection import select_observation_save
from saves import SaveProvider


class SaveSelectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.documents = root / "Documents" / "Paradox Interactive" / "Europa Universalis IV" / "save games"
        self.steam = root / "Steam" / "userdata" / "123" / "236850" / "remote" / "save games"
        self.documents.mkdir(parents=True)
        self.steam.mkdir(parents=True)
        self.saves = SaveProvider([self.documents, self.steam])

    def write(self, folder, name, date="1490.1.1", campaign="kampania", amount=12, player="POL"):
        path = folder / name
        path.write_text(f'EU4txt\ndate={date} player={player} campaign_id="{campaign}"\n'
                        f'countries={{ {player}={{ treasury={amount} }} }}\n', encoding="utf-8")
        return path

    def test_named_save_with_or_without_cue_is_removed_from_question(self):
        for name in ("Francja POL.eu4", "Rok 1490 [wojna]! O'Brien.eu4", "Po.1490.EU4",
                     "Stan w pliku dawna kampania.eu4", "Dawna kampania.eu4 kopia.eu4"):
            self.write(self.documents, name)
            for text in (f"Pokaż mi skarbiec w pliku «{name}»?", f"Ile mam dukatów z zapisu {name}?",
                         f"{name}: ile mam dukatów?", f"Ile mam dukatów {name}?",
                         f"Zapis «{name}» – ile mam dukatów?", f"Ile mam dukatów? (plik: «{name}»)"):
                with self.subTest(text=text):
                    result = select_observation_save(self.saves, text)
                    self.assertTrue(result.named)
                    self.assertIsNone(result.reply)
                    self.assertEqual((result.save, result.root_index), (name, 0))
                    self.assertNotIn(name, result.question_without_save)
                    self.assertNotIn("plik:", result.question_without_save)
                    self.assertNotIn("Zapis", result.question_without_save)

    def test_invalid_and_missing_references_report_failure_without_a_substitute(self):
        self.write(self.documents, "Moja kampania.eu4")
        for text in (
            'Pokaż mi skarbiec w pliku «../Moja kampania.eu4»', 'Ile mam dukatów z zapisu „Moja kampania.eu4',
            'Ile mam dukatów „Moja kampania.eu4»?', 'Ile mam dukatów Moja kampania.eu4.bak?',
            r'Ile mam dukatów C:\Zrzuty\Moja kampania.eu4?', 'Ile mam dukatów C:Moja kampania.eu4?',
            r'Ile mam dukatów C:\zapis Moja kampania.eu4?', 'Ile mam dukatów w pliku nie-ma.eu4?',
            'Ile mam dukatów w pliku «Moja kampania.eu4» z folderu «Inny folder»?',
            'Ile mam dukatów w pliku «Moja kampania.eu4» z folderu',
            'Ile mam dukatów w pliku «Moja kampania.eu4» albo «nie-ma.eu4»?',
        ):
            with self.subTest(text=text):
                result = select_observation_save(self.saves, text)
                self.assertTrue(result.named)
                self.assertIsNone(result.save)
                self.assertFalse(result.reply["available"])
                self.assertNotIn("save_choice", result.reply)

    async def test_list_options_and_text_both_resolve_by_folder_after_sort_changes(self):
        first = self.write(self.documents, "autosave.eu4", campaign="kampania A", amount=31)
        second = self.write(self.steam, "autosave.eu4", date="1492.1.1", campaign="kampania B", amount=72, player="FRA")
        os.utime(first, (10, 10))
        os.utime(second, (20, 20))
        listing = await answer_history("Jakie mam zapisy?", self.saves)
        options = listing["save_options"]
        self.assertEqual([item["folder"] for item in options], ["Steam", "Dokumenty"])
        self.assertIn("FRA", options[0]["label"])
        self.assertIn("1492.1.1", options[0]["label"])
        question = "Pokaż mi skarbiec w pliku «autosave.eu4»"
        chooser = select_observation_save(self.saves, question).reply["save_choice"]
        self.assertEqual(chooser, {"slot": "save", "options": options})
        os.utime(first, (30, 30))
        pick = {key: options[0][key] for key in ("root_index", "save")}
        chosen = select_observation_save(self.saves, question, selections={"save": pick})
        spoken = select_observation_save(self.saves, f"{question} z folderu «Steam»")
        for selected in (chosen, spoken):
            self.assertEqual((selected.save, selected.root_index), (second.name, 1))
            _, info = self.saves.snapshot(save=selected.save, root_index=selected.root_index)
            self.assertEqual(info["campaign_id"], "kampania B")
        typed = select_observation_save(self.saves, "Ile miałem dukatów?", selections={"save": pick})
        self.assertEqual(typed.root_index, 1)

    def test_choice_rejects_changed_name_folder_and_removed_copy(self):
        first = self.write(self.documents, "autosave.eu4")
        second = self.write(self.steam, "autosave.eu4")
        self.write(self.steam, "inny.eu4")
        question = "Ile miałem dukatów w pliku autosave.eu4?"
        for slot, name, root_index in (
            ("save", "inny.eu4", 1), ("save", "autosave.eu4", 5), ("save", "autosave.eu4", True),
            ("first", "autosave.eu4", 0),
        ):
            result = select_observation_save(self.saves, question, selections={slot: {"save": name, "root_index": root_index}})
            self.assertFalse(result.reply["available"])
        pick = {"save": "autosave.eu4", "root_index": 1}
        mismatch = select_observation_save(self.saves, "Ile dukatów w pliku «autosave.eu4» z folderu Dokumenty?",
                                           selections={"save": pick})
        self.assertFalse(mismatch.reply["available"])
        second.unlink()
        missing = select_observation_save(self.saves, question, selections={"save": pick})
        self.assertFalse(missing.reply["available"])
        self.assertEqual([item["root_index"] for item in missing.reply["save_choice"]["options"]], [0])
        self.assertTrue(first.is_file())

    def test_arbitrary_folders_of_same_name_get_distinct_reusable_labels(self):
        first = self.documents / "wariant A" / "zapisy"
        second = self.documents / "wariant B" / "zapisy"
        for folder in (first, second):
            folder.mkdir(parents=True)
            self.write(folder, "autosave.eu4")
        saves = SaveProvider([first, second])
        question = "Ile mam dukatów w autosave.eu4"
        options = select_observation_save(saves, question).reply["save_choice"]["options"]
        for option in options:
            self.assertIn("wariant " + ("A" if option["root_index"] == 0 else "B"), option["label"])
            parsed = select_observation_save(saves, f'{question} z katalogu «{option["folder"]}»')
            self.assertEqual(parsed.root_index, option["root_index"])
