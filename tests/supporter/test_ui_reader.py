"""Zwięzły odczyt interfejsu (ui_reader) i narzędzia game_ui_* mostu, na atrapach Tongs.

Drzewa widżetów odtwarzają kształt odpowiedzi tongs_ui_tree zmierzony na grze 1.37.5
(Polska, 1444, angielskie UI): name, path, type, visible, rect, click_point, text, enabled, sprite.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from mcp_types import CallToolResult, TextContent

from eu4_supporter.game import ui_reader
from eu4_supporter.game.bridge import TongsGameBridge, act_summary, click_summary, key_phrase

# --------------------------------------------------------------------------- budowa drzew

_counter = iter(range(10_000))


def w(
    path: str,
    type_: str,
    text: str | None = None,
    *,
    children: list[dict[str, Any]] | None = None,
    enabled: bool | None = None,
    visible: bool = True,
    sprite: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    n = next(_counter)
    widget: dict[str, Any] = {
        "name": path.rsplit("/", 1)[-1],
        "path": path,
        "type": type_,
        "visible": visible,
        "rect": {"x": 100 + n, "y": 200 + n, "w": 60, "h": 24},
        "click_point": [130 + n, 212 + n],
    }
    if text is not None:
        widget["text"] = text
    if enabled is not None:
        widget["enabled"] = enabled
    if sprite is not None:
        widget["sprite"] = sprite
    widget.update(extra)
    widget["children"] = children or []
    return widget


def icon(path: str) -> dict[str, Any]:
    return w(path, "icon", sprite="GFX_some_background")


def scrollbar(path: str) -> dict[str, Any]:
    return w(path, "scrollbar", children=[
        w(f"{path}/slider", "button"), w(f"{path}/increment", "button"), w(f"{path}/decrement", "button"),
        icon(f"{path}/track"),
    ])


def slot(i: int, occupant: str) -> dict[str, Any]:
    base = f"countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[{i}]"
    return w(base, "window", children=[
        icon(f"{base}/background"),
        w(f"{base}/advisor_button", "button", enabled=True),
        icon(f"{base}/advisor_portrait"),
        w(f"{base}/advisor_name", "text", occupant),
    ])


def candidate(i: int, name: str, cost: str, effect: str, *, affordable: bool = True) -> dict[str, Any]:
    base = f"countrycourtview/court_select/court_select_slider/advisor_selection_entry[{i}]"
    return w(base, "window", children=[
        icon(f"{base}/entry_bg"),
        icon(f"{base}/portrait"),
        w(f"{base}/advisor_button", "button", enabled=affordable),
        w(f"{base}/name", "text", name),
        w(f"{base}/skill_value", "text", "+1"),
        w(f"{base}/value", "text", "1.00¤ monthly"),
        w(f"{base}/purchase_cost", "text", cost),
        w(f"{base}/effect", "text", effect),
        w(f"{base}/desc", "text", "Age: 34"),
        w(f"{base}/home", "text", "Born in Checiny."),
    ])


def court_window() -> dict[str, Any]:
    return w("countrycourtview", "window", children=[
        icon("countrycourtview/bg"),
        w("countrycourtview/close_button", "button"),
        w("countrycourtview/abilities_listbox", "listbox", children=[
            slot(1, "Jan Judycki"), slot(2, "No Advisor"), slot(3, "No Advisor"),
            scrollbar("countrycourtview/abilities_listbox/scrollbar"),
        ]),
        w("countrycourtview/court_select", "window", children=[
            w("countrycourtview/court_select/court_select_slider", "listbox", children=[
                candidate(1, "Jan Judycki", "15.2¤", "National Tax Modifier: +10.0%"),
                candidate(2, "Mikołaj Rej", "15.2¤", "Production Efficiency: +10.0%"),
                candidate(3, "Piotr Kmita", "45.6¤", "Stability Cost Modifier: -10.0%", affordable=False),
                candidate(4, "Anna Jagiellonka", "15.2¤", "Prestige: +1.00"),
            ]),
            w("countrycourtview/court_select/back_button", "button", "Back"),
            w("countrycourtview/court_select/hidden_hint", "text", "secret", visible=False),
        ]),
    ])


def diplomacy_window() -> dict[str, Any]:
    lst = "countrydiplomacyview/diploaction_list"

    def action(i: int, text: str, *, enabled: bool = True) -> dict[str, Any]:
        return w(f"{lst}/diploactionentry[{i}]", "window", children=[
            icon(f"{lst}/diploactionentry[{i}]/icon"),
            w(f"{lst}/diploactionentry[{i}]/button_diploaction", "button", text, enabled=enabled),
        ])

    def category(i: int, text: str) -> dict[str, Any]:
        return w(f"{lst}/diploactionentry_category[{i}]", "window", children=[
            w(f"{lst}/diploactionentry_category[{i}]/button_diploaction", "button", text),
            icon(f"{lst}/diploactionentry_category[{i}]/arrow"),
        ])

    return w("countrydiplomacyview", "window", children=[
        icon("countrydiplomacyview/bg"),
        w("countrydiplomacyview/close_button", "button"),
        w("countrydiplomacyview/country_name", "text", "Lithuania"),
        w("countrydiplomacyview/opinion", "text", "Opinion of us: §G+15§!"),
        w(lst, "listbox", children=[
            action(1, "Declare War"),
            category(1, "Alliance actions"),
            category(2, "Influence actions"),
            action(2, "Improve Relation"),
            action(3, "Send an Insult", enabled=False),
            category(3, "Relations actions"),
            category(4, "Dynastic actions"),
            category(5, "Covert actions"),
            category(6, "Economy actions"),
            scrollbar(f"{lst}/scrollbar"),
        ]),
    ])


def confirm_window() -> dict[str, Any]:
    return w("DefaultConfirm", "window", children=[
        icon("DefaultConfirm/bg"),
        w("DefaultConfirm/Title", "text", "Recruit Great Person"),
        w("DefaultConfirm/Description", "text",
          "Do you wish to recruit Jan Judycki?\nThis will cost us 15.20¤ and an additional 1.00¤ a month."),
        w("DefaultConfirm/AgreeButton", "button", "Ok"),
        w("DefaultConfirm/DeclineButton", "button", "Cancel"),
    ])


def topbar() -> dict[str, Any]:
    texts = {"text_gold": "58", "text_manpower": "8,632", "text_stability": "+0", "text_ADM": "42",
             "text_diplomats": "3/3", "PlayerNationText": "Poland"}
    return w("topbar", "window", children=[
        icon("topbar/bg"),
        w("topbar/player_shield", "shield", sprite="GFX_shield"),
        *(w(f"topbar/{name}", "text", value) for name, value in texts.items()),
        w("topbar/text_corruption", "text", ""),
    ])


def map_icon(i: int, kind: str = "unit") -> dict[str, Any]:
    return w(f"{kind}_mapicon[{i}]", "window", children=[w(f"{kind}_mapicon[{i}]/name", "text", "Armia z Kraków")])


# --------------------------------------------------------------------------- ui_reader: flatten

def test_court_window_is_short_and_clickable() -> None:
    read = ui_reader.flatten([court_window()])
    text = read.render()
    assert len(text) < 3000
    assert len(json.dumps(court_window())) > 3 * len(text)
    lines = text.splitlines()
    assert lines[0] == "[okno: countrycourtview]"
    assert "przycisk countrycourtview/close_button" in lines
    slot1 = "przycisk countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[1]/advisor_button — Jan Judycki"
    assert slot1 in lines
    entry3 = next(line for line in lines if "advisor_selection_entry[3]/advisor_button" in line)
    assert entry3 == (
        "przycisk countrycourtview/court_select/court_select_slider/advisor_selection_entry[3]/advisor_button "
        "[wyłączony] — Piotr Kmita | +1 | 1.00¤ monthly | 45.6¤ | Stability Cost Modifier: -10.0% | Age: 34 | "
        "Born in Checiny."
    )
    assert 'przycisk countrycourtview/court_select/back_button "Back"' in lines
    # no rects, sprites, icons, scrollbars or hidden widgets
    for noise in ("rect", "GFX_", "portrait", "entry_bg", "scrollbar/", "secret", "click_point"):
        assert noise not in "\n".join(lines[:-1])
    assert read.hidden == 1 and read.scrollbars == 5
    assert lines[-1].startswith("Pominięto: ") and "bez tekstu" in lines[-1] and "1 ukrytych" in lines[-1]


def test_diplomacy_window() -> None:
    read = ui_reader.flatten([diplomacy_window()])
    text = read.render()
    assert len(text) < 3000
    lines = text.splitlines()
    lst = "countrydiplomacyview/diploaction_list"
    assert f'przycisk {lst}/diploactionentry[2]/button_diploaction "Improve Relation"' in lines
    assert f'przycisk {lst}/diploactionentry[3]/button_diploaction "Send an Insult" [wyłączony]' in lines
    assert f'przycisk {lst}/diploactionentry_category[2]/button_diploaction "Influence actions"' in lines
    shared = next(line for line in lines if line.startswith("tekst countrydiplomacyview/: "))
    assert 'opinion "Opinion of us: +15"' in shared and 'country_name "Lithuania"' in shared  # colour codes gone
    assert read.texts()[f"{lst}/diploactionentry[2]/button_diploaction"] == "Improve Relation"


def test_confirm_dialog_multiline_and_not_grouped() -> None:
    lines = ui_reader.flatten([confirm_window()]).render().splitlines()
    assert lines[1:] == [
        'tekst DefaultConfirm/: Title "Recruit Great Person", Description "Do you wish to recruit Jan Judycki? | '
        'This will cost us 15.20¤ and an additional 1.00¤ a month."',
        'przycisk DefaultConfirm/: AgreeButton "Ok", DeclineButton "Cancel"',
        "Pominięto: 2 widżetów bez tekstu (ikony, tła, kontenery).",
    ]


def test_topbar_texts_shield_and_empty_text() -> None:
    lines = ui_reader.flatten([topbar()]).render().splitlines()
    assert any(line.startswith('tekst topbar/: text_gold "58", ') and 'text_diplomats "3/3"' in line for line in lines)
    assert "przycisk topbar/player_shield" in lines
    assert not any("text_corruption" in line for line in lines)


def test_map_icons_dropped_unless_targeted() -> None:
    roots = [topbar(), map_icon(1), map_icon(2, "fort")]
    read = ui_reader.flatten(roots)
    assert read.map_icons == 2 and "Armia z Kraków" not in read.render()
    assert "2 okien ikon na mapie" in read.render()
    kept = ui_reader.flatten([map_icon(1)], keep_map_icons=True)
    assert 'tekst unit_mapicon[1]/name "Armia z Kraków"' in kept.render()
    assert ui_reader.targets_map_icons("//unit_mapicon*") and not ui_reader.targets_map_icons("topbar")


def test_include_hidden_marks_hidden_and_stale_never_shown() -> None:
    root = w("box", "window", children=[
        w("box/hint", "text", "secret", visible=False),
        w("box/old", "button", "Old", stale=True),
    ])
    assert "secret" not in ui_reader.flatten([root]).render()
    shown = ui_reader.flatten([root], include_hidden=True).render()
    assert 'tekst box/hint "secret" [ukryty]' in shown
    assert "Old" not in shown and "1 nieaktualnych" in shown


def test_max_lines_cuts_and_says_so() -> None:
    read = ui_reader.flatten([court_window(), diplomacy_window()], max_lines=5)
    assert len(read.lines) == 5
    text = read.render()
    assert "[okno: countrydiplomacyview]" not in text
    assert f"Ucięto {read.cut} linijek ponad max_lines" in text and read.cut > 5


def test_row_with_two_buttons_is_not_grouped_and_missing_paths_are_built() -> None:
    row = {"name": "entry[1]", "type": "window", "visible": True, "children": [
        {"name": "a", "type": "button", "text": "A", "visible": True},
        {"name": "b", "type": "button", "text": "B", "visible": True},
        {"name": "label", "type": "text", "text": "L", "visible": True},
    ]}
    lines = ui_reader.flatten([{"name": "win", "type": "window", "children": [row]}]).render().splitlines()
    assert lines[1:3] == ['przycisk win/entry[1]/: a "A", b "B"', 'tekst win/entry[1]/label "L"']


def test_shared_lines_lose_nothing_and_never_mix_places_or_kinds() -> None:
    """Z linijki musi się dać odtworzyć pełny selektor każdego widżetu, bo model podaje go do game_tooltip."""
    row = w("eco/list/item[1]", "window", children=[w("eco/list/item[1]/name", "text", "Trade"), w("eco/list/item[1]/v", "text", "3.12")])
    other = w("eco/list/item[2]", "window", children=[w("eco/list/item[2]/name", "text", "Gold")])
    read = ui_reader.flatten([w("eco", "window", children=[
        w("eco/title", "text", "Economy"), w("eco/loan", "button", enabled=False), w("eco/close", "button"), row, other])])
    lines = read.render().splitlines()[1:-1]
    assert lines == ['tekst eco/title "Economy"', "przycisk eco/: loan [wyłączony], close",
                     'tekst eco/list/item[1]/: name "Trade", v "3.12"', 'tekst eco/list/item[2]/name "Gold"']
    assert len(read.lines) == 6   # max_lines dalej liczy widżety, nie linijki


def test_a_dialog_is_read_whole() -> None:
    long = "Our legitimacy will change by -5. " * 25
    assert long.strip() in ui_reader.flatten([w("DefaultDialog", "window", children=[
        w("DefaultDialog/Description", "text", long)])]).render()


def test_editbox_checkbox_and_depth_note() -> None:
    root = w("savewindow", "window", children=[
        w("savewindow/name_edit", "editbox", "Poland1444"),
        w("savewindow/ironman", "checkbox", checked=True),
        w("savewindow/deep", "window", children_count=7, children=[]),
    ])
    text = ui_reader.flatten([root], truncated=True).render()
    assert 'pole tekstowe savewindow/name_edit "Poland1444"' in text
    assert "pole wyboru savewindow/ironman [zaznaczone]" in text
    assert "7 widżetów za głęboko" in text and "Gra ucięła odpowiedź" in text


def test_empty_read() -> None:
    assert ui_reader.flatten([]).render() == "Brak przycisków ani tekstów do pokazania."


# --------------------------------------------------------------------------- ui_reader: windows, tooltip

def test_top_windows() -> None:
    roots = [
        w("ToolTip", "text", ""), w("outliner", "window"), w("topbar", "window"), map_icon(1), map_icon(2, "fort"),
        w("countryview", "window"), w("countrycourtview", "window"), w("menubar", "window"),
        w("oldview", "window", visible=False),
    ]
    read = ui_reader.top_windows(roots)
    assert read.windows == ["outliner", "topbar", "countryview", "countrycourtview", "menubar"]
    assert read.render() == (
        "Otwarte okna: outliner, topbar, countryview, countrycourtview, menubar\n"
        "Pominięto 2 okien ikon na mapie (armie, forty)."
    )
    roots[0] = w("ToolTip", "text", "Unlocked at\nNational Ideas (5)")
    assert "Podpowiedź (ToolTip): Unlocked at | National Ideas (5)" in ui_reader.top_windows(roots).render()
    assert ui_reader.window_selectors(roots) == ["ToolTip", "outliner", "topbar", "countryview", "countrycourtview",
                                                 "menubar"]


def test_tooltip_text_click_point_and_clean_text() -> None:
    matches = [{"path": "ToolTip", "visible": True, "text": "§YStability§!: +0\n\n  Base: 0 \nRuler: +0"}]
    assert ui_reader.tooltip_text(matches) == "Stability: +0\nBase: 0\nRuler: +0"
    assert ui_reader.tooltip_text([{"text": ""}]) == ""
    assert ui_reader.click_point({"click_point": [10, 20.4]}) == (10, 20)
    assert ui_reader.click_point({"click_point": {"x": 5, "y": 6}}) == (5, 6)
    assert ui_reader.click_point({}) is None
    assert ui_reader.clean_text("x" * 400).endswith("…") and len(ui_reader.clean_text("x" * 400)) == 300
    assert ui_reader.path_names("DefaultConfirm//AgreeButton[text~=a/b]") == ["defaultconfirm", "agreebutton"]


# --------------------------------------------------------------------------- journal lines

@pytest.mark.parametrize(("selector", "summary"), [
    ("DefaultConfirm/AgreeButton", "Potwierdziłem w okienku gry"),
    ("DefaultDiplomacyDialog/AgreeButton", "Potwierdziłem akcję dyplomatyczną"),
    ("//AgreeButton", "Potwierdziłem w okienku gry"),
    ("DefaultConfirm/DeclineButton", "Anulowałem okienko gry"),
    ("countrycourtview/close_button", "Zamknąłem okno"),
    ("countrydiplomacyview/close_button", "Zamknąłem okno"),
    ("countryview/countryview_tabs/tab_court", "Otworzyłem zakładkę: Dwór"),
    ("countryview/countryview_tabs/tab_ideas", "Otworzyłem zakładkę: Idee"),
    ("countryview/countryview_tabs/tab_unknown", "Otworzyłem zakładkę w oknie kraju"),
    ("topbar/player_shield", "Otworzyłem widok kraju"),
    ("//continue_game_button", "Wczytałem ostatni zapis"),
    ("countrycourtview/abilities_listbox/countrycourtview_abilitylistitem[2]/advisor_button",
     "Otworzyłem listę kandydatów na doradcę"),
    ("countrycourtview/court_select/court_select_slider/advisor_selection_entry[1]/advisor_button",
     "Wybrałem kandydata na doradcę"),
    ("provinceview//button_diploaction", "Otworzyłem dyplomację z krajem"),
    ("some_window/some_widget", "Kliknąłem w oknie gry"),
])
def test_click_summary_known_paths(selector: str, summary: str) -> None:
    assert act_summary("tongs_ui_click", {"selector": selector}) == summary


def test_click_summary_prefers_button_text() -> None:
    lst = "countrydiplomacyview/diploaction_list/diploactionentry[2]/button_diploaction"
    assert click_summary(lst, {"ok": True, "text": "Improve Relation"}) == "Kliknąłem „Improve Relation”"
    assert click_summary("//x", {"ok": True, "widget": {"path": lst, "text": "Send an Insult"}}) == (
        "Kliknąłem „Send an Insult”"
    )
    texts = {lst: "Improve Relation"}
    assert click_summary(lst, {"ok": True}, texts.get) == "Kliknąłem „Improve Relation”"
    # a bare "Ok"/"Close" says less than the known phrase
    assert click_summary("DefaultConfirm/AgreeButton", {"ok": True, "text": "Ok"}) == "Potwierdziłem w okienku gry"
    assert click_summary("x/y", {"ok": True, "text": "Ok"}) == "Kliknąłem „Ok”"
    # the clicked path from the answer counts for the known phrases
    assert click_summary("//AgreeButton", {"ok": True, "path": "DefaultDiplomacyDialog/AgreeButton"}) == (
        "Potwierdziłem akcję dyplomatyczną"
    )


@pytest.mark.parametrize(("key", "summary"), [
    ("escape", "Nacisnąłem Escape"),
    ("return", "Nacisnąłem Enter"),
    ("space", "Nacisnąłem spację"),
    ("f12", "Nacisnąłem F12"),
    ("b", "Nacisnąłem B"),
    ("ctrl+s", "Nacisnąłem Ctrl+S"),
    ("shift+left", "Nacisnąłem Shift i strzałkę w lewo"),
    ("page_up", "Nacisnąłem Page Up"),
    ("kp_minus", "Nacisnąłem minus"),
])
def test_key_phrases(key: str, summary: str) -> None:
    assert key_phrase(key) == summary


@pytest.mark.parametrize(("name", "args"), [
    ("tongs_ui_click", {"selector": "countrycourtview/court_select/back_button"}),
    ("tongs_ui_click", {"selector": "outliner//outliner_unit_entry[2]/outliner_standard"}),
    ("tongs_key", {"name": "kp_enter"}),
    ("tongs_key", {"name": "ctrl+shift+end"}),
    ("tongs_map_mode", {"mode": "trade_goods"}),
    ("tongs_map_mode", {"mode": "7"}),
    ("tongs_unit_drill", {"start": False}),
])
def test_summaries_carry_no_technical_names(name: str, args: dict[str, Any]) -> None:
    summary = act_summary(name, args)
    assert summary and "\n" not in summary
    for technical in ("_", "button", "tongs", "outliner", "kp", "/"):
        assert technical not in summary.lower()


# --------------------------------------------------------------------------- the bridge's own UI tools

def _result(answer: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(answer))],
        structured_content=answer,
        is_error=answer.get("ok") is not True,
    )


class FakeServer:
    """tongs_mcp's server stand-in: list_tools() and call_tool(); answers per tool or callable."""

    def __init__(self, answers: dict[str, Any] | None = None) -> None:
        self.answers = answers or {}
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        names = ["tongs_ui_tree", "tongs_ui_find", "tongs_ui_click", "tongs_move", "tongs_release",
                 "tongs_province", "tongs_province_open", "tongs_province_goto", "tongs_key"]
        return [{"name": n, "description": n, "input_schema": {"type": "object", "properties": {}}} for n in names]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.calls.append((name, dict(arguments)))
        answer = self.answers.get(name, {"ok": True})
        if callable(answer):
            answer = answer(arguments)
        if isinstance(answer, Exception):
            raise answer
        return _result(answer)

    def names(self) -> list[str]:
        return [n for n, _ in self.calls]


