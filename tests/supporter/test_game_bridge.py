from __future__ import annotations

import base64
import contextlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, ImageContent, TextContent, Tool, ToolAnnotations

from eu4_supporter.contracts import GameBridge
from eu4_supporter.game.bridge import (
    ADVISOR_TOOLS,
    CONSENT_TOOLS,
    EXCLUDED_TOOLS,
    MAX_TEXT_CHARS,
    MSG_MENU,
    MSG_NO_GAME,
    MSG_NO_INPUT,
    PROPOSAL_ONLY,
    TongsGameBridge,
    act_summary,
    to_outcome,
)
from eu4_supporter.game.procedures import PROCEDURE_NAMES, PROCEDURE_SPECS

# Command types as tongs-mcp 0.37 declares them (tool_commands()).
TYPES = {
    "tongs_state": "read", "tongs_ready": "input", "tongs_window": "read", "tongs_threads": "read",
    "tongs_journal": "read", "tongs_frames": "read", "tongs_screenshot": "read", "tongs_wait_until": "read",
    "tongs_run_until": "input", "tongs_cancel": "read", "tongs_pause": "input", "tongs_resume": "input",
    "tongs_speed": "input", "tongs_key": "input", "tongs_text": "input", "tongs_move": "input",
    "tongs_click_point": "input", "tongs_scroll": "input", "tongs_release": "read", "tongs_ui_find": "read",
    "tongs_ui_tree": "read", "tongs_ui_click": "input", "tongs_province": "read", "tongs_country": "read",
    "tongs_player": "read", "tongs_selection": "read", "tongs_units": "read", "tongs_cursor": "read",
    "tongs_unit_drill": "input", "tongs_unit_split": "input", "tongs_unit_merge": "input",
    "tongs_province_open": "client_call", "tongs_province_goto": "client_call", "tongs_map_mode": "client_call",
    "tongs_event_list": "read", "tongs_event_choose": "input", "tongs_console": "game_call",
    "tongs_save_load": "game_call", "tongs_raw": "game_call",
}

STATE_RUNNING = {"ok": True, "in_game": True, "date": "1444.11.11", "paused": False, "speed": 3}
STATE_PAUSED = {**STATE_RUNNING, "paused": True}

Answer = dict[str, Any] | Exception | Callable[[dict[str, Any]], Any] | CallToolResult


def result(answer: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(answer))],
        structured_content=answer,
        is_error=answer.get("ok") is not True,
    )


class FakeServer:
    """Stands in for tongs_mcp's MCPServer: list_tools() and call_tool() with MCP types."""

    def __init__(self, answers: dict[str, Answer] | None = None) -> None:
        self.answers: dict[str, Answer] = answers or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.listed = 0

    async def list_tools(self) -> list[Tool]:
        self.listed += 1
        tools = []
        for name, kind in reversed(TYPES.items()):  # any order: the bridge sorts
            read = kind == "read"
            tools.append(Tool(
                name=name,
                description=f"{name} description",
                input_schema={"type": "object", "properties": {}, "title": f"{name}Arguments"},
                annotations=ToolAnnotations(read_only_hint=read, destructive_hint=not read),
            ))
        return tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((name, arguments))
        answer = self.answers.get(name, {"ok": True})
        if callable(answer) and not isinstance(answer, Exception):
            answer = answer(arguments)
        if isinstance(answer, Exception):
            raise answer
        return result(answer) if isinstance(answer, dict) else answer

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def game(tmp_path: Path) -> Path:
    root = tmp_path / "eu4"
    write(root / "anvil" / "data" / "tongs" / "settings.toml", "enabled = true\ninput = true\n")
    write(root / "localisation" / "countries_l_english.yml", '﻿l_english:\n POL:0 "Poland"\n')
    write(root / "localisation" / "prov_names_l_english.yml", '﻿l_english:\n PROV262:0 "Krakow"\n')
    write(root / "events" / "flavorPOL.txt", "namespace = flavor_pol\ncountry_event = {\n\tid = flavor_pol.5\n}\n")
    write(root / "common" / "buildings" / "00_buildings.txt", "marketplace = {\n\tcost = 100\n}\n")
    return root


def make(server: FakeServer, game: Path | None) -> TongsGameBridge:
    """With every tool, also those that change the game (the model never gets those: ``make_advisor``)."""
    return TongsGameBridge(lambda: server, game, command_types=lambda: TYPES, find_dir=lambda: None, read_only=False)


def make_advisor(server: FakeServer, game: Path | None) -> TongsGameBridge:
    """As the app makes it."""
    return TongsGameBridge(lambda: server, game, command_types=lambda: TYPES, find_dir=lambda: None)


# --------------------------------------------------------------------------- tool specs

