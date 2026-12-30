"""Deterministic player procedures: whole actions in the game through Tongs, no model calls.

Each procedure (hire an advisor, send a diplomat, march an army, close windows) is one tool for
the model. It talks to Tongs only through ``raw(name, args) -> dict`` (the plugin's JSON answer;
``{"ok": false, "error": ...}`` for transport problems), checks every click, re-reads the game
after it and returns a ``ToolOutcome``: ``content`` says in Polish what happened and what was read
back, ``summary`` is the player's journal line. Nothing here raises to the caller except
``asyncio.CancelledError`` (the player's Stop).

Wiring in the bridge is one line: ``GameProcedures(raw_from_bridge(self))``.

Facts the selectors rely on were measured on EU4 1.37.5 (English UI, ui_scale 1.5). Limits that
cannot be fixed here: Tongs has no read of an army's destination, so a march order is reported as
issued, not as accepted; only visible list entries are read (a scrolled-away candidate or action
is not found).

The pointer (measured 2026-12-10): tongs_move / tongs_click_point drive the game's own pointer, but
the moment the real mouse moves the game takes it back (tongs_cursor says pointer "mouse"), and a
real mouse outside the window edge-scrolls the camera. So every camera jump is wrapped in a pointer
claim before and after it (``_show``), every cursor read must say pointer "tongs" (``_Run.point_at``
re-moves up to 3 times), a target that drifted away is shown once more, and move, cursor and click
follow each other with no sleep in between. Each click sequence (point, check, click) runs inside
``_Run.hold()``: the player's real mouse is blocked for it (``input_guard``, at most 5 s). News
popups (DefaultPopup[n]) that cover the map are closed with their OK button (never "Go to", which
moves the camera) and their texts reported.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeVar

import jsonschema

from eu4_supporter.contracts import Changed, PlannedCall, ToolOutcome, ToolSpec
from eu4_supporter.game import input_guard, ui_reader
from eu4_supporter.game.alert_names import AlertNames
from eu4_supporter.game.setup_specs import KEEP_OPEN_SCHEMA, SETUP_NAMES, SETUP_SPECS

if TYPE_CHECKING:
    from eu4_supporter.game.country_setup import CountrySetup, CrownAction, Estate, Privilege, RivalCandidate, Slider
    from eu4_supporter.game.state_edicts import Choice, StateRow

log = logging.getLogger(__name__)

Raw = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]
Sleep = Callable[[float], Awaitable[Any]]
CountryNamer = Callable[[str], "str | None"]
T = TypeVar("T")

# --------------------------------------------------------------------------- timing and limits

WAIT_SHORT = 0.15     # after a click that changes something inside an open window
WAIT_OPEN = 0.3       # after a click that opens or closes a window
WAIT_TOOLTIP = 0.6    # after pointing at a widget, before reading the tooltip (measured live)
WAIT_DIALOG = 0.5     # after a dialog shows, before its first click (an earlier one is refused, measured)
CONFIRM_TRIES = 3     # clicks on a dialog's AgreeButton until the dialog goes
POINT_CLICK_TRIES = 4  # the click-by-point fallback when tongs_ui_click says covered / not_visible
POLL_TRIES = 4        # re-reads while waiting for a window to show or go
HOVER_TRIES = 3       # tooltip reads: wiggle, wait, check the pointer, read
POINTER_TRIES = 3     # re-moves while tongs_cursor says the real mouse has the pointer
CLEANUP_RESERVE = 40  # steps over the cap for closing what the procedure opened: two windows() reads
                      # (1 + 2 per non-HUD window each) and a probe + click per window to close
KEPT_TTL = 180.0      # s: a country view a procedure left open (keep_open) is trusted this long without a probe
ABANDON_S = 8.0       # s: at most this long to cancel our dialog (and close our windows) after the player's Stop
PRICE_SLACK = 0.5     # a price may rise by this much between the player's consent and the click
PAY_SLACK = 0.05      # what is paid every month: only the rounding
SUMMARY_CHARS = 300   # the player's line after ``perform``; a reason from the game can be long
# A diplomatic request icon (measured 2026-12-10 at 1920×1080: 96×96 px at (480, 117), a row under the topbar)
# is no window over ours: the fast mode allows it while it stays in that top band.
DIPLO_ICON = "diplomessageicon_entry_window"
DIPLO_ICON_BOTTOM = 300  # px: lowest bottom edge of such an icon the fast mode accepts

CAP_ADVISOR = 80
CAP_ADVISORS_FILL = 120
CAP_DIPLOMACY = 90
CAP_ARMY = 200        # selection (map icons) + up to 2 passes over 25 points + popups + re-moves
CAP_CLOSE = 70
CAP_ALERTS = 220      # up to MAX_HOVERED_ALERTS hovers of up to 12 steps each
CAP_ALERT_ACT = 70
MAX_MAP_ICONS = 10
MAX_ORDERS = 20
MAX_POPUPS = 6
MAX_HOVERED_ALERTS = 15
SHIELD_TRIES = 2         # the shield may only toggle a remembered country view off; a second click opens
ALERT_TOOLTIP_TRIES = 2  # a map tooltip instead of the alert's: one more hover

# --------------------------------------------------------------------------- widgets

TOPBAR_GOLD = "topbar/text_gold"
TOPBAR_DIPLOMATS = "topbar/text_diplomats"
PLAYER_SHIELD = "topbar/player_shield"
COUNTRYVIEW = "countryview"
TAB_COURT = "countryview/countryview_tabs/tab_court"
COURT = "countrycourtview"
COURT_CLOSE = "countrycourtview/close_button"
SLOT_ITEM = "countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[{n}]"
COURT_SELECT_LIST = "countrycourtview/court_select/court_select_slider"
COURT_BACK = "countrycourtview/court_select/back_button"
CONFIRM = "DefaultConfirm"
PROVINCEVIEW = "provinceview"
DIPLO_BUTTON = "provinceview//button_diploaction"
DIPLOMACY = "countrydiplomacyview"
DIPLO_LIST = "countrydiplomacyview/diploaction_list"
DIPLO_CLOSE = "countrydiplomacyview/close_button"
DIPLO_DIALOG = "DefaultDiplomacyDialog"
LEADER_DIALOG = "ConfirmAndNameLeaderDialog"  # general recruitment, Title "Confirm new leader" (measured)
TOOLTIP = "ToolTip"
SINGLE_UNIT = "single_unitpanel"
MULTI_UNIT = "multi_unitpanel"
UNIT_DESELECT = "multi_unitpanel/deselect_all"
OUTLINER_NAMES = "outliner//outliner_unit_entry*/entry_text"
UNIT_ICONS = "//unit_mapicon*"
GAME_MENU = "menu"
POPUP_PREFIX = "defaultpopup"          # news popups DefaultPopup[1], DefaultPopup[2], ...
POPUP_OK_BUTTONS = ("AgreeButton", "CenterOK")  # never DeclineButton: there it is "Go to" (moves the camera)
POPUP_TEXTS = ("header", "line1", "line2", "line3", "line4")
ALERTS = "alerts_parent"
ALERT_WINDOW = "alerts_parent/alerticon_window[{i}]"

# Keyboard (measured 2026-12-10, EU4 1.37.5, game in the background too): tongs_key takes ~0.12 s,
# tongs_ui_click ~1 s. F1 is the shield's shortcut (topbar.gui) and toggles the country view like the
# shield; the tab shortcuts (countryview.gui) switch an open country view and do nothing without one.
# Return agrees in DefaultConfirm too, but it goes to whatever window is on top: never used, a dialog is
# agreed to only with its own button. Military's "." has no Tongs key.
COUNTRY_KEY = "f1"
# 1, 3, 4 and k are measured; the rest are the shortcuts countryview.gui gives (1.37.5). A key that does
# not take is noticed and the tab button is clicked instead (_switch_tab). Religion ",", military "." and
# subjects "'" have no Tongs key.
TAB_KEYS = {"court": "1", "government": "2", "diplomacy": "3", "economy": "4", "trade": "5", "technology": "6",
            "ideas": "7", "missions": "8", "decisions": "9", "stability": "0", "estates": "k"}
TAB = "countryview/countryview_tabs/tab_{}"
VIEWS = {
    "court": "countrycourtview", "diplomacy": "countrydiplomacyview", "economy": "countryeconomyview",
    "estates": "countryestatesview", "military": "countrymilitaryview", "government": "countrygovernmentview",
    "trade": "countrytradeview", "technology": "countrytechnologyview", "ideas": "countryideasview",
    "missions": "countrymissionsview", "decisions": "countrydecisionsview", "stability": "countrystabilityview",
    "religion": "countryreligionview", "subjects": "countrysubjectsview",
}
TAB_BUTTONS = {"government": "gov"}  # tab_gov; every other button is tab_<name>
TABS_PL = {"court": "Dwór", "diplomacy": "Dyplomacja", "economy": "Gospodarka", "estates": "Stany", "military": "Wojsko",
           "government": "Ustrój", "trade": "Handel", "technology": "Technologia", "ideas": "Idee",
           "missions": "Misje", "decisions": "Decyzje", "stability": "Stabilność", "religion": "Religia",
           "subjects": "Poddani"}
COUNTRY_VIEWS = frozenset((COUNTRYVIEW, *VIEWS.values()))
ADVISOR_NAMES = "countrycourtview/abilities_listbox/*/advisor_name"
COURT_SELECT = "countrycourtview/court_select"

MACRO = "macro_build_interface"          # the macro builder ("b"); closed, it waits at x = -400
EDICTS_WINDOW = "edicts_window"          # a state's edict list; where the game hangs it is not measured

COURT_WINDOWS = (CONFIRM, COURT, COUNTRYVIEW)
DIPLO_WINDOWS = ("DefaultDiplomacyDialog", "countrydiplomacyview", COUNTRYVIEW, PROVINCEVIEW)
NO_ADVISOR = {"", "no advisor", "brak doradcy"}
DIALOGS = (CONFIRM, DIPLO_DIALOG, LEADER_DIALOG)
# windows over the country views with their own close button (measured 2026-12-10); closed before
# the views, which they cover (the estates view's close button lies under the privileges window)
OVERLAYS = ("estate_privileges_window", "parliament_window", EDICTS_WINDOW)
CLEANUP_UNKNOWN = "nie wiem, które (zamykanie przerwane)"
NOISE_WINDOW = re.compile(r"^(fort|unit)_mapicon", re.I)

SLOTS: dict[str, tuple[int, str, str]] = {
    "adm": (1, "administracyjny", "administracyjnego"),
    "dip": (2, "dyplomatyczny", "dyplomatycznego"),
    "mil": (3, "wojskowy", "wojskowego"),
}

# Polish phrases for the journal; {c} is the country.
ACTIONS_PL: dict[str, str] = {
    "improve relation": "poprawa relacji z: {c}",
    "send an insult": "obraza dla: {c}",
    "form alliance": "propozycja sojuszu dla: {c}",
    "royal marriage": "propozycja małżeństwa królewskiego dla: {c}",
    "warn": "ostrzeżenie dla: {c}",
    "guarantee independence": "gwarancja niepodległości dla: {c}",
    "establish embassy": "ambasada u: {c}",
    "fabricate claim": "fabrykacja roszczenia wobec: {c}",
    "offer military access": "propozycja dostępu wojskowego dla: {c}",
    "ask for military access": "prośba o dostęp wojskowy od: {c}",
    "declare war": "wypowiedzenie wojny: {c}",
}

COUNTRIES_PL: dict[str, str] = {
    "POL": "Polska", "LIT": "Litwa", "MAZ": "Mazowsze", "TEU": "Zakon Krzyżacki", "LIV": "Zakon Inflancki",
    "BOH": "Czechy", "HUN": "Węgry", "HAB": "Austria", "BRA": "Brandenburgia", "SAX": "Saksonia",
    "POM": "Pomorze", "PRU": "Prusy", "MOL": "Mołdawia", "WAL": "Wołoszczyzna", "CRI": "Krym",
    "TUR": "Imperium Osmańskie", "MOS": "Moskwa", "RUS": "Rosja", "NOV": "Nowogród", "PSK": "Psków", "TVE": "Twer",
    "RYA": "Riazań", "YAR": "Jarosław", "KAZ": "Kazań", "GOL": "Złota Orda", "SWE": "Szwecja",
    "DAN": "Dania", "NOR": "Norwegia", "LUB": "Lubeka", "HAN": "Hanower", "BAV": "Bawaria",
    "FRA": "Francja", "ENG": "Anglia", "GBR": "Wielka Brytania", "SCO": "Szkocja", "CAS": "Kastylia",
    "ARA": "Aragonia", "SPA": "Hiszpania", "POR": "Portugalia", "VEN": "Wenecja", "PAP": "Państwo Kościelne",
    "HOL": "Holandia", "NED": "Niderlandy", "BUR": "Burgundia", "BYZ": "Bizancjum", "SER": "Serbia",
    "BOS": "Bośnia", "ALB": "Albania", "GER": "Niemcy", "ITA": "Włochy", "SIL": "Śląsk", "OPL": "Opole",
}

# Alerts: frame of GFX_alerticons (or another sprite) -> the title its tooltip showed (measured
# live 2026-12-10, English UI). Used when hovering an alert does not give its tooltip.
ALERT_FRAMES: dict[int, str] = {
    5: "You have a free Advisor Slot",
    9: "Truce will expire",
    16: "Disputed Succession",
    43: "Too few rivals",
    50: "No Debate in Parliament.",
    51: "Too few Seats in Parliament.",
    11: "You can build province improvements",  # measured live 2026-12-10 (e2e)
    14: "National Decisions Available",         # from the tester's recordings, 2026-12-29
    37: "Too many diplomatic relations",
    64: "Low Crownland",
    65: "Your Corruption is growing",
    110: "You can Seize land",
    111: "You can summon a Diet",
    112: "You can Sell Titles",
}
ALERT_SPRITES: dict[str, str] = {"gfx_icon_religion": "You can convert provinces to Catholic!"}
ALERT_ICONS = "gfx_alerticons"
ALERT_TITLES_PL: dict[str, str] = {
    "you have a free advisor slot": "Masz wolne miejsce na doradcę",
    "truce will expire": "Kończy się rozejm",
    "disputed succession": "Sporne następstwo tronu",
    "you can convert provinces to catholic": "Możesz nawracać prowincje na katolicyzm",
    "too few rivals": "Za mało rywali",
    "no debate in parliament": "Brak debaty w parlamencie",
    "too few seats in parliament": "Za mało miejsc w parlamencie",
    "your corruption is growing": "Rośnie korupcja",
    "you can seize land": "Możesz zająć ziemię stanów",
    "you can summon a diet": "Możesz zwołać sejmik stanów",
    "you can sell titles": "Możesz sprzedawać tytuły",
    "low crownland": "Mało ziem korony",
    "you can build province improvements": "Możesz budować ulepszenia w prowincjach",
    "national decisions available": "Dostępne decyzje narodowe",
    "too many diplomatic relations": "Za dużo relacji dyplomatycznych",
}
PRIORITY_PL = {"low": "niska", "medium": "średnia", "high": "wysoka", "?": "nieznana"}
ALERT_DISMISS_HINT = "right-click to dismiss"
MAP_TOOLTIP = re.compile(r"\(@[A-Z][A-Z0-9]{2}\)|^Terrain:", re.MULTILINE)
"""A province tooltip from the map ("Tarnów (Poland) - (@POL)", "Terrain: Grasslands"): measured live
2026-12-10 (e2e) as the "tooltip" of an alert, when the map's tooltip was still up at the read."""


# --------------------------------------------------------------------------- tool specs

def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


SLOT_SCHEMA = {
    "type": "string", "enum": ["adm", "dip", "mil"],
    "description": "Advisor slot: adm (administrative), dip (diplomatic), mil (military).",
}
ORDER_SCHEMA = _obj({
    "army": {"type": "string", "minLength": 1,
             "description": "Army id from tongs_units, or (part of) its name, e.g. \"Armia z Kraków\"."},
    "province_id": {"type": "integer", "minimum": 1, "description": "Target province id."},
}, ["army", "province_id"])