TYPES = {
    "tongs_ui_tree": "read", "tongs_ui_find": "read", "tongs_ui_click": "input", "tongs_move": "input",
    "tongs_release": "read", "tongs_province": "read", "tongs_province_open": "client_call",
    "tongs_province_goto": "client_call", "tongs_key": "input",
}


def make(server: FakeServer) -> tuple[TongsGameBridge, list[float]]:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    bridge = TongsGameBridge(lambda: server, None, command_types=lambda: TYPES, find_dir=lambda: None, sleep=sleep,
                             read_only=False)
    return bridge, slept


def tree_answer(by_selector: dict[str | None, list[dict[str, Any]]]) -> Callable[[dict[str, Any]], dict[str, Any]]:
    def answer(args: dict[str, Any]) -> dict[str, Any]:
        widgets = by_selector.get(args.get("selector"), [])
        if args.get("depth") == 0:
            widgets = [{k: v for k, v in x.items() if k != "children"} for x in widgets]
        return {"ok": True, "widgets": widgets, "count": len(widgets), "truncated": False}

    return answer


async def test_specs_of_ui_tools() -> None:
    bridge, _ = make(FakeServer())
    specs = {s.name: s for s in await bridge.tool_specs()}
    assert "tongs_ui_tree" not in specs and "tongs_ui_find" in specs
    for name in ("game_ui_read", "game_ui_windows", "game_tooltip"):
        assert specs[name].kind == "read"
        assert specs[name].input_schema["additionalProperties"] is False
    assert specs["game_ui_read"].input_schema["properties"]["max_lines"]["maximum"] == 400