async def test_specs_exclude_dangerous_tools_and_sort(game: Path) -> None:
    server = FakeServer()
    bridge = make(server, game)
    assert GameBridge in type(bridge).__mro__
    specs = await bridge.tool_specs()
    names = [s.name for s in specs]
    assert names == sorted(names)
    assert not EXCLUDED_TOOLS & set(names)
    assert {"game_screenshot", "game_files_search", "game_file_read"} <= set(names)
    assert {"game_ui_read", "game_ui_windows", "game_tooltip"} <= set(names)
    assert "tongs_ui_tree" not in names and "tongs_ui_find" in names
    assert len(names) == len(TYPES) - len(EXCLUDED_TOOLS) + 7 + len(PROCEDURE_NAMES)
    assert PROCEDURE_NAMES <= set(names)
    kinds = {s.name: s.kind for s in specs}
    assert kinds["tongs_state"] == kinds["tongs_ui_find"] == kinds["game_screenshot"] == "read"
    assert kinds["tongs_ui_click"] == kinds["tongs_province_open"] == kinds["tongs_pause"] == "act"
    spec = next(s for s in specs if s.name == "tongs_state")
    assert spec.description == "tongs_state description"
    assert spec.input_schema["type"] == "object"
    await bridge.tool_specs()
    assert server.listed == 1


# Everything that changes the player's country and nobody asked for, by its real name. The model must not even
# see these.
CHANGES_THE_GAME = {
    "tongs_ui_click", "tongs_click_point", "tongs_key", "tongs_text", "tongs_move", "tongs_event_choose",
    "tongs_unit_drill", "tongs_unit_split", "tongs_unit_merge", "tongs_pause", "tongs_resume", "tongs_speed",
    "game_advisors_fill", "game_diplomatic_action", "game_army_move", "game_armies_move", "game_alert_dismiss",
    "game_parliament_debate",
}
# What it may propose: the player agrees first (test_consent_execution.py).
PROPOSED = {
    "game_advisor_hire", "game_rivals_set", "game_estate_privilege_grant", "game_crown_land", "game_budget_set",
    "game_general_recruit", "game_edict_set",
}


async def test_the_model_gets_tools_that_look_and_proposals(game: Path) -> None:
    specs = await make_advisor(FakeServer(), game).tool_specs()
    names = {s.name for s in specs}
    assert CONSENT_TOOLS == PROPOSED and not ADVISOR_TOOLS & CONSENT_TOOLS
    assert names == ADVISOR_TOOLS | CONSENT_TOOLS  # every name on the lists exists, nothing else gets in
    assert not names & (CHANGES_THE_GAME | EXCLUDED_TOOLS)
    # "read" tools run at once, without a pause or a "changed in the game" entry; never one that changes the game
    assert {s.name: s.kind for s in specs} == {n: "propose" if n in PROPOSED else "read" for n in names}
    # a new procedure has to be put on one side or the other
    assert {s.name for s in PROCEDURE_SPECS} - names - CHANGES_THE_GAME == {"game_estates"}   # its part of the report replaced it
    assert not names & {"tongs_state", "tongs_player", "game_estates"}   # the program reads all this by itself
    for spec in specs:   # when to use it and when not
        assert spec.kind == "propose" or "Use it" in spec.description and "Do not use it" in spec.description, spec.name


async def test_proposals_say_so_and_take_only_what_the_player_agrees_to(game: Path) -> None:
    specs = {s.name: s for s in await make_advisor(FakeServer(), game).tool_specs() if s.kind == "propose"}
    assert PROPOSAL_ONLY.startswith("PROPOSAL ONLY: nothing happens in the game when you call this.")
    for spec in specs.values():
        assert spec.description.startswith(PROPOSAL_ONLY), spec.name
        assert not {"keep_open", "candidate", "assign_to", "replace"} & set(spec.input_schema["properties"]), spec.name
        assert spec.input_schema["additionalProperties"] is False
    assert specs["game_advisor_hire"].input_schema["required"] == ["slot", "name"]
    # the procedures themselves keep their arguments
    assert "keep_open" in next(s for s in PROCEDURE_SPECS if s.name == "game_budget_set").input_schema["properties"]


async def test_the_tool_list_is_the_same_to_the_byte_every_time(game: Path) -> None:
    """It is paid for in every prompt: another byte and the whole prompt cache is written again."""
    def packed(specs: list[Any]) -> str:
        return json.dumps([[s.name, s.description, s.input_schema, s.kind] for s in specs])

    bridge = make_advisor(FakeServer(), game)
    first = packed(await bridge.tool_specs())
    await bridge.plan("game_budget_set", {"slider": "colonial", "percent": 0})
    assert packed(await bridge.tool_specs()) == first == packed(await make_advisor(FakeServer(), game).tool_specs())


