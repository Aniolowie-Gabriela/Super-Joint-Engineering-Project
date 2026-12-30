"""Fakty, stan kampanii i porady sprawdza się osobno: w plikach gry, w bieżącej grze i po źródłach z ocenami."""

from __future__ import annotations

from pathlib import Path

import pytest

from eu4_supporter import tester
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.community.tools import COMMUNITY_TOOL, CommunityTools
from eu4_supporter.community.verify import GameFileSnippets, NoteVerifier
from eu4_supporter.contracts import TurnFinished, TurnStarted
from eu4_supporter.game.files import GameFiles
from eu4_supporter.knowledge import KnowledgeTools
from eu4_supporter.knowledge.store import SHELF_FACTS, STATUS_ADVICE, STATUS_UNCHECKED, STATUS_VERIFIED
from eu4_supporter.talk_log import TalkLog
from tests.supporter.test_verify import (
    CLAIMS, CONTRADICTING, QUESTION, TODAY, FakeModel, claim, game_dir, grounded, make_kb, make_service, make_verifier,
    save_advice,
)

__all__ = ["game_dir"]

TRUCE = claim(1, "Rozejm z Granadą kończy się", "Rozejm z Granadą kończy się niedługo.", "stan", [])
MARRIAGE = claim(2, "Poproś Orlean o małżeństwo", "Warto poprosić Orlean o małżeństwo.", "porada", [])


async def test_each_kind_goes_its_own_way(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb, "- Rozejm z Granadą kończy się niedługo.\n- Poproś Orlean o małżeństwo.\n"
                              "- Decyzja wymaga stabilności co najmniej 1.")
    model = FakeModel([TRUCE, MARRIAGE, {**CLAIMS[1], "id": 3}], [{**CONTRADICTING[1], "id": 3}])
    note = await make_service(tmp_path, kb, make_verifier(model, game_dir)).verify_note(note_id)
    judged = model.calls[1]["user"]
    assert "stabilności" in judged and "Orlean" not in judged and "Granad" not in judged   # do plików idą same fakty
    assert note.body == "- Poproś Orlean o małżeństwo.\n- Decyzja wymaga stabilności co najmniej 1."
    assert note.status == STATUS_VERIFIED and "Bez potwierdzenia" not in note.for_model()   # porada nie psuje statusu
    assert note.verification["counts"] == {"zgodne": 1, "sprzeczne": 0, "nie znalezione": 0, "stan": 1, "porada": 1}
    assert [c.get("verdict") for c in note.verification["claims"]] == [None, None, "zgodne"]


async def test_the_judge_is_not_the_model_that_splits(tmp_path, game_dir) -> None:
    kb, splits, judges = make_kb(tmp_path), FakeModel(CLAIMS), FakeModel([], CONTRADICTING)
    judges.model = "claude-sonnet-5-6"
    verifier = NoteVerifier(lambda: splits, lambda: GameFileSnippets(GameFiles(game_dir)), judge_factory=lambda: judges,
                            game_version="1.37.5", today=lambda: TODAY)
    note = await make_service(tmp_path, kb, verifier).verify_note(save_advice(kb))
    assert [c["name"] for c in splits.calls] == ["claims"] and [c["name"] for c in judges.calls] == ["verdicts"]
    assert note.verification["model"].endswith("claude-sonnet-5-6")


async def test_a_note_with_only_the_state_of_one_campaign_is_dropped(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    service = make_service(tmp_path, kb, make_verifier(FakeModel([TRUCE]), game_dir))

    class Researcher:
        calls = 0

        async def research(self, question, **_):
            self.calls += 1
            return grounded("- Rozejm z Granadą kończy się niedługo.")

    service.researcher = researcher = Researcher()
    answer = await service.ask(QUESTION, "CAS", about="decision:x")
    await service.drain_verifications()
    assert "Rozejm" in answer.text and kb.get(answer.note_id) is None and not list(kb.user_dir.glob("*.md"))
    again = await service.ask(QUESTION, "CAS", about="decision:x")   # pamięć też jej nie oddaje
    assert again.origin == "fresh" and researcher.calls == 2


def test_the_judge_sees_the_whole_block_and_where_it_stands(game_dir) -> None:
    folder = game_dir / "common" / "ages"
    folder.mkdir()
    (folder / "00_default.txt").write_text(
        "age_of_absolutism = {\n" + "\tx = 1\n" * 130 + "\tabsolutism = {\n\t\tstability = 1\n\t\tmanual_seat = -2\n\t}\n}\n", encoding="cp1252")
    (folder / "01_interactions.txt").write_text(
        "interaction = {\n\tkey = sale_of_titles\n}\ninteraction = {\n\tkey = seize_land # co 5 lat\n\tcooldown_months = 60\n}\n", encoding="cp1252")
    (game_dir / "common" / "defines.lua").write_text("NGui = {\n\tSEIZE_LAND_COLOR_R = 60,\n}\n", encoding="cp1252")
    files = GameFileSnippets(GameFiles(game_dir))
    seat, = files.gather([(1, ["manual_seat"])])
    assert seat.render().splitlines()[0] == "### common/ages/00_default.txt:132-135 (inside age_of_absolutism)"
    assert "stability = 1" in seat.render()
    seize, = files.gather([(1, ["Seize Land"])])   # nazwa z gry -> key = seize_land; kolor interfejsu to nie zasada
    assert (seize.start, seize.end) == (4, 7) and "cooldown_months = 60" in seize.render() and "sale" not in seize.render()


@pytest.fixture
def test_build(monkeypatch, tmp_path) -> Path:
    monkeypatch.setenv("SUPPORTER_TESTER", "1")
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path / "dane"))
    (tmp_path / "dane").mkdir()
    return tmp_path