async def test_ui_read_with_selector_and_click_summary_from_it() -> None:
    server = FakeServer({"tongs_ui_tree": tree_answer({"countrydiplomacyview": [diplomacy_window()]})})
    bridge, _ = make(server)
    outcome = await bridge.call("game_ui_read", {"selector": "countrydiplomacyview"})
    assert not outcome.is_error and outcome.summary == ""
    text = outcome.content[0]["text"]
    assert text.startswith("[okno: countrydiplomacyview]") and "Improve Relation" in text and "rect" not in text
    assert server.calls == [("tongs_ui_tree", {"depth": 32, "limit": 5000, "selector": "countrydiplomacyview"})]

    path = "countrydiplomacyview/diploaction_list/diploactionentry[2]/button_diploaction"
    clicked = await bridge.call("tongs_ui_click", {"selector": path})
    assert clicked.summary == "Kliknąłem „Improve Relation”"


async def test_ui_read_without_selector_reads_windows_one_by_one() -> None:
    roots = {
        None: [w("ToolTip", "text", ""), topbar(), map_icon(1), map_icon(2), confirm_window()],
        "topbar": [topbar()],
        "DefaultConfirm": [confirm_window()],
    }
    server = FakeServer({"tongs_ui_tree": tree_answer(roots)})
    bridge, _ = make(server)
    outcome = await bridge.call("game_ui_read", {"max_lines": 400})
    text = outcome.content[0]["text"]
    assert [a.get("selector") for n, a in server.calls if n == "tongs_ui_tree"] == [None, "topbar", "DefaultConfirm"]
    assert server.calls[0][1]["depth"] == 0
    # DefaultConfirm (not HUD) was probed with the pointer, which was handed back; the topbar was not
    assert server.names()[1:4] == ["tongs_move", "tongs_cursor", "tongs_release"]
    assert "[okno: topbar]" in text and "[okno: DefaultConfirm]" in text
    assert "2 okien ikon na mapie" in text and "Armia z Kraków" not in text


