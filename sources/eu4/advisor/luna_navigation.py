"""Read-only navigation evidence for Atlas, with no input through Tongs."""

import asyncio
import re
from typing import Annotated, Any

from mcp_types import ToolAnnotations
from pydantic import Field

from campaign_ui_driver import GameInputError, SUPPORTED_UI_VERSIONS, _session
from luna_economy import EXPENSE_TARGETS, read_expense_widget
from luna_navigation_shortcuts import ShortcutProfile


_PATH = re.compile(r"(?://)?[\w -]+(?:\[\d+\])?(?:/[\w -]+(?:\[\d+\])?)+")
# Map markers are behind the HUD. These are the map-window templates in
# mapicons.gui, not every window with a name containing "map".
_MAP_MARKERS = {
    "trade_mapicon", "loot_mapicon", "tradegoods_mapicon", "fort_mapicon",
    "objective_mapicon", "supply_depot_mapicon", "battle_mapicon",
    "reformation_conversion_mapicon", "institution_origin_mapicon",
    "minority_expulsion_mapicon", "unit_mapicon", "navy_mapicon",
    "combat_mapicon", "navy_combat_mapicon", "construction_progress_mapicon",
    "flip_progress_mapicon", "religious_school_mapicon", "cardinal_mapicon",
    "revolution_mapicon", "imperial_modifier_mapicon", "trade_onmap_flags_box",
    "trade_route_branch", "trade_wind_window", "province_name",
}
# Normal map-side containers and entries from the installed interface files.
_HUD = {
    "topbar", "speed_controls", "outliner", "outliner_top", "outliner_bottom",
    "outliner_list", "minimap_panel", "menubar", "mapmode_item",
    "message_icons", "messageicon_entry_window", "diplomessageicons_window",
    "diplomessageicon_entry_window", "buttonmenuwindow", "alerticon_window",
    "tooltip", "tooltiplayer", "countryview", "provinceview", "hints_test",
} | {"outliner_" + kind + "_entry" for kind in (
    "standard", "province", "siege", "combat", "buildarmy", "buildnavy",
    "buildcolony", "merchant", "unit", "mp_playerlist", "disabled_alert", "header",
)} | _MAP_MARKERS
_TRANSPARENT = {"menubar", "countryview", "buttonmenuwindow"}
_TOOLTIPS = {"tooltip", "tooltiplayer"}
_MODALS = {"menu", "menu_panel", "menu_load", "menu_save", "menu_unsync",
           "defaultconfirm", "console", "console_window", "chat_window"}
_MODAL_SUFFIX = ("dialog", "dialogue", "popup", "modal", "dialog_window", "popup_window", "modal_window")
_CLIENT = ("screen_x", "screen_y", "width", "height")


def _refuse(code, message):
    raise GameInputError(code, message)


def _root_name(path):
    return path.split("[", 1)[0].casefold()


def _bounds(widget):
    rect = widget.get("rect")
    if (isinstance(rect, dict) and all(type(rect.get(key)) is int for key in ("x", "y", "w", "h"))
            and min(rect["w"], rect["h"]) >= 0):
        return rect
    return None


def _overlap(first, second):
    return all(max(first[p], second[p]) < min(first[p] + first[span], second[p] + second[span])
               for p, span in (("x", "w"), ("y", "h")))


