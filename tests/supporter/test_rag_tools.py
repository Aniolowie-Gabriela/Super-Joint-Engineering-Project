"""Narzędzia bazy plików gry (RAG) na atrapie indeksu: schematy, formatowanie, pętla agenta,
knowledge_search z bazą i bez, runtime bez bazy."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from eu4_supporter import credentials, runtime as runtime_mod
from eu4_supporter.agent.loop import READ_NOTES, Agent, schema_problem
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.config import Settings
from eu4_supporter.contracts import Progress, StatusChanged, ToolOutcome, ToolSpec, ToolUse, TurnFinished
from eu4_supporter.knowledge import KnowledgeBase, KnowledgeTools
from eu4_supporter.knowledge.store import SHELF_FACTS
from eu4_supporter.rag.tools import (
    CHOICE_KINDS, GAME_FILE_LABEL, MAX_OUTPUT, PROGRESS_NOTES, RAG_NAMES, RAG_SPECS, RagTools, cite, trim,
)
from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn
from tests.supporter.test_runtime import Bridge, Model, collected, wait_for  # noqa: F401 - fixture

GAME_RECORD = {
    "chunk_id": "game:decisions/TheCommonwealth.txt:pol_commonwealth:24", "title": "Form Polish-Lithuanian Commonwealth",
    "symbol": "pol_commonwealth", "family": "decisions", "text": "allow = {\n" + "\tadm_tech = 10\n" * 200 + "}",
    "source_path": "decisions/TheCommonwealth.txt", "lines": [3, 156], "source_type": "game_script",
    "retrieval": {"score": 0.1}, "related": [{"chunk_id": "x"}],
}
WIKI_RECORD = {
    "chunk_id": "wiki:Poland", "title": "Poland", "family": "wiki", "text": "Strategy for Poland.",
    "source_path": "https://eu4.paradoxwikis.com/Poland", "lines": None, "source_type": "wiki",
    "source_url": "https://eu4.paradoxwikis.com/Poland",
}
RULE_RECORD = {
    "chunk_id": "rule:pol", "title": "Reguła", "family": "checked_rules", "text": "Próg technologii 8.",
    "source_path": "events/flavorPOL.txt", "lines": [2774, 2774], "source_type": "checked_game_rule",
    "game_refs": [{"path": "decisions/TheCommonwealth.txt", "symbol": "pol_commonwealth", "line": 3}],
}


class FakeIndex:
    """Atrapa ``RagIndex``: zapisuje wywołania, zwraca stałe wyniki."""

    def __init__(self, *, records: list[dict] | None = None, fail: bool = False) -> None:
        self.records = [GAME_RECORD, WIKI_RECORD, RULE_RECORD] if records is None else records
        self.fail = fail
        self.calls: list[tuple] = []

    def search(self, query: str, limit: int = 6, *, game_files_only: bool = False) -> list[dict]:
        self.calls.append(("search", query, limit, game_files_only))
        if self.fail:
            raise RuntimeError("baza uszkodzona")
        found = [r for r in self.records if not game_files_only or r["source_type"] == "game_script"]
        return found[:limit]

    def symbol(self, name: str, family: str | None = None) -> list[dict]:
        return [GAME_RECORD] if name == "pol_commonwealth" else []

    def conditions(self, symbol: str, facts: dict | None = None) -> dict:
        self.calls.append(("conditions", symbol, facts))
        if symbol != "pol_commonwealth":
            return {"error": f"Nie znaleziono warunków dla `{symbol}`."}
        if facts:
            return {"symbol": symbol, "mode": "evaluation", "report": "Wynik: niespełniony.\n- technologia",
                    "note": "Nieznane warunki to brak danych."}
        return {"symbol": symbol, "mode": "explanation", "blocks": {"allow": "Technologia administracyjna 10"}}

    def modifier_sources(self, name: str, limit: int = 25, choices_only: bool = True) -> dict:
        self.calls.append(("modifier_sources", name, limit, choices_only))
        return {"modifier": "discipline", "choices_only": choices_only, "sources": [
            {"modifier": "discipline", "value": 0.05, "raw": "0.05", "value_format": "%", "family": "ideas",
             "source_symbol": "quality_ideas", "source_title": "Quality Ideas", "part": "bonus",
             "conditions": "", "source_path": "common/ideas/00_basic_ideas.txt", "line": 120, "chunk_id": "c"},
        ], "card": {"chunk_id": "k", "title": "Discipline", "text": "Źródła dyscypliny.",
                    "source_path": "common/ideas/00_basic_ideas.txt", "lines": [1, 2]}}

    def mission_path(self, symbol: str) -> dict:
        return {"mission": {"symbol": symbol, "file": "missions/POL.txt", "line": 40},
                "requires_in_order": [{"symbol": "pol_a", "title": "A"}], "unlocks": []}

    def province(self, name_or_id: str) -> dict:
        return {"province": {"id": 262, "name": "Krakow", "cx": 1.0, "cy": 2.0}, "neighbors": []}

    def province_route(self, origin: str, destination: str, allow_sea: bool = False) -> dict:
        self.calls.append(("province_route", origin, destination, allow_sea))
        return {"origin": 262, "destination": 134, "steps": 1,
                "path": [{"id": 262, "name": "Krakow"}, {"id": 134, "name": "Wien"}]}

    def why_connected(self, source: str, target: str, max_hops: int = 4) -> dict:
        return {"found": False, "note": "Brak powiązania do 4 kroków w skryptach gry."}

    def choice_effects(self, kind: str, names: list[str]) -> dict:
        self.calls.append(("choice_effects", kind, names))
        return {"error": "Ta wersja modułów RAG nie ma porównania opcji (tools.choice_effects)."}


def text_of(outcome) -> str:
    return outcome.content[0]["text"]


def payload(outcome) -> dict:
    return json.loads(text_of(outcome))


# --------------------------------------------------------------------------- schematy

VALID_INPUTS = {
    "game_facts_search": {"query": "pol_commonwealth", "limit": 3},
    "game_conditions": {"symbol": "pol_commonwealth", "facts": {"tag": "POL", "adm_tech": 9}},
    "game_modifier_sources": {"name": "discipline", "limit": 5, "choices_only": False},
    "game_mission_path": {"symbol": "pol_a"},
    "game_province": {"name_or_id": "Krakow"},
    "game_province_route": {"origin": "Krakow", "destination": "Wien", "allow_sea": True},
    "game_why_connected": {"source": "pol_commonwealth", "target": "PLC"},
    "game_choice_effects": {"kind": "policies", "names": ["a", "b"]},
}


def test_specs_are_valid_read_tools_in_fixed_order():
    tools = RagTools(FakeIndex())
    names = [spec.name for spec in tools.specs()]
    assert names == list(VALID_INPUTS) and set(names) == RAG_NAMES
    for spec in RAG_SPECS:
        assert spec.kind == "read" and len(spec.description) < 900
        jsonschema.Draft202012Validator.check_schema(spec.input_schema)
        assert schema_problem(VALID_INPUTS[spec.name], spec.input_schema) is None
        assert schema_problem({**VALID_INPUTS[spec.name], "extra": 1}, spec.input_schema)
        assert PROGRESS_NOTES[spec.name] == READ_NOTES[spec.name]
    search = next(s for s in RAG_SPECS if s.name == "game_facts_search").input_schema
    assert schema_problem({"query": "x" * 5, "limit": 9}, search)
    choice = next(s for s in RAG_SPECS if s.name == "game_choice_effects").input_schema
    assert choice["properties"]["kind"]["enum"] == list(CHOICE_KINDS)
    assert schema_problem({"kind": "policies", "names": [str(i) for i in range(9)]}, choice)
    assert schema_problem({"kind": "buildings", "names": ["a"]}, choice)


def test_cite_and_trim():
    assert cite(GAME_RECORD) == "decisions/TheCommonwealth.txt:3-156"
    assert cite(RULE_RECORD) == "events/flavorPOL.txt:2774"
    assert cite(WIKI_RECORD) == "https://eu4.paradoxwikis.com/Poland"
    assert cite({"file": "missions/POL.txt", "line": 40}) == "missions/POL.txt:40"
    assert cite({"path": [{"id": 1}]}) is None
    short = trim("a\n" * 1000, 1100)
    assert len(short) <= 1100 and short.endswith("[…]")


# --------------------------------------------------------------------------- wywołania

def test_search_labels_cites_and_trims():
    index = FakeIndex()
    outcome = RagTools(index).call("game_facts_search", {"query": "Rzeczpospolita", "limit": 3})
    assert not outcome.is_error and index.calls == [("search", "Rzeczpospolita", 3, False)]
    game, wiki, rule = payload(outcome)["results"]
    assert game["label"] == GAME_FILE_LABEL and game["cite"] == "decisions/TheCommonwealth.txt:3-156"
    assert len(game["text"]) <= 1100 + 120 and "game_file_read" in game["text"]
    assert "retrieval" not in game and "chunk_id" not in game and "related" not in game
    assert wiki["label"] == "[wiki EU4]" and wiki["cite"] == WIKI_RECORD["source_url"]
    assert rule["label"] != GAME_FILE_LABEL and rule["game_refs"] == ["decisions/TheCommonwealth.txt:3"]


def test_search_without_hits_gives_hint():
    outcome = RagTools(FakeIndex(records=[])).call("game_facts_search", {"query": "nic"})
    assert not outcome.is_error and payload(outcome)["results"] == [] and "game_files_search" in payload(outcome)["hint"]


def test_conditions_with_and_without_facts():
    index = FakeIndex()
    tools = RagTools(index)
    explained = payload(tools.call("game_conditions", {"symbol": "pol_commonwealth"}))
    assert explained["mode"] == "explanation" and explained["blocks"]["allow"].startswith("Technologia")
    assert explained["cite"] == ["decisions/TheCommonwealth.txt:3-156"]
    checked = payload(tools.call("game_conditions", {"symbol": "pol_commonwealth", "facts": {"tag": "POL"}}))
    assert checked["mode"] == "evaluation" and "niespełniony" in checked["report"] and checked["note"]
    assert index.calls[-1] == ("conditions", "pol_commonwealth", {"tag": "POL"})


def test_adapter_error_and_exception_are_polish_tool_errors():
    tools = RagTools(FakeIndex())
    missing = tools.call("game_conditions", {"symbol": "nie_ma"})
    assert missing.is_error and text_of(missing).startswith("Baza plików gry: Nie znaleziono")
    choice = tools.call("game_choice_effects", {"kind": "policies", "names": ["a"]})
    assert choice.is_error and "choice_effects" in text_of(choice)
    broken = RagTools(FakeIndex(fail=True)).call("game_facts_search", {"query": "x"})
    assert broken.is_error and "Nie udało się odczytać bazy plików gry" in text_of(broken)
    assert RagTools(FakeIndex()).call("game_nope", {}).is_error


def test_other_tools_are_compact_with_cites():
    index = FakeIndex()
    tools = RagTools(index)
    mod = payload(tools.call("game_modifier_sources", {"name": "discipline", "limit": 5, "choices_only": False}))
    assert index.calls[-1] == ("modifier_sources", "discipline", 5, False)
    assert mod["sources"][0] == {"source": "Quality Ideas", "symbol": "quality_ideas", "family": "ideas",
                                 "value": "0.05", "format": "%", "part": "bonus",
                                 "cite": "common/ideas/00_basic_ideas.txt:120"}
    assert mod["summary"]["cite"] == "common/ideas/00_basic_ideas.txt:1-2"
    mission = payload(tools.call("game_mission_path", {"symbol": "pol_b"}))
    assert mission["mission"] == {"symbol": "pol_b", "cite": "missions/POL.txt:40"} and "unlocks" not in mission
    province = payload(tools.call("game_province", {"name_or_id": "Krakow"}))
    assert province["province"] == {"id": 262, "name": "Krakow"}
    route = payload(tools.call("game_province_route", {"origin": "Krakow", "destination": "Wien"}))
    assert route["path"][1]["name"] == "Wien" and index.calls[-1][-1] is False
    why = payload(tools.call("game_why_connected", {"source": "a1", "target": "b1"}))
    assert why["found"] is False
    choice_call = ("choice_effects", "advisors", ["a"])
    tools.call("game_choice_effects", {"kind": "advisors", "names": ["a"]})
    assert index.calls[-1] == choice_call


def test_huge_result_is_cut_to_the_output_limit():
    class Huge(FakeIndex):
        def why_connected(self, source, target, max_hops=4):
            return {"found": True, "steps": [{"text": "x" * 5000, "n": i} for i in range(100)]}

    outcome = RagTools(Huge()).call("game_why_connected", {"source": "a1", "target": "b1"})
    assert not outcome.is_error and len(text_of(outcome)) <= MAX_OUTPUT
    json.loads(text_of(outcome))  # zawsze poprawny JSON, nawet po przycięciu


def test_big_nested_choice_result_stays_valid_json():
    class Big(FakeIndex):
        def choice_effects(self, kind, names):
            option = {"symbol": "x", "parts": [{"title": "idea", "modifiers": [
                {"key": f"m{i}", "label_pl": "etykieta " * 10, "shown": "+5%", "source_path": "a.txt", "line": i}
                for i in range(40)]} for _ in range(9)]}
            return {"kind": kind, "options": [option] * 8, "differences": [{"key": f"m{i}"} for i in range(200)]}

    outcome = RagTools(Big()).call("game_choice_effects", {"kind": "idea_groups", "names": ["a", "b"]})
    data = json.loads(text_of(outcome))
    assert not outcome.is_error and len(text_of(outcome)) <= MAX_OUTPUT and data["options"]


# --------------------------------------------------------------------------- pętla agenta

def recording_agent(turns, **kwargs):
    events: list = []
    bridge = FakeBridge()
    model = FakeModel(turns)
    tools_seen: list = []
    stream_turn = model.stream_turn

    async def recording(**kw):
        tools_seen.append([t["name"] for t in kw["tools"]])
        return await stream_turn(**kw)

    model.stream_turn = recording
    agent = Agent(bridge, model, events.append, clock=lambda: NOW, **kwargs)
    return agent, bridge, model, events, tools_seen


async def test_without_index_tool_list_is_unchanged():
    use = ToolUse("r1", "game_facts_search", {"query": "pol_commonwealth"})
    agent, _bridge, model, _events, tools_seen = recording_agent([tool_turn(use), text_turn("ok")])
    await agent.ask(1, "x")
    assert tools_seen[0] == ["tongs_player", "tongs_ui_click", "tongs_speed"]
    result = model.seen[1][-1]["content"][0]
    assert result["is_error"] is True and "game_files_search" in result["content"][0]["text"]


async def test_agent_runs_rag_tools_locally_at_the_end(tmp_path):
    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=None, today=lambda: date(2026, 12, 10))
    index = FakeIndex()
    use = ToolUse("r1", "game_conditions", {"symbol": "pol_commonwealth", "facts": {"tag": "POL"}})
    agent, bridge, model, events, tools_seen = recording_agent(
        [tool_turn(use), text_turn("Brakuje technologii.")], knowledge=kb, rag=RagTools(index))
    await agent.ask(1, "Czy mogę utworzyć Rzeczpospolitą?")
    assert isinstance(events[-1], TurnFinished)
    assert tools_seen[0][:3] == ["tongs_player", "tongs_ui_click", "tongs_speed"]
    assert tools_seen[0][3:6] == ["knowledge_search", "knowledge_save", "knowledge_list_tags"]
    assert tools_seen[0][-len(RAG_SPECS):] == [spec.name for spec in RAG_SPECS]
    assert bridge.calls == [] and bridge.pause_calls == 0
    assert index.calls == [("conditions", "pol_commonwealth", {"tag": "POL"})]
    result = json.loads(model.seen[1][-1]["content"][0]["content"][0]["text"])
    assert result["mode"] == "evaluation"
    assert any(isinstance(e, Progress) and e.text_pl == "Sprawdzam warunki w plikach gry…" for e in events)
    assert agent.knowledge.rag is agent.rag


async def test_agent_validates_rag_input():
    bad = ToolUse("r1", "game_choice_effects", {"kind": "buildings", "names": ["a"]})
    index = FakeIndex()
    agent, _b, model, _e, _t = recording_agent([tool_turn(bad), text_turn("ok")], rag=RagTools(index))
    await agent.ask(1, "x")
    assert model.seen[1][-1]["content"][0]["is_error"] is True and index.calls == []


# --------------------------------------------------------------------------- knowledge_search

@pytest.fixture
def kb(tmp_path: Path) -> KnowledgeBase:
    return KnowledgeBase(tmp_path / "wiedza", seed_dir=None, today=lambda: date(2026, 12, 10))


def test_knowledge_search_without_rag_is_unchanged(kb):
    empty = payload(KnowledgeTools(kb).call("knowledge_search", {"query": "rzeczpospolita"}))
    assert set(empty) == {"notes", "hint"} and empty["notes"] == []


def test_knowledge_search_adds_game_files_when_no_notes(kb):
    index = FakeIndex()
    found = payload(KnowledgeTools(kb, rag=RagTools(index)).call("knowledge_search", {"query": "rzeczpospolita"}))
    assert found["notes"] == [] and found["hint"]
    assert index.calls == [("search", "rzeczpospolita", 3, True)]
    assert [item["label"] for item in found["game_files"]] == [GAME_FILE_LABEL]
    assert found["game_files"][0]["cite"] == "decisions/TheCommonwealth.txt:3-156"


def test_knowledge_search_adds_game_files_only_for_fact_shelf_when_notes_exist(kb):
    kb.save(title="Rzeczpospolita z Litwą", kind="strategia", body="Rada o Rzeczypospolitej.", tags=["POL"],
            sources=[{"url": "https://eu4.paradoxwikis.com/Poland"}], confidence="pewne")
    index = FakeIndex()
    tools = KnowledgeTools(kb, rag=RagTools(index))
    plain = payload(tools.call("knowledge_search", {"query": "rzeczpospolita"}))
    assert plain["notes"] and "game_files" not in plain and index.calls == []
    facts = payload(tools.call("knowledge_search", {"query": "rzeczpospolita", "shelf": SHELF_FACTS}))
    assert facts["game_files"] and index.calls == [("search", "rzeczpospolita", 3, True)]


def test_knowledge_search_survives_broken_index(kb):
    found = payload(KnowledgeTools(kb, rag=RagTools(FakeIndex(fail=True))).call("knowledge_search", {"query": "x1"}))
    assert set(found) == {"notes", "hint"}


# --------------------------------------------------------------------------- runtime i prompt

def test_runtime_without_index_has_no_rag(collected, monkeypatch):  # noqa: F811
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings(), rag_factory=lambda: None)
    rt.start()
    try:
        assert wait_for(events, StatusChanged)[0].code == "ready"
        assert rt.rag is None and rt.agent.rag is None
    finally:
        rt.shutdown()


def test_runtime_passes_index_to_agent_and_survives_broken_factory(collected, monkeypatch):  # noqa: F811
    events, sink = collected
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")
    tools = RagTools(FakeIndex())
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings(), rag_factory=lambda: tools)
    rt.start()
    try:
        wait_for(events, StatusChanged)
        assert rt.rag is tools and rt.agent.rag is tools and rt.agent.knowledge.rag is tools
    finally:
        rt.shutdown()

    def broken():
        raise OSError("dysk")

    events.clear()
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings(), rag_factory=broken)
    rt.start()
    try:
        assert wait_for(events, StatusChanged)[0].code == "ready" and rt.agent.rag is None
    finally:
        rt.shutdown()


def test_runtime_with_fake_bridge_does_not_look_for_the_index(collected, monkeypatch):  # noqa: F811
    _events, sink = collected
    called = []
    monkeypatch.setattr(runtime_mod, "_default_rag", lambda: called.append(1))
    rt = runtime_mod.SupporterRuntime(sink, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings())
    assert rt._rag_factory() is None and called == []


def test_prompt_points_numbers_to_the_index_first():
    tools_part = SYSTEM_PROMPT[:SYSTEM_PROMPT.index("Jak działasz")]
    for name in ("game_facts_search", "game_conditions", "game_modifier_sources", "game_choice_effects"):
        assert name in tools_part
    assert tools_part.index("game_facts_search") < tools_part.index("game_file_read")


# --------------------------------------------------------------------------- stan kraju z przeglądu

from tests.supporter.test_rag_facts import OVERVIEW  # noqa: E402 - prawdziwy format tekstu przeglądu


def test_overview_facts_fill_conditions_and_given_facts_win():
    index = FakeIndex()
    tools = RagTools(index)
    tools.observe_overview(ToolOutcome([{"type": "text", "text": OVERVIEW}]))
    assert tools.overview_facts["tag"] == "POL"
    out = payload(tools.call("game_conditions", {"symbol": "pol_commonwealth", "facts": {"stability": 3}}))
    used = index.calls[-1][2]
    assert used["tag"] == "POL" and used["stability"] == 3  # facts modelu nadpisują przegląd
    assert out["state_from"].startswith("game_country_overview (POL") and out["state_from"].endswith("+ facts")
    other = payload(tools.call("game_conditions", {"symbol": "pol_commonwealth", "facts": {"tag": "BOH"}}))
    assert index.calls[-1][2] == {"tag": "BOH"} and "not BOH" in other["state_from"]  # bez stanu Polski
    tools.new_conversation()
    tools.call("game_conditions", {"symbol": "pol_commonwealth"})
    assert index.calls[-1][2] is None


def test_unreadable_overview_keeps_previous_facts():
    tools = RagTools(FakeIndex())
    tools.observe_overview(ToolOutcome([{"type": "text", "text": OVERVIEW}]))
    tools.observe_overview(ToolOutcome([{"type": "text", "text": "coś innego"}]))
    assert tools.overview_facts["tag"] == "POL"


async def test_agent_passes_overview_state_to_conditions():
    index = FakeIndex()
    overview = ToolUse("o1", "game_country_overview", {})
    check = ToolUse("c1", "game_conditions", {"symbol": "pol_commonwealth"})
    agent, bridge, _model, _events, _seen = recording_agent(
        [tool_turn(overview), tool_turn(check), text_turn("ok")], rag=RagTools(index))

    async def specs():
        return [ToolSpec("game_country_overview", "overview", {"type": "object", "properties": {}}, "read")]

    async def call(name, args):
        bridge.calls.append((name, args))
        return ToolOutcome([{"type": "text", "text": OVERVIEW}])

    bridge.tool_specs, bridge.call = specs, call
    await agent.ask(1, "Czy mogę utworzyć Rzeczpospolitą?")
    assert bridge.calls == [("game_country_overview", {})]
    assert index.calls[-1][0] == "conditions" and index.calls[-1][2]["tag"] == "POL"
    agent.reset()
    assert agent.rag.overview_facts == {}


async def test_action_in_game_forgets_overview_state():
    index = FakeIndex()
    tools = RagTools(index)
    overview = ToolUse("o1", "game_country_overview", {})
    click = ToolUse("k1", "tongs_ui_click", {"selector": "x"})
    agent, bridge, _model, _events, _seen = recording_agent(
        [tool_turn(overview), tool_turn(click), text_turn("ok")], rag=tools)
    plain_specs, plain_call = bridge.tool_specs, bridge.call

    async def specs():
        return [*await plain_specs(),
                ToolSpec("game_country_overview", "overview", {"type": "object", "properties": {}}, "read")]

    async def call(name, args):
        if name == "game_country_overview":
            return ToolOutcome([{"type": "text", "text": OVERVIEW}])
        return await plain_call(name, args)

    bridge.tool_specs, bridge.call = specs, call
    await agent.ask(1, "x")
    assert tools.overview_facts == {}  # po kliknięciu (act) stary odczyt nie obowiązuje


def test_long_route_keeps_destination_and_conditions_keep_allow():
    class Long(FakeIndex):
        def province_route(self, origin, destination, allow_sea=False):
            return {"path": [{"id": i, "name": f"P{i}"} for i in range(38)], "steps": 37}

        def conditions(self, symbol, facts=None):
            return {"symbol": symbol, "mode": "evaluation",
                    "report": "## potential\n" + "x" * 3000 + "\n## Warunki wykonania (allow)\nkoniec"}

    tools = RagTools(Long())
    route = payload(tools.call("game_province_route", {"origin": "a", "destination": "b"}))
    assert len(route["path"]) == 38 and route["path"][-1]["name"] == "P37"
    report = payload(tools.call("game_conditions", {"symbol": "x"}))["report"]
    assert "allow" in report and report.endswith("koniec")


def test_choice_comparison_keeps_every_difference_in_short_form():
    class Ideas(FakeIndex):
        def choice_effects(self, kind, names):
            mods = [{"key": f"m{i}", "label_pl": f"modyfikator {i}", "shown": "+5%", "line": 100 + i}
                    for i in range(25)]
            option = {"symbol": "quality_ideas", "title": "Quality Ideas", "source_path": "common/ideas/a.txt",
                      "lines": [1, 90], "modifiers": mods,
                      "parts": [{"part": "idea 1", "title": "Private to Marshal", "modifiers": mods}]}
            return {"kind": kind, "options": [option, {**option, "symbol": "quantity_ideas"}],
                    "differences": [{"key": f"m{i}", "label_pl": f"modyfikator {i}",
                                     "by_option": {"quality_ideas": "+5%", "quantity_ideas": None}}
                                    for i in range(40)]}

    data = payload(RagTools(Ideas()).call("game_choice_effects", {"kind": "idea_groups", "names": ["a", "b"]}))
    assert len(data["differences"]) == 40 and data["differences"][0] == "modyfikator 0: quality_ideas=+5%, quantity_ideas=—"
    option = data["options"][0]
    assert "modifiers" not in option and option["cite"] == "common/ideas/a.txt:1-90"
    assert option["parts"][0]["effects"][0] == "modyfikator 0 +5% (l. 100)"
