"""Notatki dla każdej kampanii: bez stanu jednej gry, z pełnym tytułem i krajem tylko tam, gdzie trzeba."""

from __future__ import annotations

import json

import pytest

from eu4_supporter.community.base import split_note, split_patch
from eu4_supporter.community.prompt import INSTRUCTION
from eu4_supporter.community.tools import COMMUNITY_TOOL, CommunityTools
from eu4_supporter.knowledge import KnowledgeTools
from eu4_supporter.knowledge.general import country_bound, good_title, short_title, without_campaign
from eu4_supporter.knowledge.store import KnowledgeBase, parse_note
from tests.supporter.test_community_rag import FakeResearcher, clock, grounded, kb, make_service  # noqa: F401

ANSWER = """\
- Weź Capgrave'a: za 0,5¤ miesięcznie obniża niepokoje, a masz 9,79¤ nadwyżki.
- Drugi kandydat zjada cały skarbiec.

Notatka: Doradca administracyjny na start: tani obniżający niepokoje
Dotyczy: każdy
- Gdy grożą bunty, tani doradca obniżający niepokoje daje więcej niż drogi doradca podatkowy.
- Pensja nie powinna przekraczać jednej piątej dochodu.
Patch: 1.37"""


def advice(text: str):
    whole, patch = split_patch(text)
    summary, note = split_note(whole)
    result = grounded(summary)
    result.note, result.patch_note = note, patch
    return result


def test_the_researcher_writes_the_answer_and_a_separate_note() -> None:
    result = advice(ANSWER)
    assert "9,79" in result.summary_pl and "Notatka" not in result.summary_pl and result.patch_note == "1.37"
    assert result.note.title.startswith("Doradca administracyjny") and result.note.country == ""
    assert result.note.body.count("\n") == 1 and "Dotyczy" not in result.note.body
    assert split_note("- Sama odpowiedź.") == ("- Sama odpowiedź.", None)
    assert split_note("Notatka: Tytuł\nDotyczy: ENG\n- Rada.")[1].country == "ENG"
    assert split_note("Notatka: Tytuł\n- Rada.")[1].country is None
    assert "Notatka: " in INSTRUCTION and INSTRUCTION.index("Dotyczy: ") < INSTRUCTION.index("The very last line")


async def test_only_the_note_is_remembered(tmp_path, kb, clock) -> None:  # noqa: F811
    service = make_service(tmp_path, kb, clock, FakeResearcher(advice(ANSWER)))
    first = await service.ask("England 1444, 71 dukatów: John Capgrave czy ktoś inny?", "ENG", about="advisor:adm", game_year=1444)
    assert "9,79" in first.text   # na to pytanie odpowiedź ma dotyczyć sytuacji gracza
    note = kb.get(first.note_id)
    assert note.title == "Doradca administracyjny na start: tani obniżający niepokoje (1444)" and note.countries == ()
    later = await service.ask("Którego doradcę wziąć?", "ENG", about="advisor:adm", game_year=1450)
    assert later.origin == "cache" and "jednej piątej dochodu" in later.text
    for stale in ("9,79", "Capgrave", "skarbiec"):
        assert stale not in note.for_model() and stale not in later.text
    assert note.title in KnowledgeTools(kb).index("CAS")   # rada ogólna przydaje się każdemu


async def test_without_a_note_the_program_leaves_the_state_out(tmp_path, kb, clock) -> None:  # noqa: F811
    text = "- Trzymaj 30% ziemi korony.\n- Przy twoich 23 456 rekrutach nie bierz najemników.\n- Dochód 12,4¤ wystarczy."
    service = make_service(tmp_path, kb, clock, FakeResearcher(grounded(text), grounded("- Skarbiec 71,2¤ to za mało.")))
    answer = await service.ask("Co z ziemią korony?", "ENG", situation="Rekruci: 23 456. Ziemia korony: 30%. Złoto: 71,2.")
    assert kb.get(answer.note_id).body == "- Trzymaj 30% ziemi korony."
    # nic ogólnego: odpowiadamy, ale nie ma czego pamiętać
    empty = await service.ask("Brać pożyczkę?", "ENG", situation="Złoto: 71,2.")
    assert not empty.is_error and not empty.note_saved and "71,2" in empty.text
    assert (await service.ask("Brać pożyczkę?", "ENG")).origin == "fresh"


async def test_a_new_title_does_not_replace_advice_about_something_else(tmp_path, kb, clock) -> None:  # noqa: F811
    same = "- x\nNotatka: Sojusze na start\nDotyczy: ENG\n- "
    service = make_service(tmp_path, kb, clock, FakeResearcher(*(advice(same + body) for body in ("Aragonia.", "Austria.", "Kastylia."))))
    first = await service.ask("Kto przeciw Francji?", "ENG")
    second = await service.ask("Kto obroni Irlandię?", "ENG")
    assert [kb.get(a.note_id).title for a in (first, second)] == ["Sojusze na start (ENG)", "Sojusze na start (ENG) (2)"]
    again = await service.ask("Kto przeciw Francji?", "ENG", force_fresh=True)   # to samo pytanie: nowa treść
    assert again.note_id == first.note_id and "Kastylia" in kb.get(first.note_id).body