PROCEDURE_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="game_advisors_fill",
        kind="act",
        description=(
            "Fills the empty advisor slots in one go (prefer it to game_advisor_candidates + game_advisor_hire): "
            "opens the court once and for each empty slot (ADM, DIP, MIL in this order, or only `slots`) hires "
            "by a fixed rule the candidate with the highest skill whose hiring price fits in the treasury (and is "
            "at most max_skill), the cheaper one (hiring price, then monthly cost) at equal skill. Occupied slots "
            "are never replaced. Confirms each hire and checks the slot afterwards; answers who was hired (skill, "
            "effect, price, monthly cost), the gold before and after, and why a slot stayed empty."
        ),
        input_schema=_obj({
            "slots": {"type": "array", "minItems": 1, "maxItems": 3, "uniqueItems": True, "items": SLOT_SCHEMA,
                      "description": "Only these slots (default: every empty slot)."},
            "max_skill": {"type": "integer", "minimum": 1, "maximum": 5,
                          "description": "Highest skill to hire (higher skill costs more each month)."},
            "keep_open": KEEP_OPEN_SCHEMA,
        }, []),
    ),
    ToolSpec(
        name="game_advisor_candidates",
        kind="read",
        description=(
            "The advisor candidates for one slot: number, name, skill, effect, hiring price, monthly cost and "
            "whether we can afford it, plus the advisor now in the slot and the gold. Use it when the player asks "
            "whom to hire or you are about to propose an advisor. Do not use it only because a slot is free. Opens "
            "the court and closes it again; hires nobody."
        ),
        input_schema=_obj({"slot": SLOT_SCHEMA, "keep_open": KEEP_OPEN_SCHEMA}, ["slot"]),
    ),
    ToolSpec(
        name="game_advisor_hire",
        kind="act",
        description=(
            "Hires an advisor into a slot, by the name from game_advisor_candidates. In an occupied slot he replaces "
            "the current advisor."
        ),
        input_schema=_obj({
            "slot": SLOT_SCHEMA,
            "candidate": {"type": "integer", "minimum": 1,
                          "description": "Candidate number (1-based) from game_advisor_candidates."},
            "name": {"type": "string", "minLength": 1, "description": "Candidate name, e.g. \"Jan Judycki\"."},
            "keep_open": KEEP_OPEN_SCHEMA,
        }, ["slot"]),
    ),
    ToolSpec(
        name="game_diplomatic_action",
        kind="act",
        description=(
            "Runs one diplomatic action toward another country: opens its diplomacy view, finds the action "
            "(also inside the collapsed categories), reads the confirmation dialog and confirms it (confirm=false "
            "only reads the dialog and cancels), reads the diplomats before and after and closes the view. "
            "Refuses with the game's reason when the action is unavailable. `action` is the English text shown "
            "in the game, e.g. \"Improve Relation\", \"Send an Insult\", \"Royal Marriage\", \"Form Alliance\", \"Warn\"."
        ),
        input_schema=_obj({
            "tag": {"type": "string", "pattern": "^[A-Za-z0-9]{3}$", "description": "Country tag, e.g. LIT."},
            "action": {"type": "string", "minLength": 2, "description": "Action text as in the game (English UI)."},
            "confirm": {"type": "boolean", "default": True,
                        "description": "true: send it; false: only read the dialog and cancel."},
        }, ["tag", "action"]),
    ),
    ToolSpec(
        name="game_army_move",
        kind="act",
        description=(
            "Orders one army to march to a province: selects it (outliner, else its map icon), centres the "
            "camera on the target, checks that the pointer is over that province and right-clicks there. News "
            "popups covering the map are closed with OK and their texts reported (tell the player the news). "
            "The game does not report an army's destination, so the answer says the order was issued, not accepted."
        ),
        input_schema=ORDER_SCHEMA,
    ),
    ToolSpec(
        name="game_armies_move",
        kind="act",
        description=(
            "Several march orders in one go (at most 20), each done as game_army_move; answers with the result "
            "of every order."
        ),
        input_schema=_obj({
            "orders": {"type": "array", "minItems": 1, "maxItems": MAX_ORDERS, "items": ORDER_SCHEMA},
        }, ["orders"]),
    ),
    ToolSpec(
        name="game_open_view",
        kind="read",  # opens a tab to read it; changes nothing in the country
        description=(
            "Opens one tab of the player's country view and leaves it open, so that you can read it with "
            "game_ui_read (the answer names the window) and game_tooltip. Use it for a tab no report covers (ideas, "
            "missions, government, decisions, trade, religion) or when the player is to click there next. Do not use "
            "it for gold, points, balance, estates, advisors or rivals: they are in the game state or in a report. "
            "It changes nothing in the country. The diplomacy tab shows the country looked at last: check the flag "
            "of countrydiplomacyview/countryshield. Lists show only the rows on screen (tongs_scroll brings the next "
            "ones)."
        ),
        input_schema=_obj({
            "view": {"type": "string", "enum": list(VIEWS), "description": "The tab to open."},
        }, ["view"]),
    ),
    ToolSpec(
        name="game_close_windows",
        kind="read",  # only the interface: dialogs are cancelled, never agreed to; nothing for the journal
        description=(
            "Closes the country, province and unit views, cancels confirmation dialogs (never accepts one) and "
            "closes news popups with OK, giving their texts. Use it at the end, for windows you opened only to read. "
            "Do not use it when the player had something of his own open or is about to click in the window: it "
            "closes everything."
        ),
        input_schema=_obj({}, []),
    ),
    ToolSpec(
        name="game_alerts",
        kind="read",
        description=(
            "The game's reminders (icons right of the coat of arms) with their full tooltip texts and numbers: which "
            "truce ends, which country is unhappy, how many seats are missing. Use it when the answer needs such a "
            "detail, or for a number to pass to game_alert_open. Do not use it to learn which reminders are up: "
            "their names stand under the game state. It hovers every icon, which takes the player's mouse for a few "
            "seconds."
        ),
        input_schema=_obj({}, []),
    ),
    ToolSpec(
        name="game_alert_open",
        kind="act",
        description=(
            "Left-clicks one reminder, which opens the window where its matter is handled, and tells which windows "
            "opened; read them with game_ui_read. Use it when there is no other way into that window. Do not use it "
            "for a window that game_open_view or a report opens. The numbers come from game_alerts and change when "
            "reminders come or go."
        ),
        input_schema=_obj({
            "index": {"type": "integer", "minimum": 1, "description": "Alert number from game_alerts."},
        }, ["index"]),
    ),
    ToolSpec(
        name="game_alert_dismiss",
        kind="act",
        description=(
            "Dismisses one alert with a right click (the game's own \"Right-click to dismiss\"; it can come back "
            "while its cause lasts) and checks that the number of alerts dropped. Only when the player wants it gone."
        ),
        input_schema=_obj({
            "index": {"type": "integer", "minimum": 1, "description": "Alert number from game_alerts."},
        }, ["index"]),
    ),
)
PROCEDURE_SPECS = PROCEDURE_SPECS + SETUP_SPECS  # country set-up ("Ustaw kraj"), see country_setup
PROCEDURE_NAMES = frozenset(spec.name for spec in PROCEDURE_SPECS)

# Measured 2026-12-10: Tongs may start answering every ui tree / find with this error and keeps
# doing so until the game restarts. Nothing in the interface can be read then: stop at once.
REGISTRY_ERROR = "widget registry is unreadable"
MSG_REGISTRY = ("Gra przestała udostępniać Supporterowi odczyt okien. Zapisz grę i uruchom ją "
                "ponownie — do tego czasu nie widzę interfejsu.")


def registry_broken(value: Any) -> bool:
    """Whether a Tongs answer (dict) or an error text carries the "widget registry is unreadable" error."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            text = str(value)
    return REGISTRY_ERROR in text.casefold()


# --------------------------------------------------------------------------- the bridge adapter

def raw_from_bridge(source: Any) -> Raw:
    """``raw`` over any object with ``async _tongs_json(name, args) -> (data | None, error | None)``
    (``TongsGameBridge``). Errors become ``{"ok": false, "error": ...}``; nothing raises."""

    async def raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            data, error = await source._tongs_json(name, dict(args))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            return {"ok": False, "error": "transport", "detail": f"{type(e).__name__}: {e}"}
        if error is None and isinstance(data, Mapping):
            return dict(data)
        answer = dict(data) if isinstance(data, Mapping) else {}
        answer["ok"] = False
        if not answer.get("error"):
            answer["error"] = error or "unexpected answer"
        elif error and error != answer["error"]:
            answer.setdefault("detail", error)
        return answer

    return raw


# --------------------------------------------------------------------------- windows on screen

@dataclass
class ScreenWindow:
    label: str          # the window's path ("DefaultPopup[2]"), else its name
    name: str           # its name ("DefaultPopup")
    sure: bool = True   # False: kept although the probe could not tell (the real mouse had the pointer)


@dataclass
class ScreenRead:
    windows: list[ScreenWindow]
    off_screen: int     # in the tree, but not drawn (list-item templates, probed empty)
    moved: bool         # the game's pointer was moved (callers hand it back with tongs_release)


def _outside(node: Mapping[str, Any]) -> bool:
    """The widget's rect lies wholly left of or above the game window."""
    rect = node.get("rect")
    if not isinstance(rect, Mapping):
        return False
    sides = [(rect.get(at), rect.get(size)) for at, size in (("x", "w"), ("y", "h"))]
    return any(isinstance(at, (int, float)) and isinstance(size, (int, float)) and size > 0 and at + size <= 0
               for at, size in sides)


async def probe_windows(call: Raw, roots: Iterable[Any], trusted: Iterable[str] = ()) -> ScreenRead:
    """The top-level windows of a ``tongs_ui_tree`` depth-0 answer that are actually on screen.

    Hidden, stale, map icon and ToolTip nodes are left out; list-item templates are not windows;
    a window outside ``ui_reader.ALWAYS_SHOWN`` is probed: ``tongs_move`` to its centre, then
    ``tongs_cursor`` with no sleep in between. No widget there while Tongs holds the pointer means
    the game does not draw it. When the real mouse has the pointer the window is kept, marked unsure.
    A refused move (input off) ends probing; the rest are kept as the tree says. ``trusted``: lower-case
    base names known to be drawn (opened by the previous step and kept open), not probed."""
    trust = {t.lower() for t in trusted}
    found: list[ScreenWindow] = []
    seen: set[str] = set()
    off_screen = 0
    moved = False
    probing = True
    for root in roots:
        if not isinstance(root, Mapping) or root.get("visible") is False or root.get("stale") is True:
            continue
        name = ui_reader.widget_name(root)
        label = ui_reader.widget_path(root)
        if not name or ui_reader.is_map_icon(name) or ui_reader.is_tooltip(name):
            continue
        if ui_reader.is_orphan(label) or ui_reader.is_orphan(name):
            off_screen += 1
            continue
        if label in seen:
            continue
        seen.add(label)
        if _outside(root):
            off_screen += 1  # a panel parked beside the screen until it slides in (the macro builder, x = -400)
            continue
        needs = ui_reader.needs_probe(name) and ui_reader.base_name(name).lower() not in trust
        point = ui_reader.probe_point(root) if probing and needs else None
        if point is None:
            found.append(ScreenWindow(label, name))
            continue
        answer = await call("tongs_move", {"x": point[0], "y": point[1]})
        if not isinstance(answer, Mapping) or answer.get("ok") is not True:
            probing = False
            found.append(ScreenWindow(label, name))
            continue
        moved = True
        verdict = ui_reader.probe_verdict(await call("tongs_cursor", {}))
        if verdict is False:
            off_screen += 1
            continue
        found.append(ScreenWindow(label, name, sure=verdict is True))
    return ScreenRead(found, off_screen, moved)


# --------------------------------------------------------------------------- small helpers

_NUMBER = re.compile(r"[-+−]?\d[\d,]*(?:\.\d+)?")


def parse_number(text: Any) -> float | None:
    """First number in a game text: "58" 58, "8,632" 8632, "15.2¤" 15.2, "+1" 1, "1.2k" 1200."""
    if text is None:
        return None
    s = str(text).replace("−", "-")
    m = _NUMBER.search(s)
    if m is None:
        return None
    try:
        value = float(m.group(0).replace(",", ""))
    except ValueError:
        return None
    suffix = s[m.end():m.end() + 1].lower()
    return value * 1000 if suffix == "k" else value * 1_000_000 if suffix == "m" else value


def parse_ratio(text: Any) -> tuple[int, int] | None:
    """ "2/3" -> (2, 3) (free diplomats / all)."""
    m = re.search(r"(\d+)\s*/\s*(\d+)", str(text or ""))
    return (int(m.group(1)), int(m.group(2))) if m else None


def fmt(value: float | None) -> str:
    if value is None:
        return "?"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def counted(value: float, one: str, few: str, many: str, part: str) -> str:
    """A number with its noun: "1 dukat", "2 dukaty", "5 dukatów", "15,2 dukata"."""
    number = fmt(value).replace(".", ",")
    if "," in number:
        return f"{number} {part}"
    n = abs(int(number))
    return f"{number} " + (one if n == 1 else few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many)


def ducats(value: float) -> str:
    return counted(value, "dukat", "dukaty", "dukatów", "dukata")


def mil_points(value: float) -> str:
    return counted(value, "punkt wojskowy", "punkty wojskowe", "punktów wojskowych", "punktu wojskowego")


MONTHS_PL = {
    "january": "stycznia", "february": "lutego", "march": "marca", "april": "kwietnia", "may": "maja",
    "june": "czerwca", "july": "lipca", "august": "sierpnia", "september": "września", "october": "października",
    "november": "listopada", "december": "grudnia",
}


def game_date(text: Any) -> tuple[int, int, int] | None:
    """(year, month, day) of the first date in a game text: "1469.11.11" (measured) or "11 November 1445"."""
    said = fold(text)
    if m := re.search(r"(\d{3,4})\.(\d{1,2})\.(\d{1,2})", said):
        year, month, day = int(m[1]), int(m[2]), int(m[3])
    elif (m := re.search(r"(\d{1,2}) ([a-z]+),? (\d{3,4})", said)) and m[2] in MONTHS_PL:
        year, month, day = int(m[3]), [*MONTHS_PL].index(m[2]) + 1, int(m[1])
    else:
        return None
    return (year, month, day) if 1 <= month <= 12 else None


def date_pl(date: tuple[int, int, int]) -> str:
    year, month, day = date
    return f"{day} {[*MONTHS_PL.values()][month - 1]} {year}"


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def fold(text: Any) -> str:
    """A game name for comparing: case, colour codes and diacritics off ("§YMałopolska§!" == "malopolska")."""
    plain = _norm(ui_reader.clean_text(str(text or ""), limit=None)).replace("ł", "l")
    return "".join(c for c in unicodedata.normalize("NFKD", plain) if not unicodedata.combining(c))


def says(text: Any, wanted: str, others: Iterable[str] = ()) -> bool:
    """The game's text names ``wanted`` as whole words, and no longer name among ``others`` that contains it
    ("Prussia" is not named by "East Prussia"). An empty text names nothing."""
    said, key = fold(text), fold(wanted)
    if not key or not re.search(rf"(?<!\w){re.escape(key)}(?!\w)", said):
        return False
    return not any(key != other and key in other and other in said for other in map(fold, others))


def no_advisor(name: Any) -> bool:
    return _norm(name) in NO_ADVISOR


def _base(node: Mapping[str, Any]) -> str:
    """Widget name without the [n] index, lower case."""
    name = node.get("name") or str(node.get("path") or "").rsplit("/", 1)[-1]
    return re.sub(r"\[\d+\]$", "", str(name)).lower()


def _walk(nodes: Iterable[Any]) -> Iterator[dict[str, Any]]:
    for node in nodes or ():
        if isinstance(node, dict):
            yield node
            yield from _walk(node.get("children") or ())


def _child(node: Mapping[str, Any] | None, *names: str) -> dict[str, Any] | None:
    """First descendant (not the node itself) with one of these names."""
    if node is None:
        return None
    wanted = {n.lower() for n in names}
    return next((n for n in _walk(node.get("children") or ()) if _base(n) in wanted), None)


def _text(node: Mapping[str, Any] | None) -> str:
    if node is None:
        return ""
    return re.sub(r"\s+", " ", str(node.get("text") or "")).strip()


def _named(nodes: Iterable[Any], name: str) -> dict[str, Any] | None:
    """The first widget with this name in an all=true tree, a visible one before a hidden one."""
    found = [n for n in _walk(nodes) if _base(n) == name.lower()]
    return next((n for n in found if _visible(n)), found[0] if found else None)


def _any_text(node: Mapping[str, Any] | None) -> str:
    """The node's text, else the first text below it."""
    if node is None:
        return ""
    return next((t for t in (_text(n) for n in _walk([node])) if t), "")


def _visible(node: Mapping[str, Any]) -> bool:
    return node.get("visible") is not False


def _enabled(node: Mapping[str, Any] | None) -> bool:
    return node is not None and node.get("enabled") is not False


def _point(node: Mapping[str, Any] | None) -> tuple[int, int] | None:
    cp = node.get("click_point") if node else None
    if isinstance(cp, Mapping):
        x, y = cp.get("x"), cp.get("y")
    elif isinstance(cp, (list, tuple)) and len(cp) == 2:
        x, y = cp
    else:
        return None
    if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
        return round(x), round(y)
    return None


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else path


def _brief(args: Mapping[str, Any]) -> str:
    return json.dumps(dict(args), ensure_ascii=False, separators=(",", ":"))[:160]


def _error_of(answer: Mapping[str, Any]) -> str:
    error = str(answer.get("error") or "error")
    detail = answer.get("detail") or answer.get("message")
    return f"{error} ({detail})" if detail else error


def _same_id(a: Any, b: Any) -> bool:
    return a is not None and b is not None and str(a) == str(b)


def _wbase(window: str) -> str:
    """Window name without its [n] index: "DefaultPopup[2]" -> "DefaultPopup"."""
    return re.sub(r"\[\d+\]$", "", str(window))


_WINDOW_NAME = re.compile(r"^\w+(\[\d+\])?$")


def _is_window(selector: str) -> bool:
    """A bare top-level window name or path ("countryview", "DefaultPopup[2]"), no widget path."""
    return bool(_WINDOW_NAME.match(selector))


def _under(widget: str, parent: str) -> bool:
    """The cursor's widget path is the parent itself or inside it (case ignored)."""
    w, p = widget.lower(), parent.lower()
    return bool(p) and (w == p or w.startswith(p + "/"))


REFUSED = frozenset({"not_found", "ambiguous", "not_visible", "stale", "disabled", "covered", "input_disabled",
                     "process_mismatch"})
"""Errors with which Tongs says that it did not click. After any other one (a timeout) the click may have gone."""


