"""Zmiany w grze za zgodą gracza: ``plan`` (zdanie z ostatnich odczytów, bez kliknięć) i ``perform`` (jedyna
droga, która klika; sprawdza grę od nowa). Ta sama atrapa gry co w test_procedures_setup, przez prawdziwy most."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from eu4_supporter.contracts import PlannedCall, ToolOutcome
from eu4_supporter.game.bridge import CONSENT_TOOLS, MSG_NO_INPUT, TongsGameBridge
from eu4_supporter.game.country_setup import Privilege, _mil_price
from eu4_supporter.game.procedures import (
    DIALOG_LEFT,
    GameProcedures,
    _Fail,
    _not_allowed,
    date_pl,
    ducats,
    game_date,
    mil_points,
    says,
)
from eu4_supporter.game.proposals import _lasts
from tests.supporter.test_game_bridge import STATE_PAUSED, TYPES, FakeServer, result
from tests.supporter.test_procedures import court, no_sleep, text, w
from tests.supporter.test_procedures_setup import Game, SetupTongs, calls_named


class GameServer(FakeServer):
    """The Tongs server over the fake game. ``hook`` sees every call before the game does."""

    def __init__(self, fake: SetupTongs) -> None:
        super().__init__()
        self.fake = fake
        self.state = {**STATE_PAUSED, "session": 1, "process_start_ms": 1000}
        self.hook: Callable[[str, dict[str, Any]], None] = lambda name, args: None

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((name, arguments))
        self.hook(name, arguments)
        await asyncio.sleep(0)  # a Stop lands here
        return result(self.state if name == "tongs_state" else await self.fake(name, arguments))


class Scene:
    def __init__(self, **game: Any) -> None:
        self.fake = SetupTongs()
        self.game = Game(self.fake, **game)
        self.server = GameServer(self.fake)
        self.bridge = TongsGameBridge(lambda: self.server, None, command_types=lambda: TYPES, find_dir=lambda: None,
                                      sleep=no_sleep)
        self.fake.on_point_click = self.game.slider_click

    async def read(self, name: str, /, **args: Any) -> None:
        await self.bridge.status()
        out = await self.bridge.call(name, args)
        assert not out.is_error, text(out)

    async def plan(self, name: str, /, **args: Any) -> PlannedCall:
        call = await self.bridge.plan(name, args)
        assert isinstance(call, PlannedCall), text(call)
        return call

    async def refused(self, name: str, /, **args: Any) -> str:
        out = await self.bridge.plan(name, args)
        assert isinstance(out, ToolOutcome) and out.is_error, out
        return text(out)

    @property
    def clicked(self) -> list[str]:
        return [a["selector"] for a in calls_named(self.fake, "tongs_ui_click")]

    def agreed(self) -> bool:
        return any("AgreeButton" in c for c in self.clicked)

    def dialogs(self) -> set[str]:
        return {"DefaultConfirm", "ConfirmAndNameLeaderDialog"} & set(self.fake.names())


def rename_dialog(scene: Scene, title: str | None = None, description: str | None = None) -> None:
    """The next confirmation asks something else than what was clicked."""
    def wrap(show: Callable[..., None]) -> Callable[..., None]:
        def shown(node: dict[str, Any]) -> None:
            if node["name"] in ("DefaultConfirm", "ConfirmAndNameLeaderDialog"):
                for child in node["children"]:
                    new = {"Title": title, "Description": description}.get(child["name"])
                    if new is not None:
                        child["text"] = new
            show(node)
        return shown

    scene.fake.open = wrap(scene.fake.open)  # type: ignore[method-assign]


# one proposal per tool: what to read first, the proposal, and the two sentences
CASES: dict[str, tuple[tuple[str, dict[str, Any]], dict[str, Any], str, str]] = {
    "game_advisor_hire": (
        ("game_advisor_candidates", {"slot": "adm"}), {"slot": "adm", "name": "jan judycki"},
        "Zatrudnić doradcę administracyjnego: Jan Judycki (15,2 dukata, potem 1 dukat miesięcznie) i zwolnić: Stary Doradca",
        "zatrudnić doradcę Jan Judycki za około 15 dukatów i zwolnić doradcę Stary Doradca"),
    "game_budget_set": (
        ("game_country_overview", {}), {"slider": "army_maintenance", "percent": 50},
        "Ustawić utrzymanie armii: 100% → 50%", "ustawić utrzymanie armii na 50 procent"),
    "game_rivals_set": (
        ("game_rival_candidates", {}), {"tags": ["teu", "DAN"]},
        "Ustawić rywali: Zakon Krzyżacki, Dania (zmiana dopiero po 5 latach)", "ustawić rywali: Zakon Krzyżacki i Dania, na co najmniej 5 lat"),
    "game_estate_privilege_grant": (
        ("game_estate_privileges", {"estate": "Burghers"}), {"estate": "mieszczanie", "privilege": "burghers land rights"},
        "Nadać przywilej „Burghers Land Rights” stanowi Burghers (mieszczanie) (ziemie korony -5%; na stałe: "
        "Governing Capacity +100), nie cofniesz go przez 10 lat",
        "nadać przywilej Burghers Land Rights stanowi Burghers, korona straci 5 procent ziemi, nie cofniesz go przez 10 lat"),
    "game_crown_land": (
        ("game_estates", {}), {"action": "sell_titles"},
        "Sprzedać tytuły (10% ziem korony za złoto, kwoty jeszcze nie znam; teraz masz 30% ziem; następnym razem dopiero "
        "za 5 lat; nie da się tego cofnąć)",
        "sprzedać tytuły, czyli oddać 10 procent ziem korony za złoto, kwoty jeszcze nie znam"),
    "game_general_recruit": (
        ("game_country_overview", {}), {},
        "Zwerbować generała (około 50 punktów wojskowych, masz 60)", "zwerbować generała za około 50 punktów wojskowych"),
}


def scene_for(tool: str) -> Scene:
    scene = Scene(mil="60")
    if tool == "game_advisor_hire":
        court(scene.fake, occupants=("Stary Doradca", "No Advisor", "No Advisor"))
    return scene


async def proposed(tool: str) -> tuple[Scene, PlannedCall]:
    scene = scene_for(tool)
    (read, args), wanted, _, _ = CASES[tool]
    await scene.read(read, **args)
    call = await scene.plan(tool, **wanted)
    scene.fake.calls.clear()
    return scene, call


# --------------------------------------------------------------------------- the proposal

def test_every_consent_tool_is_covered() -> None:
    assert set(CASES) | {"game_edict_set"} == CONSENT_TOOLS  # edicts: test_state_edicts.py


@pytest.mark.parametrize("tool", sorted(CASES))
async def test_a_proposal_needs_a_fresh_read_and_says_what_the_game_showed(tool: str) -> None:
    scene = scene_for(tool)
    (read, args), wanted, line, spoken = CASES[tool]
    await scene.bridge.status()
    assert read in await scene.refused(tool, **wanted)
    await scene.read(read, **args)
    scene.server.calls.clear()
    call = await scene.plan(tool, **wanted)
    assert (call.tool, call.line_pl, call.spoken_pl) == (tool, line, spoken)
    assert ("run", "1000-1") in call.expect and isinstance(json.loads(call.args_json), dict)
    assert not set("%→„()") & set(call.spoken_pl)
    assert scene.server.calls == []  # nothing is clicked, nothing is even read


@pytest.mark.parametrize("tool", sorted(CASES))
async def test_after_the_yes_the_game_changes_and_the_player_gets_one_clean_line(tool: str) -> None:
    scene, call = await proposed(tool)
    out = await scene.bridge.perform(call)
    assert not out.is_error and out.changed == "yes", text(out)
    assert out.summary and "\n" not in out.summary and "Ostatnie kroki" not in text(out)
    assert not scene.dialogs() and not scene.fake.window("countryview")
    done = {
        "game_advisor_hire": lambda: scene.fake.text_of("topbar/text_gold") == "43",
        "game_budget_set": lambda: abs(scene.game.sliders["Army Maintenance"] - 50) <= 5,
        "game_rivals_set": lambda: scene.game.rivals == ["TEU", "DAN", None],
        "game_estate_privilege_grant": lambda: scene.game.granted == "Burghers Land Rights",
        "game_crown_land": lambda: scene.game.crown == 20,
        "game_general_recruit": lambda: scene.game.leaders == ["Oskar Mycielski"],
    }
    assert done[tool]()
    # the numbers are old now: another proposal needs a new read
    assert CASES[tool][0][0] in await scene.refused(tool, **CASES[tool][1])


async def test_proposals_that_make_no_sense_are_refused_before_the_player_sees_them() -> None:
    scene = Scene(mil="60")
    scene.game.privileges.append(("Burghers", "-1%", True))
    scene.game.rivals = ["HUN", "LIT", None]
    scene.game.crown_enabled["seize_land"] = False
    for read, args in (("game_country_overview", {}), ("game_rival_candidates", {}),
                       ("game_estate_privileges", {"estate": "Burghers"})):
        await scene.read(read, **args)
    assert "już tak stoi" in await scene.refused("game_budget_set", slider="army_maintenance", percent=100)
    assert "już są Twoimi rywalami" in await scene.refused("game_rivals_set", tags=["HUN"])
    assert "Za mało wolnych miejsc" in await scene.refused("game_rivals_set", tags=["TEU", "DAN"])
    assert "Gra nie pozwala wybrać" in await scene.refused("game_rivals_set", tags=["FRA"])
    grant = {"estate": "Burghers"}
    assert "nie pozwala" in await scene.refused("game_estate_privilege_grant", privilege="Burghers in the Admiralty", **grant)
    assert "pełną nazwę" in await scene.refused("game_estate_privilege_grant", privilege="Land Rights", **grant)
    assert "game_estate_privileges" in await scene.refused("game_estate_privilege_grant", estate="Clergy", privilege="X Y")
    assert "nie pozwala" in await scene.refused("game_crown_land", action="seize_land")
    scene.game.leaders = ["A", "B"]
    await scene.read("game_country_overview")
    assert "Limit generałów jest pełny (2 z 2)" in await scene.refused("game_general_recruit")

    poor = Scene(mil="48")
    await poor.read("game_country_overview")
    assert "masz 48" in await poor.refused("game_general_recruit")
    court(poor.fake)
    await poor.read("game_advisor_candidates", slot="dip")
    assert "brakuje złota: kosztuje 60,8 dukata" in await poor.refused("game_advisor_hire", slot="dip", name="Piotr Kmita")
    assert "pełne imię" in await poor.refused("game_advisor_hire", slot="dip", name="Judycki")


# the texts of the privilege list as the game showed them (talk log of 2026-12-27)
LOANS = ("Take 5 five-year loans at 1.0% interest. The privilege will be removed automatically when repaid.\n"
         "Lose 1.00 Mercantilism\nGain 0.50 Inflation.")
CULTURE = ("Every owned province of the Shinto faith, which is either in the Japanese culture group or has an accepted culture, "
           "gains 'Religious Society', giving the following effects:\nLocal Unrest: -1.00\nEvery owned province which is NOT "
           "of the Japanese culture group and is NOT an accepted culture receives the Heretic Culture modifier which has the "
           "following effects:\nLocal Unrest: +3.00")


@pytest.mark.parametrize(("land", "effects", "modifiers", "cooldown", "line", "spoken"), [
    ("-5%", None, "Exempt from Seize Land\nMonthly War Exhaustion: -0.02", "Can't be revoked until 1469.11.11",
     " (ziemie korony -5%; na stałe: Exempt from Seize Land; Monthly War Exhaustion -0.02), nie cofniesz go do 11 listopada 1469",
     ", korona straci 5 procent ziemi, nie cofniesz go do 11 listopada 1469"),
    ("0%", "Gain 20 Prestige.", "National Tax Modifier: -5.0%\nYearly Prestige: +0.50", "Can't be revoked until 1454.11.11",
     " (od razu: prestiż +20; na stałe: National Tax Modifier -5.0%; Yearly Prestige +0.50), nie cofniesz go do 11 listopada 1454",
     ", skutki natychmiastowe są na ekranie, nie cofniesz go do 11 listopada 1454"),
    ("0%", "", "Has no further modifiers.", "", "", ""),
    ("0%", "Has no effects upon being granted.", "Has no further modifiers.", "", "", ""),
    ("-5%", CULTURE, "Has no further modifiers.", "Not before the next age",
     f" (ziemie korony -5%; od razu: tekst gry: {CULTURE.replace(':' + chr(10), ': ').replace(chr(10), '; ')}), "
     "gra pisze: „Not before the next age”",
     ", korona straci 5 procent ziemi, skutki natychmiastowe są na ekranie, gra pisze: Not before the next age"),
])
async def test_the_line_of_a_privilege_hides_no_cost(land: str, effects: str | None, modifiers: str, cooldown: str,
                                                     line: str, spoken: str) -> None:
    scene = Scene()
    scene.game.privileges = [("X Y", land, True)]
    scene.game.privilege_modifiers["X Y"], scene.game.cooldowns["X Y"] = modifiers, cooldown
    if effects is not None:
        scene.game.privilege_effects["X Y"] = effects
    await scene.read("game_estate_privileges", estate="Burghers")
    call = await scene.plan("game_estate_privilege_grant", estate="Burghers", privilege="X Y")
    assert call.line_pl == f"Nadać przywilej „X Y” stanowi Burghers (mieszczanie){line}"
    assert call.spoken_pl == f"nadać przywilej X Y stanowi Burghers{spoken}"


async def test_crown_land_names_the_risk_of_a_revolt_and_the_influence_of_a_diet() -> None:
    scene = Scene()  # loyalty 49%, 50%, 49%: under 30 after a loss of 20 for the first and the last
    await scene.read("game_estates")
    call = await scene.plan("game_crown_land", action="seize_land")
    assert call.line_pl == ("Zabrać stanom 5% ziemi (stracą do 20 lojalności, a poniżej 30 grozi bunt; tak nisko mogą spaść: "
                            "Clergy (duchowieństwo), Burghers (mieszczanie); następnym razem dopiero za 5 lat; nie da się tego "
                            "cofnąć)")
    assert call.spoken_pl == "zabrać stanom 5 procent ziemi, za co stracą lojalność i mogą się zbuntować"
    diet = await scene.plan("game_crown_land", action="summon_diet")
    assert diet.line_pl == ("Zwołać sejmik stanów (stany dostaną 5 lojalności, ale też 5 wpływu na 20 lat; potem sam "
                            "wybierzesz propozycję; następny dopiero za 5 lat)")
    assert diet.spoken_pl == "zwołać sejmik stanów, który na 20 lat zwiększy ich wpływ"

    scene.game.estates[1]["loyalty"] = "45%"  # one more estate may rise now
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "no" and "może się teraz zbuntować także: Szlachta. Niczego" in out.summary

    for estate in scene.game.estates:
        estate["loyalty"] = "60%"
    await scene.read("game_country_overview")
    call = await scene.plan("game_crown_land", action="seize_land")
    assert call.line_pl == "Zabrać stanom 5% ziemi (stracą do 20 lojalności; następnym razem dopiero za 5 lat; nie da się tego cofnąć)"
    assert call.spoken_pl == "zabrać stanom 5 procent ziemi, za co stracą lojalność"
    out = await scene.bridge.perform(call)
    assert not out.is_error and scene.game.crown == 35, text(out)


async def test_a_privilege_that_costs_something_at_once_says_so() -> None:
    scene = Scene()
    scene.game.privileges.append(("Indebted to the Burghers", "0%", True))
    scene.game.privilege_effects["Indebted to the Burghers"] = LOANS
    await scene.read("game_estate_privileges", estate="Burghers")
    call = await scene.plan("game_estate_privilege_grant", estate="Burghers", privilege="Indebted to the Burghers")
    assert call.line_pl == ("Nadać przywilej „Indebted to the Burghers” stanowi Burghers (mieszczanie) (od razu: 5 pożyczek "
                            "na 5 lat po 1% odsetek, przywilej zniknie po ich spłacie, merkantylizm -1, inflacja +0,5; "
                            "na stałe: Governing Capacity +100)")
    assert call.spoken_pl == ("nadać przywilej Indebted to the Burghers stanowi Burghers, od razu weźmiesz 5 pożyczek "
                              "na 5 lat, reszta skutków jest na ekranie")
    # the privilege's own name mentions the estate: that does not prove whose privilege the dialog grants
    rename_dialog(scene, description="Are you sure you want to grant the Privilege Indebted to the Burghers to the Clergy?")
    out = await scene.bridge.perform(call)
    assert out.is_error and "anulowałem" in out.summary and not scene.agreed()


async def test_colour_codes_in_a_name_are_not_shown_and_do_not_get_in_the_way() -> None:
    scene = Scene()
    court(scene.fake, candidates=[("§YJan Judycki§!", "+1", "22¤", "2.00¤ monthly", "National Tax Modifier: +10.0%")])
    await scene.read("game_advisor_candidates", slot="mil")
    call = await scene.plan("game_advisor_hire", slot="mil", name="Jan Judycki")
    assert call.line_pl == "Zatrudnić doradcę wojskowego: Jan Judycki (22 dukaty, potem 2 dukaty miesięcznie)"
    assert call.spoken_pl == "zatrudnić doradcę Jan Judycki za 22 dukaty"
    out = await scene.bridge.perform(call)
    assert not out.is_error and out.changed == "yes" and "§" not in out.summary, text(out)


async def test_a_proposal_takes_only_what_the_player_can_agree_to() -> None:
    scene = Scene()
    for tool, args in (("game_advisor_hire", {"slot": "adm", "candidate": 1}), ("game_advisor_hire", {"slot": "adm"}),
                       ("game_budget_set", {"slider": "colonial", "percent": 0, "keep_open": True}),
                       ("game_general_recruit", {"assign_to": "Kraków"}), ("game_army_move", {}), ("tongs_key", {"name": "b"}),
                       ("game_edict_set", {"state": "Mazovia", "edict": "none", "replace": True})):
        out = await scene.bridge.plan(tool, args)
        assert isinstance(out, ToolOutcome) and out.is_error, tool
    assert scene.server.calls == []


# --------------------------------------------------------------------------- the game moved on

def _other_occupant(scene: Scene) -> None:
    court(scene.fake, occupants=("Ktoś Nowy", "No Advisor", "No Advisor"))


def _dearer(scene: Scene) -> None:
    court(scene.fake, occupants=("Stary Doradca", "No Advisor", "No Advisor"), affordable=(True,),
          candidates=[("Jan Judycki", "+1", "15.8¤", "1.00¤ monthly", "National Tax Modifier: +10.0%")])


def _other_skill(scene: Scene) -> None:
    court(scene.fake, occupants=("Stary Doradca", "No Advisor", "No Advisor"), affordable=(True,),
          candidates=[("Jan Judycki", "+2", "15.2¤", "1.00¤ monthly", "National Tax Modifier: +10.0%")])


def _namesake(scene: Scene) -> None:
    court(scene.fake, occupants=("Stary Doradca", "No Advisor", "No Advisor"), affordable=(True,),
          candidates=[("Jan Judycki Junior", "+1", "15.2¤", "1.00¤ monthly", "National Tax Modifier: +10.0%")])


def _rival_taken(scene: Scene) -> None:
    scene.fake.countries["POL"]["diplomacy"]["rivals"] = ["HUN"]


def _higher_pay(scene: Scene) -> None:
    court(scene.fake, occupants=("Stary Doradca", "No Advisor", "No Advisor"), affordable=(True,),
          candidates=[("Jan Judycki", "+1", "15.7¤", "1.50¤ monthly", "National Tax Modifier: +10.0%")])


def _own_general(scene: Scene) -> None:
    scene.game.leaders, scene.game.mil = ["Zwerbowany Przez Gracza"], "110"
    scene.game.topbar()


def _general_dearer(scene: Scene) -> None:
    rename_dialog(scene, description="Are you sure you wish to recruit a General?\n\n This will cost §Y55§!£mil .")


MOVED = [
    ("game_advisor_hire", _other_occupant, "na miejscu doradcy administracyjnego jest teraz Ktoś Nowy"),
    ("game_advisor_hire", _dearer, "Jan Judycki kosztuje teraz 15,8 dukata, a nie 15,2 dukata"),
    ("game_advisor_hire", _other_skill, "Jan Judycki ma teraz inną umiejętność"),
    ("game_advisor_hire", _namesake, "nie ma już doradcy Jan Judycki"),
    ("game_budget_set", lambda s: s.game.sliders.update({"Army Maintenance": 0.0}), "utrzymanie armii stoi teraz na 0%"),
    ("game_rivals_set", _rival_taken, "Twoi rywale teraz: Węgry"),
    ("game_rivals_set", lambda s: s.game.candidates.pop(), None),
    ("game_rivals_set", lambda s: setattr(s.game, "candidates", s.game.candidates[:4]), "nie ma już: Dania"),
    ("game_estate_privilege_grant", lambda s: s.game.privileges.__setitem__(0, ("Burghers Land Rights", "-10%", True)),
     "ma teraz inne skutki"),
    ("game_estate_privilege_grant", lambda s: s.game.privileges.pop(0), "nie ma już przywileju „Burghers Land Rights”"),
    ("game_estate_privilege_grant", lambda s: s.game.privileges.__setitem__(0, ("New Burghers Land Rights", "-5%", True)),
     "nie ma już przywileju „Burghers Land Rights”"),
    ("game_estate_privilege_grant", lambda s: s.game.privilege_effects.update({"Burghers Land Rights": LOANS}),
     "ma teraz inne skutki"),
    ("game_estate_privilege_grant", lambda s: s.game.cooldowns.update(
        {"Burghers Land Rights": "This estate privilege cannot be revoked."}), "ma teraz inne skutki"),
    ("game_estate_privilege_grant", lambda s: s.game.privilege_modifiers.update(
        {"Burghers Land Rights": "National Tax Modifier: -5.0%"}), "ma teraz inne skutki"),
    # grows with the estate's land, which another change of the same consent may move
    ("game_estate_privilege_grant", lambda s: s.game.privilege_modifiers.update(
        {"Burghers Land Rights": "Governing Capacity: +103.5"}), None),
    ("game_advisor_hire", _higher_pay, "bierze teraz co miesiąc 1,5 dukata, a nie 1 dukat"),
    ("game_general_recruit", _own_general, "liczba Twoich generałów to teraz 1, a nie 0"),
    ("game_crown_land", lambda s: setattr(s.game, "crown", 12), "ziemie korony to teraz 12%, a nie 30%"),
    ("game_general_recruit", _general_dearer, "generał kosztuje teraz 55 punktów wojskowych, a nie 50"),
]


@pytest.mark.parametrize(("tool", "change", "said"), MOVED, ids=[f"{t}-{n}" for n, (t, _, _) in enumerate(MOVED)])
async def test_what_the_player_saw_is_checked_again(tool: str, change: Callable[[Scene], Any], said: str | None) -> None:
    scene, call = await proposed(tool)
    change(scene)
    out = await scene.bridge.perform(call)
    if said is None:  # a change that does not matter (a candidate the player did not choose)
        assert not out.is_error, text(out)
        return
    assert out.is_error and out.changed == "no" and not scene.agreed() and not scene.dialogs()
    assert out.summary.startswith("Coś się zmieniło: ") and said in out.summary
    assert out.summary.endswith("Niczego nie zrobiłem.") and "Szczegóły" not in text(out)


@pytest.mark.parametrize(("now", "fine"), [("1469.12.2", True), ("1470.1.3", True), ("1494.11.11", False)])
async def test_a_lock_counted_from_today_moves_with_the_calendar(now: str, fine: bool) -> None:
    scene = Scene()
    scene.game.cooldowns["Burghers Land Rights"] = "Can't be revoked until 1469.11.11"
    await scene.read("game_estate_privileges", estate="Burghers")
    call = await scene.plan("game_estate_privilege_grant", estate="Burghers", privilege="Burghers Land Rights")
    scene.game.cooldowns["Burghers Land Rights"] = f"Can't be revoked until {now}"
    out = await scene.bridge.perform(call)
    assert out.is_error is not fine and (scene.game.granted != "" if fine else out.changed == "no"), text(out)


async def test_the_agreed_privilege_is_granted_also_from_a_list_in_another_order() -> None:
    scene, call = await proposed("game_estate_privilege_grant")
    reads: list[str] = []

    def reorder(name: str, args: dict[str, Any]) -> None:
        if args.get("selector") == "estate_privileges_window/privileges_listbox" and name == "tongs_ui_tree":
            reads.append(name)
            if len(reads) == 2:  # after the read that found the row
                rows = scene.game.privileges
                rows[0], rows[1] = rows[1], rows[0]
                scene.game.open_privileges(3)

    scene.server.hook = reorder
    out = await scene.bridge.perform(call)
    assert scene.game.granted == "Burghers Land Rights" and out.changed == "yes", text(out)


@pytest.mark.parametrize("changed", [False, True])
async def test_a_privilege_below_the_fold_is_checked_once_it_is_on_screen(changed: bool) -> None:
    scene = Scene()
    await scene.read("game_estate_privileges", estate="Burghers")
    call = await scene.plan("game_estate_privilege_grant", estate="Burghers", privilege="Commercial Advisory Board")
    if changed:
        scene.game.privilege_effects["Commercial Advisory Board"] = LOANS
    out = await scene.bridge.perform(call)
    assert scene.game.granted == ("" if changed else "Commercial Advisory Board"), text(out)
    assert "ma teraz inne skutki" in out.summary if changed else out.changed == "yes"


async def test_a_privilege_for_administrative_points_is_not_what_the_player_agreed_to() -> None:
    scene, call = await proposed("game_estate_privilege_grant")
    rename_dialog(scene, description="Are you sure you want to grant the Privilege Burghers Land Rights to the Burghers?\n"
                  "It will cost you §Y50§!£adm£.")
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "no" and "chce punktów administracyjnych: 50" in out.summary and not scene.agreed()


async def test_a_price_a_little_lower_or_the_same_is_fine() -> None:
    scene, call = await proposed("game_general_recruit")
    rename_dialog(scene, description="Are you sure you wish to recruit a General?\n\n This will cost §Y45§!£mil .")
    out = await scene.bridge.perform(call)
    assert not out.is_error and out.changed == "yes", text(out)


async def test_another_campaign_or_a_closed_game_stops_everything() -> None:
    scene, call = await proposed("game_budget_set")
    scene.server.state["session"] = 2
    out = await scene.bridge.perform(call)
    assert out.is_error and "inna rozgrywka" in out.summary and out.changed == "no"
    scene.server.state["in_game"] = False
    out = await scene.bridge.perform(call)
    assert out.is_error and out.summary and out.changed == "no"
    assert {name for name, _ in scene.fake.calls} <= {"tongs_player"}  # whose campaign it is, nothing else


async def test_nothing_runs_when_the_player_turned_the_control_off(tmp_path: Path) -> None:
    scene, call = await proposed("game_budget_set")
    settings = tmp_path / "anvil" / "data" / "tongs" / "settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text("enabled = true\ninput = false\n", encoding="utf-8")
    scene.bridge = TongsGameBridge(lambda: scene.server, tmp_path, command_types=lambda: TYPES, sleep=no_sleep)
    out = await scene.bridge.perform(call)
    assert out.is_error and out.summary == MSG_NO_INPUT and out.changed == "no"
    assert {name for name, _ in scene.fake.calls} <= {"tongs_player"}


async def test_only_a_planned_call_of_a_consent_tool_runs() -> None:
    scene, call = await proposed("game_budget_set")
    fakes = [PlannedCall("game_advisors_fill", "{}", "x", "x", "x", call.expect),
             PlannedCall("game_army_move", '{"army": "1", "province_id": 1}', "x", "x", "x", call.expect),
             PlannedCall("game_budget_set", '{"slider": "colonial", "percent": 500}', "x", "x", "x", call.expect),
             PlannedCall("game_budget_set", call.args_json, "x", "x", "x"),  # no word about which game it was for
             {"tool": "game_budget_set"}]
    for wrong in fakes:
        out = await scene.bridge.perform(wrong)  # type: ignore[arg-type]
        assert out.is_error and out.summary and out.changed == "no"
    assert not scene.fake.calls


# --------------------------------------------------------------------------- dialogs

DIALOGS = [
    ("game_advisor_hire", None, ""),
    ("game_advisor_hire", None, "Do you wish to recruit Piotr Kmita? This will cost us 60.8¤…"),
    ("game_rivals_set", "Confirm Rival", ""),
    ("game_rivals_set", "Confirm Rival", "By setting Austria as a rival, you will announce to the world…"),
    ("game_rivals_set", "Confirm Replace Rival", "By setting Teutonic Order as a rival, you will…"),
    ("game_estate_privilege_grant", "Grant Privilege", ""),
    ("game_estate_privilege_grant", "Grant Privilege",
     "Are you sure you want to grant the Privilege Patronage of the Arts to the Burghers?"),
    ("game_estate_privilege_grant", "Grant Privilege",
     "Are you sure you want to grant the Privilege Burghers Land Rights to the Clergy?\nBurghers will lose loyalty."),
    ("game_estate_privilege_grant", "Revoke Privilege",
     "Are you sure you want to revoke the Privilege Burghers Land Rights to the Burghers?"),
    ("game_crown_land", "Confirm Seize Land", None),
    ("game_crown_land", "Confirm Something New", None),
    ("game_crown_land", "", None),
    ("game_crown_land", None, ""),
    ("game_general_recruit", "Confirm new ruler", None),
    ("game_general_recruit", None, ""),
    ("game_general_recruit", None, "Are you sure you wish to recruit a Conquistador?\n\n This will cost §Y50§!£mil ."),
]


@pytest.mark.parametrize(("tool", "title", "description"), DIALOGS, ids=[f"{t}-{n}" for n, (t, _, _) in enumerate(DIALOGS)])
async def test_a_dialog_about_something_else_is_cancelled(tool: str, title: str | None, description: str | None) -> None:
    scene, call = await proposed(tool)
    rename_dialog(scene, title, description)
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "no" and "anulowałem" in out.summary, text(out)
    assert not scene.agreed() and not scene.dialogs()
    assert any(c.endswith("/DeclineButton") for c in scene.clicked)


@pytest.mark.parametrize("tool", sorted(CASES))
async def test_a_dialog_the_player_has_open_is_left_to_him(tool: str) -> None:
    scene, call = await proposed(tool)
    scene.fake.open(w("DefaultConfirm", w("Title", text="Declare War", kind="text"),
                      w("AgreeButton", on_click=lambda: pytest.fail("not ours")),
                      w("DeclineButton", on_click=lambda: pytest.fail("not ours")), kind="window"))
    out = await scene.bridge.perform(call)
    assert out.is_error and out.summary == "Zamknij najpierw okienko w grze." and out.changed == "no"
    assert not scene.clicked and not calls_named(scene.fake, "tongs_key")


def _nothing_happens(scene: Scene) -> None:
    """Ok closes the dialog and the game does nothing."""
    scene.game.confirm = lambda title, desc, on_ok, show=scene.game.confirm: show(title, desc, lambda: None)


@pytest.mark.parametrize("tool", ["game_rivals_set", "game_estate_privilege_grant", "game_crown_land"])
async def test_an_ok_without_an_effect_is_unknown_not_success(tool: str) -> None:
    scene, call = await proposed(tool)
    _nothing_happens(scene)
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "unknown", text(out)
    assert scene.clicked.count("DefaultConfirm/AgreeButton") == 1  # it never tries again on its own


async def test_an_ok_that_tongs_did_not_answer_is_unknown_too() -> None:
    scene, call = await proposed("game_crown_land")
    scene.fake.refusals["DefaultConfirm/AgreeButton"] = ["timeout"] * 9
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "unknown", text(out)
    scene, call = await proposed("game_crown_land")
    scene.fake.refusals["DefaultConfirm/AgreeButton"] = ["disabled"] * 9
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "no", text(out)  # Tongs said that it did not click


@pytest.mark.parametrize("tool", sorted(CASES))
async def test_a_change_the_game_took_without_asking_is_not_reported_as_nothing(tool: str) -> None:
    if tool == "game_budget_set":
        return  # a slider never asks
    scene, call = await proposed(tool)
    if tool == "game_advisor_hire":  # the court's own fake: its dialog never shows
        scene.fake.open = lambda node, show=scene.fake.open: None if node["name"] == "DefaultConfirm" else show(node)
    scene.game.asks = False
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "unknown", text(out)
    assert out.summary.endswith("Sprawdź w grze, zanim spróbujesz jeszcze raz.")


@pytest.mark.parametrize(("error", "changed"), [("disabled", "no"), ("timeout", "unknown")])
async def test_only_a_pick_the_game_refused_surely_changed_nothing(error: str, changed: str) -> None:
    scene, call = await proposed("game_crown_land")
    row = "countryestatesview/crown_land_interactions/crown_land_interaction_item[1]/interaction_button"
    scene.fake.refusals[row] = [error] * 9
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == changed, text(out)


@pytest.mark.parametrize(("misses", "changed"), [(1, "yes"), (99, "unknown")])
async def test_a_slider_near_its_goal_must_move_too(misses: int, changed: str) -> None:
    scene = Scene()
    scene.game.sliders["Army Maintenance"] = 47.0
    await scene.read("game_country_overview")
    call = await scene.plan("game_budget_set", slider="army_maintenance", percent=50)
    scene.game.slider_misses = misses
    out = await scene.bridge.perform(call)
    assert out.changed == changed and out.is_error is (changed != "yes"), text(out)
    assert round(scene.game.sliders["Army Maintenance"]) == (50 if changed == "yes" else 47)


async def test_a_slider_that_moved_but_not_far_enough_is_unknown() -> None:
    scene, call = await proposed("game_budget_set")
    scene.game.slider_misses = 99
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "unknown" and "stoi na 100%, a miał na 50%" in out.summary


async def test_a_partial_set_of_rivals_says_so() -> None:
    scene, call = await proposed("game_rivals_set")
    show = scene.game.confirm
    scene.game.confirm = lambda title, desc, ok: show(title, desc, ok) if "Teutonic" in desc else show("Remove Rival", desc, ok)
    out = await scene.bridge.perform(call)
    assert scene.game.rivals == ["TEU", None, None] and out.is_error and out.changed == "yes"
    assert out.summary.startswith("Ustawiłem rywali: Zakon Krzyżacki. Z resztą się nie udało: ")


# --------------------------------------------------------------------------- one fault at a time

@pytest.mark.parametrize("tool", sorted(CASES))
async def test_a_read_that_fails_after_the_change_does_not_hide_it(tool: str) -> None:
    scene, call = await proposed(tool)
    before = state_of(scene)
    after: list[int] = []
    scene.server.hook = lambda name, args: after.append(len(scene.fake.calls)) if state_of(scene) != before else None
    await scene.bridge.perform(call)
    assert after
    for nth in range(len(after)):
        scene, call = await proposed(tool)
        fail_the_nth(scene, before, nth)
        out = await scene.bridge.perform(call)
        assert out.changed != "no" and not scene.dialogs(), (nth, text(out))
        if out.changed == "yes" and out.is_error:
            assert tool == "game_rivals_set" and out.summary.startswith("Ustawiłem rywali: Zakon Krzyżacki. Z resztą")
        elif out.is_error:
            assert not out.summary.startswith("Nie mogę odczytać") and "Sprawdź w grze" in out.summary, (nth, out.summary)


def state_of(scene: Scene) -> Any:
    game = scene.game
    return (scene.fake.text_of("topbar/text_gold"), dict(game.sliders), list(game.rivals), game.granted, game.crown, list(game.leaders))


def fail_the_nth(scene: Scene, before: Any, nth: int) -> None:
    """The nth call after the game changed is not answered."""
    real, seen = scene.server.fake, [0]

    async def raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
        changed = state_of(scene) != before
        answer = await real(name, args)
        if changed:
            seen[0] += 1
            if seen[0] == nth + 1:
                return {"ok": False, "error": "timeout"}
        return answer

    scene.server.fake = raw  # type: ignore[assignment]


@pytest.mark.parametrize("tool", sorted(set(CASES) - {"game_budget_set", "game_advisor_hire"}))
async def test_a_cancel_that_does_not_take_is_sent_again(tool: str) -> None:
    scene, call = await proposed(tool)
    rename_dialog(scene, "Something Else", "Something else entirely")
    scene.game.decline_misses = 2
    out = await scene.bridge.perform(call)
    assert out.is_error and out.changed == "no" and not scene.dialogs(), text(out)
    assert out.summary.endswith("Okienko anulowałem. Niczego nie zmieniłem.")

    scene, call = await proposed(tool)
    rename_dialog(scene, "Something Else", "Something else entirely")
    scene.game.decline_misses = 99
    out = await scene.bridge.perform(call)
    assert scene.dialogs() and "anulowałem" not in out.summary and DIALOG_LEFT in out.summary and DIALOG_LEFT in text(out)


@pytest.mark.parametrize("tool", sorted(set(CASES) - {"game_budget_set"}))
async def test_reads_that_fail_with_our_dialog_up_do_not_leave_it_there(tool: str) -> None:
    for length in (1, 2, 3):
        scene, call = await proposed(tool)
        real, left = scene.server.fake, [length]

        async def raw(name: str, args: dict[str, Any], real: Any = real, left: list[int] = left, scene: Scene = scene) -> Any:
            if scene.dialogs() and left[0] and name in ("tongs_ui_tree", "tongs_ui_find"):
                left[0] -= 1
                return {"ok": False, "error": "timeout"}
            return await real(name, args)

        scene.server.fake = raw  # type: ignore[assignment]
        out = await scene.bridge.perform(call)
        assert out.is_error and out.changed == "no" and not scene.dialogs() and not scene.agreed(), (length, text(out))
        assert out.summary == ("Nie mogę odczytać interfejsu gry. Okienko anulowałem. Niczego nie zmieniłem. "
                               "Spróbuj jeszcze raz albo zrób to sam w grze.")


async def test_an_interface_that_breaks_after_the_change_does_not_hide_it() -> None:
    scene, call = await proposed("game_advisor_hire")
    real, before = scene.server.fake, state_of(scene)

    async def raw(name: str, args: dict[str, Any]) -> dict[str, Any]:
        if state_of(scene) != before and args.get("selector") == "topbar/text_gold":
            scene.fake.registry_broken = True
        return await real(name, args)

    scene.server.fake = raw  # type: ignore[assignment]
    out = await scene.bridge.perform(call)
    assert not out.is_error and out.summary.startswith("Zatrudniłem doradcę: Jan Judycki"), text(out)


async def test_any_failure_after_the_change_begins_with_the_change() -> None:
    async def body(run: Any) -> ToolOutcome:
        run.took()
        raise _Fail("Nie mogę odczytać interfejsu gry.")

    out = await GameProcedures(SetupTongs(), sleep=no_sleep)._guarded(20, body)
    assert out.changed == "yes" and "Zmiana jest już w grze. Nie mogę odczytać interfejsu gry." in text(out)


async def test_an_advisor_paid_for_but_not_seen_yet_is_unknown() -> None:
    scene, call = await proposed("game_advisor_hire")
    keep = scene.fake.set_text
    scene.fake.set_text = lambda path, value: None if path.endswith("advisor_name") else keep(path, value)
    out = await scene.bridge.perform(call)
    assert out.changed == "unknown" and out.summary == ("Zapłaciłem za doradcę Jan Judycki, ale nie widzę go jeszcze na jego "
                                                        "miejscu.")


async def test_the_player_may_name_an_estate_by_its_kind_in_any_country() -> None:
    scene = Scene(mil="60")
    scene.game.estates[2]["name"] = "Bourgeoisie"
    scene.game.privilege_modifiers["Land of Commerce"] = "Does not lose Crown Land Share from developing provinces"
    await scene.read("game_estate_privileges", estate="mieszczanie")
    call = await scene.plan("game_estate_privilege_grant", estate="Burghers", privilege="Land of Commerce")
    assert call.line_pl == ("Nadać przywilej „Land of Commerce” stanowi Bourgeoisie (mieszczanie) (ziemie korony -10%; na stałe: "
                            "ten stan nie traci swojej ziemi, gdy rozbudowujesz prowincje (korona zwykle wtedy zyskuje "
                            "ziemię, a nie traci))"), call.line_pl
    out = await scene.bridge.perform(call)
    assert not out.is_error and scene.game.granted == "Land of Commerce", text(out)


async def test_a_change_for_one_of_two_estates_of_a_kind_needs_its_full_name() -> None:
    scene = Scene(mil="60")
    for estate, name in zip(scene.game.estates, ("Ulema", "Mansabdars", "Brahmins"), strict=True):   # Delhi
        estate["name"] = name
    await scene.read("game_estate_privileges", estate="Brahmins")
    wanted = {"privilege": "Land of Commerce"}
    said = await scene.refused("game_estate_privilege_grant", estate="Clergy", **wanted)
    assert said == "Kilka stanów pasuje do „Clergy”: Ulema, Brahmins. Podaj pełną nazwę."
    out = await scene.bridge.call("game_estate_privileges", {"estate": "Clergy"})
    assert out.is_error and "Ulema, Brahmins. Podaj pełną nazwę." in text(out), text(out)
    assert "game_estate_privileges (estate: Ulema)" in await scene.refused("game_estate_privilege_grant", estate="Ulema", **wanted)
    call = await scene.plan("game_estate_privilege_grant", estate="Brahmins", **wanted)
    out = await scene.bridge.perform(call)
    assert out.summary == "Nadałem przywilej „Land of Commerce” stanowi: Brahmins", text(out)   # not just "duchowieństwo"
    assert [e["privileges"] for e in scene.game.estates] == [0, 1, 1]


@pytest.mark.parametrize("look", ["game_estates", "game_country_overview"])
async def test_a_second_estate_of_a_kind_seen_later_makes_the_kind_unclear(look: str) -> None:
    scene = Scene(mil="60")
    names = lambda *new: [e.update(name=n) for e, n in zip(scene.game.estates, new, strict=True)]  # noqa: E731
    names("Brahmins", "Rajputs", "Vaishyas")
    await scene.read("game_estate_privileges", estate="szlachta")
    names("Gurus", "Rajputs", "Nobility")   # the country became Sikh
    await scene.read(look)
    wanted = {"privilege": "Land of Commerce"}
    assert "Rajputs, Nobility. Podaj pełną nazwę." in await scene.refused("game_estate_privilege_grant", estate="szlachta", **wanted)
    assert "(estate: Nobility)" in await scene.refused("game_estate_privilege_grant", estate="Nobility", **wanted)
    assert "Nie mam świeżego odczytu" in await scene.refused("game_estate_privilege_grant", estate="Vaishyas", **wanted)
    assert "Rajputs" in (await scene.plan("game_estate_privilege_grant", estate="Rajput", **wanted)).line_pl


async def test_an_estate_renamed_by_the_game_does_not_block_the_next_change() -> None:
    scene = Scene(mil="60")
    await scene.read("game_estate_privileges", estate="mieszczanie")
    call = await scene.plan("game_estate_privilege_grant", estate="mieszczanie", privilege="Land of Commerce")
    scene.game.estates[2]["name"] = "Bourgeoisie"
    assert "nie widzę już stanu Burghers" in text(await scene.bridge.perform(call)) and not scene.game.granted
    await scene.read("game_estate_privileges", estate="mieszczanie")
    call = await scene.plan("game_estate_privilege_grant", estate="mieszczanie", privilege="Land of Commerce")
    assert "Bourgeoisie" in call.line_pl


async def test_an_estate_that_is_gone_is_not_replaced_by_another() -> None:
    scene, call = await proposed("game_estate_privilege_grant")
    scene.game.estates[2]["name"] = "Burghers of Danzig"
    out = await scene.bridge.perform(call)
    assert out.summary == "Coś się zmieniło: nie widzę już stanu Burghers. Niczego nie zrobiłem." and out.changed == "no"


async def test_a_view_that_stays_open_is_a_success_with_a_word_about_it() -> None:
    scene, call = await proposed("game_crown_land")
    scene.game.close_country = lambda: None  # type: ignore[method-assign]
    out = await scene.bridge.perform(call)
    assert not out.is_error and out.summary == "Sprzedałem tytuły. W grze zostało otwarte okno", text(out)


async def test_a_diet_without_its_event_says_so() -> None:
    scene = Scene()
    await scene.read("game_estates")
    call = await scene.plan("game_crown_land", action="summon_diet")
    _nothing_happens(scene)
    out = await scene.bridge.perform(call)
    assert out.changed == "unknown" and out.summary == ("Zwołałem sejmik stanów, ale nie widzę okna z propozycjami. Sprawdź w grze")


async def test_reasons_are_told_in_polish_with_names_the_player_knows() -> None:
    scene, call = await proposed("game_rivals_set")
    scene.bridge._procedures.english_name = {"OUC": "Ouchi", "YMN": "Yamana"}.get
    scene.fake.countries["POL"]["diplomacy"]["rivals"] = ["OUC", "YMN"]
    out = await scene.bridge.perform(call)
    assert out.summary == "Coś się zmieniło: Twoi rywale teraz: Ouchi, Yamana. Niczego nie zrobiłem."

    scene, call = await proposed("game_crown_land")
    scene.game.crown_enabled["sell_titles"] = False
    show = scene.game.view_estates

    def with_tooltip() -> dict[str, Any]:
        view = show()
        actions = next(n for n in view["children"] if n["name"] == "crown_land_interactions")
        actions["children"][0]["children"][0]["_tooltip"] = "This interaction can be used again on 1449.11.11"
        return view

    scene.game.view_estates = with_tooltip  # type: ignore[method-assign]
    out = await scene.bridge.perform(call)
    assert out.summary == "Gra nie pozwala teraz na: sprzedaż tytułów. Najwcześniej 11 listopada 1449. Niczego nie zmieniłem."
    assert "Podpowiedź gry: This interaction can be used again" in text(out)  # whole for the model

    scene, call = await proposed("game_advisor_hire")
    scene.server.state["paused"] = False  # the slow path, with a click on the widget
    scene.fake.refusals["countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[1]/advisor_button"] = ["disabled"] * 9
    out = await scene.bridge.perform(call)
    assert out.summary == ("Nie mogłem kliknąć: miejsce doradcy administracyjnego (jest nieaktywny). Niczego nie zmieniłem. "
                           "Spróbuj jeszcze raz albo zrób to sam w grze.")


# --------------------------------------------------------------------------- Stop

@pytest.mark.parametrize("misses", [0, 1])
@pytest.mark.parametrize("tool", sorted(set(CASES) - {"game_budget_set"}))
async def test_stop_with_our_dialog_open_cancels_it(tool: str, misses: int) -> None:
    """One more click of the player on a dialog left open would run the change after all."""
    scene, call = await proposed(tool)
    scene.game.decline_misses = misses
    task = asyncio.create_task(scene.bridge.perform(call))

    def stop(name: str, args: dict[str, Any]) -> None:
        if scene.dialogs() and not task.cancelling():
            task.cancel()

    scene.server.hook = stop
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not scene.dialogs() and not scene.agreed()
    assert calls_named(scene.fake, "tongs_cancel") == [{}]
    assert scene.clicked[-1].endswith("/DeclineButton")


# --------------------------------------------------------------------------- the run of the game

async def test_reads_of_another_campaign_are_forgotten() -> None:
    scene = Scene()
    await scene.read("game_country_overview")
    await scene.plan("game_budget_set", slider="army_maintenance", percent=50)
    await scene.bridge.status()
    await scene.plan("game_budget_set", slider="army_maintenance", percent=50)  # the same run: still fresh
    scene.server.state["session"] = 2
    await scene.bridge.status()
    assert "game_country_overview" in await scene.refused("game_budget_set", slider="army_maintenance", percent=50)


# --------------------------------------------------------------------------- words

def test_polish_plurals() -> None:
    assert [ducats(n) for n in (1, 2, 5, 12, 22, 25, 15.2)] == [
        "1 dukat", "2 dukaty", "5 dukatów", "12 dukatów", "22 dukaty", "25 dukatów", "15,2 dukata"]
    assert mil_points(1) == "1 punkt wojskowy" and mil_points(42) == "42 punkty wojskowe"


@pytest.mark.parametrize(("cooldown", "said"), [
    ("Cannot be revoked for 10 years!", "nie cofniesz go przez 10 lat"),
    ("Cannot be revoked for 22 years!", "nie cofniesz go przez 22 lata"),
    ("Can't be revoked until 1469.11.11", "nie cofniesz go do 11 listopada 1469"),  # as in the talk log
    ("Can't be revoked until §Y1 January 1455§!.", "nie cofniesz go do 1 stycznia 1455"),
    ("Can't be revoked!", "nie da się go cofnąć"), ("Something new", "gra pisze: „Something new”"),
    ("This estate privilege cannot be revoked.", "nie da się go cofnąć"), ("", ""),
])
def test_how_long_a_privilege_lasts(cooldown: str, said: str) -> None:
    assert _lasts(Privilege(1, "X", "", "", cooldown, "", "", "", "", None, None, True, True)) == said


def test_dates_and_reasons_of_the_game() -> None:
    assert game_date("until 1469.11.11") == game_date("before 11 November 1469.") == (1469, 11, 11)
    assert game_date("Gain 45.20 from coffee") is None and game_date("1444.13.1") is None
    assert date_pl((1445, 8, 1)) == "1 sierpnia 1445"
    facts: list[str] = []
    assert _not_allowed("Nie wolno", "", facts, "").message_pl == "Nie wolno." and facts == []
    refused = _not_allowed("Nie wolno", "Must have 10% Crown Land", facts, "").message_pl
    assert refused == "Nie wolno. Powód zobaczysz w grze, gdy najedziesz na ten przycisk."
    assert facts == ["Podpowiedź gry: Must have 10% Crown Land"]


def test_a_name_counts_only_whole_and_not_inside_a_longer_one() -> None:
    assert says("Do you wish to recruit §YJán Júdycki§!? This", "Jan Judycki")
    assert not says("", "Jan Judycki") and not says("text", "")
    assert not says("recruit Jan Judyckiego", "Jan Judycki")
    names = ["Prussia", "East Prussia"]
    assert says("setting Prussia as a rival", "Prussia", names) and not says("setting East Prussia as", "Prussia", names)


def test_the_price_of_a_general_is_read_from_the_games_words() -> None:
    assert _mil_price("This will cost 50 mil") == 50  # as measured
    assert _mil_price("Are you sure you wish to recruit a General?\n\n This will cost §Y45§!£mil .") == 45
    assert _mil_price("Recruit a General\nThis will cost you 45£mil") == 45
    assert _mil_price("This will cost 50 adm") is None and _mil_price("") is None
