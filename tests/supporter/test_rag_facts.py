"""Fakty kraju dla ewaluatora warunków z wyniku game_country_overview (eu4_supporter.rag.facts)."""

from __future__ import annotations

from typing import Any

from eu4_supporter.contracts import ToolOutcome
from eu4_supporter.rag.facts import ESTATE_KEYS, facts_from_overview, merge_facts
from tests.supporter.test_procedures import text
from tests.supporter.test_procedures_setup import Game, SetupTongs, run_procs

# Wynik overview w formacie CountrySetup.overview (jak w test_overview_reports_everything_and_closes).
OVERVIEW = """Stan kraju POL, 1445.1.1:
Kraj: złoto 46, siła robocza 9,140, stabilność +1, prestiż +6, legitymizacja 100, korupcja 1; punkty ADM 50 / DIP 48 / MIL 48; dyplomaci 2/3, kupcy 0/2.
Alerty (2): Za mało rywali; Masz wolne miejsce na doradcę.
Rywale: DAN (Dania); wolne miejsca: 2 z 3.
Doradcy: wolne miejsca: DIP, MIL (zajęte — ADM: Jan Judycki).
Sejm: brak debaty; za mało miejsc w Sejmie.
Stany: Clergy (duchowieństwo): lojalność 49%, wpływ 18%, przywileje 0 / 6; Szlachta: lojalność 50%, wpływ 56%, przywileje 1 / 6; Burghers (mieszczanie): lojalność 49%, wpływ 14%, przywileje 0 / 6.
Ziemie korony: 30%; akcje: sprzedaż tytułów (dostępna), zwołanie sejmiku stanów (dostępna).
Budżet (suwaki, 0% = lewo, 100% = prawo): Root Out Corruption 10%, Army Maintenance 100%.
Generałowie: Army: 0/2; rekrutacja generała (50 MIL): niedostępna.
Wydarzenia: brak."""


def test_overview_text_maps_to_evaluator_keys() -> None:
    facts = facts_from_overview(OVERVIEW)
    assert facts == {
        "tag": "POL", "ai": False, "year": 1445,
        "treasury": [45.0, 47.0], "manpower": [9.139, 9.141], "stability": 1, "prestige": [5.0, 7.0],
        "legitimacy": [99.0, 101.0], "legitimacy_equivalent": [99.0, 101.0], "corruption": [0.0, 2.0],
        "adm_power": 50, "dip_power": 48, "mil_power": 48, "num_of_diplomats": 3, "num_of_merchants": 2,
        "rivals": ["DAN"], "has_adm_advisor": True, "has_dip_advisor": False, "has_mil_advisor": False,
        "estates": ["estate_church", "estate_nobles", "estate_burghers"],
        "estate_loyalty": {"estate_church": [48.0, 50.0], "estate_nobles": [49.0, 51.0],
                           "estate_burghers": [48.0, 50.0]},
        "estate_influence": {"estate_church": [17.0, 19.0], "estate_nobles": [55.0, 57.0],
                             "estate_burghers": [13.0, 15.0]},
        "num_of_estate_privileges": {"estate_church": 0, "estate_nobles": 1, "estate_burghers": 0},
        "crown_land_share": [29.0, 31.0],
    }


def test_negative_and_rounded_readings() -> None:
    facts = facts_from_overview("Stan kraju CAS:\nKraj: złoto -12.5, siła robocza 35.2k, stabilność -2, prestiż −15, "
                                "tradycja republikańska 45.5; punkty ADM 1.2k / DIP 999 / MIL 0.")
    assert facts["tag"] == "CAS" and "year" not in facts
    assert facts["treasury"] == [-12.6, -12.4] and facts["stability"] == -2 and facts["prestige"] == [-16.0, -14.0]
    assert facts["manpower"] == [35.1, 35.3]  # 35.2k ludzi = 35.2 tys. (jednostka skryptów)
    assert facts["republican_tradition"] == facts["legitimacy_equivalent"] == [45.4, 45.6]
    assert "legitimacy" not in facts
    assert facts["adm_power"] == [1100.0, 1300.0] and facts["dip_power"] == 999 and facts["mil_power"] == 0


