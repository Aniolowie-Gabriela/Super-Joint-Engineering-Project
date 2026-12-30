"""Procedury „Ustaw kraj” (eu4_supporter.game.country_setup) na atrapie Tongs.

Atrapa naśladuje to, co zmierzono na żywo 2026-12-10: indeks [n] w selektorze bez all liczy tylko
widoczne wiersze, listy przewijają się przyciskami (wiersz na klik) albo kółkiem, część kliknięć
w tor suwaka nie trafia, herb kraju czasem tylko „gasi” zapamiętany widok, a błąd rejestru
widżetów Tongs jest trwały.
"""

from __future__ import annotations

import fnmatch
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from eu4_supporter.game import country_setup
from eu4_supporter.game.country_setup import Slider, _visible_rank_selector
from eu4_supporter.game.procedures import MSG_REGISTRY, PROCEDURE_NAMES, TAB_BUTTONS, TABS_PL, VIEWS, GameProcedures
from eu4_supporter.game.setup_specs import SETUP_NAMES, SETUP_SPECS
from eu4_supporter.state import FIELDS
from tests.supporter.test_procedures import FakeTongs, _label, text, w

REGISTRY = {"ok": False, "error": "registry", "message": "the widget registry is unreadable"}


class SetupTongs(FakeTongs):
    """FakeTongs plus: index semantics of Tongs, rect hit-testing, events, wheel, registry error."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[dict[str, Any]] = []
        self.on_scroll: Callable[[int, int, int], None] = lambda steps, x, y: None
        self.registry_broken = False
        self.break_after: str | None = None  # a ui_click selector after which the registry breaks

    def match(self, selector: str, everything: bool = False) -> list[dict[str, Any]]:
        """Like Tongs: "name[n]" is the n-th match among the nodes the read includes (without all:
        only visible ones), so an all=true path index is not a click selector after a scroll."""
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

        current = [{"children": self.windows, "visible": True, "name": ""}]
        for desc, pattern in steps:
            found: list[dict[str, Any]] = []
            base, _, rest = pattern.partition("[")
            for node in current:
                pool = below(node) if desc else [c for c in node["children"] if c["visible"] or everything]
                if rest:
                    if everything:
                        hits = [c for c in pool if _label(c).lower() == pattern.lower()]
                    else:
                        same = [c for c in pool if fnmatch.fnmatchcase(c["name"].lower(), base.lower())]
                        n = int(rest.rstrip("]"))
                        hits = same[n - 1:n]
                else:
                    hits = [c for c in pool if fnmatch.fnmatchcase(c["name"].lower(), base.lower())]
                found += [c for c in hits if all(c is not f for f in found)]
            current = found
        return current

    def node_at(self, point: tuple[int, int] | None) -> dict[str, Any] | None:
        hit = super().node_at(point)
        if hit is not None or point is None:
            return hit
        best = None
        stack = [(n, 0) for n in self.windows]
        while stack:
            node, depth = stack.pop()
            stack += [(c, depth + 1) for c in node["children"]]
            r = node.get("rect")
            if r and r["x"] <= point[0] < r["x"] + r["w"] and r["y"] <= point[1] < r["y"] + r["h"]:
                if best is None or depth >= best[1]:
                    best = (node, depth)
        return best[0] if best else None

    async def __call__(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.registry_broken and name in ("tongs_ui_tree", "tongs_ui_find", "tongs_ui_click"):
            self.calls.append((name, dict(args)))
            return dict(REGISTRY)
        match name:
            case "tongs_event_list":
                self.calls.append((name, dict(args)))
                return {"ok": True, "events": list(self.events)}
            case "tongs_scroll":
                self.calls.append((name, dict(args)))
                self.on_scroll(args["steps"], args.get("x"), args.get("y"))
                return {"ok": True}
            case "tongs_player":
                self.calls.append((name, dict(args)))
                return {"ok": True, "tag": self.player, "date": "1445.1.1"}
        answer = await super().__call__(name, args)
        if name == "tongs_ui_click" and self.break_after and args.get("selector") == self.break_after and answer.get("ok"):
            self.registry_broken = True
        return answer


def run_procs(fake: SetupTongs) -> GameProcedures:
    async def sleep(seconds: float) -> None:
        fake.calls.append(("sleep", {"seconds": seconds}))

    return GameProcedures(fake, sleep=sleep)


class ScrollRows:
    """A list showing ``page`` rows from ``offset``: down/up buttons move one row, the wheel by steps."""

    def __init__(self, rows: list[dict[str, Any]], page: int) -> None:
        self.rows, self.page, self.offset = rows, page, 0
        self.refresh()

    def refresh(self) -> None:
        for i, row in enumerate(self.rows):
            row["visible"] = self.offset <= i < self.offset + self.page

    def move(self, by: int) -> None:
        self.offset = max(0, min(max(0, len(self.rows) - self.page), self.offset + by))
        self.refresh()

    def slider(self) -> dict[str, Any]:
        return w("standardlistbox_slider", w("downButton", on_click=lambda: self.move(1)),
                 w("upButton", on_click=lambda: self.move(-1)), kind="other")


# --------------------------------------------------------------------------- the scene

TABS = ("court", "diplomacy", "economy", "estates", "military", "technology")
VIEW_NAMES = {"court": "countrycourtview", "diplomacy": "countrydiplomacyview", "economy": "countryeconomyview",
              "estates": "countryestatesview", "military": "countrymilitaryview", "technology": "countrytechnologyview"}
TRACK = {"x": 462, "w": 276, "h": 24}


class Game:
    """Poland on 1 January 1445 as measured: topbar, alerts, the country view and its tabs."""

    def __init__(self, fake: SetupTongs, *, mil: str = "48", shield_misses: int = 0) -> None:
        self.fake = fake
        self.tab = "court"
        self.mil = mil
        self.shield_misses = shield_misses
        self.advisors = ["Jan Judycki", "No Advisor", "No Advisor"]
        self.rivals: list[str | None] = [None, None, None]
        self.candidates = [("TEU", "Teutonic Order", "-152", "-27%", "No navy"), ("HUN", "Hungary", "-20", "+40%", "No navy"),
                           ("LIT", "Lithuania", "+50", "-10%", "No navy"), ("BOH", "Bohemia", "0", "+5%", "No navy"),
                           ("DAN", "Denmark", "-5", "-60%", "+300%"), ("HAB", "Austria", "-10", "+20%", "No navy")]
        self.candidate_page = 6
        self.select_rivals_open = False
        self.estates = [{"name": "Clergy", "loyalty": "49%", "influence": "18%", "privileges": 0},
                        {"name": "Szlachta", "loyalty": "50%", "influence": "56%", "privileges": 1},
                        {"name": "Burghers", "loyalty": "49%", "influence": "14%", "privileges": 0}]
        self.crown = 30
        self.crown_enabled = {"sell_titles": True, "summon_diet": True, "seize_land": True}
        self.hidden_estates: set[int] = set()   # estate rows scrolled out of the list (visible false)
        self.hidden_crown: set[str] = set()     # crown land action rows with visible false
        self.crown_takes = True                 # False: Ok closes the dialog and nothing changes
        self.privileges = [("Burghers Land Rights", "-5%", True), ("Land of Commerce", "-10%", True),
                           ("Burghers in the Admiralty", "0%", False), ("Patronage of the Arts", "0%", True),
                           ("Burghers Crown Possessions", "-5%", True), ("Commercial Advisory Board", "0%", True)]
        self.cooldowns = {"Burghers Land Rights": "Cannot be revoked for 10 years!"}  # localisation 1.37.5
        self.privilege_effects: dict[str, str] = {}
        self.privilege_modifiers: dict[str, str] = {}
        self.privilege_rows: ScrollRows | None = None
        self.granted = ""
        self.sliders = {"Colonial Maintenance": 100.0, "Missionaries Maintenance": 100.0,
                        "Root Out Corruption": 10.0, "Army Maintenance": 100.0, "Fleet Maintenance": 100.0}
        self.slider_misses = 0
        self.leaders: list[str] = []
        self.army_label: str | None = None
        self.seats = [("Kraków", "Administrative Support", True), ("Poznań", "Placate Nobility", False)]
        self.issues = [("Appropriate Land for the State", "Will Increase Base Tax by 1."),
                       ("Fund Expansion of Universities", "Gain 50 Administrative Power.\nTechnology Cost: -5.0%"),
                       ("Fund Expansion of Bureaucracy", "Advisor Costs: -10.0%"),
                       ("Grant Concessions to the Clergy", "The Clergy Estate gains 20 loyalty."),
                       ("Guarantee Religious Minorities", "Tolerance of Heretics: +1.00"),
                       ("Treason Act", "National Unrest: -2.00"), ("Quartering of Troops", "Land Maintenance: -10%")]
        self.issue_rows: ScrollRows | None = None
        self.current_issue = ""
        self.alert_frames = [5, 43, 50, 51, 110, 111, 112]
        self.confirm_misses = 0
        self.decline_misses = 0    # Cancel clicks that do nothing
        self.asks = True           # False: a pick changes the game at once, no dialog
        self.diplomacy_of = "POL"  # measured: the Diplomacy tab shows the last country viewed
        fake.countries["POL"] = {"capital": 262, "diplomacy": {"rivals": []}}
        self.topbar()
        self.alerts()
        self.balance = {"incomes_total": "8.20", "expenses_total": "7.10", "balance": "+1.10"}
        self.interest = ""
        self.loans: list[tuple[str, str]] = []   # ("172¤ with interest 4%.", "Expires at 1449.11.11")
        self.repay_tooltip: str | None = None
        self.forts = ""
        self.tech = {"adm": ("3", "0%"), "dip": ("3", "+10%"), "mil": ("4", "+20%")}
        fake.open(w("outliner", kind="window"))

    # ---- windows

    def trouble(self) -> None:
        """A lost war, two sieges and loans: what the overview has to put first."""
        self.balance = {"incomes_total": "21.40", "expenses_total": "28.10", "balance": "-6.70"}
        self.interest = "2.60"
        self.fake.open(w("menubar", w("WarOverviewButtonWindow", w("waroverview_shieldItem", w(
            "progress", text="-34%", kind="text"), index=1, kind="window"), kind="window"), kind="window"))

        def row(kind: str, label: str, info: str = "", index: int = 1, visible: bool = True) -> dict[str, Any]:
            return w(f"outliner_{kind}_entry", w("entry_text", text=label, kind="text"),
                     w("info_text", text=info, kind="text"), index=index, kind="window", visible=visible)

        self.fake.close("outliner")
        self.fake.open(w("outliner", w("outliner_list", row("header", "Sieges"), row("siege", "Kraków", "61%"),
                                       row("siege", "Poznań", "40%", 2), row("header", "Armies", index=2),
                                       row("unit", "Armia Koronna", "9"), row("header", "Navies", index=3),
                                       row("header", "Battles", index=4, visible=False),
                                       row("combat", "Lwów", "-12%", visible=False),
                                       row("header", "Estates", index=5, visible=False),
                                       row("standard", "£estate_loyalty 35%", "Clergy", visible=False),
                                       kind="listbox"), kind="window"))

    def topbar(self) -> None:
        texts = {"text_gold": "46", "text_manpower": "9,140", "text_stability": "+0", "text_prestige": "+6",
                 "text_corruption": "1", "text_ADM": "50", "text_DIP": "48", "text_MIL": self.mil,
                 "text_diplomats": "2/3", "text_merchants": "0/2", "text_leg": "100"}
        kids = [w(k, text=v, kind="text") for k, v in texts.items()]
        kids.append(w("text_rep", text="0", kind="text", visible=False))
        kids.append(w("player_shield", on_click=self.shield))
        self.fake.open(w("topbar", *kids, kind="window"))

    def alerts(self) -> None:
        def alert(i: int, frame: int) -> dict[str, Any]:
            on_click = self.open_parliament if frame in (50, 51) else self.rivals_alert if frame == 43 else None
            return w("alerticon_window", w("alerticon_banner", sprite="GFX_alerticon_banner_low", kind="icon"),
                     w("alerticon", sprite="GFX_alerticons", frame=frame, kind="icon"),
                     index=i, visible=False, on_click=on_click)

        self.fake.open(w("alerts_parent", *[alert(i, f) for i, f in enumerate(self.alert_frames, 1)], kind="window"))

    def rivals_alert(self) -> None:
        self.diplomacy_of = "POL"
        self.close_country()
        self.tab = "diplomacy"
        self.open_country()

    def shield(self) -> None:
        if self.fake.window("countryview"):
            self.close_country()
        elif self.shield_misses:
            self.shield_misses -= 1  # measured: the shield only toggled a remembered view off
        else:
            self.open_country()

    def open_country(self) -> None:
        tabs = [w(f"tab_{t}", on_click=lambda t=t: self.show(t)) for t in TABS]
        self.fake.open(w("countryview", w("countryview_tabs", *tabs, kind="window"), kind="window"))
        self.show(self.tab)

    def close_country(self) -> None:
        self.fake.close("countryview", *VIEW_NAMES.values(), "estate_privileges_window")

    def show(self, tab: str) -> None:
        self.fake.close(*VIEW_NAMES.values())
        self.tab = tab
        self.fake.open(getattr(self, f"view_{tab}")())

    def refresh(self) -> None:
        if self.fake.window(VIEW_NAMES[self.tab]):
            self.fake.close(VIEW_NAMES[self.tab])
            self.fake.open(getattr(self, f"view_{self.tab}")())

    def close(self) -> dict[str, Any]:
        return w("close_button", text="Close", on_click=self.close_country)

    def confirm(self, title: str, desc: str, on_ok: Callable[[], Any]) -> None:
        def agree() -> None:
            if self.confirm_misses:
                self.confirm_misses -= 1  # measured: the first Ok right after the dialog shows can fail
                return
            self.fake.close("DefaultConfirm")
            on_ok()

        if not self.asks:
            on_ok()
            return
        self.fake.open(w("DefaultConfirm", w("Title", text=title, kind="text"), w("Description", text=desc, kind="text"),
                         w("AgreeButton", text="Ok", on_click=agree),
                         w("DeclineButton", text="Cancel", on_click=lambda: self.decline("DefaultConfirm")),
                         kind="window"))

    def decline(self, dialog: str) -> None:
        if self.decline_misses:
            self.decline_misses -= 1
        else:
            self.fake.close(dialog)

    # ---- views

    def view_court(self) -> dict[str, Any]:
        items = [w("countrycourtview_abilitylistitem", w("advisor_name", text=name, kind="text"), index=i, kind="window")
                 for i, name in enumerate(self.advisors, 1)]
        return w("countrycourtview", self.close(), w("abilities_listbox", *items, kind="listbox"), kind="window")

    def view_diplomacy(self) -> dict[str, Any]:
        slots = []
        for k, tag in enumerate(self.rivals, 1):
            extra = {"flag": tag} if tag else {}
            slots.append(w("countrydiplomacyview_shielditem_rival",
                           w("shield", on_click=self.open_select, visible=False, **extra), index=k, kind="window"))
        rows = []
        for i, (tag, name, opinion, army, navy) in enumerate(self.candidates, 1):
            rows.append(w("possible_rival_entry", w("button_action", on_click=lambda t=tag, n=name: self.pick_rival(t, n)),
                          w("flag", flag=tag), w("name", text=name, kind="text"), w("opinion", text=opinion, kind="text"),
                          w("army", text=army, kind="text"), w("navy", text=navy, kind="text"), index=i, kind="window"))
        self.candidate_rows = ScrollRows(rows, self.candidate_page)
        select = w("select_rivals_window", w("list", *rows, self.candidate_rows.slider(), kind="listbox"),
                   w("back", text="Back", on_click=self.close_select), visible=self.select_rivals_open, kind="window")
        if self.diplomacy_of != "POL":
            slots = [w("countrydiplomacyview_shielditem_rival", w("shield", flag=t), index=k, kind="window")
                     for k, t in enumerate(("DAN", "HUN", "GOL"), 1)]  # Lithuania's rivals (measured)
        return w("countrydiplomacyview", self.close(), w("countryshield", flag=self.diplomacy_of),
                 w("rivals_box", *slots, kind="listbox"), select, kind="window")

    def open_select(self) -> None:
        self.select_rivals_open = True
        self.refresh()

    def close_select(self) -> None:
        self.select_rivals_open = False
        self.refresh()

    def pick_rival(self, tag: str, name: str) -> None:
        def ok() -> None:
            self.rivals[self.rivals.index(None)] = tag
            self.fake.countries["POL"]["diplomacy"]["rivals"] = [{"first": "POL", "second": t} for t in self.rivals if t]
            self.candidates = [c for c in self.candidates if c[0] != tag]
            self.candidates.reverse()  # measured: the list reorders after each pick
            self.select_rivals_open = False
            self.refresh()

        self.confirm("Confirm Rival", f"By setting {name} as a rival, you will announce to the world that they are your "
                     "rival.\nAre you sure?", ok)  # localisation 1.37.5

    def view_technology(self) -> dict[str, Any]:
        tables = [w(f"countrytechnologyview_table_{kind}_tech", w("current_tech_level", text=level, kind="text"),
                    w("time_value", text=extra, kind="text"), kind="window") for kind, (level, extra) in self.tech.items()]
        return w("countrytechnologyview", self.close(), w("tables", *tables, kind="window"), kind="window")

    def view_economy(self) -> dict[str, Any]:
        rows = [w("countryeconomyview_listitem", w("name", text="Advisors", kind="text"), index=1, kind="window")]
        if self.forts:
            rows.append(w("countryeconomyview_listitem", w("name", text="Fort Maintenance", kind="text"),
                          w("value", text=self.forts, kind="text"), index=21, kind="window"))
        if self.interest:
            rows.append(w("countryeconomyview_listitem", w("name", text="Interest", kind="text"),
                          w("value", text=self.interest, kind="text"), index=20, kind="window"))
        totals = [w(name, text=value, kind="text") for name, value in self.balance.items()]
        for k, (label, percent) in enumerate(self.sliders.items(), 1):
            cost = [w("value", text="7.82", kind="text")] if label == "Army Maintenance" else []
            rows.append(w("countryeconomyview_listitem", w("name", text=label, kind="text"), *cost, index=k + 1, kind="window"))
            y = 580 + 50 * k
            knob_x = TRACK["x"] + percent / 100 * (TRACK["w"] - 24)
            rows.append(w("countryeconomyview_listitem_slider", w(
                "slider", w("SliderButton", rect={"x": round(knob_x), "y": y, "w": 24, "h": 24}),
                w("TrackButton", rect={"x": TRACK["x"], "y": y, "w": TRACK["w"], "h": 24}),
                rect={"x": 435, "y": y, "w": 330, "h": 27}, kind="other"), index=k, kind="window"))
        repay = w("repay_all_loans", tooltip=self.repay_tooltip)
        return w("countryeconomyview", self.close(), *totals, w("repay_loan", on_click=self.open_loans), repay,
                 w("expenses_listbox", *rows, kind="listbox"), kind="window")

    def open_loans(self) -> None:
        """The game's own list of loans (countryeconomyview.gui), a child of the economy tab."""
        view = self.fake.window("countryeconomyview")
        if not self.loans or view is None:
            return
        rows = [w("countryeconomyview_loanrepayitem", w("loan_amount_interest", text=amount, kind="text"),
                  w("loan_expire", text=due, kind="text"), w("pay_button", on_click=lambda: self.loans.clear()),
                  index=n, kind="window") for n, (amount, due) in enumerate(self.loans, 1)]
        window = w("countryeconomyview_repayloan", w("title", text=f"Our current {len(rows)} loan(s)", kind="text"),
                   w("loans_listbox", *rows, kind="listbox"),
                   w("back_button", on_click=lambda: view["children"].remove(window)), kind="window")
        view["children"].append(window)

    def slider_click(self, x: int, y: int, button: str) -> None:
        if self.tab != "economy" or button != "left":
            return
        for k, label in enumerate(self.sliders, 1):
            top = 580 + 50 * k
            if top <= y < top + 24 and TRACK["x"] <= x < TRACK["x"] + TRACK["w"]:
                if self.slider_misses:
                    self.slider_misses -= 1  # measured: about one click in three does not take
                    return
                centre = min(max(x, TRACK["x"] + 12), TRACK["x"] + TRACK["w"] - 12)
                self.sliders[label] = (centre - 12 - TRACK["x"]) / (TRACK["w"] - 24) * 100
                self.refresh()

    def view_estates(self) -> dict[str, Any]:
        items = []
        for i, e in enumerate(self.estates, 1):
            # measured 2026-12-10: a granted privilege's icon (privilege_button) lies over its slot's frame,
            # which says enabled; a click on that frame is refused as covered and opens nothing
            slots = [w("estate_privilege_item", w("privilege_frame_button", on_click=lambda: None),
                       w("privilege_button", kind="button", sprite="GFX_privilege_religious_diplomats",
                         tooltip=dict(enumerate(e.get("granted", ()), 1)).get(n)), index=n, kind="window")
                     for n in range(1, e["privileges"] + 1)]
            slots.append(w("estate_privilege_item", w("privilege_frame_button", on_click=lambda i=i: self.open_privileges(i)),
                           index=len(slots) + 1, kind="window"))
            items.append(w("estate_item", w("name", text=e["name"], kind="text"), w("loyalty", text=e["loyalty"], kind="text"),
                           w("influence", text=e["influence"], kind="text"),
                           w("privileges_count", text=f"{e['privileges']} / 6", kind="text"),
                           w("privileges_list", *slots, kind="listbox"), index=i, kind="window",
                           visible=i not in self.hidden_estates))
        shares = [w("estate_dev_share_item", w("estate_icon", sprite="GFX_estates_icons_colour-stroke", frame=i, kind="icon"),
                    w("dev_share_text", text="20%", kind="text"), index=i, kind="window") for i in (1, 2, 3)]
        shares.append(w("estate_dev_share_item", w("estate_icon", sprite="GFX_crownland", kind="icon"),
                        w("dev_share_text", text=f"{self.crown}%", kind="text"), index=4, kind="window"))
        actions = [w("crown_land_interaction_item", w("interaction_button", sprite=sprite, enabled=self.crown_enabled[key],
                                                      on_click=lambda k=key: self.crown_action(k)), index=n, kind="window",
                         visible=key not in self.hidden_crown)
                   for n, (key, sprite) in enumerate((("sell_titles", "GFX_sale_of_titles"), ("summon_diet", "GFX_summon_the_diet"),
                                                      ("seize_land", "GFX_seize_land")), 1)]
        gridbox = w("estate_items_gridbox", *items, kind="listbox")
        return w("countryestatesview", self.close(), w("estates_dev_share_gridbox", *shares, kind="listbox"),
                 w("crown_land_interactions", *actions, kind="listbox"),
                 w("estates_listbox", w("estate_gridbox_proxy", gridbox, kind="window"), kind="listbox"), kind="window")

    def crown_action(self, key: str) -> None:
        def ok() -> None:
            if key == "summon_diet":
                for e in self.estates:
                    e["loyalty"] = f"{int(e['loyalty'].rstrip('%')) + 5}%"
                self.fake.events.append({"number": 1, "id": "estate_privileges_and_agendas_events.3",
                                         "title": "The Agenda of the Diet",
                                         "options": [{"number": 1, "text": "The Proposal of the Clergy", "enabled": True},
                                                     {"number": 2, "text": "The Proposal of the Szlachta", "enabled": True}]})
            elif self.crown_takes:
                self.crown += 5 if key == "seize_land" else -10
            self.refresh()

        titles = {"sell_titles": "Confirm Sale of Titles", "summon_diet": "Confirm Summon the Diet",
                  "seize_land": "Confirm Seize Land"}
        self.confirm(titles[key], "Do you want to make the following changes to your Crown Lands:\nAll Estates will gain 5 loyalty.", ok)

    def open_privileges(self, i: int) -> None:
        estate = self.estates[i - 1]
        rows = []
        for n, (title, land, enabled) in enumerate(self.privileges, 1):
            rows.append(w("estate_privilege_entry", w("title", text=title, kind="text"),
                          w("modifiers", text="Modifiers:\n" + self.privilege_modifiers.get(
                              title, "Governing Capacity: +100"), kind="text"),
                          # the two headings as in the game (talk log of 2026-12-27, localisation)
                          w("effects", text="Effect:\n" + self.privilege_effects[title] if title in self.privilege_effects
                            else "Effects:\nHas no effects upon being granted.", kind="text"),
                          w("cooldown", text=self.cooldowns.get(title, ""), kind="text"),
                          w("loyalty_entry", w("loyalty", text="5%", kind="text"), kind="window"),
                          w("influence_entry", w("influence", text="5%", kind="text"), kind="window"),
                          w("landshare_entry", w("landshare", text=land, kind="text"), kind="window"),
                          w("max_absolutism_entry", w("max_absolutism", text="-5", kind="text"), kind="window"),
                          w("privilege_button", enabled=enabled, on_click=lambda t=title, e=estate: self.grant(e, t)),
                          index=n, kind="window"))
        self.privilege_rows = ScrollRows(rows, 3)
        self.fake.on_scroll = lambda steps, x, y: self.privilege_rows.move(-steps) if self.privilege_rows else None
        self.fake.open(w("estate_privileges_window", w("label", text=f"Grant {estate['name']} privileges", kind="text"),
                         w("close_button", text="Close", on_click=lambda: self.fake.close("estate_privileges_window")),
                         w("privileges_listbox", *rows, self.privilege_rows.slider(), kind="listbox"), kind="window"))

    def grant(self, estate: dict[str, Any], title: str) -> None:
        def ok() -> None:
            estate["privileges"] += 1
            estate["influence"] = f"{int(estate['influence'].rstrip('%')) + 5}%"
            self.granted = title
            self.fake.close("estate_privileges_window")
            self.refresh()

        self.confirm("Grant Privilege", f"Are you sure you want to grant the Privilege {title} to the "
                     f"{estate['name']}?\nAll other Estates will lose loyalty.", ok)  # localisation 1.37.5

    def view_military(self) -> dict[str, Any]:
        entries = [w("leader_list_entry", w("leader_name", text=n, kind="text"), w("leader_assignment", text="---", kind="text"),
                     index=i, kind="window") for i, n in enumerate(self.leaders, 1)]
        return w("countrymilitaryview", self.close(),
                 w("button_recruit_general", enabled=int(self.mil) >= 50, on_click=self.recruit),
                 w("leaderlist_window", w("army_label", text=self.army_label or f"Army: {len(self.leaders)}/2", kind="text"),
                   w("leaderlist", *entries, kind="listbox"), kind="window"), kind="window")

    def recruit(self) -> None:
        def agree() -> None:
            self.fake.close("ConfirmAndNameLeaderDialog")
            self.leaders.append("Oskar Mycielski")
            self.mil = str(int(self.mil) - 50)
            self.topbar()
            self.refresh()

        if not self.asks:
            agree()
            return
        self.fake.open(w("ConfirmAndNameLeaderDialog", w("Title", text="Confirm new leader", kind="text"),
                         w("Description", text="This will cost 50 mil", kind="text"),
                         w("AgreeButton", text="Ok", on_click=agree),
                         w("DeclineButton", on_click=lambda: self.decline("ConfirmAndNameLeaderDialog")),
                         kind="window"))

    # ---- parliament

    def open_parliament(self) -> None:
        rows = [w("new_issue_entry", w("name", text=n, kind="text"), w("effect", text=e, kind="text"),
                  w("select_button", text="Select", on_click=lambda n=n: self.debate(n)), index=i, kind="window")
                for i, (n, e) in enumerate(self.issues, 1)]
        self.issue_rows = ScrollRows(rows, 5)
        select = w("select_new_issue_window", w("list", *rows, self.issue_rows.slider(), kind="listbox"),
                   w("back", text="Back", on_click=lambda: self.set_visible("parliament_window/select_new_issue_window", False)),
                   visible=False, kind="window")
        debating = bool(self.current_issue)
        self.fake.open(w("parliament_window", w("title", text="Polish Sejm", kind="text"),
                         w("num_seats", text="Seats (2)", kind="text"),
                         w("seats_listbox", *(w("seat_entry", w("province", text=name, kind="text"),
                                                w("bribe_button", text=wants, enabled=enabled), index=i, kind="window")
                                              for i, (name, wants, enabled) in enumerate(self.seats, 1)), kind="listbox"),
                         w("current_issue", text=f"Debated Issue: {self.current_issue}", kind="text", visible=debating),
                         w("current_issue_effect", text=dict(self.issues).get(self.current_issue, ""), kind="text",
                           visible=debating),
                         w("chance_to_win", text="0%", kind="text", visible=debating),
                         w("chance_to_end", text="0%", kind="text", visible=debating),
                         w("start_issue", text="Start Debate", visible=not debating,
                           on_click=lambda: self.set_visible("parliament_window/select_new_issue_window", True)),
                         w("close_button", text="Close", on_click=self.close_parliament),
                         select, kind="window"))

    def close_parliament(self) -> None:
        # measured 2026-12-10: the issue list's background lies over the parliament's Close button
        if self.fake.hidden_too("parliament_window/select_new_issue_window").get("visible") is False:
            self.fake.close("parliament_window")

    def set_visible(self, path: str, shown: bool) -> None:
        self.fake.hidden_too(path)["visible"] = shown

    def debate(self, name: str) -> None:
        self.current_issue = name
        self.fake.close("parliament_window")
        self.open_parliament()


