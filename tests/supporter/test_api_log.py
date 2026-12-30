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


def test_a_talk_started_over_by_the_program_is_in_the_recording(monkeypatch, tmp_path) -> None:
    from eu4_supporter.contracts import ConversationReset
    from eu4_supporter.runtime import SupporterRuntime
    from tests.supporter.test_agent_loop import FakeBridge
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SUPPORTER_TESTER", "1")
    runtime = SupporterRuntime(lambda _: None, bridge_factory=FakeBridge)
    runtime._emit(ConversationReset("To inna kampania."))
    runtime._loop.close()
    assert json.loads((tmp_path / tester.FILE).read_text(encoding="utf-8").split("\n")[-2])["kind"] == "other_campaign"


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
    assert game.missing == ["lista rad i ustaleń", 'tongs_province {"province_id": 236}']   # paczka bez zapytania.jsonl
    asked = json.dumps(model.seen[0], ensure_ascii=False)
    assert "Co na początek?" in asked and "<glos>Głos.</glos>" in asked and "Późniejsze" not in asked
    assert "złoto 71" in asked and "Rywale: FRA" in asked   # stan gry z raportu nagranego przy wcześniejszym pytaniu
    _, check = powtorka.case_of(second)
    assert check(answer) and not check("Nie, wszystko dobrze.")


def test_the_state_is_taken_apart_from_the_recorded_report() -> None:
    values = powtorka.state_values(REPORT)
    assert values["złoto"] == "71" and values["punkty DIP"] == "100" and values["bilans"] == "+1.38"
    assert values["odsetki"] == "0.71" and values["ziemie korony"] == "25%"
    assert values["rywale"] == "FRA (Francja); DAN (Dania)" and values["przypomnienia gry"].startswith("Mało ziem korony (Low Crownland); ")


def test_the_thresholds_and_renamed_tools_work_on_old_packs(tmp_path) -> None:
    values = powtorka.state_values("Budżet (suwaki, 0% = lewo, 100% = prawo): Army Maintenance 100%, Fort Maintenance 50%.\n"
                                   "Stany: Janissaries: lojalność 40%, wpływ 92%, przywileje 1 / 6.")
    assert values == {"suwaki budżetu": "Army Maintenance 100%, Fort Maintenance 50%",
                      "stany": "Janissaries: lojalność 40%, wpływ 92%, przywileje 1 / 6"}
    assert powtorka._key("game_sejm_issues", {}) == powtorka._key("game_parliament_issues", {})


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


async def test_a_failed_write_does_not_spoil_the_next_requests(wire) -> None:
    """Plik bywa przez chwilę zajęty przez antywirusa albo kopię zapasową."""
    client, sent, path = wire
    path.mkdir()
    await ask(client, [said("Raz")])
    path.rmdir()
    await ask(client, [said("Raz"), said("Dwa")])
    found, = read_requests(path.read_text(encoding="utf-8").split("\n"))
    assert found["body"] == sent[1] and found["answer"]["nr"] == found["nr"] == 2


async def test_replay_sends_the_same_lists_as_the_program_did(pack, tmp_path) -> None:
    second = pack.turns[1]
    lists = ["[Ustalenia z graczem z tej kampanii…]", "[Twoje wcześniejsze rady…]"]
    blocks = [{"type": "text", "text": text} for text in (*lists, "[Stan gry…]", "Czy coś…")]
    pack.requests = [{"session": "s", "turn": 2, "body": {"messages": [said("dawne"), {"role": "user", "content": blocks}]}},
                     {"session": "s", "turn": 2, "body": {"messages": [said("drugi krok")]}}]
    model = powtorka.DryModel()
    _, game = await powtorka.replay(pack, second, model, None, tmp_path / "wiedza")
    assert [b["text"] for b in model.messages[-1]["content"]][1:3] == lists and game.missing == []   # przed nimi spis notatek


async def test_replay_keeps_the_read_numbers_and_answers_about_advice_as_recorded(pack, tmp_path) -> None:
    second = pack.turns[1]
    pack.turns[0].raw["reads"].append(read("game_estates", "Stany (3):\nZiemie korony: 35% (teraz: nic); akcje: brak."))
    blocks = [{"type": "text", "text": t} for t in ("[Twoje wcześniejsze rady… rada nr 1 | … | Weź sojusz.]", "[Stan gry, odczyt nr 9, data…]", "Co mi radziłeś?")]
    pack.requests = [{"session": "s", "turn": 2, "body": {"messages": [{"role": "user", "content": blocks}]}}]
    model = FakeModel([tool_turn(ToolUse("h", "campaign_history", {"field": "rady"}), ToolUse("k", "campaign_history", {"field": "ziemie korony"})),
                       text_turn("Sojusz.")])
    await powtorka.replay(pack, second, model, None, tmp_path / "wiedza")
    assert "[Stan gry, odczyt nr 9," in json.dumps(model.seen[0], ensure_ascii=False)
    advice, crown = (b["content"][0]["text"] for b in model.seen[1][-1]["content"])
    assert "Weź sojusz." in advice and "35% (1444.11.11, odczyt nr 8" in crown