async def test_the_app_makes_the_bridge_that_only_looks_and_proposes() -> None:
    from eu4_supporter import runtime
    assert {s.name for s in await runtime._default_bridge().tool_specs()} <= ADVISOR_TOOLS | CONSENT_TOOLS


@pytest.mark.parametrize("name", sorted(PROPOSED))
async def test_a_proposal_called_as_a_tool_sends_nothing_to_the_game(game: Path, name: str) -> None:
    for bridge_of in (make, make_advisor):
        server = FakeServer()
        for args in ({}, {"slot": "adm", "name": "Jan Judycki"}, {"slider": "colonial", "percent": 0}):
            outcome = await bridge_of(server, game).call(name, args)
            assert outcome.is_error and "after the player agrees" in outcome.content[0]["text"]
        assert server.calls == []


@pytest.mark.parametrize("name", sorted(CHANGES_THE_GAME))
async def test_a_tool_that_changes_the_game_is_refused_even_when_asked_for_by_name(game: Path, name: str) -> None:
    server = FakeServer()
    outcome = await make_advisor(server, game).call(name, {})
    assert outcome.is_error and "Unknown tool" in outcome.content[0]["text"]
    assert server.calls == []


async def test_prompt_and_tool_descriptions_name_only_tools_the_model_has(game: Path) -> None:
    import re

    from eu4_supporter.agent.prompts import SYSTEM_PROMPT
    known = {s.name for s in await make(FakeServer(), game).tool_specs()}
    specs = await make_advisor(FakeServer(), game).tool_specs()
    for where, text in [("prompt", SYSTEM_PROMPT), *((s.name, f"{s.description} {s.input_schema}") for s in specs)]:
        missing = set(re.findall(r"\b(?:game|tongs)_[a-z_]+", text)) & known - ADVISOR_TOOLS - CONSENT_TOOLS
        assert not missing, (where, missing)


async def test_kind_falls_back_to_annotations(game: Path) -> None:
    bridge = TongsGameBridge(lambda: FakeServer(), game, command_types=lambda: {}, find_dir=lambda: None,
                             read_only=False)
    kinds = {s.name: s.kind for s in await bridge.tool_specs()}
    assert kinds["tongs_country"] == "read"
    assert kinds["tongs_key"] == "act"


async def test_without_tongs_only_own_tools(game: Path) -> None:
    def broken() -> Any:
        raise ImportError("No module named 'tongs_mcp'")

    bridge = TongsGameBridge(broken, game, command_types=lambda: TYPES, find_dir=lambda: None, read_only=False)
    assert [s.name for s in await bridge.tool_specs()] == sorted([
        "game_events", "game_file_read", "game_files_search", "game_screenshot", "game_tooltip", "game_ui_read",
        "game_ui_windows", *PROCEDURE_NAMES,
    ])
    assert (await bridge.call("game_close_windows", {})).is_error
    assert (await bridge.call("game_ui_windows", {})).is_error
    outcome = await bridge.call("game_screenshot", {})
    assert outcome.is_error
    status = await bridge.status()
    assert (status.code, status.message_pl) == ("no_game", MSG_NO_GAME)
    assert await bridge.open_events() == []
    assert await bridge.pause_for_agent() is False
    await bridge.stop_input()


# --------------------------------------------------------------------------- call

async def test_unknown_and_excluded_tools_are_errors(game: Path) -> None:
    server = FakeServer()
    bridge = make(server, game)
    for name in ("tongs_console", "tongs_save_load", "nope"):
        outcome = await bridge.call(name, {})
        assert outcome.is_error and "Unknown tool" in outcome.content[0]["text"]
    assert server.calls == []


async def test_procedures_are_routed_with_their_own_summary(game: Path) -> None:
    server = FakeServer({"tongs_ui_tree": {"ok": True, "widgets": [{"name": "topbar", "visible": True}]}})
    bridge = make(server, game)
    outcome = await bridge.call("game_close_windows", {})
    assert not outcome.is_error, outcome.content
    assert outcome.summary == "Sprawdziłem okna gry: nic do zamknięcia"  # not overwritten by act_summary
    assert server.names() == ["tongs_ui_tree", "tongs_release"]  # tongs_ui_tree only inside the procedure
    bad = await bridge.call("game_advisor_hire", {"slot": "xyz"})
    assert bad.is_error and bad.summary == ""


