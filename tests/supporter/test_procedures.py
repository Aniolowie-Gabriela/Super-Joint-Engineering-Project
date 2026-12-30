"""Procedury gry (eu4_supporter.game.procedures) na atrapie Tongs: drzewo widżetów jako maszyna stanów."""

from __future__ import annotations

import contextlib
import fnmatch
import itertools
import json
from collections.abc import Callable, Iterator
from typing import Any

import jsonschema
import pytest

from eu4_supporter.config import data_dir
from eu4_supporter.game.alert_names import FILE, AlertNames
from eu4_supporter.game.procedures import (
    PROCEDURE_NAMES,
    PROCEDURE_SPECS,
    GameProcedures,
    _Run,
    parse_number,
    parse_ratio,
    raw_from_bridge,
)
from eu4_supporter.game.setup_specs import SETUP_NAMES, SETUP_SPECS

_points = itertools.count(1)


def w(name: str, *children: dict[str, Any], text: str | None = None, enabled: bool | None = None,
      visible: bool = True, index: int | None = None, kind: str = "button",
      on_click: Callable[[], Any] | None = None, tooltip: str | None = None, **extra: Any) -> dict[str, Any]:
    """Widget like Tongs shows it; click points are unique so a point names its widget.
    ``extra`` are more public fields (sprite, frame)."""
    k = next(_points)
    node: dict[str, Any] = {
        "name": name, "type": kind, "visible": visible, "children": list(children),
        "click_point": {"x": 100 + k % 1500, "y": 100 + k // 1500}, "_index": index, **extra,
    }
    if text is not None:
        node["text"] = text
    if enabled is not None:
        node["enabled"] = enabled
    if on_click is not None:
        node["_on_click"] = on_click
    if tooltip is not None:
        node["_tooltip"] = tooltip
    return node


def _label(node: dict[str, Any]) -> str:
    return node["name"] + (f"[{node['_index']}]" if node.get("_index") else "")


def _public(node: dict[str, Any], depth: int | None = None, everything: bool = False,
            points: bool = True) -> dict[str, Any]:
    out = {k: v for k, v in node.items() if not k.startswith("_") and k != "children"}
    if not points:
        out.pop("click_point", None)
    if depth is None:
        return out
    kids = [c for c in node["children"] if c["visible"] or everything]
    if depth > 0:
        out["children"] = [_public(c, depth - 1, everything, points) for c in kids]
    else:
        out["children_count"] = len(kids)
    return out


class FakeTongs:
    """Scripted Tongs: top-level windows, selector matching, clicks that change the tree."""

    def __init__(self) -> None:
        self.windows: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.refusals: dict[str, list[str]] = {}       # path -> errors given before clicking works
        self.units: list[dict[str, Any]] = []
        self.countries: dict[str, dict[str, Any]] = {}
        self.player = "POL"
        self.pointer: tuple[int, int] | None = None
        self.cursor: Callable[[tuple[int, int] | None], dict[str, Any]] = lambda p: {
            "province": None, "unit": None, "over_map": False, "inside": True}
        self.on_point_click: Callable[[int, int, str], None] = lambda x, y, b: None
        self.on_open: Callable[[int], None] = lambda pid: None
        self.camera: int | None = None
        self.size = (1920, 1080)
        self.on_escape: Callable[[], bool] = lambda: False  # True: Escape closed something
        self.owner = "mouse"                 # who has the game's pointer: "tongs" after move/click
        self.steal_reads: set[int] = set()   # tongs_cursor reads (1-based) at which the real mouse took it
        self.on_steal: Callable[[], None] = lambda: None
        self.on_goto: Callable[[int], int] = lambda pid: pid  # where the camera ends up (drift)
        self.tree_points = True              # False: tongs_ui_tree without click points
        self.not_drawn: set[str] = set()     # top-level windows in the tree that the game does not draw
        self.covers: dict[str, str] = {}     # widget path -> what tongs_cursor sees over its click point
        self.keys: dict[str, Callable[[], None]] = {}  # key name -> what it does (none: the key does nothing)
        self.paused: bool | None = None      # tongs_state's "paused"; None: no tongs_state (old Tongs)

    # ---- tree

    def window(self, name: str) -> dict[str, Any] | None:
        return next((x for x in self.windows if x["name"] == name), None)

    def open(self, node: dict[str, Any]) -> None:
        self.close(node["name"])
        self.windows.append(node)

    def close(self, *names: str) -> None:
        self.windows = [x for x in self.windows if x["name"] not in names]

    def names(self) -> list[str]:
        return [x["name"] for x in self.windows if x["visible"]]

    def _paths(self) -> None:
        def walk(node: dict[str, Any], parent: str) -> None:
            node["path"] = f"{parent}/{_label(node)}" if parent else _label(node)
            for child in node["children"]:
                walk(child, node["path"])
        for top in self.windows:
            walk(top, "")

    def match(self, selector: str, everything: bool = False) -> list[dict[str, Any]]:
        self._paths()
        steps: list[tuple[bool, str]] = []
        desc = False
        for token in selector.split("/"):
            if token == "":
                desc = True
                continue
            steps.append((desc, token))
            desc = False

        def below(node: dict[str, Any]) -> list[dict[str, Any]]:
            out = []
            for child in node["children"]:
                if child["visible"] or everything:
                    out.append(child)
                    out += below(child)
            return out

        def fits(node: dict[str, Any], pattern: str) -> bool:
            if "[" in pattern:
                return _label(node).lower() == pattern.lower()
            return fnmatch.fnmatchcase(node["name"].lower(), pattern.lower())

        current = [{"children": self.windows, "visible": True, "name": ""}]
        for desc, pattern in steps:
            found: list[dict[str, Any]] = []
            for node in current:
                pool = below(node) if desc else [c for c in node["children"] if c["visible"] or everything]
                found += [c for c in pool if fits(c, pattern) and all(c is not f for f in found)]
            current = found
        return current

    def node(self, path: str) -> dict[str, Any]:
        found = self.match(path)
        assert len(found) == 1, (path, len(found))
        return found[0]

    def hidden_too(self, path: str) -> dict[str, Any]:
        """A widget by its exact path, shown or not."""
        self._paths()
        stack = list(self.windows)
        while stack:
            n = stack.pop()
            if n["path"] == path:
                return n
            stack += n["children"]
        raise AssertionError(path)

    def widget_at(self, point: tuple[int, int] | None) -> str | None:
        """Path of the widget whose click point this is (shown or not), like tongs_cursor's widget."""
        hit = self.node_at(point)
        if hit is None or hit["path"].split("/", 1)[0] in self.not_drawn:
            return None
        return self.covers.get(hit["path"], hit["path"])

    def node_at(self, point: tuple[int, int] | None) -> dict[str, Any] | None:
        self._paths()
        stack = list(self.windows)
        while stack:
            n = stack.pop()
            stack += n["children"]
            cp = n["click_point"]
            if point is not None and (cp["x"], cp["y"]) == tuple(point):
                return n
        return None

    def text_of(self, path: str) -> str:
        return self.node(path).get("text", "")

    def set_text(self, path: str, text: str) -> None:
        self.node(path)["text"] = text

    # ---- the raw call

    def clicks(self) -> list[str]:
        return [a["selector"] for n, a in self.calls if n == "tongs_ui_click"]

    def count(self, name: str) -> int:
        return sum(1 for n, _ in self.calls if n == name)

    async def __call__(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(args)))
        match name:
            case "tongs_ui_find":
                every = bool(args.get("all"))
                return {"ok": True, "matches": [_public(m) for m in self.match(args["selector"], every)]}
            case "tongs_ui_tree":
                every = bool(args.get("all"))
                tops = self.match(args["selector"], every) if args.get("selector") else \
                    [x for x in self.windows if x["visible"]]
                self._paths()
                return {"ok": True, "truncated": False,
                        "widgets": [_public(t, args.get("depth", 64), every, self.tree_points) for t in tops]}
            case "tongs_ui_click":
                found = self.match(args["selector"])
                if not found:
                    hidden = self.match(args["selector"], everything=True)
                    return {"ok": False, "error": "not_visible" if hidden else "not_found"}
                if len(found) > 1:
                    return {"ok": False, "error": "ambiguous"}
                target = found[0]
                if target["path"].split("/", 1)[0] in self.not_drawn:
                    return {"ok": False, "error": "covered", "covered_by": None}
                pending = self.refusals.get(target["path"])
                if pending:
                    return {"ok": False, "error": pending.pop(0)}
                if target.get("enabled") is False:
                    return {"ok": False, "error": "disabled"}
                if "_on_click" in target:
                    target["_on_click"]()
                return {"ok": True, "path": target["path"]}
            case "tongs_move":
                self.pointer = (args["x"], args["y"])
                self.owner = "tongs"
                self.close("ToolTip")
                self._paths()
                for top in list(self.windows):
                    stack = [top]
                    while stack:
                        n = stack.pop()
                        stack += n["children"]
                        cp = n["click_point"]
                        if n.get("_tooltip") and (cp["x"], cp["y"]) == self.pointer:
                            self.open(w("ToolTip", text=n["_tooltip"], kind="text"))
                return {"ok": True}
            case "tongs_cursor":
                if self.count("tongs_cursor") in self.steal_reads:
                    self.owner = "mouse"
                    self.on_steal()
                return {"ok": True, "point": self.pointer, "pointer": self.owner,
                        "widget": self.widget_at(self.pointer), **self.cursor(self.pointer)}
            case "tongs_click_point":
                self.pointer = (args["x"], args["y"])
                self.owner = "tongs"
                hit = self.node_at(self.pointer)
                if (args.get("button", "left") == "left" and hit is not None and "_on_click" in hit
                        and self.widget_at(self.pointer) == hit["path"] and hit.get("enabled") is not False):
                    hit["_on_click"]()  # a point click reaches a widget only where the cursor sees it
                self.on_point_click(args["x"], args["y"], args.get("button", "left"))
                return {"ok": True}
            case "tongs_window":
                return {"ok": True, "width": self.size[0], "height": self.size[1]}
            case "tongs_province_goto":
                self.camera = self.on_goto(args["province_id"])
                return {"ok": True, "camera": {"settled": True, "target": self.camera}}
            case "tongs_province_open":
                self.camera = args["province_id"]
                self.on_open(args["province_id"])
                return {"ok": True, "view": "provinceview"}
            case "tongs_units":
                return {"ok": True, "tag": self.player, "units": self.units}
            case "tongs_country":
                tag = args["tag"].upper()
                if tag not in self.countries:
                    return {"ok": False, "error": "unknown_country"}
                return {"ok": True, "tag": tag, **self.countries[tag]}
            case "tongs_player":
                return {"ok": True, "tag": self.player}
            case "tongs_key":
                if args["name"] == "escape":
                    if self.window("menu"):
                        self.close("menu")
                    elif not self.on_escape():
                        self.open(w("menu", kind="window"))  # a second Escape opens the game menu
                elif args["name"] in self.keys:
                    self.keys[args["name"]]()
                return {"ok": True}
            case "tongs_state" if self.paused is not None:
                return {"ok": True, "paused": self.paused}
            case "tongs_release":
                self.pointer = None
                self.owner = "mouse"
                return {"ok": True}
        return {"ok": False, "error": "unknown_tool", "detail": name}