async def test_ui_read_targets_map_icons_hidden_and_errors() -> None:
    server = FakeServer({"tongs_ui_tree": lambda a: {"ok": True, "widgets": [map_icon(3)], "truncated": True}})
    bridge, _ = make(server)
    text = (await bridge.call("game_ui_read", {"selector": "unit_mapicon*", "include_hidden": True})).content[0]["text"]
    assert "Armia z Kraków" in text and "Gra ucięła odpowiedź" in text
    assert server.calls[0][1]["all"] is True

    empty, _ = make(FakeServer({"tongs_ui_tree": {"ok": True, "widgets": []}}))
    nothing = await empty.call("game_ui_read", {"selector": "countrycourtview"})
    assert not nothing.is_error and "Nic nie pasuje" in nothing.content[0]["text"]

    failing, _ = make(FakeServer({"tongs_ui_tree": {"ok": False, "error": "bad_selector", "message": "hint"}}))
    assert (await failing.call("game_ui_read", {"selector": "a[["})).is_error
    invalid = await empty.call("game_ui_read", {"max_lines": 401})
    assert invalid.is_error and "game_ui_read" in invalid.content[0]["text"]
    assert (await empty.call("game_ui_read", {"depth": 3})).is_error


async def test_ui_windows() -> None:
    roots = {None: [w("ToolTip", "text", "Our treasury\nIncome: +3.2"), w("topbar", "window"), map_icon(1)]}
    server = FakeServer({"tongs_ui_tree": tree_answer(roots)})
    bridge, _ = make(server)
    text = (await bridge.call("game_ui_windows", {})).content[0]["text"]
    assert text.splitlines() == [
        "Otwarte okna: topbar",
        "Podpowiedź (ToolTip): Our treasury | Income: +3.2",
        "Pominięto 1 okien ikon na mapie (armie, forty).",
    ]
    assert server.calls == [("tongs_ui_tree", {"depth": 0, "limit": 5000})]