def _pointer_refusal(answer: Mapping[str, Any]) -> bool:
    """tongs_ui_click refused in a way the click by point may fix: covered by nothing (the real
    mouse took the pointer, measured) or not visible (a drawn widget with visible false)."""
    error = answer.get("error")
    return answer.get("ok") is not True and (error == "not_visible" or (error == "covered" and not answer.get("covered_by")))


_CLICK_REASONS = {
    "disabled": "jest nieaktywny",
    "covered": "jest zasłonięty innym oknem",
    "not_found": "nie ma go na ekranie",
    "not_visible": "nie jest widoczny",
    "ambiguous": "pasuje kilka elementów",
}


def _click_reason(answer: Mapping[str, Any]) -> str:
    error = str(answer.get("error"))
    return _CLICK_REASONS.get(error, "gra odmówiła kliknięcia" if error in REFUSED else "gra nie odpowiedziała")


def _is_popup(window: str) -> bool:
    return _wbase(window).lower().startswith(POPUP_PREFIX)


def _covered_by_popup(cursor: Mapping[str, Any]) -> bool:
    """The pointer is over a news popup (cursor widget "DefaultPopup[1]/Background" and the like)."""
    return _is_popup(str(cursor.get("widget") or "").split("/", 1)[0])


def _lines(text: Any) -> list[str]:
    """Non-empty lines of a game text, spaces collapsed."""
    return [s for s in (re.sub(r"\s+", " ", line).strip() for line in str(text or "").splitlines()) if s]


def _alert_key(title: str) -> str:
    """The parliament has its own name in some countries ("No Debate in $NAME$": Sejm)."""
    return re.sub(r"^(no debate|too few seats) in .*", r"\1 in parliament", _norm(title).rstrip(".!"))


class _Fail(Exception):
    """Ends a procedure: ``message_pl`` for the player, ``detail`` for the model/log."""

    def __init__(self, message_pl: str, detail: str = "") -> None:
        super().__init__(detail or message_pl)
        self.message_pl = message_pl
        self.detail = detail


def _moved_on(what_pl: str, detail: str = "") -> _Fail:
    """The game is not what the player saw when he agreed: nothing is changed."""
    return _Fail(f"Coś się zmieniło: {what_pl}. Niczego nie zrobiłem.", detail)


def _not_allowed(message_pl: str, tip: str, facts: list[str], detail: str) -> _Fail:
    """The game refuses. Its own reason (the tooltip) is in English: the model gets it whole, the player its date
    or where to see it."""
    if not tip:
        return _Fail(f"{message_pl}.", detail)
    facts.append(f"Podpowiedź gry: {tip}")
    date = game_date(tip)
    why = f"Najwcześniej {date_pl(date)}." if date else "Powód zobaczysz w grze, gdy najedziesz na ten przycisk."
    return _Fail(f"{message_pl}. {why}", detail)


class _RegistryBroken(_Fail):
    """Tongs cannot read the widget registry any more (sticky until the game restarts)."""

    def __init__(self, detail: str = "") -> None:
        super().__init__(MSG_REGISTRY, detail)


# --------------------------------------------------------------------------- one run