@pytest.fixture
def fake() -> SetupTongs:
    return SetupTongs()


def calls_named(fake: SetupTongs, name: str) -> list[dict[str, Any]]:
    return [a for n, a in fake.calls if n == name]


# --------------------------------------------------------------------------- specs and helpers

def test_setup_specs_are_wired_with_plain_schemas() -> None:
    assert SETUP_NAMES <= PROCEDURE_NAMES
    kinds = {s.name: s.kind for s in SETUP_SPECS}
    assert kinds == {
        "game_country_overview": "read", "game_rival_candidates": "read", "game_rivals_set": "act",
        "game_parliament_issues": "read", "game_parliament_debate": "act", "game_estates": "read",
        "game_estate_privileges": "read", "game_estate_privilege_grant": "act", "game_crown_land": "act",
        "game_budget_set": "act", "game_general_recruit": "act", "game_edicts": "read", "game_edict_set": "act",
    }
    for spec in SETUP_SPECS:
        jsonschema.Draft202012Validator.check_schema(spec.input_schema)
        schema = spec.input_schema
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert "anyOf" not in str(schema) and "oneOf" not in str(schema)


def test_visible_rank_selector_counts_only_visible_rows() -> None:
    path = "estate_privileges_window/privileges_listbox/estate_privilege_entry[6]/privilege_button"
    assert _visible_rank_selector(path, 6, [4, 5, 6]) == \
        "estate_privileges_window/privileges_listbox/estate_privilege_entry[3]/privilege_button"
    assert _visible_rank_selector("a/list/e[2]/b", 2, [1, 2, 3]) == "a/list/e[2]/b"
    assert _visible_rank_selector("a/list/e/b", 1, [1]) == "a/list/e/b"


