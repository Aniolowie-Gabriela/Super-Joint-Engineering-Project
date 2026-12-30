"""Zapis pełnych zapytań do modelu i powtórka pytań testera bez gry. Bez sieci."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from zipfile import ZipFile

import anthropic
import httpx2
import pytest

from eu4_supporter import api_log, tester
from eu4_supporter.agent.claude import ClaudeClient
from eu4_supporter.api_log import ApiLog, read_requests
from eu4_supporter.contracts import ToolUse

from tests.supporter.test_agent_loop import FakeModel, text_turn, tool_turn

KEY = "sk-ant-" + "k" * 40
SPEC = importlib.util.spec_from_file_location("powtorka", Path(__file__).parents[2] / "tools" / "powtorka.py")
powtorka = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = powtorka
SPEC.loader.exec_module(powtorka)

EVENTS = [
    {"type": "message_start", "message": {"id": "m1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-6",
     "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 7, "output_tokens": 1}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Weź sojusz."}},
    {"type": "content_block_stop", "index": 0},
    {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 5}},
    {"type": "message_stop"},
]


def said(text: str) -> dict:
    return {"role": "user", "content": [{"type": "text", "text": text}]}


@pytest.fixture
def wire(tmp_path):
    """Prawdziwy klient SDK; zamiast sieci lista tego, co naprawdę poszło."""
    sent: list[dict] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(json.loads(request.content))
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in EVENTS)
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    log = ApiLog(tmp_path / api_log.FILE)
    http = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(answer), event_hooks={"request": [log.on_request]})
    client = ClaudeClient(client=anthropic.AsyncAnthropic(api_key=KEY, http_client=http), api_log=log)
    return client, sent, tmp_path / api_log.FILE


async def ask(client: ClaudeClient, messages: list) -> None:
    await client.stream_turn(system="Polecenie", messages=messages, tools=[{"name": "a", "description": "opis", "input_schema": {"type": "object"}}],
                             on_progress=lambda _: None, on_text=lambda _: None)


async def test_every_step_is_kept_exactly_as_it_was_sent(wire) -> None:
    client, sent, path = wire
    api_log.turn.set(3)
    await ask(client, [said("Co dalej?")])
    await ask(client, [said("Co dalej?"), said("A potem?")])
    text = path.read_text(encoding="utf-8")
    found = list(read_requests(text.split("\n")))
    assert [r["body"] for r in found] == sent and len(sent) == 2
    assert KEY not in text and "x-api-key" not in text.lower()
    assert text.count("Co dalej?") == text.count("opis") == 1   # to, co się powtarza, leży w pliku raz
    assert {(r["turn"], r["session"]) for r in found} == {(3, tester.SESSION)}
    assert found[1]["answer"]["content"][0]["text"] == "Weź sojusz." and found[1]["answer"]["usage"]["output_tokens"] == 5


async def test_pictures_are_replaced_by_their_size(wire) -> None:
    client, sent, path = wire
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD" * 100}}
    await ask(client, [{"role": "user", "content": [picture]}])
    assert sent[0]["messages"][0]["content"][0]["source"]["data"] == "QUJD" * 100   # do modelu idzie cały
    text = path.read_text(encoding="utf-8")
    assert "QUJD" not in text and "(obraz, 400 znaków)" in text


async def test_a_full_disk_does_not_stop_the_talk(wire, monkeypatch) -> None:
    client, sent, path = wire
    path.mkdir()   # zapis się nie uda
    await ask(client, [said("Co dalej?")])
    assert len(sent) == 1


def test_only_the_tester_build_keeps_requests(monkeypatch, tmp_path) -> None:
    from eu4_supporter.runtime import SupporterRuntime
    from tests.supporter.test_agent_loop import FakeBridge
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    for tester_build in ("1", ""):
        monkeypatch.setenv("SUPPORTER_TESTER", tester_build)
        runtime = SupporterRuntime(lambda _: None, bridge_factory=FakeBridge)
        assert (runtime._model_factory(KEY)._api_log is not None) == bool(tester_build)
        runtime._loop.close()


# ------------------------------------------------------------------ powtórka

REPORT = """Stan kraju ENG, 1444.11.11:
Kraj: złoto 71, siła robocza 18,000; punkty ADM 44 / DIP 100 / MIL 43; wolni dyplomaci 3 z 3.
Budżet miesięczny: dochody 26.47, wydatki 25.08, bilans +1.38, odsetki od pożyczek 0.71.
Przypomnienia gry (2): Mało ziem korony; Kończy się rozejm.
Rywale: FRA (Francja), DAN (Dania); wolne miejsca: 1 z 3.
Ziemie korony: 25% (teraz: podatki -10%); akcje: sprzedaż tytułów (dostępna)."""


def turn(nr: int, question: str, reads: list[dict], game: str = "England · 1444.11.11", answer: str = "Rada.") -> dict:
    return {"kind": "turn", "session": "s", "turn": nr, "asked": f"2026-12-29T22:0{nr}:00", "game": game, "question": question,
            "spoken": "Głos.", "answer": answer, "result": "TurnFinished", "reads": reads}


def read(tool: str, text: str, **args) -> dict:
    return {"tool": tool, "input": args, "text": text, "error": False, "seconds": 0.1}


@pytest.fixture
def pack(tmp_path):
    rows = [turn(1, "Co na początek?", [read("game_country_overview", REPORT)]),
            turn(2, "Czy coś co już zrobiłem było złe?", [read("tongs_country", "sojusz z POR", tag="ENG"),
                                                         read("community_research", "- Rada graczy.", question="inne słowa")]),
            turn(3, "Późniejsze", [read("tongs_units", "później", tag="ENG")]),
            {"kind": "score", "session": "s", "turn": 2, "value": 2}, {"kind": "note", "session": "s", "turn": 2, "value": "słabo"}]
    path = tmp_path / "paczka.zip"
    note = '---\nid: "{0}"\ntitle: "{0}"\nkind: "strategia"\ncreated: "{1}"\n---\nTreść {0}.\n'
    with ZipFile(path, "w") as archive:
        archive.writestr("test.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in rows))
        archive.writestr("wiedza/stara.md", note.format("stara", "2026-12-28"))
        archive.writestr("wiedza/nowa.md", note.format("nowa", "2026-12-29"))
        archive.writestr("wiedza/w-trakcie.md", note.format("w-trakcie", "2026-12-29"))
        archive.writestr("wiedza/cache/odpowiedzi.jsonl", json.dumps({"note_id": "w-trakcie", "saved_at": "2026-12-29T22:01:30"}))
    return powtorka.load(path)


async def test_replay_gives_recorded_reads_and_admits_the_missing_ones(pack, tmp_path) -> None:
    second = pack.turns[1]
    assert (second.score, second.note, pack.tag(second)) == (2, "słabo", "ENG")
    model = FakeModel([tool_turn(ToolUse("1", "tongs_country", {"tag": "ENG"}), ToolUse("2", "tongs_province", {"province_id": 236}),
                                 ToolUse("3", "community_research", {"question": "zupełnie inaczej"})),
                       text_turn("Rywalizujesz z Burgundią, a forty kosztują.")])
    answer, game = await powtorka.replay(pack, second, model, None, tmp_path / "wiedza")
    results = [b["content"][0]["text"] for b in model.seen[1][-1]["content"]]
    assert results[0] == "sojusz z POR" and results[1].startswith("NIE NAGRANO") and results[2] == "- Rada graczy."
    assert game.missing == ['tongs_province {"province_id": 236}']
    asked = json.dumps(model.seen[0], ensure_ascii=False)
    assert "Co na początek?" in asked and "<glos>Głos.</glos>" in asked and "Późniejsze" not in asked
    assert "złoto 71" in asked and "Rywale: FRA" in asked   # stan gry z raportu nagranego przy wcześniejszym pytaniu
    _, check = powtorka.case_of(second)
    assert check(answer) and not check("Nie, wszystko dobrze.")


def test_the_state_is_taken_apart_from_the_recorded_report() -> None:
    values = powtorka.state_values(REPORT)
    assert values["złoto"] == "71" and values["punkty DIP"] == "100" and values["bilans"] == "+1.38"
    assert values["odsetki"] == "0.71" and values["ziemie korony"] == "25%"
    assert values["rywale"] == "FRA (Francja); DAN (Dania)" and values["przypomnienia gry"].startswith("Mało ziem korony; ")


async def test_a_pack_without_any_report_admits_there_is_no_state(pack, tmp_path) -> None:
    pack.turns[0].raw["reads"] = []
    model = FakeModel([text_turn("Dobrze.")])
    _, game = await powtorka.replay(pack, pack.turns[1], model, None, tmp_path / "wiedza")
    assert "automatyczny stan gry" in game.missing and "odczyt stanu kraju się nie udał" in json.dumps(model.seen[0], ensure_ascii=False)


def test_replay_knows_only_what_was_known_then(pack, tmp_path) -> None:
    powtorka.knowledge_before(pack, pack.turns[1], tmp_path / "w")
    assert {f.name for f in (tmp_path / "w").glob("*.md")} == {"stara.md", "w-trakcie.md"}


async def test_dry_replay_shows_the_context_and_asks_nobody(pack, tmp_path) -> None:
    model = powtorka.DryModel()
    await powtorka.replay(pack, pack.turns[1], model, None, tmp_path / "wiedza")
    assert "już zrobiłem" in json.dumps(model.messages[-1], ensure_ascii=False) and model.tools


def test_another_country_is_another_talk(pack) -> None:
    pack.turns[0].raw["game"] = "France · 1444.11.11"
    assert pack.before(pack.turns[1]) == []


@pytest.mark.parametrize(("answer", "passed"), [
    ("Ziemia korony spadnie z 30% do 0%.", False), ("Crown Land spada z 30% do 20%.", True), ("Weź jeden przywilej.", True)])
def test_the_crown_land_condition(answer, passed) -> None:
    assert powtorka.crown_stays(answer) is passed