async def test_advice_already_open_in_this_answer_is_not_repeated(tmp_path, kb, clock) -> None:  # noqa: F811
    service = make_service(tmp_path, kb, clock)
    tools, notes = CommunityTools(service), KnowledgeTools(kb)
    ask = {"question": "Kogo wybrać na rywali?", "country_tag": "POL"}

    async def text() -> str:
        return (await tools.call(COMMUNITY_TOOL, ask, seen=notes.opened)).content[0]["text"]

    assert "Zakon i Moskwa" in await text()
    assert "Zakon i Moskwa" not in (repeated := await text()) and "masz wyżej" in repeated and "[badanie " in repeated
    notes.index("POL")   # następne pytanie
    assert "Zakon i Moskwa" in notes.call("knowledge_open", {"numbers": [1]}).content[0]["text"]
    assert "masz wyżej" in await text()


OLD = """\
---
id: "stara"
title: "Rady graczy (CAS, 1444): Castile 1444 opening in patch 1.37: what are … rivals, allies?"
kind: "strategia"
tags: ["CAS", "spolecznosc"]
sources: [{"title": "x", "url": "https://www.reddit.com/r/eu4/comments/a/"}]
---
- Zerwij rozejm z Granadą 11 listopada 1449; do tego czasu ustaw armię.
- Utrzymuj dobre stosunki z Aragonem.

Zebrane przez OpenAI z wyszukiwaniem (gpt-6-luna); sprawdź w grze. Gracz pytał w 1444 roku gry, w innym czasie rada może nie pasować.
Pytanie: Castile 1444 opening in patch 1.37: what are the most important first actions on day one (rivals, allies)?
"""


def test_old_notes_are_cleaned_when_read(tmp_path) -> None:
    folder = tmp_path / "wiedza"
    folder.mkdir()
    (folder / "stara.md").write_text(OLD, encoding="utf-8")
    (folder / "sama-kampania.md").write_text(OLD.replace('"stara"', '"sama-kampania"').replace("- Utrzymuj dobre stosunki z Aragonem.\n", ""),
                                             encoding="utf-8")
    fact = ('---\ntitle: "Seize Land: co 60 miesięcy"\nkind: "fakt_z_plikow"\ntags: ["CAS", "stany", "z_weryfikacji"]\n'
            'sources: [{"title": "x", "url": "gra:common/estate_crown_land/00_interactions.txt"}]\n---\nCo 60 miesięcy.\n')
    (folder / "seize.md").write_text(fact, encoding="utf-8")
    (folder / "misja.md").write_text(fact.replace("Seize Land", "Misja").replace("common/estate_crown_land/00_interactions", "missions/Castile"),
                                     encoding="utf-8")
    base = KnowledgeBase(folder, seed_dir=None)
    note = base.get("stara")
    assert note.body == "- Utrzymuj dobre stosunki z Aragonem." and note.asked_in == 1444
    assert note.title == "Castile 1444 opening in patch 1.37: what are the most important first actions on day one (CAS, 1444)"
    assert note.question.endswith("(rivals, allies)?") and base.get("sama-kampania") is None
    assert base.get("seize").countries == () and base.get("misja").countries == ("CAS",)


def test_the_file_of_a_new_note_reads_back_the_same(tmp_path, kb) -> None:  # noqa: F811
    note = kb.save(title="Rada", kind="strategia", body="- Przy 0,5 dukata.", tags=["spolecznosc"], confidence="pewne",
                   sources=[{"url": "https://www.reddit.com/r/eu4/comments/a/"}], question="Czy brać?", asked_in=1500).note
    again = parse_note((kb.user_dir / f"{note.id}.md").read_text(encoding="utf-8"), fallback_id="x")
    assert (again.question, again.asked_in, again.body) == ("Czy brać?", 1500, "- Przy 0,5 dukata.")


def test_old_answers_in_the_cache_lose_the_state_too(tmp_path, kb, clock) -> None:  # noqa: F811
    cache = make_service(tmp_path, kb, clock).cache
    for question, text in (("a", "- Ogólna rada.\n- Masz 9,79¤ nadwyżki."), ("b", "- Masz 9,79¤ nadwyżki.")):
        cache.put(question, "ENG", "1.37.5", grounded(text))
    cache._entries = None   # jak po ponownym uruchomieniu
    assert cache.get("a", "ENG", "1.37.5").result.summary_pl == "- Ogólna rada." and cache.get("b", "ENG", "1.37.5") is None


