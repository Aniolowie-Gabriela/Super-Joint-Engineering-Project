import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from campaign_navigation import TABS
from campaign_ui_driver import GameInputError
from luna_economy import EXPENSE_LIST, EXPENSE_WIDGETS
from luna_navigation import register_probe
from luna_navigation_shortcuts import ShortcutProfile, _gui_bindings, _profile_bindings


STATE = {"in_game": True, "pid": 8, "process_start_ms": 1710000000000, "session": 1}
SHIELD = "topbar/player_shield"
TAB = "countryview/countryview_tabs/tab_economy"
TARGET = "countryeconomyview/take_loan"
RECT = {"x": 20, "y": 180, "w": 48, "h": 24}
TOPBAR = {"x": 0, "y": 0, "w": 900, "h": 90}
GOLD = {"x": 200, "y": 20, "w": 60, "h": 20}
OFF_TARGET = {"x": 1200, "y": 400, "w": 300, "h": 240}


def widget(path, kind="window", **attributes):
    return {"path": path, "type": kind, "visible": True, "rect": RECT, **attributes}


class ReadOnlyGame:
    def __init__(self, panel=None):
        self.panel = panel
        self.tools = {}
        self.world = SimpleNamespace(game_dir=Path("eu4"), version="1.37.5.0")
        self.state = dict(STATE)
        self.window = {"focused": True, "minimized": False, "screen_x": -20, "screen_y": 0,
                       "width": 1920, "height": 1080, "thread_id": 16, "pid": STATE["pid"]}
        self.extra_roots = []
        self.later_roots = None
        self.tree_reads = 0
        self.events = []
        self.extra_widgets = {}
        self.state_reads = 0
        self.change_session = False
        self.paths = []
        register_probe(self, TABS)

    def tool(self, *, annotations):
        assert annotations.read_only_hint is True

        def register(function):
            self.tools[function.__name__] = function
            return function
        return register

    async def call(self, tab="economy", expected_pid=8, selector=None):
        return await self.tools["eu4_luna_navigation_probe"](tab, expected_pid, selector)

    async def read_live(self, name, arguments):
        if name == "tongs_state":
            self.state_reads += 1
            values = {**self.state}
            if self.change_session and self.state_reads > 1:
                values["session"] += 1
        elif name == "tongs_window":
            values = self.window
        elif name == "tongs_event_list":
            values = {"events": self.events}
        elif name == "tongs_ui_tree":
            self.tree_reads += 1
            extra = self.later_roots if self.later_roots is not None and self.tree_reads > 1 else self.extra_roots
            roots = [widget("topbar", rect=TOPBAR), *extra]
            if self.panel:
                roots.extend([widget("countryview"), widget(self.panel)])
            values = {"widgets": roots, "truncated": False}
        elif name == "tongs_ui_find":
            path = arguments["selector"]
            self.paths.append(path)
            matches = {
                SHIELD: [widget(SHIELD, "button", sprite="GFX_shield_fancy", enabled=True)],
                "//topbar/icon_gold": [widget("topbar/icon_gold", "icon", rect=GOLD)],
                **self.extra_widgets,
            }
            if self.panel:
                matches[TAB] = [widget(TAB, "button", sprite="GFX_tab_economy", enabled=True)]
            if self.panel == "countryeconomyview":
                matches["//" + TARGET] = [widget(TARGET, "button", enabled=False)]
            found = matches.get(path, [])
            values = {"matches": found, "count": len(found), "truncated": False, "ui_scale": 1.0}
        else:
            raise AssertionError(f"Unexpected read: {name}")
        return {"available": True, **values}


class NavigationProbeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        bindings = {
            ("topbar", "player_shield"): {"F1"},
            ("countryview_tabs", "tab_economy"): {"7"},
            ("macro_build_interface", "buildings_button"): {"7"},
        }
        fake = patch("luna_navigation.ShortcutProfile.read", return_value=ShortcutProfile(bindings))
        self.read_shortcuts = fake.start()
        self.addCleanup(fake.stop)

    async def test_next_step_uses_visible_button_and_its_configured_key(self):
        for panel, stage, key in [(None, "shield", "f1"), ("countrycourtview", "tab", "7")]:
            game = ReadOnlyGame(panel)
            game.extra_roots = [widget("trade_mapicon[2]"), widget("more_hud_labels", "icon")]
            result = await game.call()
            self.assertEqual((result["stage"], result["key"], result["rect"]), (stage, key, RECT))
            self.assertEqual(result["identity"]["session"], STATE["session"])
            self.assertEqual(result["window"]["width"], 1920)
            self.assertEqual(result["source_context"].splitlines(),
                             [panel, "countryview", "topbar"] if panel else ["topbar"])

    async def test_opened_panel_and_visible_topbar_need_no_shortcut(self):
        game = ReadOnlyGame("countryeconomyview")
        game.extra_roots = [widget("additional_hud_panel", rect=OFF_TARGET)]
        goal = await game.call(selector="//" + TARGET)
        self.assertEqual((goal["stage"], goal["rect"]), ("opened", RECT))
        topbar = await game.call(tab="", selector="//topbar/icon_gold")
        self.assertEqual((topbar["stage"], topbar["panel"]), ("opened", "topbar"))
        self.read_shortcuts.assert_not_called()

    async def test_hover_tooltips_preserve_the_semantic_target(self):
        game = ReadOnlyGame("countryeconomyview")
        before = await game.call(selector="//" + TARGET)
        self.assertEqual(before["target_path"], TARGET)
        game.extra_roots = [widget("tooltiplayer", rect=None), widget("tooltip[1]", rect=RECT)]
        after = await game.call(selector="//" + TARGET)
        self.assertEqual(after, before)
        self.read_shortcuts.assert_not_called()

    async def test_economy_points_to_the_confirmed_cost_on_its_localized_row(self):
        game = ReadOnlyGame("countryeconomyview")
        rows = "countryeconomyview/expenses_listbox"
        row = rows + "/countryeconomyview_listitem[15]"
        selector = "//" + rows + "/EXPENSEAM"
        cost_rect = {"x": 454, "y": 295, "w": 54, "h": 17}
        game.extra_widgets[EXPENSE_LIST["selector"]] = [
            widget(rows, "listbox", rect={"x": 280, "y": 150, "w": 280, "h": 300}),
        ]
        cost = widget(row + "/value", "text", text="3,75", rect=cost_rect)
        for text in ("Army Maintenance", "Maintenance des armées", "Utrzymanie armii", "Armee", "Manten. ejército"):
            game.extra_widgets[EXPENSE_WIDGETS["selector"]] = [
                widget(row + "/name", "text", text=text, rect={"x": 278, "y": 295, "w": 100, "h": 17}),
                cost,
                widget(rows + "/countryeconomyview_listitem_slider[2]/slider", "scrollbar", text="50%"),
                widget(rows + "/countryeconomyview_listitem[2]/value", "text", text="12,34"),
            ]
            result = await game.call(selector=selector)
            self.assertEqual((result["stage"], result["rect"]), ("opened", cost_rect))
        game.extra_widgets[EXPENSE_WIDGETS["selector"]].remove(cost)
        refused = await game.call(selector=selector)
        self.assertEqual(refused["error_code"], "expense_not_visible")
        self.assertIn("Utrzymanie armii", refused["error"])

    async def test_economy_requires_a_confirmed_viewport_and_a_cost_inside_it(self):
        game = ReadOnlyGame("countryeconomyview")
        rows = EXPENSE_LIST["selector"]
        row = rows + "/countryeconomyview_listitem[15]"
        selector = "//" + rows + "/EXPENSEAM"
        for viewport, top in (
            ({"x": 280, "y": 150, "w": 280, "h": 300}, 700),
            ({"x": 280, "y": 150, "w": 280, "h": 300}, 445),
            (None, 295),
        ):
            game.extra_widgets[EXPENSE_LIST["selector"]] = [widget(rows, "listbox", rect=viewport)]
            game.extra_widgets[EXPENSE_WIDGETS["selector"]] = [
                widget(row + "/name", "text", text="Army Maintenance", rect={"x": 280, "y": top, "w": 100, "h": 17}),
                widget(row + "/value", "text", text="3,75", rect={"x": 454, "y": top, "w": 54, "h": 17}),
            ]
            result = await game.call(selector=selector)
            self.assertEqual(result["error_code"], "expense_not_visible")
            self.assertNotIn("rect", result)
            self.assertIn("Przewiń wydatki", result["error"])

    async def test_standard_hud_variants_and_open_province_allow_map_to_country(self):
        game = ReadOnlyGame()
        game.extra_roots = [widget(name) for name in (
            "diplomessageicons_window", "outliner_bottom", "ButtonMenuWindow", "provinceview",
            "outliner_unit_entry[3]", "construction_progress_mapicon", "hints_test",
        )]
        game.later_roots = [*game.extra_roots, widget("tooltip"), widget("combat_mapicon[2]")]
        response = await game.call()
        self.assertEqual((response["stage"], response["key"]), ("shield", "f1"))

    async def test_active_right_click_popup_stops_navigation(self):
        game = ReadOnlyGame()
        game.extra_roots = [widget("ButtonMenuWindow")]
        menu_button = "ButtonMenuWindow/ButtonMenuButton"
        game.extra_widgets["//" + menu_button] = [widget(menu_button, "button")]
        self.assertEqual((await game.call())["error_code"], "modal_open")
        self.read_shortcuts.assert_not_called()

    async def test_unknown_window_restricts_keys_and_intersecting_window_restricts_pointing(self):
        game = ReadOnlyGame()
        game.extra_roots = [widget("additional_hud_panel", rect=OFF_TARGET)]
        self.assertEqual((await game.call())["widget"], "additional_hud_panel")
        game.panel = "countryeconomyview"
        game.extra_roots = [widget("hints_test", rect=RECT)]
        self.assertEqual((await game.call(selector="//" + TARGET))["error_code"], "widget_covered")
        game.extra_roots = [widget("additional_hud_panel", rect=RECT)]
        self.assertEqual((await game.call(selector="//" + TARGET))["error_code"], "widget_covered")
        game.extra_roots = [widget("additional_hud_panel", rect=GOLD)]
        self.assertEqual((await game.call(tab="", selector="//topbar/icon_gold"))["error_code"], "widget_covered")
        game.extra_roots = [widget("additional_hud_panel", rect=None)]
        self.assertEqual((await game.call(selector="//" + TARGET))["error_code"], "widget_covered")
        self.read_shortcuts.assert_not_called()

    async def test_rejects_open_event_and_unknown_blocking_window(self):
        game = ReadOnlyGame()
        game.events = [{"id": "flavor_pol.18"}]
        self.assertEqual((await game.call())["error_code"], "event_open")
        game.events = []
        game.extra_roots = [widget("DefaultConfirm")]
        self.assertEqual((await game.call())["widget"], "DefaultConfirm")
        game.panel = "countryeconomyview"
        game.extra_roots = [widget("DeclareWarDialog", rect=OFF_TARGET)]
        self.assertEqual((await game.call(selector="//" + TARGET))["widget"], "DeclareWarDialog")
        self.read_shortcuts.assert_not_called()

    async def test_rejects_stale_session_and_wrong_window(self):
        game = ReadOnlyGame()
        self.assertEqual((await game.call(expected_pid=99))["error_code"], "wrong_process")
        game = ReadOnlyGame()
        game.change_session = True
        self.assertEqual((await game.call())["error_code"], "session_changed")
        game = ReadOnlyGame()
        game.window["focused"] = False
        self.assertEqual((await game.call())["error_code"], "game_not_focused")

    async def test_rejects_visible_conflicting_binding(self):
        game = ReadOnlyGame("countrycourtview")
        collision = "macro_build_interface/buildings_button"
        game.extra_widgets["//" + collision] = [widget(collision, "button", enabled=True)]
        self.assertEqual((await game.call())["error_code"], "shortcut_conflict")
        self.assertIn("//" + collision, game.paths)

    async def test_rejects_out_of_panel_selector_and_clipped_widget(self):
        game = ReadOnlyGame("countryeconomyview")
        self.assertEqual((await game.call(selector="//topbar/icon_gold"))["error_code"], "unknown_target")
        game.window["width"] = 19
        self.assertEqual((await game.call(selector="//" + TARGET))["error_code"], "widget_position_unavailable")


class NavigationShortcutTests(unittest.TestCase):
    def test_reads_named_identity_and_ignores_comment(self):
        bindings = _gui_bindings('''
            guiTypes={windowType={
                name="topbar"
                # guiButtonType={ name="player_shield" shortcut="F9" }
                guiButtonType={ name="player_shield" shortcut="F1" }
            }}
        ''')
        self.assertEqual(ShortcutProfile(bindings).lookup(("topbar", "player_shield")), ("f1", ()))

    def test_override_and_unsupported_modifier(self):
        bindings = _profile_bindings('topbar = { "player_shield"="Shift+G" }')
        with self.assertRaises(GameInputError):
            ShortcutProfile({action: {key} for action, key in bindings.items()}).lookup(("topbar", "player_shield"))

    def test_duplicate_configuration_is_uncertain(self):
        with self.assertRaises(ValueError):
            _profile_bindings('topbar = { "player_shield"="F1" "PLAYER_SHIELD"="2" }')