async def no_sleep(_: float) -> None:
    return None


def escapes(fake: FakeTongs) -> int:
    return sum(1 for n, a in fake.calls if n == "tongs_key" and a["name"] == "escape")


def procedures(fake: FakeTongs) -> GameProcedures:
    async def sleep(seconds: float) -> None:  # recorded, so tests can see where the procedure waits
        fake.calls.append(("sleep", {"seconds": seconds}))

    return GameProcedures(fake, sleep=sleep)


def text(outcome: Any) -> str:
    return outcome.content[0]["text"]


# --------------------------------------------------------------------------- scenery

def topbar(fake: FakeTongs, gold: str = "58", diplomats: str = "3/3", on_shield: Callable[[], Any] | None = None) -> None:
    fake.open(w("topbar",
                w("text_gold", text=gold, kind="text"),
                w("text_diplomats", text=diplomats, kind="text"),
                w("player_shield", on_click=on_shield),
                kind="window"))
    fake.open(w("outliner", kind="window"))
    fake.open(w("fort_mapicon", kind="window", index=1))


CANDIDATES = [
    ("Jan Judycki", "+1", "15.2¤", "1.00¤ monthly", "National Tax Modifier: +10.0%"),
    ("Piotr Kmita", "+2", "60.8¤", "4.00¤ monthly", "Production Efficiency: +10.0%"),
]


def court(fake: FakeTongs, occupants: tuple[str, str, str] = ("No Advisor",) * 3,
          candidates: list[tuple[str, str, str, str, str]] = CANDIDATES, affordable: tuple[bool, ...] = (True, False)) -> None:
    """The court: shield opens it; a slot shows the candidates; a candidate asks DefaultConfirm."""
    state = {"slot": 0}

    def close_all() -> None:
        fake.close("countryview", "countrycourtview")

    def show_select(slot: int) -> None:
        state["slot"] = slot
        fake.hidden_too("countrycourtview/court_select")["visible"] = True

    def hide_select() -> None:
        fake.hidden_too("countrycourtview/court_select")["visible"] = False

    def recruit(name: str, price: str, monthly: str) -> None:
        def agree() -> None:
            gold = parse_number(fake.text_of("topbar/text_gold")) or 0
            fake.set_text("topbar/text_gold", str(round(gold - (parse_number(price) or 0))))
            fake.set_text(f"countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[{state['slot']}]"
                          "/advisor_name", name)
            fake.close("DefaultConfirm")
            hide_select()

        fake.open(w("DefaultConfirm",
                    w("Title", text="Recruit Great Person", kind="text"),
                    w("Description", text=f"Do you wish to recruit {name}? This will cost us {price} and an "
                                          f"additional {monthly} a month...", kind="text"),
                    w("AgreeButton", text="Ok", on_click=agree),
                    w("DeclineButton", text="Cancel", on_click=lambda: fake.close("DefaultConfirm")),
                    kind="window"))

    entries = []
    for i, (name, skill, price, monthly, effect) in enumerate(candidates, 1):
        ok = affordable[i - 1] if i - 1 < len(affordable) else True
        entries.append(w(
            "advisor_selection_entry",
            w("advisor_button", enabled=ok, tooltip="Not enough money" if not ok else None,
              on_click=lambda n=name, p=price, m=monthly: recruit(n, p, m)),
            w("name", text=name, kind="text"), w("skill_value", text=skill, kind="text"),
            w("value", text=monthly, kind="text"), w("purchase_cost", text=price, kind="text"),
            w("effect", text=effect, kind="text"), w("desc", text="Age: 34", kind="text"),
            w("home", text="Born in Checiny.", kind="text"),
            index=i, kind="window"))

    def open_court() -> None:
        fake.open(w("countryview", w("countryview_tabs", w("tab_court")), w("close_button", on_click=close_all),
                    kind="window"))
        items = [w("countrycourtview_abilitylistitem",
                   w("advisor_button", on_click=lambda s=s: show_select(s)),
                   w("advisor_name", text=occupants[s - 1], kind="text"),
                   index=s, kind="window") for s in (1, 2, 3)]
        fake.open(w("countrycourtview",
                    w("close_button", on_click=close_all),
                    w("abilities_listbox", *items, kind="listbox"),
                    w("court_select", w("court_select_slider", *entries, kind="window"),
                      w("back_button", text="Back", on_click=hide_select), visible=False, kind="window"),
                    kind="window"))

    topbar(fake, on_shield=open_court)


# --------------------------------------------------------------------------- specs and adapter

READ_ONLY = {"game_advisor_candidates", "game_close_windows", "game_alerts", "game_country_overview",
             "game_rival_candidates", "game_parliament_issues", "game_estates", "game_estate_privileges", "game_open_view",
             "game_edicts"}


def test_specs_have_kinds_and_valid_schemas() -> None:
    names = [s.name for s in PROCEDURE_SPECS]
    assert names[:11] == ["game_advisors_fill", "game_advisor_candidates", "game_advisor_hire", "game_diplomatic_action",
                          "game_army_move", "game_armies_move", "game_open_view", "game_close_windows",
                          "game_alerts", "game_alert_open", "game_alert_dismiss"]
    assert names[11:] == [s.name for s in SETUP_SPECS]  # country set-up, tested in test_procedures_setup.py
    assert PROCEDURE_NAMES == set(names) and len(names) == len(set(names))
    for spec in PROCEDURE_SPECS:
        # read: only looks (or only closes windows), nothing for the journal "Zmiany w grze"
        assert spec.kind == ("read" if spec.name in READ_ONLY else "act"), spec.name
        jsonschema.Draft202012Validator.check_schema(spec.input_schema)
        assert spec.input_schema["type"] == "object"
        assert not {"anyOf", "oneOf", "allOf"} & set(spec.input_schema)  # API: no top-level combinators
    assert GameProcedures.specs() == list(PROCEDURE_SPECS)


def test_parsers() -> None:
    assert parse_number("8,632") == 8632
    assert parse_number("15.2¤") == 15.2
    assert parse_number("+1") == 1
    assert parse_number("1.00¤ monthly") == 1.0
    assert parse_number("1.2k") == 1200
    assert parse_number("No Advisor") is None
    assert parse_ratio("2/3") == (2, 3)
    assert parse_ratio("") is None


async def test_bridge_adapter_turns_errors_into_answers() -> None:
    class Bridge:
        def __init__(self) -> None:
            self.answers: list[Any] = [({"ok": True, "x": 1}, None), ({"ok": False, "error": "disabled"}, "disabled"),
                                       (None, "pipe missing"), RuntimeError("boom")]

        async def _tongs_json(self, name: str, args: dict[str, Any]) -> tuple[Any, Any]:
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

    raw = raw_from_bridge(Bridge())
    assert await raw("tongs_state", {}) == {"ok": True, "x": 1}
    assert await raw("tongs_ui_click", {}) == {"ok": False, "error": "disabled"}
    assert await raw("tongs_state", {}) == {"ok": False, "error": "pipe missing"}
    broken = await raw("tongs_state", {})
    assert broken["ok"] is False and "boom" in broken["detail"]


async def test_bad_arguments_are_an_error_outcome() -> None:
    fake = FakeTongs()
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "xyz", "name": "A"})
    assert outcome.is_error and "Złe dane" in text(outcome)
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "adm"})
    assert outcome.is_error and "Podaj kandydata" in text(outcome)
    assert fake.calls == []


async def test_raw_raising_never_reaches_the_caller() -> None:
    async def raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
        raise ConnectionError("pipe gone")

    outcome = await GameProcedures(raw, sleep=no_sleep).call("game_advisor_candidates", {"slot": "adm"})
    assert outcome.is_error and outcome.summary == ""
    assert "pipe gone" in text(outcome)


# --------------------------------------------------------------------------- advisors

async def test_candidates_listed_and_view_closed() -> None:
    fake = FakeTongs()
    court(fake)
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "adm"})
    body = text(outcome)
    assert not outcome.is_error, body
    assert "1. Jan Judycki, umiejętność +1, National Tax Modifier: +10.0%, koszt 15.2 dukatów" in body
    assert "utrzymanie 1 dukatów/mies." in body
    assert "2. Piotr Kmita" in body and "można zatrudnić: nie" in body
    assert "Obecnie na tym miejscu: brak" in body and "Skarbiec: 58" in body
    assert outcome.summary == "Sprawdziłem kandydatów na doradcę administracyjnego"
    assert "countryview" not in fake.names() and "countrycourtview" not in fake.names()
    assert fake.count("tongs_release") == 1


async def test_candidates_when_the_shield_first_only_toggles_the_view_off() -> None:
    """e2e 2026-12-10: one shield click opened nothing („Nie otworzył się widok dworu”); the second opens."""
    fake = FakeTongs()
    court(fake)
    shield = fake.hidden_too("topbar/player_shield")
    opener, misses = shield["_on_click"], [1]

    def flaky() -> None:
        if misses[0]:
            misses[0] -= 1  # measured: the shield only toggled a remembered view off
            return
        opener()

    shield["_on_click"] = flaky
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "dip"})
    assert not outcome.is_error, text(outcome)
    assert [a["selector"] for n, a in fake.calls if n == "tongs_ui_click"][:2] == ["topbar/player_shield"] * 2
    assert "countrycourtview" not in fake.names()


