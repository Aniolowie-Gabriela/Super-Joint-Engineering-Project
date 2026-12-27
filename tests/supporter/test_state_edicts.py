"""Edykty stanów (eu4_supporter.game.state_edicts) na atrapie okna budowy.

Atrapa powstała z plików .gui i lokalizacji gry, NIE z pomiaru na żywo: sprawdza logikę, nie selektory
(lista do zmierzenia: docs/ui-map-1.37.md, „Edykty stanów”).
"""

from __future__ import annotations

import os
import asyncio
import re
from pathlib import Path
from typing import Any

import pytest

from eu4_supporter.contracts import PlannedCall
from eu4_supporter.game import procedures as procedures_mod
from eu4_supporter.game.procedures import GameProcedures, fold
from eu4_supporter.game.setup_specs import EDICTS
from eu4_supporter.game.state_edicts import StateRow, no_edict, state_name
from tests.supporter.test_procedures import no_sleep, text, w
from tests.supporter.test_procedures_setup import (
    Game,
    ScrollRows,
    SetupTongs,
    calls_named,
    keys_pressed,
    run_procs,
    with_keys,
)

OURS = {"macro_build_interface", "edicts_window", "DefaultConfirm"}


class EdictGame(Game):
    """Game + the macro builder's State Edicts page. ``host``: where the game hangs the list of edicts."""

    def __init__(self, fake: SetupTongs, *, host: str = "macro") -> None:
        super().__init__(fake)
        self.states = {"Wielkopolska": ["", ""], "Malopolska": ["", ""],
                       "Red Ruthenia": ["Enforce Religious Unity", "2m"], "Mazovia": ["Protect Trade", "3y"]}
        self.available = {n: True for n in ("Enforce Religious Unity", "Protect Trade", "Increased Enlistment",
                                            "Encourage Development", "Defensive Edict", "Advancement Effort",
                                            "Centralization Effort")} | {"Feudal De Jure Law": False}
        self.host = host
        self.main_tab, self.sub_tab, self.shown = "land_units", "states", False
        self.parked = False              # the tree lists the closed builder too, at x = -400
        self.no_page = False             # the states page never shows (a selector that is wrong in the real game)
        self.listed: str | None = None   # the state whose edict list is open
        self.wrong_state = ""            # the list opens for another state (a click that hit the wrong row)
        self.dialog_state = ""           # the dialog names another state
        self.list_title: str | None = None
        self.dialog: tuple[str, str] | None = None  # another title and text in the dialog
        self.no_list = False             # pick_edict opens nothing
        self.takes = True
        self.also_changes = ""           # another state whose edict changes with ours
        self.b_dead = False
        self.top = 0                     # first px row of the smooth list
        fake.keys["b"] = self.toggle
        fake.paused = True
        fake.window("topbar")["children"].append(w("open_build_interface_button", on_click=self.toggle_click))
        fake.on_scroll = self.wheel

    def open_page(self) -> None:
        """The player has the builder open on the edicts."""
        self.main_tab, self.sub_tab, self.shown = "states", "edict", True
        self.draw()

    def toggle_click(self) -> None:
        self.shown = not self.shown
        self.draw()

    def toggle(self) -> None:
        if not self.b_dead:
            self.toggle_click()

    def wheel(self, steps: int, x: int, y: int) -> None:
        self.top = max(0, self.top - steps)
        self.draw()

    def draw(self) -> None:
        self.fake.close("macro_build_interface", "edicts_window")
        if not self.shown:
            self.listed = None
            if not self.parked:
                return
        on = self.main_tab == "states" and not self.no_page
        tabs = [w("tab_entry", w("button", sprite=f"GFX_macro_states_tab_{s}", on_click=lambda s=s: self.sub(s)),
                  index=i, kind="window") for i, s in enumerate(("states", "edict", "trade_companies"), 1)]
        rows = []
        for i, (state, (edict, since)) in enumerate(self.states.items(), 1):
            rows.append(w("states_tab_edicts_entry", w("state_name", text=f"State of §Y{state}§!", kind="text"),
                          w("current_edict", text=edict or "No Edict!", kind="text"), w("time", text=since, kind="text"),
                          w("pick_edict", on_click=lambda s=state: self.pick(s)), index=i, kind="window",
                          rect={"x": 25, "y": 420 + 54 * (i - 1 - self.top), "w": 480, "h": 54}))
        kids = [w("states_button", kind="checkbox", checked=on, on_click=self.to_states),
                w("close_button", on_click=self.toggle_click),
                w("states_header", w("tabs_gridbox", *tabs, kind="listbox"), kind="window", visible=on),
                w("states_tab_edicts", w("listbox", *rows, kind="listbox", rect={"x": 22, "y": 420, "w": 590, "h": 216}),
                  kind="window", visible=on and self.sub_tab == "edict")]
        window = self.edict_list() if self.listed else None
        if window and self.host == "macro":
            kids.append(window)
        self.fake.open(w("macro_build_interface", *kids, kind="window",
                         rect={"x": 0 if self.shown else -400, "y": 225, "w": 388, "h": 852}))
        if window and self.host == "top":
            self.fake.open(window)

    def to_states(self) -> None:
        self.main_tab = "states"
        self.draw()

    def sub(self, name: str) -> None:
        self.sub_tab = name
        self.draw()

    def pick(self, state: str) -> None:
        if self.no_list:
            return
        self.listed = self.wrong_state or state
        self.draw()

    def edict_list(self) -> dict[str, Any]:
        now, since = self.states[self.listed]
        locked = since.endswith("m")
        entries = [("No Edict!", "", bool(now))]
        entries += [(n, "Some Modifier: +1", ok) for n, ok in self.available.items()]
        rows = [w("state_edict_entry", w("edict_icon", kind="icon"),
                  w("select_edicts_button", text=n, enabled=ok and not locked, on_click=lambda n=n: self.ask(n),
                    tooltip=(f"{now} cannot be changed or removed until 11 November 1445." if locked
                             else "Requires 'Feudal De Jure Law' from Age of Discovery." if not ok else
                             f"Enact {n} until at least 1 January 1446 for an increase in state maintenance of 0.42.")),
                  w("edicts_eff", text=e, kind="text"), index=i, kind="window")
                for i, (n, e, ok) in enumerate(entries, 1)]

        def close() -> None:
            self.listed = None
            self.draw()

        title = self.list_title if self.list_title is not None else f"Select Edict for State of {self.listed}:"
        return w("edicts_window", w("edicts_list_title", text=title, kind="text"),
                 w("edicts_listbox", *rows, ScrollRows(rows, 5).slider(), kind="listbox"),
                 w("close_edicts_button", on_click=close), kind="window")

    def ask(self, name: str) -> None:
        state = self.listed

        def ok() -> None:
            for changed in (state, self.also_changes) if self.takes else ():
                if changed:
                    self.states[changed] = ["", ""] if name == "No Edict!" else [name, "0d"]
            self.listed = None
            self.draw()

        asked = ("Confirm State Edict", "Removing the current edict, are you sure?" if name == "No Edict!" else
                 f"Enacting §Y{name}§! in State of {self.dialog_state or state} will grant Some Modifier: +1 for at least "
                 "12 months, for an increase in state maintenance by 0.42.\nAre you sure?")
        self.confirm(*(self.dialog or asked), ok)