async def test_read_tool_gives_compact_json_and_no_summary(game: Path) -> None:
    server = FakeServer({"tongs_country": {"ok": True, "tag": "POL", "name": "Polska"}})
    outcome = await make(server, game).call("tongs_country", {"tag": "POL"})
    assert not outcome.is_error and outcome.summary == ""
    assert outcome.content == [{"type": "text", "text": '{"ok": true, "tag": "POL", "name": "Polska"}'}]
    assert server.calls == [("tongs_country", {"tag": "POL"})]


@pytest.mark.parametrize(("name", "args", "summary"), [
    ("tongs_ui_click", {"selector": "DefaultConfirm/AgreeButton"}, "Potwierdziłem w okienku gry"),
    ("tongs_key", {"name": "f1"}, "Nacisnąłem F1"),
    ("tongs_text", {"text": "abc"}, "Wpisałem tekst"),
    ("tongs_event_choose", {"option": 2}, "Wybrałem opcję 2 w wydarzeniu"),
    ("tongs_province_open", {"province_id": 262}, "Otworzyłem prowincję Krakow"),
    ("tongs_province_goto", {"province_id": 9999}, "Pokazałem prowincję nr 9999"),
    ("tongs_map_mode", {"mode": "religion"}, "Przełączyłem mapę na tryb religii"),
    ("tongs_map_mode", {"mode": "player-cores.cores"}, "Przełączyłem tryb mapy"),
    ("tongs_unit_split", {}, "Podzieliłem armię"),
    ("tongs_unit_merge", {}, "Połączyłem armie"),
    ("tongs_unit_drill", {"start": True}, "Włączyłem musztrę armii"),
    ("tongs_pause", {}, "Zatrzymałem grę"),
    ("tongs_speed", {"speed": 5}, "Ustawiłem prędkość gry na 5"),
    ("tongs_click_point", {"x": 1, "y": 2, "button": "right"}, "Kliknąłem prawym przyciskiem w punkt na ekranie gry"),
    ("tongs_scroll", {"steps": 1}, "Przewinąłem kółkiem myszy"),
])
async def test_act_summaries(game: Path, name: str, args: dict[str, Any], summary: str) -> None:
    server = FakeServer()
    outcome = await make(server, game).call(name, args)
    assert not outcome.is_error
    assert outcome.summary == summary
    assert "\n" not in outcome.summary
    assert "tongs_release" not in server.names()  # the agent may keep going; stop_input releases


async def test_failed_act_has_no_summary(game: Path) -> None:
    server = FakeServer({"tongs_ui_click": {"ok": False, "error": "not_found"}})
    outcome = await make(server, game).call("tongs_ui_click", {"selector": "x"})
    assert outcome.is_error and outcome.summary == ""
    assert "not_found" in outcome.content[0]["text"]


async def test_tool_error_becomes_is_error(game: Path) -> None:
    server = FakeServer({"tongs_key": ToolError("tongs_key: name: String should match pattern")})
    outcome = await make(server, game).call("tongs_key", {"name": "BAD"})
    assert outcome.is_error
    assert outcome.content == [{"type": "text", "text": "tongs_key: name: String should match pattern"}]


async def test_unexpected_exception_never_escapes(game: Path) -> None:
    server = FakeServer({"tongs_units": lambda args: object.__getattribute__(None, "boom")})
    outcome = await make(server, game).call("tongs_units", {})
    assert outcome.is_error


async def test_the_model_gets_facts_without_the_plumbing(game: Path) -> None:
    answer = {**STATE_PAUSED, "command": "province", "id": 183, "pid": 7, "process_start_ms": 1, "frame": 9, "queued_ms": 4,
              "nested": {"id": 5, "date": "1445.1.1"}}
    text = (await make(FakeServer({"tongs_province": answer}), game).call("tongs_province", {"province_id": 183})).content[0]["text"]
    assert json.loads(text) == {**STATE_PAUSED, "id": 183, "nested": {"id": 5, "date": "1445.1.1"}}
    held = {**STATE_PAUSED, "paused_flag": False}   # stoi przez wydarzenie albo menu, a nie przez pauzę gracza
    text = (await make(FakeServer({"tongs_state": held}), game).call("tongs_state", {})).content[0]["text"]
    assert json.loads(text) == held


async def test_the_model_is_not_asked_for_a_process_id_it_cannot_see(game: Path) -> None:
    server = FakeServer()
    listed = await server.list_tools()
    scroll = next(tool for tool in listed if tool.name == "tongs_scroll")
    scroll.description = "Turn the wheel.\n\nWith expect_pid (and expect_start_ms), the call first checks the process."
    scroll.input_schema = {"type": "object", "properties": {"steps": {"type": "integer"}, "expect_pid": {}, "expect_start_ms": {}}}

    async def list_tools() -> list[Tool]:
        return listed

    server.list_tools = list_tools  # type: ignore[method-assign]
    spec = next(s for s in await make(server, game).tool_specs() if s.name == "tongs_scroll")
    assert spec.description == "Turn the wheel." and list(spec.input_schema["properties"]) == ["steps"]