async def test_hire_by_name_confirms_and_verifies() -> None:
    fake = FakeTongs()
    court(fake)
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "adm", "name": "jan judycki"})
    body = text(outcome)
    assert not outcome.is_error, body
    assert outcome.summary == "Zatrudniłem doradcę: Jan Judycki (15 dukatów)"
    assert "Skarbiec: 58 → 43" in body and "No Advisor → Jan Judycki" in body
    assert "Recruit Great Person" in body
    assert "DefaultConfirm/AgreeButton" in fake.clicks()
    assert not {"countryview", "countrycourtview", "DefaultConfirm"} & set(fake.names())


async def test_hire_refuses_unaffordable_candidate() -> None:
    fake = FakeTongs()
    court(fake)
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "dip", "candidate": 2})
    body = text(outcome)
    assert outcome.is_error and outcome.summary == ""
    assert "Piotr Kmita" in body and "kosztuje 60.8 dukatów, a w skarbcu jest 58" in body
    assert not any("advisor_selection_entry[2]" in c for c in fake.clicks())
    assert "countryview" not in fake.names()


async def test_hire_disabled_for_other_reason_reads_tooltip() -> None:
    fake = FakeTongs()
    court(fake, candidates=[("Anna Zborowska", "+1", "15¤", "1.00¤ monthly", "Prestige: +1")], affordable=(False,))
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "mil", "candidate": 1})
    assert outcome.is_error
    assert "Not enough money" in text(outcome)
    assert fake.pointer is None  # released at the end


async def test_hire_into_occupied_slot_says_who_was_replaced() -> None:
    fake = FakeTongs()
    court(fake, occupants=("Stary Doradca", "No Advisor", "No Advisor"))
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "adm", "candidate": 1})
    body = text(outcome)
    assert not outcome.is_error, body
    assert "zastąpił doradcę Stary Doradca" in body
    assert outcome.summary == "Zatrudniłem doradcę: Jan Judycki (15 dukatów), zastąpił: Stary Doradca"


async def test_hire_unknown_name_lists_candidates() -> None:
    fake = FakeTongs()
    court(fake)
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "adm", "name": "Zawisza"})
    assert outcome.is_error
    assert "Nie ma kandydata „Zawisza”" in text(outcome) and "1. Jan Judycki" in text(outcome)
    assert "countryview" not in fake.names()


async def test_refused_click_is_retried_once_then_reported() -> None:
    fake = FakeTongs()
    court(fake)
    fake._paths()
    fake.refusals["topbar/player_shield"] = ["covered", "covered"]
    fake.covers["topbar/player_shield"] = "DefaultPopup[1]/Background"  # really covered: no click by point
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "adm"})
    assert outcome.is_error
    assert "zasłonięty" in text(outcome)
    assert fake.clicks().count("topbar/player_shield") == 2
    assert fake.count("tongs_click_point") == 0
    assert fake.count("tongs_cursor") == 4  # the click-by-point recipe tried 4 times, each refused


async def test_refused_click_once_then_works() -> None:
    fake = FakeTongs()
    court(fake)
    fake.refusals["topbar/player_shield"] = ["covered"]
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "mil"})
    assert not outcome.is_error, text(outcome)


# --------------------------------------------------------------------------- advisors_fill, keys, keep_open

def keyed(fake: FakeTongs, paused: bool = True) -> None:
    """Measured 1.37: F1 toggles the country view, "1" shows its court tab, Return agrees in DefaultConfirm
    (so a procedure must never press it: it would agree to whatever dialog is on top)."""
    def f1() -> None:
        if fake.window("countryview"):
            fake.close("countryview", "countrycourtview")
        else:
            fake.hidden_too("topbar/player_shield")["_on_click"]()

    def agree() -> None:
        if fake.window("DefaultConfirm"):
            fake.hidden_too("DefaultConfirm/AgreeButton")["_on_click"]()

    fake.keys.update({"f1": f1, "1": lambda: None, "return": agree})
    fake.paused = paused


def key_names(fake: FakeTongs) -> list[str]:
    return [a["name"] for n, a in fake.calls if n == "tongs_key"]


RICH = [
    ("Jan Judycki", "+1", "15.2¤", "1.00¤ monthly", "National Tax Modifier: +10.0%"),
    ("Piotr Kmita", "+2", "60.8¤", "4.00¤ monthly", "Production Efficiency: +10.0%"),
    ("Anna Tania", "+2", "40.0¤", "4.50¤ monthly", "Prestige: +1"),
]


async def test_advisors_fill_fast_path_uses_keys_and_points_but_agrees_with_the_button() -> None:
    fake = FakeTongs()
    court(fake, occupants=("No Advisor", "Stary Doradca", "No Advisor"), candidates=RICH, affordable=(True, True, True))
    fake.set_text("topbar/text_gold", "200")
    keyed(fake)
    outcome = await procedures(fake).call("game_advisors_fill", {})
    body = text(outcome)
    assert not outcome.is_error, body
    # highest skill within budget; at equal skill the cheaper (Anna 40 < Piotr 60.8); after the first
    # hire 160 left, so the MIL slot gets Anna's twin rule again
    assert outcome.summary.startswith("Zatrudniłem doradców: Anna Tania (ADM, 40 dukatów)")
    assert "Miejsce doradcy dyplomatycznego jest zajęte (Stary Doradca); nie ruszałem go." in body
    assert "Skarbiec: 200 →" in body
    # every other click goes by point (paused game, nothing else on screen); the dialog only by its own button
    assert fake.clicks() == ["DefaultConfirm/AgreeButton"] * 2
    assert key_names(fake)[0] == "f1" and "return" not in key_names(fake) and key_names(fake)[-1] == "f1"
    assert not {"countryview", "countrycourtview", "DefaultConfirm"} & set(fake.names())


@pytest.mark.parametrize(("top", "fast"), [(117, True), (700, False)])
async def test_fast_mode_allows_a_diplomatic_request_icon_only_in_the_top_band(top: int, fast: bool) -> None:
    # measured 2026-12-10: a diplomatic request icon is a 96×96 top-level window at (480, 117)
    fake = FakeTongs()
    court(fake, occupants=("No Advisor", "Stary", "Stary"), candidates=RICH, affordable=(True, True, True))
    fake.set_text("topbar/text_gold", "200")
    keyed(fake)
    fake.open(w("diplomessageicon_entry_window", kind="window", rect={"x": 480, "y": top, "w": 96, "h": 96}))
    outcome = await procedures(fake).call("game_advisors_fill", {})
    assert not outcome.is_error, text(outcome)
    assert outcome.summary == "Zatrudniłem doradców: Anna Tania (ADM, 40 dukatów)"
    # by point only when nothing can cover our widgets
    assert (fake.clicks() == ["DefaultConfirm/AgreeButton"]) is fast


async def test_a_dialog_already_up_stops_a_hire_before_its_first_click() -> None:
    fake = FakeTongs()
    court(fake, occupants=("No Advisor", "Stary", "Stary"), candidates=RICH, affordable=(True, True, True))
    fake.set_text("topbar/text_gold", "200")
    keyed(fake)
    fake.open(w("DefaultConfirm", w("Description", text="Are you sure you wish to sack Stary?", kind="text"),
                w("AgreeButton", on_click=lambda: pytest.fail("never agree to a dialog that is not ours")),
                kind="window"))
    for name, args in (("game_advisors_fill", {}), ("game_advisor_hire", {"slot": "adm", "candidate": 1})):
        outcome = await procedures(fake).call(name, args)
        assert outcome.is_error and "Zamknij najpierw okienko w grze." in text(outcome) and outcome.changed == "no"
    assert fake.count("tongs_click_point") == 0 and not fake.clicks() and not key_names(fake)
    assert "DefaultConfirm" in fake.names()  # the player's own dialog is his to answer


async def test_advisors_fill_without_keys_or_pause_clicks_widgets() -> None:
    fake = FakeTongs()  # old Tongs: keys do nothing, no tongs_state
    court(fake, occupants=("No Advisor", "Stary", "Stary"))
    outcome = await procedures(fake).call("game_advisors_fill", {})
    body = text(outcome)
    assert not outcome.is_error, body
    assert outcome.summary == "Zatrudniłem doradców: Jan Judycki (ADM, 15 dukatów)"
    assert "topbar/player_shield" in fake.clicks() and "DefaultConfirm/AgreeButton" in fake.clicks()
    assert fake.count("tongs_click_point") == 0
    assert "countrycourtview" not in fake.names()


async def test_advisors_fill_respects_max_skill_and_reports_unaffordable() -> None:
    fake = FakeTongs()
    court(fake, occupants=("No Advisor", "Stary", "Stary"), candidates=RICH, affordable=(True, True, True))
    fake.set_text("topbar/text_gold", "200")
    keyed(fake)
    outcome = await procedures(fake).call("game_advisors_fill", {"max_skill": 1})
    assert not outcome.is_error, text(outcome)
    assert outcome.summary == "Zatrudniłem doradców: Jan Judycki (ADM, 15 dukatów)"

    poor = FakeTongs()
    court(poor, occupants=("No Advisor", "Stary", "Stary"), affordable=(False, False))
    poor.set_text("topbar/text_gold", "10")
    keyed(poor)
    outcome = await procedures(poor).call("game_advisors_fill", {})
    body = text(outcome)
    assert not outcome.is_error, body
    assert outcome.summary == "Sprawdziłem doradców: nikogo nie zatrudniłem"
    assert "nie stać nas" in body and "15.2 dukatów" in body
    # the slot, then back to the slots; never a candidate
    assert poor.count("tongs_click_point") == 2 and poor.count("tongs_key") == 2  # F1 open, F1 close


async def test_advisors_fill_only_given_slots_and_all_occupied() -> None:
    fake = FakeTongs()
    court(fake, occupants=("A", "B", "C"))
    keyed(fake)
    outcome = await procedures(fake).call("game_advisors_fill", {"slots": ["mil"]})
    assert not outcome.is_error, text(outcome)
    assert outcome.summary == "Sprawdziłem doradców: nikogo nie zatrudniłem"
    assert "doradcy wojskowego jest zajęte (C)" in text(outcome) and "(A)" not in text(outcome)
    assert fake.count("tongs_click_point") == 0


