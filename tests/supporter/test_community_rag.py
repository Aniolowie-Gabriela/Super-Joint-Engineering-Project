"""Rady graczy z pamięcią (RAG): pamięć dokładna i podobna, zapis notatek, liczniki, narzędzie, zbieracz.

Wszystko na atrapach: bez sieci, bez kluczy, pliki tylko w ``tmp_path``.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from eu4_supporter import credentials as claude_credentials
from eu4_supporter import runtime as runtime_mod
from eu4_supporter.agent.loop import READ_NOTES, Agent
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.community import __main__ as cli
from eu4_supporter.community import credentials
from eu4_supporter.community.base import STRICT_SEARCH, CommunityError, ResearchResult, Source, is_trusted
from eu4_supporter.community.cache import (
    ResultCache, detect_topics, find_similar_note, normalize_question,
)
from eu4_supporter.community.gemini import _corroborated
from eu4_supporter.community.harvest import build_questions, format_report, run_harvest
from eu4_supporter.community.prompt import build_prompt
from eu4_supporter.community.researcher import NO_KEYS, render_for_model, to_note
from eu4_supporter.community.service import UNGROUNDED_LABEL, CommunityService
from eu4_supporter.community.tools import COMMUNITY_TOOL, CommunityTools, has_any_key
from eu4_supporter.community.usage import (
    DAILY_LIMIT, FREE_MONTHLY, MONTHLY_NOTE, SearchUsage, searches_of,
)
from eu4_supporter.config import Settings
from eu4_supporter.contracts import Progress, ToolUse, TurnFinished
from eu4_supporter.credentials import SERVICE
from eu4_supporter.knowledge.store import SEED_DIR, KnowledgeBase, format_note

from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn

TODAY = date(2026, 12, 10)
GEMINI_KEY = "AIzaTESTgeminiKEY_1234567890abcdefXYZ"
REDDIT = "https://www.reddit.com/r/eu4/comments/abc123/poland_rivals/"
REDDIT2 = "https://www.reddit.com/r/eu4/comments/def456/poland_guide/"
WIKI = "https://eu4.paradoxwikis.com/Poland"
YOUTUBE = "https://www.youtube.com/watch?v=xyz"
FANDOM = "https://eu4.fandom.com/wiki/Poland"
HTML = '<div class="gs">Sugestie Google</div>'


def grounded(summary: str = "- Rywale: Zakon i Moskwa.\n- Sojusz z Czechami.", *, sources: list[Source] | None = None,
             queries: list[str] | None = None, corroborated: bool = False, html: str | None = HTML) -> ResearchResult:
    return ResearchResult(
        summary_pl=summary,
        sources=sources if sources is not None else [Source(REDDIT, "Poland rivals"), Source(WIKI, "Poland")],
        provider="gemini", model="gemini-3.5-flash-lite",
        queries=queries if queries is not None else ["eu4 poland rivals", "reddit eu4 poland rivals 1.37"],
        patch_note="1.37", usage={"total_tokens": 450, "estimated_usd": 0.03}, corroborated=corroborated,
        search_entry_html=html,
    )


def ungrounded(summary: str = "- Rzeczpospolita wymaga 50 rozwoju.") -> ResearchResult:
    return ResearchResult(summary_pl=summary, sources=[], provider="gemini", model="gemini-3.5-flash-lite",
                          queries=[], usage={"total_tokens": 300, "estimated_usd": 0.001})


class FakeResearcher:
    """Kolejne odpowiedzi z listy (ostatnia powtarzana); zapisuje, czy wołano z nakazem szukania."""

    def __init__(self, *answers: ResearchResult | CommunityError) -> None:
        self.answers = list(answers) or [grounded()]
        self.calls: list[dict[str, Any]] = []

    async def research(self, question, *, country_tag=None, country_name=None, max_sources=6, situation=""):
        self.calls.append({"question": question, "tag": country_tag, "name": country_name,
                           "strict": STRICT_SEARCH.get(), "situation": situation})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Clock:
    def __init__(self, start: datetime = datetime(2026, 12, 10, 12, 0)) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def today(self) -> date:
        return self.now.date()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def kb(tmp_path: Path, clock: Clock) -> KnowledgeBase:
    # z notatkami wbudowanymi: realny korpus dla BM25 (kalibracja progu)
    return KnowledgeBase(tmp_path / "wiedza", seed_dir=SEED_DIR, today=clock.today)


def make_service(tmp_path: Path, kb: KnowledgeBase | None, clock: Clock, researcher: Any = None,
                 *, journal: bool = True) -> CommunityService:
    return CommunityService(
        researcher if researcher is not None else FakeResearcher(), kb=kb,
        cache=ResultCache(tmp_path / "wiedza" / "cache", now=clock),
        usage=SearchUsage(tmp_path / "wiedza" / "uzycie_wyszukiwarki.json", today=clock.today),
        journal_path=tmp_path / "dziennik.jsonl" if journal else None,
        country_name=lambda tag: {"POL": "Poland", "FRA": "France"}.get(tag), now=clock,
    )


def journal_lines(tmp_path: Path) -> list[dict]:
    path = tmp_path / "dziennik.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


# --------------------------------------------------------------------------- pamięć dokładna

def test_normalize_question() -> None:
    assert normalize_question("  Kogo wybrać na RYWALI,   Polską?! ") == "kogo wybrac na rywali polska"
    assert normalize_question("Łódź — co_dalej?") == "lodz co dalej"


async def test_exact_cache_hit_costs_nothing(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    first = await service.ask("Kogo wybrać na rywali?", "POL")
    assert first.origin == "fresh" and len(researcher.calls) == 1
    assert researcher.calls[0]["name"] == "Poland" and researcher.calls[0]["strict"] is False

    again = await service.ask("  kogo WYBRAĆ na rywali  ", "POL")
    assert again.origin == "cache" and len(researcher.calls) == 1
    assert again.text.startswith("[rada graczy · do sprawdzenia] (z pamięci, 2026-12-10)")
    assert "Zakon i Moskwa" in again.text
    assert again.search_entry_html == HTML and again.searches == 0


async def test_exact_cache_key_includes_country_and_is_valid_per_game_version(tmp_path, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, None, clock, researcher)  # bez notatek: tylko pamięć dokładna
    await service.ask("Kogo wybrać na rywali?", "POL")
    assert (await service.ask("Kogo wybrać na rywali?", "FRA")).origin == "fresh"
    clock.now += timedelta(days=200)  # dawniej 60 dni; teraz ważność po wersji gry
    assert (await service.ask("Kogo wybrać na rywali?", "POL")).origin == "cache"
    service.patch = "1.37.6"  # nowa łatka gry: stara pamięć nie obowiązuje
    assert (await service.ask("Kogo wybrać na rywali?", "POL")).origin == "fresh"
    service.patch = "1.37.5"
    clock.now += timedelta(days=200)  # bezpiecznik 365 dni dla surowej odpowiedzi
    assert (await service.ask("Kogo wybrać na rywali?", "POL")).origin == "fresh"
    assert len(researcher.calls) == 4


def test_cache_survives_restart_and_skips_broken_lines(tmp_path, clock) -> None:
    folder = tmp_path / "cache"
    ResultCache(folder, now=clock).put("Rywale Polski", "POL", "1.37", grounded(), note_id="n1")
    with (folder / "odpowiedzi.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("{zepsute\n")
    reopened = ResultCache(folder, now=clock)
    entry = reopened.get("rywale polski!", "POL", "1.37")
    assert entry is not None and entry.note_id == "n1" and entry.result.sources[0].url == REDDIT
    assert entry.result.search_entry_html == HTML and reopened.for_note("n1") is not None
    assert reopened.get("rywale polski", "POL", "1.36") is None  # inny patch


def test_cache_compacts_overwritten_lines(tmp_path, clock, monkeypatch) -> None:
    from eu4_supporter.community import cache as cache_mod
    monkeypatch.setattr(cache_mod, "COMPACT_SLACK", 3)
    cache = ResultCache(tmp_path / "cache", now=clock)
    for _ in range(10):
        cache.put("Rywale Polski", "POL", "1.37", grounded())
    lines = (tmp_path / "cache" / "odpowiedzi.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 4 and len(cache) == 1


# --------------------------------------------------------------------------- pamięć podobna (kalibracja)

def seed_community_notes(kb: KnowledgeBase) -> None:
    for question, tag in [("Kogo wybrać na rywali grając jako Polska?", "POL"),
                          ("Jakie grupy idei wybrać grając jako Polska?", "POL"),
                          ("Jak zacząć grę jako Polska w 1444?", "POL"),
                          ("Kogo wybrać na rywali grając jako Francja?", "FRA")]:
        kb.save(**to_note(grounded(), question, tag, topics=detect_topics(question)))


@pytest.mark.parametrize(("question", "tag", "expected"), [
    ("Kogo wybrać na rywali Polską?", "POL", "rady-graczy-pol-kogo-wybrac-na-rywali-grajac-jako-polska"),
    ("jacy rywale dla Polski na start", "POL", "rady-graczy-pol-kogo-wybrac-na-rywali-grajac-jako-polska"),
    ("jacy rywale dla Polski na start", None, "rady-graczy-pol-kogo-wybrac-na-rywali-grajac-jako-polska"),
    ("Poland best rivals", "POL", "rady-graczy-pol-kogo-wybrac-na-rywali-grajac-jako-polska"),
    ("Jakie idee brać Polską?", "POL", "rady-graczy-pol-jakie-grupy-idei-wybrac-grajac-jako-polska"),
    ("rywale Francji", "FRA", "rady-graczy-fra-kogo-wybrac-na-rywali-grajac-jako-francja"),
    ("rywale Francji", None, "rady-graczy-fra-kogo-wybrac-na-rywali-grajac-jako-francja"),
    # nie pasuje: inny kraj, inny temat, za ogólne pytanie bez kraju
    ("rywale Francji", "POL", None),
    ("Kogo na rywali grając Kastylią?", "CAS", None),
    ("Jak zdobyć unię z Litwą?", "POL", None),
    ("jakich rywali wybrać", None, None),
    ("Kogo wybrać na rywali Polską w 1600 przeciw Osmanom?", "POL", None),
])
def test_similar_note_calibration(kb, question, tag, expected) -> None:
    seed_community_notes(kb)
    match = find_similar_note(kb, question, tag, english_name={"POL": "Poland", "FRA": "France"}.get(tag or ""))
    assert (match.note.id if match else None) == expected


@pytest.mark.parametrize(("stored", "asked", "hit"), [
    # pomiar na żywo 2026-12-10: ta parafraza kosztowała wyszukiwanie, bo „powinna”/„starcie” liczyły się jako temat
    ("Kogo Polska powinna wziąć na rywali na starcie 1444?", "jacy rywale dla Polski na start", True),
    ("Kogo Polska powinna wziąć na rywali na starcie 1444?", "Kogo wybrać na rywali grając jako Polska na start?", True),
    ("Jak zacząć grę jako Polska w 1444, co zrobić w pierwszych latach?", "Poland opening guide 1444", True),
    ("Jakie grupy idei wybrać grając jako Polska i w jakiej kolejności?", "Jakie idee brać Polską?", True),
    # e2e 2026-12-10: „dlaczego”/„krótko”/„których sąsiadów … opłaca się mieć … z jakiego powodu” to forma pytania
    ("Kogo najlepiej wziąć na rywali jako Polska na starcie 1444 i dlaczego?",
     "Polska 1444: których sąsiadów opłaca się mieć za rywali i z jakiego powodu?", True),
    ("Kogo wybrać na rywali grając jako Polska?", "Kogo najlepiej wziąć na rywali jako Polska i dlaczego? Krótko.", True),
    ("Kogo najlepiej wziąć na rywali jako Polska i dlaczego?", "Which rivals should Poland take and why?", True),
    ("Kogo Polska powinna wziąć na rywali na starcie 1444?", "Poland rivals and alliances in the early game", False),
    ("Kogo Polska powinna wziąć na rywali na starcie 1444?", "Jak założyć Rzeczpospolitą Obojga Narodów?", False),
])
def test_similar_note_live_paraphrases(kb, stored, asked, hit) -> None:
    kb.save(**to_note(grounded(), stored, "POL", topics=detect_topics(stored)))
    assert (find_similar_note(kb, asked, "POL", english_name="Poland") is not None) is hit


def test_similar_note_ignores_non_community_notes(kb) -> None:
    kb.save(title="Rywale Polski na start", kind="strategia", body="Moja rada.", tags=["POL", "rywale"],
            sources=[{"url": REDDIT}], confidence="pewne")
    assert find_similar_note(kb, "rywale Polski na start", "POL") is None


async def test_semantic_hit_returns_note_without_paid_call(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    await service.ask("Kogo wybrać na rywali Polską?", "POL")
    hit = await service.ask("jacy rywale dla Polski na start", "POL")
    assert hit.origin == "note" and len(researcher.calls) == 1
    assert hit.text.startswith("[rada graczy · do sprawdzenia] (z pamięci, 2026-12-10)")
    assert "Zakon i Moskwa" in hit.text
    assert hit.search_entry_html == HTML  # widżet Google z zapisu powiązanego z notatką
    miss = await service.ask("Kogo wybrać na rywali?", "FRA")
    assert miss.origin == "fresh" and len(researcher.calls) == 2


async def test_force_fresh_bypasses_both_caches(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(grounded(), grounded("- Nowa rada: rywale Węgry."))
    service = make_service(tmp_path, kb, clock, researcher)
    await service.ask("Kogo wybrać na rywali Polską?", "POL")
    fresh = await service.ask("Kogo wybrać na rywali Polską?", "POL", force_fresh=True)
    assert fresh.origin == "fresh" and len(researcher.calls) == 2
    # nowa odpowiedź nadpisuje pamięć i notatkę o tym samym tytule
    assert "Węgry" in (await service.ask("Kogo wybrać na rywali Polską?", "POL")).text
    community = [n for n in kb.notes() if "spolecznosc" in n.tags]
    assert len(community) == 1 and "Węgry" in community[0].body


# --------------------------------------------------------------------------- zapis notatek

async def test_grounded_result_is_saved_as_note(tmp_path, kb, clock) -> None:
    redirect = Source("https://vertexaisearch.cloud.google.com/grounding-api-redirect/q", "reddit.com", redirect=True)
    res = grounded(sources=[Source(REDDIT, "Poland rivals"), Source(YOUTUBE, "video"), redirect, Source(WIKI, "Poland")])
    service = make_service(tmp_path, kb, clock, FakeResearcher(res))
    answer = await service.ask("Kogo wybrać na rywali?", "POL")
    assert answer.note_saved and "nie zapisuj drugi raz" in answer.text
    note = kb.get(answer.note_id)
    assert note is not None and note.kind == "strategia" and note.confidence == "do sprawdzenia"
    assert {"POL", "spolecznosc", "rywale", "reddit", "wiki"} <= set(note.tags)
    assert [s.url for s in note.sources] == [REDDIT, WIKI]  # rozwinięte permalinki, bez YouTube i linków Google
    assert "Pytanie: Kogo wybrać na rywali?" in note.body
    entry = journal_lines(tmp_path)[-1]
    assert entry["kind"] == "community_research" and entry["search_entry_html"] == HTML
    assert entry["note_id"] == answer.note_id and entry["searches"] == 2


async def test_corroborated_by_two_trusted_threads_is_probable(tmp_path, kb, clock) -> None:
    res = grounded(sources=[Source(REDDIT, "a"), Source(REDDIT2, "b")], corroborated=True)
    answer = await make_service(tmp_path, kb, clock, FakeResearcher(res)).ask("Rywale Polski", "POL")
    assert kb.get(answer.note_id).confidence == "prawdopodobne"


async def test_low_trust_sources_are_cached_but_not_saved(tmp_path, kb, clock) -> None:
    res = grounded(sources=[Source(YOUTUBE, "video"), Source(FANDOM, "fandom")])
    researcher = FakeResearcher(res)
    service = make_service(tmp_path, kb, clock, researcher)
    answer = await service.ask("Rywale Polski", "POL")
    assert answer.origin == "weak" and not answer.note_saved
    assert "słabe źródło" in answer.text and "nie zapisałem" in answer.text
    assert not [n for n in kb.notes() if "spolecznosc" in n.tags]
    assert (await service.ask("Rywale Polski", "POL")).origin == "cache" and len(researcher.calls) == 1


def test_trust_and_corroboration_ignore_youtube_and_wikis_of_others() -> None:
    assert is_trusted(Source(REDDIT, "x")) and is_trusted(Source(WIKI, "x"))
    for url in (YOUTUBE, FANDOM, "https://namu.wiki/w/EU4", "https://eu4db.com/x",
                "https://steamcommunity.com/app/236850/discussions/"):
        assert not is_trusted(Source(url, "x"))
    assert not _corroborated([Source(YOUTUBE, "y"), Source(FANDOM, "f")], [[0, 1]])
    assert not _corroborated([Source(REDDIT, "r"), Source(YOUTUBE, "y")], [[0, 1]])
    assert _corroborated([Source(REDDIT, "r"), Source(WIKI, "w")], [[0, 1]])
    assert "słabe źródło" in render_for_model(grounded(sources=[Source(YOUTUBE, "v")]))


# --------------------------------------------------------------------------- odpowiedź bez wyszukiwania

async def test_ungrounded_answer_is_retried_with_strict_instruction(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(ungrounded(), grounded())
    answer = await make_service(tmp_path, kb, clock, researcher).ask("Wymagania Rzeczpospolitej", "POL")
    assert [c["strict"] for c in researcher.calls] == [False, True]
    assert answer.origin == "fresh" and answer.retried and answer.note_saved


async def test_still_ungrounded_is_labelled_and_never_stored(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(ungrounded())
    service = make_service(tmp_path, kb, clock, researcher)
    answer = await service.ask("Wymagania Rzeczpospolitej", "POL")
    assert answer.origin == "ungrounded" and answer.text.startswith(UNGROUNDED_LABEL)
    assert "BEZ ŹRÓDEŁ — nie traktuj jako wiedzy" in answer.text and len(researcher.calls) == 2
    assert not answer.note_saved and not [n for n in kb.notes() if "spolecznosc" in n.tags]
    assert journal_lines(tmp_path) == []
    # nic nie trafiło do pamięci: kolejne pytanie znowu pyta dostawcę
    assert (await service.ask("Wymagania Rzeczpospolitej", "POL")).origin == "ungrounded"
    assert len(researcher.calls) == 4


async def test_retry_error_keeps_first_answer_labelled(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(ungrounded(), CommunityError("network", "Brak połączenia z Gemini."))
    answer = await make_service(tmp_path, kb, clock, researcher).ask("Wymagania Rzeczpospolitej", "POL")
    assert answer.origin == "ungrounded" and not answer.is_error


async def test_gemini_strict_retry_puts_search_order_in_system_instruction() -> None:
    import httpx2 as httpx
    from eu4_supporter.community.gemini import GeminiProvider
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "- rada\nPatch: 1.37"}]}}]})

    provider = GeminiProvider("AIza" + "x" * 35, transport=httpx.MockTransport(handler))
    await provider.research("Kogo na rywali?", country_tag="POL")
    token = STRICT_SEARCH.set(True)
    try:
        await provider.research("Kogo na rywali?", country_tag="POL")
    finally:
        STRICT_SEARCH.reset(token)
    first, second = (b["systemInstruction"]["parts"][0]["text"] for b in seen)
    assert "MUST run at least one web search" not in first
    assert "MUST run at least one web search" in second
    assert all("Kogo na rywali?" in b["contents"][0]["parts"][0]["text"] for b in seen)


def test_strict_prompt_demands_search() -> None:
    assert "MUST" not in build_prompt("q")
    assert "MUST run at least one web search" in build_prompt("q", strict=True)
    token = STRICT_SEARCH.set(True)
    try:
        assert "MUST" in build_prompt("q")
    finally:
        STRICT_SEARCH.reset(token)


async def test_provider_error_is_one_polish_line(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(CommunityError("quota", "Wyczerpany limit Gemini."))
    answer = await make_service(tmp_path, kb, clock, researcher).ask("Rywale Polski", "POL")
    assert answer.is_error and answer.text == "Wyczerpany limit Gemini." and answer.extra["kind"] == "quota"


# --------------------------------------------------------------------------- liczniki

def test_searches_counted_from_queries_with_minimum_one() -> None:
    assert searches_of(grounded(queries=["a", "b", "c"])) == 3
    assert searches_of(grounded(queries=[])) == 1  # źródła bez pokazanych zapytań
    assert searches_of(ungrounded()) == 0


def test_usage_day_and_month_rollover(tmp_path, clock) -> None:
    usage = SearchUsage(tmp_path / "u.json", today=clock.today)
    usage.record(grounded())
    usage.record(grounded(queries=["a"]))
    snap = usage.snapshot()
    assert (snap["searches_today"], snap["searches_month"], snap["calls_today"]) == (3, 3, 2)
    assert snap["tokens_today"] == 900 and snap["usd_today"] == pytest.approx(0.06)

    clock.now += timedelta(days=1)  # nowy dzień, ten sam miesiąc
    reopened = SearchUsage(tmp_path / "u.json", today=clock.today)
    snap = reopened.snapshot()
    assert snap["searches_today"] == 0 and snap["searches_month"] == 3

    clock.now = datetime(2027, 1, 1, 9, 0)  # nowy miesiąc
    reopened.record(grounded(queries=["a"]))
    snap = reopened.snapshot()
    assert snap["searches_today"] == 1 and snap["searches_month"] == 1
    data = json.loads((tmp_path / "u.json").read_text(encoding="utf-8"))
    assert data["months"]["2026-12"]["searches"] == 3


def write_usage(path: Path, *, day: int = 0, month: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "days": {TODAY.isoformat(): {"searches": day, "calls": 1, "tokens": 0, "usd": 0.0}},
        "months": {TODAY.strftime("%Y-%m"): {"searches": month, "calls": 1, "tokens": 0, "usd": 0.0}},
    }), encoding="utf-8")


async def test_daily_limit_refuses_without_calling(tmp_path, kb, clock) -> None:
    write_usage(tmp_path / "wiedza" / "uzycie_wyszukiwarki.json", day=DAILY_LIMIT, month=DAILY_LIMIT)
    researcher = FakeResearcher()
    answer = await make_service(tmp_path, kb, clock, researcher).ask("Rywale Polski", "POL")
    assert answer.origin == "refused" and answer.is_error and researcher.calls == []
    assert "1500" in answer.text and "jutro" in answer.text


async def test_daily_limit_does_not_block_memory(tmp_path, kb, clock) -> None:
    service = make_service(tmp_path, kb, clock)
    await service.ask("Rywale Polski", "POL")
    write_usage(tmp_path / "wiedza" / "uzycie_wyszukiwarki.json", day=DAILY_LIMIT + 5, month=DAILY_LIMIT + 5)
    assert (await service.ask("Rywale Polski", "POL")).origin == "cache"


async def test_monthly_free_limit_adds_one_line_but_still_asks(tmp_path, kb, clock) -> None:
    write_usage(tmp_path / "wiedza" / "uzycie_wyszukiwarki.json", day=10, month=FREE_MONTHLY)
    researcher = FakeResearcher()
    answer = await make_service(tmp_path, kb, clock, researcher).ask("Rywale Polski", "POL")
    assert answer.origin == "fresh" and len(researcher.calls) == 1
    assert MONTHLY_NOTE in answer.text and "14 $/1000" in MONTHLY_NOTE


# --------------------------------------------------------------------------- narzędzie i agent

def test_tool_needs_a_key(fake_keyring, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    assert not has_any_key() and CommunityTools.from_saved(None) is None
    fake_keyring.set_password(SERVICE, credentials.ACCOUNTS["gemini"], GEMINI_KEY)
    tools = CommunityTools.from_saved(None)
    assert tools is not None and [s.name for s in tools.specs()] == [COMMUNITY_TOOL]
    assert tools.specs()[0].kind == "read" and GEMINI_KEY not in repr(tools.service.researcher.providers)


async def test_agent_without_keys_hides_tool_and_explains_setup() -> None:
    model = FakeModel([tool_turn(ToolUse("c1", COMMUNITY_TOOL, {"question": "rywale"})), text_turn("ok")])
    agent = Agent(FakeBridge(), model, lambda e: None, clock=lambda: NOW)
    await agent.ask(1, "Kogo na rywali?")
    result = model.seen[1][-1]["content"][0]
    assert result["is_error"] is True and result["content"][0]["text"] == NO_KEYS
    assert "python -m eu4_supporter.community setup openai" in NO_KEYS and "opcjonalnie" in NO_KEYS


class ToolsModel(FakeModel):
    def __init__(self, turns) -> None:
        super().__init__(turns)
        self.tool_names: list[list[str]] = []

    async def stream_turn(self, *, system, messages, tools, on_progress, on_text):
        self.tool_names.append([t["name"] for t in tools])
        return await super().stream_turn(system=system, messages=messages, tools=tools,
                                         on_progress=on_progress, on_text=on_text)


async def test_agent_runs_community_research_as_read_tool(tmp_path, kb, clock) -> None:
    tools = CommunityTools(make_service(tmp_path, kb, clock))
    use = ToolUse("c1", COMMUNITY_TOOL, {"question": "Kogo wybrać na rywali?", "country_tag": "POL"})
    model = ToolsModel([tool_turn(use), text_turn("Według graczy na Reddicie: Zakon i Moskwa.")])
    events: list[Any] = []
    bridge = FakeBridge()
    agent = Agent(bridge, model, events.append, clock=lambda: NOW, knowledge=kb, community=tools)
    await agent.ask(7, "Kogo na rywali?")
    assert COMMUNITY_TOOL in model.tool_names[0]
    assert model.tool_names[0].index("knowledge_search") < model.tool_names[0].index(COMMUNITY_TOOL)
    assert bridge.pause_calls == 0 and bridge.calls == []
    assert any(isinstance(e, Progress) and e.text_pl == "Pytam społeczność (Reddit, wiki)…" for e in events)
    result = model.seen[1][-1]["content"][0]
    assert "is_error" not in result and "Zakon i Moskwa" in result["content"][0]["text"]
    assert isinstance(events[-1], TurnFinished)
    assert tools.suggestions(7) == [HTML] and tools.suggestions(8) == []


async def test_tool_rejects_bad_country_tag_by_schema(tmp_path, kb, clock) -> None:
    tools = CommunityTools(make_service(tmp_path, kb, clock))
    use = ToolUse("c1", COMMUNITY_TOOL, {"question": "rywale", "country_tag": "pol"})
    model = FakeModel([tool_turn(use), text_turn("ok")])
    agent = Agent(FakeBridge(), model, lambda e: None, clock=lambda: NOW, community=tools)
    await agent.ask(1, "x")
    assert model.seen[1][-1]["content"][0]["is_error"] is True


def test_read_notes_cover_reading_tools() -> None:
    for name in ("game_ui_read", "game_ui_windows", "game_tooltip", "game_alerts", COMMUNITY_TOOL,
                 "game_screenshot", "game_files_search", "game_file_read", "knowledge_search", "knowledge_save",
                 "reddit_search", "reddit_thread"):
        assert READ_NOTES.get(name, "").endswith("…"), name
    # przed wywołaniem tylko pamięć; „Pytam społeczność…” dopiero przed płatnym zapytaniem
    assert READ_NOTES[COMMUNITY_TOOL] == "Sprawdzam w pamięci…"


def test_prompt_has_community_policy() -> None:
    policy = SYSTEM_PROMPT[SYSTEM_PROMPT.index("Wiedza zamiast zgadywania"):]
    assert policy.index("knowledge_search") < policy.index("community_research") < policy.index("web_search") \
        < policy.index("game_files_search")
    assert "do sprawdzenia" in policy and "BEZ ŹRÓDEŁ" in policy and "force_fresh" in policy
    assert "według graczy na Reddicie" in policy and "nie zapisuj" in policy
    assert "community_research" in SYSTEM_PROMPT[:SYSTEM_PROMPT.index("Jak działasz")]


# --------------------------------------------------------------------------- runtime

def test_runtime_exposes_suggestions_and_usage(tmp_path, monkeypatch, clock) -> None:
    import threading
    import time

    from tests.supporter.test_runtime import Bridge, Model
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(claude_credentials, "load_api_key", lambda: "sk-ant-test")
    events: list[Any] = []
    lock = threading.Lock()
    made: list[CommunityTools] = []

    def factory(kb):
        made.append(CommunityTools(make_service(tmp_path, kb, clock)))
        return made[-1]

    rt = runtime_mod.SupporterRuntime(lambda e: (lock.acquire(), events.append(e), lock.release()),
                                      bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings(), community_factory=factory)
    rt.start()
    try:
        deadline = time.monotonic() + 5
        while rt.agent is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert rt.community is made[0] and rt.agent.community is made[0]
        made[0]._remember(3, HTML)
        assert rt.search_suggestions(3) == [HTML] and rt.search_suggestions(4) == []
        assert rt.community_usage()["daily_limit"] == DAILY_LIMIT
    finally:
        rt.shutdown()


def test_runtime_without_keys_has_no_community_but_reports_usage(tmp_path, monkeypatch) -> None:
    import time

    from tests.supporter.test_runtime import Bridge, Model
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(claude_credentials, "load_api_key", lambda: "sk-ant-test")
    rt = runtime_mod.SupporterRuntime(lambda e: None, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings())
    rt.start()
    try:
        deadline = time.monotonic() + 5
        while rt.agent is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert rt.community is None and rt.agent.community is None
        assert rt.search_suggestions(1) == []
        assert rt.community_usage()["searches_today"] == 0
    finally:
        rt.shutdown()


# --------------------------------------------------------------------------- zbieracz

def test_harvest_questions_per_topic() -> None:
    questions = build_questions("POL", ["rywale", "idee", "nieznany temat"], english_name="Poland")
    topics = [t for t, _ in questions]
    assert topics.count("rywale") == 2 and topics.count("idee") == 1 and topics.count("nieznany temat") == 1
    assert all("Polska" in q or "Poland" in q for _, q in questions)


async def test_harvest_stops_at_search_budget(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher(grounded(queries=["a", "b", "c"]))
    service = make_service(tmp_path, kb, clock, researcher, journal=False)
    lines: list[str] = []
    report = await run_harvest(service, "POL", ["rywale", "idee", "otwarcie", "unie"], max_searches=7,
                               out=lines.append)
    assert len(researcher.calls) == 2 and report.searches == 6 and report.asked == 2
    assert report.notes_saved == 2 and report.stop_reason and "budżet 7" in report.stop_reason
    summary = format_report(report)
    assert "Zadane pytania: 2" in summary and "Wyszukiwania w sieci: 6" in summary and "USD" in summary


async def test_harvest_uses_memory_and_dry_run_costs_nothing(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher, journal=False)
    await run_harvest(service, "POL", ["idee"], max_searches=40)
    calls = len(researcher.calls)
    again = await run_harvest(service, "POL", ["idee"], max_searches=40)
    assert again.cache_hits == 1 and again.asked == 0 and len(researcher.calls) == calls
    dry = await run_harvest(service, "POL", ["sejm", "idee"], dry_run=True)
    assert len(researcher.calls) == calls and dry.cache_hits == 1 and dry.skipped == 1
    assert "trzeba by zadać" in format_report(dry, dry_run=True)


async def test_harvest_skips_ungrounded_and_stops_without_key(tmp_path, kb, clock) -> None:
    report = await run_harvest(make_service(tmp_path, kb, clock, FakeResearcher(ungrounded()), journal=False),
                               "POL", ["sejm"], max_searches=40)
    assert report.ungrounded == 1 and report.notes_saved == 0
    no_key = CommunityService(None, kb=kb, cache=ResultCache(tmp_path / "c2", now=clock),
                              usage=SearchUsage(tmp_path / "u2.json", today=clock.today))
    report = await run_harvest(no_key, "POL", ["stany", "unie"], max_searches=40)
    assert report.stop_reason == NO_KEYS and report.asked == 1


def test_cli_harvest_prints_polish_summary(tmp_path, kb, clock, monkeypatch, capsys) -> None:
    researcher = FakeResearcher()
    monkeypatch.setattr(cli, "make_service", lambda: make_service(tmp_path, kb, clock, researcher, journal=False))
    code = cli.main(["harvest", "--country", "pol", "--topics", "rywale, sejm", "--max-searches", "40"])
    out = capsys.readouterr().out
    assert code == 0 and "Zadane pytania: 3" in out and "nowe notatki: 3" in out and "Wyszukiwania w sieci" in out
    assert cli.main(["harvest", "--country", "POL", "--topics", "rywale", "--dry-run"]) == 0
    assert "Próba bez kosztów" in capsys.readouterr().out and len(researcher.calls) == 3
    assert cli.main(["harvest", "--country", "POLSKA", "--topics", "rywale"]) == 1


# --------------------------------------------------------------------------- przegląd: ostrość pamięci, budżet, liczniki

@pytest.mark.parametrize(("stored", "stored_tag", "asked", "asked_tag", "hit"), [
    # pytanie bez kraju nie dostaje rad dla kraju, którego nie nazywa
    ("Jakie idee brać?", "POL", "Jakie idee brać?", None, False),
    ("rywale Polski", "LIT", "rywale Polski", None, False),
    ("Jakie idee brać jako Polska?", "POL", "Jakie idee brać Polską?", None, True),
    # 2 z 3 słów to nie to samo pytanie (przeciwny czasownik)
    ("Kiedy utworzyć Rzeczpospolitą?", "POL", "Kiedy rozwiązać Rzeczpospolitą?", "POL", False),
    ("Czy brać unię z Litwą?", "POL", "Czy zerwać unię z Litwą?", "POL", False),
    # liczby i inne kraje muszą się zgadzać
    ("Kogo wybrać na rywali i sojusze Polską?", "POL", "rywale i sojusze w 1600", "POL", False),
    ("Kogo wybrać na rywali?", "POL", "Kogo wybrać na rywali przeciw Ottomans?", "POL", False),
    ("Jak pokonać Osmanów?", "POL", "How to beat the Ottomans?", "POL", False),
])
def test_similar_note_is_strict(kb, stored, stored_tag, asked, asked_tag, hit) -> None:
    kb.save(**to_note(grounded(), stored, stored_tag, topics=detect_topics(stored)))
    assert (find_similar_note(kb, asked, asked_tag) is not None) is hit


def test_similar_note_untagged_question_may_name_country_by_game_file_name(kb) -> None:
    kb.save(**to_note(grounded(), "Jakie idee brać jako Węgry?", "HUN", topics=["idee"]))
    names = {"HUN": "Hungary"}.get
    assert find_similar_note(kb, "Hungary ideas", None, name_of=names) is None  # inne słowa niż „Węgry”
    kb.save(**to_note(grounded(), "Hungary ideas", "HUN", topics=["idee"]))
    assert find_similar_note(kb, "Hungary ideas", None, name_of=names) is not None
    assert find_similar_note(kb, "ideas", None, name_of=names) is None


async def test_note_from_older_game_patch_is_not_reused(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    await make_service(tmp_path, kb, clock, researcher).ask("Kogo wybrać na rywali Polską?", "POL")
    newer = make_service(tmp_path, kb, clock, researcher)
    newer.patch = "1.38"
    answer = await newer.ask("jacy rywale dla Polski na start", "POL")
    assert answer.origin == "fresh" and len(researcher.calls) == 2


async def test_stale_candidate_does_not_hide_a_fresh_one(tmp_path, kb, clock) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    await service.ask("Kogo wybrać na rywali Polską?", "POL")
    old_id = next(n.id for n in kb.notes() if "spolecznosc" in n.tags)
    stale = kb.get(old_id)
    kb.user_dir.joinpath(f"{old_id}.md").write_text(  # zapisana przy starszej wersji gry
        format_note(replace(stale, game_version="1.37.4")), encoding="utf-8")
    kb.reload()
    clock.now += timedelta(days=400)  # dni nie mają znaczenia, tylko wersja gry
    await service.ask("Kogo Polska ma wziąć na rywali?", "POL", force_fresh=True)
    hit = await service.ask("jacy rywale dla Polski na start", "POL")
    assert hit.origin == "note" and hit.note_id != old_id and len(researcher.calls) == 2


async def test_empty_answer_after_searches_is_counted(tmp_path, kb, clock) -> None:
    empty = CommunityError("empty", "Gemini nie znalazł rad graczy na ten temat.", provider="gemini",
                           usage={"searches": 2, "total_tokens": 400, "estimated_usd": 0.029})
    service = make_service(tmp_path, kb, clock, FakeResearcher(empty))
    answer = await service.ask("Rywale Polski", "POL")
    assert answer.is_error and answer.searches == 2
    snap = service.usage.snapshot()
    assert (snap["searches_today"], snap["calls_today"], snap["tokens_today"]) == (2, 1, 400)


async def test_researcher_fallback_keeps_paid_searches_of_the_first_provider() -> None:
    from eu4_supporter.community.researcher import CommunityResearcher

    class Empty:
        name, model = "gemini", "m"

        async def research(self, question, **_):
            raise CommunityError("empty", "BRAK", provider="gemini",
                                 usage={"searches": 3, "total_tokens": 100, "estimated_usd": 0.04})

    class Good:
        name, model = "openai", "m"

        async def research(self, question, **_):
            return grounded(queries=["a"])

    res = await CommunityResearcher([Empty(), Good()]).research("Kogo na rywali?")
    assert res.usage["earlier_searches"] == 3 and searches_of(res) == 4
    with pytest.raises(CommunityError) as caught:
        await CommunityResearcher([Empty()]).research("Kogo na rywali?")
    assert caught.value.usage["searches"] == 3


async def test_gemini_empty_answer_carries_billed_searches() -> None:
    import httpx2 as httpx
    from eu4_supporter.community.gemini import GeminiProvider

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"candidates": [{
            "content": {"parts": [{"text": "BRAK"}]},
            "groundingMetadata": {"webSearchQueries": ["eu4 x", "eu4 y"]}}],
            "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 5, "totalTokenCount": 105}})

    provider = GeminiProvider("AIza" + "x" * 35, transport=httpx.MockTransport(handler))
    with pytest.raises(CommunityError) as caught:
        await provider.research("Kogo na rywali?")
    assert caught.value.kind == "empty" and caught.value.usage["searches"] == 2
    assert caught.value.usage["estimated_usd"] > 0


async def test_harvest_skips_retry_that_would_break_the_budget(tmp_path, kb, clock) -> None:
    searched_no_sources = ResearchResult(summary_pl="- rada", sources=[], provider="gemini", model="m",
                                         queries=["a", "b"], usage={})
    researcher = FakeResearcher(searched_no_sources)
    service = make_service(tmp_path, kb, clock, researcher, journal=False)
    report = await run_harvest(service, "POL", ["sejm"], max_searches=4)
    assert len(researcher.calls) == 1 and report.searches == 2 and report.ungrounded == 1
    researcher = FakeResearcher(searched_no_sources, grounded(queries=["c"]))
    service = make_service(tmp_path / "b", kb, clock, researcher, journal=False)
    report = await run_harvest(service, "POL", ["stany"], max_searches=8)
    assert len(researcher.calls) == 2 and report.searches == 3 <= 8


async def test_harvest_counts_searches_of_empty_answers(tmp_path, kb, clock) -> None:
    empty = CommunityError("empty", "BRAK", provider="gemini", usage={"searches": 3})
    researcher = FakeResearcher(empty)
    report = await run_harvest(make_service(tmp_path, kb, clock, researcher, journal=False),
                               "POL", ["sejm", "stany", "unie"], max_searches=7)
    assert report.searches == 6 and len(researcher.calls) == 2 and "budżet 7" in (report.stop_reason or "")


def test_usage_keeps_counters_when_the_file_is_busy(tmp_path, clock, monkeypatch) -> None:
    path = tmp_path / "u.json"
    usage = SearchUsage(path, today=clock.today)
    usage.record(grounded(queries=["a", "b", "c"]))
    real_read = Path.read_text
    monkeypatch.setattr("eu4_supporter.community.usage.time.sleep", lambda _s: None)

    def busy(self, *args, **kwargs):
        if self == path:
            raise PermissionError("zajęty")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", busy)
    other = SearchUsage(path, today=clock.today)  # świeży obiekt bez znanego stanu
    other.record(grounded(queries=["d"]))
    assert usage.snapshot()["searches_today"] == 3  # ostatni znany stan
    monkeypatch.setattr(Path, "read_text", real_read)
    assert SearchUsage(path, today=clock.today).snapshot()["searches_today"] == 3  # plik nie wyzerowany


def test_usage_sets_aside_broken_file_and_shares_lock(tmp_path, clock) -> None:
    path = tmp_path / "u.json"
    path.write_text("{zepsute", encoding="utf-8")
    usage = SearchUsage(path, today=clock.today)
    usage.record(grounded(queries=["a"]))
    assert (tmp_path / "u.json.bad").read_text(encoding="utf-8") == "{zepsute"
    assert usage.snapshot()["searches_today"] == 1
    assert SearchUsage(path)._lock is usage._lock
    assert not list(tmp_path.glob("*.tmp"))


def test_cache_sees_entries_of_another_process_and_compaction_keeps_them(tmp_path, clock, monkeypatch) -> None:
    from eu4_supporter.community import cache as cache_mod
    folder = tmp_path / "cache"
    app = ResultCache(folder, now=clock)
    assert app.get("Rywale Polski", "POL", "1.37") is None  # wczytany, pusty
    harvest = ResultCache(folder, now=clock)
    harvest.put("Idee Polski", "POL", "1.37", grounded())
    assert app.get("Idee Polski", "POL", "1.37") is not None
    monkeypatch.setattr(cache_mod, "COMPACT_SLACK", 1)
    for _ in range(4):
        app.put("Rywale Polski", "POL", "1.37", grounded())
    assert ResultCache(folder, now=clock).get("Idee Polski", "POL", "1.37") is not None


async def test_agent_shows_progress_for_new_game_read_procedures_and_passes_the_tag() -> None:
    from eu4_supporter.agent.loop import GAME_READ_NOTE, read_note
    from eu4_supporter.contracts import ToolSpec
    spec = ToolSpec("game_country_overview", "overview", {"type": "object", "properties": {}}, "read")
    assert read_note("game_country_overview", spec) == GAME_READ_NOTE
    act = ToolSpec("game_rivals_set", "set", {"type": "object", "properties": {}}, "act")
    assert read_note("game_rivals_set", act) is None
    assert read_note("tongs_player", ToolSpec("tongs_player", "p", {"type": "object"}, "read")) is None
    model = FakeModel([text_turn("ok")])
    await Agent(FakeBridge(), model, lambda e: None, clock=lambda: NOW).ask(1, "Kogo na rywali?")
    assert "Polska (POL)" in model.seen[0][0]["content"][0]["text"]


def test_cli_ask_uses_memory_second_time(tmp_path, kb, clock, monkeypatch, capsys) -> None:
    researcher = FakeResearcher()
    service = make_service(tmp_path, kb, clock, researcher, journal=False)
    monkeypatch.setattr(cli, "make_ask_service", lambda: service)
    assert cli.main(["ask", "Kogo wybrać na rywali?", "--country", "POL"]) == 0
    first = capsys.readouterr().out
    assert "Zakon i Moskwa" in first and "Zapisałem w notatkach" in first
    assert cli.main(["ask", "kogo wybrać na rywali", "--country", "POL"]) == 0
    assert "z pamięci" in capsys.readouterr().out and len(researcher.calls) == 1
    assert cli.main(["ask", "kogo wybrać na rywali", "--country", "POL", "--fresh"]) == 0
    assert len(researcher.calls) == 2