async def test_long_text_is_truncated(game: Path) -> None:
    long = {"ok": True, "widgets": "x" * (MAX_TEXT_CHARS + 500)}
    outcome = await make(FakeServer({"tongs_ui_find": long}), game).call("tongs_ui_find", {"selector": "//x"})
    text = outcome.content[0]["text"]
    full = len(json.dumps(long, separators=(", ", ": ")))
    assert text.endswith(f"[ucięto {full - MAX_TEXT_CHARS} znaków]")
    assert len(text) < MAX_TEXT_CHARS + 40


def test_to_outcome_shapes() -> None:
    png = base64.b64encode(b"\x89PNG").decode()
    mcp = CallToolResult(
        content=[TextContent(type="text", text='{"ok": true}'), ImageContent(type="image", data=png, mime_type="image/png")],
        is_error=False,
    )
    outcome = to_outcome(mcp)
    assert outcome.content == [
        {"type": "text", "text": '{"ok": true}'},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png}},
    ]
    assert to_outcome({"ok": False, "error": "x"}).is_error
    assert to_outcome({"content": [{"type": "text", "text": "hi"}], "isError": True}).is_error
    assert to_outcome([TextContent(type="text", text="plain")]).content == [{"type": "text", "text": "plain"}]
    assert to_outcome(CallToolResult(content=[], is_error=False)).content == [{"type": "text", "text": "(no output)"}]


def test_act_summary_without_names() -> None:
    assert act_summary("tongs_province_open", {"province_id": 1}) == "Otworzyłem prowincję nr 1"
    assert act_summary("tongs_something_new", {}) == "Wykonałem działanie w grze"


# --------------------------------------------------------------------------- status

async def test_status_no_game_when_pipe_missing(game: Path) -> None:
    missing = ToolError("Error executing tool tongs_state: the pipe \\\\.\\pipe\\tongs is not there: start EU4")
    status = await make(FakeServer({"tongs_state": missing}), game).status()
    assert (status.code, status.message_pl) == ("no_game", MSG_NO_GAME)


async def test_status_no_answer_is_no_game_too(game: Path) -> None:
    status = await make(FakeServer({"tongs_state": ToolError("no answer within the read timeout")}), game).status()
    assert status.code == "no_game" and status.message_pl != MSG_NO_GAME


async def test_status_menu(game: Path) -> None:
    status = await make(FakeServer({"tongs_state": {"ok": True, "in_game": False}}), game).status()
    assert (status.code, status.message_pl, status.date) == ("menu", MSG_MENU, None)


async def test_status_no_input(game: Path) -> None:
    write(game / "anvil" / "data" / "tongs" / "settings.toml", "enabled = true\ninput = false\n")
    server = FakeServer({"tongs_state": STATE_PAUSED, "tongs_player": {"ok": True, "tag": "POL"}})
    status = await make(server, game).status()
    assert status.code == "no_input"
    assert status.message_pl == MSG_NO_INPUT and "\n" not in MSG_NO_INPUT
    assert "Ctrl+Shift+F12" in status.message_pl
    assert status.date == "1444.11.11" and status.player_tag == "POL"


async def test_status_suspended(game: Path) -> None:
    server = FakeServer({"tongs_state": {"ok": False, "error": "suspended", "message": "ironman"}})
    assert (await make(server, game).status()).code == "suspended"


async def test_status_ok_with_player_cached_per_date(game: Path) -> None:
    state = dict(STATE_PAUSED)
    server = FakeServer({"tongs_state": lambda args: state, "tongs_player": {"ok": True, "tag": "POL"}})
    bridge = make(server, game)
    status = await bridge.status()
    assert status.code == "ok"
    assert (status.date, status.player_tag, status.player_name, status.paused) == ("1444.11.11", "POL", "Poland", True)
    await bridge.status()
    assert server.names().count("tongs_player") == 1
    state["date"] = "1444.11.12"
    await bridge.status()
    assert server.names().count("tongs_player") == 2


async def test_status_names_the_run_of_the_game(game: Path) -> None:
    state = {**STATE_PAUSED, "session": 3, "process_start_ms": 1796923561841}
    server = FakeServer({"tongs_state": lambda args: state, "tongs_player": {"ok": True, "tag": "POL"}})
    bridge = make(server, game)
    assert (await bridge.status()).run == "1796923561841-3"
    del state["session"]
    assert (await bridge.status()).run is None
    state.update(in_game=False, session=3)
    assert (await bridge.status()).run is None