@pytest.fixture
def fake() -> SetupTongs:
    return SetupTongs()


async def do(fake: SetupTongs, name: str, args: dict[str, Any]) -> Any:
    return await run_procs(fake).call(name, args)


def agreed(fake: SetupTongs) -> bool:
    return any("AgreeButton" in a["selector"] for a in calls_named(fake, "tongs_ui_click"))


# --------------------------------------------------------------------------- game_edicts

@pytest.mark.parametrize("host", ["macro", "top"])
async def test_reads_every_state_and_the_edicts_on_offer(fake: SetupTongs, host: str) -> None:
    EdictGame(fake, host=host)
    out = await do(fake, "game_edicts", {})
    body = text(out)
    assert not out.is_error, body
    assert "- Wielkopolska: brak edyktu" in body
    assert "- Red Ruthenia: Enforce Religious Unity (+1% siły misjonarzy), od 2m, jeszcze zablokowany" in body
    assert "- Mazovia: Protect Trade" in body and "można zmienić" in body
    # the model needs the id to propose it
    assert "- Encourage Development (-10% kosztu rozwoju prowincji) [edict_encourage_development] | Some Modifier: +1" in body
    assert "Feudal De Jure Law (-5 niepokojów) [edict_feudal_de_jure_law] | Some Modifier: +1 [niedostępny]" in body
    assert "No Edict" not in body and "utrzymanie tego stanu o 200%" in body
    assert not OURS & set(fake.names()) and not agreed(fake) and out.changed == "no"


