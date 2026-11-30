import unittest
from contextlib import nullcontext
from unittest.mock import AsyncMock, Mock

from campaign_save_driver import (
    CLOUD_TAB, LOCAL_TAB, MENU, OPEN_SAVE, SAVE, SAVE_NAME_FIELD,
    SaveDriverError, _SaveWindow, _SaveMenu, request_game_save,
)


SESSION = {"pid": 123, "process_start_ms": 789, "session": 1}
STATE = {"available": True, "in_game": True, "ironman": False, "multiplayer": False, **SESSION}
STEM = "luna_polska_1234567890abcdef1234567890abcdef"


class SaveScreen:
    def __init__(self, *, corrupt_name=False, cover_save=False):
        self.stage = MENU
        self.point = None
        self.name = "Poland1444_11_11"
        self.corrupt_name = corrupt_name
        self.cover_save = cover_save
        self.confirm = False
        self.clicks = []

    async def read_live(self, tool, arguments):
        data = {}
        if tool == "tongs_state":
            data = STATE
        elif tool == "tongs_cursor":
            path = self.point
            if self.cover_save and path == SAVE:
                path = "other_button"
            data = {"pointer": "mouse", "inside": True, "point": self._point(self.point), "widget": path, **SESSION}
        elif tool == "tongs_ui_find":
            selector = arguments["selector"]
            widget = self._widget(selector)
            data = {"count": int(widget is not None), "matches": [widget] if widget else [], "truncated": False}
        return {"available": True, **data}

    def _widget(self, selector):
        if self.confirm and selector == "//DefaultConfirm":
            return {"path": selector, "type": "window", "visible": True}
        if selector == self.stage or (self.stage == SAVE_NAME_FIELD and selector in (LOCAL_TAB, CLOUD_TAB, SAVE)):
            widget = {"path": selector, "type": "button", "visible": True, "enabled": True,
                      "click_point": self._point(selector)}
            if selector == SAVE_NAME_FIELD:
                widget.update({"type": "editbox", "text": self.name})
            elif selector in (LOCAL_TAB, CLOUD_TAB):
                widget.update({"sprite": "GFX_tab_small_116", "frame": 2 if selector == LOCAL_TAB else 1})
            return widget
        return None

    @staticmethod
    def _point(selector):
        return {"x": (MENU, OPEN_SAVE, SAVE_NAME_FIELD, SAVE, LOCAL_TAB, CLOUD_TAB).index(selector), "y": 10}

    def move(self, xy):
        self.point = (MENU, OPEN_SAVE, SAVE_NAME_FIELD, SAVE, LOCAL_TAB, CLOUD_TAB)[xy[0]]

    def pointer_at(self, xy):
        return self._point(self.point) == {"x": xy[0], "y": xy[1]}

    def click(self, xy, *, final=False):
        self.clicks.append((self.point, final))
        if self.point == MENU:
            self.stage = OPEN_SAVE
        elif self.point == OPEN_SAVE:
            self.stage = SAVE_NAME_FIELD

    def clear_name(self, length):
        self.name = self.name[length:]

    def type_name(self, stem):
        self.name = stem + "x" if self.corrupt_name else stem

    async def allow_frame(self, _):
        pass


class SaveDriverTests(unittest.IsolatedAsyncioTestCase):
    async def test_menu_reaches_one_verified_save_click(self):
        screen = SaveScreen()
        await _SaveMenu(screen, screen, tuple(SESSION.values())).save(STEM)
        self.assertEqual(screen.name, STEM)
        self.assertEqual(screen.clicks, [(MENU, False), (OPEN_SAVE, False), (SAVE_NAME_FIELD, False),
                                         (SAVE_NAME_FIELD, False), (SAVE, True)])

    async def test_covered_save_button_receives_no_click(self):
        screen = SaveScreen(cover_save=True)
        with self.assertRaisesRegex(SaveDriverError, "zasłonięty"):
            await _SaveMenu(screen, screen, tuple(SESSION.values())).save(STEM)
        self.assertTrue(all(not final for _, final in screen.clicks))

    async def test_different_filename_receives_no_save_click(self):
        screen = SaveScreen(corrupt_name=True)
        with self.assertRaises(SaveDriverError) as error:
            await _SaveMenu(screen, screen, tuple(SESSION.values())).save(STEM)
        self.assertEqual(error.exception.code, "name_unconfirmed")
        self.assertFalse(error.exception.save_may_exist)
        self.assertTrue(all(not final for _, final in screen.clicks))

    async def test_fails_before_input_when_session_changed_or_mode_unknown(self):
        server = AsyncMock()
        server.read_live.return_value = STATE
        with self.assertRaises(SaveDriverError) as error:
            await request_game_save(server, STEM, check_input=Mock(), expected_state={**STATE, "session": 2})
        self.assertEqual(error.exception.code, "session_changed")
        server.read_live.assert_awaited_once_with("tongs_state", {})
        server.read_live.return_value = {**STATE, "ironman": None}
        with self.assertRaises(SaveDriverError) as error:
            await request_game_save(server, STEM, check_input=Mock())
        self.assertEqual(error.exception.code, "game_mode_unavailable")

    async def test_active_confirmation_is_left_alone(self):
        screen = SaveScreen()
        screen.confirm = True
        with self.assertRaises(SaveDriverError) as error:
            await _SaveMenu(screen, screen, tuple(SESSION.values())).save(STEM)
        self.assertEqual(error.exception.code, "confirmation_open")
        self.assertEqual(screen.clicks, [])

    def test_partial_final_click_reports_that_the_save_may_exist(self):
        target = _SaveWindow.__new__(_SaveWindow)
        target.hwnd = 101
        target.restore_safe = True
        target._physical_dpi = nullcontext
        target._guard_cursor = lambda: (10, 20)
        target._screen = lambda xy: xy
        target._at_game = lambda _: True
        target._post = Mock(side_effect=[True, False])
        with self.assertRaises(SaveDriverError) as error:
            target.click((10, 20), final=True)
        self.assertTrue(error.exception.save_may_exist)
        self.assertFalse(target.restore_safe)