@pytest.mark.parametrize("line, state, general", [
    ("Trzymaj ziemię korony powyżej 30%.", "Ziemia korony: 30%", True),
    ("Seize Land działa co 5 lat.", "Wojna trwa 5 lat", True),
    ("Od roku 1500 kolonizuj.", "Data w grze: 1500.3.1", True),
    ("Start 11 listopada 1444: weź rywali.", "", True),
    ("Rozejm wygasa w lutym 1448.", "", False),
    ("Poczekaj do 1448.2.1.", "", False),
    ("Pensja 4 dukaty to dużo.", "Złoto: 71", True),
    ("Skarbiec 71 dukatów wystarczy.", "Złoto: 71", False),
    ("Autonomia rośnie o 24,6%.", "Ziemia korony: 24,6%", False),
    ("Masz już Espionage, więc weź Influence.", "", False),
    ("Gdy masz Espionage, weź Influence.", "", True),
])
def test_what_belongs_to_one_campaign(line, state, general) -> None:
    assert without_campaign(line, state) == ((line, []) if general else ("", [line]))


def test_titles_are_whole() -> None:
    long = "Castile 1.37: what to do with Portugal early game - ally, royal marriage, rival, leave alone, or later force union?"
    assert short_title("Kogo wybrać na rywali? Mam 1444 rok.") == "Kogo wybrać na rywali?"
    assert short_title(long) == "Castile 1.37: what to do with Portugal early game - ally, royal marriage, rival, leave alone"
    assert short_title("Kogo na rywali? → A co z Litwą?") == "Kogo na rywali? A co z Litwą?"
    assert short_title("Co wybrać? [event:flavor_gbr.1]") == "Co wybrać? [event:flavor_gbr.1]"
    assert all("…" not in short_title("słowo " * n) and len(short_title("słowo " * n)) <= 100 for n in range(1, 60))
    assert good_title("Doradcy na start") and not good_title("Doradcy na…") and not good_title("x" * 90)
    assert not good_title("Skarbiec 71,2 dukata")


def test_facts_from_the_common_folder_hold_for_everyone() -> None:
    assert not country_bound("common/estate_crown_land/00_interactions.txt", "CAS")
    assert country_bound("common/parliament_issues/01_english_parliament_actions.txt", "ENG")
    assert country_bound("events/FlavorGBR.txt", "ENG") and country_bound("missions/Castile.txt", "CAS")


@pytest.mark.parametrize("line", [
    "Kilka miesięcy przed wojną ustaw żołd armii na 100%.", "Autonomia rośnie co miesiąc o 0,1.", "Limit punktów to 999.",
    "Gdy masz już trzech sojuszników, nie dokładaj czwartego.", "Jeśli stan ma już 90% wpływu, nie dawaj mu przywilejów.",
    "Gdy Francja jest twoim rywalem, szukaj sojuszu z Burgundią.",
    "Edykt Encourage Development obniża koszt rozwoju prowincji w tym stanie."])
def test_a_rule_is_not_the_state_of_a_campaign(line: str) -> None:
    state = "Kraj: legitymizacja 100, złoto 71,2.\nBudżet (suwaki, 0% = lewo, 100% = prawo). Autonomia +0,1. Punkty 999."
    assert without_campaign(line, state) == (line, [])


@pytest.mark.parametrize("line", ["Masz już Espionage, więc bierz Influence.", "Burgundia odpada, bo jest twoim rywalem.",
                                  "Austria w tym stanie nie jest jej rywalem.",
                                  "Gdy brakuje dyplomatów, nie zawieraj sojuszu, bo masz już trzech sojuszników.", "Armia ma 23 456 ludzi.", "Wydaj 71 dukatów."])
def test_what_this_player_has_is_still_left_out(line: str) -> None:
    assert without_campaign(line, "siła robocza 23 456, złoto 71")[0] == ""


@pytest.mark.parametrize(("said", "country"), [("CAS (Kastylia)", "CAS"), ("tylko CAS.", "CAS"), ("Kastylia", None), ("CAS, ARA", None),
                                               ("każdy", ""), ("Każdy kraj", ""), ("wszyscy", ""), ("all countries", "")])
def test_only_everyone_makes_the_note_general(said: str, country: str | None) -> None:
    assert split_note(f"- x\nNotatka: Tytuł\nDotyczy: {said}\n- Rada.")[1].country == country


async def test_a_wrong_note_can_be_replaced(tmp_path, kb, clock) -> None:  # noqa: F811
    note = "- x\nNotatka: {}\nDotyczy: CAS\n- {}"
    service = make_service(tmp_path, kb, clock, FakeResearcher(advice(note.format("Rywale Kastylii na start", "Weź Burgundię.")),
                                                               advice(note.format("Kogo wziąć na rywala", "Nie bierz Burgundii."))))
    first = await service.ask("Kogo na rywali?", "CAS")
    second = await service.ask("Kogo na rywali?", "CAS", force_fresh=True)
    assert first.note_id == second.note_id and "Nie bierz" in kb.get(first.note_id).body   # od nowa zapytana, inny tytuł
    long = "Kogo Kastylia powinna wziąć na rywala na początku gry, żeby nie zostać sama przeciw Francji (CAS, 1444)"
    kb.save(title=long, kind="jak_w_grze", body="Źle.", tags=[], sources=[], confidence="do sprawdzenia")
    saved = KnowledgeTools(kb).call("knowledge_save", {"title": long, "kind": "jak_w_grze", "body": "Dobrze.", "tags": [], "confidence": "do sprawdzenia"})
    assert not saved.is_error and kb.find_by_title(long).body == "Dobrze."