async def test_another_campaign_on_the_same_day_is_another_country(game: Path) -> None:
    """Every campaign starts on 1444.11.11: cached by the date alone, the second one kept the first one's tag."""
    state = {**STATE_PAUSED, "session": 1, "process_start_ms": 1000}
    player = {"ok": True, "tag": "POL"}
    bridge = make(FakeServer({"tongs_state": lambda args: state, "tongs_player": lambda args: player}), game)
    assert (await bridge.status()).player_tag == "POL"
    state["session"], player["tag"] = 2, "JAP"
    assert (await bridge.status()).player_tag == "JAP"


async def test_status_without_game_dir_skips_settings() -> None:
    server = FakeServer({"tongs_state": STATE_RUNNING, "tongs_player": {"ok": True, "tag": "POL"}})
    status = await make(server, None).status()
    assert status.code == "ok" and status.player_tag == "POL" and status.player_name is None


# --------------------------------------------------------------------------- pause / resume / stop

async def test_pause_and_resume_when_running(game: Path) -> None:
    server = FakeServer({"tongs_state": STATE_RUNNING})
    bridge = make(server, game)
    assert await bridge.pause_for_agent() is True
    assert "tongs_pause" in server.names()
    await bridge.resume_after_agent()
    assert server.names()[-1] == "tongs_resume"
    calls = len(server.calls)
    await bridge.resume_after_agent()  # only once
    assert len(server.calls) == calls


async def test_no_pause_when_already_paused_or_not_ok(game: Path) -> None:
    server = FakeServer({"tongs_state": STATE_PAUSED})
    bridge = make(server, game)
    assert await bridge.pause_for_agent() is False
    await bridge.resume_after_agent()
    assert "tongs_pause" not in server.names() and "tongs_resume" not in server.names()

    menu = FakeServer({"tongs_state": {"ok": True, "in_game": False}})
    assert await make(menu, game).pause_for_agent() is False
    assert "tongs_pause" not in menu.names()


async def test_pause_refused(game: Path) -> None:
    server = FakeServer({"tongs_state": STATE_RUNNING, "tongs_pause": {"ok": False, "error": "input_disabled"}})
    bridge = make(server, game)
    assert await bridge.pause_for_agent() is False
    await bridge.resume_after_agent()
    assert "tongs_resume" not in server.names()


async def test_model_pause_takes_over(game: Path) -> None:
    server = FakeServer({"tongs_state": STATE_RUNNING})
    bridge = make(server, game)
    assert await bridge.pause_for_agent() is True
    await bridge.call("tongs_resume", {})
    await bridge.call("tongs_pause", {})  # the player asked the Supporter to pause: keep it paused
    await bridge.resume_after_agent()
    assert server.names().count("tongs_resume") == 1


async def test_stop_input_cancels_and_releases_swallowing_errors(game: Path) -> None:
    server = FakeServer({"tongs_cancel": ToolError("pipe gone"), "tongs_release": RuntimeError("boom")})
    await make(server, game).stop_input()
    assert server.names() == ["tongs_cancel", "tongs_release"]


# --------------------------------------------------------------------------- events

EVENT_LIST = {
    "ok": True,
    "events": [{
        "number": 1, "id": "flavor_pol.5", "title": "Jan Brożek", "description": "...",
        "options": [{"number": 1, "text": "Hire him", "enabled": True}],
    }],
}


async def test_open_events(game: Path) -> None:
    events = await make(FakeServer({"tongs_event_list": EVENT_LIST}), game).open_events()
    assert events == EVENT_LIST["events"]
    failing = FakeServer({"tongs_event_list": ToolError("pipe gone")})
    assert await make(failing, game).open_events() == []


async def test_events_tool_joins_the_options_with_their_effects_from_the_files(game: Path) -> None:
    write(game / "events" / "flavorPOL.txt",
          "namespace = flavor_pol\ncountry_event = {\n\tid = flavor_pol.5\n"
          "\toption = {\n\t\tname = \"EVTOPTA5\"\n\t\tadd_dip_power = 100\n\t}\n}\n")
    events = [{"number": 1, "id": "flavor_pol.5", "title": "Jan Brozek", "description": "A scholar.",
               "options": [{"number": 1, "text": "Hire him", "enabled": True, "option_key": "EVTOPTA5"},
                           {"number": 2, "text": "Ignore him", "enabled": False, "option_key": "EVTOPTB5"}]},
              {"number": 2, "id": "unknown.1", "title": "Odd", "options": []}]
    server = FakeServer({"tongs_event_list": {"ok": True, "events": events}})
    outcome = await make_advisor(server, game).call("game_events", {})
    body = outcome.content[0]["text"]
    assert not outcome.is_error
    assert "1. Hire him [EVTOPTA5]" in body and "2. Ignore him [EVTOPTB5] (disabled)" in body
    assert "about: event:flavor_pol.5)" in body  # gotowe wskazanie dla pamięci rad
    assert "add_dip_power = 100" in body and "Event 2: Odd" in body and "not found" in body
    assert server.names() == ["tongs_event_list"]