def test_unread_parts_are_left_unknown() -> None:
    facts = facts_from_overview("Stan kraju ?:\nKraj: nie odczytałem paska u góry.\nAlerty: brak.\n"
                                "Rywale: nie odczytałem.\nNie odczytałem: widok kraju (brak)\nWydarzenia: brak.")
    assert facts == {}
    assert facts_from_overview("") == {} and facts_from_overview(None) == {}


def test_rivals_none_advisors_all_free_and_unknown_estate() -> None:
    facts = facts_from_overview("Rywale: brak; wolne miejsca: 3 z 3.\nDoradcy: wolne miejsca: ADM, DIP, MIL.\n"
                                "Stany: Clergy: lojalność ?, wpływ 20%, przywileje 2 / 6; Moon People: lojalność 10%, "
                                "wpływ 5%, przywileje 0 / 6.")
    assert facts["rivals"] == []
    assert facts["has_adm_advisor"] is facts["has_dip_advisor"] is facts["has_mil_advisor"] is False
    assert "estates" not in facts  # jeden stan nierozpoznany: lista stanów nie jest pewna
    assert facts["estate_influence"] == {"estate_church": [19.0, 21.0]}
    assert "estate_loyalty" not in facts and facts["num_of_estate_privileges"] == {"estate_church": 2}


def test_tool_outcome_blocks_and_topbar_widgets() -> None:
    outcome = ToolOutcome(content=[{"type": "text", "text": OVERVIEW}], summary="Sprawdziłem stan kraju")
    assert facts_from_overview(outcome) == facts_from_overview(OVERVIEW)
    assert facts_from_overview(outcome.content) == facts_from_overview({"content": outcome.content})
    widgets: dict[str, Any] = {"text_gold": "46", "text_stability": "+0", "text_ADM": "50",
                               "text_leg": ("100", False), "text_dev": ("80", True), "text_diplomats": "1/2"}
    assert facts_from_overview(widgets) == {"treasury": [45.0, 47.0], "stability": 0, "adm_power": 50,
                                            "devotion": [79.0, 81.0], "legitimacy_equivalent": [79.0, 81.0],
                                            "num_of_diplomats": 2}


def test_estate_names_cover_custom_names() -> None:
    assert ESTATE_KEYS["szlachta"] == ESTATE_KEYS["nobility"] == "estate_nobles"
    assert ESTATE_KEYS["ulema"] == "estate_church" and ESTATE_KEYS["tribes"] == "estate_nomadic_tribes"
    assert "brahmins" not in ESTATE_KEYS  # niejednoznaczne w grze


def test_merge_facts_later_wins_skips_none_and_merges_nested() -> None:
    merged = merge_facts({"tag": "POL", "stability": 1, "estate_loyalty": {"estate_church": 40}},
                         None, {"stability": None, "adm_tech": 10, "estate_loyalty": {"estate_nobles": 55}},
                         {"tag": "PLC", "estate_loyalty": {"estate_church": 60, "estate_burghers": None}})
    assert merged == {"tag": "PLC", "stability": 1, "adm_tech": 10,
                      "estate_loyalty": {"estate_church": 60, "estate_nobles": 55}}
    assert merge_facts() == {}


async def test_real_overview_output_of_the_fake_game() -> None:
    """Na atrapie gry: to, co naprawdę pisze game_country_overview, daje fakty ewaluatora."""
    fake = SetupTongs()
    Game(fake)
    fake.countries["POL"]["diplomacy"]["rivals"] = ["DAN"]
    out = await run_procs(fake).call("game_country_overview", {})
    assert not out.is_error, text(out)
    facts = facts_from_overview(out)
    assert facts["tag"] == "POL" and facts["year"] == 1445 and facts["ai"] is False
    assert facts["stability"] == 0 and facts["adm_power"] == 50 and facts["mil_power"] == 48
    assert facts["treasury"] == [45.0, 47.0] and facts["legitimacy"] == [99.0, 101.0]
    assert "republican_tradition" not in facts  # text_rep niewidoczny
    assert facts["rivals"] == ["DAN"] and facts["has_adm_advisor"] is True and facts["has_dip_advisor"] is False
    assert facts["estates"] == ["estate_church", "estate_nobles", "estate_burghers"]
    assert facts["num_of_estate_privileges"] == {"estate_church": 0, "estate_nobles": 1, "estate_burghers": 0}
    assert facts["crown_land_share"] == [29.0, 31.0]
