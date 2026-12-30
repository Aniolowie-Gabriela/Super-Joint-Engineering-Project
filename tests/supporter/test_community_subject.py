"""Pamięć rad po rzeczy z gry: inne słowa, ta sama rzecz, zero płatnych pytań. Bez sieci."""

from __future__ import annotations

from datetime import timedelta

import pytest

from eu4_supporter.community.base import CommunityError
from eu4_supporter.community.harvest import run_harvest
from eu4_supporter.community.subject import ADVISORS, canonical_about, canonical_question
from eu4_supporter.community.tools import COMMUNITY_SPEC, COMMUNITY_TOOL, CommunityTools
from eu4_supporter.agent.loop import schema_problem

from tests.supporter.test_community_followup import ThreadResearcher
from tests.supporter.test_community_rag import FakeResearcher, clock, grounded, kb, make_service  # noqa: F401


@pytest.mark.parametrize("raw, expected", [
    ("event:flavor_pol.5", "event:flavor_pol.5"), (" Event: Flavor_POL.5 ", "event:flavor_pol.5"),
    ("advisor:statesman", "advisor:dip"), ("advisor:Natural Scientist", "advisor:adm"), ("advisor:mil", "advisor:mil"),
    ("ideas", None), ("rival", None), ("ally", None),   # tematy, a nie jedna rzecz: pamięć po treści pytania
    ("event", None), ("advisor:kucharz", None), ("cokolwiek:x", None), ("", None), (None, None),
])
def test_one_spelling_per_thing(raw, expected) -> None:
    assert canonical_about(raw) == expected