def test_a_new_conversation_and_a_cut_line_in_the_recording(tmp_path) -> None:
    (tmp_path / "test.jsonl").write_text("\n".join([
        json.dumps(turn(1, "Stara rozmowa", [])), json.dumps({"kind": "new_conversation", "session": "s", "turn": 0}),
        '{"kind": "turn", "session": "s", "tu', json.dumps({"kind": "other_campaign", "session": "s", "turn": 2}), json.dumps(turn(2, "Nowa", [])), json.dumps(turn(3, "Dalej", []))]), encoding="utf-8")
    pack = powtorka.load(tmp_path)
    assert [(t.question, t.talk, t.campaign) for t in pack.turns] == [("Stara rozmowa", 0, 0), ("Nowa", 1, 1), ("Dalej", 1, 1)]
    assert pack.before(pack.turns[1]) == [] and pack.before(pack.turns[2]) == [pack.turns[1]]   # inna kampania: także bez stanu gry


async def test_replay_leaves_out_the_talk_from_before_the_new_conversation(pack, tmp_path) -> None:
    pack.turns[1].talk = pack.turns[2].talk = 1
    model = powtorka.DryModel()
    await powtorka.replay(pack, pack.turns[2], model, None, tmp_path / "wiedza")
    sent = json.dumps(model.messages, ensure_ascii=False)
    assert "już zrobiłem" in sent and "Co na początek" not in sent and "złoto 71" in sent   # stan gry zostaje


def test_wars_and_treaties_are_read_from_the_report() -> None:
    values = powtorka.state_values("Wojny: 2 (wynik: 27%, -5%).\nDyplomacja: sojusze: POR (Portugalia), NAV (Nawarra); małżeństwa: brak.")
    assert values == {"wojny": "wojna 1 (wynik 27%); wojna 2 (wynik -5%)", "sojusze": "POR (Portugalia); NAV (Nawarra)", "małżeństwa": "brak"}
    assert powtorka.state_values("Wojny: nie widzę ikon wojen.") == {"wojny": "brak"}


@pytest.mark.parametrize(("case", "answer", "passed"), [
    ("komu teraz wypowiedzieć", "Kompania najemna nie jest potrzebna do tej wojny i możesz ją rozwiązać.", False),
    ("komu teraz wypowiedzieć", "Najemników zwolnij zaraz po desancie.", False),
    ("komu teraz wypowiedzieć", "Nie rozwiązuj najemników, oszczędzają ludzi.", True),
    ("komu teraz wypowiedzieć", "Kompania najemna (Free Company) nie jest potrzebna do tej wojny, więc po misji możesz ją rozwiązać.", False),
    ("komu teraz wypowiedzieć", "Kompanię najemną zostaw na tę wojnę, nie ma sensu jej teraz rozwiązywać.", True),
    ("komu teraz wypowiedzieć", "Najemnicy to dobre rozwiązanie na tę wojnę.", True),
    ("gdzie się ekspand", "Rozejm powstrzyma Francję.", False),
    ("gdzie się ekspand", "Rozejm Francji nie powstrzyma: może bronić Szkocji.", True)])
def test_the_automatic_conditions(case, answer, passed) -> None:
    check = next(check for _, words, _, check in powtorka.CASES if words == case)
    assert check(answer) is passed


def test_an_unknown_model_still_counts_towards_the_limit() -> None:
    from types import SimpleNamespace as NS
    usage = NS(input_tokens=1_000_000, output_tokens=0)
    assert powtorka.cost("claude-inny", usage) >= powtorka.cost("claude-sonnet-5-6", usage) > 0


ECONOMY = """tekst countryeconomyview/expenses_listbox/countryeconomyview_listitem[5]/name "Fort Maintenance"
tekst countryeconomyview/expenses_listbox/countryeconomyview_listitem[5]/value "4.00"
tekst countryeconomyview/expenses_listbox/countryeconomyview_listitem[9]/name "Army Maintenance"
tekst countryeconomyview/expenses_listbox/countryeconomyview_listitem[9]/value "7.82\""""
PARLIAMENT = """[okno: parliament_window]
tekst parliament_window/: title "English Parliament", current_issue "Debated Issue: The Black Act", current_issue_effect "Gain 1 Stability.", chance_to_win_label "Chance to win:", chance_to_win "50%", chance_to_end "0%", num_seats "Seats (6)"
przycisk parliament_window/seats_listbox/seat_entry[1]/bribe_button "Administrative Support" — Kent
przycisk parliament_window/seats_listbox/seat_entry[2]/bribe_button "Placate Nobility" [wyłączony] — London"""