async def test_events_tool_leaves_out_what_the_player_cannot_pick(game: Path) -> None:
    write(game / "events" / "flavorPOL.txt",
          "country_event = {\n\tid = flavor_pol.5\n\toption = {\n\t\tname = \"A5\"\n\t\tadd_prestige = 1\n\t\tai_chance = { factor = 9 }\n\t}\n"
          "\toption = {\n\t\tname = \"B5\"\n\t\tadd_prestige = 2\n\t}\n}\n")

    async def read(key: str) -> str:
        options = [{"number": 1, "text": "Take it", "enabled": True, **({"option_key": key} if key else {})}]
        events = {"ok": True, "events": [{"number": 1, "id": "flavor_pol.5", "title": "T", "options": options}]}
        return (await make_advisor(FakeServer({"tongs_event_list": events}), game).call("game_events", {})).content[0]["text"]

    body = await read("A5")
    assert "add_prestige = 1" in body and "add_prestige = 2" not in body and "option B5: not offered now" in body
    assert "ai_chance" not in body
    assert "add_prestige = 2" in await read("")   # gra nie podała klucza: nie zgadujemy, której opcji nie ma


async def test_events_tool_without_events_or_game(game: Path) -> None:
    empty = await make_advisor(FakeServer({"tongs_event_list": {"ok": True, "events": []}}), game).call("game_events", {})
    assert not empty.is_error and empty.content[0]["text"] == "No event is open."
    gone = await make_advisor(FakeServer({"tongs_event_list": ToolError("pipe gone")}), game).call("game_events", {})
    assert gone.is_error  # „no event” and „I could not look” are two different answers


async def test_event_definition(game: Path) -> None:
    bridge = make(FakeServer(), game)
    text = await bridge.event_definition("flavor_pol.5")
    assert text is not None and "id = flavor_pol.5" in text
    assert await bridge.event_definition("flavor_pol.6") is None
    assert await make(FakeServer(), None).event_definition("flavor_pol.5") is None


# --------------------------------------------------------------------------- own tools

async def test_files_tools_through_bridge(game: Path) -> None:
    bridge = make(FakeServer(), game)
    found = await bridge.call("game_files_search", {"query": "marketplace", "path_prefix": "common/"})
    assert found.content[0]["text"] == "common/buildings/00_buildings.txt:1: marketplace = {"
    read = await bridge.call("game_file_read", {"path": "common/buildings/00_buildings.txt"})
    assert "2: \tcost = 100" in read.content[0]["text"]
    bad = await bridge.call("game_file_read", {"path": "../anvil/anvil.toml"})
    assert bad.is_error
    invalid = await bridge.call("game_files_search", {"query": "x", "max_results": 0})
    assert invalid.is_error and "game_files_search" in invalid.content[0]["text"]
    no_dir = await make(FakeServer(), None).call("game_file_read", {"path": "events/a.txt"})
    assert no_dir.is_error


def _png(path: Path, width: int, height: int) -> Path:
    from PySide6.QtGui import QColor, QImage

    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(200, 30, 30, 255))
    assert image.save(str(path), "PNG")
    return path


async def test_screenshot_is_scaled_jpeg(game: Path, tmp_path: Path) -> None:
    from PySide6.QtGui import QImage

    png = _png(tmp_path / "shot.png", 2400, 1200)
    server = FakeServer({"tongs_screenshot": {"ok": True, "path": str(png), "width": 2400, "height": 1200}})
    outcome = await make(server, game).call("game_screenshot", {})
    assert not outcome.is_error
    image, note = outcome.content
    assert image["type"] == "image" and image["source"]["media_type"] == "image/jpeg"
    data = base64.b64decode(image["source"]["data"])
    assert data[:2] == b"\xff\xd8"
    decoded = QImage.fromData(data, "JPEG")
    assert (decoded.width(), decoded.height()) == (1568, 784)
    assert "1.531" in note["text"]
    assert server.calls == [("tongs_screenshot", {})]


async def test_screenshot_small_is_not_upscaled(game: Path, tmp_path: Path) -> None:
    from eu4_supporter.game.screenshot import png_to_jpeg

    jpeg = png_to_jpeg(_png(tmp_path / "small.png", 300, 200))
    assert (jpeg.width, jpeg.height, jpeg.source_width) == (300, 200, 300)