def test_slider_percent_and_click_points() -> None:
    s = Slider("root_out_corruption", "Root Out Corruption", "x/slider", (462, 684, 276, 24), (486, 684, 24, 24))
    assert round(s.percent, 1) == 9.5  # measured knob at x 486
    assert s.x_for(0) == 470 and s.x_for(100) == 730  # clicks past the knob's half width reach the ends
    assert s.x_for(50) == 600 and s.y == 696


async def test_bad_arguments_are_refused_before_any_call(fake: SetupTongs) -> None:
    procs = run_procs(fake)
    for name, args in (("game_budget_set", {"slider": "army_maintenance", "percent": 120}),
                       ("game_rivals_set", {"tags": []}), ("game_crown_land", {"action": "burn"}),
                       ("game_general_recruit", {"assign_to": "x", "extra": 1})):
        out = await procs.call(name, args)
        assert out.is_error and "Złe dane" in text(out)
    assert fake.calls == []


# --------------------------------------------------------------------------- overview

async def test_overview_reports_everything_and_closes(fake: SetupTongs) -> None:
    Game(fake).estates[1]["privileges"] = 0   # a granted privilege is hovered for its name: tested below
    fake.countries["POL"]["diplomacy"]["rivals"] = ["DAN"]  # measured: a list of tags
    fake.events.append({"title": "Herald", "options": [{"number": 1, "text": "Fine", "enabled": True}]})
    out = await run_procs(fake).call("game_country_overview", {})
    body = text(out)
    assert not out.is_error, body
    assert out.summary == "Sprawdziłem stan kraju"
    assert "złoto 46" in body and "legitymizacja 100" in body and "tradycja" not in body
    assert "ADM 50 / DIP 48 / MIL 48" in body and "wolni dyplomaci 2 z 3, wolni kupcy 0 z 2" in body
    assert "Za mało rywali" in body and "Masz wolne miejsce na doradcę" in body
    assert "Rywale: DAN (Dania); wolne miejsca: 2 z 3." in body
    assert "Doradcy: wolne miejsca: DIP, MIL" in body
    assert "Parlament (Parliament): brak debaty; za mało miejsc w parlamencie." in body
    assert "Clergy (duchowieństwo): lojalność 49%, wpływ 18%, przywileje 0 / 6" in body
    assert "Ziemie korony (Crown Land): 30%" in body and "zwołanie sejmiku stanów (Summon the Diet; dostępna)" in body
    assert "Root Out Corruption 10%," in body and "Army Maintenance 100% (7.82)" in body
    assert "Army Maintenance 100%" in out.values["suwaki budżetu"] and "7.82" not in out.values["suwaki budżetu"]   # koszt drga co miesiąc
    assert "Generałowie: Army: 0/2; rekrutacja generała (50 MIL): niedostępna." in body
    assert "„Herald” — opcje: 1. Fine" in body
    assert not fake.window("countryview") and "Zostały otwarte" not in body
    assert calls_named(fake, "tongs_ui_click")[0] == {"selector": "topbar/player_shield"}
    # no hover: alert titles come from the frame table
    assert not [a for a in calls_named(fake, "tongs_ui_find") if a.get("selector") == "ToolTip"]