async def test_advisors_fill_refuses_a_dialog_about_someone_else() -> None:
    fake = FakeTongs()
    court(fake, occupants=("No Advisor", "Stary", "Stary"))
    keyed(fake)
    f1 = fake.keys["f1"]

    def f1_then_patch() -> None:  # the court is built anew on every opening
        f1()
        if fake.window("countrycourtview"):
            entry = fake.hidden_too(
                "countrycourtview/court_select/court_select_slider/advisor_selection_entry[1]/advisor_button")
            real = entry["_on_click"]

            def wrong() -> None:
                real()
                fake.set_text("DefaultConfirm/Description", "Do you wish to recruit Ktoś Inny?")

            entry["_on_click"] = wrong

    fake.keys["f1"] = f1_then_patch
    outcome = await procedures(fake).call("game_advisors_fill", {})
    assert outcome.is_error
    assert "dotyczyło kogoś innego" in text(outcome)
    assert "return" not in key_names(fake)
    assert "DefaultConfirm" not in fake.names() and fake.text_of("topbar/text_gold") == "58"


async def test_keep_open_leaves_the_view_then_close_windows_trusts_it() -> None:
    fake = FakeTongs()
    court(fake, occupants=("A", "B", "C"))
    keyed(fake)
    procs = procedures(fake)
    outcome = await procs.call("game_advisor_candidates", {"slot": "adm", "keep_open": True})
    assert not outcome.is_error, text(outcome)
    assert "countrycourtview" in fake.names() and "zostawiłem otwarty" in text(outcome)
    assert key_names(fake) == ["f1"]
    # the next step finds it open: no F1, no shield
    fake.calls.clear()
    outcome = await procs.call("game_advisor_candidates", {"slot": "dip", "keep_open": True})
    assert not outcome.is_error, text(outcome)
    assert "f1" not in key_names(fake) and fake.clicks() == []
    fake.calls.clear()
    outcome = await procs.call("game_close_windows", {})
    assert not outcome.is_error, text(outcome)
    assert fake.count("tongs_move") == 0  # the kept views are not probed
    assert key_names(fake) == ["f1"] and fake.clicks() == []
    assert not {"countryview", "countrycourtview"} & set(fake.names())


async def test_a_view_found_open_but_not_drawn_is_reopened() -> None:
    fake = FakeTongs()
    court(fake, occupants=("A", "B", "C"))
    keyed(fake)
    fake.hidden_too("topbar/player_shield")["_on_click"]()  # the player opened it, then it went stale
    fake.not_drawn = {"countryview", "countrycourtview"}
    calls = {"n": 0}
    f1 = fake.keys["f1"]

    def redraw() -> None:
        calls["n"] += 1
        fake.not_drawn = set()
        fake.close("countryview", "countrycourtview")
        f1()

    fake.keys["f1"] = redraw
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "adm"})
    assert not outcome.is_error, text(outcome)
    assert fake.count("tongs_move") >= 1 and calls["n"] >= 1


async def test_guarded_hover_skips_the_pointer_check() -> None:
    class Engaged:
        engaged = True

        @contextlib.contextmanager
        def hold(self) -> Iterator[None]:
            yield

    fake = FakeTongs()
    topbar(fake)
    alerts_bar(fake, ALERT_SPECS[:1])

    async def sleep(seconds: float) -> None:
        fake.calls.append(("sleep", {"seconds": seconds}))

    outcome = await GameProcedures(fake, sleep=sleep, guard=Engaged()).call("game_alerts", {})
    assert not outcome.is_error, text(outcome)
    assert fake.count("tongs_cursor") == 0  # the real mouse is blocked: the pointer is ours


# --------------------------------------------------------------------------- diplomacy

CATEGORIES = {
    "Alliance actions": ["Form Alliance", "Royal Marriage"],
    "Influence actions": ["Warn", "Guarantee Independence"],
    "Relations actions": ["Improve Relation", "Send an Insult"],
}


def diplomacy(fake: FakeTongs, *, close_on_first_category: bool = False, disabled: dict[str, str] | None = None,
              no_dialog: set[str] = frozenset(), diplomat_actions: set[str] = frozenset({"Improve Relation"})) -> None:
    disabled = disabled or {}
    state = {"expanded": set(), "flaky": close_on_first_category, "diplomats": 3}
    fake.countries["LIT"] = {"exists": True, "capital": 272}
    topbar(fake)

    def close_all() -> None:
        fake.close("countryview", "countrydiplomacyview")

    def act(action: str) -> None:
        if action in no_dialog:
            fake.open(w("declarewarview", kind="window"))
            return

        def agree() -> None:
            if action in diplomat_actions:
                state["diplomats"] -= 1
                fake.set_text("topbar/text_diplomats", f"{state['diplomats']}/3")
            fake.close("DefaultDiplomacyDialog")

        fake.open(w("DefaultDiplomacyDialog",
                    w("Title", text=action, kind="text"),
                    w("Description", text=f"Do you wish to send our diplomat to {action.lower()} with Lithuania?",
                      kind="text"),
                    w("AgreeButton", text="Confirm", on_click=agree),
                    w("DeclineButton", text="Cancel", on_click=lambda: fake.close("DefaultDiplomacyDialog")),
                    kind="window"))

    def toggle(category: str) -> None:
        if state["flaky"]:
            state["flaky"] = False
            close_all()
            return
        state["expanded"] ^= {category}
        rebuild()

    def rebuild() -> None:
        rows = []
        a = itertools.count(1)
        rows.append(w("diploactionentry", w("button_diploaction", text="Declare War", on_click=lambda: act("Declare War")),
                      index=next(a), kind="window"))
        for category, actions in CATEGORIES.items():  # rows share one index: expanding re-indexes the rest
            rows.append(w("diploactionentry_category",
                          w("button_diploaction", text=category, on_click=lambda c=category: toggle(c)),
                          index=next(a), kind="window"))
            if category in state["expanded"]:
                for action in actions:
                    rows.append(w("diploactionentry",
                                  w("button_diploaction", text=action, enabled=action not in disabled,
                                    tooltip=disabled.get(action), on_click=lambda x=action: act(x)),
                                  index=next(a), kind="window"))
        view = fake.window("countrydiplomacyview")
        assert view is not None
        view["children"] = [w("close_button", on_click=close_all), w("diploaction_list", *rows, kind="listbox")]

    def open_diplomacy() -> None:
        fake.close("provinceview")
        fake.open(w("countryview", kind="window"))
        fake.open(w("countrydiplomacyview", kind="window"))
        rebuild()

    def open_province(pid: int) -> None:
        fake.close("countryview", "countrydiplomacyview")
        fake.open(w("provinceview", w("header", w("button_diploaction", text="Diplomacy", on_click=open_diplomacy)),
                    w("close_button", on_click=lambda: fake.close("provinceview")), kind="window"))

    fake.on_open = open_province


async def test_diplomacy_action_hidden_in_a_category() -> None:
    fake = FakeTongs()
    diplomacy(fake)
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "lit", "action": "Improve Relation"})
    body = text(outcome)
    assert not outcome.is_error, body
    assert outcome.summary == "Wysłałem dyplomatę: poprawa relacji z: Litwa"
    assert "Dyplomaci: 3/3 → 2/3" in body and "„Improve Relation”" in body
    # categories expanded one by one, each found again by its text after re-indexing
    category_clicks = [c for c in fake.clicks() if "diploactionentry_category" in c]
    assert category_clicks == [
        "countrydiplomacyview/diploaction_list/diploactionentry_category[2]/button_diploaction",
        "countrydiplomacyview/diploaction_list/diploactionentry_category[5]/button_diploaction",
        "countrydiplomacyview/diploaction_list/diploactionentry_category[8]/button_diploaction",
    ]
    assert "countrydiplomacyview/diploaction_list/diploactionentry[9]/button_diploaction" in fake.clicks()
    assert "DefaultDiplomacyDialog/AgreeButton" in fake.clicks()
    assert not {"countryview", "countrydiplomacyview", "DefaultDiplomacyDialog"} & set(fake.names())


async def test_open_province_view_of_another_country_is_not_used() -> None:
    fake = FakeTongs()
    diplomacy(fake)
    fake.open(w("provinceview", w("header", w("button_diploaction", text="Diplomacy",
                                               on_click=lambda: pytest.fail("wrong country's view"))),
                kind="window"))
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "LIT", "action": "Improve Relation"})
    assert not outcome.is_error, text(outcome)
    assert ("tongs_province_open", {"province_id": 272}) in fake.calls
    first_click = next(i for i, (n, _) in enumerate(fake.calls) if n == "tongs_ui_click")
    assert fake.calls.index(("tongs_province_open", {"province_id": 272})) < first_click


async def test_diplomacy_view_closing_on_category_click_is_retried_once() -> None:
    fake = FakeTongs()
    diplomacy(fake, close_on_first_category=True)
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "LIT", "action": "Royal Marriage"})
    body = text(outcome)
    assert not outcome.is_error, body
    assert fake.count("tongs_province_open") == 2
    assert outcome.summary == "Wykonałem akcję dyplomatyczną: propozycja małżeństwa królewskiego dla: Litwa"
    assert "bez zmiany liczby wolnych dyplomatów" in body


async def test_disabled_action_reports_the_games_reason() -> None:
    fake = FakeTongs()
    diplomacy(fake, disabled={"Send an Insult": "We already insulted them recently."})
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "LIT", "action": "send an insult"})
    assert outcome.is_error
    assert "We already insulted them recently." in text(outcome)
    assert not any(c.endswith("AgreeButton") for c in fake.clicks())
    assert "countrydiplomacyview" not in fake.names()


async def test_confirm_false_only_reads_and_cancels() -> None:
    fake = FakeTongs()
    diplomacy(fake)
    outcome = await procedures(fake).call("game_diplomatic_action",
                                          {"tag": "LIT", "action": "Improve Relation", "confirm": False})
    assert not outcome.is_error, text(outcome)
    assert "DefaultDiplomacyDialog/DeclineButton" in fake.clicks()
    assert fake.text_of("topbar/text_diplomats") == "3/3"
    assert outcome.summary.endswith("(nie wysłałem)")


