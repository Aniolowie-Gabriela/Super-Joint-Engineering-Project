"""TongsGameBridge: the Supporter's only way into the running game.

Tongs' MCP server is used in process (no stdio): ``server.list_tools()`` gives the tools,
``server.call_tool()`` sends one pipe command. Our own tools (screenshot as JPEG, game file
search/read, compact interface reads: game_ui_read / game_ui_windows / game_tooltip, see
``ui_reader``) sit next to them. Journal lines (``ToolOutcome.summary``) never name widgets
or tools. Nothing here raises for a game problem: callers get ``ToolOutcome(is_error=True)``
or a ``GameStatus`` with the reason.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import jsonschema

from eu4_supporter.contracts import GameBridge, GameStatus, PlannedCall, ToolKind, ToolOutcome, ToolSpec
from eu4_supporter.game.files import READ_SPEC, READ_TOOL, SEARCH_SPEC, SEARCH_TOOL, GameFileError, GameFiles
from eu4_supporter.game.install import find_game_dir, read_tongs_settings
from eu4_supporter.game.screenshot import png_to_jpeg
from eu4_supporter.game import ui_reader
from eu4_supporter.game.procedures import (
    MSG_REGISTRY,
    PROCEDURE_NAMES,
    PROCEDURE_SPECS,
    GameProcedures,
    ScreenRead,
    probe_windows,
    raw_from_bridge,
    registry_broken,
)

log = logging.getLogger(__name__)

MAX_TEXT_CHARS = 24_000
SCREENSHOT_TOOL = "game_screenshot"
UI_READ_TOOL = "game_ui_read"
UI_WINDOWS_TOOL = "game_ui_windows"
TOOLTIP_TOOL = "game_tooltip"
EVENTS_TOOL = "game_events"
EVENT_DESCRIPTION_CHARS = 1500

# Tongs tools the model never gets: cheats, save loading, the escape hatch, long waits and
# plumbing the bridge handles itself; tongs_screenshot is replaced by game_screenshot and
# tongs_ui_tree by game_ui_read / game_ui_windows.
EXCLUDED_TOOLS = frozenset({
    "tongs_console", "tongs_save_load", "tongs_raw", "tongs_run_until", "tongs_wait_until",
    "tongs_cancel", "tongs_release", "tongs_journal", "tongs_threads", "tongs_frames",
    "tongs_ready", "tongs_screenshot", "tongs_ui_tree",
})

# What the model gets (owner's decision 2026-12-26): it opens windows and reads them to advise, and changes
# nothing in the country. An allow list, so a new Tongs tool or procedure stays out until someone adds it.
# No free clicks, keys or text here: any of them could agree to a dialog or pick an event option.
ADVISOR_TOOLS = frozenset({
    # other countries, provinces and armies. Not tongs_state, tongs_player and game_estates: the program reads the date,
    # the player's country, its estates and crown land by itself and puts them with every question (state.py)
    "tongs_country", "tongs_province", "tongs_units", "tongs_selection", "tongs_cursor",
    # what is on screen, and the game files
    "game_ui_windows", "game_ui_read", "game_tooltip", "game_screenshot", "tongs_ui_find",
    "game_files_search", "game_file_read",
    # opening things to read them
    "game_open_view", "game_alert_open", "game_close_windows", "tongs_province_open", "tongs_province_goto",
    "tongs_map_mode", "tongs_scroll",
    # ready-made reports (they open what they need and close it again)
    "game_events", "game_country_overview", "game_alerts", "game_advisor_candidates", "game_rival_candidates",
    "game_parliament_issues", "game_estate_privileges", "game_edicts",
})

# Tongs describes what its commands return, not when a supporter needs them. This goes before its own text.
TONGS_USE = {
    "tongs_country": "Use it for ANOTHER country: its size, provinces, rivals, allies, truces and opinion of the player. Do not use "
                     "it for the player's own country: its state is with the question.",
    "tongs_province": "Use it when the advice is about one province (owner, cores, development). Do not use it for a list of "
                      "provinces one by one: ask only for those the answer rests on.",
    "tongs_units": "Use it to compare armies or to find where one stands. Do not use it to order anything.",
    "tongs_selection": "Use it when the player says \"this province\". Do not use it for provinces he names.",
    "tongs_cursor": "Use it when the player says \"here\" or \"this\" about something under his mouse. Do not use it otherwise.",
    "tongs_ui_find": "Use it for a click_point or a sprite that game_ui_read does not show. Do not use it to read texts.",
    "tongs_scroll": "Use it to bring the next rows of a list on screen. Do not use it on the map.",
    "tongs_province_open": "Use it when the player is to click in a province's window, or to read it. Do not use it for facts "
                           "tongs_province gives without opening anything.",
    "tongs_province_goto": "Use it when the player asks where a place is. Do not use it unasked: it moves his camera.",
    "tongs_map_mode": "Use it when the player asks to see something on the map (trade, religion). Do not use it unasked.",
}

# What the model may only propose (owner's decision 2026-12-27): ``plan`` turns the call into a sentence for the
# player, ``perform`` runs it after his yes, and ``call`` always refuses it. Left out on purpose:
# game_advisors_fill (spends nearly all the gold), game_parliament_debate (its start was never measured), diplomacy,
# marches, dismissing alerts, event options, free clicks and keys.
CONSENT_TOOLS = frozenset({
    "game_budget_set", "game_advisor_hire", "game_rivals_set", "game_estate_privilege_grant", "game_crown_land",
    "game_general_recruit", "game_edict_set",
})
PROPOSAL_ONLY = (
    "PROPOSAL ONLY: nothing happens in the game when you call this. It stores the change until the player agrees. "
    "Call it only when the player explicitly told you to set something. "
)
# Not for a proposal: the view is always closed, a candidate's number changes between the proposal and the
# consent, handing a general to an army was never measured, and what an edict replaces the player reads himself.
UNPROPOSABLE_ARGS = ("keep_open", "candidate", "assign_to", "replace")

# Clicks sent straight to Tongs. The checked ones are refused, never
# misplaced, when the player's mouse takes the pointer; the blind ones click whatever is there.
CHECKED_CLICKS = frozenset({"tongs_ui_click", "tongs_event_choose"})
BLIND_CLICKS = frozenset({"tongs_click_point", "tongs_scroll"})
POINTER_ERRORS = frozenset({"covered", "not_visible"})

UI_TREE_DEPTH = 32
UI_TREE_LIMIT = 5000
TOOLTIP_DELAY_S = 0.6  # after the wiggle, before the cursor and ToolTip reads (measured live)
TOOLTIP_TRIES = 3


def _consent_spec(spec: ToolSpec) -> ToolSpec:
    """A changing procedure as the model sees it: a proposal, with only the arguments the player can agree to."""
    schema = json.loads(json.dumps(spec.input_schema))
    for name in UNPROPOSABLE_ARGS:
        schema["properties"].pop(name, None)
    if spec.name == "game_advisor_hire":
        schema["required"] = ["slot", "name"]
    return ToolSpec(spec.name, PROPOSAL_ONLY + spec.description, schema, "propose")


CONSENT_SPECS = {spec.name: _consent_spec(spec) for spec in PROCEDURE_SPECS if spec.name in CONSENT_TOOLS}

SCREENSHOT_SPEC = ToolSpec(
    name=SCREENSHOT_TOOL,
    kind="read",
    description=(
        "A picture of the game window as the player sees it (works while the window is covered). Use it when the "
        "player asks what you see, or when no other read shows the thing (the map, a picture). Do not use it for "
        "numbers and texts: the typed reads give them exactly."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
UI_READ_SPEC = ToolSpec(
    name=UI_READ_TOOL,
    kind="read",
    description=(
        "Reads an open game window as short lines, one per widget: buttons (with [wyłączony] when disabled), texts, "
        "edit boxes and check boxes. Use it for a window the player has open or one you have just opened. Do not use "
        "it for what stands in the game state with the question, or when a ready-made report covers the matter "
        "(advisors, rivals, privileges, edicts). Pass a window or a part of one as the selector (\"countrycourtview\", "
        "\"countrydiplomacyview//diploaction_list\", \"DefaultConfirm\"); without it every open window is read, which is "
        "long. Each line starts with the kind and the FULL path of the widget, and that path is a selector for "
        "game_ui_read and game_tooltip. Widgets of one place share a line: 'tekst topbar/: text_gold \"58\", text_ADM "
        "\"42\"'; there the selector is the path before the colon plus the name (topbar/text_gold). A list row (path "
        "ending in [n]) with one button is one line: the button, then the texts of the row after ' — '. In a "
        "selector // means anywhere below, names take * and ?, filters are [2], [type=button], [text~=...] "
        "(contains), [enabled], [disabled]."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "selector": {
                "type": "string",
                "minLength": 1,
                "description": "Start from the widgets this selector matches (a window name or a path); "
                "leave out for all open windows.",
            },
            "include_hidden": {
                "type": "boolean",
                "default": False,
                "description": "Also show widgets whose visible flag is false (marked [ukryty]). The game still "
                "draws some of them (rival slots, alerts); game_tooltip works on them.",
            },
            "max_lines": {
                "type": "integer",
                "minimum": 1,
                "maximum": ui_reader.MAX_MAX_LINES,
                "default": ui_reader.DEFAULT_MAX_LINES,
                "description": f"Most lines to return (default {ui_reader.DEFAULT_MAX_LINES}).",
            },
        },
        "additionalProperties": False,
    },
)
UI_WINDOWS_SPEC = ToolSpec(
    name=UI_WINDOWS_TOOL,
    kind="read",
    description=(
        "The names of the windows now on screen (topbar, outliner, countryview, countrycourtview, provinceview, "
        "DefaultConfirm, menu, ...) and the tooltip text when one is shown. Use it first when the player asks about "
        "something he has open (\"which one do I pick?\") and there is no event. Do not use it before a ready-made "
        "report: those open what they need. \"(niepewne)\" after a name: the player's mouse was in the way, so it is "
        "not sure."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
TOOLTIP_SPEC = ToolSpec(
    name=TOOLTIP_TOOL,
    kind="read",
    description=(
        "The game's own tooltip for a widget or a point: why a button is disabled, what a number is made of, what an "
        "effect does. Use it when the answer hangs on exactly that. Do not use it to go through a list one by one: "
        "the reports list privileges, advisors and rivals with their effects. Give `selector` (a widget path from "
        "game_ui_read) or client pixels `x` and `y`. It only moves the game's pointer and clicks nothing; \"brak "
        "podpowiedzi\": the game shows none."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "selector": {"type": "string", "minLength": 1, "description": "The widget to hover (one match)."},
            "x": {"type": "integer", "minimum": 0, "description": "Client x in pixels (with y)."},
            "y": {"type": "integer", "minimum": 0, "description": "Client y in pixels (with x)."},
        },
        "additionalProperties": False,
    },
)
EVENTS_SPEC = ToolSpec(
    name=EVENTS_TOOL,
    kind="read",
    description=(
        "The events now open on the player's screen: title, description, the options as shown (number, text, option "
        "key, disabled or not) and the definition from the game files with what every option really does. Use it "
        "whenever the player asks what to pick and an event may be open. Do not use it to choose: it only reads. "
        "Match an option to its block by the option key; options whose trigger fails are not shown in the game."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
OWN_SPECS = (SCREENSHOT_SPEC, SEARCH_SPEC, READ_SPEC, UI_READ_SPEC, UI_WINDOWS_SPEC, TOOLTIP_SPEC, EVENTS_SPEC)

MSG_OK = "Gra połączona."
MSG_NO_GAME = "Uruchom EU4 przez Anvil, a potem kliknij Połącz ponownie."
MSG_NO_ANSWER = "Gra nie odpowiada. Poczekaj chwilę i kliknij Połącz ponownie."
MSG_MENU = "Wczytaj kampanię w EU4."
MSG_NO_INPUT = (
    "Włącz w panelu Anvil (Ctrl+Shift+F12) opcję „Polecenia klawiatury, myszy i nawigacji” "
    "(Keyboard, mouse and navigation commands) i uruchom grę ponownie."
)
MSG_SUSPENDED = "W ironmanie i grze wieloosobowej Anvil blokuje Supportera; zezwól na niego w ustawieniach Anvila."

ServerFactory = Callable[[], Any]
Sleep = Callable[[float], Awaitable[Any]]
CommandTypes = Callable[[], Mapping[str, str]]
GameDirFinder = Callable[[], Path | None]


def _default_server() -> Any:
    from tongs_mcp.server import build_server

    return build_server()


def _default_command_types() -> Mapping[str, str]:
    from tongs_mcp.server import tool_commands

    return {name: commands.type for name, commands in tool_commands().items()}


# --------------------------------------------------------------------------- result conversion

def text_block(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def error_outcome(message: str) -> ToolOutcome:
    return ToolOutcome(content=[text_block(message)], is_error=True)


def truncate(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[ucięto {len(text) - limit} znaków]"


PLUMBING = frozenset({
    "command", "pid", "process_start_ms", "session", "queued_ms", "run_ms", "frame", "date_raw", "hour",
    "speed_internal", "map_mode_id",
})
"""Fields of every Tongs answer that say nothing about the country; the code reads them from ``answer_data``."""


def compact_json(text: str) -> str:
    """JSON answers re-dumped on one line without \\u escapes and ``PLUMBING``; other text unchanged."""
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return text
    try:
        value = json.loads(stripped)
    except ValueError:
        return text
    if isinstance(value, dict):
        value = {key: part for key, part in value.items() if key not in PLUMBING}
    return json.dumps(value, ensure_ascii=False, separators=(", ", ": "))


def _field(item: Any, *names: str) -> Any:
    for name in names:
        if isinstance(item, Mapping):
            if name in item:
                return item[name]
        elif hasattr(item, name):
            return getattr(item, name)
    return None


def _convert_item(item: Any) -> tuple[str | None, dict[str, Any] | None]:
    """One MCP content item -> (text, None) or (None, Anthropic image block)."""
    kind = _field(item, "type")
    if kind == "text":
        return compact_json(str(_field(item, "text") or "")), None
    if kind == "image":
        source = _field(item, "source")
        if isinstance(source, Mapping):
            return None, {"type": "image", "source": dict(source)}
        data = _field(item, "data")
        mime = _field(item, "mime_type", "mimeType") or "image/png"
        if isinstance(data, str):
            return None, {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}
    if isinstance(item, (Mapping, list)):
        return json.dumps(item, ensure_ascii=False, separators=(", ", ": "), default=str), None
    dump = getattr(item, "model_dump", None)
    if callable(dump):
        return json.dumps(dump(mode="json", exclude_none=True), ensure_ascii=False, separators=(", ", ": ")), None
    return str(item), None


def to_outcome(result: Any) -> ToolOutcome:
    """CallToolResult / content list / plain dict -> ToolOutcome (text merged and truncated)."""
    is_error = bool(_field(result, "is_error", "isError"))
    if isinstance(result, Mapping) and isinstance(result.get("content"), list):
        items: list[Any] = result["content"]
    elif isinstance(result, Mapping):
        items = [result]
        is_error = is_error or result.get("ok") is False
    elif isinstance(result, list):
        items = result
    elif hasattr(result, "content"):
        items = list(result.content or [])
    else:
        items = [result]
    texts: list[str] = []
    images: list[dict[str, Any]] = []
    for item in items:
        text, image = _convert_item(item)
        if image is not None:
            images.append(image)
        elif text:
            texts.append(text)
    content = [text_block(truncate("\n".join(texts)))] if texts else []
    content += images
    return ToolOutcome(content=content or [text_block("(no output)")], is_error=is_error)


def answer_data(result: Any) -> dict[str, Any] | None:
    """The plugin's JSON answer as a dict (structured content, else the first text item)."""
    structured = _field(result, "structured_content", "structuredContent")
    if isinstance(structured, dict):
        return structured
    if isinstance(result, Mapping) and "content" not in result:
        return dict(result)
    for item in _field(result, "content") or (result if isinstance(result, list) else []):
        if _field(item, "type") == "text":
            try:
                value = json.loads(str(_field(item, "text")))
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    return None