async def test_reads_one_state_with_the_games_own_cost(fake: SetupTongs) -> None:
    EdictGame(fake)
    body = text(await do(fake, "game_edicts", {"state": "małopolska"}))
    assert "Dokładny koszt w stanie Malopolska" in body and "0.42" in body and not OURS & set(fake.names())
    body = text(await do(fake, "game_edicts", {"state": "Bohemia"}))
    assert "Twoje stany: Wielkopolska" in body and "Malopolska: brak edyktu" in body


async def test_a_wrong_selector_ends_quickly_puts_the_screen_back_and_asks_the_player(fake: SetupTongs) -> None:
    """Nothing here was measured live, so this is the likely failure: no chain of retries, nothing left open."""
    EdictGame(fake).no_page = True
    out = await do(fake, "game_edicts", {})
    assert out.is_error and "Poproś gracza, żeby sam otworzył" in text(out) and "Nie powtarzaj" in text(out)
    assert not OURS & set(fake.names())
    assert len([n for n, _ in fake.calls if n.startswith("tongs_ui_")]) <= 18
    assert keys_pressed(fake) == ["b", "b"]


async def test_each_stage_gives_up_after_a_few_seconds(fake: SetupTongs, monkeypatch: pytest.MonkeyPatch) -> None:
    game = EdictGame(fake)
    clock = [0.0]
    monkeypatch.setattr(procedures_mod.time, "monotonic", lambda: clock[0])

    async def slow(name: str, args: dict[str, Any]) -> dict[str, Any]:
        clock[0] += 5.0 if args.get("selector") == "macro_build_interface/states_button" else 0.1
        return await SetupTongs.__call__(fake, name, args)

    out = await GameProcedures(slow, sleep=no_sleep).call("game_edicts", {})
    assert out.is_error and "Nie doczekałem się" in text(out)
    assert not game.shown  # the cleanup is not cut off
    assert "macro_build_interface/states_header/tabs_gridbox" not in [a.get("selector") for _, a in fake.calls]


async def test_the_whole_read_has_an_end(fake: SetupTongs, monkeypatch: pytest.MonkeyPatch) -> None:
    game = EdictGame(fake)
    clock = [0.0]
    monkeypatch.setattr(procedures_mod.time, "monotonic", lambda: clock[0])

    async def slow(name: str, args: dict[str, Any]) -> dict[str, Any]:
        clock[0] += 1.9 if name in ("tongs_ui_tree", "tongs_ui_find") else 0.3  # no stage alone is over its 4 s
        return await fake(name, args)

    await GameProcedures(slow, sleep=no_sleep).call("game_edicts", {"state": "Mazovia"})
    assert clock[0] < 22 and not game.shown and not OURS & set(fake.names())