async def test_overview_puts_what_is_going_on_before_the_settings(fake: SetupTongs) -> None:
    """The report always listed advisors, rivals and estates, and said nothing about a lost war: the model
    had to find it on its own, or talked about what the report did list."""
    game = Game(fake)
    game.trouble()
    out = await run_procs(fake).call("game_country_overview", {})
    body = text(out)
    assert not out.is_error, body
    assert "Budżet miesięczny: dochody 21.40, wydatki 28.10, bilans -6.70, odsetki od pożyczek 2.60." in body
    assert "Wojny: 1 (wynik: -34%)." in body
    # the battle is scrolled out of the list; an empty section and the estates are left out
    assert "Lista po prawej: [Sieges]; Kraków 61%; Poznań 40%; [Armies]; Armia Koronna 9; [Battles]; Lwów -12%." in body
    settings = body.index("Ustawienia (są tu zawsze")
    assert max(map(body.index, ("bilans", "Wojny:", "Kraków", "Wydarzenia:"))) < settings
    assert settings < min(map(body.index, ("Przypomnienia gry", "Doradcy:", "Rywale:", "Stany (Estates):", "Parlament (Parliament):", "suwaki")))


async def test_overview_names_the_granted_privileges_and_hovers_each_only_once(fake: SetupTongs) -> None:
    game = Game(fake)
    game.estates[0] |= {"privileges": 2, "granted": ["Religious State\nCan't be revoked until 1454.11.11.", "Religious Diplomats"]}
    procs = run_procs(fake)
    out = await procs.call("game_country_overview", {})
    assert "przywileje 2 / 6 (Religious State, Religious Diplomats)" in text(out), text(out)
    # the Nobility's privilege gave no tooltip: a list with a gap would look like a privilege taken away
    assert "przywileje" not in out.values
    game.estates[1]["granted"] = ["Strong Duchies"]
    out = await procs.call("game_country_overview", {})
    assert out.values["przywileje"] == "Religious State; Religious Diplomats; Strong Duchies"
    fake.calls.clear()
    await procs.call("game_country_overview", {})
    assert not [a for a in calls_named(fake, "tongs_ui_find") if a.get("selector") == "ToolTip"]


async def test_overview_tells_the_number_and_the_sum_of_the_loans(fake: SetupTongs) -> None:
    game = Game(fake)
    out = await run_procs(fake).call("game_country_overview", {})
    assert "Pożyczki" not in text(out)      # no interest line: nothing known about loans
    game.interest = "0.00"
    out = await run_procs(fake).call("game_country_overview", {})
    assert "Pożyczki: brak." in text(out) and out.values["pożyczki"] == "brak"
    game.interest = "2.30"
    game.loans = [("172¤ with interest 4%.", "Expires at 1449.11.11"), ("1,172¤ with interest 1%.", "Expires at 1448.2.1"),
                  ("172¤ with interest 4%.", "Expires at 1450.1.1")]
    out = await run_procs(fake).call("game_country_overview", {})
    assert out.values["pożyczki"] == "3 na razem 1516¤ (2× 4%, 1× 1%), pierwsza do spłaty 1448.2.1", text(out)
    assert "Army Maintenance 100%" in text(out) and len(game.loans) == 3     # nothing was repaid
    assert not any("pay_button" in str(a) or "repay_all" in str(a.get("selector")) for a in calls_named(fake, "tongs_ui_click"))


async def test_loans_without_the_list_come_from_the_repay_tooltip(fake: SetupTongs) -> None:
    game = Game(fake)
    game.interest = "2.30"
    game.repay_tooltip = "Repay 4 loans.\nYou have enough money to repay 4 of your loans. This will cost 722¤"
    out = await run_procs(fake).call("game_country_overview", {})
    assert out.values["pożyczki"] == "co najmniej 4, spłata razem 722¤", text(out)
    game.repay_tooltip = "You don't have enough money to repay any loans."
    out = await run_procs(fake).call("game_country_overview", {})
    assert "Pożyczki: są, ale liczby i kwoty nie odczytałem." in text(out)


async def test_overview_does_not_claim_peace_or_a_budget_it_did_not_see(fake: SetupTongs) -> None:
    game = Game(fake)
    game.balance = {}
    body = text(await run_procs(fake).call("game_country_overview", {}))
    assert "Wojny: nie widzę ikon wojen." in body and "Budżet miesięczny" not in body
    assert "Army Maintenance 100%" in body     # the sliders do not depend on the totals


async def test_overview_unknown_alert_and_shield_that_only_toggles(fake: SetupTongs) -> None:
    game = Game(fake, shield_misses=1)
    game.alert_frames = [77]
    game.alerts()
    out = await run_procs(fake).call("game_country_overview", {})
    assert not out.is_error, text(out)
    assert "Przypomnienia gry (1): bez nazw. Nazw 1 nie odczytałem, poda je game_alerts." in text(out)
    assert "przypomnienia gry" in out.values and "77" not in out.values["przypomnienia gry"]
    assert "arlament" not in text(out)           # a country without a parliament: not a word about it
    assert [a["selector"] for a in calls_named(fake, "tongs_ui_click")][:2] == ["topbar/player_shield"] * 2


async def test_overview_infers_a_running_debate(fake: SetupTongs) -> None:
    """e2e 2026-12-10: during a debate the game shows only „Too few Seats”; the overview said just
    „za mało miejsc w parlamencie”, as if nothing were debated."""
    game = Game(fake)
    game.alert_frames = [5, 51]
    game.alerts()
    out = await run_procs(fake).call("game_country_overview", {})
    body = text(out)
    assert not out.is_error, body
    assert "Parlament (Parliament): za mało miejsc w parlamencie; debata zapewne trwa" in body


async def test_overview_without_country_view_still_reports_the_topbar(fake: SetupTongs) -> None:
    Game(fake, shield_misses=5)
    out = await run_procs(fake).call("game_country_overview", {})
    assert not out.is_error
    assert "złoto 46" in text(out) and "Nie odczytałem: widok kraju" in text(out)


