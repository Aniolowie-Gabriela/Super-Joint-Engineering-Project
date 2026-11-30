"""Zleć EU4 nowy lokalny zapis przez jego menu."""

import asyncio
import ctypes
from ctypes import wintypes
import re
from time import monotonic


from campaign_ui_driver import (GameInputError, SUPPORTED_UI_VERSIONS, _GameWindow, _bind,
                                _hover_at, _point, _retry_pointer, _session)


SAVE_NAME = re.compile(r"luna_[a-z0-9-]{1,10}_[0-9a-f]{32}\Z")
MENU = "//minimap_panel/menu_button"
OPEN_SAVE = "//menu_panel/menu_save_button"
SAVE_NAME_FIELD = "//menu_save/game_name"
LOCAL_TAB = "//menu_save/localgames_tab"
CLOUD_TAB = "//menu_save/cloudgames_tab"
SAVE = "//menu_save/save"


class SaveDriverError(GameInputError):
    def __init__(self, code, message, *, save_may_exist=False):
        super().__init__(code, message)
        self.save_may_exist = save_may_exist


def _check_for_save(state):
    if state.get("in_game") is not True:
        raise SaveDriverError("not_in_game", "Otwórz kampanię w EU4, aby utworzyć zapis.")
    if state.get("ironman") is True or state.get("multiplayer") is True:
        raise SaveDriverError("unsupported_game_mode", "Nowy lokalny zapis jest dostępny w kampanii jednoosobowej poza Ironmanem.")
    if state.get("ironman") is not False or state.get("multiplayer") is not False:
        raise SaveDriverError("game_mode_unavailable", "EU4 nie potwierdziło jeszcze trybu kampanii. Spróbuj ponownie po załadowaniu gry.")


async def _read(server, name, **arguments):
    data = await server.read_live(name, arguments)
    if data.get("available") is not True:
        raise SaveDriverError("live_unavailable", "Utracono odczyt gry potrzebny do zapisania kampanii.")
    return data


async def request_game_save(server, stem, *, check_input, expected_state=None):
    """Wyślij kliknięcie „Zapisz”. Wywołujący potwierdza powstanie pliku."""
    if not isinstance(stem, str) or SAVE_NAME.fullmatch(stem) is None:
        raise SaveDriverError("invalid_save_name", "Nazwa pliku nowego zapisu jest nieprawidłowa.")
    target = None
    try:
        async with asyncio.timeout(25):
            check_input()
            state = await _read(server, "tongs_state")
            _check_for_save(state)
            identity = _session(state)
            if expected_state is not None and _session(expected_state) != identity:
                raise SaveDriverError("session_changed", "Kampania zmieniła się przed zapisem.")
            window = await _read(server, "tongs_window")
            check_input()
            if not server.world.game_dir or server.world.version not in SUPPORTED_UI_VERSIONS:
                raise SaveDriverError("unsupported_game_version", "Zapis przez menu wymaga zidentyfikowanej instalacji EU4 1.37.5.")
            target = _SaveWindow(server.world.game_dir / "eu4.exe", identity, window, check_input)
            with target.exclusive(), target:
                await target.focus()
                await _SaveMenu(server, target, identity).save(stem)
    except SaveDriverError:
        raise
    except GameInputError as exc:
        raise SaveDriverError(exc.code, str(exc)) from exc
    except TimeoutError as exc:
        if target is None or not target.final_sent:
            raise SaveDriverError("input_timeout", "EU4 nie zareagowało w czasie potrzebnym do przygotowania zapisu.") from exc