async def test_no_dialog_reports_open_windows_and_leaves_them() -> None:
    fake = FakeTongs()
    diplomacy(fake, no_dialog={"Declare War"})
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "LIT", "action": "Declare War"})
    body = text(outcome)
    assert outcome.is_error
    assert "declarewarview" in body and "fort_mapicon" not in body
    assert "declarewarview" in fake.names()


async def test_unknown_action_lists_what_was_seen() -> None:
    fake = FakeTongs()
    diplomacy(fake)
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "LIT", "action": "Claim Throne"})
    assert outcome.is_error
    assert "Claim Throne" in text(outcome) and "Send an Insult" in text(outcome)


async def test_diplomacy_with_ourselves_or_unknown_tag_is_refused() -> None:
    fake = FakeTongs()
    diplomacy(fake)
    assert (await procedures(fake).call("game_diplomatic_action", {"tag": "POL", "action": "Warn"})).is_error
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "XXX", "action": "Warn"})
    assert outcome.is_error and "XXX" in text(outcome)
    assert fake.count("tongs_province_open") == 0


# --------------------------------------------------------------------------- armies

KRAKOW, SANDOMIERZ, WARSZAWA = 262, 263, 257
ARMY = {"id": 11, "kind": "army", "name": "Armia z Kraków", "location": KRAKOW, "mission": "none",
        "subunits": 8, "strength": 8000, "leader": None}
NAMES = {KRAKOW: "Kraków", SANDOMIERZ: "Sandomierz", WARSZAWA: "Warszawa"}


def armies(fake: FakeTongs, *, in_outliner: bool = True, blocked: set[tuple[int, int]] = frozenset(),
           target_never: bool = False, units: list[dict[str, Any]] | None = None) -> list[tuple[int, int, str]]:
    """Units, outliner entries, map icons and a cursor that sees the province under the camera centre."""
    fake.units = units or [ARMY, {**ARMY, "id": 12, "name": "Armia z Warszawa", "location": WARSZAWA}]
    topbar(fake)
    orders: list[tuple[int, int, str]] = []

    def select() -> None:
        fake.open(w("single_unitpanel", w("close_button", on_click=lambda: fake.close("single_unitpanel")),
                    kind="window"))

    if in_outliner:
        entries = [w("outliner_unit_entry", w("entry_text", text=u["name"], kind="text"),
                     w("outliner_standard", on_click=select), index=i, kind="window")
                   for i, u in enumerate(fake.units, 1)]
        outliner = fake.window("outliner")
        assert outliner is not None
        outliner["children"] = [w("outliner_list", *entries, kind="listbox")]
    icons = {}
    for i, u in enumerate(fake.units, 1):
        icon = w("unit_mapicon", index=i, kind="window")
        icon["click_point"] = {"x": 900 + 37 * i, "y": 500 + 11 * i}
        icons[(icon["click_point"]["x"], icon["click_point"]["y"])] = u
        fake.open(icon)

    def cursor(point: tuple[int, int] | None) -> dict[str, Any]:
        if point in icons and fake.camera == icons[point]["location"]:
            u = icons[point]
            return {"province": {"id": u["location"]}, "unit": {"id": u["id"], "name": u["name"], "tag": "POL"},
                    "over_map": True, "inside": True}
        if point in blocked:
            return {"province": {"id": fake.camera, "name": NAMES.get(fake.camera)},
                    "unit": {"id": 99, "name": "Obca armia", "tag": "LIT"}, "over_map": True, "inside": True}
        pid = None if target_never else fake.camera
        return {"province": {"id": pid, "name": NAMES.get(pid or 0)} if pid else None, "unit": None,
                "over_map": True, "inside": True}

    def click(x: int, y: int, button: str) -> None:
        if button == "left" and (x, y) in icons:
            select()
        elif button == "right" and fake.window("single_unitpanel"):
            orders.append((x, y, NAMES.get(fake.camera or 0, "?")))

    fake.cursor = cursor
    fake.on_point_click = click
    return orders


async def test_army_move_through_outliner() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    outcome = await procedures(fake).call("game_army_move", {"army": "armia z kraków", "province_id": SANDOMIERZ})
    body = text(outcome)
    assert not outcome.is_error, body
    assert outcome.summary == "Wydałem rozkaz marszu: Armia z Kraków → Sandomierz"
    assert orders == [(960, 540, "Sandomierz")]
    assert "outliner/outliner_list/outliner_unit_entry[1]/outliner_standard" in fake.clicks()
    assert "nie potwierdzę" in body  # the honest limitation
    assert fake.count("tongs_release") == 1


async def test_army_not_in_outliner_is_selected_on_the_map() -> None:
    fake = FakeTongs()
    orders = armies(fake, in_outliner=False)
    outcome = await procedures(fake).call("game_army_move", {"army": "12", "province_id": KRAKOW})
    assert not outcome.is_error, text(outcome)
    assert "przez: mapa" in text(outcome)
    lefts = [a for n, a in fake.calls if n == "tongs_click_point" and a["button"] == "left"]
    assert lefts == [{"x": 974, "y": 522, "button": "left"}]
    assert orders == [(960, 540, "Kraków")]