class _Probe:
    def __init__(self, server, tabs, expected_pid):
        self.server = server
        self.expected_pid = expected_pid
        self.panels = {definition[2] for definition in tabs.values()}
        self.identity = None

    async def _read(self, name, **arguments):
        result = await self.server.read_live(name, arguments)
        if result.get("available") is not True:
            _refuse("live_unavailable", "Nie udało się odczytać otwartej gry. Wróć do mapy i spróbuj ponownie.")
        # Some window and widget reads do not carry session fields. State
        # reads bracket the entire observation as well as these checks.
        if self.identity is not None and any(
                field in result and result[field] != value
                for field, value in zip(("pid", "process_start_ms", "session"), self.identity)):
            _refuse("session_changed", "Kampania zmieniła się podczas odczytu.")
        return result

    async def _state(self):
        state = await self._read("tongs_state")
        if state.get("in_game") is not True:
            _refuse("not_in_game", "Otwórz kampanię w EU4 i spróbuj ponownie.")
        identity = _session(state)
        if identity[0] != self.expected_pid:
            _refuse("wrong_process", "Odczyt gry dotyczy innego okna EU4.")
        self.identity = identity

    async def _window(self):
        window = await self._read("tongs_window")
        if window.get("focused") is not True or window.get("minimized") is not False:
            _refuse("game_not_focused", "Wróć do okna EU4 i spróbuj ponownie.")
        if (any(type(window.get(key)) is not int for key in (*_CLIENT, "thread_id"))
                or min(window["width"], window["height"], window["thread_id"]) <= 0):
            _refuse("window_unavailable", "EU4 nie podało rozmiaru swojego okna.")
        return {key: window[key] for key in (*_CLIENT, "thread_id")}

    async def _find(self, selector):
        payload = await self._read("tongs_ui_find", selector=selector, limit=2)
        count, matches = payload.get("count"), payload.get("matches")
        if count == 0 and payload.get("truncated") is False and matches == []:
            return None
        if (count != 1 or payload.get("truncated") is not False
                or not isinstance(matches, list) or len(matches) != 1):
            _refuse("ambiguous_widget", "Gra nie wskazała jednego pasującego elementu.")
        item = matches[0]
        if (not isinstance(item, dict) or item.get("visible") is not True or item.get("stale") is True
                or not isinstance(item.get("path"), str) or not item["path"]):
            _refuse("unexpected_ui", "Gra nie potwierdziła widoczności elementu.")
        if not isinstance(payload.get("ui_scale"), (int, float)) or not 0 < payload["ui_scale"] < 10:
            _refuse("unknown_scale", "Gra nie potwierdziła skali interfejsu.")
        return item

    async def _roots(self):
        events = await self._read("tongs_event_list", timeout=1)
        if events.get("events") != []:
            _refuse("event_open", "Sprawdź otwarte wydarzenie w grze, potem powtórz prośbę.")
        result = await self._read("tongs_ui_tree", depth=0, limit=2000)
        roots = result.get("widgets")
        if not isinstance(roots, list) or not roots or result.get("truncated") is not False:
            _refuse("unknown_context", "Luna nie rozpoznaje bieżącego widoku gry. Wróć do mapy.")
        visible_roots = {}
        for root in roots:
            if not isinstance(root, dict) or root.get("visible") is not True or root.get("stale") is True:
                _refuse("unknown_context", "Luna nie rozpoznaje bieżącego widoku gry. Wróć do mapy.")
            path = root.get("path")
            if not isinstance(path, str) or not path:
                raise _UnrecognizedView(path)
            name = _root_name(path)
            if name in _MODALS or name.endswith(_MODAL_SUFFIX):
                raise _UnrecognizedView(path)
            if path in visible_roots:
                _refuse("unknown_context", "Gra pokazuje kilka podobnych okien. Wróć do mapy.")
            visible_roots[path] = root
        if "topbar" not in visible_roots:
            _refuse("unknown_context", "Wróć do mapy kampanii i spróbuj ponownie.")
        if await self._find("//DefaultConfirm") is not None or await self._find("//menu_panel/menu_close_button") is not None:
            _refuse("modal_open", "Zamknij dodatkowe okno gry i spróbuj ponownie.")
        # The right-click menu has a persistent zero-size window template.
        # Dynamically inserted buttons indicate that the actual popup is open.
        if (any(_root_name(path) == "buttonmenuwindow" for path in visible_roots)
                and await self._find("//ButtonMenuWindow/ButtonMenuButton") is not None):
            _refuse("modal_open", "Zamknij menu kontekstowe gry i spróbuj ponownie.")
        return visible_roots

    async def _key_context(self, roots):
        for path, widget in roots.items():
            if _root_name(path) not in _HUD | self.panels and widget.get("type") not in ("text", "icon"):
                raise _UnrecognizedView(path)
        if await self._find("//*[type=editbox]") is not None:
            _refuse("editbox_open", "Zamknij pole wpisywania w grze i spróbuj ponownie.")
        return {path for path, widget in roots.items()
                if widget.get("type") not in ("text", "icon")
                and _root_name(path) not in _MAP_MARKERS | _TOOLTIPS}

    def _rect(self, item, window):
        rect = _bounds(item)
        if (rect is None
                or min(rect["x"], rect["y"]) < 0 or min(rect["w"], rect["h"]) < 4
                or rect["x"] + rect["w"] > window["width"] or rect["y"] + rect["h"] > window["height"]):
            _refuse("widget_position_unavailable", "Element jest poza widoczną częścią okna gry.")
        return {key: rect[key] for key in ("x", "y", "w", "h")}

    async def _button(self, path, sprite, window):
        button = await self._find(path)
        if (button is None or button.get("path") != path or button.get("type") != "button"
                or button.get("sprite") != sprite or button.get("enabled") is not True):
            _refuse("button_unavailable", "Przycisk zakładki jest teraz niedostępny.")
        return self._rect(button, window)

    async def _next_step(self, step, path, rect):
        profile = await asyncio.to_thread(ShortcutProfile.read, self.server.world.game_dir, self.identity[1])
        action = tuple(path.split("/")[-2:])
        key, conflicts = profile.lookup(action)
        for group, name in conflicts:
            selector = f"//{group}/{name}"
            if not _PATH.fullmatch(selector) or await self._find(selector) is not None:
                _refuse("shortcut_conflict", "Skrót zakładki jest przypisany do innej czynności na tym ekranie.")
        return {"stage": step, "key": key, "rect": rect}

    async def run(self, tab, definition, selector):
        await self._state()
        if not self.server.world.game_dir or self.server.world.version not in SUPPORTED_UI_VERSIONS:
            _refuse("unsupported_version", "Nawigacja wymaga zainstalowanej wersji EU4 1.37.5.")
        window = await self._window()
        roots = await self._roots()
        if definition is None:
            result = await self._opened("topbar", selector, None, roots, window)
        else:
            current_panels = roots.keys() & self.panels
            if len(current_panels) > 1 or (current_panels and "countryview" not in roots):
                _refuse("unknown_context", "Gra przełącza widok. Spróbuj ponownie za chwilę.")
            name, sprite, panel = definition
            tab_path = "countryview/countryview_tabs/tab_" + name
            if panel in current_panels:
                tab_rect = await self._button(tab_path, sprite, window) if selector is None else None
                result = await self._opened(panel, selector, tab_rect, roots, window, tab_path)
            else:
                context = await self._key_context(roots)
                if current_panels:
                    tab_rect = await self._button(tab_path, sprite, window)
                    result = await self._next_step("tab", tab_path, tab_rect)
                elif "countryview" not in roots:
                    shield = "topbar/player_shield"
                    shield_rect = await self._button(shield, "GFX_shield_fancy", window)
                    result = await self._next_step("shield", shield, shield_rect)
                else:
                    _refuse("unknown_context", "Gra przełącza widok. Spróbuj ponownie za chwilę.")
                if context != await self._key_context(await self._roots()):
                    _refuse("unknown_context", "Widok gry zmienił się przed wysłaniem skrótu.")
                result["source_context"] = "\n".join(sorted(context))

        if window != await self._window():
            _refuse("window_changed", "Okno gry zmieniło się podczas odczytu.")
        await self._state()
        pid, start, session = self.identity
        return {**result, "tab": tab, "window": window,
                "identity": {"pid": pid, "process_start_ms": start, "session": session}}

    async def _opened(self, panel, selector, rect, roots, window, target_path=None):
        if selector is not None:
            if expense := EXPENSE_TARGETS.get(selector):
                found = await read_expense_widget(self._read, expense)
                if found is None:
                    _refuse("expense_not_visible",
                            f"Przewiń wydatki w Gospodarce, aż zobaczysz „{expense.label}” i kwotę.")
                widget, _ = found
            else:
                widget = await self._find(selector)
            if widget is None or not widget["path"].startswith(panel + "/"):
                _refuse("widget_not_visible", "Zakładka jest otwarta. Wskazany element jest teraz niewidoczny.")
            target_path = widget["path"]
            rect = self._rect(widget, window)
        # Tongs exposes effective widget visibility and rectangles, with no
        # documented z-order. A foreign window intersecting the target makes
        # reliable pointing impossible even when ui_find reports visible.
        for path, root in roots.items():
            # Hover tooltips are temporary and do not change the underlying widget.
            if path == panel or _root_name(path) in _MAP_MARKERS | _TRANSPARENT | _TOOLTIPS:
                continue
            bounds = _bounds(root)
            if bounds is None or _overlap(rect, bounds):
                _refuse("widget_covered", "Inny element gry może zasłaniać miejsce, które Luna chce pokazać.")
        return {"stage": "opened", "panel": panel, "target_path": target_path, "rect": rect}