async def test_event_is_remembered_whatever_the_wording(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    wordings = ["Wydarzenie „Statut nieszawski”: nadać przywilej czy odmówić?",
                "Co wybrać w evencie Nieszawa, mam mało stabilności", "Statute of Nieszawa event best option"]
    origins = [(await service.ask(q, "POL", about="event:flavor_pol.5")).origin for q in wordings]
    assert origins == ["fresh", "cache", "cache"] and len(researcher.calls) == 1
    # inne wydarzenie, choć pytanie brzmi tak samo, i inny kraj: osobne odpowiedzi
    assert (await service.ask(wordings[0], "FRA", about="event:flavor_pol.5")).origin == "fresh"
    assert (await service.ask("Co wybrać w evencie Nieszawa, mam dużo stabilności", "POL",
                              about="event:flavor_pol.6")).origin == "fresh"


async def test_the_same_words_about_two_events_are_two_answers(tmp_path, kb, clock) -> None:
    first, second = grounded("- Nadaj przywilej."), grounded("- Odmów szlachcie.")
    service = make_service(tmp_path, kb, clock, FakeResearcher(first, second, grounded("- Bez wskazania.")))
    question = "Co wybrać w tym wydarzeniu?"
    await service.ask(question, "POL", about="event:a.1")
    other = await service.ask(question, "POL", about="event:b.2")
    assert other.origin == "fresh" and "Odmów szlachcie" in other.text
    # bez wskazania wydarzenia też nie wolno oddać rady o którymś z poprzednich
    assert (await service.ask(question, "POL")).origin == "fresh"
    assert "Nadaj przywilej" in (await service.ask(question, "POL", about="event:a.1")).text


async def test_follow_ups_of_two_events_are_not_mixed_up(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    for about in ("event:a.1", "event:b.2"):
        root = await service.ask("Co wybrać?", "POL", about=about)
        for _ in range(2):  # drugi raz z pamięci
            assert not (await service.follow_up("A gdy mam mało stabilności?", root.research_id)).is_error
    assert len(researcher.follow_calls) == 2


async def test_similar_note_about_another_event_is_not_reused(tmp_path, kb, clock) -> None:
    service = make_service(tmp_path, kb, clock)
    question = "Wydarzenie szlachta żąda przywilejów: zgodzić się czy odmówić?"
    await service.ask(question, "POL", about="event:estate_nobles.1")
    again = await service.ask(question + " Krótko.", "POL", about="event:estate_nobles.2")
    assert again.origin == "fresh"


async def test_any_three_advisors_share_one_ranking(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    await service.ask("Statesman czy trader?", "POL", about="advisor:statesman")
    sent = researcher.calls[0]["question"]
    assert "Polska" in sent and all(name.replace("_", " ") in sent for name in ADVISORS["dip"][1])
    assert (await service.ask("Diplomat, navigator czy spymaster?", "POL", about="advisor:diplomat")).origin == "cache"
    assert (await service.ask("Filozof czy mincerz?", "POL", about="advisor:adm")).origin == "fresh"
    assert len(researcher.calls) == 2


async def test_known_answer_gets_linked_to_the_thing(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    await service.ask("Czy nadać szlachcie przywilej Złota Wolność?", "POL")
    assert (await service.ask("Czy nadać szlachcie przywilej Złota Wolność?", "POL", about="privilege:gl")).origin == "cache"
    hit = await service.ask("Brać to teraz czy poczekać?", "POL", about="privilege:gl")
    assert hit.origin == "cache" and "Zapisana jako „Czy nadać szlachcie" in hit.text and len(researcher.calls) == 1


async def test_ranking_from_before_things_is_linked_too(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    await service.ask(canonical_question("advisor:dip", "Polska"), "POL")
    for words in ("Statesman czy trader?", "Diplomat?"):
        assert (await service.ask(words, "POL", about="advisor:dip")).origin == "cache"
    assert len(researcher.calls) == 1


async def test_the_same_words_about_two_privileges_are_two_answers(tmp_path, kb, clock) -> None:
    service = make_service(tmp_path, kb, clock, FakeResearcher(grounded("- Tak."), grounded("- Nie.")))
    await service.ask("Czy warto nadać ten przywilej?", "POL", about="privilege:a")
    other = await service.ask("Czy warto nadać ten przywilej?", "POL", about="privilege:b")
    assert other.origin == "fresh" and "- Nie." in other.text


async def test_topics_do_not_answer_each_other(tmp_path, kb, clock) -> None:
    """„Jak zdobyć Szczecin?” i „z kim sojusz?” miały jedno miejsce w pamięci: rada (albo brak rady) na
    wąskie pytanie wracała przy każdym następnym o sojusze."""
    empty = CommunityError("empty", "BRAK", provider="openai", usage={"searches": 2}, conclusive=True)
    researcher = FakeResearcher(empty, grounded("- Sojusz z Austrią."))
    service = make_service(tmp_path, kb, clock, researcher)
    narrow = "Jak wcześnie zdobyć Szczecin: roszczenie, wasal czy aneksja?"
    assert (await service.ask(narrow, "BRA", about="ally", game_year=1445)).is_error
    general = await service.ask("Z kim zawrzeć sojusz jako Brandenburgia?", "BRA", about="ally", game_year=1446)
    assert general.origin == "fresh" and "Austrią" in general.text
    assert (await service.ask(narrow, "BRA", about="ally", game_year=1446)).is_error   # to samo pytanie: miesiąc spokoju
    assert len(researcher.calls) == 2


async def test_nothing_found_is_remembered_for_a_month(tmp_path, kb, clock) -> None:
    empty = CommunityError("empty", "BRAK", provider="openai", usage={"searches": 2}, conclusive=True)
    researcher = FakeResearcher(empty, empty, grounded())
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    args = {"question": "Wędrowny kuglarz: przyjąć?", "country_tag": "POL", "about": "event:minor.7"}
    for question in (args["question"], "Kuglarz, co wybrać?"):
        outcome = await tools.call(COMMUNITY_TOOL, {**args, "question": question})
        assert not outcome.is_error and "Oceń sam" in outcome.content[0]["text"]
    assert len(researcher.calls) == 1
    clock.now += timedelta(days=31)
    await tools.call(COMMUNITY_TOOL, args)
    assert len(researcher.calls) == 2
    await tools.call(COMMUNITY_TOOL, {**args, "force_fresh": True})
    assert "Zakon i Moskwa" in (await tools.call(COMMUNITY_TOOL, args)).content[0]["text"]


@pytest.mark.parametrize("error", [
    CommunityError("empty", "ucięte", provider="openai", usage={"searches": 2}),
    CommunityError("network", "brak sieci", provider="openai"),
])
async def test_failures_are_not_remembered_as_nothing_found(tmp_path, kb, clock, error) -> None:
    researcher = FakeResearcher(error, grounded())
    service = make_service(tmp_path, kb, clock, researcher)
    assert (await service.ask("Kuglarz: przyjąć?", "POL", about="event:minor.7")).is_error
    assert (await service.ask("Kuglarz: przyjąć?", "POL", about="event:minor.7")).origin == "fresh"


async def test_harvested_advice_answers_questions_from_the_game(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    report = await run_harvest(service, "POL", ["doradcy", "idee"], max_searches=40)
    assert report.asked == len(researcher.calls) == 4
    for about in ("advisor:commandant", "advisor:trader", "advisor:artist"):
        assert (await service.ask("Którego wziąć?", "POL", about=about)).from_memory, about
    assert (await service.ask("Jakie grupy idei wybrać jako Polska?", "POL", game_year=1444)).from_memory
    assert len(researcher.calls) == 4


def test_country_without_a_name_still_gets_a_sensible_question() -> None:
    assert "przeciętny kraj" in canonical_question("ideas", None)
    assert canonical_question("event:flavor_pol.5", "Polska") is None and canonical_question(None, "Polska") is None


def test_schema_takes_every_thing_named_in_the_description() -> None:
    for about in ("event:flavor_pol.5", "advisor:adm", "privilege:estate_nobles_x"):
        assert schema_problem({"question": "x", "about": about}, COMMUNITY_SPEC.input_schema) is None
        assert canonical_about(about) is not None
    assert schema_problem({"question": "x", "about": "event flavor"}, COMMUNITY_SPEC.input_schema)


def test_a_parliament_is_the_sejm_and_the_diet_belongs_to_the_estates() -> None:
    from eu4_supporter.community.cache import detect_topics
    assert detect_topics("Jaka debata w parlamencie?") == detect_topics("Which parliament debate?") == ["sejm"]
    assert detect_topics("Zwołać sejmik stanów?") == detect_topics("Summon the diet?") == ["stany"]