async def test_the_state_for_every_question_opens_no_window(fake: SetupTongs) -> None:
    Game(fake)
    fake.countries["POL"]["diplomacy"] |= {
        "rivals": ["DAN"], "alliance": [{"first": "LIT", "second": "POL"}], "subjects": ["MAZ"], "overlord": None}
    out = await run_procs(fake).state(False)
    body = text(out)
    assert not out.is_error, body
    assert "złoto 46" in body and "Rywale: DAN (Dania); wolne miejsca: 2 z 3." in body and "Za mało rywali" in body
    assert "Dyplomacja: sojusze: LIT (Litwa); małżeństwa: brak; poddani: MAZ (Mazowsze)." in body
    assert not calls_named(fake, "tongs_ui_click") and not calls_named(fake, "tongs_key") and not fake.window("countryview")
    assert out.values["złoto"] == "46" and out.values["punkty DIP"] == "48" and out.values["sojusze"] == "LIT (Litwa)"
    assert set(out.values) <= set(FIELDS) and "ziemie korony" not in out.values


async def test_a_screen_without_the_map_does_not_say_that_nothing_is_wrong(fake: SetupTongs) -> None:
    game = Game(fake)
    game.alerts()
    fake.close("topbar")
    for out in (await run_procs(fake)._setup().brief(), await run_procs(fake)._setup().overview()):
        assert "przypomnienia gry" not in out.values and "wojny" not in out.values
        assert "Nie odczytałem: przypomnienia gry i wojny" in text(out) and "Przypomnienia gry: brak" not in text(out)


async def test_a_privilege_that_came_and_went_is_read_again(fake: SetupTongs) -> None:
    game, procs = Game(fake), run_procs(fake)
    for count, granted in ((1, ["Strong Duchies"]), (0, []), (1, ["Right of Counsel"])):
        game.estates[1] |= {"privileges": count, "granted": granted}
        out = await procs._setup().overview()
    assert "Right of Counsel" in out.values["przywileje"] and "Strong Duchies" not in out.values["przywileje"]


async def test_the_look_between_questions_only_reads(fake: SetupTongs) -> None:
    game = Game(fake)
    game.alert_frames = [43, 77]                              # 77: an icon without a name, never hovered here
    game.alerts()
    fake.countries["GRA"] = {"capital": 223, "diplomacy": {"toward_player": {"truce": True}}}
    fake.countries["ENG"] = {"capital": 236, "diplomacy": None}
    out = await run_procs(fake).glance(["GRA", "ENG"])
    assert out.values["złoto"] == "46" and out.values["przypomnienia gry"] == "Za mało rywali (Too few rivals)"
    assert out.values["wojny"] == "brak" and out.values["rozejm GRA"] == "tak" and "rozejm ENG" not in out.values
    assert {name for name, _ in fake.calls} <= {"tongs_ui_tree", "tongs_ui_find", "tongs_country"}, fake.calls
    fake.close("topbar")                                      # no map on screen: nothing to conclude, not „no reminders”
    assert (await run_procs(fake).glance()).values == {}


async def test_the_whole_report_gives_its_values_too(fake: SetupTongs) -> None:
    Game(fake).trouble()
    out = await run_procs(fake).state(True)
    assert "Stany (Estates):" in text(out) and set(out.values) <= set(FIELDS)
    assert out.values["bilans"] == "-6.70" and out.values["odsetki"] == "2.60" and out.values["ziemie korony"] == "30%"
    assert out.values["wojny"] == "wojna 1 (wynik -34%)" and "Army Maintenance 100%" in out.values["suwaki budżetu"]


# --------------------------------------------------------------------------- rivals