class _SaveMenu:
    def __init__(self, server, target, identity):
        self.server = server
        self.target = target
        self.identity = identity

    async def _guard(self):
        state = await _read(self.server, "tongs_state")
        _check_for_save(state)
        if _session(state) != self.identity:
            raise SaveDriverError("session_changed", "Kampania zmieniła się podczas przygotowania zapisu.")

    async def _find(self, selector, widget_type):
        data = await _read(self.server, "tongs_ui_find", selector=selector, limit=2)
        matches = data.get("matches")
        if data.get("count") == 0 and matches == []:
            return None
        if data.get("count") != 1 or data.get("truncated") is not False or not isinstance(matches, list) or len(matches) != 1:
            raise SaveDriverError("unexpected_ui", "EU4 pokazało niejednoznaczny element menu zapisu.")
        item = matches[0]
        if (item.get("visible") is not True or item.get("stale") is True or item.get("type") != widget_type
                or not isinstance(item.get("path"), str) or not item["path"]):
            raise SaveDriverError("unexpected_ui", "EU4 nie potwierdziło oczekiwanego elementu menu zapisu.")
        return item

    async def _wait(self, read, condition, code, message):
        end = monotonic() + 1.5
        while True:
            value = await read()
            if condition(value):
                return value
            if monotonic() >= end:
                raise SaveDriverError(code, message)
            await asyncio.sleep(0.075)

    async def _visible(self, selector, widget_type, message):
        return await self._wait(lambda: self._find(selector, widget_type), bool, "unexpected_ui", message)

    async def _under_pointer(self, item, point):
        cursor = await _read(self.server, "tongs_cursor", timeout=1)
        if _session(cursor) != self.identity:
            raise SaveDriverError("session_changed", "Kampania zmieniła się przed użyciem menu zapisu.")
        return (cursor.get("pointer") == "mouse" and cursor.get("inside") is True
                and _point(cursor.get("point")) == point and cursor.get("widget") == item["path"])

    async def _hover(self, item):
        if not item or item.get("enabled") is False:
            raise SaveDriverError("unexpected_ui", "Potrzebny element menu zapisu jest niedostępny.")
        point = _point(item.get("click_point"))
        if point is None:
            raise SaveDriverError("unexpected_ui", "EU4 nie podało położenia elementu menu zapisu.")
        # The tab label can lie above its button. Try the inner edge as well as the center.
        rect = item.get("rect", {})
        left = _point(rect)
        points = [point]
        if left is not None and type(rect.get("w")) is int and rect["w"] >= 20:
            points.append((left[0] + 4, point[1]))
        await self._guard()
        point = await _hover_at(self.target, points, lambda xy: self._under_pointer(item, xy))
        if point is not None:
            return point
        raise SaveDriverError("widget_covered", "Element menu zapisu jest zasłonięty lub gra nie potwierdziła jego pozycji.")

    async def _click(self, item):
        async def click():
            self.target.click(await self._hover(item))

        await _retry_pointer(click)

    async def _local_selected(self):
        local = await self._find(LOCAL_TAB, "button")
        cloud = await self._find(CLOUD_TAB, "button")
        return (local is not None and local.get("sprite") == "GFX_tab_small_116"
                and local.get("frame") == 2 and (cloud is None or cloud.get("frame") == 1))

    async def _filename(self):
        item = await self._find(SAVE_NAME_FIELD, "editbox")
        if item is None or not isinstance(item.get("text"), str):
            raise SaveDriverError("name_unavailable", "EU4 nie potwierdziło treści pola nazwy zapisu.")
        return item

    async def _wait_name(self, expected):
        await self._wait(self._filename, lambda field: field["text"] == expected, "name_unconfirmed",
                         "Pole nazwy zapisu nie przyjęło tekstu. Gra nie otrzymała polecenia zapisania.")

    async def save(self, stem):
        if await self._find("//DefaultConfirm", "window"):
            raise SaveDriverError("confirmation_open", "Zamknij otwarte potwierdzenie w grze i ponów próbę.")
        if await self._find(SAVE_NAME_FIELD, "editbox") is None:
            menu = await self._find(OPEN_SAVE, "button")
            if menu is None:
                await self._click(await self._find(MENU, "button"))
                menu = await self._visible(OPEN_SAVE, "button", "EU4 nie otworzyło menu gry po kliknięciu.")
            await self._click(menu)
            await self._visible(SAVE_NAME_FIELD, "editbox", "EU4 nie otworzyło okna zapisu po kliknięciu.")
        if not await self._local_selected():
            await self._click(await self._find(LOCAL_TAB, "button"))
            await self._wait(self._local_selected, bool, "local_save_unconfirmed",
                             "EU4 nie potwierdziło przełączenia na zapisy lokalne.")
        field = await self._filename()
        if len(field["text"]) > 200:
            raise SaveDriverError("unexpected_ui", "Zastana nazwa zapisu jest zbyt długa, aby bezpiecznie ją zastąpić.")
        if field["text"]:
            await self._click(field)
            self.target.clear_name(len(field["text"]))
            await self._wait_name("")
        await self._click(await self._filename())
        self.target.type_name(stem)
        await self._wait_name(stem)

        async def commit():
            button = await self._visible(SAVE, "button", "EU4 nie pokazało przycisku Zapisz.")
            point = await self._hover(button)
            if (not await self._local_selected() or (await self._filename())["text"] != stem
                    or await self._find("//DefaultConfirm", "window")):
                raise SaveDriverError("save_unconfirmed", "Okno zapisu zmieniło się przed kliknięciem przycisku Zapisz.")
            if not await self._under_pointer(button, point):
                self.target.require_pointer(point)
                raise SaveDriverError("save_unconfirmed", "Gra nie potwierdziła przycisku Zapisz pod wskaźnikiem.")
            self.target.click(point, final=True)

        await _retry_pointer(commit)
        # Give the game's next frame a chance to receive the click before restoring the cursor.
        await self.target.allow_frame(self.server)


class _SaveWindow(_GameWindow):
    def __init__(self, exe, identity, window, check_input):
        super().__init__(exe, identity, window, check_input)
        self.final_sent = False

    def _load_win32(self):
        super()._load_win32()
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._map_key = _bind(user32, "MapVirtualKeyW", wintypes.UINT, wintypes.UINT, wintypes.UINT)

    def click(self, xy, *, final=False):
        try:
            super().click(xy)
        except GameInputError as exc:
            raise SaveDriverError(exc.code, str(exc), save_may_exist=final and exc.click_may_have_landed) from exc
        self.final_sent = final

    def _key(self, key):
        scan = self._map_key(key, 0)
        detail = 1 | (scan << 16) | (1 << 24)  # Home/Delete are extended keys.
        self._send(0x0100, key, detail)  # WM_KEYDOWN
        self._send(0x0101, key, detail | (3 << 30))  # WM_KEYUP

    def clear_name(self, length):
        with self._physical_dpi():
            self._guard_cursor()
            self._key(0x24)  # Home
            for _ in range(length):
                self._guard_window()
                self._key(0x2E)  # Delete

    def type_name(self, stem):
        with self._physical_dpi():
            for character in stem:
                self._guard_cursor()
                self._send(0x0102, ord(character), 1)  # WM_CHAR, never a game shortcut

    async def allow_frame(self, server):
        self.restore_safe = False
        try:
            await _read(server, "tongs_frames", timeout=1)
        except SaveDriverError:
            return
        self.restore_safe = True