class _UnrecognizedView(GameInputError):
    def __init__(self, path):
        super().__init__("unknown_context", "Zamknij dodatkowe okno gry i spróbuj ponownie na mapie.")
        self.path = path if isinstance(path, str) else None


def register_probe(server, tabs):
    read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    @server.tool(annotations=read_only)
    async def eu4_luna_navigation_probe(
        tab: Annotated[str, Field(max_length=32)],
        expected_pid: Annotated[int, Field(gt=0)],
        selector: Annotated[str | None, Field(min_length=1, max_length=500)] = None,
    ) -> dict[str, Any]:
        """Zwróć bieżący widok i następny klawisz nawigacji albo prostokąt widocznego celu. Bez wejścia do gry."""
        definition = tabs.get(tab)
        panel = definition[2] if definition else "topbar"
        if tab and definition is None:
            return {"error_code": "unknown_tab", "error": "Luna nie rozpoznaje tej zakładki."}
        if ((not tab and selector is None)
                or (selector is not None and (not _PATH.fullmatch(selector) or not selector.removeprefix("//").startswith(panel + "/")))):
            return {"error_code": "unknown_target", "error": "Luna nie może wskazać tego elementu w wybranym panelu."}
        try:
            async with asyncio.timeout(5):
                return await _Probe(server, tabs, expected_pid).run(tab, definition, selector)
        except _UnrecognizedView as exc:
            return {"error_code": exc.code, "error": str(exc), "widget": exc.path}
        except GameInputError as exc:
            return {"error_code": exc.code, "error": str(exc)}
        except TimeoutError:
            return {"error_code": "read_timeout", "error": "EU4 nie odpowiedziało na czas. Spróbuj ponownie."}