OUR_POINTER = {"ok": True, "pointer": "tongs", "widget": "topbar/text_gold", "over_map": False}


async def test_tooltip_at_point() -> None:
    tip = {"ok": True, "matches": [{"path": "ToolTip", "visible": True, "text": "Unlocked at\nNational Ideas (5)"}]}
    server = FakeServer({"tongs_ui_find": tip, "tongs_cursor": OUR_POINTER})
    bridge, slept = make(server)
    outcome = await bridge.call("game_tooltip", {"x": 400, "y": 300})
    assert not outcome.is_error and outcome.summary == ""
    assert outcome.content[0]["text"] == "Unlocked at\nNational Ideas (5)"
    assert server.calls == [  # wiggle, wait, check the pointer, read, hand the pointer back
        ("tongs_move", {"x": 401, "y": 300}),
        ("tongs_move", {"x": 400, "y": 300}),
        ("tongs_cursor", {}),
        ("tongs_ui_find", {"selector": "ToolTip"}),
        ("tongs_release", {}),
    ]
    assert slept == [0.6]


async def test_tooltip_on_widget_and_none_shown() -> None:
    def find(args: dict[str, Any]) -> dict[str, Any]:
        if args["selector"] == "ToolTip":
            return {"ok": True, "matches": [{"path": "ToolTip", "visible": True, "text": ""}]}
        return {"ok": True, "matches": [{"path": args["selector"], "click_point": [812, 455]}]}

    server = FakeServer({"tongs_ui_find": find, "tongs_cursor": OUR_POINTER})
    bridge, slept = make(server)
    outcome = await bridge.call("game_tooltip", {"selector": "countryideasview//idea_group_button[1]"})
    assert outcome.content[0]["text"] == ui_reader.NO_TOOLTIP
    assert ("tongs_move", {"x": 812, "y": 455}) in server.calls and ("tongs_move", {"x": 813, "y": 455}) in server.calls
    assert server.calls[0] == ("tongs_ui_find", {"selector": "countryideasview//idea_group_button[1]", "all": True,
                                                 "limit": 3})
    assert slept == [0.6, 0.6, 0.6] and server.names()[-1] == "tongs_release"