async def test_blocked_centre_uses_an_offset() -> None:
    fake = FakeTongs()
    orders = armies(fake, blocked={(960, 540), (980, 540)})
    outcome = await procedures(fake).call("game_army_move", {"army": "Kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    assert orders == [(940, 540, "Sandomierz")]


async def test_target_never_under_cursor_means_no_click() -> None:
    fake = FakeTongs()
    orders = armies(fake, target_never=True)
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert outcome.is_error
    assert "nie kliknąłem" in text(outcome)
    assert orders == []
    assert not [a for n, a in fake.calls if n == "tongs_click_point" and a.get("button") == "right"]
    # 1 probe of the unit panel; no province at the centre right after the jump: shown once more, 25 points
    assert fake.count("tongs_cursor") == 1 + 1 + 25
    assert fake.count("tongs_province_goto") == 2


async def test_ambiguous_or_unknown_army() -> None:
    fake = FakeTongs()
    armies(fake)
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia", "province_id": SANDOMIERZ})
    assert outcome.is_error and "podaj id" in text(outcome)
    outcome = await procedures(fake).call("game_army_move", {"army": "Husaria", "province_id": SANDOMIERZ})
    assert outcome.is_error and "Nie mam armii" in text(outcome)


async def test_same_named_armies_go_through_the_map_by_id() -> None:
    fake = FakeTongs()
    twin = {**ARMY, "id": 13, "location": WARSZAWA}
    orders = armies(fake, units=[ARMY, twin])
    outcome = await procedures(fake).call("game_army_move", {"army": "13", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    assert not any("outliner_standard" in c for c in fake.clicks())
    assert orders == [(960, 540, "Sandomierz")]


async def test_many_orders_report_each() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    outcome = await procedures(fake).call("game_armies_move", {"orders": [
        {"army": "Armia z Kraków", "province_id": SANDOMIERZ},
        {"army": "Husaria", "province_id": KRAKOW},
        {"army": "Armia z Warszawa", "province_id": KRAKOW},
    ]})
    body = text(outcome)
    assert not outcome.is_error, body
    assert "wydane 2, nieudane 1" in body and "2. NIE UDAŁO SIĘ" in body
    assert outcome.summary == ("Wydałem rozkazy marszu: Armia z Kraków → Sandomierz; Armia z Warszawa → Kraków "
                               "(1 nieudane)")
    assert len(orders) == 2


async def test_open_unit_panel_is_closed_before_outliner_selection() -> None:
    """With the panel already open (previous army) its presence after the click proves nothing."""
    fake = FakeTongs()
    orders = armies(fake)
    fake.open(w("single_unitpanel", w("close_button", on_click=lambda: fake.close("single_unitpanel")), kind="window"))
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    clicks = fake.clicks()
    assert clicks.index("single_unitpanel/close_button") < clicks.index(
        "outliner/outliner_list/outliner_unit_entry[1]/outliner_standard")
    assert orders == [(960, 540, "Sandomierz")]


async def test_unit_panel_that_will_not_close_means_map_selection() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    fake.open(w("single_unitpanel", kind="window"))  # no close button
    # (the fake keeps one unit_mapicon window: the last army's)
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Warszawa", "province_id": KRAKOW})
    assert not outcome.is_error, text(outcome)
    assert "przez: mapa" in text(outcome)
    assert not any("outliner_standard" in c for c in fake.clicks())
    assert orders == [(960, 540, "Kraków")]


async def test_orders_over_the_limit_are_rejected() -> None:
    fake = FakeTongs()
    outcome = await procedures(fake).call("game_armies_move", {"orders": [{"army": "a", "province_id": 1}] * 21})
    assert outcome.is_error and fake.calls == []


# --------------------------------------------------------------------------- windows

async def test_close_windows_cancels_dialogs_and_closes_views() -> None:
    fake = FakeTongs()
    court(fake)
    await procedures(fake).raw("tongs_ui_click", {"selector": "topbar/player_shield"})
    fake.open(w("DefaultConfirm", w("AgreeButton", text="Ok", on_click=lambda: pytest.fail("never agree")),
                w("DeclineButton", on_click=lambda: fake.close("DefaultConfirm")), kind="window"))
    fake.open(w("provinceview", w("close_button", on_click=lambda: fake.close("provinceview")), kind="window"))
    outcome = await procedures(fake).call("game_close_windows", {})
    assert not outcome.is_error, text(outcome)
    assert not {"countryview", "countrycourtview", "DefaultConfirm", "provinceview"} & set(fake.names())
    assert fake.clicks()[1] == "DefaultConfirm/DeclineButton"
    assert outcome.summary == "Zamknąłem okna w grze"
    assert escapes(fake) == 0  # F1 is tried for the country view (this fake ignores it), never Escape


async def test_close_windows_uses_escape_once_for_a_window_without_button() -> None:
    fake = FakeTongs()
    topbar(fake)
    fake.open(w("countrystuckview", kind="window"))  # a country view without any close button
    fake.open(w("single_unitpanel", w("header", w("unit_close_button", on_click=lambda: fake.close("single_unitpanel"))),
                kind="window"))
    fake.on_escape = lambda: (fake.close("countrystuckview") or True)
    outcome = await procedures(fake).call("game_close_windows", {})
    assert not outcome.is_error, text(outcome)
    assert fake.count("tongs_key") == 1
    assert "single_unitpanel" not in fake.names() and "countrystuckview" not in fake.names()


async def test_close_windows_does_not_probe_windows_it_would_not_close() -> None:
    # measured 2026-12-10: each probe of a diplomatic request icon cost ~0.53 s, twice per close
    fake = FakeTongs()
    topbar(fake)
    fake.open(w("diplomessageicon_entry_window", kind="window", rect={"x": 480, "y": 117, "w": 96, "h": 96}))
    view = w("provinceview", w("close_button", on_click=lambda: fake.close("provinceview")), kind="window")
    fake.open(view)
    outcome = await procedures(fake).call("game_close_windows", {})
    assert not outcome.is_error and "provinceview" not in fake.names(), text(outcome)
    moves = [(a["x"], a["y"]) for n, a in fake.calls if n == "tongs_move"]
    probe = (view["click_point"]["x"], view["click_point"]["y"])
    assert (528, 165) not in moves and probe in moves  # only the view to close is probed


async def test_close_windows_with_nothing_open() -> None:
    fake = FakeTongs()
    topbar(fake)
    outcome = await procedures(fake).call("game_close_windows", {})
    assert not outcome.is_error and "Nie było" in text(outcome)
    assert fake.clicks() == []


async def test_step_cap_stops_a_runaway_procedure() -> None:
    """A diplomacy list that shows a new category after every click would never end without the cap."""
    calls = itertools.count(1)

    async def raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
        n = next(calls)
        if name == "tongs_country":
            return {"ok": True, "exists": True, "capital": 272}
        if name == "tongs_ui_find":
            return {"ok": True, "matches": [{"path": "x", "text": "1/1", "visible": True}]}
        if name == "tongs_ui_tree" and args.get("depth") == 0:  # the window list: the view is open
            return {"ok": True, "widgets": [{"name": "countrydiplomacyview", "visible": True}]}
        if name == "tongs_ui_tree":
            return {"ok": True, "widgets": [{"name": "diploactionentry_category", "path": f"c{n}", "visible": True,
                                             "children": [], "text": f"Category {n}"}]}
        return {"ok": True}

    outcome = await GameProcedures(raw, sleep=no_sleep).call("game_diplomatic_action", {"tag": "LIT", "action": "Warn"})
    assert outcome.is_error and "zbyt wielu kroków" in text(outcome)
    assert next(calls) < 80 + 12 + 5


# --------------------------------------------------------------------------- the pointer and the camera

def _between(fake: FakeTongs, last: str) -> list[str]:
    """Call names from the last tongs_move before the last ``last`` call up to it."""
    names = [n for n, _ in fake.calls]
    end = len(names) - 1 - names[::-1].index(last)
    start = max(i for i in range(end) if names[i] == "tongs_move")
    return names[start:end + 1]


async def test_march_claims_the_pointer_around_the_camera_jump() -> None:
    fake = FakeTongs()
    armies(fake)
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    names = [n for n, _ in fake.calls]
    goto = names.index("tongs_province_goto")
    assert names[goto - 1] == "tongs_move" and names[goto + 1] == "tongs_move"  # claimed before and right after
    assert fake.calls[goto - 1][1] == fake.calls[goto + 1][1] == {"x": 960, "y": 540}
    assert _between(fake, "tongs_click_point") == ["tongs_move", "tongs_cursor", "tongs_click_point"]  # no sleep
    assert names[-1] == "tongs_release"


async def test_pointer_taken_by_the_real_mouse_once_is_claimed_again() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    fake.steal_reads = {2}  # the first cursor read of the march (after the unit panel's probe): the real mouse moved
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    assert orders == [(960, 540, "Sandomierz")]
    cursors = [n for n, _ in fake.calls if n in ("tongs_move", "tongs_cursor", "tongs_click_point")]
    assert cursors[-5:] == ["tongs_move", "tongs_cursor", "tongs_move", "tongs_cursor", "tongs_click_point"]
    assert fake.count("tongs_province_goto") == 1  # the camera did not drift: no second jump


async def test_pointer_never_regained_means_no_click() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    fake.steal_reads = set(range(1, 50))
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert outcome.is_error and "Prawdziwa mysz" in text(outcome)
    assert orders == [] and fake.count("tongs_cursor") == 1 + 4  # the unit panel's probe (kept, unsure) + 4 tries
    assert fake.count("tongs_release") == 1


async def test_camera_drift_after_the_jump_shows_the_target_again() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    jumps: list[int] = []

    def goto(pid: int) -> int:
        jumps.append(pid)
        return 999 if len(jumps) == 1 else pid  # the first jump ends over Hudson Bay

    fake.on_goto = goto
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    assert jumps == [SANDOMIERZ, SANDOMIERZ]
    assert orders == [(960, 540, "Sandomierz")]
    assert not [a for n, a in fake.calls if n == "tongs_click_point" and fake.camera == 999]


async def test_camera_drift_while_the_mouse_had_the_pointer() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    fake.steal_reads = {2}  # the first read of the march (the 1st probes the unit panel)
    fake.on_steal = lambda: setattr(fake, "camera", 999)  # edge scrolling while the real mouse had it
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    assert fake.count("tongs_province_goto") == 2
    assert orders == [(960, 540, "Sandomierz")]


async def test_drift_is_corrected_only_once() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    fake.on_goto = lambda pid: 999
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert outcome.is_error and "nie kliknąłem" in text(outcome)
    assert fake.count("tongs_province_goto") == 2 and orders == []


async def test_map_selection_claims_the_pointer_and_checks_the_unit() -> None:
    fake = FakeTongs()
    orders = armies(fake, in_outliner=False)
    fake.steal_reads = {2}  # at the first icon, and the camera scrolled away meanwhile
    fake.on_steal = lambda: setattr(fake, "camera", 999)
    outcome = await procedures(fake).call("game_army_move", {"army": "12", "province_id": KRAKOW})
    assert not outcome.is_error, text(outcome)
    assert "przez: mapa" in text(outcome)
    gotos = [a["province_id"] for n, a in fake.calls if n == "tongs_province_goto"]
    assert gotos == [WARSZAWA, WARSZAWA, KRAKOW]  # the icons were read again after the mouse had the pointer
    assert orders == [(960, 540, "Kraków")]


# --------------------------------------------------------------------------- news popups

def popup(fake: FakeTongs, index: int, header: str, *lines: str, center_ok: bool = False) -> None:
    """A news popup as measured: OK + "Go to" (moves the camera), or only CenterOK."""
    holder: list[dict[str, Any]] = []

    def close() -> None:
        fake.windows.remove(holder[0])

    kids = [w("Background", kind="icon"), w("Header", text=header, kind="text")]
    kids += [w(f"Line{i}", text=t, kind="text") for i, t in enumerate(lines, 1) if t]
    if center_ok:
        kids.append(w("CenterOK", text="OK", on_click=close))
    else:
        kids += [w("AgreeButton", text="OK", on_click=close),
                 w("DeclineButton", text="Go to", on_click=lambda: pytest.fail("'Go to' moves the camera"))]
    holder.append(w("DefaultPopup", *kids, kind="window", index=index))
    fake.windows.append(holder[0])


def popups_cover_the_map(fake: FakeTongs) -> None:
    base = fake.cursor

    def cursor(point: tuple[int, int] | None) -> dict[str, Any]:
        top = next((x for x in fake.windows if x["name"] == "DefaultPopup"), None)
        if top is not None:
            return {"widget": f"DefaultPopup[{top['_index']}]/Background", "over_map": False,
                    "province": None, "unit": None}
        return base(point)

    fake.cursor = cursor


async def test_popups_covering_the_target_are_closed_and_reported() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    popup(fake, 1, "Herald from", "Austria", "", "The Kingdom of Italy and the Empire")
    popup(fake, 2, "News from the Holy See", "A New Cardinal", center_ok=True)
    popups_cover_the_map(fake)
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    body = text(outcome)
    assert not outcome.is_error, body
    assert orders == [(960, 540, "Sandomierz")]
    assert "Herald from / Austria / The Kingdom of Italy and the Empire" in body
    assert "News from the Holy See / A New Cardinal" in body
    assert "DefaultPopup[1]/AgreeButton" in fake.clicks() and "DefaultPopup[2]/CenterOK" in fake.clicks()
    assert not any("DeclineButton" in c for c in fake.clicks())
    assert outcome.summary == "Wydałem rozkaz marszu: Armia z Kraków → Sandomierz"


async def test_popup_that_will_not_close_means_no_click() -> None:
    fake = FakeTongs()
    orders = armies(fake)
    popup(fake, 1, "Herald from", "Austria")
    fake._paths()
    fake.hidden_too("DefaultPopup[1]/AgreeButton")["enabled"] = False
    popups_cover_the_map(fake)
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert outcome.is_error and orders == []
    assert not any("DeclineButton" in c for c in fake.clicks())


async def test_close_windows_closes_popups_with_ok_and_reports_them() -> None:
    fake = FakeTongs()
    topbar(fake)
    popup(fake, 1, "Herald from", "Austria", "", "The Kingdom of Italy and the Empire")
    popup(fake, 2, "News from the Holy See", "A New Cardinal", center_ok=True)
    fake.open(w("provinceview", w("close_button", on_click=lambda: fake.close("provinceview")), kind="window"))
    outcome = await procedures(fake).call("game_close_windows", {})
    body = text(outcome)
    assert not outcome.is_error, body
    assert not [n for n in fake.names() if n in ("DefaultPopup", "provinceview")]
    assert fake.clicks()[:3] == ["DefaultPopup[1]/AgreeButton", "DefaultPopup[2]/AgreeButton",  # popups first
                                 "DefaultPopup[2]/CenterOK"]
    assert "Herald from / Austria" in body and "A New Cardinal" in body
    assert fake.count("tongs_key") == 0


async def test_views_closed_after_a_procedure_leave_popups_alone() -> None:
    fake = FakeTongs()
    court(fake)
    popup(fake, 1, "Herald from", "Austria")
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "adm"})
    assert not outcome.is_error, text(outcome)
    assert "DefaultPopup" in fake.names()  # news is for the player; only game_close_windows or a march closes it


# --------------------------------------------------------------------------- alerts

DISMISS = "Right-click to dismiss | Shift Right-click to disable"


def alerts_bar(fake: FakeTongs, specs: list[tuple[str, str, int | None, str | None]]) -> list[dict[str, Any]]:
    """alerts_parent with alerticon_window[1..N]: (banner sprite, icon sprite, frame, tooltip or None).
    The windows say visible false although drawn, as measured."""
    windows = [w("alerticon_window",
                 w("alerticon_banner", kind="icon", sprite=banner),
                 w("alerticon", kind="icon", sprite=sprite, frame=frame),
                 index=i, visible=False, kind="window", tooltip=tip)
               for i, (banner, sprite, frame, tip) in enumerate(specs, 1)]
    fake.open(w("alerts_parent", *windows, kind="window"))
    return windows


def point_of(node: dict[str, Any]) -> tuple[int, int]:
    return node["click_point"]["x"], node["click_point"]["y"]


ALERT_SPECS = [
    ("GFX_alerticon_banner_low", "GFX_alerticons", 5, f"You have a free Advisor Slot\nHire one in the court.\n{DISMISS}"),
    ("", "GFX_alerticons", 43, None),  # its hover gives nothing
    ("GFX_alerticon_banner_med", "GFX_alerticons", 77, f"Something New\nA line of detail.\n{DISMISS}"),
    ("GFX_alerticon_banner_med", "GFX_icon_religion", None, None),
]


async def test_alerts_are_listed_with_priority_and_tooltip() -> None:
    fake = FakeTongs()
    topbar(fake)
    alerts_bar(fake, ALERT_SPECS)
    fake.tree_points = False  # click points come from a find of each alert
    outcome = await procedures(fake).call("game_alerts", {})
    body = text(outcome)
    assert not outcome.is_error, body
    lines = body.splitlines()
    assert lines[1] == ("1. Masz wolne miejsce na doradcę (ważność: niska). Tekst z gry: You have a free Advisor "
                        "Slot | Hire one in the court.")
    assert lines[2].startswith("2. Za mało rywali (ważność: wysoka). Podpowiedzi nie odczytałem; tytuł z tabeli")
    assert "Too few rivals" in lines[2]
    assert lines[3] == "3. „Something New” (ważność: średnia). Tekst z gry: Something New | A line of detail."
    assert lines[4].startswith("4. Możesz nawracać prowincje na katolicyzm (ważność: średnia).")
    assert "Right-click" not in body
    assert outcome.summary == "Sprawdziłem alerty w grze (4)"
    finds = [a for n, a in fake.calls if n == "tongs_ui_find" and "alerticon_window" in a["selector"]]
    assert [a["selector"] for a in finds] == [f"alerts_parent/alerticon_window[{i}]" for i in (1, 2, 3, 4)]
    assert all(a["all"] is True for a in finds)
    tree = next(a for n, a in fake.calls if n == "tongs_ui_tree")
    assert tree["selector"] == "alerts_parent" and tree["all"] is True
    assert fake.count("tongs_release") == 1


async def test_hover_wiggles_and_checks_the_pointer() -> None:
    fake = FakeTongs()
    topbar(fake)
    windows = alerts_bar(fake, ALERT_SPECS[:2])
    fake.steal_reads = {1}  # the first hover read: the real mouse had the pointer, so it is not trusted
    outcome = await procedures(fake).call("game_alerts", {})
    assert not outcome.is_error, text(outcome)
    assert "Tekst z gry: You have a free Advisor Slot" in text(outcome)
    x, y = point_of(windows[0])
    moves = [(a["x"], a["y"]) for n, a in fake.calls if n == "tongs_move"]
    assert moves[:4] == [(x + 1, y), (x, y), (x + 1, y), (x, y)]
    names = [n for n, _ in fake.calls]
    first_cursor = names.index("tongs_cursor")
    assert names[first_cursor - 1] == "sleep" and fake.calls[first_cursor - 1][1]["seconds"] == 0.6
    x2, y2 = point_of(windows[1])
    # the second alert's hover: 3 tries, then the table; the first try goes straight there (the pointer
    # was elsewhere), the next two wiggle
    assert moves.count((x2 + 1, y2)) == 2 and moves.count((x2, y2)) == 3


async def test_a_map_tooltip_is_not_taken_for_the_alert() -> None:
    """Live e2e 2026-12-10: the truce alert came back as „Tarnów (Poland) - (@POL)” (the map's tooltip
    still up). Such a text is not the alert's: the title comes from the table of known icons."""
    fake = FakeTongs()
    topbar(fake)
    map_tip = "Tarnów (Poland) - (@POL)\nTerrain: Grasslands"
    truce = f"Truce will expire\n@TEUTeutonic Order - Expires in December, 1449\n{DISMISS}"
    alerts_bar(fake, [("GFX_alerticon_banner_low", "GFX_alerticons", 9, map_tip),
                      ("GFX_alerticon_banner_med", "GFX_alerticons", 64, None),
                      ("GFX_alerticon_banner_low", "GFX_alerticons", 9, truce)])
    outcome = await procedures(fake).call("game_alerts", {})
    body = text(outcome)
    assert not outcome.is_error, body
    lines = body.splitlines()
    assert "Tarnów" not in body
    assert lines[1].startswith("1. Kończy się rozejm (ważność: niska). Podpowiedzi nie odczytałem")
    assert lines[2].startswith("2. Mało ziem korony (ważność: średnia).") and "Low Crownland" in lines[2]
    assert lines[3].startswith("3. Kończy się rozejm (ważność: niska). Tekst z gry: Truce will expire")
    assert "@TEUTeutonic Order" in lines[3]


async def test_no_alerts() -> None:
    fake = FakeTongs()
    topbar(fake)
    outcome = await procedures(fake).call("game_alerts", {})
    assert not outcome.is_error and "nie ma teraz żadnych alertów" in text(outcome)
    assert outcome.summary == "Sprawdziłem alerty w grze: brak"


async def test_alert_open_reports_the_windows_it_opened() -> None:
    fake = FakeTongs()
    topbar(fake)
    windows = alerts_bar(fake, ALERT_SPECS)
    fake.open(w("provinceview", kind="window"))
    target = point_of(windows[1])

    def click(x: int, y: int, button: str) -> None:
        if (x, y) == target and button == "left":
            fake.open(w("countryview", kind="window"))
            fake.open(w("countrydiplomacyview", kind="window"))
            fake.close("provinceview")

    fake.on_point_click = click
    outcome = await procedures(fake).call("game_alert_open", {"index": 2})
    body = text(outcome)
    assert not outcome.is_error, body
    assert "Otworzyły się okna: countryview, countrydiplomacyview." in body
    assert "Zamknęły się: provinceview." in body and "ToolTip" not in body
    assert outcome.summary == "Otworzyłem okno do sprawy: Za mało rywali"
    clicks = [a for n, a in fake.calls if n == "tongs_click_point"]
    assert clicks == [{"x": target[0], "y": target[1], "button": "left"}]
    assert _between(fake, "tongs_click_point") == ["tongs_move", "tongs_cursor", "tongs_click_point"]
    assert fake.count("tongs_release") == 1


async def test_alert_open_of_an_unknown_icon_reads_its_title() -> None:
    fake = FakeTongs()
    topbar(fake)
    windows = alerts_bar(fake, ALERT_SPECS)
    fake.on_point_click = lambda x, y, b: fake.open(w("estates_view", kind="window")) \
        if (x, y) == point_of(windows[2]) else None
    outcome = await procedures(fake).call("game_alert_open", {"index": 3})
    assert not outcome.is_error, text(outcome)
    assert outcome.summary == "Otworzyłem okno do sprawy: Something New"


async def test_alert_open_with_nothing_opened_or_a_wrong_number() -> None:
    fake = FakeTongs()
    topbar(fake)
    alerts_bar(fake, ALERT_SPECS)
    outcome = await procedures(fake).call("game_alert_open", {"index": 1})
    assert outcome.is_error and "nie otworzyło się żadne nowe okno" in text(outcome)
    outcome = await procedures(fake).call("game_alert_open", {"index": 9})
    assert outcome.is_error and "Nie ma alertu nr 9; teraz są: 1, 2, 3, 4" in text(outcome)
    assert (await procedures(fake).call("game_alert_open", {"index": 0})).is_error


async def test_alert_covered_is_not_clicked() -> None:
    fake = FakeTongs()
    topbar(fake)
    alerts_bar(fake, ALERT_SPECS)
    fake.cursor = lambda p: {"widget": "DefaultPopup[1]/Background"}
    outcome = await procedures(fake).call("game_alert_dismiss", {"index": 1})
    assert outcome.is_error and "zasłania" in text(outcome)
    assert fake.count("tongs_click_point") == 0


def dismissable(fake: FakeTongs, windows: list[dict[str, Any]], works: bool = True) -> None:
    def click(x: int, y: int, button: str) -> None:
        parent = fake.node("alerts_parent")
        hit = next((n for n in parent["children"] if point_of(n) == (x, y)), None)
        if hit is not None and button == "right" and works:
            parent["children"].remove(hit)
            for i, n in enumerate(parent["children"], 1):  # the game numbers them anew
                n["_index"] = i

    fake.on_point_click = click


async def test_alert_dismiss_right_clicks_and_checks_the_count() -> None:
    fake = FakeTongs()
    topbar(fake)
    windows = alerts_bar(fake, ALERT_SPECS)
    dismissable(fake, windows)
    outcome = await procedures(fake).call("game_alert_dismiss", {"index": 2})
    body = text(outcome)
    assert not outcome.is_error, body
    assert "Alertów było 4, jest 3." in body
    assert outcome.summary == "Odrzuciłem alert: Za mało rywali"
    x, y = point_of(windows[1])
    assert [a for n, a in fake.calls if n == "tongs_click_point"] == [{"x": x, "y": y, "button": "right"}]
    assert fake.count("tongs_release") == 1


async def test_alert_dismiss_that_does_not_take() -> None:
    fake = FakeTongs()
    topbar(fake)
    windows = alerts_bar(fake, ALERT_SPECS)
    dismissable(fake, windows, works=False)
    outcome = await procedures(fake).call("game_alert_dismiss", {"index": 1})
    assert outcome.is_error and "nie zniknął" in text(outcome) and "Alertów było 4, jest 4." in text(outcome)
    assert outcome.summary == ""


# --------------------------------------------------------------------------- live gaps (2026-12-10)

async def test_windows_the_game_no_longer_draws_are_not_open() -> None:
    """B: views the player closed stay in the tree; over them the cursor sees no widget and a click
    is "covered" by nothing. They are neither reported nor clicked, and no Escape is pressed."""
    fake = FakeTongs()
    topbar(fake)
    fake.open(w("countrydiplomacyview", w("close_button", on_click=lambda: pytest.fail("not drawn")), kind="window"))
    fake.open(w("countryview", w("close_button", on_click=lambda: pytest.fail("not drawn")), kind="window"))
    fake.open(w("estate_item", kind="window"))  # a list-item template left at the top after a UI reload
    fake.not_drawn = {"countrydiplomacyview", "countryview", "estate_item"}
    outcome = await procedures(fake).call("game_close_windows", {})
    assert not outcome.is_error and "Nie było" in text(outcome), text(outcome)
    assert fake.clicks() == [] and fake.count("tongs_key") == 0
    probed = [a for n, a in fake.calls if n == "tongs_move"]
    assert len(probed) == 2  # the two views; never the topbar, the outliner or the template


async def test_alert_opening_a_view_left_in_the_tree_reports_it_opened() -> None:
    fake = FakeTongs()
    topbar(fake)
    windows = alerts_bar(fake, ALERT_SPECS)
    fake.open(w("countrydiplomacyview", kind="window"))
    fake.not_drawn = {"countrydiplomacyview"}  # closed by the player earlier

    def click(x: int, y: int, button: str) -> None:
        if (x, y) == point_of(windows[1]):
            fake.not_drawn.discard("countrydiplomacyview")  # the alert shows it again

    fake.on_point_click = click
    outcome = await procedures(fake).call("game_alert_open", {"index": 2})
    assert not outcome.is_error, text(outcome)
    assert "Otworzyły się okna: countrydiplomacyview." in text(outcome)


async def test_waiting_for_a_window_uses_what_is_on_screen() -> None:
    """B: a court view left in the tree does not count as opened: the shield is clicked."""
    fake = FakeTongs()
    court(fake)
    fake.open(w("countrycourtview", kind="window"))
    fake.not_drawn = {"countrycourtview"}

    def shield() -> None:
        fake.not_drawn.clear()
        fake.close("countrycourtview")
        opened.append(True)

    opened: list[bool] = []
    original = fake.node("topbar/player_shield")["_on_click"]
    fake.node("topbar/player_shield")["_on_click"] = lambda: (shield(), original())
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "adm"})
    assert not outcome.is_error, text(outcome)
    assert opened == [True] and "topbar/player_shield" in fake.clicks()