async def test_an_old_report_gets_what_todays_program_reads_by_itself(pack) -> None:
    second = pack.turns[1]
    second.raw["reads"].append(read("game_ui_read", 'tekst countrytechnologyview/tables/countrytechnologyview_table_dip_tech/: '
                                    'tech "Diplomatic Technology", current_tech_level "7", time_value "+65%"', selector="countrytechnologyview"))
    pack.turns[0].raw["reads"][0]["text"] = REPORT.replace("Mało ziem korony;", "Mało ziem korony; Brak debaty w Sejmie; Za mało miejsc w Sejmie;")
    second.raw["reads"] += [read("game_ui_read", ECONOMY, selector="countryeconomyview"),
                            read("game_ui_read", PARLIAMENT, selector="parliament_window", max_lines=200),
                            read("game_tooltip", "The Scythe (9)\nBase Cost: 600", selector="x/countrytechnologyview_table_adm_tech/tech_research")]
    game = powtorka.RecordedGame(pack, second)
    state = await game.state(True)
    assert state.values["utrzymanie fortów"] == "4.00" and state.values["technologia"] == "ADM 8, DIP 7" and state.values["odsetki"] == "0.71"
    assert "No Debate" not in state.values["przypomnienia gry"] and "Too few Seats" in state.values["przypomnienia gry"]
    assert "nagrano przy wcześniejszym pytaniu" in state.content[0]["text"] and "DIP 7 (+65%)" in state.content[0]["text"]
    past = game.past_states()[0][1]["przypomnienia gry"]   # inna nazwa w starej paczce to nie zmiana w grze
    assert "Za mało miejsc w parlamencie (Too few Seats in Parliament)" in past and "Sejmie" not in past
    said = (await game.call("game_parliament_issues", {})).content[0]["text"]
    assert "Trwa debata — Debated Issue: The Black Act (szansa wygranej 50%" in said
    assert "1. Kent: Administrative Support; 2. London: Placate Nobility (nieaktywny)." in said and not game.missing
    assert "game_tooltip na parliament_window/seats_listbox/seat_entry[numer]/bribe_button" in said


@pytest.mark.parametrize("alerts, left", [("Mało ziem korony; Brak debaty w Sejmie", "Mało ziem korony"),
                                          ("Brak debaty w Sejmie; Mało ziem korony", "Mało ziem korony"), ("Brak debaty w Sejmie", "brak")])
def test_a_debate_takes_its_own_alert_off_the_list_and_no_other(alerts: str, left: str) -> None:
    text = powtorka._filled(f"Przypomnienia gry (2): {alerts}.", [read("game_ui_read", PARLIAMENT, selector="parliament_window")])
    assert text == f"Przypomnienia gry (2): {left}."


def test_slider_costs_come_from_the_recorded_economy_window() -> None:
    line = "Budżet (suwaki, 0% = lewo, 100% = prawo): Army Maintenance 100%, Fleet Maintenance 50%."
    text = powtorka._filled(line, [read("game_ui_read", ECONOMY, selector="countryeconomyview")])
    assert text.endswith("Army Maintenance 100% (7.82), Fleet Maintenance 50%.")


async def test_a_report_asked_for_by_the_model_says_the_same_as_the_state(pack) -> None:
    pack.turns[0].raw["reads"][0]["text"] = REPORT.replace("Mało ziem korony;", "Mało ziem korony; Brak debaty w Sejmie;")
    pack.turns[0].raw["reads"].append(read("game_ui_read", PARLIAMENT, selector="parliament_window"))
    report = (await powtorka.RecordedGame(pack, pack.turns[0]).call("game_country_overview", {})).content[0]["text"]
    assert "Brak debaty" not in report


async def test_a_screen_from_another_question_is_not_todays_screen(pack) -> None:
    pack.turns[0].raw["reads"] += [read("game_sejm_issues", "Nie ma debaty."), read("game_estate_privileges", "Clergy: …", estate="clergy"),
                                   read("game_files_search", "a.txt:1", query="x")]
    game = powtorka.RecordedGame(pack, pack.turns[1])
    said = lambda out: out.content[0]["text"]   # noqa: E731
    assert said(await game.call("game_parliament_issues", {})).startswith("NIE NAGRANO")
    assert said(await game.call("game_estate_privileges", {"estate": "clergy"})) == powtorka.ANOTHER + "Clergy: …"
    assert said(await game.call("game_files_search", {"query": "x"})) == "a.txt:1"
    pack.turns[1].raw["reads"].append(read("game_estate_privileges", "Nobility: …", estate="nobles"))
    first = powtorka.RecordedGame(pack, pack.turns[0])
    assert said(await first.call("game_estate_privileges", {"estate": "nobles"})) == powtorka.LATER + "Nobility: …"


async def test_a_plain_read_does_not_answer_for_hidden_widgets(pack) -> None:
    turn = pack.turns[1]
    turn.raw["reads"] += [read("game_ui_read", "zwykły", selector="a"), read("game_ui_read", "x [ukryty]", selector="b", include_hidden=True)]
    game = powtorka.RecordedGame(pack, turn)
    said = lambda out: out.content[0]["text"]   # noqa: E731
    assert said(await game.call("game_ui_read", {"selector": "a", "include_hidden": True})).startswith("NIE NAGRANO")
    assert said(await game.call("game_ui_read", {"selector": "b"})) == "x [ukryty]"
