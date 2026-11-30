from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

import campaign_checkpoints as checkpoints
from campaign_save_driver import SaveDriverError
from saves import SaveError, SaveProvider


class CheckpointTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = {
            "available": True, "in_game": True, "date": "1444.11.11",
            "pid": 42, "session": 1, "process_start_ms": 123456,
        }
        self.player = {"available": True, "tag": "POL", "observer": False}
        self.server = self._server()
        self.driver = AsyncMock(side_effect=self._create_from_game)
        self.patcher = patch.multiple(checkpoints, request_game_save=self.driver, _POLL_SECONDS=0.01)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def _server(self):
        server = MCPServer("checkpoint-test")
        server.ui_control = Mock()
        server.read_live = AsyncMock(side_effect=lambda name, _: dict(
            self.state if name == "tongs_state" else self.player,
        ))
        checkpoints.register_checkpoints(server, None, SaveProvider([self.root]), ToolAnnotations(read_only_hint=True))
        return server

    def _write(self, name, *, player="POL", date="1444.11.11", campaign="campaign-a",
               fields="treasury=17.2 manpower=11.5 loan={ amount=24.6 }", wars=""):
        file = self.root / name
        file.write_text(
            f'EU4txt\ndate={date} player={player} campaign_id="{campaign}"\n'
            f'countries={{ {player}={{ {fields} }} }}\n{wars}\n',
            encoding="utf-8",
        )
        return file

    async def _create_from_game(self, server, stem, *, expected_state, check_input):
        self.assertIs(server, self.server)
        self.assertEqual(expected_state, self.state)
        self._write(stem + ".eu4", date=self.state["date"])

    async def _call(self, tool, **arguments):
        result = await self.server.call_tool(f"eu4_checkpoint_{tool}", arguments)
        self.assertFalse(result.is_error, result)
        return result.structured_content

    async def _point(self, label="Przed wojną"):
        answer = await self._call("create", label=label)
        self.assertTrue(answer["available"], answer)
        return answer

    async def test_create_waits_for_complete_exact_file_and_survives_restart(self):
        original_load = checkpoints._load
        unrelated = self._write("autosave.eu4", date="1444.11.14", campaign="campaign-b")
        previous = unrelated.read_bytes()

        async def write_partial(server, stem, *, expected_state, check_input):
            (self.root / (stem + ".eu4")).write_bytes(b"EU4txt\ndate=1444.11.11 player=POL countries={")

        def finish_after_failed_parse(saves, file, marker=None):
            try:
                return original_load(saves, file, marker)
            except SaveError:
                self._write(file.path.name)
                raise

        self.driver.side_effect = write_partial
        with patch.object(checkpoints, "_load", side_effect=finish_after_failed_parse):
            point = await self._point("Łódź przed wojną")
        self.assertRegex(point["checkpoint"], r"^luna_lodz-przed_[0-9a-f]{32}\.eu4$")
        self.assertEqual(point["game_date"], "1444.11.11")
        self.assertEqual(point["campaign_id"], "campaign-a")
        self.assertEqual(unrelated.read_bytes(), previous)

        self.server = self._server()
        listing = await self._call("list")
        self.assertEqual(listing["items"], [{key: value for key, value in point.items() if key != "available"}])
        self.server.read_live.assert_not_awaited()
        tools = {tool.name: tool.annotations for tool in await self.server.list_tools()}
        self.assertFalse(tools["eu4_checkpoint_create"].read_only_hint)
        self.assertFalse(tools["eu4_checkpoint_create"].destructive_hint)
        self.assertTrue(tools["eu4_checkpoint_list"].read_only_hint)
        self.assertTrue(tools["eu4_checkpoint_compare"].read_only_hint)

    async def test_create_does_not_overwrite_existing_name(self):
        stem = "luna_stary_" + "0" * 32
        file = self._write(stem + ".eu4", campaign="untouched")
        original = file.read_bytes()
        with patch.object(checkpoints, "_label_stem", return_value=stem):
            answer = await self._call("create", label="Punkt")

        self.driver.assert_not_awaited()
        self.assertEqual(answer["error_code"], "checkpoint_name_conflict")
        self.assertFalse(answer["save_may_exist"])
        self.assertEqual(file.read_bytes(), original)

    async def test_reloaded_game_keeps_the_new_save_out_of_checkpoint_history(self):
        async def reload_after_save(*args, **kwargs):
            await self._create_from_game(*args, **kwargs)
            self.state["session"] += 1

        self.driver.side_effect = reload_after_save
        answer = await self._call("create", label="Przed wojną")
        self.assertEqual(answer["error_code"], "live_session_changed")
        self.assertTrue(answer["save_may_exist"])
        self.assertTrue((self.root / answer["expected_save"]).is_file())
        self.server = self._server()
        self.assertEqual((await self._call("list"))["items"], [])

    async def test_driver_refusal_and_uncertain_save_have_distinct_results(self):
        self.driver.side_effect = SaveDriverError("save_ui_unavailable", "Nie znaleziono okna zapisu.")
        refused = await self._call("create", label="Odmowa")
        self.assertEqual(refused["error_code"], "save_ui_unavailable")
        self.assertFalse(refused["save_may_exist"])
        self.assertIsNone(refused["expected_save"])

        self.driver.side_effect = SaveDriverError(
            "save_timeout", "Nie potwierdzono polecenia zapisu.", save_may_exist=True,
        )
        with patch.object(checkpoints, "_SAVE_WAIT_SECONDS", 0.05):
            uncertain = await self._call("create", label="Próba zapisu")

        self.assertEqual(uncertain["error_code"], "save_timeout")
        self.assertTrue(uncertain["save_may_exist"])
        self.assertRegex(uncertain["expected_save"], r"^luna_proba-zapi_[0-9a-f]{32}\.eu4$")
        self.assertEqual((await self._call("list"))["items"], [])

    async def test_uncertain_click_verifies_created_file_without_requesting_another_save(self):
        async def uncertain_click(*args, **kwargs):
            await self._create_from_game(*args, **kwargs)
            raise SaveDriverError("save_timeout", "Nie potwierdzono polecenia zapisu.", save_may_exist=True)

        self.driver.side_effect = uncertain_click
        point = await self._point()
        self.driver.assert_awaited_once()
        self.assertEqual((await self._call("list"))["items"][0]["checkpoint"], point["checkpoint"])

    async def test_wrong_campaign_id_or_save_date_is_unverified(self):
        self.state["campaign_id"] = "campaign-c"
        mismatch = await self._call("create", label="Nie ta kampania")
        self.assertEqual(mismatch["error_code"], "live_save_mismatch")
        self.state.pop("campaign_id")
        self.state["date"] = "1444.11.13"

        async def write_stale(server, stem, *, expected_state, check_input):
            self._write(stem + ".eu4", date="1444.11.12")

        self.driver.side_effect = write_stale
        stale = await self._call("create", label="Stara data")
        self.assertEqual(stale["error_code"], "live_save_mismatch")
        self.assertEqual((await self._call("list"))["total"], 0)

    async def test_compare_uses_later_same_campaign_save_after_restart_and_names_both_sources(self):
        before = await self._point()
        later = self._write(
            "autosave.eu4", date="1445.1.2", fields="treasury=0 manpower=1.23",
            wars='active_war={ name="Wojna bałtycka" attackers={ LIT } defenders={ POL } }',
        )
        old = self._write("backup.eu4", date="1444.11.8")
        unrelated = self._write("inna-kampania.eu4", date="1445.12.9", campaign="campaign-b")
        newer_unverified_point = self._write("luna_obcy_" + "1" * 32 + ".eu4", date="1446.2.2")
        for index, file in enumerate((later, old, unrelated, newer_unverified_point), 1):
            os.utime(file, (index, index))

        self.server = self._server()
        result = await self._call("compare", checkpoint=before["checkpoint"])
        self.assertTrue(result["available"], result)
        self.assertEqual(result["before"]["save"], before["checkpoint"])
        self.assertEqual(result["after"]["save"], "autosave.eu4")
        self.assertEqual((result["before"]["game_date"], result["after"]["game_date"]), ("1444.11.11", "1445.1.2"))
        self.assertEqual(result["changes"]["treasury_ducats"], {"before": 17.2, "after": 0.0, "delta": -17.2})
        self.assertEqual(result["changes"]["debt_ducats"], {"before": 24.6, "after": 0.0, "delta": -24.6})
        self.assertEqual(result["changes"]["manpower_thousands"]["delta"], -10.27)
        self.assertEqual(result["changes"]["max_manpower_thousands"], {"before": None, "after": None, "delta": None})
        self.assertEqual(result["changes"]["active_wars"], {"before": 0, "after": 1, "delta": 1})
        self.assertEqual(result["wars"]["after"]["examples"][0]["name"], "Wojna bałtycka")
        self.server.read_live.assert_not_awaited()

    async def test_compare_requires_later_date_in_auto_mode_and_checks_explicit_identity(self):
        before = await self._point()
        self._write("same-day.eu4", fields="manpower=0")
        self._write("different.eu4", campaign="campaign-b", date="1444.11.13")
        self._write("older.eu4", date="1444.11.10")
        files_before = set(self.root.iterdir())
        args = {"checkpoint": before["checkpoint"]}

        self.assertEqual((await self._call("compare", **args))["error_code"], "later_save_not_found")
        self.assertEqual((await self._call("compare", save="different.eu4", **args))["error_code"], "different_campaign")
        self.assertEqual((await self._call("compare", save="older.eu4", **args))["error_code"], "earlier_save")
        same_day = await self._call("compare", save="same-day.eu4", **args)
        self.assertTrue(same_day["same_game_date"])
        self.assertEqual(same_day["changes"]["treasury_ducats"], {"before": 17.2, "after": None, "delta": None})
        self.assertEqual(set(self.root.iterdir()), files_before)

    async def test_explicit_compare_detects_unverified_or_modified_checkpoint(self):
        first = await self._point()
        self.state["date"] = "1444.11.12"
        second = await self._point()
        answer = await self._call("compare", checkpoint=first["checkpoint"], save=second["checkpoint"])
        self.assertEqual(answer["after"]["checkpoint"], second["checkpoint"])

        path = self.root / second["checkpoint"]
        info = path.stat()
        changed = path.read_bytes().replace(b"treasury=17.2", b"treasury=18.5")
        path.write_bytes(changed)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        rejected = await self._call("compare", checkpoint=first["checkpoint"], save=second["checkpoint"])
        self.assertIn(rejected["error_code"], {"checkpoint_changed", "checkpoint_unverified"})

    async def test_checkpoint_survives_content_preserving_copy(self):
        first = await self._point()
        path = self.root / first["checkpoint"]
        replacement = self.root / "przeniesiony.eu4"
        copyfile(path, replacement)
        replacement.replace(path)
        self._write("later.eu4", date="1444.11.12")
        self.server = self._server()

        self.assertEqual((await self._call("list"))["items"][0]["checkpoint"], first["checkpoint"])
        answer = await self._call("compare", checkpoint=first["checkpoint"])
        self.assertTrue(answer["available"], answer)


if __name__ == "__main__":
    unittest.main()