async def test_tooltip_bad_arguments() -> None:
    many = FakeServer({"tongs_ui_find": {"ok": True, "matches": [{"click_point": [1, 2]}, {"click_point": [3, 4]}]}})
    bridge, _ = make(many)
    assert (await bridge.call("game_tooltip", {"selector": "//button"})).is_error
    assert (await bridge.call("game_tooltip", {"x": 1})).is_error
    assert (await bridge.call("game_tooltip", {"selector": "a", "x": 1, "y": 2})).is_error
    assert (await bridge.call("game_tooltip", {"x": -1, "y": 2})).is_error
    assert "tongs_move" not in many.names()
    refused = FakeServer({"tongs_move": {"ok": False, "error": "input_disabled"}})
    outcome = await make(refused)[0].call("game_tooltip", {"x": 1, "y": 2})
    assert outcome.is_error and "input_disabled" in outcome.content[0]["text"]


async def test_province_summary_uses_the_games_name() -> None:
    server = FakeServer({"tongs_province": {"ok": True, "id": 262, "name": "Kraków", "owner": "POL"}})
    bridge, _ = make(server)
    outcome = await bridge.call("tongs_province_open", {"province_id": 262})
    assert outcome.summary == "Otworzyłem prowincję Kraków"
    assert ("tongs_province", {"province_id": 262}) in server.calls

    answered = FakeServer({"tongs_province_goto": {"ok": True, "province": {"id": 272, "name": "Wilno"}}})
    bridge, _ = make(answered)
    assert (await bridge.call("tongs_province_goto", {"province_id": 272})).summary == "Pokazałem prowincję Wilno"
    assert "tongs_province" not in answered.names()

    unnamed, _ = make(FakeServer({"tongs_province": {"ok": False, "error": "unknown_province"}}))
    assert (await unnamed.call("tongs_province_goto", {"province_id": 9999})).summary == "Pokazałem prowincję nr 9999"