async def test_ratings_come_back_with_the_note(test_build, game_dir, monkeypatch) -> None:
    kb = make_kb(test_build)
    note_id = save_advice(kb, "- Poproś Orlean o małżeństwo.")
    service = make_service(test_build, kb, make_verifier(FakeModel([{**MARRIAGE, "id": 1}]), game_dir))
    assert (await service.verify_note(note_id)).status == STATUS_ADVICE
    notes, talks = KnowledgeTools(kb), None
    talks = TalkLog("polecenie", lambda: notes.opened)

    def turn(number: int) -> str:
        talks.event(TurnStarted(number, "Kogo poprosić?"))
        listed = notes.index("POL").splitlines()
        at = next(int(line.split(".")[0]) for line in listed if "Rzeczpospolitą" in line)
        text = notes.call("knowledge_open", {"numbers": [at]}).content[0]["text"]
        talks.event(TurnFinished(number, "Orlean."))
        return text

    first = turn(1)
    assert first.split("\n")[0].endswith("[rada graczy · same porady] Jak utworzyć Rzeczpospolitą? (POL)")
    assert "Źródła: 2 (reddit.com, eu4.paradoxwikis.com), patch 1.37." in first and "u testera" not in first
    tester.record("score", 1, value=2)
    assert "u testera: oceny 2 (na 5)." in turn(2)
    tester.record("score", 2, value=4)
    tester.record("bad", 1, value=True)
    assert "u testera: oceny 2, 4 (na 5), w grze okazała się zła (1×)." in turn(3)
    from_memory = await CommunityTools(service).call(COMMUNITY_TOOL, {"question": QUESTION, "country_tag": "POL"})
    assert "oceny 2, 4" in from_memory.content[0]["text"]
    monkeypatch.delenv("SUPPORTER_TESTER")
    assert tester.opinion(note_id) == ""   # zwykła wersja nie ma ocen


def test_the_prompt_tells_the_kinds_apart() -> None:
    for part in ("fakty sprawdzone w plikach", "bierz go tylko z bieżącej gry", "pliki gry ich nie potwierdzą"):
        assert part in SYSTEM_PROMPT.replace("\n", " ")


def test_facts_shelf_is_unchanged_by_advice(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    save_advice(kb, "- Poproś Orlean o małżeństwo.")
    assert not [n for n in kb.notes() if n.shelf == SHELF_FACTS]


async def test_advice_next_to_the_state_stays_and_advice_because_of_it_goes(tmp_path, game_dir) -> None:
    kb = make_kb(tmp_path)
    note_id = save_advice(kb, "- Nie atakuj Granady, bo macie rozejm do 1450. Poproś Orlean o małżeństwo.\n- Nie atakuj Aragonii, bo macie z nim sojusz.")
    model = FakeModel([claim(1, "Nie atakuj Granady", "Nie atakuj Granady.", "porada", []),
                       claim(2, "macie rozejm do 1450", "Trwa rozejm z Granadą.", "stan", []), {**MARRIAGE, "id": 3},
                       claim(4, "Nie atakuj Aragonii", "Nie atakuj Aragonii.", "porada", []),
                       claim(5, "macie z nim sojusz", "Trwa sojusz z Aragonią.", "stan", [])])
    note = await make_service(tmp_path, kb, make_verifier(model, game_dir)).verify_note(note_id)
    assert note.body == "- Poproś Orlean o małżeństwo."   # zakaz bez swojego powodu obowiązywałby zawsze


async def test_the_cost_of_checking_is_counted_and_old_checks_are_done_again(tmp_path, game_dir) -> None:
    from eu4_supporter.community.__main__ import notes_to_verify
    kb = make_kb(tmp_path)
    service = make_service(tmp_path, kb, make_verifier(FakeModel([MARRIAGE, {**CLAIMS[1], "id": 3}], []), game_dir))
    note_id = save_advice(kb, "- Poproś Orlean o małżeństwo.\n- Decyzja wymaga stabilności co najmniej 1.")
    assert notes_to_verify(service, None) == [note_id]
    note = await service.verify_note(note_id)
    assert service.verify_usd == pytest.approx(note.verification["usd"], abs=1e-5) and service.verify_usd > 0
    assert notes_to_verify(service, None) == []
    kb.apply_verification(note_id, expected_body=note.body, status=STATUS_UNCHECKED,
                          verification={"claims": [{"claim": "x", "verdict": "nie do sprawdzenia"}]})
    assert notes_to_verify(service, None) == [note_id]