def _event_rows(data: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The events of a tongs_event_list answer."""
    if data is None:
        return []
    events = data.get("events")
    if not isinstance(events, list):
        events = next((v for v in data.values() if isinstance(v, list) and v and isinstance(v[0], dict)), [])
    return [e for e in events if isinstance(e, dict)]


def _error_text(data: Mapping[str, Any]) -> str:
    error = data.get("error")
    if isinstance(error, str) and error:
        message = data.get("message")
        return f"{error}: {message}" if isinstance(message, str) and message else error
    return json.dumps(dict(data), ensure_ascii=False, default=str)[:500]


# --------------------------------------------------------------------------- journal lines

MAP_MODES_PL = {
    "political": "polityczny", "terrain": "terenu", "trade": "handlu", "religion": "religii",
    "diplomatic": "dyplomacji", "culture": "kultur", "development": "rozwoju", "trade_goods": "towarów",
    "region": "regionów", "area": "obszarów", "supply": "zaopatrzenia", "climate": "klimatu",
}

TABS_PL = {
    "court": "Dwór", "gov": "Rząd", "government": "Rząd", "diplomacy": "Dyplomacja",
    "economy": "Gospodarka", "trade": "Handel", "technology": "Technologia", "ideas": "Idee",
    "missions": "Misje", "decisions": "Decyzje", "stability": "Stabilność i ekspansja",
    "religion": "Religia", "military": "Wojsko", "subjects": "Poddani", "estates": "Stany",
}

KEYS_PL = {
    "escape": "Escape", "return": "Enter", "kp_enter": "Enter", "space": "spację", "tab": "Tab",
    "backspace": "Backspace", "delete": "Delete", "minus": "klawisz minus", "equals": "klawisz =",
    "grave": "klawisz tyldy", "kp_plus": "plus", "kp_minus": "minus", "up": "strzałkę w górę",
    "down": "strzałkę w dół", "left": "strzałkę w lewo", "right": "strzałkę w prawo", "home": "Home",
    "end": "End", "page_up": "Page Up", "page_down": "Page Down", "shift": "Shift", "ctrl": "Ctrl",
    "control": "Ctrl", "alt": "Alt",
}
_MODIFIERS_PL = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift"}

# Teksty przycisków, które same nic graczowi nie mówią: wtedy wygrywa opis ze ścieżki.
GENERIC_BUTTON_TEXTS = frozenset({
    "ok", "confirm", "cancel", "close", "back", "yes", "no", "accept", "decline", "x", "done",
})

CLICK_FALLBACK = "Kliknąłem w oknie gry"


def _clip(text: Any, limit: int = 60) -> str:
    value = " ".join(str(text).split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def key_phrase(name: Any) -> str:
    """'escape' -> 'Nacisnąłem Escape', 'ctrl+s' -> 'Nacisnąłem Ctrl+S', 'f1' -> 'Nacisnąłem F1'."""
    parts = [p for p in str(name or "").lower().split("+") if p]
    if not parts:
        return "Nacisnąłem klawisz"
    *mods, key = parts
    if re.fullmatch(r"f\d{1,2}|[a-z0-9]", key):
        label = key.upper()
    else:
        label = KEYS_PL.get(key, "klawisz")
    if mods:
        if label.startswith("strzałkę "):
            return "Nacisnąłem " + "+".join(_MODIFIERS_PL.get(m, m.title()) for m in mods) + " i " + label
        label = "+".join([*(_MODIFIERS_PL.get(m, m.title()) for m in mods), label.removeprefix("klawisz ")])
    return f"Nacisnąłem {label}"


def known_click(path: Any) -> str | None:
    """Polski opis kliknięcia dobrze znanego widżetu po jego ścieżce/selektorze, albo None."""
    names = ui_reader.path_names(path)
    if not names:
        return None
    last = names[-1]
    if last in ("agreebutton", "agree_button", "okbutton"):
        if "defaultdiplomacydialog" in names:
            return "Potwierdziłem akcję dyplomatyczną"
        if "confirmandnameleaderdialog" in names:
            return "Potwierdziłem nowego dowódcę"
        return "Potwierdziłem w okienku gry"
    if last in ("declinebutton", "decline_button", "cancelbutton"):
        return "Anulowałem okienko gry"
    if last in ("close_button", "closebutton", "close"):
        return "Zamknąłem okno"
    if last in ("back_button", "backbutton"):
        return "Wróciłem do poprzedniej listy"
    if last.startswith("tab_"):
        tab = TABS_PL.get(last.removeprefix("tab_"))
        return f"Otworzyłem zakładkę: {tab}" if tab else "Otworzyłem zakładkę w oknie kraju"
    if last == "player_shield":
        return "Otworzyłem widok kraju"
    if last == "continue_game_button":
        return "Wczytałem ostatni zapis"
    if last == "advisor_button":
        if "advisor_selection_entry" in names:
            return "Wybrałem kandydata na doradcę"
        return "Otworzyłem listę kandydatów na doradcę"
    if last == "outliner_standard":
        return "Zaznaczyłem jednostkę"
    if last == "button_diploaction" and "provinceview" in names:
        return "Otworzyłem dyplomację z krajem"
    return None


def _answer_widget_text(answer: Mapping[str, Any] | None) -> tuple[str, str | None]:
    """(tekst klikniętego widżetu, jego ścieżka) z odpowiedzi tongs_ui_click, jeśli je podała.

    Opis narzędzia w tongs-mcp 0.37 nie wymienia tekstu w odpowiedzi, więc sprawdzamy kilka
    rozsądnych miejsc (text/path na górze albo w widget/clicked/match/target)."""
    if not isinstance(answer, Mapping):
        return "", None
    places: list[Mapping[str, Any]] = [answer]
    places += [answer[k] for k in ("widget", "clicked", "match", "target") if isinstance(answer.get(k), Mapping)]
    text, path = "", None
    for place in places:
        if not text:
            text = ui_reader.clean_text(place.get("text"))
        if path is None and isinstance(place.get("path"), str) and place["path"]:
            path = place["path"]
    return text, path


def click_summary(
    selector: Any,
    answer: Mapping[str, Any] | None = None,
    widget_text: Callable[[str], str | None] | None = None,
) -> str:
    """Opis kliknięcia bez nazw widżetów: tekst przycisku, znany opis albo ogólnik."""
    text, path = _answer_widget_text(answer)
    if not text and widget_text is not None:
        for key in (path, str(selector or "")):
            found = widget_text(key) if key else None
            if found:
                text = ui_reader.clean_text(found)
                break
    known = known_click(path) or known_click(selector)
    if text and (known is None or text.lower().strip(" .!") not in GENERIC_BUTTON_TEXTS):
        return f"Kliknąłem „{_clip(text)}”"
    return known or CLICK_FALLBACK


def act_summary(
    name: str,
    args: Mapping[str, Any],
    province_name: Callable[[Any], str | None] | None = None,
    *,
    answer: Mapping[str, Any] | None = None,
    widget_text: Callable[[str], str | None] | None = None,
) -> str:
    """One Polish past-tense line for the action journal, never with widget or tool names."""

    def province() -> str:
        pid = args.get("province_id")
        found = province_name(pid) if province_name and pid is not None else None
        return found or f"nr {pid}"

    match name:
        case "tongs_ui_click":
            return click_summary(args.get("selector", ""), answer, widget_text)
        case "tongs_key":
            return key_phrase(args.get("name", ""))
        case "tongs_text":
            return "Wpisałem tekst"
        case "tongs_event_choose":
            if args.get("option") is not None:
                return f"Wybrałem opcję {args['option']} w wydarzeniu"
            return f"Wybrałem opcję „{_clip(args.get('option_text', ''), 40)}” w wydarzeniu"
        case "tongs_unit_split":
            return "Podzieliłem armię"
        case "tongs_unit_merge":
            return "Połączyłem armie"
        case "tongs_unit_drill":
            return "Włączyłem musztrę armii" if args.get("start") else "Wyłączyłem musztrę armii"
        case "tongs_province_open":
            return f"Otworzyłem prowincję {province()}"
        case "tongs_province_goto":
            return f"Pokazałem prowincję {province()}"
        case "tongs_map_mode":
            pl = MAP_MODES_PL.get(str(args.get("mode", "")).lower())
            return f"Przełączyłem mapę na tryb {pl}" if pl else "Przełączyłem tryb mapy"
        case "tongs_pause":
            return "Zatrzymałem grę"
        case "tongs_resume":
            return "Wznowiłem grę"
        case "tongs_speed":
            return f"Ustawiłem prędkość gry na {args.get('speed', '')}".strip()
        case "tongs_click_point":
            which = "prawym przyciskiem " if args.get("button") == "right" else ""
            return f"Kliknąłem {which}w punkt na ekranie gry"
        case "tongs_move":
            return "Przesunąłem kursor w grze"
        case "tongs_scroll":
            return "Przewinąłem kółkiem myszy"
    return "Wykonałem działanie w grze"


def province_name_in(answer: Mapping[str, Any] | None, province_id: Any) -> str | None:
    """Nazwa prowincji z odpowiedzi Tongs (tongs_province albo province {id, name} w odpowiedzi)."""
    if not isinstance(answer, Mapping):
        return None
    for place, need_id in ((answer.get("province"), False), (answer, True)):
        if not isinstance(place, Mapping):
            continue
        name, pid = place.get("name"), place.get("id")
        if pid is None and need_id:
            continue
        if isinstance(name, str) and name.strip() and (pid is None or str(pid) == str(province_id)):
            return name.strip()
    return None


# --------------------------------------------------------------------------- the bridge

class TongsGameBridge(GameBridge):
    def __init__(
        self,
        server_factory: ServerFactory = _default_server,
        game_dir: Path | None = None,
        *,
        command_types: CommandTypes = _default_command_types,
        find_dir: GameDirFinder = find_game_dir,
        sleep: Sleep = asyncio.sleep,
        read_only: bool = True,
    ) -> None:
        self._read_only = read_only  # only ADVISOR_TOOLS and CONSENT_TOOLS exist; False: every tool (procedure tests)
        self._factory = server_factory
        self._sleep = sleep
        self._command_types = command_types
        self._find_dir = find_dir
        self._server: Any = None
        self._server_problem: str | None = None
        self._game_dir = Path(game_dir) if game_dir is not None else None
        self._dir_known = game_dir is not None
        self._files: GameFiles | None = None
        self._specs: list[ToolSpec] | None = None
        self._by_name: dict[str, ToolSpec] = {}
        self._player: tuple[str | None, str, str | None, str | None] | None = None  # (run, date, tag, name)
        self._paused_by_luna = False
        self._ui_texts: dict[str, str] = {}  # widget path -> its text, from the last UI reads
        # Whole player actions (advisor, diplomacy, march, closing windows) with their own journal
        # line. GameFiles gives English names, the procedures' own table Polish ones first.
        self._procedures = GameProcedures(raw_from_bridge(self), sleep=sleep, english_name=self._english_name)

    # ---- lazy parts

    def _get_server(self) -> Any:
        if self._server is None and self._server_problem is None:
            try:
                self._server = self._factory()
            except Exception as e:  # tongs_mcp missing or broken: no game for us
                self._server_problem = f"the Tongs MCP server is unavailable ({type(e).__name__}: {e})"
                log.warning("Tongs server unavailable: %s", e)
        return self._server

    @property
    def game_dir(self) -> Path | None:
        if not self._dir_known:
            self._dir_known = True
            try:
                self._game_dir = self._find_dir()
            except Exception as e:
                log.warning("Cannot find the EU4 folder: %s", e)
        return self._game_dir

    def _game_files(self) -> GameFiles | None:
        if self._files is None and self.game_dir is not None:
            self._files = GameFiles(self.game_dir)
        return self._files

    def _english_name(self, tag: str) -> str | None:
        files = self._game_files()
        return files.country_name(tag) if files is not None else None

    # ---- tools

    async def tool_specs(self) -> list[ToolSpec]:
        if self._specs is None:
            specs = list(OWN_SPECS) + list(PROCEDURE_SPECS) + await self._tongs_specs()
            if self._read_only:
                # "read": opening a window is no change in the game: no pause, no journal line
                specs = [replace(s, kind="read") for s in specs if s.name in ADVISOR_TOOLS | CONSENT_TOOLS]
            specs = [CONSENT_SPECS.get(s.name, s) for s in specs]
            specs.sort(key=lambda s: s.name)
            self._specs = specs
            self._by_name = {s.name: s for s in specs}
        return list(self._specs)

    async def _tongs_specs(self) -> list[ToolSpec]:
        server = self._get_server()
        if server is None:
            return []
        try:
            tools = await server.list_tools()
        except Exception as e:
            log.warning("Tongs list_tools failed: %s", e)
            return []
        try:
            types = dict(self._command_types())
        except Exception as e:
            log.warning("Tongs command types unavailable: %s", e)
            types = {}
        specs = []
        for tool in tools:
            name = str(_field(tool, "name"))
            if name in EXCLUDED_TOOLS or not name.startswith("tongs_"):
                continue
            use = TONGS_USE.get(name, "") if self._read_only else ""
            schema = json.loads(json.dumps(
                _field(tool, "input_schema", "inputSchema") or {"type": "object", "properties": {}}))
            for own in ("expect_pid", "expect_start_ms"):   # the model never sees the process id: see PLUMBING
                (schema.get("properties") or {}).pop(own, None)
            specs.append(ToolSpec(
                name=name,
                description="\n".join(filter(None, (use, str(_field(tool, "description") or "").split("\n\nWith expect_pid")[0]))),
                input_schema=schema,
                kind=_kind(types.get(name), _field(tool, "annotations")),
            ))
        return specs

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        outcome = await self._call(name, args)
        if outcome.is_error and _outcome_registry_broken(outcome):
            # the interface cannot be read until the game restarts: say it once, plainly
            log.warning("Tongs widget registry unreadable (tool %s)", name)
            return error_outcome(MSG_REGISTRY)
        return outcome

    # ---- changes the player agreed to

    async def plan(self, name: str, args: dict[str, Any]) -> PlannedCall | ToolOutcome:
        """See ``GameBridge.plan``: only the last reads, no call to the game."""
        spec = CONSENT_SPECS.get(name)
        if spec is None:
            return error_outcome(f"{name!r} cannot be proposed. Proposals: {', '.join(sorted(CONSENT_SPECS))}.")
        problem = _schema_problem(spec, args or {})
        if problem is not None:
            return error_outcome(problem)
        try:
            return self._procedures.plan(name, args or {})
        except Exception as e:
            log.exception("Planning %s failed", name)
            return error_outcome(f"{name}: could not prepare the proposal ({type(e).__name__}).")

    async def perform(self, call: PlannedCall) -> ToolOutcome:
        """See ``GameBridge.perform``. The caller pauses the game and gives it back."""
        if not isinstance(call, PlannedCall) or call.tool not in CONSENT_TOOLS:
            return _refused("Tej zmiany nie wykonuję sam.")
        expect = dict(call.expect)
        status = await self.status()
        if status.code != "ok":
            return _refused(status.message_pl)
        if (status.run or "") != expect.pop("run", None):
            return _refused("Coś się zmieniło: w grze jest teraz inna rozgrywka. Niczego nie zrobiłem.")
        try:
            args = json.loads(call.args_json)
            if _schema_problem(CONSENT_SPECS[call.tool], args) is not None:
                return _refused("Nie rozumiem już tej propozycji. Niczego nie zrobiłem.")
            return await self._procedures.perform(call.tool, args, expect)
        except Exception:
            log.exception("Performing %s failed", call.tool)
            message = "Przerwałem przez nieoczekiwany błąd. Sprawdź w grze, czy coś się zmieniło."
            return ToolOutcome([text_block(message)], True, message, "unknown")

    async def _call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        if name in CONSENT_TOOLS:
            return error_outcome(f"{name} changes the game, so it only runs after the player agrees. Nothing was done.")
        try:
            await self.tool_specs()
            spec = self._by_name.get(name)
            if spec is None:
                return error_outcome(f"Unknown tool {name!r}. Use only the tools you were given.")
            args = dict(args or {})
            if name == SCREENSHOT_TOOL:
                return await self._screenshot()
            if name == EVENTS_TOOL:
                return await self._events()
            if name in (SEARCH_TOOL, READ_TOOL):
                return await self._files_tool(spec, args)
            if name in PROCEDURE_NAMES:
                return await self._procedures.call(name, args)  # sets its own summary; never raises
            if name in (UI_READ_TOOL, UI_WINDOWS_TOOL, TOOLTIP_TOOL):
                problem = _schema_problem(spec, args)
                if problem is not None:
                    return error_outcome(problem)
                if name == UI_READ_TOOL:
                    return await self._ui_read(args)
                if name == UI_WINDOWS_TOOL:
                    return await self._ui_windows()
                return await self._tooltip(args)
            outcome, data = await self._call_input(name, args)
            if name == "tongs_ui_find" and not outcome.is_error and data is not None:
                self._remember_texts(data.get("matches"))
            if spec.kind == "act" and not outcome.is_error:
                if name in ("tongs_pause", "tongs_resume"):
                    self._paused_by_luna = False  # the model took the pause over; leave it as it set it
                outcome.summary = await self._summary(name, args, data)
            return outcome
        except Exception as e:
            log.exception("Tool %s failed", name)
            return error_outcome(f"{name} failed: {type(e).__name__}: {e}")

    async def _call_input(self, name: str, args: dict[str, Any]) -> tuple[ToolOutcome, dict[str, Any] | None]:
        """``_call_tongs_full`` that the player's moving mouse cannot spoil. A blind click runs with the
        real mouse blocked (~0.3 s). A checked click runs with the mouse free first and is repeated
        with it blocked only when Tongs refused because of what is under the pointer."""
        guard = self._procedures.guard
        if name in BLIND_CLICKS:
            with guard.hold():
                return await self._call_tongs_full(name, args)
        outcome, data = await self._call_tongs_full(name, args)
        if name in CHECKED_CLICKS and outcome.is_error and data is not None and data.get("error") in POINTER_ERRORS:
            with guard.hold():
                return await self._call_tongs_full(name, {k: v for k, v in args.items() if k != "wait"})
        return outcome, data

    async def _call_tongs(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        return (await self._call_tongs_full(name, args))[0]

    async def _call_tongs_full(self, name: str, args: dict[str, Any]) -> tuple[ToolOutcome, dict[str, Any] | None]:
        """The outcome for the model and the plugin's JSON answer (None when there is none)."""
        server = self._get_server()
        if server is None:
            return error_outcome(self._server_problem or "the game is not reachable"), None
        try:
            result = await server.call_tool(name, args)
        except Exception as e:  # ToolError: pipe missing, bad arguments, timeout...
            return error_outcome(str(e) or type(e).__name__), None
        return to_outcome(result), answer_data(result)

    async def _tongs_json(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        """(answer, None) for an ok answer, else (answer or None, error text)."""
        server = self._get_server()
        if server is None:
            return None, self._server_problem or "the game is not reachable"
        try:
            result = await server.call_tool(name, args)
        except Exception as e:
            return None, str(e) or type(e).__name__
        data = answer_data(result)
        if data is None:
            return None, f"{name}: unexpected answer"
        if data.get("ok") is not True or _field(result, "is_error", "isError"):
            return data, _error_text(data)
        return data, None

    async def _summary(self, name: str, args: Mapping[str, Any], answer: Mapping[str, Any] | None) -> str:
        tongs_name: str | None = None
        if name in ("tongs_province_open", "tongs_province_goto") and args.get("province_id") is not None:
            tongs_name = await self._province_name(args["province_id"], answer)
        files = self._game_files()

        def province_name(pid: Any) -> str | None:
            return tongs_name or (files.province_name(pid) if files else None)

        return await asyncio.to_thread(
            act_summary, name, args, province_name, answer=answer, widget_text=self._ui_texts.get
        )

    async def _province_name(self, province_id: Any, answer: Mapping[str, Any] | None) -> str | None:
        """The name the game shows (Polish in a Polish campaign): from the answer, else tongs_province."""
        found = province_name_in(answer, province_id)
        if found:
            return found
        try:
            data, error = await self._tongs_json("tongs_province", {"province_id": int(province_id)})
        except (TypeError, ValueError):
            return None
        return province_name_in(data, province_id) if error is None else None

    def _remember_texts(self, widgets: Any) -> None:
        if not isinstance(widgets, list):
            return
        for widget in widgets:
            if isinstance(widget, Mapping) and isinstance(widget.get("path"), str):
                text = ui_reader.clean_text(widget.get("text"))
                if text:
                    self._ui_texts[widget["path"]] = text
        if len(self._ui_texts) > 4000:
            self._ui_texts = dict(list(self._ui_texts.items())[-2000:])

    async def _files_tool(self, spec: ToolSpec, args: dict[str, Any]) -> ToolOutcome:
        problem = _schema_problem(spec, args)
        if problem is not None:
            return error_outcome(problem)
        files = self._game_files()
        if files is None:
            return error_outcome("The EU4 install folder was not found, so game files cannot be read.")
        try:
            text = await asyncio.to_thread(files.run_tool, spec.name, args)
        except GameFileError as e:
            return error_outcome(str(e))
        return ToolOutcome(content=[text_block(truncate(text))])

    async def _screenshot(self) -> ToolOutcome:
        data, error = await self._tongs_json("tongs_screenshot", {})
        if error is not None or data is None:
            return error_outcome(f"Screenshot failed: {error}")
        path = data.get("path")
        if not isinstance(path, str) or not path:
            return error_outcome("Screenshot failed: the game did not say where the picture is.")
        try:
            jpeg = await asyncio.to_thread(png_to_jpeg, path)
        except Exception as e:
            return error_outcome(f"Screenshot failed: {e}")
        note = f"Screenshot of the game window, {jpeg.width}x{jpeg.height} px."
        if (jpeg.width, jpeg.height) != (jpeg.source_width, jpeg.source_height):
            scale = jpeg.source_width / jpeg.width
            note += (
                f" Scaled from {jpeg.source_width}x{jpeg.source_height}: multiply image x/y by "
                f"{scale:.3f} for click coordinates."
            )
        return ToolOutcome(content=[jpeg.image_block(), text_block(note)])

    # ---- interface reads (game_ui_read, game_ui_windows, game_tooltip)

    async def _ui_tree(
        self, selector: str | None, *, depth: int, hidden: bool = False
    ) -> tuple[dict[str, Any] | None, str | None]:
        args: dict[str, Any] = {"depth": depth, "limit": UI_TREE_LIMIT}
        if selector:
            args["selector"] = selector
        if hidden:
            args["all"] = True
        return await self._tongs_json("tongs_ui_tree", args)

    async def _ui_read(self, args: Mapping[str, Any]) -> ToolOutcome:
        selector = args.get("selector")
        hidden = bool(args.get("include_hidden", False))
        max_lines = int(args.get("max_lines", ui_reader.DEFAULT_MAX_LINES))
        roots: list[Any] = []
        truncated = False
        skipped = 0
        if selector:
            data, error = await self._ui_tree(selector, depth=UI_TREE_DEPTH, hidden=hidden)
            if error is not None or data is None:
                return error_outcome(f"Reading the interface failed: {error}")
            roots, truncated = _widgets(data), data.get("truncated") is True
            if not roots:
                return ToolOutcome(content=[text_block(
                    f"Nic nie pasuje do selektora {selector!r}: okno jest zamknięte albo ścieżka jest inna "
                    "(sprawdź game_ui_windows)."
                )])
        else:
            # One tree of everything would carry hundreds of map icons: read the windows one by one.
            data, error = await self._ui_tree(None, depth=0)
            if error is not None or data is None:
                return error_outcome(f"Reading the interface failed: {error}")
            top = _widgets(data)
            skipped = sum(
                1 for w in top if isinstance(w, Mapping) and ui_reader.is_map_icon(ui_reader.widget_name(w))
            )
            screen = await self._screen(top)
            shown = {w.name for w in screen.windows}
            for window in ui_reader.window_selectors(top):
                if window not in shown and not ui_reader.is_tooltip(window):
                    continue  # in the tree, but not drawn
                part, problem = await self._ui_tree(window, depth=UI_TREE_DEPTH, hidden=hidden)
                if problem is not None and registry_broken(problem):
                    return error_outcome(MSG_REGISTRY)
                if problem is not None or part is None:
                    log.info("Reading window %s failed: %s", window, problem)
                    continue
                roots += _widgets(part)
                truncated = truncated or part.get("truncated") is True
        read = ui_reader.flatten(
            roots,
            include_hidden=hidden,
            max_lines=max_lines,
            keep_map_icons=ui_reader.targets_map_icons(selector),
            truncated=truncated,
        )
        if not selector:
            read.map_icons += skipped
        self._ui_texts.update(read.texts())
        return ToolOutcome(content=[text_block(truncate(read.render()))])

    async def _ui_windows(self) -> ToolOutcome:
        data, error = await self._ui_tree(None, depth=0)
        if error is not None or data is None:
            return error_outcome(f"Reading the interface failed: {error}")
        roots = _widgets(data)
        read = ui_reader.top_windows(roots)  # the tooltip and map icons, before the probe moves the pointer
        screen = await self._screen(roots)
        read.windows = []
        for window in screen.windows:
            if window.name not in read.windows:
                read.windows.append(window.name)
        read.unsure = {w.name for w in screen.windows if not w.sure} - {w.name for w in screen.windows if w.sure}
        read.off_screen = screen.off_screen
        return ToolOutcome(content=[text_block(truncate(read.render()))])

    async def _screen(self, roots: list[Any]) -> ScreenRead:
        """The windows of a depth-0 tree actually on screen (``probe_windows``); the pointer is
        handed back when the probe moved it. Never raises for a game problem (raw never does)."""
        screen = await probe_windows(self._procedures.raw, roots)
        if screen.moved:
            await self._tongs_json("tongs_release", {})
        return screen

    async def _tooltip(self, args: Mapping[str, Any]) -> ToolOutcome:
        selector = args.get("selector")
        x, y = args.get("x"), args.get("y")
        if selector is not None and (x is not None or y is not None):
            return error_outcome(f"{TOOLTIP_TOOL}: give selector or x and y, not both.")
        if selector is not None:
            # all=true: the game draws many widgets that say visible false (alerts, rival slots)
            data, error = await self._tongs_json("tongs_ui_find", {"selector": selector, "all": True, "limit": 3})
            if error is not None or data is None:
                return error_outcome(f"{TOOLTIP_TOOL}: {error}")
            matches = [m for m in data.get("matches") or [] if isinstance(m, Mapping)]
            shown = [m for m in matches if m.get("visible") is not False]
            if len(matches) > 1 and len(shown) == 1:
                matches = shown  # one drawn widget and hidden copies of it
            if len(matches) != 1:
                what = "no widget matches" if not matches else "more than one widget matches"
                return error_outcome(f"{TOOLTIP_TOOL}: {what} {selector!r}; give one widget's full path.")
            point = ui_reader.click_point(matches[0])
            if point is None:
                return error_outcome(f"{TOOLTIP_TOOL}: the game gave no point for {selector!r}.")
            x, y = point
        elif x is None or y is None:
            return error_outcome(f"{TOOLTIP_TOOL}: give selector, or both x and y.")
        x, y = int(x), int(y)
        text = ""
        try:
            # The pointer rule (measured): a tiny wiggle makes the game show the tooltip again, and a
            # read counts only while Tongs holds the pointer over a widget (or the map).
            for _ in range(TOOLTIP_TRIES):
                # one hover with the real mouse blocked (~1.5 s, input_guard): measured 2026-12-10, an
                # unguarded hover failed while the player moved the mouse in another window
                with self._procedures.guard.hold():
                    for point in ((x + 1, y), (x, y)):
                        _, error = await self._tongs_json("tongs_move", {"x": point[0], "y": point[1]})
                        if error is not None:
                            return error_outcome(f"{TOOLTIP_TOOL}: moving the pointer failed: {error}")
                    await self._sleep(TOOLTIP_DELAY_S)
                    cursor, error = await self._tongs_json("tongs_cursor", {})
                    if error is not None or cursor is None or cursor.get("pointer") != "tongs":
                        continue  # the real mouse has the pointer: what shows is not our tooltip
                    if not cursor.get("widget") and cursor.get("over_map") is not True:
                        continue
                    data, error = await self._tongs_json("tongs_ui_find", {"selector": "ToolTip"})
                if error is None and data is not None:
                    text = ui_reader.tooltip_text([m for m in data.get("matches") or [] if isinstance(m, Mapping)])
                if text:
                    break
        finally:
            await self._tongs_json("tongs_release", {})  # hand the pointer back; its tooltip must not linger
        return ToolOutcome(content=[text_block(truncate(text or ui_reader.NO_TOOLTIP))])

    # ---- status

    async def status(self) -> GameStatus:
        try:
            return await self._status()
        except Exception:
            log.exception("Game status failed")
            return GameStatus("no_game", MSG_NO_ANSWER)

    async def _status(self) -> GameStatus:
        data, error = await self._tongs_json("tongs_state", {})
        if error is not None:
            if "suspend" in error.lower():
                return GameStatus("suspended", MSG_SUSPENDED)
            if data is None and ("not there" in error or "Windows only" in error or self._server is None):
                return GameStatus("no_game", MSG_NO_GAME)
            return GameStatus("no_game", MSG_NO_ANSWER)
        assert data is not None
        in_game = data.get("in_game") is True
        date = data.get("date") if in_game and isinstance(data.get("date"), str) else None
        paused = data.get("paused") if in_game and isinstance(data.get("paused"), bool) else None
        tag = name = None
        run = None
        if in_game and data.get("session") is not None and data.get("process_start_ms") is not None:
            run = f"{data['process_start_ms']}-{data['session']}"
        self._procedures.new_run(run)
        if in_game:
            tag, name = await self._player_for(run, date)
        input_on = True
        if self.game_dir is not None:
            settings = await asyncio.to_thread(read_tongs_settings, self.game_dir)
            input_on = settings.get("input") is True
        if not input_on:
            return GameStatus("no_input", MSG_NO_INPUT, date, tag, name, paused, run)
        if not in_game:
            return GameStatus("menu", MSG_MENU)
        return GameStatus("ok", MSG_OK, date, tag, name, paused, run)

    async def state(self, whole: bool) -> ToolOutcome:
        try:
            return await self._procedures.state(whole)
        except Exception as e:
            log.exception("Reading the state failed")
            return error_outcome(f"The state could not be read ({type(e).__name__}).")

    async def glance(self, truces: Sequence[str] = ()) -> ToolOutcome:
        try:
            return await self._procedures.glance(truces)
        except Exception as e:
            log.info("The glance at the top bar failed: %s", e)
            return error_outcome(f"The top bar could not be read ({type(e).__name__}).")

    async def _player_for(self, run: str | None, date: str | None) -> tuple[str | None, str | None]:
        """The player's country, asked once a day of one run: two campaigns can stand on the same date."""
        if date is not None and self._player is not None and self._player[:2] == (run, date):
            return self._player[2:]
        data, error = await self._tongs_json("tongs_player", {})
        tag = data.get("tag") if data and error is None and isinstance(data.get("tag"), str) else None
        name = None
        files = self._game_files()
        if tag and files is not None:
            name = await asyncio.to_thread(files.country_name, tag)
        if date is not None and error is None:
            self._player = (run, date, tag, name)
        return tag, name

    # ---- pause, release, events

    async def pause_for_agent(self) -> bool:
        status = await self.status()
        if status.code != "ok" or status.paused is not False:
            return False
        outcome = await self._call_tongs("tongs_pause", {})
        if outcome.is_error:
            log.info("Pause refused: %s", outcome.content)
            return False
        self._paused_by_luna = True
        return True

    async def resume_after_agent(self) -> None:
        if not self._paused_by_luna:
            return
        self._paused_by_luna = False
        outcome = await self._call_tongs("tongs_resume", {})
        if outcome.is_error:
            log.info("Resume refused: %s", outcome.content)

    async def stop_input(self) -> None:
        server = self._get_server()
        if server is None:
            return
        for name in ("tongs_cancel", "tongs_release"):
            try:
                await server.call_tool(name, {})
            except Exception as e:
                log.debug("%s failed: %s", name, e)

    async def _events(self) -> ToolOutcome:
        """Open events with their options and, from the game files, what each option really does."""
        data, error = await self._tongs_json("tongs_event_list", {})
        if error is not None:
            return error_outcome(error)
        events = _event_rows(data)
        if not events:
            return ToolOutcome([{"type": "text", "text": "No event is open."}])
        parts = []
        for position, event in enumerate(events, start=1):
            event_id = str(event.get("id") or "")
            about = f", about: event:{event_id}" if event_id else ""
            lines = [f"Event {event.get('number', position)}: {event.get('title') or '?'} (id: {event_id or '?'}{about})"]
            if event.get("description"):
                lines.append(truncate(str(event["description"]), EVENT_DESCRIPTION_CHARS))
            lines.append("Options:")
            for at, option in enumerate((o for o in event.get("options") or [] if isinstance(o, dict)), start=1):
                key = f" [{option['option_key']}]" if option.get("option_key") else ""
                blocked = " (disabled)" if option.get("enabled") is False else ""
                lines.append(f"  {option.get('number', at)}. {option.get('text') or '?'}{key}{blocked}")
            keys = [str(o.get("option_key") or "") for o in event.get("options") or [] if isinstance(o, dict)]
            definition = await self.event_definition(event_id, keys if all(keys) else ()) if event_id else None
            lines.append("Definition from the game files:\n" + definition if definition
                         else "Definition from the game files: not found; hover the options with game_tooltip.")
            parts.append("\n".join(lines))
        return ToolOutcome([{"type": "text", "text": truncate("\n\n".join(parts))}])

    async def open_events(self) -> list[dict[str, Any]]:
        data, error = await self._tongs_json("tongs_event_list", {})
        return [] if error is not None else _event_rows(data)

    async def warm_up(self) -> None:
        """Slow first steps done before the player asks: the Tongs server and the index of events."""
        await self.tool_specs()
        files = self._game_files()
        if files is not None:
            await asyncio.to_thread(files.warm_up)

    async def event_definition(self, event_id: str, shown: Sequence[str] = ()) -> str | None:
        files = self._game_files()
        if files is None:
            return None
        try:
            return await asyncio.to_thread(files.event_definition, event_id, shown)
        except Exception:
            log.exception("Event definition %s failed", event_id)
            return None


def _outcome_registry_broken(outcome: ToolOutcome) -> bool:
    return any(isinstance(block, Mapping) and block.get("type") == "text" and registry_broken(str(block.get("text") or ""))
               for block in outcome.content)


def _refused(message_pl: str) -> ToolOutcome:
    """``perform`` did not start: the same line for the model and the player."""
    return ToolOutcome([text_block(message_pl)], is_error=True, summary=message_pl)


def _schema_problem(spec: ToolSpec, args: Mapping[str, Any]) -> str | None:
    problem = next(iter(jsonschema.Draft202012Validator(spec.input_schema).iter_errors(dict(args))), None)
    return f"{spec.name}: {problem.message}" if problem is not None else None


def _widgets(data: Mapping[str, Any]) -> list[Any]:
    """The widget list of a ui tree / ui find answer."""
    for key in ("widgets", "matches"):
        value = data.get(key)
        if isinstance(value, list):
            return value
    return []


def _kind(command_type: str | None, annotations: Any) -> ToolKind:
    if command_type is not None:
        return "read" if command_type == "read" else "act"
    read_only = _field(annotations, "read_only_hint", "readOnlyHint") if annotations is not None else None
    return "read" if read_only is True else "act"