class _Run:
    """One procedure's calls: step cap, trace, checked clicks, short waits."""

    def __init__(self, raw: Raw, sleep: Sleep, cap: int, guard: input_guard.MouseGuard | None = None) -> None:
        self.raw = raw
        self.sleep = sleep
        self.cap = cap
        self.guard = guard
        self.steps = 0
        self.trace: list[str] = []
        self.cleanup = False
        self.news: list[str] = []  # texts of the news popups this run closed
        self.broken = False        # Tongs said the widget registry is unreadable: no more calls
        self.pointer: tuple[int, int] | None = None  # where this run last put the game's pointer
        self.unchecked_tab: str | None = None  # a country tab switched by key, not read back yet (_on_tab)
        self.trusted: set[str] = set()  # windows known drawn without a probe (a view the last step kept open)
        self._window_size: tuple[int, int] | None = None
        self.mouse_busy = False  # the player's mouse spoiled a free click of this run: block it from now on
        self.agreed = False        # a click that changes the game went out and its effect was not seen yet
        self.done = False          # at least one change was seen to take
        self.picked = False        # our last click may have changed the game without asking: no dialog of ours showed yet
        self.dialog: str | None = None  # the confirmation this run is opening: cancelled when it is stopped
        self.dialog_note = ""      # what became of that confirmation after a failure, for the player (``_cancel``)
        self.undo: Callable[[], Awaitable[Any]] | None = None  # puts the player's screen back when it is stopped
        self.roots: dict[str, dict[str, Any]] = {}  # the top-level windows before an acting run's first step
        self.deadline: float | None = None  # monotonic: a step on unmeasured widgets gives up then (``within``)
        self.limit: float | None = None     # monotonic: the same for the whole run, whatever its stages allow

    @property
    def changed(self) -> Changed:
        return "unknown" if self.agreed or self.picked else "yes" if self.done else "no"

    def picks(self, dialog: str) -> None:
        """The next click should bring up this confirmation. Until it shows, or the game refuses the click, the game
        may have taken the change without asking."""
        self.dialog, self.picked = dialog, True

    def sent(self, answer: Mapping[str, Any]) -> None:
        """Notes a click that changes the game, unless Tongs said that it did not click."""
        if answer.get("ok") is True or answer.get("error") not in REFUSED:
            self.agreed = True

    def took(self) -> None:
        """The change was read back from the game."""
        self.agreed, self.picked, self.done, self.dialog = False, False, True, None

    def ends_in(self, seconds: float) -> None:
        self.limit = time.monotonic() + seconds

    def within(self, seconds: float | None) -> None:
        ends = (self.limit, None if seconds is None else time.monotonic() + seconds)
        self.deadline = min((t for t in ends if t is not None), default=None)

    async def call(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(args or {})
        if self.broken:
            raise _RegistryBroken(f"{name} not sent: widget registry unreadable earlier in this run")
        if self.deadline is not None and not self.cleanup and time.monotonic() > self.deadline:
            raise _Fail("Nie doczekałem się tego okna w grze.", f"{name} not sent: out of time")
        limit = self.cap + (CLEANUP_RESERVE if self.cleanup else 0)
        if self.steps >= limit:
            raise _Fail("Przerwałem, bo to działanie wymagało zbyt wielu kroków w grze.", f"step cap {limit}")
        self.steps += 1
        try:
            answer: Any = await self.raw(name, args)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            answer = {"ok": False, "error": "transport", "detail": f"{type(e).__name__}: {e}"}
        if not isinstance(answer, Mapping):
            answer = {"ok": False, "error": "bad_answer", "detail": repr(answer)[:200]}
        answer = dict(answer)
        if name in ("tongs_move", "tongs_click_point") and answer.get("ok") is True:
            self.pointer = (args.get("x"), args.get("y"))  # type: ignore[assignment]
        result = "ok" if answer.get("ok") is True else _error_of(answer)
        self.trace.append(f"{name} {_brief(args)} -> {result}")
        if answer.get("ok") is not True and registry_broken(answer):
            self.broken = True  # every later call of this run stops at once (no retries burning steps)
            raise _RegistryBroken(f"{name}: {result}")
        return answer

    async def wait(self, seconds: float) -> None:
        await self.sleep(seconds)

    def hold(self) -> contextlib.AbstractContextManager[Any]:
        """Blocks the player's real mouse for one click sequence (point, check, click) or one hover
        (point, wait, read the tooltip), so it cannot take the game's pointer back in between.
        Re-entrant, at most 5 s (``input_guard``)."""
        return self.guard.hold() if self.guard is not None else contextlib.nullcontext()

    def engaged(self) -> bool:
        """The guard is swallowing the real mouse right now (inside ``hold``, setting on, no Esc):
        the game's pointer stays where Tongs put it, so a cursor read only to check that is not needed."""
        return getattr(self.guard, "engaged", False) is True

    async def key(self, name: str) -> bool:
        """One key press in the game (~0.12 s against ~1 s for tongs_ui_click). True when sent."""
        return (await self.call("tongs_key", {"name": name})).get("ok") is True

    # ---- reads

    async def find(self, selector: str, limit: int = 50) -> list[dict[str, Any]]:
        answer = await self.call("tongs_ui_find", {"selector": selector, "limit": limit})
        if answer.get("ok") is not True:
            if answer.get("error") in ("not_found", "not_visible"):
                return []
            raise _Fail("Nie mogę odczytać interfejsu gry.", f"ui_find {selector}: {_error_of(answer)}")
        return [m for m in answer.get("matches") or () if isinstance(m, dict) and _visible(m)]

    async def tree(self, selector: str | None, depth: int, limit: int = 1500,
                   every: bool = False) -> list[dict[str, Any]]:
        """ui_tree; ``every`` (all=true) also gives widgets whose visible flag is false, which the
        game often draws anyway (measured: rival slots, alerts). The top nodes must be visible."""
        args: dict[str, Any] = {"depth": depth, "limit": limit}
        if selector:
            args["selector"] = selector
        if every:
            args["all"] = True
        answer = await self.call("tongs_ui_tree", args)
        if answer.get("ok") is not True:
            if answer.get("error") in ("not_found", "not_visible"):
                return []
            raise _Fail("Nie mogę odczytać interfejsu gry.", f"ui_tree {selector}: {_error_of(answer)}")
        return [w for w in answer.get("widgets") or () if isinstance(w, dict) and _visible(w)]

    async def has(self, selector: str) -> bool:
        """Whether a widget is shown. A bare window name ("countryview", "DefaultPopup[2]") is
        checked as a window on screen (``window_open``): the tree keeps windows the game no longer draws."""
        if _is_window(selector):
            return await self.window_open(selector)
        return bool(await self.find(selector, limit=5))

    async def text(self, selector: str) -> str | None:
        """A widget's text, read with all=true (a drawn widget may say visible false); a visible
        match wins over a hidden one."""
        matches = await self.find_all(selector, limit=5)
        matches.sort(key=lambda m: not _visible(m))
        return _text(matches[0]) if matches else None

    async def find_all(self, selector: str, limit: int = 50) -> list[dict[str, Any]]:
        """ui_find with all=true: also widgets whose visible flag is false (the alerts are drawn so)."""
        answer = await self.call("tongs_ui_find", {"selector": selector, "all": True, "limit": limit})
        if answer.get("ok") is not True:
            if answer.get("error") in ("not_found", "not_visible"):
                return []
            raise _Fail("Nie mogę odczytać interfejsu gry.", f"ui_find {selector}: {_error_of(answer)}")
        return [m for m in answer.get("matches") or () if isinstance(m, dict)]

    async def screen(self, window: str | None = None,
                     only: Callable[[str], bool] | None = None) -> list[ScreenWindow]:
        """Top-level windows on screen (``probe_windows``), or only those matching ``window``
        (its path "DefaultPopup[2]", or a name matching every index), or only those whose path ``only``
        accepts (the others are not probed: ~0.5 s each, e.g. a diplomatic request icon)."""
        roots = [w for w in await self.tree(None, depth=0, limit=3000)
                 if not NOISE_WINDOW.match(str(w.get("path") or w.get("name") or ""))]
        if only is not None:
            roots = [w for w in roots if only(ui_reader.widget_path(w))]
        if window is not None:
            wanted = window.lower()
            exact = "[" in window

            def fits(w: Mapping[str, Any]) -> bool:
                label = ui_reader.widget_path(w).lower()
                return label == wanted or (not exact and _wbase(label) == wanted)

            roots = [w for w in roots if fits(w)]
            if not roots:
                return []
        return (await probe_windows(self.call, roots, self.trusted)).windows

    async def windows(self, only: Callable[[str], bool] | None = None) -> list[str]:
        """Top-level windows on screen without the map overlays and ToolTip, by path ("DefaultPopup[2]");
        with ``only``, just those it accepts (``screen``)."""
        return [w.label for w in await self.screen(only=only)]

    async def window_open(self, window: str) -> bool:
        return bool(await self.screen(window))

    async def await_shown(self, selector: str, shown: bool = True, tries: int = POLL_TRIES) -> bool:
        """Re-reads (with short waits) until the widget is shown (or gone)."""
        for attempt in range(tries):
            if await self.has(selector) == shown:
                return True
            if attempt + 1 < tries:
                await self.wait(WAIT_OPEN)
        return False

    async def window_size(self) -> tuple[int, int]:
        if self._window_size is None:
            answer = await self.call("tongs_window")
            w = answer.get("width") or answer.get("client_width")
            h = answer.get("height") or answer.get("client_height")
            if answer.get("ok") is not True or not isinstance(w, int) or not isinstance(h, int) or w <= 0 or h <= 0:
                raise _Fail("Nie znam rozmiaru okna gry.", f"tongs_window: {_error_of(answer) if answer.get('ok') is not True else answer}")
            self._window_size = (w, h)
        return self._window_size

    # ---- the pointer

    async def move(self, x: int, y: int) -> None:
        moved = await self.call("tongs_move", {"x": x, "y": y})
        if moved.get("ok") is not True:
            raise _Fail("Gra odmówiła ruchu wskaźnika.", f"tongs_move: {_error_of(moved)}")

    async def claim(self) -> tuple[int, int]:
        """Takes the game's pointer for Tongs at the window centre (stops edge scrolling by a real
        mouse outside the window). Returns the centre."""
        width, height = await self.window_size()
        cx, cy = width // 2, height // 2
        await self.move(cx, cy)
        return cx, cy

    async def point_at(self, x: int, y: int) -> tuple[dict[str, Any] | None, bool]:
        """tongs_move + tongs_cursor, no sleep in between. A cursor read that says the real mouse has
        the pointer is not trusted: move again (up to POINTER_TRIES times). Returns (cursor or None
        when the cursor read failed, whether the pointer was taken back on the way)."""
        stolen = False
        for _ in range(POINTER_TRIES + 1):
            await self.move(x, y)
            cursor = await self.call("tongs_cursor")
            if cursor.get("ok") is not True:
                return None, stolen
            if cursor.get("pointer") == "tongs":
                return cursor, stolen
            stolen = True
        raise _Fail("Prawdziwa mysz ciągle odbiera grze wskaźnik, więc przerwałem, żeby nie kliknąć w złe "
                    "miejsce. Nie ruszaj myszą przez chwilę i spróbuj jeszcze raz.",
                    f"tongs_cursor pointer stayed 'mouse' after {POINTER_TRIES + 1} moves to ({x},{y})")

    async def hover_text(self, point: tuple[int, int] | None) -> str:
        """The tooltip at a point, its lines joined by "\\n", or "". Each try runs with the real mouse
        blocked (``hold``, ~1.3 s): measured 2026-12-10, an unguarded hover failed three times out of
        three while the player moved the mouse in another window. The pointer goes straight to the
        point when it was elsewhere; a tiny wiggle (x+1, then x) only when it may already be there (the
        game shows the tooltip again). The read counts only with Tongs holding the pointer over a
        widget: the cursor read that checks it is skipped while the guard holds the mouse."""
        if point is None:
            return ""
        x, y = point
        for attempt in range(HOVER_TRIES):
            with self.hold():
                try:
                    if attempt or self.pointer is None or self.pointer == (x, y):
                        await self.move(x + 1, y)
                    await self.move(x, y)
                except _Fail:
                    return ""
                await self.wait(WAIT_TOOLTIP)
                if not self.engaged():
                    cursor = await self.call("tongs_cursor")
                    if cursor.get("ok") is not True or cursor.get("pointer") != "tongs" or not cursor.get("widget"):
                        continue
                matches = await self.find(TOOLTIP, limit=5)
            lines = _lines(matches[0].get("text")) if matches else []
            if lines:
                return "\n".join(lines)
        return ""

    async def tooltip_at(self, point: tuple[int, int] | None) -> str:
        """The tooltip at a point as one line (for a reason inside a sentence)."""
        return " ".join((await self.hover_text(point)).splitlines())

    # ---- clicks

    async def click(self, selector: str, what_pl: str, *, soft: bool = False, retry: bool = True,
                    wait: int | None = None) -> dict[str, Any]:
        """ui_click with the answer checked. The first try leaves the player's mouse free: Tongs checks
        the widget under the pointer and refuses (never clicks elsewhere) when the real mouse took it.
        Only then the mouse is blocked (``hold``) for one more try, and for the rest of this run's
        clicks; last comes the click by point (``click_by_point``) when the game still says covered by
        nothing or not visible. ``retry`` also tries again for a widget not there yet.
        Raises _Fail on refusal unless ``soft``."""
        args: dict[str, Any] = {"selector": selector}
        if wait is not None:
            args["wait"] = wait
        held = self.mouse_busy
        with self.hold() if held else contextlib.nullcontext():
            answer = await self.call("tongs_ui_click", args)
        error = None if answer.get("ok") is True else answer.get("error")
        # "covered" on a free try may be only the player's mouse: one blocked try even without ``retry``
        again = error in ("not_found", "not_visible", "covered") if retry else error == "covered" and not held
        if again:
            await self.wait(WAIT_OPEN)
            with self.hold():
                answer = await self.call("tongs_ui_click", args)
        if _pointer_refusal(answer):
            answer = await self.click_by_point(selector, answer)
        if error in ("covered", "not_visible") and answer.get("ok") is True:
            self.mouse_busy = True
        if answer.get("ok") is not True and not soft:
            if answer.get("error") in REFUSED:
                self.picked = False
            raise _Fail(f"Nie mogłem kliknąć: {what_pl} ({_click_reason(answer)}).",
                        f"ui_click {selector}: {_error_of(answer)}")
        return answer

    async def tap(self, selector: str, point: tuple[int, int] | None, what_pl: str, *, fast: bool) -> dict[str, Any]:
        """A click at a widget's point from a fresh read (tongs_click_point ~0.27 s against ~1 s for
        tongs_ui_click) when ``fast``: the procedure checked that the game is paused and that nothing
        but its own windows is up (no news popup, event or dialog can cover the point), and it checks
        the click's effect itself. Otherwise, or when the point click is refused, ``click``."""
        if fast and point is not None:
            with self.hold():
                answer = await self.call("tongs_click_point", {"x": point[0], "y": point[1], "button": "left"})
            if answer.get("ok") is True:
                return {"ok": True, "path": selector, "via": "point"}
        return await self.click(selector, what_pl)

    async def click_by_point(self, selector: str, refusal: dict[str, Any]) -> dict[str, Any]:
        """The recipe measured live for "covered" by nothing (the real mouse took the pointer) and
        for a drawn widget that says visible false: find it with all=true, wiggle the pointer onto
        its click point, and click there right away only when tongs_cursor says Tongs has the
        pointer over the widget's own window part. Up to POINT_CLICK_TRIES; else ``refusal``."""
        with self.hold():
            return await self._click_by_point(selector, refusal)

    async def _click_by_point(self, selector: str, refusal: dict[str, Any]) -> dict[str, Any]:
        for _ in range(POINT_CLICK_TRIES):
            matches = [m for m in await self.find_all(selector, limit=2) if m.get("enabled") is not False]
            if len(matches) != 1:
                return refusal
            point = _point(matches[0])
            path = str(matches[0].get("path") or selector)
            if point is None:
                return refusal
            x, y = point
            try:
                await self.move(x + 1, y)
                await self.move(x, y)
            except _Fail:
                return refusal
            cursor = await self.call("tongs_cursor")
            if cursor.get("ok") is not True or cursor.get("pointer") != "tongs":
                continue
            if not _under(str(cursor.get("widget") or ""), _parent(path)):
                continue
            clicked = await self.call("tongs_click_point", {"x": x, "y": y, "button": "left"})
            if clicked.get("ok") is True:
                return {"ok": True, "path": path, "via": "point"}
            if clicked.get("error") not in REFUSED:
                return clicked  # no answer: the click may have gone
        return refusal

    async def settle(self, seen_at: float | None) -> None:
        """Waits what is left of WAIT_DIALOG since a dialog was first read (``seen_at``, monotonic): a
        click right after it shows is sometimes refused (measured), but the read itself takes ~0.4 s."""
        left = WAIT_DIALOG if seen_at is None else WAIT_DIALOG - (time.monotonic() - seen_at)
        if left > 0.02:
            await self.wait(round(left, 2))

    async def confirm(self, dialog: str, what_pl: str, stuck_pl: str, expect: str = "",
                      seen_at: float | None = None) -> None:
        """Agrees in a dialog that has just shown: a short wait first (a click right after it shows
        is sometimes refused, measured; ``settle``), then up to CONFIRM_TRIES clicks on its
        AgreeButton until the dialog is gone. ``expect`` is the dialog's Description read before:
        after an Ok that took, a dialog of the same name asking something else is never agreed to
        (ours is done). Raises _Fail when it cannot be clicked or stays open."""
        await self.settle(seen_at)
        selector = f"{dialog}/AgreeButton"
        answer: dict[str, Any] = {}
        clicked = False
        for attempt in range(CONFIRM_TRIES):
            answer = await self.click(selector, what_pl, soft=True, retry=False)
            self.sent(answer)
            if answer.get("ok") is True or answer.get("error") not in REFUSED:
                clicked = True  # or it may have been: Tongs did not answer
                await self.wait(WAIT_OPEN)
                if await self.await_shown(dialog, shown=False):
                    return
                if expect:
                    now = _any_text(_named(await self.tree(dialog, depth=4, every=True), "description"))
                    if _norm(now) != _norm(expect):
                        return  # ours took; another dialog of this name (or none) is up now
                continue  # the click did not take: the dialog is still there
            if answer.get("error") == "not_found" and clicked and not await self.window_open(dialog):
                return  # an earlier click took after all
            if answer.get("error") in ("disabled", "ambiguous", "not_found"):
                break
            if attempt + 1 < CONFIRM_TRIES:
                await self.wait(WAIT_OPEN)
        if answer.get("ok") is True:
            raise _Fail(stuck_pl, f"{dialog} still open after {CONFIRM_TRIES} clicks")
        raise _Fail(f"Nie mogłem kliknąć: {what_pl} ({_click_reason(answer)}).",
                    f"ui_click {selector}: {_error_of(answer)}")


# --------------------------------------------------------------------------- outcomes

def _outcome(lines: list[str], summary: str, is_error: bool = False) -> ToolOutcome:
    return ToolOutcome(content=[{"type": "text", "text": "\n".join(lines)}], is_error=is_error,
                       summary="" if is_error else summary)


def _news_lines(run: _Run | None) -> list[str]:
    """The news popups a run closed, in the game's words, for the model to pass on in Polish."""
    if run is None or not run.news:
        return []
    return (["Zamknąłem wiadomości z gry (tekst oryginalny; przekaż graczowi po polsku, co się stało):"]
            + [f"- {item}" for item in run.news])


FAILED = "NIE UDAŁO SIĘ: "
TECHNICAL = ("Szczegóły techniczne: ", "Ostatnie kroki: ")
DIALOG_CANCELLED = "Okienko anulowałem."
DIALOG_LEFT = "W grze może być jeszcze otwarte okienko z pytaniem. Kliknij w nim Cancel."
WINDOWS_LEFT = "Zostały otwarte okna"
MSG_OPEN_DIALOG = "Zamknij najpierw okienko w grze."
STUMBLED = re.compile(r"Nie (mogę odczytać|doczekałem|mogłem kliknąć|otworzył|udało się|widzę|znalazłem)|"
                      r"Gra odmówiła|Przerwałem|Coś zasłania")
"""Messages about our own trouble with the interface, not about a rule of the game: worth another try."""


def _failure(message_pl: str, detail: str, run: _Run | None, facts: list[str] | None = None) -> ToolOutcome:
    note = run.dialog_note if run is not None else ""
    if note == DIALOG_CANCELLED and "Niczego nie" in message_pl:
        note = ""  # said already
    if message_pl == MSG_REGISTRY or (run is not None and run.broken):
        # once, nothing else: the interface is unreadable
        said = message_pl if MSG_REGISTRY in message_pl else MSG_REGISTRY
        return _outcome([f"{said} {note}".strip()], "", is_error=True)
    lines = [f"{FAILED}{message_pl} {note}".strip()]
    lines += facts or []
    lines += _news_lines(run)
    if detail:
        lines.append(TECHNICAL[0] + " ".join(detail.split()))
    if run is not None and run.trace:
        lines.append(TECHNICAL[1] + " ".join(" | ".join(run.trace[-10:]).split()))
    return _outcome(lines, "", is_error=True)


def _told(outcome: ToolOutcome, what_pl: str) -> ToolOutcome:
    """An outcome of ``perform``: one clean line for the player also after a failure (what went wrong, whether the
    game changed, what to do), no traces for the model. ``what_pl`` names the change."""
    lines = [s for s in outcome.content[0]["text"].splitlines() if not s.startswith(TECHNICAL)]
    said = outcome.summary or lines[0].removeprefix(FAILED)
    if not outcome.is_error:
        if any(s.startswith(WINDOWS_LEFT) for s in lines):
            said += ". W grze zostało otwarte okno"
    elif outcome.changed == "no" and said != MSG_OPEN_DIALOG:
        stumbled = STUMBLED.match(said)
        said += "" if "Niczego nie" in said else " Niczego nie zmieniłem."
        said += " Spróbuj jeszcze raz albo zrób to sam w grze." if stumbled else ""
    elif outcome.changed == "unknown":
        # unless it names the change itself (some of the rivals are set, a slider)
        if not said.startswith("Ustawiłem") and what_pl.lower() not in said.lower():
            clicked = "kliknąłem, ale " if said.startswith("Nie mogę odczytać") else ""
            said = f"{what_pl}: {clicked}{said[:1].lower()}{said[1:]}"
        said += " Sprawdź w grze, zanim spróbujesz jeszcze raz."
    summary = ui_reader.clean_text(said, limit=SUMMARY_CHARS)
    return ToolOutcome([{"type": "text", "text": "\n".join(lines)}], outcome.is_error, summary, outcome.changed, outcome.values)


@dataclass
class Candidate:
    index: int
    name: str
    skill: str
    effect: str
    price: float | None
    monthly: float | None
    age: str
    home: str
    enabled: bool
    button: str | None
    point: tuple[int, int] | None

    def line(self, gold: float | None) -> str:
        afford = "tak" if self.enabled else "nie"
        parts = [f"{self.index}. {self.name or '(bez imienia)'}"]
        if self.skill:
            parts.append(f"umiejętność {self.skill}")
        if self.effect:
            parts.append(self.effect)
        parts.append(f"koszt {fmt(self.price)} dukatów")
        parts.append(f"utrzymanie {fmt(self.monthly)} dukatów/mies.")
        if self.age:
            parts.append(self.age)
        if self.home:
            parts.append(self.home)
        parts.append(f"można zatrudnić: {afford}")
        return ", ".join(parts)


@dataclass
class _Court:
    """The court view read once: occupant name and slot button (path, point) per slot 1..3, and
    whether a candidate list is open over the slots (with its Back button's point)."""
    names: dict[int, str] = field(default_factory=dict)
    buttons: dict[int, tuple[str, tuple[int, int] | None]] = field(default_factory=dict)
    select_open: bool = False
    back_point: tuple[int, int] | None = None


@dataclass
class _Entry:
    text: str
    path: str
    enabled: bool
    point: tuple[int, int] | None


@dataclass
class _Alert:
    index: int                      # the n of alerts_parent/alerticon_window[n]
    priority: str                   # low / medium / high / ?
    sprite: str
    frame: int | None
    point: tuple[int, int] | None
    learned: str = ""               # the title read once from its tooltip (alert_names)

    @property
    def selector(self) -> str:
        return ALERT_WINDOW.format(i=self.index)

    @property
    def icon(self) -> str:
        """What tells this alert from the others: the number in the common sprite, else the sprite's name."""
        return str(self.frame) if self.sprite.lower() == ALERT_ICONS and self.frame is not None else self.sprite or "?"

    @property
    def known_title(self) -> str:
        """The title measured for this icon or learned from its tooltip, or ""."""
        sprite = self.sprite.lower()
        measured = ALERT_FRAMES.get(self.frame, "") if sprite == ALERT_ICONS and self.frame is not None else ALERT_SPRITES.get(sprite, "")
        return measured or self.learned

    def icon_pl(self) -> str:
        return f"ikona {self.sprite or '?'}" + (f" nr {self.frame}" if self.frame is not None else "")


def _parse_alerts(nodes: Iterable[Any]) -> list[_Alert]:
    alerts: list[_Alert] = []
    for node in _walk(nodes):
        if _base(node) != "alerticon_window":
            continue
        icon = _child(node, "alerticon")
        if icon is None:
            continue
        label = str(node.get("path") or node.get("name") or "").rsplit("/", 1)[-1]
        m = re.search(r"\[(\d+)\]$", label)
        index = int(m.group(1)) if m else len(alerts) + 1
        banner = _child(node, "alerticon_banner")
        if banner is None:
            priority = "?"
        else:
            sprite = str(banner.get("sprite") or "").lower()
            priority = "low" if sprite.endswith("_low") else "medium" if sprite.endswith("_med") else "high"
        frame = icon.get("frame")
        alerts.append(_Alert(
            index=index, priority=priority, sprite=str(icon.get("sprite") or ""),
            frame=frame if isinstance(frame, int) and not isinstance(frame, bool) else None,
            point=_point(node),
        ))
    alerts.sort(key=lambda a: a.index)
    return alerts


def _split_tooltip(text: str, known: str) -> tuple[str, str]:
    """(title, rest) of an alert tooltip, without the "Right-click to dismiss" hint."""
    lines = [s for s in _lines(text) if ALERT_DISMISS_HINT not in s.casefold()]
    if not lines:
        return "", ""
    first, rest = lines[0], lines[1:]
    if known and _norm(first).startswith(_norm(known)) and len(first) > len(known):
        # the whole tooltip came as one line: cut the known title off
        return first[:len(known)], " ".join([first[len(known):].strip()] + rest).strip()
    return first, " ".join(rest)


# --------------------------------------------------------------------------- what was read last

@dataclass
class Seen:
    """What the read procedures showed last in one run of the game: the only source of the names and prices in
    a proposal (``proposals``). The change itself reads everything again."""

    run: str | None = None                # GameStatus.run of these reads
    gold: float | None = None
    mil: float | None = None              # military points
    advisors: dict[str, tuple[str, list[Candidate]]] = field(default_factory=dict)  # slot -> (who sits there, candidates)
    rivals: tuple[list[str], int, list[RivalCandidate]] | None = None  # (our rivals, free slots, candidates)
    estates: list[str] = field(default_factory=list)                   # all the country has, by the last look at them
    granted: dict[tuple[str, int, int, str], str] = field(default_factory=dict)
    """(estate, how many it has, place, icon) -> the name of a granted privilege"""
    privileges: dict[str, tuple[str, list[Privilege], set[int]]] = field(default_factory=dict)
    """folded estate name -> (its name, its privileges, indices of those whose button was really seen)"""
    crown: tuple[list[Estate], str | None, list[CrownAction]] | None = None  # (estates, crown land share, its actions)
    sliders: list[Slider] | None = None
    generals: tuple[str, bool] | None = None                           # ("Army: 0/2", recruiting possible)
    states: list[StateRow] | None = None
    edicts: list[Choice] | None = None    # on offer, from the list of a state whose edict can be changed
    edicts_failed: int = 0                # reads in a row that did not get as far as the edicts on offer


# --------------------------------------------------------------------------- procedures

class GameProcedures:
    """The ``game_*`` procedures. ``raw`` is the Tongs call; ``sleep`` is injectable for tests;
    ``country_name`` gives a Polish country name for a tag (default: a small built-in table);
    ``guard`` blocks the real mouse during click sequences (default: the shared ``input_guard``,
    which does nothing until the runtime enables it).

    ``call`` runs any procedure. ``perform`` runs one change the player agreed to: ``expect`` says what he saw,
    and when the game shows something else by then, nothing is changed."""

    def __init__(self, raw: Raw, *, sleep: Sleep = asyncio.sleep,
                 country_name: CountryNamer | None = None, guard: input_guard.MouseGuard | None = None,
                 english_name: CountryNamer | None = None) -> None:
        self.raw = raw
        self.sleep = sleep
        self.country_name = country_name
        self.english_name = english_name  # for a country without a Polish name here: better than its tag
        self.guard = guard if guard is not None else input_guard.shared()
        self.kept: tuple[str, float] | None = None  # (tab view, monotonic time) left open by keep_open
        self.names: dict[str, str] = {}             # tag -> the game's name, from the rival list
        self.seen = Seen()
        self.general_cost = 50.0  # military points; the game's dialog corrects it (some privileges change it)
        self.alert_names = AlertNames()

    def new_run(self, run: str | None) -> None:
        """Called with every status. Another campaign, save or start of the game: what was read before is about
        another world."""
        if run == self.seen.run:
            return
        self.seen = Seen(run)
        self.general_cost = 50.0

    @staticmethod
    def specs() -> list[ToolSpec]:
        return list(PROCEDURE_SPECS)

    async def call(self, name: str, args: Mapping[str, Any] | None) -> ToolOutcome:
        """Runs a procedure by tool name. Never raises (except cancellation)."""
        spec = next((s for s in PROCEDURE_SPECS if s.name == name), None)
        if spec is None:
            return _failure("Nie znam takiego działania.", f"unknown procedure {name!r}", None)
        args = dict(args or {})
        problem = next(iter(jsonschema.Draft202012Validator(spec.input_schema).iter_errors(args)), None)
        if problem is not None:
            return _failure("Złe dane wejściowe działania.", f"{name}: {problem.message}", None)
        if name in SETUP_NAMES:
            return await self._setup().call(name, args)
        match name:
            case "game_advisors_fill":
                return await self.advisors_fill(args.get("slots"), args.get("max_skill"), bool(args.get("keep_open")))
            case "game_advisor_candidates":
                return await self.advisor_candidates(args["slot"], bool(args.get("keep_open")))
            case "game_advisor_hire":
                return await self.advisor_hire(args["slot"], args.get("candidate"), args.get("name"),
                                               bool(args.get("keep_open")))
            case "game_diplomatic_action":
                return await self.diplomatic_action(args["tag"], args["action"], args.get("confirm", True))
            case "game_army_move":
                return await self.army_move(args["army"], args["province_id"])
            case "game_armies_move":
                return await self.armies_move(args["orders"])
            case "game_open_view":
                return await self.open_view(args["view"])
            case "game_alerts":
                return await self.alerts()
            case "game_alert_open":
                return await self.alert_open(args["index"])
            case "game_alert_dismiss":
                return await self.alert_dismiss(args["index"])
            case _:
                return await self.close_windows()

    def plan(self, name: str, args: Mapping[str, Any]) -> PlannedCall | ToolOutcome:
        """One change put into words for the player, from what the reads showed last. No call to the game."""
        from eu4_supporter.game import proposals  # imports this module: no cycle at load

        try:
            return proposals.plan(name, args, self.seen, self._country, self.general_cost)
        except _Fail as f:
            return _outcome([f.message_pl], "", is_error=True)

    async def perform(self, name: str, args: Mapping[str, Any], expect: Mapping[str, str]) -> ToolOutcome:
        """One change the player agreed to (``TongsGameBridge.perform``). Never raises (except cancellation)."""
        from eu4_supporter.game.country_setup import CountrySetup  # imports this module: no cycle at load
        from eu4_supporter.game.proposals import change_pl

        try:
            if name == "game_advisor_hire":
                outcome = await self.advisor_hire(args["slot"], name=args["name"], expect=expect)
            else:
                outcome = await self._setup().perform(name, args, expect)
            return _told(outcome, change_pl(name, args))
        finally:
            # the numbers are old now: the next proposal needs a fresh read
            self.seen = Seen(self.seen.run, granted=self.seen.granted, edicts_failed=self.seen.edicts_failed)

    def _setup(self) -> CountrySetup:
        from eu4_supporter.game.country_setup import CountrySetup  # imports this module: no cycle at load

        return CountrySetup(self)

    async def state(self, whole: bool) -> ToolOutcome:
        """The country, sent with every question: ``whole`` opens the country view (and leaves it as the player had it),
        without it no window opens."""
        return await (self._setup().overview(restore=True) if whole else self._setup().brief())

    async def glance(self, truces: Iterable[str] = ()) -> ToolOutcome:
        """The values that show without a window and without the pointer, see ``CountrySetup.glance``."""
        return await self._setup().glance(truces)

    async def _guarded(self, cap: int, body: Callable[[_Run], Awaitable[ToolOutcome]],
                       acts: bool = False) -> ToolOutcome:
        """``acts``: the procedure may agree to a dialog, so it starts only when none is open: any dialog that
        shows later is its own."""
        run = _Run(self.raw, self.sleep, cap, self.guard)
        try:
            if acts:
                await self._no_dialog(run)
            outcome = await body(run)
            # a step that swallowed the error (a tooltip read, cleanup) must not hide it, nor a change already made
            if run.broken and run.changed != "yes":
                outcome = _failure(MSG_REGISTRY, "", run)
        except _Fail as f:
            done = "Zmiana jest już w grze. " if run.changed == "yes" else ""
            outcome = _failure(done + f.message_pl, f.detail, run)
        except asyncio.CancelledError:
            await asyncio.shield(self._abandon(run))
            raise
        except Exception as e:
            log.exception("Procedure failed")
            await self._abandon(run)
            outcome = _failure("Działanie w grze przerwało się nieoczekiwanie.", f"{type(e).__name__}: {e}", run)
        finally:
            await self._release()
        outcome.changed = run.changed
        return outcome

    async def _no_dialog(self, run: _Run) -> None:
        roots = run.roots = await self._roots(run)
        for dialog in DIALOGS:
            node = roots.get(dialog.lower())
            if node is not None and await self._node_drawn(run, node):
                raise _Fail(MSG_OPEN_DIALOG, f"{dialog} was open before the start")

    async def _cancel(self, run: _Run) -> None:
        """Declines the confirmation this run opened until it is gone: a click may not take (measured for Ok), a read
        may fail, and one more click on a dialog left open would run the change. ``run.dialog_note`` says how it ended."""
        run.cleanup = True
        if run.dialog is None:
            return
        run.dialog_note = DIALOG_LEFT  # until it is known to be gone
        seen = False
        for _ in range(CONFIRM_TRIES + 1):
            try:
                if not await self._drawn(run, run.dialog, tries=2):
                    run.dialog_note = DIALOG_CANCELLED if seen else ""
                    return
                seen, run.picked = True, False  # it asks, so the pick alone changed nothing
                await run.click(f"{run.dialog}/DeclineButton", "Anuluj", soft=True)
            except _RegistryBroken:
                return
            except _Fail as f:
                run.trace.append(f"cancel: {f.detail or f.message_pl}")
            await run.wait(WAIT_OPEN)

    @staticmethod
    async def _extra(read: Awaitable[T]) -> T | None:
        """A read that only adds to the report of a change already made: None when it fails."""
        try:
            return await read
        except _Fail:
            return None

    async def _abandon(self, run: _Run) -> None:
        """The player's Stop in the middle: withdraws input still waiting for a frame and cancels the dialog this
        run opened, so nothing is left that one more click would agree to. Best effort."""
        run.cleanup = True
        try:
            async with asyncio.timeout(ABANDON_S):
                await run.call("tongs_cancel")
                await self._cancel(run)
                if run.undo is not None:
                    await run.undo()
        except (_Fail, TimeoutError) as e:
            log.info("Cleaning up after a stopped step: %s", e)

    def _country(self, tag: str) -> str:
        tag = tag.upper()

        def ask(namer: CountryNamer | None) -> str | None:
            try:
                return namer(tag) if namer is not None else None
            except Exception:
                return None

        return ask(self.country_name) or COUNTRIES_PL.get(tag) or self.names.get(tag) or ask(self.english_name) or tag

    # ================================================================ shared steps

    async def _release(self) -> None:
        """Hands the pointer back to the real mouse (a hovered tooltip must not linger). Best effort."""
        try:
            await self.raw("tongs_release", {})
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.debug("tongs_release failed: %s", e)

    # ---- the country view (keys and the depth-0 tree, measured 2026-12-10)

    async def _roots(self, run: _Run) -> dict[str, dict[str, Any]]:
        """Top-level windows the depth-0 tree shows, by lower-case name without the index (first wins).
        Measured 2026-12-10: closing the country view or switching its tab takes a view out of the tree
        at once, so for the country views the tree is the truth right after this run's own key or click;
        a view this run found open is checked once more (``_country_drawn``)."""
        found: dict[str, dict[str, Any]] = {}
        for node in await run.tree(None, depth=0, limit=3000):
            if node.get("stale") is not True:
                found.setdefault(_base(node), node)
        return found

    def _kept_view(self) -> str | None:
        """The tab view the previous step left open (keep_open), while it is fresh."""
        if self.kept is None:
            return None
        view, at = self.kept
        if time.monotonic() - at > KEPT_TTL:
            self.kept = None
            return None
        return view

    async def _country_drawn(self, run: _Run, roots: Mapping[str, Any]) -> bool:
        """A country view in the tree that this run did not open: is it drawn? The view the previous
        step left open is trusted; else one probe at the tab view's centre: no widget there while
        Tongs holds the pointer means a stale tree entry. Unsure counts as drawn."""
        shown = [v for v in VIEWS.values() if v in roots]
        kept = self._kept_view()
        if kept is not None and kept in shown:
            return True
        return await self._node_drawn(run, roots.get(shown[0]) if len(shown) == 1 else None)

    @staticmethod
    async def _node_drawn(run: _Run, node: Mapping[str, Any] | None) -> bool:
        """One probe of a top-level window from the tree (``probe_windows``' rule): False only when
        Tongs holds the pointer at its centre and no widget is there (a stale tree entry)."""
        point = ui_reader.probe_point(node) if node else None
        if point is None:
            return True
        with run.hold():
            moved = await run.call("tongs_move", {"x": point[0], "y": point[1]})
            if moved.get("ok") is not True:
                return True
            verdict = ui_reader.probe_verdict(await run.call("tongs_cursor"))
        return verdict is not False

    async def _show_country(self, run: _Run) -> dict[str, dict[str, Any]]:
        """Opens the country view (it shows the tab used last): F1 (~0.12 s), the shield when keys do
        not take. Both only toggle, and a toggle sometimes only switches a remembered view off
        (measured): a second press opens it. Each press is checked by two reads before the next one,
        so an open view is never toggled off again. Returns the roots with the view."""
        for attempt in range(4):
            if attempt >= 2 or not await run.key(COUNTRY_KEY):
                await run.click(PLAYER_SHIELD, "herb kraju")
            roots = await self._roots(run)
            if COUNTRYVIEW not in roots:
                await run.wait(WAIT_SHORT)
                roots = await self._roots(run)
            if COUNTRYVIEW in roots:
                return roots
        raise _Fail("Nie otworzył się widok kraju.", "countryview not shown after F1 and the shield, twice each")

    async def _drawn(self, run: _Run, window: str, tries: int = 1) -> bool:
        """The window's root is in the tree and says visible (right after this run opened it)."""
        for attempt in range(tries):
            if await run.tree(window, depth=0):
                return True
            if attempt + 1 < tries:
                await run.wait(WAIT_SHORT)
        return False

    async def _switch_tab(self, run: _Run, tab: str, check: bool = True) -> bool:
        """Another tab of the open country view: its key (~0.12 s), the tab button when there is no key
        or the key did not take. Raises _Fail when the view does not show. ``check`` False: a key press
        is not checked here (the caller's read polls and falls back to the tab button, ``_on_tab``);
        returns True then."""
        view = VIEWS[tab]
        key = TAB_KEYS.get(tab)
        if key is not None and await run.key(key):
            if not check:
                return True
            if await self._drawn(run, view, tries=2):
                return False
        await self._click_tab(run, tab)
        return False

    async def _click_tab(self, run: _Run, tab: str) -> None:
        await run.click(TAB.format(TAB_BUTTONS.get(tab, tab)), f"zakładka {TABS_PL[tab]}")
        await run.wait(WAIT_SHORT)
        if not await self._drawn(run, VIEWS[tab], tries=POLL_TRIES):
            raise _Fail(f"Nie otworzył się widok kraju (zakładka {TABS_PL[tab]}).", f"{VIEWS[tab]} not shown")

    async def _open_tab(self, run: _Run, tab: str, check: bool = True) -> dict[str, dict[str, Any]]:
        """The player's country view on one tab: kept open by the previous step, else opened with F1;
        the tab by its key. Returns the top-level windows read on the way (for ``_fast``); with
        ``check`` False a tab key press is left unchecked (``_on_tab``)."""
        run.unchecked_tab = None
        roots = await self._roots(run)
        if COUNTRYVIEW in roots and not await self._country_drawn(run, roots):
            roots = {name: node for name, node in roots.items() if name not in COUNTRY_VIEWS}
        if COUNTRYVIEW not in roots:
            roots = await self._show_country(run)
        if VIEWS[tab] not in roots and await self._switch_tab(run, tab, check):
            run.unchecked_tab = tab
        return roots

    async def _on_tab(self, run: _Run, tab: str, read: Callable[[], Awaitable[Any]]) -> tuple[dict[str, dict[str, Any]], Any]:
        """Opens the country view on a tab and reads it with ``read`` (which polls and raises _Fail when
        the view is not there). A tab key press is checked by that read itself (saves ~0.4 s); when it
        did not take, the tab button and one more read."""
        roots = await self._open_tab(run, tab, check=False)
        try:
            return roots, await read()
        except _RegistryBroken:
            raise
        except _Fail:
            if run.unchecked_tab != tab:
                raise
        run.unchecked_tab = None
        await self._click_tab(run, tab)
        return roots, await read()

    async def _fast(self, run: _Run, roots: Mapping[str, Any], *extra: str) -> bool:
        """Clicks may go by point (``_Run.tap``): the game is paused (no news popup or event can show up) and
        nothing but the HUD, the country views and ``extra`` is up (nothing covers our widgets)."""
        allowed = set(ui_reader.ALWAYS_SHOWN) | COUNTRY_VIEWS | {TOOLTIP.lower()} | {e.lower() for e in extra}
        for name, node in roots.items():
            if name == DIPLO_ICON and self._in_top_band(node):
                continue
            if not (name in allowed or ui_reader.is_orphan(name) or ui_reader.is_map_icon(name)):
                return False
        state = await run.call("tongs_state")
        return state.get("ok") is True and state.get("paused") is True

    @staticmethod
    def _in_top_band(node: Mapping[str, Any]) -> bool:
        rect = node.get("rect") if isinstance(node, Mapping) else None
        if not isinstance(rect, Mapping):
            return False
        y, h = rect.get("y"), rect.get("h", rect.get("height"))
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (y, h)):
            return False
        return 0 <= y and y + h <= DIPLO_ICON_BOTTOM

    async def _leave_country(self, run: _Run, view: str | None, keep_open: bool,
                             windows: Iterable[str] = COURT_WINDOWS) -> list[str]:
        """The end of a successful step that opened the country view on ``view``: keep it for the next
        step (keep_open), else close it with F1 (the tab's close button when F1 did not take), else the
        slow family close of ``windows``. Returns what stays open."""
        if keep_open and view is not None:
            self.kept = (view, time.monotonic())
            return []
        self.kept = None
        if view is not None:
            run.cleanup = True
            try:
                if await run.key(COUNTRY_KEY) and COUNTRYVIEW not in await self._roots(run):
                    return []
                answer = await run.click(f"{view}/close_button", "zamknij", soft=True, retry=False)
                if answer.get("ok") is True and COUNTRYVIEW not in await self._roots(run):
                    return []
            except _Fail as f:  # the step itself is done: a view that would not close is no failure of it
                run.trace.append(f"closing the country view: {f.detail or f.message_pl}")
        return await self._close_views(run, windows)

    async def _close_views(self, run: _Run, windows: Iterable[str] | None = None) -> list[str]:
        """Best effort: cancels dialogs, closes the given (or all family) windows. Returns what stays."""
        run.cleanup = True
        self.kept = None
        await self._cancel(run)
        try:
            return await self._close_family(run, set(windows) if windows is not None else None,
                                             allow_escape=False)
        except _Fail as f:
            run.trace.append(f"cleanup stopped: {f.detail or f.message_pl}")
            return [CLEANUP_UNKNOWN]  # not "all closed": what stays open is not known

    @staticmethod
    def _is_family(name: str) -> bool:
        base = _wbase(name)
        low = base.lower()
        return (base in DIALOGS or _is_popup(base) or low == COUNTRYVIEW or low in OVERLAYS
                or (low.startswith("country") and low.endswith("view"))
                or low in (PROVINCEVIEW, SINGLE_UNIT, MULTI_UNIT, MACRO))

    # ---- news popups

    async def _popup_text(self, run: _Run, window: str) -> str:
        """Header / Line1..Line4 of a news popup, in the game's words."""
        nodes = await run.tree(window, depth=4, every=True)
        parts = []
        for key in POPUP_TEXTS:
            node = _named(nodes, key)
            if _text(node):
                parts.append(_text(node))
        return " / ".join(parts) or f"(okno {window} bez tekstu)"

    async def _close_popup(self, run: _Run, window: str) -> bool:
        """OK of a news popup (AgreeButton, else CenterOK); never its DeclineButton ("Go to")."""
        for button in POPUP_OK_BUTTONS:
            answer = await run.click(f"{window}/{button}", "OK w wiadomości", soft=True, retry=False)
            if answer.get("ok") is True:
                return True
            if answer.get("error") not in ("not_found", "not_visible"):
                return False
        return False

    async def _close_popups(self, run: _Run) -> list[str]:
        """Closes the news popups one by one, reading each first; their texts go to ``run.news``
        (and are returned). Best effort: a popup that will not close is left as it is."""
        closed: list[str] = []
        failed: set[str] = set()
        for _ in range(MAX_POPUPS):
            popups = [w for w in await run.windows(_is_popup) if w not in failed]
            if not popups:
                break
            window = popups[0]
            text = await self._popup_text(run, window)
            if await self._close_popup(run, window):
                closed.append(text)
                run.news.append(text)
                failed.clear()  # the others may be indexed anew
                await run.wait(WAIT_OPEN)
            else:
                failed.add(window)
        return closed

    async def _close_one(self, run: _Run, window: str) -> bool:
        """Clicks the window's own close (or cancel) button. False when it has none."""
        base = _wbase(window)
        if _is_popup(base):
            text = await self._popup_text(run, window)
            if not await self._close_popup(run, window):
                return False
            run.news.append(text)
            return True
        if base in DIALOGS:
            answer = await run.click(f"{window}/DeclineButton", "Anuluj", soft=True)
            return answer.get("ok") is True
        if base in (SINGLE_UNIT, MULTI_UNIT):
            # Panele jednostek nie mają close_button; zaznaczenie zdejmuje X przy „N Armies”
            # (multi_unitpanel/deselect_all, zmierzone na żywo 2026-12-10).
            answer = await run.click(UNIT_DESELECT, "odznacz jednostki", soft=True, retry=False)
            if answer.get("ok") is True:
                return True
        answer = await run.click(f"{window}/close_button", "zamknij", soft=True, retry=False)
        if answer.get("ok") is True:
            return True
        if answer.get("error") not in ("not_found", "not_visible"):
            return False
        buttons = [m for m in await run.find(f"{window}//*close*", limit=20)
                   if str(m.get("type", "button")).lower() == "button" and _enabled(m) and m.get("path")]
        buttons.sort(key=lambda m: len(str(m["path"])))
        for button in buttons[:1]:
            answer = await run.click(str(button["path"]), "zamknij", soft=True, retry=False)
            return answer.get("ok") is True
        return False

    async def _close_family(self, run: _Run, only: set[str] | None, allow_escape: bool,
                            shown: list[str] | None = None) -> list[str]:
        """``shown``: the windows on screen, when the caller has just read them (saves a read)."""
        def wanted(name: str) -> bool:
            return (self._is_family(name) if only is None else _wbase(name) in only) and name != GAME_MENU

        def ours(name: str) -> bool:  # what this close looks at; other windows are not probed
            return wanted(name) or name == GAME_MENU or _is_popup(name)

        open_now = [w for w in (await run.windows(ours) if shown is None else shown) if wanted(w)]
        if any(_is_popup(w) for w in open_now):
            # first: news popups sit over the map centre and may cover other windows' buttons
            await self._close_popups(run)
            open_now = [w for w in open_now if not _is_popup(w)]
        no_button: set[str] = set()
        # dialogs first, then the sub views (their close button closes countryview too), then the rest
        order = sorted(open_now, key=lambda w: (_wbase(w) not in DIALOGS, _wbase(w).lower() not in OVERLAYS,
                                                _wbase(w).lower() == COUNTRYVIEW))
        country_open = any(_wbase(w).lower() == COUNTRYVIEW for w in open_now)
        country_gone = False
        for n, window in enumerate(order):
            if window in no_button:
                continue
            is_country = _wbase(window).lower() in COUNTRY_VIEWS
            if is_country and country_gone:
                continue
            if is_country and country_open:
                # F1 (~0.12 s) closes the country view with its tab; only when it is known open (else
                # F1 opens it). The depth-0 tree drops a closed country view at once (measured).
                country_open = False
                if await run.key(COUNTRY_KEY) and COUNTRYVIEW not in await self._roots(run):
                    country_gone = True
                    continue
            if n and not await run.has(window):
                continue  # closed together with an earlier one (the first one was just read on screen)
            if await self._close_one(run, window):
                await run.wait(WAIT_OPEN)
            else:
                no_button.add(window)
        remaining = await run.windows(ours)
        if allow_escape:
            # never Escape for a popup: what Escape does there is not measured
            stuck = [w for w in remaining if (wanted(w) and w in no_button and not _is_popup(w)) or w == GAME_MENU]
            if stuck:
                await run.call("tongs_key", {"name": "escape"})  # once, never twice
                await run.wait(WAIT_OPEN)
                remaining = await run.windows(ours)
        return [w for w in remaining if wanted(w) or w == GAME_MENU]

    # ================================================================ advisors

    async def _court(self, run: _Run) -> _Court:
        """The court's three slots and whether a candidate list is open, from one all=true read
        (polled briefly while the view is still being shown)."""
        nodes: list[dict[str, Any]] = []
        for attempt in range(POLL_TRIES):
            nodes = await run.tree(COURT, depth=3, every=True)
            if nodes:
                break
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_SHORT)
        court = _Court()
        for item in _walk(nodes):
            if _base(item) != "countrycourtview_abilitylistitem":
                continue
            m = re.search(r"\[(\d+)\]$", str(item.get("path") or ""))
            n = int(m.group(1)) if m else len(court.names) + 1
            court.names.setdefault(n, _text(_child(item, "advisor_name")))
            button = _child(item, "advisor_button")
            if button is not None and button.get("path"):
                court.buttons.setdefault(n, (str(button["path"]), _point(button)))
        select = _named(nodes, "court_select")
        back = _named(nodes, "back_button")
        court.select_open = select is not None and _visible(select) and back is not None and _visible(back)
        court.back_point = _point(back)
        if not court.names:
            raise _Fail("Nie widzę miejsc na doradców w widoku dworu.", "no countrycourtview_abilitylistitem")
        return court

    async def _open_court(self, run: _Run) -> tuple[_Court, bool, float | None]:
        """The court on screen with its slots (not a candidate list) and the gold read meanwhile;
        (court, fast, gold) — fast: clicks by point are safe (``_fast``)."""
        got = await asyncio.gather(self._on_tab(run, "court", lambda: self._court(run)), self._gold(run),
                                   return_exceptions=True)  # both end before an error goes on
        for result in got:
            if isinstance(result, BaseException):
                raise result
        (roots, court), gold = got
        fast = await self._fast(run, roots)  # a dialog already up (not ours) means the slow, checked path
        if court.select_open:  # a candidate list left open: back to the slots
            court = await self._court_back(run, court, fast)
        return court, fast, gold

    async def _court_back(self, run: _Run, court: _Court | None, fast: bool) -> _Court:
        """Back from a candidate list to the slots. ``court`` None: Back's point is read here, only when
        ``fast`` needs it (a widget click finds the button itself)."""
        if court is None and fast:
            court = await self._court(run)
        await run.tap(COURT_BACK, court.back_point if court is not None else None, "powrót do listy doradców", fast=fast)
        await run.wait(WAIT_SHORT)
        return await self._court(run)

    async def _open_slot(self, run: _Run, n: int, slot_gen: str, court: _Court, fast: bool) -> list[Candidate]:
        path, point = court.buttons.get(n, (SLOT_ITEM.format(n=n) + "/advisor_button", None))
        await run.tap(path, point, f"miejsce doradcy {slot_gen}", fast=fast)
        for attempt in range(POLL_TRIES):
            candidates = await self._read_candidates(run)
            if candidates:
                return candidates
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_OPEN)
        if await run.has(COURT_BACK):
            return []  # the list is open, the pool is empty
        raise _Fail("Nie otworzyła się lista kandydatów na doradcę.", "court_select not shown")

    async def _read_candidates(self, run: _Run) -> list[Candidate]:
        nodes = await run.tree(COURT_SELECT_LIST, depth=5)
        entries = [n for n in _walk(nodes) if _base(n) == "advisor_selection_entry" and _visible(n)]
        result = []
        for i, entry in enumerate(entries, 1):
            button = _child(entry, "advisor_button")
            result.append(Candidate(
                index=i,
                name=_text(_child(entry, "name")),
                skill=_text(_child(entry, "skill_value")),
                effect=_text(_child(entry, "effect")),
                price=parse_number(_text(_child(entry, "purchase_cost"))),
                monthly=parse_number(_text(_child(entry, "value"))),
                age=_text(_child(entry, "desc")),
                home=_text(_child(entry, "home")),
                enabled=_enabled(button),
                button=str(button["path"]) if button and button.get("path") else None,
                point=_point(button),
            ))
        return result

    async def _gold(self, run: _Run) -> float | None:
        return parse_number(await run.text(TOPBAR_GOLD))

    async def _dialog(self, run: _Run, dialog: str) -> tuple[str, str, float] | None:
        """(title, description, monotonic time the read that found it began) of a dialog showing up after
        this run's click, polled briefly; None when it does not show."""
        for attempt in range(POLL_TRIES):
            started = time.monotonic()  # the dialog was up by the time this read was served
            nodes = await run.tree(dialog, depth=4, every=True)
            if nodes:
                return _any_text(_named(nodes, "title")), _any_text(_named(nodes, "description")), started
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_SHORT)
        return None

    async def _court_until(self, run: _Run, n: int, name: str) -> _Court:
        """Re-reads the court until slot n shows ``name`` (a few short tries); the last read."""
        court = await self._court(run)
        for _ in range(POLL_TRIES - 1):
            if _norm(court.names.get(n)) == _norm(name):
                break
            await run.wait(WAIT_SHORT)
            court = await self._court(run)
        return court

    async def _hire_one(self, run: _Run, n: int, pick: Candidate, candidates: list[Candidate], fast: bool,
                        facts: list[str]) -> _Court:
        """Picks the candidate on the open list, agrees only when the confirmation names them and returns the
        court read back. Raises _Fail."""
        if not pick.enabled or not pick.button:
            raise _Fail(f"Nie mogę zatrudnić doradcy {pick.name}: gra nie pozwala.", "advisor_button disabled")
        run.picks(CONFIRM)
        await run.tap(pick.button, pick.point, f"kandydat {pick.name}", fast=fast)
        shown = await self._dialog(run, CONFIRM)
        if shown is None:
            raise _Fail("Po wyborze kandydata nie pojawiło się okno potwierdzenia.", "DefaultConfirm not shown")
        run.picked = False
        title, desc, seen_at = shown
        facts.append(f"Okno potwierdzenia: „{title}”: {desc}")
        if not says(desc, pick.name, [c.name for c in candidates]):
            raise _Fail("Okno potwierdzenia dotyczyło kogoś innego.",
                        f"expected {pick.name!r} in {desc!r}")
        await run.confirm(CONFIRM, "Ok w oknie potwierdzenia", "Okno potwierdzenia nie zamknęło się po kliknięciu Ok.",
                          expect=desc, seen_at=seen_at)
        court = await self._court_until(run, n, pick.name)
        if _norm(court.names.get(n)) == _norm(pick.name):
            run.took()
        return court

    @staticmethod
    def _skill(candidate: Candidate) -> int:
        value = parse_number(candidate.skill)
        return int(value) if value is not None else 0

    @classmethod
    def _best_candidate(cls, candidates: list[Candidate], gold: float | None,
                        max_skill: int | None) -> tuple[Candidate | None, str]:
        """The rule of game_advisors_fill: the highest skill we can afford (within max_skill); at equal
        skill the lower hiring price, then the lower monthly cost. (None, why) when nobody fits."""
        pool = [c for c in candidates if c.button]
        if not pool:
            return None, "lista kandydatów jest pusta"
        fits = [c for c in pool if max_skill is None or cls._skill(c) <= max_skill]
        if not fits:
            return None, f"żaden kandydat nie ma umiejętności co najwyżej {max_skill}"
        priced = [c for c in fits if gold is None or c.price is None or c.price <= gold]
        can = [c for c in priced if c.enabled]
        if not can:
            if priced:
                return None, "gra nie pozwala zatrudnić żadnego z kandydatów, na których nas stać"
            cheapest = min(fits, key=lambda c: c.price if c.price is not None else float("inf"))
            return None, (f"nie stać nas: najtańszy kandydat ({cheapest.name}) kosztuje {fmt(cheapest.price)} "
                          f"dukatów, a w skarbcu jest {fmt(gold)}")
        inf = float("inf")
        best = sorted(can, key=lambda c: (-cls._skill(c), c.price if c.price is not None else inf,
                                          c.monthly if c.monthly is not None else inf))[0]
        return best, ""

    async def advisors_fill(self, slots: list[str] | None, max_skill: int | None, keep_open: bool) -> ToolOutcome:
        wanted = [slot for slot in SLOTS if not slots or slot in slots]

        async def body(run: _Run) -> ToolOutcome:
            hired: list[tuple[str, Candidate]] = []
            notes: list[str] = []
            facts: list[str] = []
            problem: _Fail | None = None
            gold_before: float | None = None
            gold_after: float | None = None
            try:
                court, fast, gold_before = await self._open_court(run)
                gold = gold_before
                for slot in wanted:
                    n, _, slot_gen = SLOTS[slot]
                    who = court.names.get(n, "")
                    if not no_advisor(who):
                        notes.append(f"Miejsce doradcy {slot_gen} jest zajęte ({who}); nie ruszałem go.")
                        continue
                    if court.select_open:
                        court = await self._court_back(run, court, fast)
                    candidates = await self._open_slot(run, n, slot_gen, court, fast)
                    pick, why = self._best_candidate(candidates, gold, max_skill)
                    if pick is None:
                        notes.append(f"Doradcy {slot_gen} nie zatrudniłem: {why}.")
                        court = await self._court_back(run, None, fast)
                        continue
                    court = await self._hire_one(run, n, pick, candidates, fast, facts)
                    if _norm(court.names.get(n)) != _norm(pick.name):
                        raise _Fail(f"Potwierdziłem zatrudnienie {pick.name}, ale miejsce doradcy {slot_gen} "
                                    "tego nie pokazuje.", f"slot {n}: {court.names.get(n)!r}")
                    hired.append((slot, pick))
                    if gold is not None and pick.price is not None:
                        gold -= pick.price
                gold_after = await self._gold(run) if hired else gold_before  # nothing bought: no re-read
            except _RegistryBroken:
                raise
            except _Fail as f:
                problem = f
            if problem is not None:
                remaining = await self._close_views(run, COURT_WINDOWS)
            else:
                remaining = await self._leave_country(run, COURT, keep_open)
            lines = []
            for slot, c in hired:
                lines.append(f"Zatrudniłem doradcę {SLOTS[slot][2]}: {c.line(None).split('. ', 1)[1]}.")
            if not hired:
                lines.append("Nie zatrudniłem żadnego doradcy.")
            lines += notes
            if hired:
                lines.append(f"Skarbiec: {fmt(gold_before)} → {fmt(gold_after)} dukatów.")
            elif gold_before is not None:
                lines.append(f"Skarbiec: {fmt(gold_before)} dukatów.")
            if problem is not None:
                lines.append(f"NIE UDAŁO SIĘ dokończyć: {problem.message_pl}")
                if problem.detail:
                    lines.append(f"Szczegóły techniczne: {problem.detail}")
                if not hired:
                    return _failure(problem.message_pl, problem.detail, run, facts)
            if keep_open and problem is None:
                lines.append("Widok dworu zostawiłem otwarty (zamknij przez game_close_windows, chyba że gracz ma w nim kliknąć).")
            else:
                lines.append("Widok dworu zamknąłem." if not remaining else f"Zostały otwarte okna: {', '.join(remaining)}.")
            if not hired:
                return _outcome(lines, "Sprawdziłem doradców: nikogo nie zatrudniłem")
            who = ", ".join(f"{c.name} ({slot.upper()}, {ducats(round(c.price)) if c.price is not None else 'cena nieznana'})"
                            for slot, c in hired)
            return _outcome(lines, f"Zatrudniłem doradców: {who}")

        return await self._guarded(CAP_ADVISORS_FILL, body, acts=True)

    async def open_view(self, view: str) -> ToolOutcome:
        """One tab of the country view, left open for reading (``keep_open`` of the next steps applies)."""
        window = VIEWS[view]

        async def body(run: _Run) -> ToolOutcome:
            await self._open_tab(run, view)
            self.kept = (window, time.monotonic())
            return _outcome([f"Otworzyłem zakładkę {TABS_PL[view]}. Okno do odczytu: {window}."],
                            f"Otworzyłem zakładkę {TABS_PL[view]}")

        return await self._guarded(CAP_ADVISOR, body)

    async def advisor_candidates(self, slot: str, keep_open: bool = False) -> ToolOutcome:
        n, _, slot_gen = SLOTS[slot]

        async def body(run: _Run) -> ToolOutcome:
            ok = False
            try:
                court, fast, gold = await self._open_court(run)
                occupant = court.names.get(n)
                candidates = await self._open_slot(run, n, slot_gen, court, fast)
                if keep_open:
                    await self._court_back(run, None, fast)
                ok = True
            finally:
                if ok:
                    remaining = await self._leave_country(run, COURT, keep_open)
                else:
                    remaining = await self._close_views(run, COURT_WINDOWS)
            now = "brak" if no_advisor(occupant) else occupant
            self.seen.gold = gold
            self.seen.advisors[slot] = ("" if no_advisor(occupant) else occupant, candidates)
            lines = [
                f"Kandydaci na doradcę {slot_gen} (miejsce {n}, about: advisor:{slot}). Obecnie na tym miejscu: {now}. "
                f"Skarbiec: {fmt(gold)} dukatów.",
            ]
            if candidates:
                lines += [c.line(gold) for c in candidates]
            else:
                lines.append("Brak kandydatów na liście.")
            if now != "brak":
                lines.append(f"Zatrudnienie kogoś na to miejsce zastąpi doradcę {now}.")
            if keep_open:
                lines.append("Widok dworu zostawiłem otwarty.")
            else:
                lines.append("Widok dworu zamknąłem." if not remaining else f"Zostały otwarte okna: {', '.join(remaining)}.")
            return _outcome(lines, f"Sprawdziłem kandydatów na doradcę {slot_gen}")

        return await self._guarded(CAP_ADVISOR, body)

    async def advisor_hire(self, slot: str, candidate: int | None = None, name: str | None = None,
                           keep_open: bool = False, expect: Mapping[str, str] | None = None) -> ToolOutcome:
        n, _, slot_gen = SLOTS[slot]
        if candidate is None and not (name or "").strip():
            return _failure("Podaj kandydata: imię albo numer z listy kandydatów.", "name or candidate required", None)

        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            gold_before: float | None = None
            try:
                court, fast, gold_before = await self._open_court(run)
                occupant_before = court.names.get(n)
                occupied = not no_advisor(occupant_before)
                if expect is not None and fold(occupant_before if occupied else "") != fold(expect["occupant"]):
                    raise _moved_on(f"na miejscu doradcy {slot_gen} jest teraz {occupant_before}" if occupied
                                    else f"miejsce doradcy {slot_gen} jest teraz wolne", f"slot {n}: {occupant_before!r}")
                candidates = await self._open_slot(run, n, slot_gen, court, fast)
                pick = self._agreed_candidate(candidates, name or "", expect) if expect is not None else \
                    self._pick_candidate(candidates, candidate, name)
                if not pick.enabled or not pick.button:
                    reason = ""
                    if pick.price is not None and gold_before is not None and pick.price > gold_before:
                        reason = f"kosztuje {fmt(pick.price)} dukatów, a w skarbcu jest {fmt(gold_before)}"
                    else:
                        raise _not_allowed(f"Gra nie pozwala teraz zatrudnić doradcy {pick.name}",
                                           await run.tooltip_at(pick.point), facts, "advisor_button disabled")
                    raise _Fail(f"Nie mogę zatrudnić doradcy {pick.name}: {reason}.", "advisor_button disabled")
                court = await self._hire_one(run, n, pick, candidates, fast, facts)
                occupant_after = court.names.get(n)
                gold_after = await self._extra(self._gold(run))
            except _Fail as f:
                await self._close_views(run, COURT_WINDOWS)
                return _failure(f.message_pl, f.detail, run, facts)
            remaining = await self._leave_country(run, COURT, keep_open)
            hired = _norm(occupant_after) == _norm(pick.name) and bool(pick.name)
            paid = gold_before is not None and gold_after is not None and gold_after < gold_before
            facts += [
                f"Kandydat: {pick.line(gold_before)}",
                f"Skarbiec: {fmt(gold_before)} → {fmt(gold_after)} dukatów.",
                f"Doradca na miejscu {n}: {occupant_before or '?'} → {occupant_after or '?'}.",
            ]
            if occupied:
                facts.append(f"Miejsce było zajęte: nowy doradca zastąpił doradcę {occupant_before}.")
            if keep_open:
                facts.append("Widok dworu zostawiłem otwarty.")
            else:
                facts.append("Widok dworu zamknąłem." if not remaining else f"Zostały otwarte okna: {', '.join(remaining)}.")
            if not hired and not paid:
                return _failure("Potwierdziłem zatrudnienie, ale gra nie pokazuje nowego doradcy ani wydanego złota.",
                                "no change after Ok", run, facts)
            cost = f" ({ducats(round(pick.price))})" if pick.price is not None else ""
            summary = f"Zatrudniłem doradcę: {pick.name}{cost}"
            if occupied:
                summary += f", zastąpił: {occupant_before}"
            head = f"Zatrudniłem doradcę {slot_gen}: {pick.name}."
            if not hired:
                head = summary = f"Zapłaciłem za doradcę {pick.name}, ale nie widzę go jeszcze na jego miejscu."
            return _outcome([head] + facts, summary)

        return await self._guarded(CAP_ADVISOR, body, acts=True)

    @staticmethod
    def _agreed_candidate(candidates: list[Candidate], name: str, expect: Mapping[str, str]) -> Candidate:
        """The person the player agreed to: the full name, the same skill and effect, not dearer. Raises _Fail."""
        found = [c for c in candidates if fold(c.name) == fold(name)]
        if len(found) != 1:
            raise _moved_on(f"na liście kandydatów nie ma już doradcy {name}", f"candidates: {[c.name for c in candidates]}")
        pick = found[0]
        if (fold(pick.skill), fold(pick.effect)) != (fold(expect["skill"]), fold(expect["effect"])):
            raise _moved_on(f"{pick.name} ma teraz inną umiejętność albo inny efekt", f"{pick.skill} {pick.effect}")
        for now, key, slack, what in ((pick.price, "price", PRICE_SLACK, "{} kosztuje teraz {}, a nie {}"),
                                      (pick.monthly, "monthly", PAY_SLACK, "{} bierze teraz co miesiąc {}, a nie {}")):
            shown = parse_number(expect[key])
            if shown is not None and (now is None or now > shown + slack):
                price = ducats(now) if now is not None else "nie wiadomo ile"
                raise _moved_on(what.format(pick.name, price, ducats(shown)), f"{key} {now}")
        return pick

    @staticmethod
    def _pick_candidate(candidates: list[Candidate], index: int | None, name: str | None) -> Candidate:
        names = ", ".join(f"{c.index}. {c.name}" for c in candidates) or "brak"
        if not candidates:
            raise _Fail("Na liście nie ma żadnego kandydata na doradcę.", "empty candidate list")
        if name and name.strip():
            wanted = _norm(name)
            exact = [c for c in candidates if _norm(c.name) == wanted]
            if len(exact) == 1:
                return exact[0]
            partial = exact or [c for c in candidates if wanted in _norm(c.name)]
            if len(partial) == 1:
                return partial[0]
            if len(partial) > 1:
                raise _Fail(f"Kilku kandydatów pasuje do „{name}”: podaj numer.", f"candidates: {names}")
            raise _Fail(f"Nie ma kandydata „{name}” na liście.", f"candidates: {names}")
        assert index is not None
        if not 1 <= index <= len(candidates):
            raise _Fail(f"Nie ma kandydata nr {index}; na liście jest {len(candidates)}.", f"candidates: {names}")
        return candidates[index - 1]

    # ================================================================ diplomacy

    async def _open_diplomacy(self, run: _Run, capital: int) -> None:
        # Always through the target's capital: an already open province view may belong to another
        # country (its Diplomacy button would aim the action at the wrong one).
        answer = await run.call("tongs_province_open", {"province_id": capital})
        if answer.get("ok") is not True:
            raise _Fail("Nie mogłem otworzyć stolicy tego kraju.", f"province_open {capital}: {_error_of(answer)}")
        await run.wait(WAIT_OPEN)
        if not await self._click_diplomacy_button(run):
            raise _Fail("Nie otworzył się widok dyplomacji z tym krajem.", "countrydiplomacyview not shown")

    async def _click_diplomacy_button(self, run: _Run) -> bool:
        await run.click(DIPLO_BUTTON, "przycisk Dyplomacja")
        await run.wait(WAIT_OPEN)
        return await run.await_shown(DIPLOMACY)

    async def _read_actions(self, run: _Run) -> tuple[list[_Entry], list[_Entry]]:
        actions: list[_Entry] = []
        categories: list[_Entry] = []
        for node in _walk(await run.tree(DIPLO_LIST, depth=4)):
            kind = _base(node)
            if kind not in ("diploactionentry", "diploactionentry_category") or not _visible(node):
                continue
            button = _child(node, "button_diploaction") or node
            text = _text(button) or _any_text(node)
            path = button.get("path")
            if not text or not path:
                continue
            entry = _Entry(text, str(path), _enabled(button), _point(button))
            (actions if kind == "diploactionentry" else categories).append(entry)
        return actions, categories

    @staticmethod
    def _match_action(actions: list[_Entry], action: str) -> _Entry | None:
        wanted = _norm(action)
        for test in (lambda t: t == wanted, lambda t: t.startswith(wanted), lambda t: wanted in t):
            found = [a for a in actions if test(_norm(a.text))]
            if found:
                return found[0]
        return None

    async def _find_action(self, run: _Run, action: str, capital: int) -> _Entry:
        actions, categories = await self._read_actions(run)
        seen = {a.text for a in actions}
        found = self._match_action(actions, action)
        tried: set[str] = set()
        reopened = False
        while found is None:
            category = next((c for c in categories if _norm(c.text) not in tried), None)
            if category is None:
                break
            tried.add(_norm(category.text))
            await run.click(category.path, f"kategoria {category.text}", soft=True)
            await run.wait(WAIT_SHORT)
            if not await run.has(DIPLOMACY):
                # measured once: a category click closed the whole view; reopen and retry once
                if reopened:
                    raise _Fail("Widok dyplomacji zamyka się przy rozwijaniu kategorii.", "diplomacy view closed twice")
                reopened = True
                await self._open_diplomacy(run, capital)
                _, categories = await self._read_actions(run)
                again = next((c for c in categories if _norm(c.text) == _norm(category.text)), None)
                if again is not None:
                    await run.click(again.path, f"kategoria {again.text}", soft=True)
                    await run.wait(WAIT_SHORT)
                if not await run.has(DIPLOMACY):
                    raise _Fail("Widok dyplomacji zamyka się przy rozwijaniu kategorii.", "diplomacy view closed twice")
            actions, categories = await self._read_actions(run)
            seen |= {a.text for a in actions}
            found = self._match_action(actions, action)
        if found is None:
            listed = ", ".join(sorted(seen)) or "brak"
            raise _Fail(f"Nie znalazłem akcji „{action}” w dyplomacji.", f"visible actions: {listed}")
        return found

    async def _diplomats(self, run: _Run) -> tuple[str | None, tuple[int, int] | None]:
        text = await run.text(TOPBAR_DIPLOMATS)
        return text, parse_ratio(text)

    async def diplomatic_action(self, tag: str, action: str, confirm: bool = True) -> ToolOutcome:
        tag = tag.upper()
        country_pl = self._country(tag)

        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            player = await run.call("tongs_player")
            if player.get("ok") is True and str(player.get("tag") or "").upper() == tag:
                raise _Fail("To nasz własny kraj: dyplomacja dotyczy innych krajów.", f"player tag {tag}")
            country = await run.call("tongs_country", {"tag": tag})
            if country.get("ok") is not True:
                raise _Fail(f"Gra nie zna kraju {tag}.", f"tongs_country: {_error_of(country)}")
            if country.get("exists") is False:
                raise _Fail(f"Kraj {country_pl} już nie istnieje.", "exists: false")
            capital = country.get("capital")
            if not isinstance(capital, int):
                raise _Fail(f"Kraj {country_pl} nie ma stolicy, więc nie otworzę jego dyplomacji.", f"capital {capital!r}")
            dip_text, dip_before = await self._diplomats(run)
            leave_open = False
            try:
                await self._open_diplomacy(run, capital)
                entry = await self._find_action(run, action, capital)
                if not entry.enabled:
                    tip = await run.tooltip_at(entry.point)
                    reason = f": {tip}" if tip else " (gra nie podała powodu)"
                    raise _Fail(f"Akcja „{entry.text}” wobec: {country_pl} jest teraz niedostępna{reason}",
                                "button_diploaction disabled")
                run.dialog = DIPLO_DIALOG
                await run.click(entry.path, f"akcja {entry.text}")
                await run.wait(WAIT_OPEN)
                if not await run.await_shown(DIPLO_DIALOG):
                    dip_now, dip_after = await self._diplomats(run)
                    windows = await run.windows()
                    facts.append(f"Dyplomaci: {dip_text or '?'} → {dip_now or '?'}.")
                    facts.append(f"Otwarte okna: {', '.join(windows) or 'brak'}.")
                    if dip_before and dip_after and dip_after[0] < dip_before[0]:
                        await self._close_views(run, DIPLO_WINDOWS)
                        return _outcome([f"Akcja „{entry.text}” wobec: {country_pl} poszła bez okna potwierdzenia."]
                                        + facts, self._action_summary(entry.text, country_pl, True))
                    leave_open = True
                    raise _Fail(f"Po kliknięciu akcji „{entry.text}” nie pojawiło się zwykłe okno potwierdzenia; "
                                "zostawiłem okna jak są.", "DefaultDiplomacyDialog not shown")
                dialog = await run.tree(DIPLO_DIALOG, depth=4, every=True)
                title = _any_text(_named(dialog, "title"))
                desc = _any_text(_named(dialog, "description"))
                agree = _named(dialog, "agreebutton")
                facts.append(f"Okno dyplomacji: „{title}”: {desc}")
                if not confirm:
                    await run.click(f"{DIPLO_DIALOG}/DeclineButton", "Anuluj", soft=True)
                    await run.wait(WAIT_SHORT)
                    remaining = await self._close_views(run, DIPLO_WINDOWS)
                    lines = [f"Tylko sprawdziłem akcję „{entry.text}” wobec: {country_pl}; anulowałem ją."] + facts
                    if remaining:
                        lines.append(f"Zostały otwarte okna: {', '.join(remaining)}.")
                    return _outcome(lines, f"Sprawdziłem akcję dyplomatyczną: {self._action_pl(entry.text, country_pl)} (nie wysłałem)")
                if agree is not None and not _enabled(agree):
                    tip = await run.tooltip_at(_point(agree))
                    raise _Fail(f"Gra nie pozwala potwierdzić akcji „{entry.text}”" + (f": {tip}" if tip else "."),
                                "AgreeButton disabled")
                await run.confirm(DIPLO_DIALOG, "Potwierdź", "Okno dyplomacji nie zamknęło się po potwierdzeniu.",
                                  expect=desc)
                dip_now, dip_after = await self._diplomats(run)
            except _Fail as f:
                if not leave_open:
                    await self._close_views(run, DIPLO_WINDOWS)
                return _failure(f.message_pl, f.detail, run, facts)
            remaining = await self._close_views(run, DIPLO_WINDOWS)
            used = bool(dip_before and dip_after and dip_after[0] < dip_before[0])
            facts.append(f"Dyplomaci: {dip_text or '?'} → {dip_now or '?'}"
                         + (" (dyplomata wysłany)." if used else " (bez zmiany liczby wolnych dyplomatów)."))
            facts.append("Widok dyplomacji zamknąłem." if not remaining else f"Zostały otwarte okna: {', '.join(remaining)}.")
            head = f"Potwierdziłem akcję „{entry.text}” wobec: {country_pl}."
            return _outcome([head] + facts, self._action_summary(entry.text, country_pl, used))

        return await self._guarded(CAP_DIPLOMACY, body, acts=True)

    @staticmethod
    def _action_pl(action: str, country_pl: str) -> str:
        template = ACTIONS_PL.get(_norm(action))
        return template.format(c=country_pl) if template else f"„{action}” wobec: {country_pl}"

    def _action_summary(self, action: str, country_pl: str, diplomat_used: bool) -> str:
        what = self._action_pl(action, country_pl)
        return f"Wysłałem dyplomatę: {what}" if diplomat_used else f"Wykonałem akcję dyplomatyczną: {what}"

    # ================================================================ armies

    async def _units(self, run: _Run) -> list[dict[str, Any]]:
        answer = await run.call("tongs_units")
        if answer.get("ok") is not True:
            raise _Fail("Nie mogę odczytać listy armii.", f"tongs_units: {_error_of(answer)}")
        return [u for u in answer.get("units") or () if isinstance(u, dict)]

    @staticmethod
    def _match_unit(units: list[dict[str, Any]], army: str) -> dict[str, Any]:
        query = army.strip()
        by_id = [u for u in units if _same_id(u.get("id"), query)]
        if len(by_id) == 1:
            return by_id[0]
        wanted = _norm(query)
        exact = [u for u in units if _norm(u.get("name")) == wanted]
        found = exact or [u for u in units if wanted and wanted in _norm(u.get("name"))]
        if len(found) == 1:
            return found[0]
        listed = ", ".join(f"{u.get('name')} (id {u.get('id')})" for u in (found or units)[:12]) or "brak"
        if found:
            raise _Fail(f"Kilka armii pasuje do „{army}”: podaj id.", f"matches: {listed}")
        raise _Fail(f"Nie mam armii „{army}”.", f"units: {listed}")

    async def _unit_panel(self, run: _Run) -> bool:
        return await run.await_shown(SINGLE_UNIT, tries=2)

    async def _select_unit(self, run: _Run, unit: dict[str, Any], unique_name: bool) -> str:
        name = str(unit.get("name") or "")
        if unique_name and name:
            entries = await run.find(OUTLINER_NAMES, limit=300)
            same = [e for e in entries if _norm(_text(e)) == _norm(name) and e.get("path")]
            if len(same) == 1 and await run.has(SINGLE_UNIT):
                # The panel check below proves the selection only if the panel was closed before
                # (in game_armies_move it is always open for the previous army).
                if await self._close_one(run, SINGLE_UNIT):
                    await run.wait(WAIT_OPEN)
                if not await run.await_shown(SINGLE_UNIT, shown=False, tries=2):
                    same = []  # cannot prove it: select on the map, where the id is checked
            if len(same) == 1:
                standard = _parent(str(same[0]["path"])) + "/outliner_standard"
                answer = await run.click(standard, f"armia {name} na liście", soft=True, retry=False)
                if answer.get("ok") is True:
                    await run.wait(WAIT_OPEN)
                    if await self._unit_panel(run):
                        return "lista armii"
        location = unit.get("location")
        if not isinstance(location, int):
            raise _Fail(f"Nie mogę zaznaczyć armii {name}: nie wiem, gdzie stoi.", f"location {location!r}")
        with run.hold():  # camera jump, pointing at the icons and the click: one blocked-mouse sequence
            return await self._select_on_map(run, unit, name, location)

    async def _select_on_map(self, run: _Run, unit: dict[str, Any], name: str, location: int) -> str:
        where_pl = f"Nie mogłem pokazać prowincji, w której stoi {name}."
        cx, cy = await self._show(run, location, where_pl)
        regoto = popups = True
        centre, _ = await run.point_at(cx, cy)
        if centre is not None:
            if _covered_by_popup(centre):
                popups = False
                await self._close_popups(run)
            elif self._elsewhere(centre, location):
                regoto = False
                await self._show(run, location, where_pl)
        for _ in range(3):  # a pass, and a new one after closing popups or showing the province again
            again = False
            icons = [(p, m) for m in await run.find(UNIT_ICONS, limit=300) if (p := _point(m)) is not None]
            icons.sort(key=lambda pm: (pm[0][0] - cx) ** 2 + (pm[0][1] - cy) ** 2)
            for (x, y), _ in icons[:MAX_MAP_ICONS]:
                cursor, stolen = await run.point_at(x, y)
                if cursor is None:
                    continue
                if _covered_by_popup(cursor):
                    if popups:
                        popups, again = False, True
                        await self._close_popups(run)
                        break
                    continue
                under = cursor.get("unit")
                if isinstance(under, Mapping) and _same_id(under.get("id"), unit.get("id")):
                    clicked = await run.call("tongs_click_point", {"x": x, "y": y, "button": "left"})
                    if clicked.get("ok") is not True:
                        raise _Fail(f"Gra odmówiła kliknięcia w armię {name} na mapie.", _error_of(clicked))
                    await run.wait(WAIT_OPEN)
                    if await self._unit_panel(run):
                        return "mapa"
                    raise _Fail(f"Nie udało się zaznaczyć armii {name}.", "map click showed no unit panel")
                if stolen and regoto:
                    # the real mouse had the pointer: the camera may have scrolled, the icon points are old
                    regoto, again = False, True
                    await self._show(run, location, where_pl)
                    break
            if not again:
                break
        raise _Fail(f"Nie udało się zaznaczyć armii {name}.", "neither outliner nor map icon selected it")

    async def _show(self, run: _Run, province_id: int, message_pl: str) -> tuple[int, int]:
        """Centres the camera on a province with the pointer claimed for Tongs right before and right
        after the jump (a real mouse at the screen edge would scroll the camera away). Returns the
        window centre."""
        with run.hold():
            await run.claim()
            goto = await run.call("tongs_province_goto", {"province_id": province_id})
            if goto.get("ok") is not True:
                raise _Fail(message_pl, f"province_goto {province_id}: {_error_of(goto)}")
            centre = await run.claim()
            await run.wait(WAIT_OPEN)
            return centre

    @staticmethod
    def _elsewhere(cursor: Mapping[str, Any], province_id: int) -> bool:
        """The cursor shows a (map) province, and not this one: the camera is somewhere else."""
        province = cursor.get("province")
        pid = province.get("id") if isinstance(province, Mapping) else None
        return pid is not None and not _same_id(pid, province_id)

    @classmethod
    def _drifted(cls, cursor: Mapping[str, Any], province_id: int) -> bool:
        """The camera is not over the target: another province under the pointer, or no province
        at all (off the map) while the pointer is inside the window."""
        if cls._elsewhere(cursor, province_id):
            return True
        return cursor.get("province") is None and cursor.get("inside", True) is not False

    @staticmethod
    def _offsets() -> list[tuple[int, int]]:
        points = [(0, 0)]
        for r in (20, 40, 60):
            points += [(r, 0), (-r, 0), (0, r), (0, -r), (r, r), (-r, -r), (r, -r), (-r, r)]
        return points

    async def _order_move(self, run: _Run, target: int) -> str:
        with run.hold():  # camera jump, the points around the target and the right click: one sequence
            return await self._point_and_order(run, target)

    async def _point_and_order(self, run: _Run, target: int) -> str:
        message_pl = "Nie mogłem pokazać prowincji docelowej."
        cx, cy = await self._show(run, target, message_pl)
        width, height = await run.window_size()
        regoto = popups = True
        for _ in range(3):  # a pass, and a new one after closing popups or showing the target again
            again = False
            for dx, dy in self._offsets():
                x, y = cx + dx, cy + dy
                if not (0 <= x < width and 0 <= y < height):
                    continue
                cursor, stolen = await run.point_at(x, y)
                if cursor is None:
                    continue
                if _covered_by_popup(cursor):
                    if popups:
                        popups, again = False, True
                        await self._close_popups(run)
                        break
                    continue
                if regoto and (stolen or (dx, dy) == (0, 0)) and self._drifted(cursor, target):
                    # right after the jump the centre is the target; anything else means the camera drifted
                    regoto, again = False, True
                    await self._show(run, target, message_pl)
                    break
                province = cursor.get("province")
                if (isinstance(province, Mapping) and _same_id(province.get("id"), target)
                        and cursor.get("over_map") is True and cursor.get("unit") is None
                        and cursor.get("inside", True) is not False):
                    clicked = await run.call("tongs_click_point", {"x": x, "y": y, "button": "right"})
                    if clicked.get("ok") is not True:
                        raise _Fail("Gra odmówiła kliknięcia prawym przyciskiem w prowincję docelową.",
                                    _error_of(clicked))
                    return str(province.get("name") or f"prowincja nr {target}")
            if not again:
                break
        raise _Fail("Nie udało się ustawić kursora nad prowincją docelową, więc nie kliknąłem.",
                    f"province {target} never under the pointer (25 points around the centre)")

    async def _one_move(self, run: _Run, army: str, target: int) -> tuple[str, str]:
        """(line for the model, journal fragment "Armia → Prowincja"). Raises _Fail."""
        units = await self._units(run)
        unit = self._match_unit(units, army)
        name = str(unit.get("name") or f"id {unit.get('id')}")
        if _same_id(unit.get("location"), target):
            raise _Fail(f"{name} już stoi w tej prowincji.", f"location == {target}")
        unique = sum(1 for u in units if _norm(u.get("name")) == _norm(name)) == 1
        warning = await self._access_warning(run, target)
        how = await self._select_unit(run, unit, unique)
        province = await self._order_move(run, target)
        line = (f"Wydałem rozkaz marszu: {name} (id {unit.get('id')}, z prowincji nr {unit.get('location')}) → "
                f"{province} (nr {target}); armię zaznaczyłem przez: {how}. Rozkaz wydany; gra nie podaje celu "
                "marszu, więc nie potwierdzę, że go przyjęła (sprawdź później położenie armii).")
        if warning:
            line += " " + warning
        return line, f"{name} → {province}"

    async def _access_warning(self, run: _Run, target: int) -> str:
        """Gra po cichu odrzuca marsz na ziemię kraju bez prawa przejścia; UI nie pokazuje odmowy
        wirtualnemu wskaźnikowi, więc ostrzegamy przed kliknięciem (zmierzone 2026-12-10)."""
        prov = await run.call("tongs_province", {"province_id": target})
        if prov.get("ok") is not True:
            return ""
        if prov.get("land") is False:
            raise _Fail("To prowincja morska; armia lądowa tam nie wejdzie.", f"province {target} land=false")
        owner = prov.get("owner")
        player = (await run.call("tongs_player")).get("tag")
        if not owner or not player or owner == player:
            return ""
        country = await run.call("tongs_country", {"tag": player})
        diplomacy = country.get("diplomacy") if isinstance(country.get("diplomacy"), Mapping) else {}
        friendly = set(diplomacy.get("subjects") or [])
        if diplomacy.get("overlord"):
            friendly.add(diplomacy["overlord"])
        for kind in ("military_access", "giving_military_access", "alliance"):
            for rel in diplomacy.get(kind) or []:
                if isinstance(rel, Mapping) and {rel.get("first"), rel.get("second")} == {player, owner}:
                    friendly.add(owner)
        if owner in friendly:
            return ""
        return (f"UWAGA: prowincja należy do {owner}, a ten kraj nie daje prawa przejścia. Poza wojną z nim gra "
                "najpewniej odrzuci ten rozkaz bez komunikatu.")

    async def army_move(self, army: str, province_id: int) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            line, fragment = await self._one_move(run, army, province_id)
            return _outcome([line] + _news_lines(run), f"Wydałem rozkaz marszu: {fragment}")

        return await self._guarded(CAP_ARMY, body)

    async def armies_move(self, orders: list[Mapping[str, Any]]) -> ToolOutcome:
        lines: list[str] = []
        done: list[str] = []
        failed = 0
        for number, order in enumerate(orders[:MAX_ORDERS], 1):
            run = _Run(self.raw, self.sleep, CAP_ARMY)
            army, target = str(order.get("army", "")), order.get("province_id")
            try:
                line, fragment = await self._one_move(run, army, int(target))  # type: ignore[arg-type]
                lines.append(f"{number}. {line}")
                done.append(fragment)
            except _RegistryBroken:
                await self._release()
                return _failure(MSG_REGISTRY, "", None)
            except _Fail as f:
                failed += 1
                lines.append(f"{number}. NIE UDAŁO SIĘ ({army} → nr {target}): {f.message_pl} [{f.detail}]")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                failed += 1
                log.exception("March order failed")
                lines.append(f"{number}. NIE UDAŁO SIĘ ({army} → nr {target}): błąd {type(e).__name__}: {e}")
            lines += _news_lines(run)
        await self._release()
        head = f"Rozkazy marszu: wydane {len(done)}, nieudane {failed}."
        if not done:
            return _outcome(["NIE UDAŁO SIĘ: żaden rozkaz marszu nie został wydany."] + lines, "", is_error=True)
        if len(done) <= 3:
            summary = "Wydałem rozkazy marszu: " + "; ".join(done)
        else:
            summary = f"Wydałem rozkazy marszu dla {len(done)} armii"
        if failed:
            summary += f" ({failed} nieudane)"
        return _outcome([head] + lines, summary)

    # ================================================================ windows

    async def close_windows(self) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            kept = self._kept_view()
            if kept is not None:  # left open by the previous step: drawn, no probe (~0.5 s a window)
                run.trusted = {COUNTRYVIEW, kept}
            self.kept = None
            shown = await run.windows(lambda w: self._is_family(w) or w == GAME_MENU)
            run.trusted = set()
            before = [w for w in shown if self._is_family(w) or w == GAME_MENU]
            if not before:
                return _outcome(["Nie było otwartych okien do zamknięcia."], "Sprawdziłem okna gry: nic do zamknięcia")
            remaining = await self._close_family(run, None, allow_escape=True, shown=shown)
            closed = [w for w in before if w not in remaining]
            lines = [f"Okna przed: {', '.join(before)}.", f"Zamknięte: {', '.join(closed) or 'żadne'}."]
            if remaining:
                lines.append(f"Nadal otwarte: {', '.join(remaining)}.")
            if not closed:
                return _failure("Nie udało się zamknąć żadnego okna.", "", run, lines)
            summary = "Zamknąłem okna w grze" if not remaining else "Zamknąłem część okien w grze"
            return _outcome(lines + _news_lines(run), summary)

        return await self._guarded(CAP_CLOSE, body)

    # ================================================================ alerts

    async def _read_alerts(self, run: _Run) -> list[_Alert]:
        # all=true: the alert windows say visible false although the game draws them (measured)
        answer = await run.call("tongs_ui_tree", {"selector": ALERTS, "depth": 4, "all": True, "limit": 400})
        if answer.get("ok") is not True:
            if answer.get("error") in ("not_found", "not_visible"):
                return []
            raise _Fail("Nie mogę odczytać alertów gry.", f"ui_tree {ALERTS}: {_error_of(answer)}")
        alerts = _parse_alerts(answer.get("widgets") or ())
        for alert in alerts:
            alert.learned = self.alert_names.get(alert.icon)
        return alerts

    async def _name_alerts(self, run: _Run, alerts: Iterable[_Alert], limit: int) -> None:
        """Reads the tooltips of icons without a name, a few at a time: each takes the player's mouse for ~1 s."""
        for alert in [a for a in alerts if not a.known_title and self.alert_names.wanted(a.icon)][:limit]:
            try:
                await self._alert_tooltip(run, alert)
            except _RegistryBroken:
                raise
            except _Fail as f:
                self.alert_names.failed(alert.icon)
                log.info("alert icon %s: %s", alert.icon, f.message_pl)

    async def _alert(self, run: _Run, index: int) -> tuple[_Alert, list[_Alert]]:
        alerts = await self._read_alerts(run)
        alert = next((a for a in alerts if a.index == index), None)
        if alert is None:
            have = ", ".join(str(a.index) for a in alerts) or "brak"
            raise _Fail(f"Nie ma alertu nr {index}; teraz są: {have}. Sprawdź alerty jeszcze raz.",
                        f"alerts: {have}")
        return alert, alerts

    async def _alert_point(self, run: _Run, alert: _Alert) -> tuple[int, int] | None:
        if alert.point is None:
            matches = await run.find_all(alert.selector, limit=2)
            alert.point = _point(matches[0]) if matches else None
        return alert.point

    async def _alert_title(self, run: _Run, alert: _Alert) -> str:
        """English title: from the measured table, else from the tooltip, else ""."""
        if alert.known_title:
            return alert.known_title
        title, _ = _split_tooltip(await self._alert_tooltip(run, alert), "")
        return title

    async def _alert_tooltip(self, run: _Run, alert: _Alert) -> str:
        """The alert's tooltip, or "". A map province tooltip left over from the map is not the alert's:
        one more hover, then nothing (the caller falls back to the table of known icons)."""
        point = await self._alert_point(run, alert)
        for _ in range(ALERT_TOOLTIP_TRIES):
            text = await run.hover_text(point)
            if not text:
                break
            if not MAP_TOOLTIP.search(text):
                if not alert.known_title:
                    self.alert_names.learn(alert.icon, _split_tooltip(text, "")[0], text)
                    alert.learned = self.alert_names.get(alert.icon)
                return text
            log.info("alert %s: map tooltip instead of the alert's, ignored: %.60s", alert.index, text)
        if not alert.known_title:
            self.alert_names.failed(alert.icon)
        return ""

    @staticmethod
    def _title_pl(title: str) -> str:
        return ALERT_TITLES_PL.get(_alert_key(title), "") if title else ""

    def _alert_name(self, title: str, alert: _Alert) -> str:
        """For the journal: Polish title, else the game's, else the alert's number."""
        return self._title_pl(title) or title or f"alert nr {alert.index}"

    async def _click_alert(self, run: _Run, alert: _Alert, button: str) -> None:
        """Claims the pointer on the alert, checks the game sees it over the alert, clicks there."""
        point = await self._alert_point(run, alert)
        if point is None:
            raise _Fail(f"Gra nie podała, gdzie jest alert nr {alert.index}.", f"no click_point for {alert.selector}")
        with run.hold():
            cursor, _ = await run.point_at(*point)
            widget = str(cursor.get("widget") or "") if cursor else ""
            if "alert" not in widget.lower():
                raise _Fail(f"Nie mogłem wskazać alertu nr {alert.index}: coś go zasłania albo zniknął.",
                            f"cursor widget {widget or None!r} at {point}")
            clicked = await run.call("tongs_click_point", {"x": point[0], "y": point[1], "button": button})
        if clicked.get("ok") is not True:
            raise _Fail(f"Gra odmówiła kliknięcia w alert nr {alert.index}.", _error_of(clicked))

    async def alerts(self) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            alerts = await self._read_alerts(run)
            if not alerts:
                return _outcome(["W grze nie ma teraz żadnych alertów."], "Sprawdziłem alerty w grze: brak")
            lines = [f"Alerty w grze ({len(alerts)}), od lewej. Numer alertu podaj do game_alert_open (otwiera okno sprawy)."]
            unread = 0
            for n, alert in enumerate(alerts):
                known = alert.known_title
                text = ""
                if n < MAX_HOVERED_ALERTS:
                    text = await self._alert_tooltip(run, alert)
                title, rest = _split_tooltip(text, known)
                shown = title or known
                name = self._title_pl(shown) or (f"„{shown}”" if shown else "Alert, którego nie rozpoznałem")
                line = f"{alert.index}. {name} (ważność: {PRIORITY_PL[alert.priority]})."
                if title:
                    line += f" Tekst z gry: {title}" + (f" | {rest}" if rest else "")
                else:
                    unread += 1
                    line += " Podpowiedzi nie odczytałem"
                    line += (f"; tytuł z tabeli znanych alertów: {known}." if known
                             else f"; nie znam tej ikony ({alert.icon_pl()}).")
                lines.append(line)
            if unread:
                lines.append(f"Podpowiedzi nie odczytałem przy {unread} z {len(alerts)} alertów; "
                             "ich nazwy są z tabeli znanych ikon albo nieznane.")
            return _outcome(lines, f"Sprawdziłem alerty w grze ({len(alerts)})")

        return await self._guarded(CAP_ALERTS, body)

    async def alert_open(self, index: int) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            alert, _ = await self._alert(run, index)
            title = await self._alert_title(run, alert)
            before = await run.windows()
            await self._click_alert(run, alert, "left")
            await run.wait(WAIT_OPEN)
            opened: list[str] = []
            after = before
            for attempt in range(POLL_TRIES):
                after = await run.windows()
                opened = [w for w in after if w not in before and _wbase(w) != TOOLTIP]
                if opened:
                    break
                if attempt + 1 < POLL_TRIES:
                    await run.wait(WAIT_OPEN)
            name = self._alert_name(title, alert)
            about = f"alert nr {index}" + (f" „{title}”" if title else "")
            if not opened:
                return _failure(f"Kliknąłem {about}, ale nie otworzyło się żadne nowe okno.", "", run,
                                [f"Otwarte okna: {', '.join(after) or 'brak'}."])
            closed = [w for w in before if w not in after and _wbase(w) != TOOLTIP]
            lines = [f"Kliknąłem {about}. Otworzyły się okna: {', '.join(opened)}."]
            if closed:
                lines.append(f"Zamknęły się: {', '.join(closed)}.")
            lines.append("Przeczytaj je przez game_ui_read (selektor = nazwa okna), żeby dokończyć sprawę.")
            return _outcome(lines, f"Otworzyłem okno do sprawy: {name}")

        return await self._guarded(CAP_ALERT_ACT, body)

    async def alert_dismiss(self, index: int) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            alert, alerts = await self._alert(run, index)
            title = await self._alert_title(run, alert)
            await self._click_alert(run, alert, "right")
            await run.wait(WAIT_OPEN)
            after = alerts
            for attempt in range(POLL_TRIES):
                after = await self._read_alerts(run)
                if len(after) < len(alerts):
                    break
                if attempt + 1 < POLL_TRIES:
                    await run.wait(WAIT_OPEN)
            name = self._alert_name(title, alert)
            about = f"alert nr {index}" + (f" „{title}”" if title else "")
            counts = f"Alertów było {len(alerts)}, jest {len(after)}."
            if len(after) >= len(alerts):
                return _failure(f"Kliknąłem prawym przyciskiem {about}, ale nie zniknął.", "", run, [counts])
            return _outcome([f"Odrzuciłem {about}. {counts} Może wrócić, póki trwa jego przyczyna."],
                            f"Odrzuciłem alert: {name}")

        return await self._guarded(CAP_ALERT_ACT, body)