async def test_confirm_waits_and_clicks_again_when_refused_first() -> None:
    """C: the first click right after DefaultConfirm shows is refused; the second works."""
    fake = FakeTongs()
    court(fake)
    fake.refusals["DefaultConfirm/AgreeButton"] = ["failed"]
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "adm", "name": "Jan Judycki"})
    assert not outcome.is_error, text(outcome)
    assert fake.clicks().count("DefaultConfirm/AgreeButton") == 2
    first = next(i for i, (n, a) in enumerate(fake.calls)
                 if n == "tongs_ui_click" and a["selector"] == "DefaultConfirm/AgreeButton")
    assert ("sleep", {"seconds": 0.5}) in fake.calls[first - 3:first]  # waited before the first click


async def test_confirm_that_never_takes_is_reported() -> None:
    fake = FakeTongs()
    diplomacy(fake)
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "LIT", "action": "Improve Relation"})
    assert not outcome.is_error
    fake = FakeTongs()
    diplomacy(fake)
    fake.refusals["DefaultDiplomacyDialog/AgreeButton"] = ["failed", "failed", "failed"]
    outcome = await procedures(fake).call("game_diplomatic_action", {"tag": "LIT", "action": "Improve Relation"})
    assert outcome.is_error and "Nie mogłem kliknąć: Potwierdź" in text(outcome)
    assert fake.clicks().count("DefaultDiplomacyDialog/AgreeButton") == 3
    assert fake.text_of("topbar/text_diplomats") == "3/3"


