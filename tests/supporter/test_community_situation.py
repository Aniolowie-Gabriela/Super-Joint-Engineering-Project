"""Badacz dostaje prawdziwe pytanie i sytuację gracza, a pamięć nie oddaje rad z innej epoki gry. Bez sieci."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest

from eu4_supporter.agent.loop import Agent, run_in_lanes
from eu4_supporter.community.base import CommunityError
from eu4_supporter.community.cache import CacheEntry
from eu4_supporter.community.harvest import run_harvest
from eu4_supporter.community.prompt import build_follow_up_prompt, build_prompt
from eu4_supporter.community.situation import EARLIER, MAX_READ, MAX_TOTAL, Situation
from eu4_supporter.community.subject import ADVISORS, canonical_question, opening_year, still_valid
from eu4_supporter.community.tools import COMMUNITY_TOOL, CommunityTools
from eu4_supporter.contracts import ToolOutcome, ToolSpec, ToolUse

from tests.supporter.test_agent_consent import proposed
from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn
from tests.supporter.test_community_followup import ThreadResearcher
from tests.supporter.test_community_rag import FakeResearcher, clock, grounded, kb, make_service  # noqa: F401

OVERVIEW = "Stan kraju POR, 1533.9.8:\nKraj: złoto 186, siła robocza 9,412"


# ------------------------------------------------------------------ pytanie dochodzi do badacza bez podmiany

@pytest.mark.parametrize("about", ["ideas", "rival", "ally", "privilege:x", None])
async def test_the_question_is_sent_as_asked(tmp_path, kb, clock, about) -> None:
    researcher = FakeResearcher()
    question = "How to take Stettin early as Brandenburg: claim, allies of Stettin, vassalize or annex?"
    await make_service(tmp_path, kb, clock, researcher).ask(question, "BRA", about=about)
    assert researcher.calls[0]["question"] == question


async def test_advisor_question_keeps_the_players_words_next_to_the_ranking(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    question = "Czy przy 57 dukatach warto brać doradcę za 15?"
    notes = {(await service.ask(question + " x" * 200, "POL", about=f"advisor:{slot}")).note_id for slot in ADVISORS}
    for call, (_group, types) in zip(researcher.calls, ADVISORS.values()):
        sent = call["question"]
        assert question in sent and "Uszereguj" in sent and types[-1].replace("_", " ") in sent and len(sent) <= 500
    assert len(notes) == 3   # tytuł notatki jest ucinany: trzy miejsca doradców to dalej trzy notatki


# ------------------------------------------------------------------ sytuacja

def test_situation_is_the_last_overview_and_this_answers_reads() -> None:
    known = Situation()
    known.new_turn("1533.9.8")
    known.add("game_country_overview", {}, "Stan kraju POR, 1533.9.1:\nstary")
    known.add("game_country_overview", {}, OVERVIEW)
    known.add("game_ui_read", {"selector": "countryideasview"}, "Exploration Ideas")
    known.add("tongs_country", {"tag": "CAS"}, "CAS stary")
    known.add("tongs_country", {"tag": "CAS"}, "CAS nowy")
    known.add("game_file_read", {"path": "x"}, "treść pliku gry")
    known.add("knowledge_search", {"query": "x"}, "notatka")
    text = known.text("POR")
    assert text.startswith("Data w grze: 1533.9.8\n\n" + OVERVIEW) and "Exploration Ideas" in text and "CAS nowy" in text
    assert not any(gone in text for gone in ("stary", "treść pliku", "notatka"))
    known.new_turn("1534.1.1")
    assert known.text("por") == "Data w grze: 1534.1.1\n\n" + EARLIER + OVERVIEW and known.year_for("POR") == 1534
    assert OVERVIEW not in known.text("CAS")   # gracz przeszedł do innego kraju
    known.new_turn("1580.1.1")
    assert known.text("POR") == "Data w grze: 1580.1.1"   # przegląd sprzed 47 lat to nie jest stan teraz
    known.add("game_country_overview", {}, "Stan kraju POR:\nbez daty")
    assert "bez daty" in known.text("POR") and "bez daty" not in known.text("CAS")
    known.new_turn("1534.1.1")
    known.add("tongs_units", {"tag": "CAS"}, "24 regimenty")
    assert "24 regimenty" in known.text("POR")
    known.new_conversation()
    assert OVERVIEW not in known.text("POR")


def test_situation_has_a_limit_and_the_newest_reads_win() -> None:
    known = Situation()
    known.add("game_country_overview", {}, OVERVIEW)
    for number in range(6):
        known.add("game_ui_read", {"selector": str(number)}, f"okno {number}\n" + "linia tekstu\n" * 1000)
    text = known.text()
    assert len(text) <= MAX_TOTAL + 40 and OVERVIEW in text and "okno 5" in text and "okno 0" not in text
    assert text.count("linia tekstu") * 13 <= MAX_TOTAL and MAX_READ < MAX_TOTAL


@pytest.mark.parametrize("date, year", [("1444.11.11", 1444), (None, None), ("", None), ("---", None)])
def test_year_comes_from_the_game_date(date, year) -> None:
    known = Situation()
    known.new_turn(date)
    assert known.year_for() == year


def test_when_the_game_is_silent_the_year_comes_from_the_overview_that_is_sent() -> None:
    known = Situation()
    known.new_turn("1533.9.8")
    known.add("game_country_overview", {}, OVERVIEW)
    known.new_turn(None)
    assert OVERVIEW in known.text("POR") and known.year_for("POR") == 1533
    assert OVERVIEW not in known.text("CAS") and known.year_for("CAS") is None


def test_prompts_carry_the_state_only_when_there_is_one() -> None:
    assert OVERVIEW in build_prompt("q", situation=OVERVIEW) and "Game state, read" not in build_prompt("q")
    for context in (None, "wcześniej"):
        assert OVERVIEW in build_follow_up_prompt("q", context=context, situation=OVERVIEW)


async def test_tool_sends_the_state_with_questions_and_follow_ups(tmp_path, kb, clock) -> None:
    class Remembering(ThreadResearcher):
        seen: list[str] = []

        async def research(self, question, **known):
            self.seen.append(known["situation"])
            return await super().research(question, country_tag=known["country_tag"])

        async def follow_up(self, question, **known):
            self.seen.append(known["situation"])
            return await super().follow_up(question, **known)

    researcher = Remembering()
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    tools.situation.new_turn("1533.9.8")
    tools.situation.add("game_country_overview", {}, OVERVIEW)
    first = await tools.call(COMMUNITY_TOOL, {"question": "Trzecia grupa idei?", "country_tag": "POR"})
    found = first.content[0]["text"].partition("[badanie ")[2].partition("]")[0]
    await tools.call(COMMUNITY_TOOL, {"question": "A Quantity?", "follow_up_of": found})
    assert researcher.seen == ["Data w grze: 1533.9.8\n\n" + OVERVIEW] * 2


# ------------------------------------------------------------------ pamięć zna rok gry

@pytest.mark.parametrize("asked_in, year, valid", [
    (1444, 1454, True), (1444, 1455, False), (1533, 1444, False), (None, 1700, True), (1533, None, True),
])
def test_advice_is_valid_for_ten_years_of_the_game(asked_in, year, valid) -> None:
    assert still_valid(asked_in, year) is valid


async def test_third_idea_group_is_not_answered_with_the_opening(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(grounded("- Najpierw Exploration."), grounded("- Trzecia: Quantity."))
    service = make_service(tmp_path, kb, clock, researcher)
    question = "Jaką grupę idei wybrać teraz jako Portugalia?"
    await service.ask(question, "POR", game_year=1444)
    later = await service.ask(question, "POR", game_year=1533)
    assert later.origin == "fresh" and "Quantity" in later.text and later.note_id
    # nowa kampania i powrót do starej: obie rady dalej są w pamięci
    assert "Exploration" in (await service.ask(question, "POR", game_year=1446)).text
    assert "Quantity" in (await service.ask(question, "POR", game_year=1540)).text and len(researcher.calls) == 2
    titles = [n.title for n in kb.search("Portugalia grupa idei", tag="POR", include_stale=True) for n in [n.note]]
    assert any("(POR, 1444)" in x for x in titles) and any("(POR, 1533)" in x for x in titles)
    assert "Gracz pytał w 1533 roku gry" in kb.get(later.note_id).body


@pytest.mark.parametrize("about", ["ideas", None])
async def test_opening_advice_collected_earlier_stays_in_the_opening(tmp_path, kb, clock, about) -> None:
    """Zapisy sprzed roku w pamięci: ogólne pytania o idee, rywali i sojusze dotyczyły startu."""
    question = canonical_question("ideas", "Portugalia")
    service = make_service(tmp_path, kb, clock)
    line = service.cache.put(question, "POR", "1.37.5", grounded("- Najpierw Exploration."), game_year=1444).to_json()
    service.cache.path.write_text(line.replace('"game_year": 1444, ', "").replace("|1444", ""), encoding="utf-8")
    assert "Exploration" in (await service.ask(question, "POR", about=about, game_year=1446)).text
    assert (await service.ask(question, "POR", about=about, game_year=1533)).origin == "fresh"
    assert opening_year(question) == opening_year("Poland rivals and alliances in the early game") == 1444
    assert opening_year("Jakie idee po Exploration?") is None


async def test_harvest_collects_the_opening_even_after_a_late_game(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    question = canonical_question("ideas", "Polska")
    await service.ask(question, "POL", game_year=1650)
    assert (await run_harvest(service, "POL", ["idee"], max_searches=40)).asked == 1
    assert (await service.ask(question, "POL", game_year=1444)).from_memory and len(researcher.calls) == 2


async def test_nothing_found_is_paid_once_and_never_hides_real_advice(tmp_path, kb, clock) -> None:
    nothing = CommunityError("empty", "BRAK", provider="openai", usage={"searches": 2}, conclusive=True)
    for about in ("privilege:x", None):
        researcher = FakeResearcher(nothing, grounded("- Bierz."), nothing)
        service = make_service(tmp_path / str(about), kb, clock, researcher)
        question = f"Czy brać {about} w tej sytuacji?"
        for year in (1533, 1533, 1534):
            assert (await service.ask(question, "POR", about=about, game_year=year)).is_error
        assert len(researcher.calls) == 1
        assert not (await service.ask(question, "POR", about=about, game_year=1444)).is_error
        assert (await service.ask(question, "POR", about=about, game_year=1444, force_fresh=True)).is_error
        assert "Bierz" in (await service.ask(question, "POR", about=about, game_year=1444)).text


async def test_same_words_and_similar_notes_from_another_age_are_asked_again(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    question = "Jak przygotować Polskę do wojny z Osmanami?"
    await service.ask(question, "POL", game_year=1460)
    assert (await service.ask(question, "POL", game_year=1465)).from_memory
    assert (await service.ask(question, "POL", game_year=1570)).origin == "fresh"
    assert (await service.ask("Jak przygotować Polskę do wojny z Osmanami, krótko?", "POL",
                              game_year=1700)).origin == "fresh"


def test_year_survives_the_file_and_old_lines_still_load(tmp_path, kb, clock) -> None:
    cache = make_service(tmp_path, kb, clock).cache
    entry = cache.put("q", "POL", "1.37.5", grounded(), game_year=1533)
    line = entry.to_json()
    assert CacheEntry.from_json(line).game_year == 1533
    assert CacheEntry.from_json(line.replace('"game_year": 1533, ', "")).game_year is None
    assert entry.about is None and cache.put("q", "POL", "1.37.5", grounded(), about="advisor:adm", game_year=1533).about == "advisor:adm"


# ------------------------------------------------------------------ kolejność: najpierw stan gry

async def test_search_waits_for_the_game_reads_of_the_same_step() -> None:
    import asyncio
    done: list[str] = []

    async def run(use: ToolUse) -> dict:
        await asyncio.sleep(0.03 if use.name.startswith("game_") else 0)
        done.append(use.name)
        return {"id": use.id}

    uses = [ToolUse("1", COMMUNITY_TOOL, {}), ToolUse("2", "knowledge_search", {}),
            ToolUse("3", "game_country_overview", {}), ToolUse("4", "game_alerts", {})]
    results = await run_in_lanes(uses, run)
    assert [r["id"] for r in results] == ["1", "2", "3", "4"] and done[-2:] == [COMMUNITY_TOOL, "knowledge_search"]
    done.clear()
    await asyncio.wait_for(run_in_lanes(uses[:2], run), 1)   # bez odczytów gry nie ma na co czekać
    assert done == [COMMUNITY_TOOL, "knowledge_search"]


async def test_without_a_tag_the_advice_belongs_to_the_players_country(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    for tag in ("POR", "POL"):
        tools.new_conversation()
        tools.situation.new_turn("1446.5.1", tag)
        await tools.call(COMMUNITY_TOOL, {"question": "Jaką pierwszą grupę idei wziąć?"})
    assert [c["tag"] for c in researcher.calls] == ["POR", "POL"]


async def test_the_same_description_with_another_decision_is_another_question(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    state = "Portugalia ma skończone Exploration i Expansion, sojusz z Anglią, rywala Kastylię, stany lojalne: "
    decisions = [("jaką grupę idei wziąć?", None), ("kogo zaatakować najpierw?", None), ("którą misję robić najpierw?", None),
                 ("jakiego doradcę wojskowego wziąć?", "advisor:mil"), ("nadać Strong Duchies?", "privilege:a"),
                 ("nadać Religious State?", "privilege:b")]
    answers = [await service.ask(state + words, "POR", about=about, game_year=1450) for words, about in decisions]
    assert [a.origin for a in answers] == ["fresh"] * 6
    assert len({a.note_id for a in answers}) == 6   # tytuł notatki jest ucinany, a mimo to każda rada zostaje


async def test_the_newest_advice_wins_over_a_rejected_one(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(grounded("- ODRZUCONA: Zakon, Moskwa, Dania, Czechy, Austria."), grounded("- NOWA: Węgry."))
    service = make_service(tmp_path, kb, clock, researcher)
    await service.ask("Kogo wybrać na rywali grając Polską?", "POL", game_year=1444)
    clock.now += timedelta(minutes=5)
    await service.ask("Kogo wybrać na rywali grając Polską?", "POL", game_year=1450, force_fresh=True)
    assert "NOWA" in (await service.ask("Jakich rywali wybrać jako Polska?", "POL", game_year=1450)).text


async def test_nothing_found_never_hides_advice(tmp_path, kb, clock) -> None:
    nothing = CommunityError("empty", "BRAK", provider="openai", usage={"searches": 1}, conclusive=True)
    researcher = FakeResearcher(nothing, grounded("- RADA O A."), grounded("- RADA OGÓLNA."), nothing)
    service = make_service(tmp_path, kb, clock, researcher)
    vague, plain = "Czy warto nadać ten przywilej?", "Czy nadać szlachcie Złotą Wolność?"
    assert (await service.ask(vague, "POL", game_year=1450)).is_error
    assert "RADA O A" in (await service.ask(vague, "POL", about="privilege:a", game_year=1450)).text
    await service.ask(plain, "POL", game_year=1450)
    assert (await service.ask("Ile lojalności kosztuje cofnięcie?", "POL", about="privilege:b", game_year=1450)).is_error
    assert "RADA OGÓLNA" in (await service.ask(plain, "POL", about="privilege:b", game_year=1450)).text
    assert len(researcher.calls) == 4


async def test_follow_up_keeps_the_country_of_its_question(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher(grounded("- Francja: Burgundia."), grounded("- Dziedzictwo."))
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    tools.situation.new_turn("1450.1.1", "POL")
    answer = await tools.call(COMMUNITY_TOOL, {"question": "Jak Francja rozbija Burgundię?", "country_tag": "FRA"})
    root = re.search(r"r-[0-9a-f]{4}", str(answer.content)).group(0)
    await tools.call(COMMUNITY_TOOL, {"question": "A co z dziedzictwem?", "follow_up_of": root})
    assert researcher.follow_calls[0]["tag"] == "FRA"


async def test_agent_hands_over_what_it_read_in_the_same_step(tmp_path, kb, clock) -> None:
    class Bridge(FakeBridge):
        async def tool_specs(self) -> list[ToolSpec]:
            return [ToolSpec("game_country_overview", "stan", {"type": "object", "properties": {}}, "read")]

        async def call(self, name, args) -> ToolOutcome:
            return ToolOutcome([{"type": "text", "text": "Stan kraju POL, 1444.11.11:\nzłoto 50"}])

    researcher = FakeResearcher()
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    ask = ToolUse("1", COMMUNITY_TOOL, {"question": "Od czego zacząć?", "country_tag": "POL"})
    model = FakeModel([tool_turn(ask, ToolUse("2", "game_country_overview", {})), text_turn("Zacznij od sojuszu.")])
    await Agent(Bridge(), model, lambda e: None, clock=lambda: NOW, community=tools).ask(1, "Od czego zacząć?")
    assert researcher.calls[0]["situation"].endswith("złoto 50") and tools.situation.year_for("POL") == 1444


async def test_what_the_supporter_changed_is_not_sent_as_the_present_state(tmp_path, kb, clock) -> None:
    tools = CommunityTools(make_service(tmp_path, kb, clock))
    agent, _game, _model, _events = await proposed("hire")
    agent.community = tools
    tools.situation.add("game_country_overview", {}, "Stan kraju POL, 1450.1.1:\nDoradcy: wolne miejsca: ADM")
    await agent.carry_out(2, 1)
    assert "wolne miejsca" not in tools.situation.text("POL")