async def test_screenshot_errors(game: Path, tmp_path: Path) -> None:
    failing = FakeServer({"tongs_screenshot": {"ok": False, "error": "capture_failed"}})
    assert (await make(failing, game).call("game_screenshot", {})).is_error
    missing = FakeServer({"tongs_screenshot": {"ok": True, "path": str(tmp_path / "gone.png")}})
    assert (await make(missing, game).call("game_screenshot", {})).is_error


# --------------------------------------------------------------------------- the real tongs_mcp server

class FakePipe:
    """A Tongs pipe connection for tongs_mcp.server.build_server(connect=...)."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = lines

    def raw(self, line: str) -> str:
        self.lines.append(line)
        if line == "ping":
            return json.dumps({"ok": True, "pid": 7, "process_start_ms": 1})
        if line.startswith("state"):
            return json.dumps(STATE_RUNNING)
        if line.startswith("player"):
            return json.dumps({"ok": True, "tag": "POL"})
        return json.dumps({"ok": True, "echo": line})

    def notifications(self, seconds: float | None = None, count: int | None = None):
        return iter(())

    def close(self) -> None:
        pass


async def test_with_real_tongs_server(game: Path) -> None:
    from tongs_mcp.server import build_server

    lines: list[str] = []
    bridge = TongsGameBridge(lambda: build_server(lambda: FakePipe(lines)), game, find_dir=lambda: None,
                             read_only=False)
    specs = {s.name: s for s in await bridge.tool_specs()}
    assert not EXCLUDED_TOOLS & specs.keys()
    assert specs["tongs_province_open"].kind == "act" and specs["tongs_country"].kind == "read"

    status = await bridge.status()
    assert (status.code, status.player_name, status.paused) == ("ok", "Poland", False)

    opened = await bridge.call("tongs_province_open", {"province_id": 262})
    assert not opened.is_error and opened.summary == "Otworzyłem prowincję Krakow"
    assert "province open 262" in lines

    refused = await bridge.call("tongs_key", {"name": "NOT A KEY"})
    assert refused.is_error and "nothing was sent" in refused.content[0]["text"]


# --------------------------------------------------------------------------- Tongs registry error

async def test_registry_error_becomes_one_polish_message(game: Path) -> None:
    from eu4_supporter.game.bridge import MSG_REGISTRY

    broken = {"ok": False, "error": "registry", "message": "the widget registry is unreadable"}
    server = FakeServer({"tongs_ui_tree": broken, "tongs_ui_find": broken})
    bridge = make(server, game)
    for name, args in (("game_ui_windows", {}), ("game_ui_read", {"selector": "topbar"}),
                       ("tongs_ui_find", {"selector": "topbar"}), ("game_close_windows", {}),
                       ("game_country_overview", {})):
        outcome = await bridge.call(name, args)
        assert outcome.is_error and outcome.content == [{"type": "text", "text": MSG_REGISTRY}], name
    assert MSG_REGISTRY.startswith("Gra przestała udostępniać Supporterowi odczyt okien. Zapisz grę")


async def test_registry_error_while_reading_all_windows(game: Path) -> None:
    from eu4_supporter.game.bridge import MSG_REGISTRY

    def tree(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("selector"):
            return {"ok": False, "error": "the widget registry is unreadable"}
        return {"ok": True, "widgets": [{"name": "topbar", "path": "topbar", "visible": True}]}

    bridge = make(FakeServer({"tongs_ui_tree": tree}), game)
    outcome = await bridge.call("game_ui_read", {})
    assert outcome.is_error and outcome.content[0]["text"] == MSG_REGISTRY


async def test_tooltip_hovers_with_the_real_mouse_blocked(game: Path) -> None:
    """Live 2026-12-10: an unguarded hover lost the pointer to the player's mouse; each try is one hold."""
    class Spy:
        engaged = False
        holds = 0

        @contextlib.contextmanager
        def hold(self) -> Iterator[None]:
            Spy.holds += 1
            self.engaged = True
            try:
                yield
            finally:
                self.engaged = False

    spy = Spy()
    inside: list[bool] = []
    server = FakeServer({
        "tongs_move": lambda a: inside.append(spy.engaged) or {"ok": True},
        "tongs_cursor": {"ok": True, "pointer": "tongs", "widget": "topbar/text_gold"},
        "tongs_ui_find": {"ok": True, "matches": [{"path": "ToolTip", "name": "ToolTip", "text": "Gold: 46"}]},
    })
    bridge = make(server, game)
    bridge._procedures.guard = spy
    outcome = await bridge.call("game_tooltip", {"x": 10, "y": 20})
    assert not outcome.is_error and "Gold: 46" in outcome.content[0]["text"]
    assert inside == [True, True] and Spy.holds == 1
    assert server.names()[-1] == "tongs_release"