async def test_click_summary_from_find_answer_and_click_answer() -> None:
    path = "countryideasview/idea_group[1]/pick_button"
    server = FakeServer({
        "tongs_ui_find": {"ok": True, "matches": [{"path": path, "text": "Pick Idea Group"}]},
        "tongs_ui_click": lambda a: {"ok": True, "text": "Diplomacy"} if "provinceview" in a["selector"] else {"ok": True},
    })
    bridge, _ = make(server)
    await bridge.call("tongs_ui_find", {"selector": "//pick_button"})
    assert (await bridge.call("tongs_ui_click", {"selector": path})).summary == "Kliknąłem „Pick Idea Group”"
    assert (await bridge.call("tongs_ui_click", {"selector": "provinceview//button_diploaction"})).summary == (
        "Kliknąłem „Diplomacy”"
    )
    assert (await bridge.call("tongs_key", {"name": "escape"})).summary == "Nacisnąłem Escape"


# --------------------------------------------------------------------------- windows on screen, the tooltip's pointer

def test_orphans_probe_point_and_verdict() -> None:
    for name in ("estate_item", "estate_dev_share_item[3]", "crown_land_interaction_item", "foo_entry[12]"):
        assert ui_reader.is_orphan(name), name
    for name in ("DefaultPopup[2]", "countrydiplomacyview", "topbar", "ToolTip", "menu", "DefaultConfirm"):
        assert not ui_reader.is_orphan(name), name
    assert not ui_reader.needs_probe("topbar") and not ui_reader.needs_probe("ToolTip")
    assert ui_reader.needs_probe("countryview") and ui_reader.needs_probe("DefaultPopup[1]")
    assert ui_reader.probe_point({"rect": {"x": 100, "y": 50, "w": 40, "h": 20}, "click_point": [1, 2]}) == (120, 60)
    assert ui_reader.probe_point({"rect": {"x": 0, "y": 0, "w": 0, "h": 0}, "click_point": [1, 2]}) == (1, 2)
    assert ui_reader.probe_point({}) is None
    assert ui_reader.probe_verdict({"ok": True, "pointer": "tongs", "widget": "countryview/bg"}) is True
    assert ui_reader.probe_verdict({"ok": True, "pointer": "tongs", "widget": None, "over_map": True}) is False
    assert ui_reader.probe_verdict({"ok": True, "pointer": "mouse", "widget": None}) is None
    assert ui_reader.probe_verdict({"ok": False, "error": "timeout"}) is None


def test_top_windows_leave_out_list_item_templates() -> None:
    roots = [w("topbar", "window"), w("estate_item", "window"), w("crown_land_interaction_item", "window"),
             w("DefaultPopup[2]", "window", name="DefaultPopup")]
    read = ui_reader.top_windows(roots)
    assert read.windows == ["topbar", "DefaultPopup"]
    assert "Pominięto 2 okien, których gra nie rysuje" in read.render()
    assert ui_reader.window_selectors(roots) == ["topbar", "DefaultPopup"]


def screen_server(drawn: dict[str, Any], roots: list[dict[str, Any]], pointer: str = "tongs") -> FakeServer:
    """A tree of top-level windows and a cursor that sees, at a window's rect centre, what ``drawn`` says
    (a widget path, or None for a window the game does not draw)."""
    centres = {ui_reader.probe_point(r): r["path"] for r in roots}
    at: dict[str, Any] = {"point": None}

    def move(args: dict[str, Any]) -> dict[str, Any]:
        at["point"] = (args["x"], args["y"])
        return {"ok": True}

    def cursor(_: dict[str, Any]) -> dict[str, Any]:
        window = centres.get(at["point"])
        return {"ok": True, "pointer": pointer, "widget": drawn.get(window), "over_map": drawn.get(window) is None}

    return FakeServer({"tongs_ui_tree": tree_answer({None: roots}), "tongs_move": move, "tongs_cursor": cursor})


