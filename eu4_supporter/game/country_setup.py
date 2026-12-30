"""Country set-up procedures ("Ustaw kraj"): fixed code, zero model tokens, seconds each.

One fast overview (``game_country_overview``) so the model can plan the whole start in one step,
then one procedure per start action: rivals, parliament debate, estates and privileges, crown land
actions, budget sliders, a general. Each works only through the bridge's Tongs calls (``_Run``),
verifies its effect by reading the interface again and closes what it opened. Paths and the
pitfalls they work around were measured live on EU4 1.37.5 (docs/ui-map-1.37.md):

- reads use all=true (drawn widgets often say visible false), a window counts as open only after
  the visibility probe or right after the procedure opened it itself;
- lists show only some rows: a hidden row is brought into view with the list's own
  standardlistbox_slider down/up buttons (one row per click, indices stay), never clicked blind;
- rows are picked by what they are (flag tag, title), never by their index (the rival list
  reorders after each pick);
- the player's shield sometimes only toggles a remembered country view off: a second click opens it;
- dialogs are agreed to with ``_Run.confirm`` (the first Ok right after a dialog shows can fail) and only
  when their title and text name what was clicked; anything else is cancelled;
- a news popup's DeclineButton ("Go to") and a unit's disband button are never clicked, Escape never.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, TypeVar

from eu4_supporter.campaign import date_key
from eu4_supporter.contracts import ToolOutcome
from eu4_supporter.game.estates import clear_effects, estate_pl, estate_short, meant_estates, unclear_estate
from eu4_supporter.game.setup_specs import MAX_RIVALS
from eu4_supporter.game.procedures import (
    ALERT_ICONS,
    CONFIRM,
    COUNTRYVIEW,
    TAB,
    TAB_KEYS,
    TABS_PL,
    VIEWS,
    LEADER_DIALOG,
    MAP_TOOLTIP,
    MULTI_UNIT,
    POLL_TRIES,
    SINGLE_UNIT,
    UNIT_DESELECT,
    PRICE_SLACK,
    REFUSED,
    WAIT_OPEN,
    WAIT_SHORT,
    GameProcedures,
    _Alert,
    _any_text,
    _base,
    _child,
    _click_reason,
    _enabled,
    _Fail,
    _failure,
    _moved_on,
    _named,
    _norm,
    _not_allowed,
    _outcome,
    _parent,
    _point,
    _RegistryBroken,
    _Run,
    _text,
    _under,
    _visible,
    _walk,
    ducats,
    fmt,
    fold,
    game_date,
    mil_points,
    parse_number,
    parse_ratio,
    says,
)

# --------------------------------------------------------------------------- limits

CAP_OVERVIEW = 240
EXPENSES_PL = {"interest": "odsetki od pożyczek", "fort maintenance": "utrzymanie fortów"}
"""Expenses the budget line names; each is a row of the economy view (measured 1.37.5, English UI)."""
CAP_BRIEF = 70
NO_MAP = "Nie odczytałem: przypomnienia gry i wojny (nie widać teraz mapy gry)."
NEW_PRIVILEGES = 6         # tooltips of privileges not named yet per read: ~1.3 s of the player's mouse each, once per privilege
NEW_ALERTS, NEW_ALERTS_BRIEF = 5, 2   # tooltips of new alert icons per read (up to 12 steps each, once per icon)
CAP_SETUP = 200
MAX_SCROLLS = 12          # list scroll clicks while bringing one row into view
SLIDER_TOLERANCE = 5.0    # % between the wanted and the read knob position
KNOB_WIDTH = 24           # SliderButton width (measured, ui_scale 1.5)
SLIDER_END_INSET = 8      # px inside the track's ends: clicks there put the knob at 0% / 100%
SLIDER_CLICKS = 4         # track clicks per slider (measured: about one click in three does not take)
SEIZE_LOYALTY = 20        # what seize_land costs every estate, and under how much its rebels may rise:
REBEL_LOYALTY = 30        # common/estate_crown_land/00_interactions.txt, localisation seize_land_rebels_tt
CROWN_PENALTIES = (       # common/estate_crown_land/00_bonuses.txt: below this %, tax in %, autonomy a month
    (1, -20, 0.4), (5, -20, 0.3), (10, -15, 0.2), (20, -15, 0.1), (30, -10, 0.0),
)
CROWN_FREE = 50           # from here the crown land gives bonuses; 30-50% has no effect
CROWN_BONUS = "szybszy postęp reform i wyższy maksymalny absolutyzm"

# --------------------------------------------------------------------------- widgets

TOPBAR = "topbar"
ADVISOR_NAMES = "countrycourtview/abilities_listbox/*/advisor_name"
RIVAL_SLOTS = "countrydiplomacyview/rivals_box/*/shield"
DIPLOMACY_SHIELD = "countrydiplomacyview/countryshield"  # flag = whose diplomacy the view shows
RIVALS_ALERT_FRAME = 43   # "Too few rivals": opens the player's own diplomacy view (measured)
SELECT_RIVALS = "countrydiplomacyview/select_rivals_window"
RIVAL_LIST = SELECT_RIVALS + "/list"
RIVAL_BACK = SELECT_RIVALS + "/back"
EXPENSES = "countryeconomyview/expenses_listbox"
LOANS = "countryeconomyview/countryeconomyview_repayloan"   # the list of loans, inside the economy tab (countryeconomyview.gui)
LOANS_UNREAD = "są, ale liczby i kwoty nie odczytałem"
_LOAN = re.compile(r"([\d.,]+)\s*¤ with interest\s*([\d.]+)\s*%")   # CV_ECONOMY_LOAN_AMOUNT_INTEREST, localisation 1.37.5
_DATE = re.compile(r"\d+\.\d+\.\d+")
OUTLINER = "outliner"
WAR_SCORES = "menubar//waroverview_shieldItem*/progress"  # one shield per war, bottom right (menubar.gui)
OUTLINER_ROWS = 40
ESTATES_LIST = "countryestatesview/estates_listbox"
PRIV_WINDOW = "estate_privileges_window"
PRIV_LIST = PRIV_WINDOW + "/privileges_listbox"
PRIV_CLOSE = PRIV_WINDOW + "/close_button"
PARLIAMENT = "parliament_window"
START_ISSUE = PARLIAMENT + "/start_issue"
SEATS = PARLIAMENT + "/seats_listbox"
SEAT_PRICES = ("Okno parlamentu gracz miał otwarte i dalej je ma. Cenę poparcia podaje game_tooltip na "
               f"{SEATS}/seat_entry[numer]/bribe_button.")
ISSUE_WINDOW = PARLIAMENT + "/select_new_issue_window"
ISSUE_LIST = ISSUE_WINDOW + "/list"
ISSUE_BACK = ISSUE_WINDOW + "/back"
RECRUIT_GENERAL = "countrymilitaryview/button_recruit_general"
LEADER_NAMES = "countrymilitaryview/leaderlist_window/leaderlist//leader_name"
ARMY_LABEL = "countrymilitaryview/leaderlist_window/army_label"
LEADER_BUTTON = "multi_unitpanel/unitlist/unitpanel/actual/leader_button"
LEADER_PANEL = "leader_selection_panel"
LEADER_PANEL_LIST = LEADER_PANEL + "/leaderlist"
LEADER_PANEL_BACK = LEADER_PANEL + "/back_button"
SCROLL_BUTTON = "{list}/standardlistbox_slider/{button}"

SETUP_WINDOWS = (CONFIRM, LEADER_DIALOG, PRIV_WINDOW, PARLIAMENT, COUNTRYVIEW, *VIEWS.values())

# topbar texts -> Polish label; the legitimacy family shows only the one the government uses
TOPBAR_FIELDS = (
    ("text_gold", "złoto"), ("text_manpower", "siła robocza"), ("text_stability", "stabilność"),
    ("text_prestige", "prestiż"),
)
LEGITIMACY_FIELDS = (
    ("text_leg", "legitymizacja"), ("text_rep", "tradycja republikańska"), ("text_dev", "oddanie"),
    ("text_meritocracy", "merytokracja"), ("text_unity", "jedność plemienna"),
)
POWER_FIELDS = (("text_ADM", "ADM"), ("text_DIP", "DIP"), ("text_MIL", "MIL"))
ENVOY_FIELDS = (("text_diplomats", "wolni dyplomaci"), ("text_merchants", "wolni kupcy"))   # gra pokazuje „wolni/wszyscy”

# titles of the confirmations (localisation 1.37.5, English interface), compared folded
RIVAL_TITLE = "confirm rival"
GRANT_TITLE = "grant privilege"
LEADER_TITLE = "confirm new leader"

TREATIES = (("alliance", "sojusze"), ("royal_marriage", "małżeństwa"), ("subjects", "poddani"))

PARLIAMENT_FRAMES = {50: "brak debaty", 51: "za mało miejsc w parlamencie"}
NO_DEBATE_FRAME = 50
NO_PARLIAMENT_PL = ("Nie mogę otworzyć parlamentu: gra nie pokazuje alertu parlamentu. Albo ten kraj nie ma parlamentu, albo debata "
              "już trwa (wtedy ten alert znika), a gra nie ma innej drogi do okna parlamentu.")

SLIDER_LABELS = {
    "army_maintenance": "army maintenance", "fleet_maintenance": "fleet maintenance",
    "root_out_corruption": "root out corruption", "missionaries": "missionaries maintenance",
    "colonial": "colonial maintenance",
}
SLIDER_PL = {
    "army_maintenance": "utrzymanie armii", "fleet_maintenance": "utrzymanie floty",
    "root_out_corruption": "zwalczanie korupcji", "missionaries": "utrzymanie misjonarzy",
    "colonial": "utrzymanie kolonii",
}

CROWN_SPRITES = {"sell_titles": "gfx_sale_of_titles", "summon_diet": "gfx_summon_the_diet", "seize_land": "gfx_seize_land"}
CROWN_PL = {"sell_titles": "sprzedaż tytułów", "summon_diet": "zwołanie sejmiku stanów", "seize_land": "zajęcie ziemi stanów"}
CROWN_EN = {"sell_titles": "Sale of Titles", "summon_diet": "Summon the Diet", "seize_land": "Seize Land"}
CROWN_DONE_PL = {"sell_titles": "Sprzedałem tytuły", "summon_diet": "Zwołałem sejmik stanów", "seize_land": "Zająłem ziemię stanów"}
CROWNLAND_SPRITE = "gfx_crownland"
# words of each action's DefaultConfirm title (measured "Confirm Seize Land", "Confirm Sale of Titles")
CROWN_TITLE_WORDS = {"sell_titles": ("titles",), "summon_diet": ("diet",), "seize_land": ("seize",)}

T = TypeVar("T")


# --------------------------------------------------------------------------- small helpers

def _rect(node: Mapping[str, Any] | None) -> tuple[float, float, float, float] | None:
    rect = node.get("rect") if node else None
    if not isinstance(rect, Mapping):
        return None
    values = (rect.get("x"), rect.get("y"), rect.get("w", rect.get("width")), rect.get("h", rect.get("height")))
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
        return values  # type: ignore[return-value]
    return None


def _index(node: Mapping[str, Any]) -> int:
    """The n of a row "…/entry[n]" (1 for a row without an index)."""
    label = str(node.get("path") or node.get("name") or "").rsplit("/", 1)[-1]
    m = re.search(r"\[(\d+)\]$", label)
    return int(m.group(1)) if m else 1


def _rows(nodes: Iterable[Any], base: str) -> list[dict[str, Any]]:
    return [n for n in _walk(nodes) if _base(n) == base]


def _join(lines: Iterable[str]) -> str:
    """Game text lines as one line: a space after a line ending in ":" or ".", else "; "."""
    out = ""
    for line in (re.sub(r"\s+", " ", x).strip() for x in lines):
        if line:
            out += ("" if not out else " " if out.endswith((":", ".")) else "; ") + line
    return out


def _one_line(text: str, limit: int = 220) -> str:
    joined = _join(str(text or "").splitlines())
    return joined if len(joined) <= limit else joined[: limit - 1] + "…"


def _strip_head(text: str, *heads: str) -> str:
    """ "Modifiers:\\nA\\nB" -> "A; B"."""
    lines = [s.strip() for s in str(text or "").splitlines() if s.strip()]
    if lines and fold(lines[0]).rstrip(":") in heads:
        lines = lines[1:]
    return _join(lines)


def _visible_rank_selector(path: str, index: int, visible_indices: Iterable[int], segment: str | None = None) -> str:
    """The selector ui_click needs for a list row read with all=true.

    Measured 2026-12-10: an index in a selector or path counts only the siblings the read
    includes: with all=true every row, without it the visible rows only. After a list scrolled,
    "entry[6]" of an all=true read is "entry[3]" for tongs_ui_click (which sees visible rows), and
    clicking "entry[6]" there would hit nothing or another row. So the row's index becomes its
    rank among the visible rows. ``segment`` (a row name) picks which indexed part of the path is
    the row, else the last part with that index."""
    rank = 1 + sum(1 for i in set(visible_indices) if i < index)
    parts = path.split("/")
    for n in range(len(parts) - 1, -1, -1):
        m = re.fullmatch(r"(.+)\[(\d+)\]", parts[n])
        if m and int(m.group(2)) == index and (segment is None or m.group(1).lower() == segment.lower()):
            parts[n] = f"{m.group(1)}[{rank}]"
            return "/".join(parts)
    return path


def _pick_by_name(items: list[T], wanted: str, name: Callable[[T], str], what_pl: str) -> T:
    """Exact (case ignored) match, else the one item containing ``wanted``; else _Fail."""
    key = _norm(wanted)
    exact = [i for i in items if _norm(name(i)) == key]
    if len(exact) == 1:
        return exact[0]
    partial = exact or [i for i in items if key in _norm(name(i))]
    listed = ", ".join(name(i) for i in items) or "brak"
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise _Fail(f"Kilka pozycji pasuje do „{wanted}” ({what_pl}): podaj pełną nazwę.", f"matches: {listed}")
    raise _Fail(f"Nie ma pozycji „{wanted}” ({what_pl}). Dostępne: {listed}.", f"available: {listed}")


def _crown_penalty(band: tuple[int, int, float]) -> str:
    _, tax, autonomy = band
    return f"podatki {tax}%" + (f", autonomia prowincji +{autonomy:g} miesięcznie" if autonomy else "")


def crown_thresholds() -> str:
    """What the crown land share does, so that a price in crown land has a visible consequence."""
    down = "; ".join(f"poniżej {band[0]}%: {_crown_penalty(band)}" for band in reversed(CROWN_PENALTIES))
    return (f"Progi ziem korony: od {CROWN_FREE}% {CROWN_BONUS}; 30–{CROWN_FREE}% bez zmian; {down}. Poniżej 30% spada też "
            "maksymalny absolutyzm i rośnie dążenie poddanych do wolności, im mniej ziemi, tym mocniej.")


def _crown_action_of(title: str) -> str | None:
    """The crown land action a dialog title names ("Confirm Seize Land"), or None."""
    return next((key for key, words in CROWN_TITLE_WORDS.items() if any(says(title, word) for word in words)), None)


def _mil_price(text: str) -> float | None:
    """The price of a leader in military points: "This will cost 50 mil", "This will cost you §Y50§!£mil"."""
    m = re.search(r"cost\D{0,8}(\d+(?:\.\d+)?)\W*mil\b", fold(text))
    return float(m.group(1)) if m else None


# --------------------------------------------------------------------------- read models

@dataclass
class Estate:
    index: int
    name: str
    loyalty: str
    influence: str
    privileges: str
    path: str
    visible: bool = True
    granted: list[str] = field(default_factory=list)   # names of the privileges it has, as far as they are known

    @property
    def has(self) -> int:
        """How many privileges it has: "1 / 6"."""
        number = self.privileges.partition("/")[0].strip()
        return int(number) if number.isdecimal() else 0

    def line(self) -> str:
        names = ", ".join(self.granted)
        if self.granted and len(self.granted) < self.has:
            names += f" i {self.has - len(self.granted)} bez odczytanej nazwy"
        return (f"{estate_pl(self.name)}: lojalność {self.loyalty or '?'}, wpływ {self.influence or '?'}, "
                f"przywileje {self.privileges or '?'}" + (f" ({names})" if names else ""))


def estates_at_risk(estates: Iterable[Estate]) -> list[str]:
    """Estates that may rise up when their land is seized. One with a privilege against it loses no loyalty: the
    view does not say which, so "may"."""
    risky = REBEL_LOYALTY + SEIZE_LOYALTY
    return [estate_pl(e.name) for e in estates if (loyalty := parse_number(e.loyalty)) is None or loyalty < risky]


def _other_tags(items: Any, tag: str, ours_only: bool = False) -> list[str] | None:
    """Tags from a tongs_country list: plain tags or {first, second} pairs, where the other one counts."""
    if not isinstance(items, list):
        return None
    out: list[str] = []
    for item in items:
        other: Any = item if isinstance(item, str) else None
        if isinstance(item, Mapping):
            first, second = str(item.get("first") or "").upper(), str(item.get("second") or "").upper()
            other = second if first == tag else first if second == tag and not ours_only else item.get("tag") or item.get("target")
        if other and str(other).upper() not in out:
            out.append(str(other).upper())
    return out


@dataclass
class CrownAction:
    key: str          # sell_titles / summon_diet / seize_land, or the sprite when unknown
    path: str
    enabled: bool
    point: tuple[int, int] | None
    index: int = 1        # the n of crown_land_interaction_item[n] (all-row index)
    visible: bool = True  # the row's visible flag


@dataclass
class Slider:
    key: str          # army_maintenance … or the label
    label: str
    path: str         # …/countryeconomyview_listitem_slider[k]/slider
    track: tuple[float, float, float, float]
    knob: tuple[float, float, float, float]
    cost: str = ""    # ducats a month, from the same row of the economy view

    @property
    def percent(self) -> float:
        span = self.track[2] - self.knob[2]
        if span <= 0:
            return 0.0
        return max(0.0, min(100.0, (self.knob[0] - self.track[0]) / span * 100))

    def x_for(self, percent: float) -> int:
        """Client x to click on the track so the knob's centre lands at ``percent`` (measured: the
        knob centres on the click, ±2 px). The ends are clicked past the knob's half width, where
        the knob stops at 0% / 100% (measured: track x+8 gives 0%, x+w-8 gives 100%)."""
        x, _, w, _ = self.track
        knob = self.knob[2] or KNOB_WIDTH
        if percent <= 0:
            return round(x + SLIDER_END_INSET)
        if percent >= 100:
            return round(x + w - SLIDER_END_INSET)
        value = x + knob / 2 + percent / 100 * (w - knob)
        return round(max(x + SLIDER_END_INSET, min(x + w - SLIDER_END_INSET, value)))

    @property
    def y(self) -> int:
        return round(self.track[1] + self.track[3] / 2)


@dataclass
class RivalCandidate:
    index: int
    tag: str
    name: str
    opinion: str
    army: str
    navy: str
    button: str | None
    visible: bool
    enabled: bool
    y: float

    def line(self, n: int) -> str:
        return (f"{n}. {self.tag} {self.name}: opinia o nas {self.opinion or '?'}, armia {self.army or '?'}, "
                f"flota {self.navy or '?'}")


@dataclass
class Issue:
    index: int
    name: str
    effect: str
    button: str | None
    visible: bool
    enabled: bool


@dataclass
class Privilege:
    index: int
    title: str
    modifiers: str
    effects: str
    cooldown: str
    loyalty: str
    influence: str
    landshare: str
    max_absolutism: str
    button: str | None
    point: tuple[int, int] | None
    visible: bool
    enabled: bool

    @staticmethod
    def _or_none(text: str) -> str:
        """The game writes "Has no effects upon being granted." in half of the rows."""
        return "brak" if re.fullmatch(r"Has no (effects upon being granted|further modifiers)\.?", text) else text

    def line(self, known: bool) -> str:
        can = ("tak" if self.enabled else "nie") if known else "nie sprawdziłem (poza widokiem listy)"
        parts = [f"{self.index}. {self.title}",
                 f"lojalność {self.loyalty or '?'}, wpływ {self.influence or '?'}, ziemia korony {self.landshare or '?'}, "
                 f"maks. absolutyzm {self.max_absolutism or '?'}"]
        if self.modifiers:
            parts.append(f"modyfikatory: {clear_effects(self._or_none(self.modifiers))}")
        if self.effects:
            parts.append(f"efekty: {self._or_none(self.effects)}")
        if self.cooldown:
            parts.append(self.cooldown)
        parts.append(f"można nadać: {can}")
        return " | ".join(parts)


PRIVILEGE_SHOWN = ("loyalty", "influence", "landshare", "max_absolutism", "modifiers", "effects", "cooldown")
"""What must not change after the consent (``_same_shown``)."""


def _same_shown(key: str, shown: str, now: str) -> bool:
    if key == "cooldown":
        before, after = game_date(shown), game_date(now)
        if before and after:  # "until 1469.11.11" is counted from today, so it moves with the calendar
            return after[0] - before[0] <= 1
    if key == "modifiers":  # some grow with the estate's land, which another change of the same consent may move
        shown, now = (re.sub(r"[\d.]+", "#", t) for t in (shown, now))
    return fold(shown) == fold(now)


@dataclass
class LeaderEntry:
    index: int
    name: str
    button: str | None
    visible: bool
    enabled: bool


@dataclass
class Parliament:
    title: str
    seats: str
    current: str
    chance_win: str
    chance_end: str
    start_shown: bool
    start_enabled: bool
    start_point: tuple[int, int] | None
    effect: str = ""  # current_issue_effect, e.g. "Gain 50 Administrative Power. | …"
    close_point: tuple[int, int] | None = None


@dataclass(frozen=True)
class Seat:
    index: int
    province: str
    wants: str         # the bribe button's text, e.g. "Administrative Support"
    enabled: bool
    visible: bool = True


# --------------------------------------------------------------------------- the procedures

class CountrySetup:
    """The set-up procedures over one ``GameProcedures`` (its Tongs call, sleep and shared steps)."""

    def __init__(self, procs: GameProcedures) -> None:
        self.p = procs

    async def call(self, name: str, args: Mapping[str, Any]) -> ToolOutcome:
        keep = bool(args.get("keep_open"))
        match name:
            case "game_country_overview":
                return await self.overview(keep, restore=self.p._kept_view() is None)
            case "game_rival_candidates":
                return await self.rival_candidates()
            case "game_rivals_set":
                return await self.rivals_set(list(args["tags"]))
            case "game_parliament_issues":
                return await self.parliament_issues()
            case "game_parliament_debate":
                return await self.parliament_debate(str(args["issue"]))
            case "game_estates":
                return await self.estates(keep)
            case "game_estate_privileges":
                return await self.estate_privileges(str(args["estate"]), keep)
            case "game_estate_privilege_grant":
                return await self.privilege_grant(str(args["estate"]), str(args["privilege"]), keep)
            case "game_crown_land":
                return await self.crown_land(str(args["action"]), keep)
            case "game_budget_set":
                return await self.budget_set(str(args["slider"]), int(args["percent"]), keep)
            case "game_general_recruit":
                return await self.general_recruit(args.get("assign_to"))
            case "game_edicts" | "game_edict_set":
                return await self._edicts().call(name, args)
        return _failure("Nie znam takiego działania.", f"unknown set-up procedure {name!r}", None)

    async def perform(self, name: str, args: Mapping[str, Any], expect: Mapping[str, str]) -> ToolOutcome:
        """One change the player agreed to (``GameProcedures.perform``)."""
        match name:
            case "game_rivals_set":
                return await self.rivals_set(list(args["tags"]), expect)
            case "game_estate_privilege_grant":
                return await self.privilege_grant(args["estate"], args["privilege"], expect=expect)
            case "game_crown_land":
                return await self.crown_land(args["action"], expect=expect)
            case "game_budget_set":
                return await self.budget_set(args["slider"], args["percent"], expect=expect)
            case "game_general_recruit":
                return await self.general_recruit(None, expect)
            case "game_edict_set":
                return await self._edicts().edict_set(args["state"], args["edict"], expect=expect)
        return _failure("Nie znam takiego działania.", f"unknown set-up change {name!r}", None)

    def _edicts(self) -> Any:
        from eu4_supporter.game.state_edicts import Edicts  # imports this module: no cycle at load

        return Edicts(self.p)

    # ================================================================ shared steps

    async def _close(self, run: _Run, extra: Iterable[str] = ()) -> list[str]:
        return await self.p._close_views(run, (*SETUP_WINDOWS, *extra))

    @staticmethod
    def _closed_line(remaining: list[str], what_pl: str) -> str:
        return f"{what_pl} zamknąłem." if not remaining else f"Zostały otwarte okna: {', '.join(remaining)}."

    async def _drawn(self, run: _Run, window: str, tries: int = 1) -> bool:
        """The window's root is in the tree and says visible (right after this run opened it)."""
        return await self.p._drawn(run, window, tries)

    async def _open_tab(self, run: _Run, tab: str) -> dict[str, dict[str, Any]]:
        """The player's country view on one tab (F1 and the tab's key; see GameProcedures._open_tab)."""
        return await self.p._open_tab(run, tab)

    async def _leave(self, run: _Run, view: str, keep_open: bool, extra: Iterable[str] = ()) -> list[str]:
        """The end of a successful step on the country view: kept open, or closed fast (F1)."""
        return await self.p._leave_country(run, view, keep_open, (*SETUP_WINDOWS, *extra))

    @staticmethod
    def _closed_or_kept(remaining: list[str], what_pl: str, keep_open: bool) -> str:
        if keep_open:
            return "Widok kraju zostawiłem otwarty (zamknij przez game_close_windows, chyba że gracz ma w nim kliknąć)."
        return CountrySetup._closed_line(remaining, what_pl)

    async def _read_tab(self, run: _Run, tab: str, read: Callable[[], Awaitable[T]]) -> T:
        """Switches the open country view to a tab with its key (~0.12 s) and reads it; the tab button
        (~1 s) when there is no key or the read finds no view (the key did not take)."""
        key = TAB_KEYS.get(tab)
        if key is not None and await run.key(key):
            try:
                return await read()
            except _RegistryBroken:
                raise
            except _Fail:
                pass
        await run.click(TAB.format(tab), f"zakładka {TABS_PL[tab]}")
        return await read()

    async def _tree_until(self, run: _Run, selector: str, depth: int) -> list[dict[str, Any]]:
        """An all=true tree read, re-read briefly while the view is still being shown."""
        for attempt in range(POLL_TRIES):
            nodes = await run.tree(selector, depth=depth, every=True)
            if nodes:
                return nodes
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_SHORT)
        return []

    async def _player(self, run: _Run) -> tuple[str, str]:
        """(tag, date) of the player."""
        answer = await run.call("tongs_player")
        if answer.get("ok") is not True:
            return "", ""
        return str(answer.get("tag") or "").upper(), str(answer.get("date") or "")

    async def brief(self) -> ToolOutcome:
        """What the game shows without opening a window. Sent with every question, so it must stay quick (every
        read waits ~0.2 s for a game frame, all of them at once)."""
        async def body(run: _Run) -> ToolOutcome:
            tag, date = await self._player(run)
            missing: list[str] = []

            async def part(what_pl: str, coro: Awaitable[T]) -> T | None:
                try:
                    return await coro
                except _RegistryBroken:
                    raise
                except _Fail as f:
                    missing.append(f"Nie odczytałem: {what_pl} ({f.message_pl})")
                    return None

            got = await asyncio.gather(
                part("pasek u góry", self._topbar(run)), part("alerty", self.p._read_alerts(run)),
                part("dyplomacja", self._diplomacy(run, tag)), part("wojny", self._wars(run)), return_exceptions=True)
            for result in got:
                if isinstance(result, BaseException):
                    raise result
            top, alerts, diplomacy, wars = got
            if not top and None not in (alerts, wars):   # the map is not up: no icons now does not mean no reminders
                alerts = wars = None
                missing.append(NO_MAP)
            await self.p._name_alerts(run, alerts or [], NEW_ALERTS_BRIEF)
            self._saw_country(top or {}, None, None, None)
            lines = [self._topbar_line(top or {}), *([self._wars_line(wars)] if wars is not None else []),
                     self._rivals_line(self._rivals_of(diplomacy, tag), alerts or []),
                     *self._treaties_lines(diplomacy, tag),
                     *([self._alerts_line(alerts)] if alerts is not None else []), *missing]
            outcome = _outcome(lines, "Sprawdziłem stan kraju")
            outcome.values = self._values(top, alerts, wars, diplomacy, tag)
            return outcome

        return await self.p._guarded(CAP_BRIEF, body)

    async def glance(self, truces: Iterable[str] = ()) -> ToolOutcome:
        """What the player sees anyway, read every few seconds between questions: the top bar, the reminders and the wars,
        plus the truces asked for. Never touches the pointer, not even to hand it back (``_guarded`` would): the player
        is using it. An icon without a name waits for the next question."""
        run, tags = _Run(self.p.raw, self.p.sleep, CAP_BRIEF, self.p.guard), list(truces)
        got = await asyncio.gather(self._topbar(run), self.p._read_alerts(run), self._wars(run),
                                   *(self._diplomacy(run, tag) for tag in tags), return_exceptions=True)
        for result in got:
            if isinstance(result, _Fail):
                return _failure(result.message_pl, result.detail, run)
            if isinstance(result, BaseException):
                raise result
        top, alerts, wars, *countries = got
        outcome = _outcome([], "")
        outcome.values = self._values(top, alerts, wars, None, "") if top else {}   # no top bar: the map is not up
        for tag, diplomacy in zip(tags, countries, strict=True):
            toward = (diplomacy or {}).get("toward_player")
            if isinstance(toward, Mapping) and isinstance(toward.get("truce"), bool):
                outcome.values[f"rozejm {tag}"] = "tak" if toward["truce"] else "nie"
        return outcome

    async def _topbar(self, run: _Run) -> dict[str, tuple[str, bool]]:
        """Topbar texts by widget name (lower case): (text, visible)."""
        nodes = await run.tree(TOPBAR, depth=1, every=True)
        found: dict[str, tuple[str, bool]] = {}
        for node in _walk(nodes):
            text = _text(node)
            if text:
                found.setdefault(_base(node), (text, _visible(node)))
        return found

    async def _question(self, run: _Run, dialog: str, missing_pl: str) -> tuple[str, str]:
        """(title, description) of the confirmation that should show after the click just sent."""
        asked = await self._asked(run, dialog)
        if asked is None:
            raise _Fail(missing_pl, f"{dialog} not shown")
        return asked

    async def _asked(self, run: _Run, dialog: str) -> tuple[str, str] | None:
        """``_question``, or None when the game asks nothing."""
        await run.wait(WAIT_OPEN)
        if not await run.await_shown(dialog):
            return None
        run.picked = False
        nodes = await run.tree(dialog, depth=4, every=True)
        description = _named(nodes, "description")
        text = str((description or {}).get("text") or "") or _any_text(description)
        return _any_text(_named(nodes, "title")), text

    async def _mil(self, run: _Run) -> float | None:
        return parse_number(await run.text("topbar/text_MIL"))

    async def _events(self, run: _Run) -> list[dict[str, Any]]:
        answer = await run.call("tongs_event_list")
        if answer.get("ok") is not True:
            return []
        return [e for e in answer.get("events") or () if isinstance(e, dict)]

    @staticmethod
    def _event_line(event: Mapping[str, Any]) -> str:
        options = []
        for n, option in enumerate(event.get("options") or (), 1):
            if not isinstance(option, Mapping):
                continue
            number = option.get("number") or n
            label = _one_line(str(option.get("text") or ""), 120)
            options.append(f"{number}. {label}" + ("" if option.get("enabled") is not False else " [niedostępna]"))
        title = str(event.get("title") or event.get("id") or "?")
        return f"„{title}”" + (f" — opcje: {' | '.join(options)}" if options else "")

    async def _click_row(self, run: _Run, path: str, index: int, visible_indices: Iterable[int],
                         what_pl: str, *, segment: str | None = None,
                         outer: Iterable[tuple[str, int, Iterable[int]]] = ()) -> None:
        """Clicks a widget in a list row read with all=true (``path`` uses all-row indices): by its
        visible-rank selector, else by point on the all=true path (never the rank path read with
        all=true, which would be another row). A row that says visible false (drawn rival slots do,
        measured) has no rank: it is clicked by point only. ``outer``: (row name, index, visible
        indices) of enclosing list rows (an estate around its privilege slot), ranked the same way."""
        shown = set(visible_indices)
        selector = _visible_rank_selector(path, index, shown, segment)
        clickable = index in shown
        for name, outer_index, outer_shown in outer:
            seen = set(outer_shown)
            clickable = clickable and outer_index in seen
            selector = _visible_rank_selector(selector, outer_index, seen, name)
        with run.hold():  # the real mouse is blocked from the click to the fallback click by point
            if clickable:
                answer = await run.call("tongs_ui_click", {"selector": selector})
            else:
                answer = {"ok": False, "error": "not_visible"}
            if answer.get("ok") is not True and answer.get("error") in ("not_visible", "not_found", "covered"):
                if answer.get("error") != "covered" or not answer.get("covered_by"):
                    answer = await run.click_by_point(path, answer)
        if answer.get("ok") is not True:
            if answer.get("error") in REFUSED:
                run.picked = False
            raise _Fail(f"Nie mogłem kliknąć: {what_pl} ({_click_reason(answer)}).",
                        f"ui_click {selector} (row of {path}): {answer.get('error')}")

    async def _reveal(self, run: _Run, list_selector: str, read: Callable[[], Awaitable[list[T]]],
                      wanted: Callable[[list[T]], T | None]) -> T | None:
        """Scrolls a list with its own down/up buttons (one row per click, measured) until the
        wanted row is visible. Returns it (visible), or None when it is not in the list."""
        for _ in range(MAX_SCROLLS + 1):
            items = await read()
            item = wanted(items)
            if item is None or getattr(item, "visible"):
                return item
            shown = [getattr(i, "index") for i in items if getattr(i, "visible")]
            down = not shown or getattr(item, "index") > max(shown)
            button = SCROLL_BUTTON.format(list=list_selector, button="downButton" if down else "upButton")
            answer = await run.click(button, "przewinięcie listy", soft=True, retry=False)
            if answer.get("ok") is not True:
                break
            await run.wait(WAIT_SHORT)
        raise _Fail("Nie udało się przewinąć listy do tej pozycji.", f"row stayed hidden in {list_selector}")

    # ================================================================ overview

    async def overview(self, keep_open: bool = False, restore: bool = False) -> ToolOutcome:
        """``restore``: a country view the player had open stays open, on the tab it was on."""
        async def body(run: _Run) -> ToolOutcome:
            notes: list[str] = []

            async def part(what_pl: str, coro: Awaitable[T]) -> tuple[bool, T | None]:
                try:
                    return True, await coro
                except _RegistryBroken:
                    raise
                except _Fail as f:
                    notes.append(f"Nie odczytałem: {what_pl} ({f.message_pl})")
                    return False, None

            tag, date = await self._player(run)
            # independent reads at once (measured: each UI read waits ~0.2 s for a game frame)
            first = await asyncio.gather(
                part("pasek u góry", self._topbar(run)), part("alerty", self.p._read_alerts(run)),
                part("wydarzenia", self._events(run)), part("dyplomacja", self._diplomacy(run, tag)),
                part("wojny", self._wars(run)), part("lista po prawej", self._outliner(run)),
                return_exceptions=True)  # every read ends before an error goes on (no orphan tasks)
            for result in first:
                if isinstance(result, BaseException):
                    raise result
            (_, top), (_, seen_alerts), (_, events), (_, diplomacy), (_, wars), (_, outliner) = first
            if not top and None not in (seen_alerts, wars):
                seen_alerts = wars = None
                notes.append(NO_MAP)
            top, alerts, events = top or {}, seen_alerts or [], events or []
            await self.p._name_alerts(run, alerts, NEW_ALERTS)
            advisors: list[tuple[int, str]] | None = None
            estates: tuple[list[Estate], str | None, list[CrownAction]] | None = None
            sliders: list[Slider] | None = None
            finance = loans = ""
            generals: tuple[str, bool] | None = None
            technology: list[tuple[str, str, str]] = []
            view = ""
            remaining: list[str] = []
            failed = True
            players = (await part("otwarte okna", self._country_open(run)))[1] if restore else None
            try:
                opened, current = await part("widok kraju", self._open_country(run))
                if opened:
                    view = VIEWS.get(current or "", "")
                    readers: dict[str, tuple[str, Callable[[], Awaitable[Any]]]] = {
                        "court": ("doradcy", lambda: self._advisors(run)),
                        "estates": ("stany", lambda: self._named_estates(run)),
                        "economy": ("gospodarka", lambda: self._economy(run)),
                        "military": ("generałowie", lambda: self._generals(run)),
                        "technology": ("technologia", lambda: self._technology(run)),
                    }
                    # the tab already shown first; the court last, where the next step (advisors) starts
                    order = sorted(readers, key=lambda t: (t != current, t == "court"))
                    got: dict[str, Any] = {}
                    for tab in order:
                        what, read = readers[tab]
                        if tab == current:
                            got[tab] = (await part(what, read()))[1]
                        else:
                            ok, got[tab] = await part(what, self._read_tab(run, tab, read))
                            if not ok:
                                continue  # where the view stands now is not known: keep the last good one
                        view = VIEWS[tab]
                    advisors, estates = got.get("court"), got.get("estates")
                    finance, loans, sliders = got.get("economy") or ("", "", None)
                    generals = got.get("military")
                    technology = got.get("technology") or []
                    self._saw_country(top, estates, sliders, generals)
                failed = False
            finally:
                if not run.broken:
                    if failed or not view:
                        remaining = await self._close(run)
                    elif players:
                        if current and VIEWS[current] != view:
                            await part("powrót na zakładkę gracza", self.p._switch_tab(run, current))
                        self.p.kept = None   # it is the player's window, not one left for the next step
                    else:
                        remaining = await self._leave(run, view, keep_open)

            lines = [f"Stan kraju {tag or '?'}" + (f", {date}" if date else "") + ":"]
            # what is going on first; the settings after it: they are always there, important or not
            lines.append(self._topbar_line(top))
            if finance:
                lines.append(finance)
            if loans:
                lines.append(f"Pożyczki: {loans}.")
            if wars is not None:
                lines.append(self._wars_line(wars))
            if outliner is not None:
                lines.append("Lista po prawej: " + ("; ".join(outliner) or "pusta") + ".")
            lines.append("Wydarzenia: " + ("; ".join(self._event_line(e) for e in events) if events else "brak") + ".")
            lines.append("Ustawienia (są tu zawsze, także gdy nie mają teraz znaczenia):")
            if seen_alerts is not None:
                lines.append(self._alerts_line(alerts))
            if advisors is not None:
                lines.append(self._advisors_line(advisors))
            lines.append(self._rivals_line(self._rivals_of(diplomacy, tag), alerts))
            lines += self._treaties_lines(diplomacy, tag)
            if parliament := self._parliament_line(alerts):
                lines.append(parliament)
            if estates is not None:
                lines += self._estates_lines(*estates)
            if sliders is not None:
                lines.append("Budżet (suwaki, 0% = lewo, 100% = prawo; w nawiasie koszt miesięczny w dukatach): "
                             + (", ".join(f"{s.label} {s.percent:.0f}%" + (f" ({s.cost})" if s.cost else "") for s in sliders)
                                or "nie znalazłem suwaków") + ".")
            if generals is not None:
                label, can = generals
                lines.append(f"Generałowie: {label or '?'}; rekrutacja generała (50 MIL): "
                             f"{'dostępna' if can else 'niedostępna'}.")
            if technology:
                lines.append("Technologia (poziom; dopłata do ceny następnego, zwykle za wyprzedzanie czasu i brak instytucji): "
                             + ", ".join(f"{kind} {level}" + (f" ({extra})" if extra else "") for kind, level, extra in technology) + ".")
            lines += notes
            if players and view:
                where = f" na zakładce {TABS_PL[current]}" if current else ""
                lines.append(f"Gracz miał otwarty widok kraju{where} i dalej go ma. Nie zamykaj go.")
                if PRIV_WINDOW in players:
                    lines.append("Lista przywilejów, którą miał otwartą, zamknęła się przy odczycie: otworzy ją, klikając "
                                 "wolne miejsce na przywilej.")
            elif keep_open and view and not remaining:
                lines.append("Widok kraju zostawiłem otwarty (zamknij przez game_close_windows, chyba że gracz ma w nim kliknąć).")
            elif remaining:
                lines.append(f"Zostały otwarte okna: {', '.join(remaining)}.")
            outcome = _outcome(lines, "Sprawdziłem stan kraju")
            outcome.values = self._values(top, seen_alerts, wars, diplomacy, tag, finance, sliders, advisors, estates, loans)
            if technology:
                outcome.values["technologia"] = ", ".join(f"{kind} {level}" for kind, level, _ in technology)
            return outcome

        return await self.p._guarded(CAP_OVERVIEW, body)

    def _saw_country(self, top: Mapping[str, tuple[str, bool]],
                     estates: tuple[list[Estate], str | None, list[CrownAction]] | None,
                     sliders: list[Slider] | None, generals: tuple[str, bool] | None) -> None:
        """Keeps what the overview read, for a proposal (``Seen``). A part it could not read keeps the older read."""
        seen = self.p.seen
        for name in ("gold", "mil"):
            if f"text_{name}" in top:
                setattr(seen, name, parse_number(top[f"text_{name}"][0]))
        if estates is not None:
            seen.crown = estates
        if sliders is not None:
            seen.sliders = sliders
        if generals is not None:
            seen.generals = generals

    async def _country_open(self, run: _Run) -> frozenset[str]:
        """The windows on screen when the country view is one of them, else nothing."""
        roots = await self.p._roots(run)
        return frozenset(roots if COUNTRYVIEW in roots and await self.p._country_drawn(run, roots) else ())

    async def _open_country(self, run: _Run) -> str:
        """Opens the player's country view on whatever tab it remembers (F1); returns that tab, or ""
        when the tree does not name exactly one tab view."""
        roots = await self.p._roots(run)
        if COUNTRYVIEW in roots and not await self.p._country_drawn(run, roots):
            roots = {}
        if COUNTRYVIEW not in roots:
            roots = await self.p._show_country(run)
        tabs = [tab for tab, view in VIEWS.items() if view in roots]
        return tabs[0] if len(tabs) == 1 else ""

    @staticmethod
    def _topbar_line(top: Mapping[str, tuple[str, bool]]) -> str:
        def get(key: str) -> str | None:
            value = top.get(key.lower())
            return value[0] if value else None

        parts = [f"{pl} {get(k)}" for k, pl in TOPBAR_FIELDS if get(k)]
        legit = next(((pl, top[k.lower()][0]) for k, pl in LEGITIMACY_FIELDS
                      if k.lower() in top and top[k.lower()][1]), None)
        if legit:
            parts.append(f"{legit[0]} {legit[1]}")
        if get("text_corruption"):
            parts.append(f"korupcja {get('text_corruption')}")
        powers = " / ".join(f"{pl} {get(k)}" for k, pl in POWER_FIELDS if get(k))
        envoys = ", ".join(f"{pl} {get(k).replace('/', ' z ')}" for k, pl in ENVOY_FIELDS if get(k))
        line = "Kraj: " + (", ".join(parts) or "nie odczytałem paska u góry")
        if powers:
            line += f"; punkty {powers}"
        if envoys:
            line += f"; {envoys}"
        return line + "."

    def _alerts_line(self, alerts: list[_Alert]) -> str:
        if not alerts:
            return "Przypomnienia gry: brak."
        unnamed = sum(not a.known_title for a in alerts)
        return (f"Przypomnienia gry ({len(alerts)}): " + ("; ".join(self._alert_names(alerts)) or "bez nazw") + "."
                + (f" Nazw {unnamed} nie odczytałem, poda je game_alerts." if unnamed else ""))

    def _alert_names(self, alerts: Iterable[_Alert]) -> list[str]:
        """An icon without a name says nothing to the model, so it is only counted (``_alerts_line``)."""
        return [f"{name} ({a.known_title})" if (name := self.p._title_pl(a.known_title)) else a.known_title
                for a in alerts if a.known_title]

    @staticmethod
    def _wars_line(wars: list[str]) -> str:
        return f"Wojny: {len(wars)} (wynik: {', '.join(wars)})." if wars else "Wojny: nie widzę ikon wojen."

    def _treaties_lines(self, diplomacy: Mapping[str, Any] | None, tag: str) -> list[str]:
        if diplomacy is None:
            return []
        parts = [f"{name}: {', '.join(self._named_tag(t) for t in tags) or 'brak'}"
                 for name, tags in self._treaties(diplomacy, tag).items()]
        over = diplomacy.get("overlord")
        return ["Dyplomacja: " + "; ".join([*parts, *([f"zwierzchnik: {self._named_tag(str(over))}"] if over else [])]) + "."]

    @staticmethod
    def _treaties(diplomacy: Mapping[str, Any], tag: str) -> dict[str, list[str]]:
        return {name: _other_tags(diplomacy.get(key), tag) or [] for key, name in TREATIES}

    def _named_tag(self, tag: str) -> str:
        return f"{tag} ({self.p._country(tag)})"

    def _values(self, top: Mapping[str, tuple[str, bool]] | None, alerts: list[_Alert] | None, wars: list[str] | None,
                diplomacy: Mapping[str, Any] | None, tag: str, finance: str = "", sliders: list[Slider] | None = None,
                advisors: list[tuple[int, str]] | None = None,
                estates: tuple[list[Estate], str | None, list[CrownAction]] | None = None, loans: str = "") -> dict[str, str]:
        """What was read, by the names of ``state.FIELDS``. A part that was not read is left out, never empty."""
        found: dict[str, str] = {}

        def put(name: str, value: str | None) -> None:
            if value:
                found[name] = value

        def many(name: str, items: Iterable[str] | None) -> None:
            if items is not None:
                found[name] = "; ".join(items) or "brak"

        top = top or {}
        for key, name in (*TOPBAR_FIELDS, ("text_corruption", "korupcja"), *((k, f"punkty {pl}") for k, pl in POWER_FIELDS)):
            put(name, top.get(key.lower(), ("", False))[0])
        put("legitymizacja", top["text_leg"][0] if top.get("text_leg", ("", False))[1] else None)
        many("przypomnienia gry", None if alerts is None else self._alert_names(alerts))
        many("wojny", None if wars is None else [f"wojna {n} (wynik {score})" for n, score in enumerate(wars, 1)])
        many("rywale", None if (rivals := self._rivals_of(diplomacy, tag)) is None else map(self._named_tag, rivals))
        if diplomacy is not None:
            for name, tags in self._treaties(diplomacy, tag).items():
                many(name, map(self._named_tag, tags))
        for part in finance.rstrip(".").partition(": ")[2].split(", ") if finance else ():
            name, _, value = part.rpartition(" ")
            put("odsetki" if name.startswith("odsetki") else name, value)
        put("pożyczki", loans)
        if sliders:
            put("suwaki budżetu", ", ".join(f"{s.label} {s.percent:.0f}%" for s in sliders))
        many("doradcy", None if advisors is None else [who for _, who in advisors if _norm(who) not in ("", "no advisor")])
        if estates is not None:
            many("stany", [e.line() for e in estates[0]])
            if any(e.granted for e in estates[0]) and all(len(e.granted) == e.has for e in estates[0]):   # half a list would look like a loss
                many("przywileje", [name for e in estates[0] for name in e.granted])
            put("ziemie korony", estates[1])
        return found

    def _with_estates(self, outcome: ToolOutcome, estates: list[Estate], crown: str | None) -> ToolOutcome:
        outcome.values = self._values(None, None, None, None, "", estates=(estates, crown, []))
        return outcome

    def _rivals_line(self, rivals: list[str] | None, alerts: list[_Alert]) -> str:
        """Rivals from tongs_country: measured right with none and with three set, while the
        Diplomacy tab may show another country's rivals (it keeps the last country viewed)."""
        too_few = any(a.known_title == "Too few rivals" for a in alerts)
        if rivals is None:
            return "Rywale: nie odczytałem" + (" (alert: za mało rywali)." if too_few else ".")
        names = ", ".join(f"{t} ({self.p._country(t)})" for t in rivals) or "brak"
        return f"Rywale: {names}; wolne miejsca: {max(0, MAX_RIVALS - len(rivals))} z {MAX_RIVALS}."

    @staticmethod
    def _advisors_line(advisors: list[tuple[int, str]]) -> str:
        names = {1: "ADM", 2: "DIP", 3: "MIL"}
        empty = [names.get(n, str(n)) for n, who in advisors if _norm(who) in ("", "no advisor")]
        taken = [f"{names.get(n, str(n))}: {who}" for n, who in advisors if _norm(who) not in ("", "no advisor")]
        line = "Doradcy: wolne miejsca: " + (", ".join(empty) or "brak")
        if taken:
            line += f" (zajęte — {', '.join(taken)})"
        return line + "."

    @staticmethod
    def _parliament_line(alerts: list[_Alert]) -> str:
        states = [PARLIAMENT_FRAMES[a.frame] for a in alerts
                  if a.sprite.lower() == ALERT_ICONS and a.frame in PARLIAMENT_FRAMES]
        if not states:
            return ""  # most countries have no parliament: a line about it only invited advice about it
        if PARLIAMENT_FRAMES[NO_DEBATE_FRAME] not in states:
            # e2e 2026-12-10: only "Too few seats" while "Fund Expansion of Universities" was debated. The
            # country has a parliament (an alert of it is up) and "No Debate" is not: a debate is going on.
            states.append("debata zapewne trwa (nie ma alertu „brak debaty”; temat podaje game_parliament_issues)")
        return "Parlament (Parliament): " + "; ".join(states) + "."

    @staticmethod
    def _crown_effect(crown: str | None) -> str:
        """What the present crown land share does, in brackets after the share. Empty at 30-50%."""
        share = parse_number(crown)
        if share is not None and share >= CROWN_FREE:
            return f" (teraz: {CROWN_BONUS})"
        band = next((b for b in CROWN_PENALTIES if share is not None and share < b[0]), None)
        return f" (teraz: {_crown_penalty(band)})" if band else ""

    @staticmethod
    def _estates_lines(estates: list[Estate], crown: str | None, actions: list[CrownAction]) -> list[str]:
        lines = ["Stany (Estates): " + ("; ".join(e.line() for e in estates) or "nie znalazłem") + "."]
        land = f"Ziemie korony (Crown Land): {crown or '?'}{CountrySetup._crown_effect(crown)}"
        if actions:
            land += "; akcje: " + ", ".join(
                f"{CROWN_PL.get(a.key, a.key)} ({CROWN_EN.get(a.key, '?')}; {'dostępna' if a.enabled else 'niedostępna'})"
                for a in actions)
        lines.append(land + ".")
        return lines

    async def _advisors(self, run: _Run) -> list[tuple[int, str]]:
        matches: list[dict[str, Any]] = []
        for attempt in range(POLL_TRIES):
            matches = await run.find_all(ADVISOR_NAMES, limit=10)
            if matches:
                break
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_SHORT)
        found = {}
        for m in matches:
            path = str(m.get("path") or "")
            item = re.search(r"abilitylistitem\[(\d+)\]", path)
            n = int(item.group(1)) if item else len(found) + 1
            found.setdefault(n, _text(m))
        if not found:
            raise _Fail("Nie widzę miejsc na doradców.", "no advisor_name")
        return sorted(found.items())

    async def _read_estates(self, run: _Run) -> tuple[list[Estate], str | None, list[CrownAction]]:
        """Estates, crown land share and crown land actions from one read of the estates view."""
        nodes = await self._tree_until(run, VIEWS["estates"], depth=5)
        estates = []
        for node in _rows(nodes, "estate_item"):
            name = _text(_child(node, "name"))
            if not name:
                continue
            estates.append(Estate(
                index=_index(node), name=name, loyalty=_text(_child(node, "loyalty")),
                influence=_text(_child(node, "influence")), privileges=_text(_child(node, "privileges_count")),
                path=str(node.get("path") or ""), visible=_visible(node),
            ))
        if not estates:
            raise _Fail("Nie widzę stanów w widoku stanów.", "no estate_item")
        self.p.seen.estates = [e.name for e in estates]
        crown = None
        for node in _rows(nodes, "estate_dev_share_item"):
            icon = _child(node, "estate_icon")
            if icon is not None and str(icon.get("sprite") or "").lower() == CROWNLAND_SPRITE:
                crown = _text(_child(node, "dev_share_text")) or None
        actions = []
        sprites = {v: k for k, v in CROWN_SPRITES.items()}
        for node in _rows(nodes, "crown_land_interaction_item"):
            button = _child(node, "interaction_button")
            if button is None or not button.get("path"):
                continue
            sprite = str(button.get("sprite") or "").lower()
            actions.append(CrownAction(sprites.get(sprite, sprite), str(button["path"]), _enabled(button), _point(button),
                                       _index(node), _visible(node)))
        return estates, crown, actions

    async def _named_estates(self, run: _Run) -> tuple[list[Estate], str | None, list[CrownAction]]:
        """``_read_estates`` with the names of the granted privileges. The view shows them only as icons; the name is the
        first line of an icon's tooltip (recordings of 2026-12-27), so each is hovered once and remembered."""
        estates, crown, actions = await self._read_estates(run)
        known, left = self.p.seen.granted, NEW_PRIVILEGES
        now = {estate.name: estate.has for estate in estates}
        for key in [key for key in known if key[1] != now.get(key[0], key[1])]:
            del known[key]   # a privilege came or went: another one with the same icon may stand in its place
        for estate in estates:
            if not estate.has:
                continue
            nodes = await run.tree(f"{estate.path}/privileges_list", depth=2, every=True)
            icons = [icon for item in _rows(nodes, "estate_privilege_item")
                     if (icon := _child(item, "privilege_button")) is not None and _visible(icon)]
            for number, icon in enumerate(icons[:estate.has]):
                key = (estate.name, estate.has, number, str(icon.get("sprite") or ""))
                if key not in known and left and estate.visible and (point := _point(icon)) is not None:
                    left -= 1
                    text = await run.hover_text(point)
                    if text and not MAP_TOOLTIP.search(text):
                        known[key] = _one_line(text.splitlines()[0], 60)
                    else:
                        left = 0   # each miss is three tries with the mouse held: the rest waits for the next report
                if key in known:
                    estate.granted.append(known[key])
        return estates, crown, actions

    async def _read_sliders(self, run: _Run) -> list[Slider]:
        """The budget sliders; each belongs to the expense label above it (tree order, measured)."""
        nodes = await self._tree_until(run, EXPENSES, depth=3)
        if not nodes:
            raise _Fail("Nie widzę listy wydatków w gospodarce.", "expenses_listbox not shown")
        labels = {v: k for k, v in SLIDER_LABELS.items()}
        sliders: list[Slider] = []
        label = ""
        for row in nodes[0].get("children") or ():
            if not isinstance(row, dict):
                continue
            kind = _base(row)
            if kind == "countryeconomyview_listitem":
                label = _text(_child(row, "name"))
            elif kind == "countryeconomyview_listitem_slider":
                slider = _child(row, "slider")
                track = _rect(_child(slider, "trackbutton"))
                knob = _rect(_child(slider, "sliderbutton"))
                if slider is None or track is None or knob is None or not label:
                    continue
                key = labels.get(_norm(label), _norm(label))
                sliders.append(Slider(key, label, str(slider.get("path") or ""), track, knob))
                label = ""
        return sliders

    async def _economy(self, run: _Run) -> tuple[str, str, list[Slider]]:
        """(the budget line, the loans, the sliders). The texts are extra: without them the sliders still count."""
        sliders = await self._read_sliders(run)
        nodes = await run.tree(VIEWS["economy"], depth=3, every=True)
        parts = [f"{pl} {text}" for name, pl in (("incomes_total", "dochody"), ("expenses_total", "wydatki"),
                                                 ("balance", "bilans")) if (text := _text(_named(nodes, name)))]
        costs = {_norm(_text(_child(row, "name"))): _text(_child(row, "value")) for row in _rows(nodes, "countryeconomyview_listitem")}
        parts += [f"{EXPENSES_PL[name]} {value}" for name, value in costs.items() if name in EXPENSES_PL and value]
        sliders = [replace(slider, cost=costs.get(_norm(slider.label), "")) for slider in sliders]
        interest = next((number for row in _rows(nodes, "countryeconomyview_listitem")
                         if _norm(_text(_child(row, "name"))) == "interest"
                         and (number := parse_number(_text(_child(row, "value")))) is not None), None)
        try:
            loans = "" if interest is None else await self._loans(run) if interest else "brak"
        except _Fail as f:   # an extra: the budget and the sliders are already read
            run.trace.append(f"loans: {f.detail or f.message_pl}")
            loans = LOANS_UNREAD
        return ("Budżet miesięczny: " + ", ".join(parts) + "." if parts else ""), loans, sliders

    async def _loans(self, run: _Run) -> str:
        """How many loans, how much and when the first is due, from the game's own list ("Click here to show a window
        with your loans"). It lies inside the economy tab, so it goes with it even when Back fails. Not measured live
        yet: when the list does not show, the tooltip of the repay button tells the number and the sum, as long as the
        player can afford them (recording of 2026-12-29)."""
        await run.click(f"{VIEWS['economy']}/repay_loan", "lista pożyczek", soft=True, retry=False)
        await run.wait(WAIT_SHORT)
        nodes = await run.tree(LOANS, depth=4, every=True) if await self._drawn(run, LOANS, tries=POLL_TRIES) else []
        found = [(float(m[1].replace(",", "")), m[2], _DATE.search(_text(_child(row, "loan_expire"))))
                 for row in _rows(nodes, "countryeconomyview_loanrepayitem")
                 if (m := _LOAN.search(_text(_child(row, "loan_amount_interest"))))]
        if nodes:
            await run.click(f"{LOANS}/back_button", "zamknij listę pożyczek", soft=True, retry=False)
            await run.wait(WAIT_SHORT)
        if found:
            rates = ", ".join(f"{sum(rate == r for _, r, _ in found)}× {rate}%" for rate in dict.fromkeys(r for _, r, _ in found))
            due = min((d[0] for *_, d in found if d), key=date_key, default="")
            return f"{len(found)} na razem {sum(a for a, *_ in found):.0f}¤ ({rates})" + (f", pierwsza do spłaty {due}" if due else "")
        buttons = await run.find_all(f"{VIEWS['economy']}/repay_all_loans", limit=1)
        tip = await run.tooltip_at(_point(buttons[0])) if buttons else ""
        if m := re.search(r"Repay (\d+) loans.*?cost ([\d.,]+)", tip):
            return f"co najmniej {m[1]}, spłata razem {m[2]}¤"
        return LOANS_UNREAD

    async def _technology(self, run: _Run) -> list[tuple[str, str, str]]:
        """(ADM/DIP/MIL, level, what the next one costs extra) from the technology view."""
        nodes = await self._tree_until(run, VIEWS["technology"], depth=4)
        found = []
        for kind in ("ADM", "DIP", "MIL"):
            table = _named(nodes, f"countrytechnologyview_table_{kind.lower()}_tech")
            level = _text(_child(table, "current_tech_level"))
            if level.isdecimal():
                found.append((kind, level, _text(_child(table, "time_value"))))
        if not found:
            raise _Fail("Nie widzę poziomów technologii.", "countrytechnologyview: no current_tech_level")
        return found

    async def _wars(self, run: _Run) -> list[str]:
        """The war score of each war, from the shields at the bottom right."""
        return [_text(m) or "?" for m in await run.find_all(WAR_SCORES, limit=10)]

    async def _outliner(self, run: _Run) -> list[str]:
        """The player's outliner (sieges, battles, armies, ...), one text per row. Rows scrolled out of the
        list say visible false but are real (measured live 2026-12-27: fleets below the fold), so they count.
        Estates are left out: the report has them among the settings."""
        rows: list[str] = []
        header = ""
        for node in _walk(await run.tree(OUTLINER, depth=6, every=True)):
            name = _base(node)
            if not (name.startswith("outliner_") and name.endswith("_entry")):
                continue
            label, info = (_one_line(_text(_named([node], n)), 60) for n in ("entry_text", "info_text"))
            if name == "outliner_header_entry":
                header = f"[{label}]" if label else ""
            elif (label or info) and "estate_loyalty" not in label:
                rows += [header] if header else []     # a header only with rows under it
                rows.append(" ".join(t for t in (label, info) if t))
                header = ""
        return rows[:OUTLINER_ROWS] + ([f"… i {len(rows) - OUTLINER_ROWS} więcej"] if len(rows) > OUTLINER_ROWS else [])

    async def _generals(self, run: _Run) -> tuple[str, bool]:
        """("Army: 0/2", whether recruiting a general is possible) from one read of the military view."""
        nodes = await self._tree_until(run, VIEWS["military"], depth=2)
        if not nodes:
            raise _Fail("Nie widzę widoku wojska.", "countrymilitaryview not shown")
        button = _named(nodes, "button_recruit_general")
        return _text(_named(nodes, "army_label")), button is not None and _enabled(button)

    # ================================================================ rivals

    async def _diplomacy_owner(self, run: _Run) -> str:
        shields = await run.find_all(DIPLOMACY_SHIELD, limit=2)
        return str(shields[0].get("flag") or "").upper() if shields else ""

    async def _open_own_diplomacy(self, run: _Run, player: str) -> None:
        """The player's own diplomacy view. Measured 2026-12-10: the country view's Diplomacy tab
        shows the last country whose diplomacy was viewed (Lithuania after an alliance offer, with
        Lithuania's rivals in the rival slots); the "Too few rivals" alert opens ours."""
        if await run.has(VIEWS["diplomacy"]) and not await run.has(COUNTRYVIEW):
            # a diplomacy view without the country view is another country's (opened from its province)
            await self._close(run)
            run.cleanup = False
        await self._open_tab(run, "diplomacy")
        owner = await self._diplomacy_owner(run)
        if not player or owner == player:
            return
        alerts = await self.p._read_alerts(run)
        alert = next((a for a in alerts if a.sprite.lower() == ALERT_ICONS and a.frame == RIVALS_ALERT_FRAME), None)
        if alert is None:
            raise _Fail(f"Widok dyplomacji pokazuje inny kraj ({owner or '?'}), a do naszej dyplomacji gra prowadzi "
                        "tylko przez alert „Za mało rywali”, którego teraz nie ma (wszystkie miejsca na rywali zajęte).",
                        f"countryshield {owner!r}, no alert frame {RIVALS_ALERT_FRAME}")
        await self._close(run)
        run.cleanup = False
        await self.p._click_alert(run, alert, "left")
        await run.wait(WAIT_OPEN)
        if not await run.await_shown(VIEWS["diplomacy"]):
            raise _Fail("Alert „Za mało rywali” nie otworzył dyplomacji kraju.", "countrydiplomacyview not shown")
        owner = await self._diplomacy_owner(run)
        if owner != player:
            raise _Fail(f"Widok dyplomacji nadal pokazuje inny kraj ({owner or '?'}).", f"countryshield {owner!r}")

    async def _rival_tags(self, run: _Run, tag: str) -> list[str] | None:
        """Our rivals as tongs_country reports them (diplomacy.rivals), None when it does not say."""
        return self._rivals_of(await self._diplomacy(run, tag), tag)

    async def _diplomacy(self, run: _Run, tag: str) -> Mapping[str, Any] | None:
        if not tag:
            return None
        answer = await run.call("tongs_country", {"tag": tag})
        diplomacy = answer.get("diplomacy") if answer.get("ok") is True else None
        return diplomacy if isinstance(diplomacy, Mapping) else None

    @staticmethod
    def _rivals_of(diplomacy: Mapping[str, Any] | None, tag: str) -> list[str] | None:
        # an item naming another country's rivalry with us says whom we fear, not whom we chose
        return _other_tags(diplomacy.get("rivals"), tag, ours_only=True) if diplomacy is not None else None

    async def _rival_slots(self, run: _Run) -> list[tuple[str, str | None]]:
        """(shield path, flag tag or None for a free slot), in slot order."""
        return [(path, flag) for path, flag, _ in await self._rival_slots_full(run)]

    async def _rival_slots_full(self, run: _Run) -> list[tuple[str, str | None, bool]]:
        matches = await run.find_all(RIVAL_SLOTS, limit=10)
        slots = sorted(((str(m.get("path") or ""), (str(m.get("flag")).upper() if m.get("flag") else None), _visible(m))
                        for m in matches if m.get("path")), key=lambda s: _index({"path": _parent(s[0])}))
        if not slots:
            raise _Fail("Nie widzę miejsc na rywali w dyplomacji kraju.", "no rival slots")
        return slots

    async def _open_free_rival_list(self, run: _Run) -> bool:
        """Opens the candidate list from the first free rival slot; False when every slot is taken."""
        if await self._drawn(run, SELECT_RIVALS):
            return True
        slots = await self._rival_slots_full(run)
        free = [(path, n) for n, (path, flag, _) in enumerate(slots, 1) if not flag]
        if not free:
            return False
        path, _ = free[0]
        index = _index({"path": _parent(path)})
        shown = [_index({"path": _parent(p)}) for p, _, vis in slots if vis]
        await self._click_row(run, path, index, shown, "wolne miejsce na rywala")
        await run.wait(WAIT_OPEN)
        if not await self._drawn(run, SELECT_RIVALS, tries=POLL_TRIES):
            raise _Fail("Nie otworzyła się lista kandydatów na rywali.", "select_rivals_window not shown")
        return True

    async def _read_rivals(self, run: _Run) -> list[RivalCandidate]:
        nodes = await run.tree(RIVAL_LIST, depth=2, every=True)
        out = []
        for row in _rows(nodes, "possible_rival_entry"):
            flag = _child(row, "flag")
            tag = str(flag.get("flag") or "").upper() if flag else ""
            button = _child(row, "button_action")
            rect = _rect(row)
            out.append(RivalCandidate(
                index=_index(row), tag=tag, name=_text(_child(row, "name")), opinion=_text(_child(row, "opinion")),
                army=_text(_child(row, "army")), navy=_text(_child(row, "navy")),
                button=str(button["path"]) if button and button.get("path") else None,
                visible=_visible(row), enabled=_enabled(button), y=rect[1] if rect else float(_index(row)),
            ))
        self.p.names.update({c.tag: c.name for c in out if c.tag and c.name})
        return out

    async def rival_candidates(self) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            candidates: list[RivalCandidate] = []
            player, _ = await self._player(run)
            known = await self._rival_tags(run, player)
            if known is not None and len(known) >= MAX_RIVALS:
                # measured live: 7 s of clicks only to see full slots, and a failure when the Diplomacy
                # tab remembers another country (the "Too few rivals" alert is gone then)
                names = ", ".join(f"{t} ({self.p._country(t)})" for t in known)
                self.p.seen.rivals = (known, 0, [])
                return _outcome([f"Obecni rywale: {names}; wolne miejsca: 0 z {MAX_RIVALS}.",
                                 "Wszystkie miejsca na rywali są zajęte, więc gra nie pokazuje listy kandydatów."],
                                "Sprawdziłem kandydatów na rywali")
            try:
                await self._open_own_diplomacy(run, player)
                slots = await self._rival_slots(run)
                current = [f for _, f in slots if f]
                free = [path for path, f in slots if not f]
                if free and await self._open_free_rival_list(run):
                    candidates = await self._read_rivals(run)
                    await run.click(RIVAL_BACK, "Wróć", soft=True, retry=False)
            finally:
                remaining = await self._close(run)
            self.p.seen.rivals = (current, len(free), candidates)
            names = ", ".join(f"{t} ({self.p._country(t)})" for t in current) or "brak"
            lines = [f"Obecni rywale: {names}; wolne miejsca: {len(free)} z {len(slots)}."]
            if not free:
                lines.append("Wszystkie miejsca na rywali są zajęte, więc gra nie pokazuje listy kandydatów.")
            elif candidates:
                ordered = sorted(candidates, key=lambda c: c.y)
                lines.append(f"Możliwi rywale ({len(ordered)}), w kolejności z ekranu:")
                lines += [c.line(n) for n, c in enumerate(ordered, 1)]
            else:
                lines.append("Lista kandydatów na rywali jest pusta.")
            lines.append(self._closed_line(remaining, "Widok dyplomacji"))
            return _outcome(lines, "Sprawdziłem kandydatów na rywali")

        return await self.p._guarded(CAP_SETUP, body)

    def _same_rivals(self, now: list[str], expect: Mapping[str, str] | None) -> None:
        if expect is not None and sorted(now) != expect["rivals"].split():
            names = ", ".join(self.p._country(t) for t in now) or "brak"
            raise _moved_on(f"Twoi rywale teraz: {names}", f"rivals: {now}")

    async def _check_rivals(self, run: _Run, wanted: list[str]) -> None:
        """Every country the player agreed to can still be chosen: checked before the first click that counts."""
        listed = {c.tag for c in await self._read_rivals(run)} if await self._open_free_rival_list(run) else set()
        gone = [self.p._country(t) for t in wanted if t not in listed]
        if gone:
            raise _moved_on(f"na liście kandydatów na rywali nie ma już: {', '.join(gone)}", f"listed: {sorted(listed)}")

    async def rivals_set(self, tags: list[str], expect: Mapping[str, str] | None = None) -> ToolOutcome:
        wanted: list[str] = []
        for tag in tags:
            if tag.upper() not in wanted:
                wanted.append(tag.upper())

        async def body(run: _Run) -> ToolOutcome:
            player, _ = await self._player(run)
            added: list[str] = []
            already: list[str] = []
            missing: list[str] = []
            no_slot: list[str] = []
            facts: list[str] = []
            if player in wanted:
                facts.append(f"Pominąłem {player}: to nasz własny kraj.")
            known = await self._rival_tags(run, player)
            if known is not None:
                self._same_rivals(known, expect)
                targets = [t for t in wanted if t != player]
                rest = [t for t in targets if t not in known]
                if not rest or len(known) >= MAX_RIVALS:
                    # nothing the clicks could change: answer from the game's own list, no windows
                    already = [t for t in targets if t in known]
                    return self._rivals_report(known, known, [], already, [], rest, facts, None, run)
            try:
                await self._open_own_diplomacy(run, player)
                before = [f for _, f in await self._rival_slots(run) if f]
                self._same_rivals(before, expect)
                if expect is not None:
                    await self._check_rivals(run, wanted)
                for tag in (t for t in wanted if t != player):
                    slots = await self._rival_slots(run)
                    if tag in (f for _, f in slots):
                        already.append(tag)
                        continue
                    free = [path for path, f in slots if not f]
                    if not free:
                        no_slot.append(tag)
                        continue
                    if not await self._open_free_rival_list(run):
                        no_slot.append(tag)
                        continue
                    shown: list[int] = []
                    names: list[str] = []

                    async def read() -> list[RivalCandidate]:
                        rows = await self._read_rivals(run)
                        shown[:] = [c.index for c in rows if c.visible]
                        names[:] = [c.name for c in rows]
                        return rows

                    pick = await self._reveal(run, RIVAL_LIST, read,
                                              lambda cands, t=tag: next((c for c in cands if c.tag == t), None))
                    if pick is None or not pick.button or not pick.enabled:
                        missing.append(tag)
                        continue
                    run.picks(CONFIRM)
                    await self._click_row(run, pick.button, pick.index, shown, f"kandydat na rywala {self.p._country(tag)}")
                    title, desc = await self._question(
                        run, CONFIRM, f"Po wyborze rywala {self.p._country(tag)} nie pojawiło się okno potwierdzenia.")
                    # "Confirm Replace Rival" and "Remove Rival" cost diplomatic points: never ours
                    if fold(title) != RIVAL_TITLE or not says(desc, pick.name, names):
                        raise _Fail(f"Gra pyta o coś innego niż rywal {self.p._country(tag)}.",
                                    f"DefaultConfirm {title!r}: {desc!r}")
                    await run.confirm(CONFIRM, "Ok w oknie potwierdzenia rywala",
                                      "Okno potwierdzenia rywala nie zamknęło się po kliknięciu Ok.", expect=desc)
                    for attempt in range(POLL_TRIES):
                        if tag in (f for _, f in await self._rival_slots(run)):
                            added.append(tag)
                            run.took()
                            break
                        if attempt + 1 < POLL_TRIES:
                            await run.wait(WAIT_OPEN)
                    else:
                        raise _Fail(f"Potwierdziłem rywala {self.p._country(tag)}, ale nie widzę go w miejscach na rywali.",
                                    "rival slot without the tag")
                after = await self.p._extra(self._rivals_after(run)) or [*before, *added]
            except _Fail as f:
                await self._close(run)
                facts += [f"Dodani przed błędem: {', '.join(added) or 'nikt'}."]
                done = ", ".join(self.p._country(t) for t in added)
                message = f"Ustawiłem rywali: {done}. Z resztą się nie udało: {f.message_pl}" if added else f.message_pl
                return _failure(message, f.detail, run, facts)
            remaining = await self._close(run)
            return self._rivals_report(before, after, added, already, missing, no_slot, facts, remaining, run)

        return await self.p._guarded(CAP_SETUP, body, acts=True)

    async def _rivals_after(self, run: _Run) -> list[str]:
        if await self._drawn(run, SELECT_RIVALS):
            await run.click(RIVAL_BACK, "Wróć", soft=True, retry=False)
        return [f for _, f in await self._rival_slots(run) if f]

    def _rivals_report(self, before: list[str], after: list[str], added: list[str], already: list[str],
                       missing: list[str], no_slot: list[str], facts: list[str], remaining: list[str] | None,
                       run: _Run) -> ToolOutcome:
        """remaining None: no window was opened (answered from tongs_country)."""

        def pl(items: list[str]) -> str:
            return ", ".join(f"{t} ({self.p._country(t)})" for t in items)

        lines = [f"Rywale przed: {', '.join(before) or 'brak'}; teraz: {', '.join(after) or 'brak'}."]
        if added:
            lines.insert(0, f"Ustawiłem rywali: {pl(added)}.")
        if already:
            lines.append(f"Już byli rywalami: {pl(already)}.")
        if missing:
            lines.append(f"Nie ma na liście kandydatów (gra nie pozwala ich wybrać): {pl(missing)}.")
        if no_slot:
            lines.append(f"Zabrakło wolnych miejsc na: {pl(no_slot)}.")
        lines += facts
        if remaining is not None:
            lines.append(self._closed_line(remaining, "Widok dyplomacji"))
        if not added:
            if already and not missing and not no_slot:
                return _outcome(["Ci rywale już są ustawieni."] + lines, "Sprawdziłem rywali: bez zmian")
            return _failure("Nie ustawiłem żadnego rywala.", "", run, lines)
        summary = f"Ustawiłem rywali: {', '.join(self.p._country(t) for t in added)}"
        if left := [self.p._country(t) for t in (*missing, *no_slot)]:
            summary += f". Nie ustawiłem: {', '.join(left)}"
        return _outcome(lines, summary)

    # ================================================================ parliament

    async def _open_parliament(self, run: _Run) -> bool:
        """The parliament window, through its alert (the only way in, measured). Returns ``fast``: the game
        is paused and only the HUD, the country views and the parliament are up (clicks by point are safe)."""
        roots = await self.p._roots(run)
        if PARLIAMENT not in roots or not await self.p._node_drawn(run, roots[PARLIAMENT]):
            alerts = await self.p._read_alerts(run)
            alert = next((a for a in alerts if a.sprite.lower() == ALERT_ICONS and a.frame in PARLIAMENT_FRAMES), None)
            if alert is None:
                raise _Fail(NO_PARLIAMENT_PL, "no parliament alert (frames 50/51)")
            await self.p._click_alert(run, alert, "left")
            self.p.kept = None  # measured 2026-12-10: the parliament window closes the country view
            # after our own click the tree tells (measured: a closed parliament window leaves the tree)
            if not await self._drawn(run, PARLIAMENT, tries=POLL_TRIES):
                raise _Fail("Kliknąłem alert parlamentu, ale okno parlamentu się nie otworzyło.", "parliament_window not shown")
            roots[PARLIAMENT] = {}
        return await self.p._fast(run, roots, PARLIAMENT)

    async def _issue_list_back(self, run: _Run, point: tuple[int, int] | None, fast: bool) -> None:
        """Back on the issue list, before the parliament's Close. Measured 2026-12-10 (1920×1080): the list
        window's background (579..1343 × 72..1034) lies over the parliament window's Close button (998..1221 ×
        992..1038), so a Close by point with the list up lands on the list. Back sits between the parliament's
        Reset and Close, so a Back by point after the list went lands on the parliament's background. Best effort."""
        run.cleanup = True
        try:
            answer = await run.tap(ISSUE_BACK, point, "Wstecz na liście spraw", fast=fast and point is not None)
            if answer.get("ok") is True:
                await run.wait(WAIT_SHORT)
        except _RegistryBroken:
            raise
        except _Fail as f:
            run.trace.append(f"Back on the issue list: {f.detail or f.message_pl}")

    async def _leave_parliament(self, run: _Run, state: Parliament | None, fast: bool,
                                listed: tuple[int, int] | None | bool = False) -> list[str]:
        """Closes the parliament window with its close button (by point when ``fast``) and checks it went; the
        slow family close (dialogs and the parliament only) when it stays. A country view kept open stays.
        ``listed``: the issue list was opened (its Back's point, or True without one): Back first."""
        if listed is not False:
            await self._issue_list_back(run, None if listed is True else listed, fast)
        if state is not None:
            run.cleanup = True
            try:
                if fast and state.close_point is not None:
                    answer = await run.tap(f"{PARLIAMENT}/close_button", state.close_point, "zamknij parlament", fast=True)
                else:
                    answer = await run.click(f"{PARLIAMENT}/close_button", "zamknij parlament", soft=True, retry=False)
                if answer.get("ok") is True and not await self._drawn(run, PARLIAMENT):
                    return []
            except _RegistryBroken:
                raise
            except _Fail as f:
                run.trace.append(f"closing the parliament: {f.detail or f.message_pl}")
        return await self.p._close_views(run, (CONFIRM, PARLIAMENT))

    async def _read_parliament(self, run: _Run) -> Parliament:
        # polled: live 2026-12-10 one read right after the alert click came back empty (1 of 4 runs),
        # while the parliament window was up (it closes the country view as it opens)
        nodes = await self._tree_until(run, PARLIAMENT, depth=1)
        if not nodes:
            raise _Fail("Okno parlamentu zniknęło.", "parliament_window not shown")

        def shown_text(name: str) -> str:
            node = _named(nodes, name)
            return _text(node) if node is not None and _visible(node) else ""

        start = _named(nodes, "start_issue")
        close = _named(nodes, "close_button")
        return Parliament(
            title=shown_text("title"), seats=shown_text("num_seats"), current=shown_text("current_issue"),
            chance_win=shown_text("chance_to_win"), chance_end=shown_text("chance_to_end"),
            start_shown=start is not None and _visible(start), start_enabled=_enabled(start), start_point=_point(start),
            effect=_one_line(shown_text("current_issue_effect")),
            close_point=_point(close) if close is not None and _visible(close) else None,
        )

    async def _read_seats(self, run: _Run) -> list[Seat]:
        """Provinces with a seat. The rows are those of a recording of 2026-12-29: ``province`` and ``bribe_button``, whose
        text is what the seat wants for its vote. An extra: the debates count without it."""
        try:
            rows = _rows(await run.tree(SEATS, depth=2, every=True), "seat_entry")
        except _RegistryBroken:
            raise
        except _Fail as f:
            run.trace.append(f"seats: {f.detail or f.message_pl}")
            return []
        return [Seat(_index(row), name, _text(button := _child(row, "bribe_button")), _enabled(button), _visible(row))
                for row in rows if (name := _text(_child(row, "province")))]

    async def _read_issues(self, run: _Run) -> list[Issue]:
        out = []
        for row in _rows(await run.tree(ISSUE_LIST, depth=2, every=True), "new_issue_entry"):
            button = _child(row, "select_button")
            name = _text(_child(row, "name"))
            if not name:
                continue
            effect = _child(row, "effect")
            out.append(Issue(
                index=_index(row), name=name, effect=_one_line(str(effect.get("text") or "") if effect else ""),
                button=str(button["path"]) if button and button.get("path") else None,
                visible=_visible(row), enabled=_enabled(button),
            ))
        return out

    async def _open_issue_list(self, run: _Run, state: Parliament, fast: bool,
                               back: list[tuple[int, int] | None]) -> list[Issue]:
        """Start Debate, then the issues. ``back`` gets the list's Back point (from the read that sees
        the list shown; no extra read) once the list is up, so the caller can leave through Back."""
        nodes = await run.tree(ISSUE_WINDOW, depth=1)
        if not nodes:
            await run.tap(START_ISSUE, state.start_point, "Rozpocznij debatę", fast=fast)
            back[:] = [None]  # from here on the list may be up
            for attempt in range(POLL_TRIES):
                nodes = await run.tree(ISSUE_WINDOW, depth=1)
                if nodes or attempt + 1 == POLL_TRIES:
                    break
                await run.wait(WAIT_SHORT)
            if not nodes:
                raise _Fail("Nie otworzyła się lista spraw do debaty.", "select_new_issue_window not shown")
        node = _named(nodes, "back")
        back[:] = [_point(node) if node is not None and _visible(node) else None]
        issues = await self._read_issues(run)
        if not issues:
            raise _Fail("Lista spraw do debaty w parlamencie jest pusta.", "no new_issue_entry")
        return issues

    @staticmethod
    def _seats_lines(state: Parliament, seats: list[Seat]) -> list[str]:
        if not seats:
            return ["Nie odczytałem, które prowincje mają miejsca."]
        if not state.current:
            return ["Miejsca w parlamencie mają już: " + ", ".join(s.province for s in seats) + "."]
        # a row the list never showed has a template "enabled" (docs/ui-map-1.37.md), so it says nothing about the vote
        state_of = {s.index: "poza widoczną częścią listy, więc nie wiem, czy już popiera" if not s.visible
                    else "" if s.enabled else "nieaktywny" for s in seats}
        return ["Miejsca (czego prowincja chce za poparcie; nieaktywny przycisk zwykle znaczy, że już popiera): "
                + "; ".join(f"{s.index}. {s.province}: {s.wants or '?'}" + (f" ({state_of[s.index]})" if state_of[s.index] else "")
                            for s in seats) + "."]

    @staticmethod
    def _parliament_lines(state: Parliament) -> list[str]:
        head = f"{state.title or 'Parlament'}: {state.seats or 'liczba miejsc nieznana'}."
        if state.current:
            head += f" Trwa debata — {state.current}"
            if state.chance_win or state.chance_end:
                head += f" (szansa wygranej {state.chance_win or '?'}, szansa zakończenia {state.chance_end or '?'})"
            head += "."
            if state.effect:
                head += f" Efekt po wygranej: {state.effect}"
        else:
            head += " Nie ma debaty."
        return [head]

    async def parliament_issues(self) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            issues: list[Issue] = []
            seats: list[Seat] = []
            state: Parliament | None = None
            fast = False
            back: list[tuple[int, int] | None] = []  # [Back's point] once the issue list may be up
            # a running debate hides the parliament's alert, the only way in: the player's own window stays, also when
            # a stop or a failed read comes before we know whether there is a debate
            already = theirs = await self._drawn(run, PARLIAMENT)
            try:
                fast = await self._open_parliament(run)
                state = await self._read_parliament(run)
                theirs = already and bool(state.current)
                seats = await self._read_seats(run)
                if not state.current and state.start_shown and state.start_enabled:
                    issues = await self._open_issue_list(run, state, fast, back)
            finally:
                if not run.broken and not theirs:
                    remaining = await self._leave_parliament(run, state, fast, (back[0] or True) if back else False)
            lines = self._parliament_lines(state) + self._seats_lines(state, seats)
            if issues:
                lines.append(f"Sprawy do debaty ({len(issues)}):")
                lines += [f"{i.index}. {i.name} — {i.effect}" for i in issues]
            elif not state.current:
                lines.append("Gra nie pozwala teraz rozpocząć debaty (przycisk nieaktywny).")
            if theirs:
                lines.append(SEAT_PRICES)
            else:
                lines.append(self._closed_line(remaining, "Okno parlamentu"))
            return _outcome(lines, "Sprawdziłem parlament")

        return await self.p._guarded(CAP_SETUP, body)

    async def parliament_debate(self, issue: str) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            state: Parliament | None = None
            fast = False
            back: list[tuple[int, int] | None] = []
            try:
                fast = await self._open_parliament(run)
                state = await self._read_parliament(run)
                if state.current:
                    raise _Fail(f"W parlamencie trwa już debata: {state.current}. Nową można zacząć po jej końcu.",
                                "current_issue shown")
                if not state.start_shown or not state.start_enabled:
                    tip = await run.tooltip_at(state.start_point)
                    raise _Fail("Gra nie pozwala teraz rozpocząć debaty" + (f": {tip}" if tip else "."),
                                "start_issue disabled")
                issues = await self._open_issue_list(run, state, fast, back)
                chosen = _pick_by_name(issues, issue, lambda i: i.name, "sprawy w parlamencie")
                shown: list[int] = []

                async def read() -> list[Issue]:
                    rows = await self._read_issues(run)
                    shown[:] = [i.index for i in rows if i.visible]
                    return rows

                pick = await self._reveal(run, ISSUE_LIST, read,
                                          lambda items: next((i for i in items if i.index == chosen.index), None))
                if pick is None or not pick.button:
                    raise _Fail(f"Nie znalazłem przycisku wyboru sprawy „{chosen.name}”.", "no select_button")
                if not pick.enabled:
                    raise _Fail(f"Gra nie pozwala wybrać sprawy „{pick.name}”.", "select_button disabled")
                run.dialog = CONFIRM
                await self._click_row(run, pick.button, pick.index, shown, f"sprawa {pick.name}")
                run.agreed = True  # measured: the pick starts the debate at once, the game asks nothing
                await run.wait(WAIT_OPEN)
                if await run.await_shown(CONFIRM, tries=1):
                    raise _Fail("Gra pokazała nieznane okno potwierdzenia.", "unexpected DefaultConfirm")
                after = state
                for attempt in range(POLL_TRIES):
                    after = await self._read_parliament(run)
                    if after.current and _norm(pick.name) in _norm(after.current):
                        run.took()
                        break
                    if attempt + 1 < POLL_TRIES:
                        await run.wait(WAIT_OPEN)
                else:
                    raise _Fail(f"Wybrałem sprawę „{pick.name}”, ale parlament nie pokazuje jej jako debaty.",
                                f"current_issue {after.current!r}")
            except _Fail as f:
                if back and await self._drawn(run, ISSUE_WINDOW):  # the list covers the parliament's Close
                    await self._issue_list_back(run, None, False)
                await self.p._close_views(run, (CONFIRM, PARLIAMENT))
                return _failure(f.message_pl, f.detail, run, facts)
            remaining = await self._leave_parliament(run, after, fast)
            lines = [f"Rozpocząłem debatę w parlamencie: {pick.name}.", f"Efekt: {pick.effect}"]
            lines += self._parliament_lines(after) + facts
            lines.append(self._closed_line(remaining, "Okno parlamentu"))
            return _outcome(lines, f"Rozpocząłem debatę w parlamencie: {pick.name}")

        return await self.p._guarded(CAP_SETUP, body, acts=True)

    # ================================================================ estates

    @staticmethod
    def _match_estate(estates: list[Estate], query: str) -> Estate:
        names = meant_estates([e.name for e in estates], query)
        if len(names) > 1:
            raise _Fail(unclear_estate(query, names), f"matches: {names}")
        return _pick_by_name(estates, names[0] if names else query, lambda e: e.name, "stany")

    async def estates(self, keep_open: bool = False) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            try:
                _, (estates, crown, actions) = await self.p._on_tab(run, "estates", lambda: self._read_estates(run))
            except _Fail:
                await self._close(run)
                raise
            self.p.seen.crown = (estates, crown, actions)
            remaining = await self._leave(run, VIEWS["estates"], keep_open)
            lines = [f"Stany ({len(estates)}):"] + [f"- {e.line()}" for e in estates]
            lines += self._estates_lines([], crown, actions)[1:]
            lines.append("Ziemia korony w akcjach: zajęcie ziemi bierze 5% ziemi stanom (wszystkie tracą lojalność), "
                         "sprzedaż tytułów daje złoto za 10% ziemi korony, zwołanie sejmiku otwiera wydarzenie.")
            lines.append(crown_thresholds())
            lines.append(self._closed_or_kept(remaining, "Widok stanów", keep_open))
            return self._with_estates(_outcome(lines, "Sprawdziłem stany"), estates, crown)

        return await self.p._guarded(CAP_SETUP, body)

    async def _privileges_label(self, run: _Run) -> str:
        return await run.text(PRIV_WINDOW + "/label") or ""

    async def _free_privilege_slot(self, run: _Run, estate: Estate, estates: list[Estate]) -> None:
        """Clicks the estate's first free privilege slot. Its path comes from an all=true read, so
        the estate row and the slot are clicked by their visible ranks (or by point), never by the
        all-row indices (after a scroll those name another estate's slot)."""
        nodes = await run.tree(f"{estate.path}/privileges_list", depth=2, every=True)
        free = None
        for item in _rows(nodes, "estate_privilege_item"):
            frame = _child(item, "privilege_frame_button")
            granted = _child(item, "privilege_button")
            if granted is not None and _visible(granted):
                # measured 2026-12-10: a granted privilege's icon lies over its slot's frame (the click
                # is refused as covered); the frame of a free slot has no icon shown on it
                continue
            if frame is not None and frame.get("path") and _enabled(frame):
                free = (str(frame["path"]), _index(item))
                break
        if free is None:
            raise _Fail(f"Stan {estate_pl(estate.name)} nie ma wolnego miejsca na przywilej ({estate.privileges}).",
                        "no enabled privilege_frame_button")
        path, index = free
        items = [_index(i) for i in _rows(nodes, "estate_privilege_item") if _visible(i)]
        rows = [e.index for e in estates if e.visible]
        await self._click_row(run, path, index, items, "wolne miejsce na przywilej", segment="estate_privilege_item",
                              outer=(("estate_item", estate.index, rows),))

    async def _open_privileges(self, run: _Run, estate: Estate, estates: list[Estate]) -> None:
        """The privileges window of one estate (through its free privilege slot); checks the window
        does not name another estate (a wrong slot click must not lead to a grant there)."""
        if await self._drawn(run, PRIV_WINDOW):
            if _norm(estate.name) in _norm(await self._privileges_label(run)):
                return
            await run.click(PRIV_CLOSE, "zamknij przywileje", soft=True, retry=False)
            await run.wait(WAIT_SHORT)
        try:
            await self._free_privilege_slot(run, estate, estates)
        except _RegistryBroken:
            raise
        except _Fail as f:
            if not f.detail.endswith(": covered"):
                raise
            # the row sits at the list's edge (measured for the third estate): scroll the estates list
            lists = await run.find_all(ESTATES_LIST, limit=1)
            centre = _point(lists[0]) if lists else None
            if centre is None:
                raise
            await run.call("tongs_scroll", {"steps": -5 if estate.index > 1 else 5, "x": centre[0], "y": centre[1]})
            await run.wait(WAIT_SHORT)
            estates = (await self._read_estates(run))[0]  # visible flags may change with the scroll
            estate = next((e for e in estates if e.index == estate.index), estate)
            await self._free_privilege_slot(run, estate, estates)
        await run.wait(WAIT_OPEN)
        if not await self._drawn(run, PRIV_WINDOW, tries=POLL_TRIES):
            raise _Fail("Nie otworzyło się okno przywilejów.", "estate_privileges_window not shown")
        label = _norm(await self._privileges_label(run))
        others = [e.name for e in estates if _norm(e.name) != _norm(estate.name) and _norm(e.name) in label]
        if label and others and _norm(estate.name) not in label:
            raise _Fail(f"Otworzyły się przywileje innego stanu ({others[0]}), a nie {estate_pl(estate.name)}; "
                        "niczego nie nadałem.", f"estate_privileges_window label {label!r}")

    async def _read_privileges(self, run: _Run) -> list[Privilege]:
        out = []
        for row in _rows(await run.tree(PRIV_LIST, depth=3, every=True), "estate_privilege_entry"):
            title = _text(_child(row, "title"))
            if not title:
                continue
            button = _child(row, "privilege_button")
            out.append(Privilege(
                index=_index(row), title=title,
                modifiers=_strip_head(str((_child(row, "modifiers") or {}).get("text") or ""), "modifiers"),
                effects=_strip_head(str((_child(row, "effects") or {}).get("text") or ""), "effects", "effect"),
                cooldown=_text(_child(row, "cooldown")), loyalty=_text(_child(row, "loyalty")),
                influence=_text(_child(row, "influence")), landshare=_text(_child(row, "landshare")),
                max_absolutism=_text(_child(row, "max_absolutism")),
                button=str(button["path"]) if button and button.get("path") else None, point=_point(button),
                visible=_visible(row), enabled=_enabled(button),
            ))
        return out

    async def _all_privileges(self, run: _Run) -> tuple[list[Privilege], set[int]]:
        """Every privilege, scrolling down so each row is seen once (a row never shown has a
        template enabled flag). The mouse wheel over the list moves it one row per step (measured,
        one call instead of a click per row); the list's down button is the fallback. Returns them
        and the indices whose enabled flag was seen."""
        privileges = await self._read_privileges(run)
        seen = {p.index for p in privileges if p.visible}
        known: dict[int, Privilege] = {p.index: p for p in privileges if p.visible}
        lists = await run.find_all(PRIV_LIST, limit=1)
        centre = _point(lists[0]) if lists else None
        down = SCROLL_BUTTON.format(list=PRIV_LIST, button="downButton")
        page = max(1, len(seen))
        for _ in range(MAX_SCROLLS):
            if len(seen) >= len(privileges):
                break
            if centre is not None:
                answer = await run.call("tongs_scroll", {"steps": -page, "x": centre[0], "y": centre[1]})
            else:
                answer = await run.click(down, "przewinięcie listy", soft=True, retry=False)
            if answer.get("ok") is not True:
                break
            await run.wait(WAIT_SHORT)
            now = await self._read_privileges(run)
            visible = {p.index for p in now if p.visible}
            known.update({p.index: p for p in now if p.visible})
            privileges = now
            if visible <= seen:
                if centre is not None:
                    centre = None  # the wheel did nothing here: try the button
                    continue
                break  # nothing new: the end of the list
            seen |= visible
        merged = [known.get(p.index, p) for p in privileges]
        return merged, seen

    async def estate_privileges(self, estate_name: str, keep_open: bool = False) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            try:
                _, (estates, crown, _) = await self.p._on_tab(run, "estates", lambda: self._read_estates(run))
                estate = self._match_estate(estates, estate_name)
                await self._open_privileges(run, estate, estates)
                privileges, seen = await self._all_privileges(run)
                await run.click(PRIV_CLOSE, "zamknij przywileje", soft=True, retry=False)
                await run.wait(WAIT_SHORT)
                stuck = await self._drawn(run, PRIV_WINDOW)
            except _Fail:
                await self._close(run)
                raise
            self.p.seen.privileges[fold(estate.name)] = (estate.name, privileges, seen)
            keep = keep_open and not stuck
            remaining = await self._close(run) if stuck else await self._leave(run, VIEWS["estates"], keep)
            lines = [f"Przywileje stanu {estate_pl(estate.name)} ({estate.privileges}); ziemia korony ujemna = "
                     "korona traci ziemię:",
                     f"Ziemie korony: {crown or '?'}{self._crown_effect(crown)}. {crown_thresholds()}"]
            lines += [p.line(p.index in seen) for p in privileges]
            if not privileges:
                lines.append("Lista przywilejów jest pusta.")
            lines.append(self._closed_or_kept(remaining, "Okno przywilejów", keep))
            return self._with_estates(
                _outcome(lines, f"Sprawdziłem przywileje stanu: {estate_short(estate.name, self.p.seen.estates)}"), estates, crown)

        return await self.p._guarded(CAP_SETUP, body)

    @staticmethod
    def _match_privilege(listed: list[Privilege], title: str, expect: Mapping[str, str] | None) -> Privilege:
        """The privilege with exactly this title (a part of it could be another one), and with what the player saw:
        checked once its row is on screen, as a hidden one may show the texts of a template. Raises _Fail."""
        found = [p for p in listed if fold(p.title) == fold(title)]
        if len(found) != 1:
            have = ", ".join(p.title for p in listed) or "nic"
            raise _moved_on(f"na liście nie ma już przywileju „{title}”", f"listed: {have}") if expect is not None else \
                _Fail(f"Nie ma przywileju „{title}” na liście tego stanu. Dostępne: {have}.", "no such title")
        for key in PRIVILEGE_SHOWN if expect is not None and found[0].visible else ():
            if not _same_shown(key, (expect or {})[key], getattr(found[0], key)):
                raise _moved_on(f"przywilej „{found[0].title}” ma teraz inne skutki", f"{key} {getattr(found[0], key)!r}")
        return found[0]

    @staticmethod
    def _check_grant(title: str, desc: str, privilege: str, listed: list[str], estate: str) -> None:
        """The dialog grants this privilege to this estate. Only its first question counts: the effects below
        it name other estates too."""
        asked = fold(desc).split("?")[0]
        if (fold(title) != GRANT_TITLE or not says(asked, privilege, listed)
                or not says(asked.replace(fold(privilege), " "), estate)):
            raise _Fail(f"Gra pyta o coś innego niż przywilej „{privilege}” dla stanu {estate_pl(estate)}.",
                        f"DefaultConfirm {title!r}: {desc!r}")

    async def privilege_grant(self, estate_name: str, privilege: str, keep_open: bool = False,
                              expect: Mapping[str, str] | None = None) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            try:
                _, (estates, crown_before, _) = await self.p._on_tab(run, "estates", lambda: self._read_estates(run))
                estate = self._match_estate(estates, estate_name)
                if expect is not None and fold(estate.name) != fold(estate_name):
                    raise _moved_on(f"nie widzę już stanu {estate_name}", f"estates: {[e.name for e in estates]}")
                await self._open_privileges(run, estate, estates)
                listed = await self._read_privileges(run)
                chosen = self._match_privilege(listed, privilege, expect)
                shown: list[int] = []

                async def read() -> list[Privilege]:
                    rows = await self._read_privileges(run)
                    shown[:] = [p.index for p in rows if p.visible]
                    return rows

                # by title, never by its number: the list may be in another order than a read ago
                pick = await self._reveal(run, PRIV_LIST, read,
                                          lambda items: self._match_privilege(items, chosen.title, expect))
                if pick is None or not pick.button:
                    raise _Fail(f"Nie znalazłem przycisku przywileju „{chosen.title}”.", "no privilege_button")
                if not pick.enabled:
                    raise _not_allowed(f"Gra nie pozwala nadać przywileju „{pick.title}”",
                                       await run.tooltip_at(pick.point), facts, "privilege_button disabled")
                facts.append(f"Przywilej: {pick.line(True)}")
                run.picks(CONFIRM)
                await self._click_row(run, pick.button, pick.index, shown, f"przywilej {pick.title}")
                title, desc = await self._question(run, CONFIRM, "Po wyborze przywileju nie pojawiło się okno potwierdzenia.")
                self._check_grant(title, desc, chosen.title, [p.title for p in listed], estate.name)
                cost = re.search(r"cost you\D{0,8}(\d+)", fold(desc))
                if expect is not None and cost and int(cost.group(1)):
                    raise _moved_on(f"za ten przywilej gra chce punktów administracyjnych: {cost.group(1)}", f"{desc!r}")
                await run.confirm(CONFIRM, "Ok w oknie przywileju",
                                  "Okno potwierdzenia przywileju nie zamknęło się po kliknięciu Ok.", expect=desc)
                if await self._drawn(run, PRIV_WINDOW):
                    await run.click(PRIV_CLOSE, "zamknij przywileje", soft=True, retry=False)
                    await run.wait(WAIT_SHORT)
                after_estate = estate
                crown_after = crown_before
                for attempt in range(POLL_TRIES):
                    estates_after, crown_after, _ = await self._read_estates(run)
                    after_estate = next((e for e in estates_after if e.index == estate.index), estate)
                    if (after_estate.privileges, after_estate.loyalty) != (estate.privileges, estate.loyalty):
                        run.took()
                        break
                    if attempt + 1 < POLL_TRIES:
                        await run.wait(WAIT_OPEN)
                else:
                    raise _Fail(f"Potwierdziłem przywilej „{pick.title}”, ale stan {estate.name} się nie zmienił.",
                                "privileges count and loyalty unchanged")
            except _Fail as f:
                await self._close(run)
                return _failure(f.message_pl, f.detail, run, facts)
            remaining = await self._leave(run, VIEWS["estates"], keep_open)
            lines = [f"Nadałem przywilej „{pick.title}” stanowi {estate_pl(estate.name)}.",
                     f"Przywileje: {estate.privileges} → {after_estate.privileges}; lojalność: {estate.loyalty} → "
                     f"{after_estate.loyalty}; wpływ: {estate.influence} → {after_estate.influence}.",
                     f"Ziemie korony: {crown_before or '?'} → {crown_after or '?'}."] + facts
            lines.append(self._closed_or_kept(remaining, "Widok stanów", keep_open))
            who = estate_short(estate.name, [e.name for e in estates])
            return self._with_estates(_outcome(lines, f"Nadałem przywilej „{pick.title}” stanowi: {who}"), estates_after, crown_after)

        return await self.p._guarded(CAP_SETUP, body, acts=True)

    @staticmethod
    def _check_crown(title: str, desc: str, action: str) -> None:
        """The dialog's title names this action. An unknown title or an empty text is cancelled."""
        asked = _crown_action_of(title)
        if asked != action or not fold(desc):
            what = f"inną akcję ({CROWN_PL[asked]})" if asked and asked != action else "coś innego"
            raise _Fail(f"Gra pyta o {what} niż {CROWN_PL[action]}.",
                        f"DefaultConfirm {title!r}: {desc!r}")

    async def _crown_moved(self, run: _Run, before: str | None) -> tuple[list[Estate], str | None]:
        """The estates and the crown land share once it is not ``before`` any more. Raises _Fail."""
        for attempt in range(POLL_TRIES):
            estates, crown, _ = await self._read_estates(run)
            if crown is not None and before is not None and crown != before:
                run.took()
                return estates, crown
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_OPEN)
        raise _Fail("Potwierdziłem, ale nie widzę zmiany ziem korony.", f"crown land {before!r} -> {crown!r}")

    async def crown_land(self, action: str, keep_open: bool = False,
                         expect: Mapping[str, str] | None = None) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            try:
                gold_before = parse_number(await run.text("topbar/text_gold"))
                events_before = {str(e.get("title") or e.get("id")) for e in await self._events(run)}
                _, (estates, crown_before, actions) = await self.p._on_tab(run, "estates", lambda: self._read_estates(run))
                share, shown_share = parse_number(crown_before), parse_number((expect or {}).get("crown"))
                if shown_share is not None and (share is None or abs(share - shown_share) > 1):
                    raise _moved_on(f"ziemie korony to teraz {crown_before or '?'}, a nie {fmt(shown_share)}%")
                known = (expect or {}).get("rebels")
                if known is not None and (new := [e for e in estates_at_risk(estates) if e not in known.split("; ")]):
                    raise _moved_on(f"po zajęciu ziemi może się teraz zbuntować także: {', '.join(new)}")
                act = next((a for a in actions if a.key == action), None)
                if act is None:
                    raise _Fail(f"Nie widzę akcji ziem korony: {CROWN_PL[action]}.",
                                f"actions: {[a.key for a in actions]}")
                if not act.enabled:
                    raise _not_allowed(f"Gra nie pozwala teraz na: {CROWN_PL[action]}",
                                       await run.tooltip_at(act.point), facts, "interaction_button disabled")
                shown = [a.index for a in actions if a.visible]
                run.picks(CONFIRM)
                await self._click_row(run, act.path, act.index, shown, CROWN_PL[action],
                                      segment="crown_land_interaction_item")
                title, desc = await self._question(
                    run, CONFIRM, f"Po kliknięciu „{CROWN_PL[action]}” nie pojawiło się okno potwierdzenia.")
                self._check_crown(title, desc, action)
                facts.append(f"Okno gry „{title}”: {_one_line(desc, 600)}")
                await run.confirm(CONFIRM, "Ok", "Okno potwierdzenia nie zamknęło się po kliknięciu Ok.", expect=desc)
                await run.wait(WAIT_OPEN)
                events: list[dict[str, Any]] = []
                for attempt in range(POLL_TRIES if action == "summon_diet" else 1):
                    events = await self.p._extra(self._events(run)) or []
                    if action != "summon_diet" or any(str(e.get("title") or e.get("id")) not in events_before for e in events):
                        break
                    await run.wait(WAIT_OPEN)
                new_events = [e for e in events if str(e.get("title") or e.get("id")) not in events_before]
                gold_after = await self.p._extra(self.p._gold(run))
                if action == "summon_diet":
                    if new_events:
                        run.took()
                    estates_after, crown_after = (await self.p._extra(self._read_estates(run)) or (estates, crown_before))[:2]
                else:
                    estates_after, crown_after = await self._crown_moved(run, crown_before)
            except _Fail as f:
                await self._close(run)
                return _failure(f.message_pl, f.detail, run, facts)
            if new_events:  # measured: an event window covers the estates view's close button; slow path
                remaining = await self._close(run)
            else:
                remaining = await self._leave(run, VIEWS["estates"], keep_open)
            keep = keep_open and not new_events
            lines = [f"{CROWN_DONE_PL[action]}.", f"Ziemie korony: {crown_before or '?'} → {crown_after or '?'}.",
                     "Stany po akcji: " + "; ".join(e.line() for e in estates_after) + "."]
            if gold_before is not None and gold_after is not None and gold_after != gold_before:
                lines.append(f"Skarbiec: {gold_before:g} → {gold_after:g} dukatów.")
            lines += facts
            if new_events:
                lines.append("Otworzyły się wydarzenia (opcji NIE wybrałem; wybiera ją gracz):")
                lines += [f"- {self._event_line(e)}" for e in new_events]
            elif action == "summon_diet":
                lines.append("Nie widzę nowego wydarzenia sejmiku; sprawdź otwarte wydarzenia.")
            lines.append(self._closed_or_kept(remaining, "Widok stanów", keep))
            summary = CROWN_DONE_PL[action]
            if action == "summon_diet":
                summary += ": wybierz teraz propozycję w oknie wydarzenia" if new_events else \
                    ", ale nie widzę okna z propozycjami. Sprawdź w grze"
            if action == "sell_titles" and gold_before is not None and gold_after is not None and gold_after > gold_before:
                summary += f" (+{ducats(round(gold_after - gold_before))})"
            return self._with_estates(_outcome(lines, summary), estates_after, crown_after)

        return await self.p._guarded(CAP_SETUP, body, acts=True)

    # ================================================================ budget

    async def budget_set(self, key: str, percent: int, keep_open: bool = False,
                         expect: Mapping[str, str] | None = None) -> ToolOutcome:
        name_pl = SLIDER_PL[key]

        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            try:
                _, sliders = await self.p._on_tab(run, "economy", lambda: self._read_sliders(run))
                slider = next((s for s in sliders if s.key == key), None)
                if slider is None:
                    have = ", ".join(s.label for s in sliders) or "brak"
                    raise _Fail(f"Nie widzę suwaka: {name_pl}.", f"sliders: {have}")
                before = slider.percent
                if expect is not None and abs(before - float(expect["before"])) > 1:
                    raise _moved_on(f"{name_pl} stoi teraz na {before:.0f}%, a nie na {expect['before']}%")
                after = before
                aim = float(percent)
                clicks = 0
                turned = False  # the knob has moved: until then the start is not taken for the goal
                # 0% and 100% exactly (the ends are reachable); elsewhere within the tolerance
                close_enough = 1.0 if percent in (0, 100) else SLIDER_TOLERANCE
                while abs(after - percent) > (close_enough if turned else 1.0):
                    if clicks >= SLIDER_CLICKS:
                        raise _Fail(f"Suwak „{name_pl}” stoi na {after:.0f}%, a miał na {percent}%.",
                                    f"knob {after:.1f}% after {clicks} clicks")
                    x, y = slider.x_for(aim), slider.y
                    with run.hold():  # point, check and click with the real mouse blocked
                        cursor, _ = await run.point_at(x, y)
                        widget = str(cursor.get("widget") or "") if cursor else ""
                        if not _under(widget, slider.path):
                            raise _Fail(f"Coś zasłania suwak „{name_pl}”, więc nie kliknąłem.",
                                        f"cursor widget {widget or None!r} at ({x},{y})")
                        clicked = await run.call("tongs_click_point", {"x": x, "y": y, "button": "left"})
                    run.sent(clicked)
                    if clicked.get("ok") is not True:
                        raise _Fail(f"Gra odmówiła kliknięcia w suwak „{name_pl}”.", str(clicked.get("error")))
                    clicks += 1
                    await run.wait(WAIT_SHORT)
                    again = next((s for s in await self._read_sliders(run) if s.key == key), None)
                    if again is None:
                        raise _Fail(f"Suwak „{name_pl}” zniknął po kliknięciu.", "slider gone")
                    moved = abs(again.knob[0] - slider.knob[0]) >= 1
                    turned = turned or moved
                    slider, after = again, again.percent
                    if moved and percent not in (0, 100):
                        aim = max(0.0, min(100.0, aim + (percent - after)))  # correct the aim
                    # a click that did not move the knob is simply repeated (measured: some do not take)
                if clicks:
                    run.took()
            except _Fail as f:
                await self._close(run)
                return _failure(f.message_pl, f.detail, run, facts)
            remaining = await self._leave(run, VIEWS["economy"], keep_open)
            if clicks == 0:
                lines = [f"Suwak „{name_pl}” już stał na {before:.0f}% (cel {percent}%), niczego nie zmieniałem."]
                summary = f"Sprawdziłem suwak budżetu: {name_pl} {before:.0f}%"
            else:
                lines = [f"Ustawiłem suwak „{name_pl}”: {before:.0f}% → {after:.0f}% (cel {percent}%).",
                         "Kwota w budżecie zmieni się od następnego dnia gry."]
                summary = f"Ustawiłem suwak budżetu: {name_pl} {after:.0f}%"
            lines.append(self._closed_or_kept(remaining, "Widok gospodarki", keep_open))
            return _outcome(lines, summary)

        return await self.p._guarded(CAP_SETUP, body, acts=True)

    # ================================================================ generals

    async def _leader_names(self, run: _Run) -> list[str]:
        return [t for t in (_text(m) for m in await run.find_all(LEADER_NAMES, limit=40)) if t]

    async def _read_leader_panel(self, run: _Run) -> list[LeaderEntry]:
        out = []
        for row in _walk(await run.tree(LEADER_PANEL_LIST, depth=3, every=True)):
            if not _base(row).startswith("leader_entry") or _base(row) == "leader_entry_button":
                continue
            name = _text(_child(row, "leader_name"))
            button = _child(row, "leader_entry_button")
            if name and button is not None and button.get("path"):
                out.append(LeaderEntry(_index(row), name, str(button["path"]), _visible(row), _enabled(button)))
        return out

    def _check_general(self, title: str, desc: str, shown: float) -> float:
        """The dialog recruits a general, for a price the game names and the player saw. Returns the price."""
        price = _mil_price(desc)
        if fold(title) != LEADER_TITLE or price is None or says(desc, "conquistador"):
            raise _Fail("Gra pyta o coś innego niż nowy generał.",
                        f"ConfirmAndNameLeaderDialog {title!r}: {desc!r}")
        if price > shown + PRICE_SLACK:
            self.p.general_cost = price
            raise _moved_on(f"generał kosztuje teraz {mil_points(price)}, a nie {fmt(shown)}", f"{desc!r}")
        return price

    async def general_recruit(self, assign_to: str | None, expect: Mapping[str, str] | None = None) -> ToolOutcome:
        async def body(run: _Run) -> ToolOutcome:
            facts: list[str] = []
            assigned = ""
            try:
                mil_before = await self._mil(run)
                await self._open_tab(run, "military")
                before = await self._leader_names(run)
                label_before = await run.text(ARMY_LABEL) or ""
                limit = parse_ratio(label_before)
                if limit is None:
                    raise _Fail("Nie widzę, ilu generałów możesz mieć, więc nie werbuję.", f"army_label {label_before!r}")
                if expect is not None and str(limit[0]) != expect["generals"]:
                    raise _moved_on(f"liczba Twoich generałów to teraz {limit[0]}, a nie {expect['generals']}")
                if limit[0] >= limit[1]:
                    raise _Fail(f"Limit generałów jest pełny ({limit[0]} z {limit[1]}), więc nie werbuję następnego.",
                                f"army_label {label_before!r}")
                buttons = await run.find_all(RECRUIT_GENERAL, limit=2)
                if not buttons:
                    raise _Fail("Nie widzę przycisku rekrutacji generała.", "button_recruit_general missing")
                if not _enabled(buttons[0]):
                    tip = await run.tooltip_at(_point(buttons[0]))
                    price = _mil_price(tip) or self.p.general_cost
                    if mil_before is None or mil_before >= price:
                        raise _not_allowed("Gra nie pozwala teraz zwerbować generała", tip, facts,
                                           "button_recruit_general disabled")
                    raise _Fail(f"Nie mogę zwerbować generała: masz {mil_points(mil_before)}, a generał kosztuje "
                                f"{fmt(price)}.", "button_recruit_general disabled")
                run.picks(LEADER_DIALOG)
                await run.click(RECRUIT_GENERAL, "rekrutacja generała")
                title, desc = await self._question(run, LEADER_DIALOG,
                                                   "Po kliknięciu rekrutacji nie pojawiło się okno nowego generała.")
                shown = parse_number(expect["price"]) if expect is not None else None
                self._check_general(title, desc, shown if shown is not None else float("inf"))
                facts.append(f"Okno gry: {title}: {_one_line(desc)}")
                await run.confirm(LEADER_DIALOG, "Ok w oknie nowego generała",
                                  "Okno nowego generała nie zamknęło się po kliknięciu Ok.", expect=desc)
                new: list[str] = []
                for attempt in range(POLL_TRIES):
                    after = await self._leader_names(run)
                    new = [n for n in after if n not in before]
                    if new:
                        run.took()
                        break
                    if attempt + 1 < POLL_TRIES:
                        await run.wait(WAIT_OPEN)
                mil_after = await self.p._extra(self._mil(run))
                label_after = await self.p._extra(run.text(ARMY_LABEL)) or ""
                if not new and not (mil_before is not None and mil_after is not None and mil_after < mil_before):
                    raise _Fail("Potwierdziłem rekrutację, ale nie widzę nowego generała ani wydanych punktów wojskowych.",
                                "no new leader")
                run.took()
                general = new[0] if new else ""
                facts.append(f"Punkty MIL: {fmt(mil_before)} → {fmt(mil_after)}; generałowie: {label_before or '?'} → "
                             f"{label_after or '?'}.")
                if assign_to:
                    if not general:
                        raise _Fail("Generała zatrudniłem, ale nie odczytałem jego imienia, więc go nie przydzieliłem.",
                                    "new leader name unknown")
                    assigned = await self._assign(run, general, assign_to, facts)
            except _Fail as f:
                await self._leave_units(run)
                await self._close(run, (SINGLE_UNIT, MULTI_UNIT))
                return _failure(f.message_pl, f.detail, run, facts)
            await self._leave_units(run)
            remaining = await self._close(run, (SINGLE_UNIT, MULTI_UNIT))
            who = general or "(imienia nie odczytałem)"
            lines = [f"Zatrudniłem generała: {who}." + (f" Dowodzi teraz: {assigned}." if assigned else "")] + facts
            lines.append(self._closed_line(remaining, "Widoki"))
            summary = f"Zatrudniłem generała: {who}" + (f", dowodzi: {assigned}" if assigned else "")
            return _outcome(lines, summary)

        return await self.p._guarded(CAP_SETUP, body, acts=True)

    async def _assign(self, run: _Run, general: str, army: str, facts: list[str]) -> str:
        """Selects the army and gives it the general; checks tongs_units. Returns the army's name."""
        units = await self.p._units(run)
        unit = self.p._match_unit(units, army)
        name = str(unit.get("name") or f"id {unit.get('id')}")
        leader_before = unit.get("leader")
        await self._close(run)  # the country view would cover the unit panel
        run.cleanup = False
        unique = sum(1 for u in units if _norm(u.get("name")) == _norm(name)) == 1
        how = await self.p._select_unit(run, unit, unique)
        await run.click(LEADER_BUTTON, f"dowódca armii {name}")
        await run.wait(WAIT_OPEN)
        if not await self._drawn(run, LEADER_PANEL, tries=POLL_TRIES):
            raise _Fail("Nie otworzyła się lista dowódców armii.", "leader_selection_panel not shown")
        shown: list[int] = []

        async def read() -> list[LeaderEntry]:
            rows = await self._read_leader_panel(run)
            shown[:] = [e.index for e in rows if e.visible]
            return rows

        pick = await self._reveal(run, LEADER_PANEL_LIST, read,
                                  lambda items: next((e for e in items if _norm(e.name) == _norm(general)), None))
        if pick is None or not pick.button:
            raise _Fail(f"Na liście dowódców nie ma generała {general}.", "leader not in leader_selection_panel")
        await self._click_row(run, pick.button, pick.index, shown, f"generał {general}")
        run.agreed = True
        await run.wait(WAIT_OPEN)
        for attempt in range(POLL_TRIES):
            now = next((u for u in await self.p._units(run) if str(u.get("id")) == str(unit.get("id"))), None)
            leader = now.get("leader") if now is not None else None
            # a new commander: an army that had one before must show another one now
            if leader not in (None, "", 0) and str(leader) != str(leader_before):
                run.took()
                facts.append(f"Armię {name} zaznaczyłem przez: {how}; tongs_units podaje dowódcę (id {leader}).")
                return name
            if attempt + 1 < POLL_TRIES:
                await run.wait(WAIT_OPEN)
        raise _Fail(f"Wybrałem generała {general} dla armii {name}, ale gra nie podaje jej nowego dowódcy.",
                    f"tongs_units leader unchanged ({leader_before!r})")

    async def _leave_units(self, run: _Run) -> None:
        """Best effort: leader list back, army deselected (never the disband button)."""
        if run.broken:
            return
        try:
            if await self._drawn(run, LEADER_PANEL):
                await run.click(LEADER_PANEL_BACK, "Wróć", soft=True, retry=False)
                await run.wait(WAIT_SHORT)
            if await self._drawn(run, MULTI_UNIT):
                await run.click(UNIT_DESELECT, "odznacz jednostki", soft=True, retry=False)
                await run.wait(WAIT_SHORT)
        except _Fail as f:
            run.trace.append(f"leave units: {f.detail or f.message_pl}")