async def test_leader_dialog_is_a_known_dialog() -> None:
    fake = FakeTongs()
    topbar(fake)
    fake.open(w("ConfirmAndNameLeaderDialog", w("Title", text="Confirm new leader", kind="text"),
                w("AgreeButton", on_click=lambda: pytest.fail("never agree")),
                w("DeclineButton", on_click=lambda: fake.close("ConfirmAndNameLeaderDialog")), kind="window"))
    outcome = await procedures(fake).call("game_close_windows", {})
    assert not outcome.is_error, text(outcome)
    assert fake.clicks() == ["ConfirmAndNameLeaderDialog/DeclineButton"]


async def test_covered_by_nothing_falls_back_to_a_checked_point_click() -> None:
    """D: tongs_ui_click says covered (covered_by null) while the real mouse has the pointer: find with
    all=true, wiggle onto the click point, check the cursor, click the point at once."""
    fake = FakeTongs()
    court(fake)
    fake.refusals["topbar/player_shield"] = ["covered", "covered"]
    fake.steal_reads = {1}  # the first try of the recipe: the real mouse moved
    outcome = await procedures(fake).call("game_advisor_candidates", {"slot": "adm"})
    assert not outcome.is_error, text(outcome)
    x, y = point_of(fake.node("topbar/player_shield"))
    names = [n for n, _ in fake.calls]
    click = names.index("tongs_click_point")
    assert fake.calls[click] == ("tongs_click_point", {"x": x, "y": y, "button": "left"})
    assert names[click - 4:click] == ["tongs_ui_find", "tongs_move", "tongs_move", "tongs_cursor"]  # no sleep
    assert fake.calls[click - 4][1] == {"selector": "topbar/player_shield", "all": True, "limit": 2}
    assert [a for n, a in fake.calls[click - 3:click - 1]] == [{"x": x + 1, "y": y}, {"x": x, "y": y}]
    assert names.count("tongs_cursor") >= 2  # the stolen read was not trusted


async def test_drawn_widget_that_says_hidden_is_clicked_by_point() -> None:
    """D: not_visible for a widget the game draws (visible false, measured on rival slots)."""
    fake = FakeTongs()
    topbar(fake)
    clicked: list[bool] = []
    fake.open(w("countrydiplomacyview", w("rival_slot", visible=False, on_click=lambda: clicked.append(True)),
                w("close_button"), kind="window"))
    answer = await _Run(fake, no_sleep, 20).click("countrydiplomacyview/rival_slot", "miejsce rywala")
    assert answer["ok"] is True and answer["via"] == "point" and clicked == [True]
    assert fake.clicks() == ["countrydiplomacyview/rival_slot"] * 2  # ui_click, its one retry, then by point


async def test_dialog_and_texts_are_read_with_all() -> None:
    """A: the state reads pass all=true."""
    fake = FakeTongs()
    court(fake)
    outcome = await procedures(fake).call("game_advisor_hire", {"slot": "adm", "candidate": 1})
    assert not outcome.is_error, text(outcome)
    trees = [a for n, a in fake.calls if n == "tongs_ui_tree" and a.get("selector") == "DefaultConfirm"]
    assert trees and all(a["all"] is True for a in trees)
    gold = [a for n, a in fake.calls if n == "tongs_ui_find" and a["selector"] == "topbar/text_gold"]
    assert gold and all(a["all"] is True for a in gold)


async def test_camera_off_the_map_after_the_jump_shows_the_target_again() -> None:
    """F: right after the jump the centre shows no province at all: one more jump."""
    fake = FakeTongs()
    orders = armies(fake)
    jumps: list[int] = []

    def goto(pid: int) -> int:
        jumps.append(pid)
        return 0 if len(jumps) == 1 else pid  # 0: the cursor sees no province (off the map)

    fake.on_goto = goto
    outcome = await procedures(fake).call("game_army_move", {"army": "Armia z Kraków", "province_id": SANDOMIERZ})
    assert not outcome.is_error, text(outcome)
    assert jumps == [SANDOMIERZ, SANDOMIERZ] and orders == [(960, 540, "Sandomierz")]


LEARNED = "Looming Disaster\n--------------\nAt least one major disaster is about to happen.\nShift Right-click to disable"


async def test_a_new_alert_icon_is_named_once_from_its_tooltip() -> None:
    fake = FakeTongs()
    topbar(fake)
    alerts_bar(fake, [("", "GFX_alerticons", 17, LEARNED), ("", "GFX_alert_tech_innovativeness", None, "Innovativeness is decreasing")])
    procs = procedures(fake)
    out = await procs._setup().brief()
    assert "Przypomnienia gry (2): Looming Disaster; Innovativeness is decreasing." in text(out)
    hovers = fake.count("tongs_move")
    assert "Looming Disaster" in text(await procs._setup().brief()) and fake.count("tongs_move") == hovers
    # po ponownym włączeniu: tylko nazwa z całej podpowiedzi, bo sam tytuł mógł być cudzy
    again = procedures(fake)
    assert again.alert_names.get("17") == "Looming Disaster" and again.alert_names.get("GFX_alert_tech_innovativeness") == ""


async def test_an_icon_without_a_tooltip_is_not_hovered_forever() -> None:
    fake = FakeTongs()
    topbar(fake)
    alerts_bar(fake, [("", "GFX_alerticons", 99, None)])
    procs = procedures(fake)
    for _ in range(3):
        out = await procs._setup().brief()
    moved = fake.count("tongs_move")
    assert "Nazw 1 nie odczytałem" in text(out)
    await procs._setup().brief()
    assert fake.count("tongs_move") == moved


def test_a_number_in_the_title_is_not_kept() -> None:
    names = AlertNames()
    names.learn("30", "Age of Discovery is ending in 5 months!", LEARNED)
    assert AlertNames().get("30") == "The current age is ending in … months!"   # nor is the age: the next one has the same icon
    path = data_dir() / FILE
    path.write_text(json.dumps({"30": "Age of Discovery is ending in … months!"}), encoding="utf-8")
    assert AlertNames().get("30") == "The current age is ending in … months!"   # also when it was learned before