async def test_ui_windows_lists_only_windows_on_screen() -> None:
    roots = [w("topbar", "window"), w("countrydiplomacyview", "window"), w("countryview", "window"),
             w("countrycourtview", "window"), w("estate_item", "window"), w("DefaultPopup[2]", "window"),
             w("ToolTip", "text", "Our treasury")]
    drawn = {"countrydiplomacyview": None,                       # closed by the player, still in the tree
             "countryview": "countrycourtview/bg",               # covered by the court: drawn underneath
             "countrycourtview": "countrycourtview/close_button",
             "DefaultPopup[2]": "DefaultPopup[2]/Background"}
    server = screen_server(drawn, roots)
    bridge, _ = make(server)
    text = (await bridge.call("game_ui_windows", {})).content[0]["text"]
    lines = text.splitlines()
    assert lines[0] == "Otwarte okna: topbar, countryview, countrycourtview, DefaultPopup[2]"
    assert "Podpowiedź (ToolTip): Our treasury" in text
    assert lines[-1] == "Pominięto 2 okien, których gra nie rysuje (zostały w pamięci)."
    moves = [a for n, a in server.calls if n == "tongs_move"]
    assert len(moves) == 4  # never the topbar, the template or the ToolTip
    rect = roots[1]["rect"]
    assert moves[0] == {"x": rect["x"] + 30, "y": rect["y"] + 12}  # the rect's centre
    assert server.names()[0] == "tongs_ui_tree" and server.names()[-1] == "tongs_release"


async def test_ui_windows_unsure_when_the_mouse_has_the_pointer() -> None:
    roots = [w("topbar", "window"), w("countrydiplomacyview", "window")]
    server = screen_server({"countrydiplomacyview": None}, roots, pointer="mouse")
    bridge, _ = make(server)
    text = (await bridge.call("game_ui_windows", {})).content[0]["text"]
    assert text.splitlines()[0] == "Otwarte okna: topbar, countrydiplomacyview (niepewne)"


async def test_ui_windows_without_input_keep_the_tree() -> None:
    roots = [w("topbar", "window"), w("countryview", "window"), w("provinceview", "window")]
    server = FakeServer({"tongs_ui_tree": tree_answer({None: roots}),
                         "tongs_move": {"ok": False, "error": "input_disabled"}})
    bridge, _ = make(server)
    text = (await bridge.call("game_ui_windows", {})).content[0]["text"]
    assert text.splitlines()[0] == "Otwarte okna: topbar, countryview, provinceview"
    assert server.names() == ["tongs_ui_tree", "tongs_move"]  # one refused move ends probing; nothing to release


async def test_ui_read_skips_windows_not_on_screen() -> None:
    roots = [topbar(), confirm_window(), w("countrydiplomacyview", "window")]
    server = screen_server({"DefaultConfirm": "DefaultConfirm/bg", "countrydiplomacyview": None}, roots)
    trees = tree_answer({None: roots, "topbar": [topbar()], "DefaultConfirm": [confirm_window()]})
    server.answers["tongs_ui_tree"] = trees
    bridge, _ = make(server)
    await bridge.call("game_ui_read", {})
    assert [a.get("selector") for n, a in server.calls if n == "tongs_ui_tree"] == [None, "topbar", "DefaultConfirm"]


async def test_tooltip_waits_for_our_pointer_and_always_releases() -> None:
    tip = {"ok": True, "matches": [{"path": "ToolTip", "visible": True, "text": "Stability: +1"}]}
    reads = iter([{"ok": True, "pointer": "mouse", "widget": "topbar/x"},      # the player's mouse moved
                  {"ok": True, "pointer": "tongs", "widget": None, "over_map": False},  # nothing under it
                  OUR_POINTER])
    server = FakeServer({"tongs_ui_find": tip, "tongs_cursor": lambda a: next(reads)})
    bridge, slept = make(server)
    outcome = await bridge.call("game_tooltip", {"x": 10, "y": 20})
    assert outcome.content[0]["text"] == "Stability: +1"
    assert server.names().count("tongs_ui_find") == 1 and server.names().count("tongs_move") == 6
    assert slept == [0.6, 0.6, 0.6] and server.names()[-1] == "tongs_release"

    calls = {"n": 0}

    def move(_: dict[str, Any]) -> dict[str, Any]:
        calls["n"] += 1
        return {"ok": True} if calls["n"] < 3 else {"ok": False, "error": "input_disabled"}

    failing = FakeServer({"tongs_move": move, "tongs_cursor": {"ok": True, "pointer": "mouse"}})
    outcome = await make(failing)[0].call("game_tooltip", {"x": 10, "y": 20})
    assert outcome.is_error and "input_disabled" in outcome.content[0]["text"]
    assert failing.names()[-1] == "tongs_release"  # handed back even when a move fails


async def test_tooltip_on_a_widget_drawn_with_visible_false() -> None:
    def find(args: dict[str, Any]) -> dict[str, Any]:
        if args["selector"] == "ToolTip":
            return {"ok": True, "matches": [{"path": "ToolTip", "visible": True, "text": "Too few rivals"}]}
        assert args["all"] is True
        return {"ok": True, "matches": [{"path": "alerts_parent/alerticon_window[2]", "visible": False,
                                         "click_point": [500, 40]}]}

    server = FakeServer({"tongs_ui_find": find, "tongs_cursor": OUR_POINTER})
    bridge, _ = make(server)
    outcome = await bridge.call("game_tooltip", {"selector": "alerts_parent/alerticon_window[2]"})
    assert outcome.content[0]["text"] == "Too few rivals"
    assert ("tongs_move", {"x": 500, "y": 40}) in server.calls


def test_leader_dialog_click_summary() -> None:
    assert click_summary("ConfirmAndNameLeaderDialog/AgreeButton") == "Potwierdziłem nowego dowódcę"
