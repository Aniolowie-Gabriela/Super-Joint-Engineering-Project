"""Baza wiedzy: notatki na dysku, BM25, narzędzia knowledge_* w pętli agenta, kompakcja."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from eu4_supporter.agent import claude as claude_mod
from eu4_supporter.agent.claude import ClaudeClient, to_model_turn
from eu4_supporter.agent.loop import Agent
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.contracts import ActionDone, ModelTurn, Progress, ToolUse, TurnFinished
from eu4_supporter.knowledge import KNOWLEDGE_NAMES, KnowledgeBase, KnowledgeError, KnowledgeTools, tokenize
from eu4_supporter.knowledge.search import BM25Retriever, fold, stem
from eu4_supporter.knowledge.store import SEED_DIR, format_note, normalize_title, parse_note
from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn

REDDIT = {"title": "Wątek o doradcach", "url": "https://www.reddit.com/r/eu4/comments/abc/advisors/"}


@pytest.fixture
def kb(tmp_path: Path) -> KnowledgeBase:
    return KnowledgeBase(tmp_path / "wiedza", seed_dir=None, today=lambda: date(2026, 12, 10))


def seed_dir(tmp_path: Path, *notes: tuple[str, str]) -> Path:
    folder = tmp_path / "seed"
    folder.mkdir()
    for note_id, text in notes:
        (folder / f"{note_id}.md").write_text(text, encoding="utf-8")
    return folder


# --------------------------------------------------------------------------- tokenizacja i BM25

def test_folding_and_light_stemming():
    assert fold("Doradców Łódź Żółć") == "doradcow lodz zolc"
    assert tokenize("Doradców") == tokenize("doradcy") == tokenize("doradca")
    assert tokenize("rywali") == tokenize("rywale") == tokenize("rywalach")
    assert tokenize("idee") == tokenize("idei")
    assert stem("advisors") == stem("advisor")
    assert tokenize("i w na the") == []


def test_bm25_prefers_rare_matching_terms():
    retriever = BM25Retriever()
    retriever.index([
        ("a", "doradca administracyjny koszt"),
        ("b", "armia marsz prowincja armia"),
        ("c", "doradca wojskowy armia"),
    ])
    scores = retriever.scores("armia")
    assert set(scores) == {"b", "c"} and scores["b"] > scores["c"]
    assert retriever.scores("zupełnie obce słowa") == {}


def test_search_ranks_polish_without_diacritics(kb):
    kb.save(title="Którego doradcę wziąć na start", kind="strategia", body="Najpierw doradca administracyjny.",
            tags=["doradcy", "POL"], sources=[REDDIT], confidence="prawdopodobne")
    kb.save(title="Rywale dla Polski", kind="strategia", body="Rywalizuj z krajami o podobnej sile.",
            tags=["rywale", "POL"], sources=[REDDIT], confidence="prawdopodobne")
    kb.save(title="Koszt doradcy z plików", kind="fakt_z_plikow", body="Pensja rośnie z poziomem.",
            tags=["doradcy"], confidence="pewne")
    hits = kb.search("doradcow na start")
    assert hits[0].note.title == "Którego doradcę wziąć na start"
    assert {h.note.title for h in hits} >= {"Koszt doradcy z plików"}
    assert [h.note.title for h in kb.search("rywali")] == ["Rywale dla Polski"]
    assert [h.note.kind for h in kb.search("doradca", kind="fakt_z_plikow")] == ["fakt_z_plikow"]
    assert [h.note.title for h in kb.search("doradca", tag="pol")] == ["Którego doradcę wziąć na start"]
    assert kb.search("doradca", limit=1)[0].score > 0 and len(kb.search("doradca", limit=1)) == 1


def test_search_counts_uses_and_persists_them(tmp_path, kb):
    kb.save(title="Sejm w Polsce", kind="jak_w_grze", body="Sejm otwiera się z widoku rządu.",
            tags=["sejm"], confidence="pewne")
    kb.search("sejm")
    kb.search("sejm")
    assert kb.get("sejm-w-polsce").uses == 2
    again = KnowledgeBase(tmp_path / "wiedza", seed_dir=None)
    assert again.get("sejm-w-polsce").uses == 2
    assert kb.search("sejm", count_use=False) and kb.get("sejm-w-polsce").uses == 2


# --------------------------------------------------------------------------- zapis, scalanie, odmowy

def test_save_creates_file_and_reloads(tmp_path, kb):
    result = kb.save(title="Rywale dla Polski", kind="strategia", body="Weź Krzyżaków i Czechy.",
                     tags=["POL", "rywale"], sources=[REDDIT], confidence="prawdopodobne")
    assert result.created and result.note.id == "rywale-dla-polski"
    path = tmp_path / "wiedza" / "rywale-dla-polski.md"
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n") and "Weź Krzyżaków" in text
    loaded = KnowledgeBase(tmp_path / "wiedza", seed_dir=None).get("rywale-dla-polski")
    assert loaded.title == "Rywale dla Polski" and loaded.tags == ("POL", "rywale")
    assert loaded.sources[0].url == REDDIT["url"] and loaded.created == "2026-12-10"


def test_same_title_merges_sources_and_keeps_history(kb):
    kb.save(title="Rywale dla Polski", kind="strategia", body="Stara rada.", tags=["rywale"],
            sources=[REDDIT], confidence="do sprawdzenia")
    wiki = {"title": "Wiki", "url": "https://eu4.paradoxwikis.com/Rival"}
    result = kb.save(title="  RYWALE dla polski!  ", kind="strategia", body="Nowa rada.", tags=["POL"],
                     sources=[wiki, REDDIT], confidence="prawdopodobne")
    assert not result.created
    note = result.note
    assert note.id == "rywale-dla-polski" and note.body == "Nowa rada." and note.confidence == "prawdopodobne"
    assert [s.url for s in note.sources] == [REDDIT["url"], wiki["url"]]
    assert note.tags == ("rywale", "POL")
    assert [h["change"] for h in note.history] == ["utworzona", "zaktualizowana"]
    assert note.history[1]["sources"] == [wiki["url"]]
    assert len(kb.notes()) == 1


def test_title_normalization():
    assert normalize_title("  Rywale   dla  Polski! ") == normalize_title("rywale dla polski")
    assert normalize_title("Doradcę") == "doradce"


@pytest.mark.parametrize("kwargs, reason", [
    ({"kind": "strategia", "sources": []}, "bez źródła"),
    ({"kind": "strategia", "sources": [{"url": "reddit"}]}, "http"),
    ({"body": "   "}, "Pusta"),
    ({"body": "x" * 1501}, "limit"),
    ({"kind": "plotka"}, "rodzaj"),
    ({"confidence": "na pewno"}, "pewność"),
    ({"title": "ab"}, "Tytuł"),
    ({"tags": ["x" * 31]}, "tagów"),
])
def test_save_refusals(kb, kwargs, reason):
    args = {"title": "Rada", "kind": "strategia", "body": "Treść.", "tags": [], "sources": [REDDIT],
            "confidence": "prawdopodobne", **kwargs}
    with pytest.raises(KnowledgeError, match=reason):
        kb.save(**args)
    assert kb.notes() == []


def test_strategy_from_game_files_and_file_facts_default_source(kb):
    kb.save(title="Idee od technologii", kind="strategia", body="Planuj idee pod technologię.",
            sources=[{"title": "adm", "url": "gra:common/technologies/adm.txt"}], confidence="pewne")
    fact = kb.save(title="Pensja doradcy", kind="fakt_z_plikow", body="Rośnie z poziomem.", confidence="pewne")
    assert fact.note.sources[0].url == "gra"


def test_seed_is_read_only_and_shadowed_by_own_note(tmp_path):
    folder = seed_dir(tmp_path, ("escape", '---\ntitle: Escape dwa razy\nkind: "jak_w_grze"\ntags: ["okna"]\n'
                                           'confidence: "pewne"\n---\nNie naciskaj dwa razy.\n'))
    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=folder, today=lambda: date(2026, 12, 11))
    seed = kb.get("escape")
    assert seed.seed and seed.title == "Escape dwa razy" and seed.tags == ("okna",)
    result = kb.save(title="escape dwa razy", kind="jak_w_grze", body="Lepszy opis.", tags=["klawisze"],
                     confidence="pewne")
    assert not result.created and result.note.id == "escape" and not result.note.seed
    assert (folder / "escape.md").read_text(encoding="utf-8").endswith("Nie naciskaj dwa razy.\n")
    reloaded = KnowledgeBase(tmp_path / "wiedza", seed_dir=folder)
    assert reloaded.get("escape").body == "Lepszy opis." and reloaded.get("escape").tags == ("okna", "klawisze")


def test_broken_note_files_are_skipped(tmp_path):
    folder = seed_dir(tmp_path, ("zly", "bez nagłówka"), ("dobry", '---\ntitle: "Dobry"\nkind: "jak_w_grze"\n---\nok'))
    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=folder)
    assert [n.id for n in kb.notes()] == ["dobry"]


def test_format_parse_roundtrip(kb):
    note = kb.save(title="Handel w Bałtyku", kind="strategia", body="Linia 1\nLinia 2", tags=["handel", "POL"],
                   sources=[REDDIT], confidence="prawdopodobne").note
    again = parse_note(format_note(note), fallback_id="x")
    assert (again.id, again.title, again.body, again.tags, again.sources, again.history) == (
        note.id, note.title, note.body, note.tags, note.sources, note.history)


def test_shipped_seed_notes_parse_and_answer_recipes(tmp_path):
    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=SEED_DIR)
    seeds = [n for n in kb.notes() if n.seed]
    assert len(seeds) == len(list(SEED_DIR.glob("*.md"))) >= 8
    assert all(n.kind == "jak_w_grze" and n.body and n.confidence == "pewne" for n in seeds)
    assert not [n for n in seeds if n.kind == "strategia" and not n.sources]
    assert kb.search("jak zatrudnić doradcę")[0].note.id == "jak-zatrudnic-doradce"
    assert kb.search("idee technologia administracyjna")[0].note.id == "kiedy-odblokowuja-sie-grupy-idei"
    assert kb.search("wyślij dyplomatę sojusz")[0].note.id == "jak-wykonac-akcje-dyplomatyczna"
    assert kb.search("ruszyć armią", tag="armia")[0].note.id == "jak-ruszyc-armia"


# --------------------------------------------------------------------------- narzędzia

def payload(outcome) -> dict:
    return json.loads(outcome.content[0]["text"])


def test_tools_save_a_note_and_open_it_from_the_list(kb):
    tools = KnowledgeTools(kb)
    assert [s.name for s in tools.specs()] == ["knowledge_open", "knowledge_save"]
    assert all(s.kind == "read" for s in tools.specs())
    assert tools.index("POL") == "" and tools.call("knowledge_open", {"numbers": [1]}).is_error
    saved = tools.call("knowledge_save", {"title": "Rywale dla Polski", "kind": "strategia", "body": "Rada.",
                                          "tags": ["POL", "rywale"], "sources": [REDDIT], "confidence": "pewne"})
    assert payload(saved)["status"] == "zapisana"
    assert "1. Rywale dla Polski" in tools.index("POL")
    text = tools.call("knowledge_open", {"numbers": [1]}).content[0]["text"]
    assert text.startswith("1. [rada graczy · do sprawdzenia] Rywale dla Polski\nRada.") and "Źródła: 1 (reddit.com)" in text
    assert "http" not in text and kb.get("rywale-dla-polski").uses == 1


def test_the_list_holds_the_players_country_and_what_is_true_for_everyone(kb):
    for title, tags in (("Sojusze Anglii", ["ENG"]), ("Unia z Aragonią", ["CAS"]), ("Kiedy brać pożyczki", ["budzet"]),
                        ("Granica z Francją", ["ENG", "CAS"])):
        kb.save(title=title, kind="strategia", body="Rada.", tags=tags, sources=[REDDIT], confidence="prawdopodobne")
    kb.save(title="Seize Land: co ile lat", kind="fakt_z_plikow", body="Co 5 lat.", confidence="pewne")
    tools = KnowledgeTools(kb)
    assert tools.index("ENG").split("\n")[1:] == [
        "Rady o kraju gracza (ENG):", "1. Granica z Francją", "2. Sojusze Anglii",
        "Rady dla każdego kraju:", "3. Kiedy brać pożyczki", "Fakty z plików gry:", "4. Seize Land: co ile lat"]
    castile = tools.index("CAS")
    assert "Unia z Aragonią" in castile and "Sojusze Anglii" not in castile
    assert tools.index(None) == castile   # gra chwilowo nie mówi, kim gra gracz


def test_a_note_comes_once_per_question_and_again_at_the_next_one(kb):
    kb.save(title="Kiedy brać pożyczki", kind="strategia", body="Na wojnę.", sources=[REDDIT], confidence="pewne")
    tools = KnowledgeTools(kb)
    for _question in range(2):   # odczytów z poprzedniego pytania model już nie widzi
        tools.index("ENG")
        first, second = (tools.call("knowledge_open", {"numbers": [1, 9]}) for _ in range(2))
        assert "Na wojnę." in first.content[0]["text"] and "9. Nie ma takiego numeru" in first.content[0]["text"]
        assert "Na wojnę." not in second.content[0]["text"] and "masz już wyżej" in second.content[0]["text"]
        assert not first.is_error and not second.is_error


def test_the_list_says_when_it_leaves_old_notes_out(kb, monkeypatch):
    monkeypatch.setattr("eu4_supporter.knowledge.store.MAX_INDEX", 2)
    for day, title in enumerate(("Stara rada", "Druga rada", "Nowa rada"), 1):
        kb._today = lambda day=day: date(2026, 12, day)
        kb.save(title=title, kind="strategia", body="x", sources=[REDDIT], confidence="pewne")
    index = KnowledgeTools(kb).index("ENG")
    assert "Stara rada" not in index and "Druga rada" in index and "których tu nie ma: 1" in index


@pytest.mark.parametrize("title, body, told", [
    ("Doradcy na start", "Mając 9,79¤ nadwyżki, zatrudnij taniego doradcę.", "9,79"),
    ("Rozejm z Granadą", "Zerwij rozejm 11 listopada 1449.", "1449"),
    ("Kiedy brać pożyczki", "Weź pożyczkę, gdy w skarbcu zostaje 71,4 dukata.", "71,4"),
    ("Najemnicy przy pełnym poborze", "Przy 23 456 rekrutach najemnicy się nie opłacają.", "23 456"),
    ("Skarbiec w lutym 1448", "Rada.", "tytuł"),
])
def test_the_state_of_one_campaign_is_not_saved(kb, title, body, told):
    tools = KnowledgeTools(kb)
    tools.index("CAS", "Rekruci: 23 456. Ziemia korony: 30%.")
    refused = tools.call("knowledge_save", {"title": title, "kind": "strategia", "body": body, "tags": [], "sources": [REDDIT],
                                            "confidence": "pewne"})
    assert refused.is_error and told in refused.content[0]["text"] and kb.notes() == []
    saved = tools.call("knowledge_save", {"title": "Ziemia korony", "kind": "strategia", "tags": [], "sources": [REDDIT],
                                          "body": "Trzymaj co najmniej 30% ziemi korony od 11 listopada 1444.", "confidence": "pewne"})
    assert not saved.is_error


def test_tool_refusal_is_error_for_model(kb):
    outcome = KnowledgeTools(kb).call("knowledge_save", {"title": "Rada bez źródła", "kind": "strategia",
                                                         "body": "Zgaduję.", "tags": [], "confidence": "pewne"})
    assert outcome.is_error and "bez źródła" in outcome.content[0]["text"]
    assert kb.notes() == []


# --------------------------------------------------------------------------- pętla agenta

def make_agent(turns, kb):
    events: list = []
    bridge = FakeBridge()
    model = FakeModel(turns)
    tools_seen: list = []
    stream_turn = model.stream_turn

    async def recording(**kwargs):
        tools_seen.append([t["name"] for t in kwargs["tools"]])
        return await stream_turn(**kwargs)

    model.stream_turn = recording
    agent = Agent(bridge, model, events.append, clock=lambda: NOW, knowledge=kb)
    return agent, bridge, model, events, tools_seen


async def test_agent_handles_knowledge_tools_locally_without_pausing(kb):
    save = ToolUse("k1", "knowledge_save", {"title": "Rywale dla Polski", "kind": "strategia", "body": "Rada.",
                                            "tags": ["POL"], "sources": [REDDIT], "confidence": "prawdopodobne"})
    kb.save(title="Sojusze Polski", kind="strategia", body="Czechy.", tags=["budzet"], sources=[REDDIT], confidence="pewne")
    search = ToolUse("k2", "knowledge_open", {"numbers": [1]})
    agent, bridge, model, events, tools_seen = make_agent(
        [tool_turn(save), tool_turn(search), text_turn("Według graczy na Reddicie: Krzyżacy.")], kb)
    await agent.ask(1, "Kogo wziąć na rywali?")
    assert isinstance(events[-1], TurnFinished)
    assert bridge.calls == [] and bridge.pause_calls == 0
    assert not [e for e in events if isinstance(e, ActionDone)]
    assert tools_seen[0][-2:] == ["knowledge_open", "knowledge_save"]
    assert "1. Sojusze Polski" in model.seen[0][-1]["content"][0]["text"]   # spis przed pytaniem, bez szukania
    assert tools_seen[0][:3] == ["tongs_player", "tongs_ui_click", "tongs_speed"]
    saved = model.seen[1][-1]["content"][0]
    assert saved["tool_use_id"] == "k1" and "is_error" not in saved
    assert "Czechy." in model.seen[2][-1]["content"][0]["content"][0]["text"]   # numer ze spisu, choć przybyła notatka
    assert any(isinstance(e, Progress) and e.text_pl == "Sprawdzam swoje notatki…" for e in events)


async def test_agent_validates_knowledge_input_with_schema(kb):
    bad = ToolUse("k1", "knowledge_save", {"title": "Rada", "kind": "strategia", "body": "x", "tags": []})
    agent, _bridge, model, _events, _tools = make_agent([tool_turn(bad), text_turn("ok")], kb)
    await agent.ask(1, "x")
    result = model.seen[1][-1]["content"][0]
    assert result["is_error"] is True and "confidence" in result["content"][0]["text"]
    assert kb.notes() == []


async def test_agent_without_knowledge_has_no_knowledge_tools():
    model = FakeModel([tool_turn(ToolUse("k1", "knowledge_open", {"numbers": [1]})), text_turn("ok")])
    agent = Agent(FakeBridge(), model, lambda e: None, clock=lambda: NOW)
    await agent.ask(1, "x")
    assert model.seen[1][-1]["content"][0]["is_error"] is True


def test_prompt_asks_for_knowledge_before_choices():
    assert "knowledge_open" in SYSTEM_PROMPT and "knowledge_save" in SYSTEM_PROMPT
    assert "1.35" in SYSTEM_PROMPT and "game_advisor_candidates" in SYSTEM_PROMPT
    assert set(KNOWLEDGE_NAMES) == {"knowledge_open", "knowledge_save"}


# --------------------------------------------------------------------------- kompakcja

COMPACTION = {"type": "compaction", "content": "Streszczenie: gracz gra Polską.", "signature": "sig"}


async def test_the_blocks_of_one_answer_go_back_exactly_as_they_came(kb):
    """API odrzuca myśli modelu, gdy zmieniło się cokolwiek przed nimi."""
    first = ModelTurn(content=[COMPACTION, {"type": "tool_use", "id": "t", "name": "tongs_player", "input": {}}],
                      stop_reason="tool_use", tool_uses=[ToolUse("t", "tongs_player", {})], text="")
    agent, _b, model, _events, _tools = make_agent([first, text_turn("Druga.")], kb)
    await agent.ask(1, "Pierwsze")
    assert model.seen[1][1]["content"] is first.content


def test_compaction_block_survives_turn_conversion():
    block = NS(type="compaction", content="Streszczenie", signature="sig")
    turn = to_model_turn(NS(stop_reason="end_turn", content=[block, NS(type="text", text="Ok", citations=None)]))
    assert turn.content[0] is block and turn.text == "Ok" and turn.tool_uses == []


class FakeStream:
    def __init__(self, events, message) -> None:
        self.events = events
        self.message = message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        async def gen():
            for event in self.events:
                yield event
        return gen()

    async def get_final_message(self):
        return self.message


async def test_a_summary_uses_the_same_request_as_the_talk_and_only_a_whole_one_counts():
    """Inny model, polecenie albo narzędzia znaczyłyby płacenie za całą rozmowę od nowa zamiast odczytu z cache."""
    calls: list[dict] = []
    answers = [
        NS(stop_reason="end_turn", model="claude-sonnet-5-6", usage=None, content=[NS(type="text", text="Ok", citations=None)]),
        NS(stop_reason="compaction", usage=None, content=[NS(type="compaction", content="S", signature="sig")]),
        NS(stop_reason="max_tokens", usage=None, content=[]),
        NS(stop_reason="refusal", usage=None, content=[NS(type="compaction", content=None, signature="sig")]),
    ]

    def stream(**kwargs):
        calls.append(kwargs)
        return FakeStream([], answers.pop(0))

    client = ClaudeClient(client=NS(beta=NS(messages=NS(stream=stream))))
    talk = dict(system="s", messages=[{"role": "user", "content": "x"}], tools=[{"name": "t"}])
    await client.stream_turn(**talk, on_progress=lambda t: None, on_text=lambda t: None)
    summary = await client.compact(**talk)
    assert summary[0].content == "S"
    for same in ("model", "system", "messages", "tools", "betas", "thinking", "output_config", "cache_control"):
        assert calls[0][same] == calls[1][same], same
    assert "compact-2026-09-04" in calls[0]["betas"] and "context_management" not in calls[0]
    assert calls[1]["compaction"] == {"type": "summarize", "instructions": claude_mod.COMPACTION_INSTRUCTIONS}
    assert await client.compact(**talk) is None and await client.compact(**talk) is None


def test_size_of_the_talk_comes_from_the_last_pass():
    """Suma na górze liczy ten sam cache tyle razy, ile było wyszukiwań w sieci."""
    step = dict(input_tokens=10, cache_read_input_tokens=50_000, cache_creation_input_tokens=1_000, output_tokens=200)
    usage = NS(**{name: 3 * value for name, value in step.items()},
               iterations=[NS(type="message", **step), NS(type="message", **step), NS(type="compaction", **step)])
    assert claude_mod.context_tokens(usage) == 51_210
    assert claude_mod.context_tokens(NS(**step, iterations=None)) == 51_210
    assert claude_mod.context_tokens(None) == 0


def test_a_tool_call_cut_off_by_a_refusal_is_not_run():
    content = [NS(type="thinking", thinking=""), NS(type="text", text="Już ", citations=None),
               NS(type="server_tool_use", id="s1"), NS(type="web_search_tool_result", tool_use_id="s1", content=[]),
               NS(type="server_tool_use", id="s2"), NS(type="tool_use", id="t1", name="a", input={}),
               NS(type="fallback"), NS(type="thinking", thinking=""), NS(type="tool_use", id="t2", name="b", input={})]
    turn = to_model_turn(NS(stop_reason="tool_use", content=content))
    assert [u.id for u in turn.tool_uses] == ["t2"]
    assert [b.type for b in turn.content] == ["text", "server_tool_use", "web_search_tool_result", "fallback", "thinking",
                                              "tool_use"]


def test_the_players_own_decisions_do_not_become_knowledge_for_every_campaign(kb):
    tools = KnowledgeTools(kb)
    note = {"title": "Plan", "kind": "jak_w_grze", "confidence": "pewne", "body": "Gracz chce grać pokojowo."}
    for args in (note, {**note, "title": "Gracz i kolonie", "body": "Bez kolonii."}, {**note, "kind": "fakt_z_plikow"}):
        assert tools.call("knowledge_save", args).is_error
    assert kb.notes() == []


def test_tag_filter_uses_the_same_normalization_as_saving(kb):
    kb.save(title="Wolne miejsce doradcy", kind="jak_w_grze", body="Zatrudnij w dworze.",
            tags=["Wolne miejsce", "POL"], confidence="pewne")
    assert [h.note.id for h in kb.search("doradcy", tag="wolne miejsce")] == ["wolne-miejsce-doradcy"]
    assert [h.note.id for h in kb.search("doradcy", tag="pol")] == ["wolne-miejsce-doradcy"]
    assert kb.search("doradcy", tag="rywale") == []


def test_prompt_makes_an_advisor_that_reads_and_changes_nothing_on_its_own():
    for name in ("game_events", "game_alerts", "game_alert_open", "game_open_view", "game_close_windows"):
        assert name in SYSTEM_PROMPT
    assert "Niczego w grze nie zmieniasz" in SYSTEM_PROMPT and "bez pytania" not in SYSTEM_PROMPT


def test_prompt_follows_the_question_and_plants_no_topic():
    """Tematy z polecenia wracały w odpowiedziach. Polecenie nie wymienia więc ani kraju, ani typowych rad."""
    flat = " ".join(SYSTEM_PROMPT.split())
    assert "Odpowiadasz na to, o co gracz pyta." in flat and "nie lista zadań" in flat
    assert "Podaj jedną najważniejszą rzecz" in flat and "Gdy nic nie jest pilne, powiedz to wprost" in flat
    for planted in ("Polsk", "Poland", "Zakon", "trzech doradców", "kogo na rywala", "3 najważniejsze"):
        assert planted not in SYSTEM_PROMPT, planted


def test_prompt_explains_to_a_new_player():
    flat = " ".join(SYSTEM_PROMPT.split())
    assert "Gracz dopiero uczy się" in flat and "zna interfejs i podstawy" not in flat
    for part in ("Co zrobić albo co wybrać", "Dlaczego:", "Ile to kosztuje", "przy pierwszym użyciu w rozmowie", "wytłumacz",
                 "Mechanizmu nie zgaduj"):
        assert part in flat, part


def test_prompt_asks_for_a_fresh_look_when_the_player_asks_what_is_missing():
    flat = " ".join(SYSTEM_PROMPT.split())
    whole = flat[flat.index("- Pyta, co jeszcze zostało"):flat.index("- Lista kontrolna")]
    assert "co zrobił źle" in whole and "świeżego raportu o kraju" in whole and "game_country_overview" in whole
    checks = flat[flat.index("- Lista kontrolna"):flat.index("- Pyta o fakt")]
    assert "doświadczenie dobrego gracza, a nie zasady gry" in checks    # one player's opinion: the state of the game wins
    for part in ("Crown Land", "Seize Land", "Summon the Diet", "Encourage Development", "żołd armii na 0%"):
        assert part in checks, part
    assert "Przekroczony PRÓG to powód" in flat


def test_no_length_limits_and_the_price_and_the_penalty_always_said():
    """Powtórka z 2026-12-30: przy limicie słów odpowiedzi gubiły karę, którą model sam odczytał. O długości decyduje EFFORT."""
    import re
    flat = " ".join(SYSTEM_PROMPT.split())
    rules, aloud = flat[flat.index("Jak odpowiadasz:"):], flat[flat.index("Co mówisz na głos:"):flat.index("Ustalenia z graczem:")]
    assert not re.search(r"\d+ słów", flat) and not re.search(r"krótk|najwyżej|dwa albo trzy", rules + aloud)
    from eu4_supporter.agent.loop import LAST_STEP
    assert not re.search(r"krótk|jednym zdaniem|najwyżej", LAST_STEP)
    for part in ("nazwa i cena tego, co polecasz", "kara albo strata, którą widzisz w odczycie",
                 "warunek, bez którego rada szkodzi", "druga opcja, gdy jest prawie równie dobra", "Ostrzeż przed stratą"):
        assert part in rules, part
    assert "Wyjątek to technologia wojskowa w czasie wojny" in flat
    assert "czy cena nie jest teraz zawyżona" in flat and "„Ahead of Time”" in flat
    assert "tylko na świeżym raporcie" not in flat and "Czego raport nie rozstrzyga, sprawdź" in flat


def test_one_thing_has_one_name():
    from pathlib import Path

    import eu4_supporter
    flat = " ".join(SYSTEM_PROMPT.split())
    assert "parlament (Parliament, w Polsce Sejm)" in flat and "sejmik stanów (Diet)" in flat
    root = Path(eu4_supporter.__file__).parent
    for path in root.rglob("*.py"):
        said = path.read_text(encoding="utf-8")
        assert "zgromadzenie stanów" not in said and "game_sejm" not in said, path


def test_prompt_sets_things_only_on_command_and_with_consent():
    flat = " ".join(SYSTEM_PROMPT.split())
    section = flat[flat.index("Gdy gracz każe ci coś ustawić:"):flat.index("Co mówisz na głos:")]
    for part in ("Tylko po wyraźnym poleceniu", "zapisuje propozycję", "sam o nią nie pytaj", "Mów „ustawię”, nie „ustawiłem”"):
        assert part in section, part
    for topic in ("edykt", "doradc", "rywal", "przywilej", "parlament", "generał", "suwak"):   # lista wracałaby w radach
        assert topic not in section, topic


def test_prompt_treats_the_list_as_the_players_words_and_names_no_topic():
    flat = " ".join(SYSTEM_PROMPT.split())
    section = flat[flat.index("Ustalenia z graczem:"):flat.index("Twoje rady:")]
    assert "Większość pytań niczego takiego nie mówi" in section and "Gdy nie dotyczy, nie wspominaj o nim" in section
    assert not any(ch.isdigit() for ch in section)


def test_seed_notes_find_pointer_and_popup_recipes(tmp_path):
    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=SEED_DIR)
    assert kb.search("mysz wskaźnik kamera")[0].note.id == "wirtualny-wskaznik-a-mysz"
    assert kb.search("okienko wiadomość OK DefaultPopup")[0].note.id == "okienka-popup-ok"


def test_notes_saved_by_another_process_are_seen_without_restart(tmp_path):
    from eu4_supporter.knowledge.store import KnowledgeBase
    app = KnowledgeBase(tmp_path / "wiedza", seed_dir=None)
    assert app.search("rywale Polski") == []
    harvest = KnowledgeBase(tmp_path / "wiedza", seed_dir=None)
    harvest.save(title="Rywale Polski", kind="strategia", body="Zakon i Moskwa.", tags=["POL"],
                 sources=[{"url": "https://www.reddit.com/r/eu4/comments/abc123/x/"}], confidence="do sprawdzenia")
    assert [h.note.title for h in app.search("rywale Polski")] == ["Rywale Polski"]
    again = app.save(title="Rywale Polski", kind="strategia", body="Zakon, Moskwa, Węgry.", tags=["POL"],
                     sources=[{"url": "https://www.reddit.com/r/eu4/comments/abc123/x/"}], confidence="do sprawdzenia")
    assert not again.created and len(list((tmp_path / "wiedza").glob("*.md"))) == 1
