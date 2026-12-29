"""Nazwy stanów: gra nazywa je zależnie od kultury i religii, gracz i model mówią ogólnie."""

from __future__ import annotations

import pytest

from eu4_supporter.game.estates import ASKED, SHOWN, clear_effects, estate_kind, estate_pl, estate_short, meant_estates

FRANCE = ["Clergy", "Nobility", "Bourgeoisie"]
OTTOMANS = ["Ulema", "Ümera", "Merchant Guilds", "Dhimmi", "Janissaries"]
DELHI = ["Ulema", "Mansabdars", "Brahmins", "Jains"]


@pytest.mark.parametrize(("shown", "asked", "found"), [
    (FRANCE, "mieszczanie", "Bourgeoisie"), (FRANCE, "Burghers", "Bourgeoisie"), (FRANCE, "BOURGEOISIE", "Bourgeoisie"),
    (FRANCE, "szlachta", "Nobility"), (FRANCE, "duchowienstwo", "Clergy"),
    (["Clergy", "Szlachta", "Burghers"], "Nobility", "Szlachta"),
    (["Patriarchs", "Boyars", "Burghers", "Cossacks"], "szlachta", "Boyars"),
    (["Patriarchs", "Boyars", "Burghers", "Cossacks"], "Kozacy", "Cossacks"),
    (OTTOMANS, "clergy", "Ulema"), (OTTOMANS, "mieszczanie", "Merchant Guilds"), (OTTOMANS, "dhimmi", "Dhimmi"),
    (["§YUlema§!", "Nobility"], "clergy", "§YUlema§!"),
    (["Goðar"], "duchowieństwo", "Goðar"), (["Brahmins", "Rajputs", "Vaishyas", "Jains"], "mieszczanie", "Vaishyas"),
    (["Brahmins", "Rajputs", "Vaishyas", "Jains"], "szlachta", "Rajputs"),
])
def test_an_estate_is_found_by_its_name_or_its_kind(shown: list[str], asked: str, found: str) -> None:
    assert meant_estates(shown, asked) == [found]


@pytest.mark.parametrize(("shown", "asked"), [
    (FRANCE, "Cossacks"), (FRANCE, ""), (FRANCE, "stany"),
    (FRANCE, "Warriors"),   # a local name of another country's nobility
])
def test_an_estate_the_country_has_not_is_not_guessed(shown: list[str], asked: str) -> None:
    assert meant_estates(shown, asked) == []


def test_a_part_of_a_name_works_like_in_the_other_lists() -> None:
    assert meant_estates(["Brahmins", "Rajputs"], "Rajput") == ["Rajputs"] and meant_estates(OTTOMANS, "guilds") == ["Merchant Guilds"]
    assert meant_estates(["Yangban Scholars", "Yangban Administrators"], "Yangban") == ["Yangban Scholars", "Yangban Administrators"]


def test_two_estates_of_a_kind_are_both_named() -> None:
    assert meant_estates(DELHI, "clergy") == ["Ulema", "Brahmins"]
    assert meant_estates(DELHI, "Brahmins") == ["Brahmins"]
    assert [estate_short(name, DELHI) for name in DELHI] == ["Ulema", "szlachta", "Brahmins", "Jains"]


def test_the_exact_name_wins_over_the_kind() -> None:
    assert meant_estates(["Brahmins", "Clergy"], "Clergy") == ["Clergy"]


def test_every_name_has_one_kind_and_a_polish_label() -> None:
    names = [name for shown in SHOWN.values() for name in shown]
    assert len(names) == len(set(names)) and set(ASKED) == set(SHOWN)
    assert all(estate_kind(name) == kind for kind, shown in SHOWN.items() for name in shown)
    assert estate_pl("Merchant Guilds") == "Merchant Guilds (mieszczanie)"
    assert estate_pl("Szlachta") == "Szlachta" and estate_pl("Janissaries") == "Janissaries"


def test_only_the_misleading_line_is_replaced() -> None:
    line = "Does not lose Crown Land Share from developing provinces"
    assert clear_effects(f"Local Tax: +5%; {line}; Governing Capacity: +100") == (
        "Local Tax: +5%; ten stan nie traci swojej ziemi, gdy rozbudowujesz prowincje (korona zwykle wtedy zyskuje "
        "ziemię, a nie traci); Governing Capacity: +100")
    assert clear_effects("Crown Land: +5%") == "Crown Land: +5%"