async def test_rival_candidates_lists_and_closes(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_rival_candidates", {})
    assert not out.is_error, text(out)
    assert "1. TEU Teutonic Order: opinia o nas -152, armia -27%, flota No navy" in text(out)
    assert "wolne miejsca: 3 z 3" in text(out)
    assert not fake.window("countryview")


async def test_rivals_set_by_flag_reports_missing_and_verifies(fake: SetupTongs) -> None:
    game = Game(fake)
    game.confirm_misses = 1
    out = await run_procs(fake).call("game_rivals_set", {"tags": ["TEU", "XXX", "dan"]})
    assert not out.is_error, text(out)
    assert game.rivals == ["TEU", "DAN", None]
    assert "Ustawiłem rywali: TEU (Zakon Krzyżacki), DAN (Dania)." in text(out)
    assert "Nie ma na liście kandydatów (gra nie pozwala ich wybrać): XXX" in text(out)
    assert out.summary == "Ustawiłem rywali: Zakon Krzyżacki, Dania. Nie ustawiłem: XXX"
    assert not fake.window("countryview")


async def test_rivals_set_scrolls_a_hidden_candidate_and_clicks_its_visible_rank(fake: SetupTongs) -> None:
    game = Game(fake)
    game.candidate_page = 3  # TEU HUN LIT shown, DAN (5th) hidden
    out = await run_procs(fake).call("game_rivals_set", {"tags": ["DAN"]})
    assert not out.is_error, text(out)
    assert game.rivals == ["DAN", None, None]
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert any(c.endswith("standardlistbox_slider/downButton") for c in clicks)
    assert "countrydiplomacyview/select_rivals_window/list/possible_rival_entry[3]/button_action" in clicks


async def test_rivals_set_reaches_our_diplomacy_through_the_alert(fake: SetupTongs) -> None:
    game = Game(fake)
    game.diplomacy_of = "LIT"
    out = await run_procs(fake).call("game_rivals_set", {"tags": ["TEU", "HUN", "DAN"]})
    assert not out.is_error, text(out)
    assert game.rivals == ["TEU", "HUN", "DAN"] and game.diplomacy_of == "POL"
    assert "Rywale przed: brak; teraz: TEU, HUN, DAN." in text(out)


async def test_overview_takes_rivals_from_the_game_not_from_the_diplomacy_tab(fake: SetupTongs) -> None:
    game = Game(fake)
    game.diplomacy_of = "LIT"
    fake.countries["POL"]["diplomacy"]["rivals"] = [{"first": "POL", "second": "TEU"}, {"first": "MOS", "second": "POL"}]
    out = await run_procs(fake).call("game_country_overview", {})
    assert "Rywale: TEU (Zakon Krzyżacki); wolne miejsca: 2 z 3." in text(out)
    assert "GOL" not in text(out)
    assert {"selector": "countryview/countryview_tabs/tab_diplomacy"} not in calls_named(fake, "tongs_ui_click")


async def test_rivals_set_refuses_another_countrys_diplomacy_without_the_alert(fake: SetupTongs) -> None:
    game = Game(fake)
    game.diplomacy_of = "LIT"
    game.alert_frames = [5]
    game.alerts()
    out = await run_procs(fake).call("game_rivals_set", {"tags": ["TEU"]})
    assert out.is_error and "Widok dyplomacji pokazuje inny kraj (LIT)" in text(out)
    assert game.rivals == [None, None, None]


async def test_rivals_set_without_free_slot(fake: SetupTongs) -> None:
    game = Game(fake)
    game.rivals = ["DAN", "HUN", "GOL"]
    out = await run_procs(fake).call("game_rivals_set", {"tags": ["HUN", "TEU"]})
    assert out.is_error
    assert "Już byli rywalami: HUN (Węgry)" in text(out) and "Zabrakło wolnych miejsc na: TEU" in text(out)



async def test_full_rival_slots_are_answered_from_the_game_without_windows(fake: SetupTongs) -> None:
    # measured live: 7 s of clicks to see full slots; and with Lithuania's diplomacy remembered and no
    # "Too few rivals" alert, the old path failed although tongs_country knew the rivals
    game = Game(fake)
    game.diplomacy_of = "LIT"
    game.alert_frames = [5]
    game.alerts()
    game.rivals = ["TEU", "HUN", "DAN"]
    fake.countries["POL"]["diplomacy"]["rivals"] = ["TEU", "HUN", "DAN"]
    procs = run_procs(fake)
    out = await procs.call("game_rival_candidates", {})
    assert not out.is_error, text(out)
    assert "Obecni rywale: TEU (Zakon Krzyżacki), HUN (Węgry), DAN (Dania); wolne miejsca: 0 z 3." in text(out)
    out = await procs.call("game_rivals_set", {"tags": ["TEU", "BOH"]})
    assert out.is_error
    assert "Już byli rywalami: TEU (Zakon Krzyżacki)" in text(out) and "Zabrakło wolnych miejsc na: BOH" in text(out)
    out = await procs.call("game_rivals_set", {"tags": ["hun", "DAN"]})
    assert not out.is_error and out.summary == "Sprawdziłem rywali: bez zmian"
    assert not calls_named(fake, "tongs_ui_click") and not fake.window("countryview")


async def test_rivals_already_set_need_no_window_even_with_free_slots(fake: SetupTongs) -> None:
    game = Game(fake)
    game.rivals = ["TEU", None, None]
    fake.countries["POL"]["diplomacy"]["rivals"] = ["TEU"]
    out = await run_procs(fake).call("game_rivals_set", {"tags": ["TEU"]})
    assert not out.is_error and "Ci rywale już są ustawieni." in text(out)
    assert not calls_named(fake, "tongs_ui_click")


# --------------------------------------------------------------------------- parliament

async def test_parliament_issues_and_debate(fake: SetupTongs) -> None:
    Game(fake)
    procs = run_procs(fake)
    out = await procs.call("game_parliament_issues", {})
    assert not out.is_error, text(out)
    assert "2. Fund Expansion of Universities — Gain 50 Administrative Power. Technology Cost: -5.0%" in text(out)
    assert "7. Quartering of Troops" in text(out) and not fake.window("parliament_window")
    out = await procs.call("game_parliament_debate", {"issue": "universities"})
    assert not out.is_error, text(out)
    assert out.summary == "Rozpocząłem debatę w parlamencie: Fund Expansion of Universities"
    assert ("Trwa debata — Debated Issue: Fund Expansion of Universities (szansa wygranej 0%, szansa zakończenia 0%). "
            "Efekt po wygranej: Gain 50 Administrative Power. Technology Cost: -5.0%") in text(out)
    out = await procs.call("game_parliament_debate", {"issue": "Treason Act"})
    assert out.is_error and "trwa już debata" in text(out)


async def test_parliament_debate_on_a_hidden_issue_uses_its_visible_rank(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_parliament_debate", {"issue": "Quartering of Troops"})
    assert not out.is_error, text(out)
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert "parliament_window/select_new_issue_window/list/new_issue_entry[5]/select_button" in clicks  # 7th row, 5th shown


async def test_parliament_debate_never_agrees_to_a_dialog_nobody_measured(fake: SetupTongs) -> None:
    game = Game(fake)
    game.debate = lambda name: game.confirm("Confirm Something", "Are you sure?", lambda: pytest.fail("never agree"))
    out = await run_procs(fake).call("game_parliament_debate", {"issue": "Treason Act"})
    assert out.is_error and "nieznane okno potwierdzenia" in text(out) and not fake.window("DefaultConfirm")


async def test_parliament_ambiguous_issue_and_no_parliament(fake: SetupTongs) -> None:
    game = Game(fake)
    out = await run_procs(fake).call("game_parliament_debate", {"issue": "Fund Expansion"})
    assert out.is_error and "Kilka pozycji pasuje" in text(out)
    game.alert_frames = [5]
    game.alerts()
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert out.is_error and "ten kraj nie ma parlamentu" in text(out)


# --------------------------------------------------------------------------- estates

async def test_estates_read(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_estates", {})
    assert not out.is_error, text(out)
    assert "- Burghers (mieszczanie): lojalność 49%, wpływ 14%, przywileje 0 / 6" in text(out)
    assert "sprzedaż tytułów (Sale of Titles; dostępna)" in text(out)


async def test_estate_privileges_scrolls_with_the_wheel(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_estate_privileges", {"estate": "mieszczanie"})
    assert not out.is_error, text(out)
    body = text(out)
    assert "1. Burghers Land Rights | lojalność 5%, wpływ 5%, ziemia korony -5%" in body
    assert "3. Burghers in the Admiralty" in body and "można nadać: nie" in body
    assert "efekty: brak" in body and "Has no effects" not in body
    assert "6. Commercial Advisory Board" in body and "nie sprawdziłem" not in body
    assert calls_named(fake, "tongs_scroll")
    assert not fake.window("estate_privileges_window") and not fake.window("countryview")


@pytest.mark.parametrize("asked", ["mieszczanie", "Burghers", "bourgeoisie", "Mieszczaństwo"])
async def test_an_estate_is_found_under_its_local_name(fake: SetupTongs, asked: str) -> None:
    Game(fake).estates[2]["name"] = "Bourgeoisie"   # what France calls its burghers
    out = await run_procs(fake).call("game_estate_privileges", {"estate": asked})
    assert not out.is_error and "Przywileje stanu Bourgeoisie (mieszczanie) (0 / 6)" in text(out), text(out)
    assert out.summary == "Sprawdziłem przywileje stanu: mieszczanie"


async def test_land_kept_by_the_estate_is_not_read_as_land_kept_by_the_crown(fake: SetupTongs) -> None:
    Game(fake).privilege_modifiers["Land of Commerce"] = \
        "Trade Efficiency: +5.0%\nDoes not lose Crown Land Share from developing provinces"
    body = text(await run_procs(fake).call("game_estate_privileges", {"estate": "mieszczanie"}))
    assert ("modyfikatory: Trade Efficiency: +5.0%; ten stan nie traci swojej ziemi, gdy rozbudowujesz prowincje "
            "(korona zwykle wtedy zyskuje ziemię, a nie traci)") in body, body
    assert "Does not lose Crown Land" not in body


async def test_privilege_grant_on_a_scrolled_row(fake: SetupTongs) -> None:
    game = Game(fake)
    out = await run_procs(fake).call("game_estate_privilege_grant", {"estate": "Burghers", "privilege": "commercial advisory board"})
    assert not out.is_error, text(out)
    assert game.granted == "Commercial Advisory Board"
    assert "Przywileje: 0 / 6 → 1 / 6" in text(out)
    assert out.summary == "Nadałem przywilej „Commercial Advisory Board” stanowi: mieszczanie"
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert "estate_privileges_window/privileges_listbox/estate_privilege_entry[3]/privilege_button" in clicks


async def test_privilege_grant_refuses_a_disabled_privilege(fake: SetupTongs) -> None:
    game = Game(fake)
    game.granted = ""
    out = await run_procs(fake).call("game_estate_privilege_grant", {"estate": "Burghers", "privilege": "Burghers in the Admiralty"})
    assert out.is_error and "Gra nie pozwala nadać przywileju „Burghers in the Admiralty”" in text(out)
    assert game.granted == "" and not fake.window("DefaultConfirm")


async def test_privilege_grant_takes_only_the_full_title(fake: SetupTongs) -> None:
    """A part of a title that fits one privilege today fits another one after the next event."""
    game = Game(fake)
    game.granted = ""
    out = await run_procs(fake).call("game_estate_privilege_grant", {"estate": "Burghers", "privilege": "Commercial Advisory"})
    assert out.is_error and "Nie ma przywileju „Commercial Advisory”" in text(out) and "Commercial Advisory Board" in text(out)
    assert game.granted == "" and not fake.window("estate_privileges_window")


async def test_crown_land_summon_diet_lists_the_event_without_choosing(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_crown_land", {"action": "summon_diet"})
    assert not out.is_error, text(out)
    assert out.summary == "Zwołałem sejmik stanów: wybierz teraz propozycję w oknie wydarzenia"
    assert "„The Agenda of the Diet” — opcje: 1. The Proposal of the Clergy | 2. The Proposal of the Szlachta" in text(out)
    assert "opcji NIE wybrałem" in text(out)
    assert not calls_named(fake, "tongs_event_choose")


async def test_crown_land_disabled_action(fake: SetupTongs) -> None:
    game = Game(fake)
    game.crown_enabled["seize_land"] = False
    out = await run_procs(fake).call("game_crown_land", {"action": "seize_land"})
    assert out.is_error and "Gra nie pozwala teraz na: zajęcie ziemi stanów" in text(out)
    assert not fake.window("countryview")


# --------------------------------------------------------------------------- budget

async def test_budget_set_clicks_the_track_and_repeats_a_missed_click(fake: SetupTongs) -> None:
    game = Game(fake)
    game.slider_misses = 1
    fake.on_point_click = game.slider_click
    out = await run_procs(fake).call("game_budget_set", {"slider": "root_out_corruption", "percent": 0})
    assert not out.is_error, text(out)
    assert game.sliders["Root Out Corruption"] == 0
    assert out.summary == "Ustawiłem suwak budżetu: zwalczanie korupcji 0%"
    assert [a["x"] for a in calls_named(fake, "tongs_click_point")] == [470, 470]
    out = await run_procs(fake).call("game_budget_set", {"slider": "root_out_corruption", "percent": 60})
    assert not out.is_error and abs(game.sliders["Root Out Corruption"] - 60) <= 5


async def test_budget_set_leaves_a_slider_already_there(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_budget_set", {"slider": "army_maintenance", "percent": 100})
    assert not out.is_error and "już stał na 100%" in text(out)
    assert not calls_named(fake, "tongs_click_point")


async def test_budget_set_gives_up_when_clicks_never_take(fake: SetupTongs) -> None:
    game = Game(fake)
    game.slider_misses = 99
    fake.on_point_click = game.slider_click
    out = await run_procs(fake).call("game_budget_set", {"slider": "colonial", "percent": 0})
    assert out.is_error and "stoi na 100%, a miał na 0%" in text(out)
    assert len(calls_named(fake, "tongs_click_point")) == 4


# --------------------------------------------------------------------------- generals

def unit_scene(fake: SetupTongs) -> None:
    fake.units = [{"id": 455, "kind": "army", "name": "Armia z Kraków", "location": 262, "leader": None}]

    def give() -> None:
        fake.units[0]["leader"] = 77
        fake.close("leader_selection_panel")

    def leader_panel() -> None:
        entries = [w("leader_entry", w("leader_name", text="Oskar Mycielski", kind="text"),
                     w("leader_entry_button", on_click=give), index=1, kind="window")]
        fake.open(w("leader_selection_panel", w("leaderlist", *entries, kind="listbox"),
                    w("back_button", on_click=lambda: fake.close("leader_selection_panel")), kind="window"))

    def select() -> None:
        fake.open(w("single_unitpanel", kind="window"))
        fake.open(w("multi_unitpanel", w("unitlist", w("unitpanel", w("actual", w("leader_button", on_click=leader_panel),
                                                                               kind="window"), kind="window"), kind="window"),
                    w("deselect_all", on_click=lambda: fake.close("single_unitpanel", "multi_unitpanel")), kind="window"))

    fake.open(w("outliner", w("outliner_unit_entry", w("entry_text", text="Armia z Kraków", kind="text"),
                              w("outliner_standard", on_click=select), index=1, kind="window"), kind="window"))


async def test_general_recruit_and_assign(fake: SetupTongs) -> None:
    game = Game(fake, mil="51")
    unit_scene(fake)
    out = await run_procs(fake).call("game_general_recruit", {"assign_to": "Kraków"})
    assert not out.is_error, text(out)
    assert game.leaders == ["Oskar Mycielski"] and fake.units[0]["leader"] == 77
    assert out.summary == "Zatrudniłem generała: Oskar Mycielski, dowodzi: Armia z Kraków"
    assert "Punkty MIL: 51 → 1; generałowie: Army: 0/2 → Army: 1/2." in text(out)
    assert not fake.window("multi_unitpanel") and not fake.window("countryview")
    assert "multi_unitpanel/deselect_all" in [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert not [a for a in calls_named(fake, "tongs_ui_click") if "disband" in a["selector"]]


async def test_general_recruit_refused_without_mil(fake: SetupTongs) -> None:
    game = Game(fake, mil="48")
    out = await run_procs(fake).call("game_general_recruit", {})
    assert out.is_error and "masz 48 punktów wojskowych, a generał kosztuje 50" in text(out)
    assert game.leaders == [] and not fake.window("countryview")


async def test_general_recruit_stops_at_the_limit_and_at_a_limit_it_cannot_read(fake: SetupTongs) -> None:
    """Over the limit every general costs a military point a month. The game does not ask about it."""
    game = Game(fake, mil="60")
    game.leaders = ["A", "B"]
    out = await run_procs(fake).call("game_general_recruit", {})
    assert out.is_error and "Limit generałów jest pełny (2 z 2)" in text(out)
    assert game.leaders == ["A", "B"] and game.mil == "60"
    game.leaders = []
    game.army_label = "Army"
    out = await run_procs(fake).call("game_general_recruit", {})
    assert out.is_error and "Nie widzę, ilu generałów możesz mieć" in text(out) and game.leaders == []


# --------------------------------------------------------------------------- registry error

async def test_registry_error_stops_at_once_with_one_message(fake: SetupTongs) -> None:
    Game(fake)
    fake.registry_broken = True
    out = await run_procs(fake).call("game_country_overview", {})
    assert out.is_error and text(out) == MSG_REGISTRY
    ui = [n for n, _ in fake.calls if n.startswith("tongs_ui_")]
    assert len(ui) <= 4  # the parallel first reads, nothing after them


async def test_registry_error_mid_procedure_burns_no_more_steps(fake: SetupTongs) -> None:
    Game(fake)
    fake.break_after = "topbar/player_shield"
    out = await run_procs(fake).call("game_estates", {})
    assert out.is_error and text(out) == MSG_REGISTRY
    names = [n for n, _ in fake.calls]
    after = names[names.index("tongs_ui_click") + 1:]
    assert len([n for n in after if n.startswith("tongs_ui_")]) == 1 and after[-1] == "tongs_release"


async def test_registry_error_in_an_old_procedure_too(fake: SetupTongs) -> None:
    Game(fake)
    fake.registry_broken = True
    out = await run_procs(fake).call("game_alerts", {})
    assert out.is_error and text(out) == MSG_REGISTRY
    assert len([n for n, _ in fake.calls if n.startswith("tongs_ui_")]) == 1


# --------------------------------------------------------------------------- review fixes

async def test_privilege_slot_of_a_scrolled_estate_list_is_clicked_by_visible_rank(fake: SetupTongs) -> None:
    game = Game(fake)
    game.estates.append({"name": "Cossacks", "loyalty": "40%", "influence": "10%", "privileges": 0})
    game.hidden_estates = {1}  # Clergy scrolled out: Burghers (all-row 3) is the 2nd visible row
    out = await run_procs(fake).call("game_estate_privilege_grant", {"estate": "Burghers", "privilege": "commercial advisory board"})
    assert not out.is_error, text(out)
    assert game.granted == "Commercial Advisory Board" and game.estates[2]["privileges"] == 1
    assert game.estates[3]["privileges"] == 0  # the all-row index [3] would have been the Cossacks' slot
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert any("estate_item[2]/privileges_list/estate_privilege_item[1]/privilege_frame_button" in c for c in clicks)
    assert not any("estate_item[3]/privileges_list" in c for c in clicks)


async def test_a_granted_privilege_slot_is_not_taken_for_a_free_one(fake: SetupTongs) -> None:
    game = Game(fake)
    game.estates[0]["privileges"] = 1  # Clergy: slot 1 holds a privilege, slot 2 is free
    out = await run_procs(fake).call("game_estate_privileges", {"estate": "clergy"})
    assert not out.is_error, text(out)
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert any("estate_item[1]/privileges_list/estate_privilege_item[2]/privilege_frame_button" in c for c in clicks)
    assert not any("estate_privilege_item[1]/privilege_frame_button" in c for c in clicks)


async def test_privileges_of_another_estate_are_never_granted(fake: SetupTongs) -> None:
    game = Game(fake)
    game.granted = ""
    right = game.open_privileges
    game.open_privileges = lambda i: right(1)  # a slot click that opened the Clergy's privileges
    game.privileges = [("Commercial Advisory Board", "0%", True), ("Clerical Advisory Council", "0%", True)]
    out = await run_procs(fake).call("game_estate_privilege_grant", {"estate": "Burghers", "privilege": "Commercial Advisory Board"})
    assert out.is_error and "Otworzyły się przywileje innego stanu (Clergy)" in text(out)
    assert game.granted == "" and not fake.window("DefaultConfirm") and not fake.window("estate_privileges_window")


async def test_crown_land_hidden_row_and_a_dialog_for_another_action(fake: SetupTongs) -> None:
    game = Game(fake)
    game.hidden_crown = {"sell_titles"}
    out = await run_procs(fake).call("game_crown_land", {"action": "seize_land"})
    assert not out.is_error, text(out)
    assert game.crown == 35
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert any(c.endswith("crown_land_interaction_item[2]/interaction_button") for c in clicks)

    fake.calls.clear()
    game.hidden_crown = set()
    right = game.crown_action
    game.crown_action = lambda key: right("sell_titles")  # the click hit another action's button
    out = await run_procs(fake).call("game_crown_land", {"action": "seize_land"})
    assert out.is_error and "Gra pyta o inną akcję (sprzedaż tytułów)" in text(out)
    assert game.crown == 35 and not fake.window("DefaultConfirm")
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert "DefaultConfirm/DeclineButton" in clicks and "DefaultConfirm/AgreeButton" not in clicks


async def test_assign_needs_a_new_commander_not_the_old_one(fake: SetupTongs) -> None:
    Game(fake, mil="51")
    unit_scene(fake)
    fake.units[0]["leader"] = 77  # the army already had this commander: the pick changes nothing
    out = await run_procs(fake).call("game_general_recruit", {"assign_to": "Kraków"})
    assert out.is_error and "nie podaje jej nowego dowódcy" in text(out)
    assert "Dowodzi teraz" not in text(out)


async def test_cleanup_cut_short_does_not_claim_everything_closed(fake: SetupTongs) -> None:
    from eu4_supporter.game.procedures import CLEANUP_RESERVE, CLEANUP_UNKNOWN, _Run

    Game(fake)
    procs = run_procs(fake)
    run = _Run(fake, procs.sleep, cap=0)
    run.steps = CLEANUP_RESERVE  # the procedure used its steps and the whole reserve
    assert await procs._close_views(run, ("countryview",)) == [CLEANUP_UNKNOWN]


# --------------------------------------------------------------------------- keys, keep_open, fast closes

def with_keys(game: Game, paused: bool = True) -> None:
    """Measured 1.37: F1 toggles the country view; 1/3/4/k show court/diplomacy/economy/estates (the
    military tab has no key); Return agrees in DefaultConfirm."""
    fake = game.fake

    def tab(t: str) -> Callable[[], None]:
        return lambda: game.show(t) if fake.window("countryview") else None

    fake.keys.update({"f1": game.shield, "1": tab("court"), "3": tab("diplomacy"), "4": tab("economy"),
                      "k": tab("estates"), "6": tab("technology")})
    fake.paused = paused


def keys_pressed(fake: SetupTongs) -> list[str]:
    return [a["name"] for a in calls_named(fake, "tongs_key")]


async def test_setup_sequence_with_keep_open_reuses_one_country_view(fake: SetupTongs) -> None:
    game = Game(fake)
    with_keys(game)
    procs = run_procs(fake)
    out = await procs.call("game_country_overview", {"keep_open": True})
    body = text(out)
    assert not out.is_error, body
    assert "Clergy (duchowieństwo)" in body and "Army Maintenance 100%" in body and "Army: 0/2" in body
    assert "zostawiłem otwarty" in body and fake.window("countryview")
    # the only widget click: the military tab (no key); F1 opened, k and 4 switched
    assert [a["selector"] for a in calls_named(fake, "tongs_ui_click")] == ["countryview/countryview_tabs/tab_military"]
    assert keys_pressed(fake) == ["f1", "k", "4", "6"]

    fake.calls.clear()
    out = await procs.call("game_estates", {"keep_open": True})
    assert not out.is_error and "Burghers (mieszczanie)" in text(out), text(out)
    assert keys_pressed(fake) == ["k"] and not calls_named(fake, "tongs_ui_click")
    assert not calls_named(fake, "tongs_move")  # the kept view is trusted, not probed

    fake.calls.clear()
    out = await procs.call("game_budget_set", {"slider": "army_maintenance", "percent": 100, "keep_open": True})
    assert not out.is_error and "już stał na 100%" in text(out), text(out)
    assert keys_pressed(fake) == ["4"]

    fake.calls.clear()
    out = await procs.call("game_close_windows", {})
    assert not out.is_error, text(out)
    assert keys_pressed(fake) == ["f1"] and not calls_named(fake, "tongs_ui_click")
    assert not fake.window("countryview") and not fake.window("countryeconomyview")


async def test_without_keep_open_a_step_closes_with_f1(fake: SetupTongs) -> None:
    game = Game(fake)
    with_keys(game)
    out = await run_procs(fake).call("game_estates", {})
    assert not out.is_error, text(out)
    assert keys_pressed(fake) == ["f1", "k", "f1"]
    assert not fake.window("countryview") and "Widok stanów zamknąłem" in text(out)


async def test_a_tab_key_that_does_not_take_falls_back_to_the_tab_button(fake: SetupTongs) -> None:
    game = Game(fake)
    with_keys(game)
    fake.keys["k"] = lambda: None  # e.g. another key binding
    out = await run_procs(fake).call("game_estates", {})
    assert not out.is_error, text(out)
    assert "countryview/countryview_tabs/tab_estates" in [a["selector"] for a in calls_named(fake, "tongs_ui_click")]


async def test_parliament_names_the_seats_and_leaves_the_players_window(fake: SetupTongs) -> None:
    game = Game(fake)
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert "Miejsca w parlamencie mają już: Kraków, Poznań." in text(out) and not fake.window("parliament_window")
    game.debate("Treason Act")   # gracz ma okno otwarte, a debata trwa: przypomnienia już nie ma, więc sami byśmy tu nie wrócili
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert "1. Kraków: Administrative Support; 2. Poznań: Placate Nobility (nieaktywny)." in text(out)
    assert fake.window("parliament_window") and "gracz miał otwarte i dalej je ma" in text(out)


async def test_a_seat_below_the_visible_part_of_the_list_is_not_called_opposed(fake: SetupTongs) -> None:
    game = Game(fake)
    game.debate("Treason Act")
    row = fake.hidden_too("parliament_window/seats_listbox/seat_entry[2]")
    row["visible"] = False                       # nigdy nie pokazany, więc jego „enabled” jest z szablonu
    row["children"][1]["enabled"] = True
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert "1. Kraków: Administrative Support; 2. Poznań: Placate Nobility (poza widoczną częścią listy" in text(out)


@pytest.mark.parametrize("read", range(3))
async def test_players_parliament_window_survives_a_read_that_fails_midway(fake: SetupTongs, monkeypatch, read: int) -> None:
    game = Game(fake)
    game.debate("Treason Act")

    async def broken(*_args, **_kwargs):
        raise country_setup._Fail("Nie mogę odczytać interfejsu gry.", "timeout")
    monkeypatch.setattr(country_setup.CountrySetup, ("_open_parliament", "_read_parliament", "_read_seats")[read], broken)
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert out.is_error and fake.window("parliament_window")   # w czasie debaty gra nie daje go otworzyć drugi raz


async def test_parliament_closes_its_window_by_point_when_paused(fake: SetupTongs) -> None:
    game = Game(fake)
    with_keys(game)
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert not out.is_error, text(out)
    assert not fake.window("parliament_window") and "Okno parlamentu zamknąłem" in text(out)
    # Start Debate, the list's Back and the close button by point; no widget click at all
    assert not calls_named(fake, "tongs_ui_click")
    assert len(calls_named(fake, "tongs_click_point")) == 4  # the alert, Start Debate, Back, Close

    fake.calls.clear()
    game.open_parliament()  # already up: no alert click
    back, close = (fake.hidden_too(f"parliament_window/{p}")["click_point"]
                   for p in ("select_new_issue_window/back", "close_button"))
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert not out.is_error and not fake.window("parliament_window"), text(out)
    points = [(a["x"], a["y"]) for a in calls_named(fake, "tongs_click_point")]
    # Start Debate, Back (the list lies over Close, measured), Close
    assert points[1:] == [(back["x"], back["y"]), (close["x"], close["y"])], points


async def test_parliament_without_pause_closes_with_its_close_button(fake: SetupTongs) -> None:
    game = Game(fake)
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert not out.is_error, text(out)
    clicks = [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert clicks[-2:] == ["parliament_window/select_new_issue_window/back", "parliament_window/close_button"]
    assert not fake.window("parliament_window") and "Okno parlamentu zamknąłem" in text(out)


async def test_parliament_during_a_debate_closes_without_back(fake: SetupTongs) -> None:
    game = Game(fake)
    game.current_issue = "Fund Expansion of Universities"
    with_keys(game)
    out = await run_procs(fake).call("game_parliament_issues", {})
    assert not out.is_error and "Trwa debata" in text(out), text(out)
    assert len(calls_named(fake, "tongs_click_point")) == 2  # the alert, Close: no list, no Back
    assert not fake.window("parliament_window")


async def test_parliament_debate_failing_with_the_list_up_leaves_through_back(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_parliament_debate", {"issue": "Fund Expansion"})  # two issues match
    assert out.is_error and "Kilka pozycji pasuje" in text(out)
    assert "parliament_window/select_new_issue_window/back" in [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert not fake.window("parliament_window")


# --------------------------------------------------------------------------- game_open_view

def with_every_tab(game: Game) -> None:
    """The other tabs too (tab names and windows from countryview.gui 1.37.5), each an empty view."""
    fake, plain = game.fake, game.open_country
    others = {t: v for t, v in VIEWS.items() if t not in VIEW_NAMES}

    def show(tab: str) -> None:
        fake.close(*VIEWS.values())
        fake.open(w(VIEWS[tab], w("close_button", on_click=close), kind="window"))

    def close() -> None:
        fake.close("countryview", *VIEWS.values())

    def open_country() -> None:
        plain()
        fake.hidden_too("countryview/countryview_tabs")["children"] += [
            w(f"tab_{TAB_BUTTONS.get(t, t)}", on_click=lambda t=t: show(t)) for t in others]

    game.open_country, game.close_country = open_country, close


@pytest.mark.parametrize("view", sorted(VIEWS))
async def test_open_view_opens_every_tab_and_leaves_it_open(fake: SetupTongs, view: str) -> None:
    game = Game(fake)
    with_every_tab(game)
    out = await run_procs(fake).call("game_open_view", {"view": view})
    assert not out.is_error, text(out)
    assert VIEWS[view] in text(out) and fake.window(VIEWS[view]) and fake.window("countryview")
    clicked = {a["selector"] for a in calls_named(fake, "tongs_ui_click")}
    # only the coat of arms and the tab itself: nothing inside a view is ever clicked
    assert clicked <= {"topbar/player_shield", f"countryview/countryview_tabs/tab_{TAB_BUTTONS.get(view, view)}"}
    assert not calls_named(fake, "tongs_click_point")


async def test_open_view_uses_the_tab_key_and_close_windows_closes_it(fake: SetupTongs) -> None:
    game = Game(fake)
    with_keys(game)
    procs = run_procs(fake)
    out = await procs.call("game_open_view", {"view": "economy"})
    assert not out.is_error, text(out)
    assert keys_pressed(fake) == ["f1", "4"] and not calls_named(fake, "tongs_ui_click")
    out = await procs.call("game_close_windows", {})
    assert not out.is_error and not fake.window("countryview") and not fake.window("countryeconomyview")


async def test_open_view_refuses_an_unknown_tab(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).call("game_open_view", {"view": "countryview"})
    assert out.is_error and not calls_named(fake, "tongs_key") and not calls_named(fake, "tongs_ui_click")


# --------------------------------------------------------------------------- crown land thresholds

@pytest.mark.parametrize("share, shown", [
    ("30%", ""), ("49.9%", ""), (None, ""), ("?", ""), ("29.9%", " (teraz: podatki -10%)"), ("20%", " (teraz: podatki -10%)"),
    ("52%", " (teraz: szybszy postęp reform i wyższy maksymalny absolutyzm)"),
    ("19%", " (teraz: podatki -15%, autonomia prowincji +0.1 miesięcznie)"),
    ("0%", " (teraz: podatki -20%, autonomia prowincji +0.4 miesięcznie)"),
])
def test_crown_land_share_says_what_it_costs(share: str | None, shown: str) -> None:
    from eu4_supporter.game.country_setup import CountrySetup
    assert CountrySetup._crown_effect(share) == shown


async def test_privileges_show_the_crown_land_thresholds(fake: SetupTongs) -> None:
    """A strong player: "never below 20%". The list showed "crown land -10%" and not what follows from it, so the
    model advised three such privileges at once."""
    Game(fake)
    for name, args in (("game_estate_privileges", {"estate": "Clergy"}), ("game_estates", {})):
        body = text(await run_procs(fake).call(name, args))
        assert "30%" in body, body
        assert "poniżej 20%: podatki -15%, autonomia prowincji +0.1 miesięcznie" in body


def test_crown_land_thresholds_match_the_game_files() -> None:
    from eu4_supporter.game import country_setup as cs
    game = Path(os.environ.get("SUPPORTER_EU4_DIR", "brak"))
    if not game.is_dir():
        pytest.skip("no game")
    raw = (game / "common" / "estate_crown_land" / "00_bonuses.txt").read_text(encoding="cp1252")
    found = []
    for block in re.split(r"\bbonus\s*=", raw)[1:]:
        value = lambda key: float(m.group(1)) if (m := re.search(rf"\b{key}\s*=\s*(-?[\d.]+)", block)) else 0.0  # noqa: E731
        if value("global_tax_modifier"):
            found.append((value("range_to"), round(value("global_tax_modifier") * 100), value("global_autonomy")))
    assert found == [tuple(band) for band in cs.CROWN_PENALTIES]
    assert cs.CROWN_FREE == 50 and re.search(r"range_from = 50\.0", raw)


# ------------------------------------------------------------------ the state sent with every question

@pytest.mark.parametrize("tab", ["estates", "economy", "diplomacy", "court"])
@pytest.mark.parametrize("keys", [True, False])
async def test_the_state_leaves_the_country_view_as_the_player_had_it(fake: SetupTongs, tab: str, keys: bool) -> None:
    game = Game(fake)
    if keys:
        with_keys(game)
    game.tab = tab
    game.open_country()
    out = await run_procs(fake).state(True)
    assert fake.window("countryview") and fake.window(VIEWS[tab]) and game.tab == tab
    assert f"Gracz miał otwarty widok kraju na zakładce {TABS_PL[tab]} i dalej go ma" in text(out)
    assert "game_close_windows" not in text(out) and out.values["ziemie korony"]


async def test_a_list_of_privileges_closed_by_the_read_is_admitted(fake: SetupTongs) -> None:
    game = Game(fake)
    procs = run_procs(fake)
    await procs.call("game_estate_privileges", {"estate": "mieszczanie", "keep_open": True})
    game.open_privileges(3)
    procs.kept = None
    out = await procs.state(True)
    assert fake.window("countryestatesview") and "Lista przywilejów, którą miał otwartą, zamknęła się" in text(out)


async def test_a_report_asked_for_by_the_model_leaves_the_players_window_too(fake: SetupTongs) -> None:
    game = Game(fake)
    game.tab = "economy"
    game.open_country()
    procs = run_procs(fake)
    await procs.state(True)
    out = await procs.call("game_country_overview", {})
    assert fake.window(VIEWS["economy"]) and "Gracz miał otwarty widok kraju na zakładce Gospodarka" in text(out)


async def test_a_report_still_closes_the_window_left_open_by_supporter(fake: SetupTongs) -> None:
    Game(fake)
    procs = run_procs(fake)
    await procs.call("game_estates", {"keep_open": True})
    out = await procs.call("game_country_overview", {})
    assert not fake.window("countryview") and "Gracz miał otwarty" not in text(out)


async def test_the_state_closes_the_view_it_opened_itself(fake: SetupTongs) -> None:
    Game(fake)
    out = await run_procs(fake).state(True)
    assert not fake.window("countryview") and "Gracz miał otwarty" not in text(out)


async def test_every_read_and_change_of_the_estates_gives_the_crown_land(fake: SetupTongs) -> None:
    game = Game(fake)
    procs = run_procs(fake)
    game.crown = 19
    for name, args in (("game_estates", {}), ("game_estate_privileges", {"estate": "mieszczanie"})):
        values = (await procs.call(name, args)).values
        assert values["ziemie korony"] == "19%" and set(values) == {"ziemie korony", "stany"}, name
    game.crown = 30
    out = await procs.perform("game_crown_land", {"action": "seize_land"}, {})
    assert out.changed == "yes" and out.values["ziemie korony"] == f"{game.crown}%" != "30%"