async def test_an_edict_list_that_does_not_open_is_not_asked_for_in_a_circle(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.no_list = True
    procs = run_procs(fake)
    wanted = {"state": "Wielkopolska", "edict": "edict_defensive_edict"}
    out = await procs.call("game_edicts", {})
    assert "- Wielkopolska: brak edyktu" in text(out) and "Nie powtarzaj tego odczytu. Powiedz graczowi" in text(out)
    assert len([a for a in calls_named(fake, "tongs_ui_find") if a["selector"] == "//edicts_window"]) == 3  # 2 tries, 1 after
    refused = procs.plan("game_edict_set", wanted)
    assert "żeby ustawił edykt sam" in text(refused) and "game_edicts" not in text(refused)
    game.no_list = False
    await procs.call("game_edicts", {"state": "Bohemia"})  # a wrong name is not a window that does not work
    assert "game_edicts (state: Wielkopolska)" in text(procs.plan("game_edict_set", wanted))
    await procs.call("game_edicts", {})
    assert isinstance(procs.plan("game_edict_set", wanted), PlannedCall)


async def test_the_player_is_asked_to_open_the_edicts_only_once(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    procs = run_procs(fake)
    fake.open(w("provinceview", w("close_button"), kind="window"))
    assert "Poproś gracza" in text(await procs.call("game_edicts", {}))  # only in the way: does not count
    fake.close("provinceview")
    game.no_page = True
    assert "Poproś gracza" in text(await procs.call("game_edicts", {}))
    game.open_page()  # he did, and the page is still not where we look for it
    said = text(await procs.call("game_edicts", {}))
    assert "Poproś gracza" not in said and "nie czytaj edyktów więcej" in said and "żeby ustawił edykt sam" in said
    assert "żeby ustawił edykt sam" in text(procs.plan("game_edict_set", {"state": "Mazovia", "edict": "none"}))
    procs.new_run("another")
    assert "Wywołaj najpierw game_edicts" in text(procs.plan("game_edict_set", {"state": "Mazovia", "edict": "none"}))


@pytest.mark.parametrize("window", ["provinceview", "single_unitpanel", "multi_unitpanel", "estate_privileges_window"])
async def test_a_read_does_not_close_what_the_player_is_looking_at(fake: SetupTongs, window: str) -> None:
    EdictGame(fake)
    fake.open(w(window, w("close_button"), kind="window"))
    out = await do(fake, "game_edicts", {})
    assert out.is_error and "zamknąłbym" in text(out) and window in fake.names()
    assert not keys_pressed(fake) and not calls_named(fake, "tongs_ui_click")


async def test_the_players_own_builder_is_read_in_place(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.shown = True
    game.draw()
    out = await do(fake, "game_edicts", {})  # open, but on the armies: switching it would be his screen changed
    assert out.is_error and "na innej karcie" in text(out) and game.main_tab == "land_units" and game.shown

    game.open_page()
    fake.calls.clear()
    out = await do(fake, "game_edicts", {})
    assert not out.is_error and "Encourage Development" in text(out) and game.shown and game.listed is None
    assert not keys_pressed(fake) and not calls_named(fake, "tongs_scroll")

    game.pick("Mazovia")  # his own list of edicts stays open too
    fake.calls.clear()
    out = await do(fake, "game_edicts", {"state": "Mazovia"})
    assert "Defensive Edict" in text(out) and game.listed == "Mazovia" and not calls_named(fake, "tongs_ui_click")


async def test_the_players_own_list_is_not_scrolled(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.states |= {f"Nowy {n}": ["", ""] for n in range(8)}
    game.open_page()
    out = await do(fake, "game_edicts", {"state": "Nowy 7"})
    assert not out.is_error and "- Nowy 7: brak edyktu" in text(out) and "poza widoczną częścią listy" in text(out)
    assert game.top == 0 and not calls_named(fake, "tongs_scroll") and game.shown


async def test_the_country_view_is_shown_again_only_when_it_was_the_players(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    with_keys(game)
    game.tab = "economy"
    game.open_country()
    out = await do(fake, "game_edicts", {})
    assert not out.is_error, text(out)
    assert fake.window("countryeconomyview") and not game.shown

    procs = run_procs(fake)
    await procs.call("game_estates", {"keep_open": True})  # left open by our own step: closed for good
    out = await procs.call("game_edicts", {})
    assert not out.is_error and not fake.window("countryview"), text(out)


async def test_a_closed_builder_that_stays_in_the_tree_is_not_taken_for_open(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.parked = True
    game.draw()
    out = await do(fake, "game_edicts", {})
    assert not out.is_error and not game.shown and keys_pressed(fake) == ["b", "b"], text(out)
    out = await do(fake, "game_close_windows", {})
    assert "Nie było otwartych okien" in text(out)


async def test_dead_key_falls_back_to_the_button(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.b_dead = True
    out = await do(fake, "game_edicts", {})
    assert not out.is_error, text(out)
    assert "topbar/open_build_interface_button" in [a["selector"] for a in calls_named(fake, "tongs_ui_click")]
    assert not game.shown


async def test_the_map_mode_is_put_back(fake: SetupTongs) -> None:
    EdictGame(fake)
    mode = {"now": 1}

    async def raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "tongs_state":
            return {"ok": True, "paused": True, "map_mode": mode["now"]}
        if name == "tongs_map_mode":
            mode["now"] = int(args["mode"])
            return {"ok": True}
        if name == "tongs_key" and args["name"] == "b":
            mode["now"] = 77  # the macro builder may switch the map mode (not measured)
        return await fake(name, args)

    out = await GameProcedures(raw, sleep=no_sleep).call("game_edicts", {})
    assert not out.is_error and mode["now"] == 1, text(out)


async def test_stop_in_the_middle_of_a_read_puts_the_screen_back(fake: SetupTongs) -> None:
    game = EdictGame(fake)

    async def raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if args.get("selector", "").endswith("edicts_listbox"):
            raise asyncio.CancelledError
        return await fake(name, args)

    with pytest.raises(asyncio.CancelledError):
        await GameProcedures(raw, sleep=no_sleep).call("game_edicts", {})
    assert not game.shown and calls_named(fake, "tongs_cancel") == [{}]


async def test_registry_error_stops(fake: SetupTongs) -> None:
    EdictGame(fake)
    fake.break_after = "macro_build_interface/states_button"
    out = await do(fake, "game_edict_set", {"state": "Mazovia", "edict": "none"})
    assert out.is_error and text(out).startswith("Gra przestała udostępniać"), text(out)


async def test_close_windows_knows_the_builder_and_the_edict_list(fake: SetupTongs) -> None:
    game = EdictGame(fake, host="top")
    game.open_page()
    game.pick("Mazovia")
    out = await do(fake, "game_close_windows", {})
    assert not out.is_error and "Nadal otwarte" not in text(out), text(out)
    assert not OURS & set(fake.names())
    # the same list opened from the province view stands alone
    fake.open(w("edicts_window", w("close_edicts_button", on_click=lambda: fake.close("edicts_window")), kind="window"))
    out = await do(fake, "game_close_windows", {})
    assert not out.is_error and "edicts_window" not in fake.names(), text(out)


# --------------------------------------------------------------------------- game_edict_set

@pytest.mark.parametrize("host", ["macro", "top"])
async def test_sets_an_edict_and_reads_it_back(fake: SetupTongs, host: str) -> None:
    game = EdictGame(fake, host=host)
    game.confirm_misses = 1
    out = await do(fake, "game_edict_set", {"state": "Małopolska", "edict": "edict_centralization_effort"})
    assert not out.is_error and game.states["Malopolska"][0] == "Centralization Effort", text(out)
    assert out.summary == "Wydałem edykt Centralization Effort w stanie Malopolska" and out.changed == "yes"
    assert "maintenance by 0.42" in text(out) and not OURS & set(fake.names())


async def test_an_edict_taken_without_a_question_is_found_on_the_list(fake: SetupTongs) -> None:
    """Whether the game always asks was not measured. An edict locked for a year must not be reported as nothing."""
    game = EdictGame(fake)
    game.asks = False
    out = await do(fake, "game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    assert not out.is_error and out.changed == "yes" and "nie pojawiło się okno potwierdzenia" in text(out), text(out)
    game.takes = False
    out = await do(fake, "game_edict_set", {"state": "Malopolska", "edict": "edict_defensive_edict"})
    assert out.is_error and out.changed == "unknown" and not OURS & set(fake.names()), text(out)


async def test_a_cancel_that_does_not_take_is_sent_again(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.dialog, game.decline_misses = ("Confirm Rival", "Something else"), 1
    out = await do(fake, "game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    assert out.is_error and "Okienko anulowałem" in text(out) and not OURS & set(fake.names())


async def test_the_players_builder_on_another_page_is_mentioned(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.shown = True
    game.draw()
    out = await do(fake, "game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    assert game.shown and out.summary == ("Wydałem edykt Defensive Edict w stanie Wielkopolska. "
                                          "Twoje okno budowy zostało na karcie edyktów")
    game.main_tab, game.dialog = "land_units", ("Confirm Rival", "Something else")
    game.draw()
    out = await do(fake, "game_edict_set", {"state": "Malopolska", "edict": "edict_defensive_edict"})
    assert out.is_error and "Twoje okno budowy zostało na karcie edyktów." in text(out)


@pytest.mark.parametrize(("tool", "args"), [
    ("game_edicts", {}), ("game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})])
async def test_a_builder_that_does_not_close_is_mentioned(fake: SetupTongs, tool: str, args: dict[str, Any]) -> None:
    game = EdictGame(fake)
    draw = game.draw

    def stuck() -> None:
        game.shown = True
        draw()

    game.draw = stuck  # type: ignore[method-assign]
    out = await do(fake, tool, args)
    assert not out.is_error and "Zostały otwarte okna: macro_build_interface." in text(out), text(out)


async def test_replacing_needs_the_flag(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    out = await do(fake, "game_edict_set", {"state": "Mazovia", "edict": "edict_defensive_edict"})
    assert out.is_error and "ma już edykt Protect Trade" in text(out) and not OURS & set(fake.names())
    out = await do(fake, "game_edict_set", {"state": "Mazovia", "edict": "edict_defensive_edict", "replace": True})
    assert not out.is_error and game.states["Mazovia"][0] == "Defensive Edict", text(out)


async def test_removing_and_a_locked_edict(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    out = await do(fake, "game_edict_set", {"state": "Mazovia", "edict": "none"})
    assert not out.is_error and game.states["Mazovia"][0] == "", text(out)
    out = await do(fake, "game_edict_set", {"state": "Red Ruthenia", "edict": "none"})
    assert out.is_error and "cannot be changed or removed until" in text(out) and not OURS & set(fake.names())


async def test_already_set_opens_no_list(fake: SetupTongs) -> None:
    EdictGame(fake)
    out = await do(fake, "game_edict_set", {"state": "Mazovia", "edict": "edict_protect_trade"})
    assert not out.is_error and "niczego nie zmieniałem" in text(out) and out.changed == "no"
    assert not any("pick_edict" in a["selector"] for a in calls_named(fake, "tongs_ui_click"))


async def test_unavailable_missing_and_unknown(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    for state, edict, said in (("Wielkopolska", "edict_feudal_de_jure_law", "Age of Discovery"),
                               ("Wielkopolska", "urbanization_state_edict", "nie ma tego na liście"),
                               ("Bohemia", "edict_protect_trade", "Twoje stany: Wielkopolska")):
        out = await do(fake, "game_edict_set", {"state": state, "edict": edict})
        assert out.is_error and said in text(out) and not OURS & set(fake.names()), text(out)
    assert game.states["Wielkopolska"][0] == ""


@pytest.mark.parametrize(("change", "said"), [
    ({"wrong_state": "Mazovia"}, "innego stanu (Mazovia)"),
    ({"dialog_state": "Malopolska"}, "innego stanu (Malopolska)"),
    ({"dialog": ("Confirm Rival", "Enacting Defensive Edict in State of Wielkopolska will grant…")}, "coś innego niż edykt"),
    ({"dialog": ("Confirm State Edict", "Enacting Protect Trade in State of Wielkopolska will grant…")}, "inny edykt"),
    ({"dialog": ("Confirm State Edict", "Removing the current edict, are you sure?")}, "inny edykt"),
    ({"dialog": ("Confirm State Edict", "")}, "inny edykt"),
    ({"dialog": ("Confirm State Edict", "Enacting Defensive Edict will grant…")}, "Nie mam pewności"),
])
async def test_the_wrong_list_or_dialog_is_never_agreed_to(fake: SetupTongs, change: dict[str, Any], said: str) -> None:
    game = EdictGame(fake)
    vars(game).update(change)
    out = await do(fake, "game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    assert out.is_error and said in text(out) and out.changed == "no", text(out)
    assert game.states["Wielkopolska"][0] == "" and not agreed(fake) and not OURS & set(fake.names())


async def test_nothing_is_removed_when_the_list_does_not_name_the_state(fake: SetupTongs) -> None:
    """The removal dialog names no state, so the list's title is the only proof whose edict goes."""
    game = EdictGame(fake)
    game.list_title = ""
    out = await do(fake, "game_edict_set", {"state": "Mazovia", "edict": "none"})
    assert out.is_error and "Nie mam pewności" in text(out) and game.states["Mazovia"][0] == "Protect Trade"
    out = await do(fake, "game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    assert not out.is_error, text(out)  # the enacting dialog names it


async def test_no_effect_or_another_states_change_after_ok_is_reported_as_unknown(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.takes = False
    out = await do(fake, "game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    assert out.is_error and "nie pokazuje zmiany" in text(out) and out.changed == "unknown"
    game.takes, game.also_changes = True, "Malopolska"
    out = await do(fake, "game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    assert out.is_error and "Zmienił się edykt innego stanu: Malopolska" in text(out) and out.changed == "unknown"
    assert not OURS & set(fake.names())


async def test_a_state_below_the_frame_is_scrolled_in(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    game.states |= {f"Nowy {n}": ["", ""] for n in range(8)}
    out = await do(fake, "game_edict_set", {"state": "Nowy 7", "edict": "edict_protect_trade"})
    assert not out.is_error and game.states["Nowy 7"][0] == "Protect Trade" and calls_named(fake, "tongs_scroll"), text(out)


# --------------------------------------------------------------------------- the player's consent

async def test_the_proposal_names_the_state_the_edict_what_it_replaces_and_the_year(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    procs = run_procs(fake)
    unread = procs.plan("game_edict_set", {"state": "Mazovia", "edict": "edict_defensive_edict"})
    assert unread.is_error and "game_edicts" in text(unread)
    await procs.call("game_edicts", {})
    fake.calls.clear()
    plain = procs.plan("game_edict_set", {"state": "wielkopolska", "edict": "edict_encourage_development"})
    assert plain.line_pl == ("Wydać edykt Encourage Development w stanie Wielkopolska: -10% kosztu rozwoju prowincji "
                             "(utrzymanie stanu +200%, bez zmiany przez 12 miesięcy)")
    assert plain.spoken_pl == ("wydać edykt Encourage Development w stanie Wielkopolska, na co najmniej rok i z dużo droższym "
                               "utrzymaniem stanu") and plain.key == "edict:wielkopolska"
    call = procs.plan("game_edict_set", {"state": "Mazovia", "edict": "edict_defensive_edict"})
    assert call.line_pl.endswith("bez zmiany przez 12 miesięcy), zastąpi: Protect Trade")
    assert call.spoken_pl == ("wydać edykt Defensive Edict w stanie Mazovia w miejsce edyktu Protect Trade, na co najmniej rok "
                              "i z dużo droższym utrzymaniem stanu")
    off = procs.plan("game_edict_set", {"state": "Mazovia", "edict": "none"})
    assert off.line_pl == ("Zdjąć edykt Protect Trade (+50% siły handlowej prowincji) ze stanu Mazovia "
                           "(utrzymanie stanu spadnie)")
    assert off.spoken_pl == "zdjąć edykt Protect Trade ze stanu Mazovia"
    for args, said in (({"state": "Red Ruthenia", "edict": "none"}, "12 miesięcy"),
                       ({"state": "Mazovia", "edict": "edict_protect_trade"}, "ma już edykt"),
                       ({"state": "Wielkopolska", "edict": "none"}, "nie ma czego zdjąć"),
                       ({"state": "Mazo", "edict": "none"}, "Nie masz stanu"),
                       ({"state": "Mazovia", "edict": "edict_feudal_de_jure_law"}, "nie pozwala")):
        refused = procs.plan("game_edict_set", args)
        assert not isinstance(refused, PlannedCall) and refused.is_error and said in text(refused), args
    assert fake.calls == []  # a proposal never touches the game

    out = await procs.perform("game_edict_set", {"state": "Mazovia", "edict": "edict_defensive_edict"}, dict(call.expect))
    assert not out.is_error and game.states["Mazovia"][0] == "Defensive Edict", text(out)
    assert out.summary == "Wydałem edykt Defensive Edict w stanie Mazovia"


async def test_a_locked_edict_is_refused_with_the_date_in_polish(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    procs = run_procs(fake)
    await procs.call("game_edicts", {})
    call = procs.plan("game_edict_set", {"state": "Mazovia", "edict": "edict_defensive_edict"})
    game.states["Mazovia"][1] = "2m"
    out = await procs.perform("game_edict_set", {"state": "Mazovia", "edict": "edict_defensive_edict"}, dict(call.expect))
    assert out.summary == ("Gra nie pozwala teraz wydać edyktu Defensive Edict w stanie Mazovia. Najwcześniej 11 listopada 1445. "
                           "Niczego nie zmieniłem.")
    assert "cannot be changed or removed until" in text(out)


async def test_an_edict_changed_since_the_consent_is_left_alone(fake: SetupTongs) -> None:
    game = EdictGame(fake)
    procs = run_procs(fake)
    await procs.call("game_edicts", {})
    call = procs.plan("game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"})
    game.states["Wielkopolska"] = ["Protect Trade", "2y"]
    out = await procs.perform("game_edict_set", {"state": "Wielkopolska", "edict": "edict_defensive_edict"}, dict(call.expect))
    assert out.summary == "Coś się zmieniło: w stanie Wielkopolska jest teraz edykt Protect Trade. Niczego nie zrobiłem."
    assert out.is_error and out.changed == "no" and not agreed(fake) and not OURS & set(fake.names())


# --------------------------------------------------------------------------- texts

def test_texts() -> None:
    assert no_edict("No Edict!") and no_edict("No Current Edict") and no_edict("§YNo Edict§!") and no_edict("")
    assert not no_edict("Protect Trade")
    assert state_name("State of §YRed Ruthenia§!") == "Red Ruthenia" and fold("Małopolska") == fold("Malopolska")

    def locked(since: str) -> bool | None:
        return StateRow(1, "x", "e", since, None, True, True).locked

    assert locked("11m") is True and locked("5d") is True
    assert locked("1y") is False and locked("1y 2m") is False and locked("?") is None


def test_the_edict_table_matches_the_game_files() -> None:
    game = Path(os.environ.get("SUPPORTER_EU4_DIR", "brak"))
    if not game.is_dir():
        pytest.skip("no game")
    ids = {m for f in (game / "common/state_edicts").glob("*.txt")
           for m in re.findall(r"^(\w+) = \{", f.read_text(encoding="cp1252"), re.M)}
    assert ids == set(EDICTS)
    names: dict[str, str] = {}
    for f in (game / "localisation").glob("*l_english.yml"):
        for m in re.finditer(r'^ (\w+):\d* "(.*)"', f.read_text(encoding="utf-8-sig"), re.M):
            names.setdefault(m[1], m[2])
    assert {i: names[i] for i in ids} == {i: name for i, (name, _) in EDICTS.items()}
