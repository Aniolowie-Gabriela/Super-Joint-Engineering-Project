"""Badacz społeczności: kolejność OpenAI -> Gemini i dopytania w tym samym wątku (jak tryb AI Google'a).

Wszystko na atrapach (httpx2 MockTransport albo atrapa badacza): bez sieci, bez prawdziwych kluczy.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx2 as httpx
import pytest

from eu4_supporter.agent.loop import Agent
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.community import __main__ as cli
from eu4_supporter.community import credentials
from eu4_supporter.community.base import STRICT_SEARCH, CommunityError, ResearchResult, Source
from eu4_supporter.community.cache import ResultCache, cache_key
from eu4_supporter.community.gemini import GeminiProvider
from eu4_supporter.community.openai_provider import OpenAIProvider
from eu4_supporter.community.prompt import FOLLOW_UP_CONTEXT_CAP, cap_context
from eu4_supporter.community.researcher import DEFAULT_ORDER, NO_KEYS, CommunityResearcher, provider_order
from eu4_supporter.community.service import CommunityService
from eu4_supporter.community.threads import LIMIT_MESSAGE, THREAD_TTL, ThreadRegistry
from eu4_supporter.community.tools import (
    COMMUNITY_SPEC, COMMUNITY_TOOL, MEMORY_NOTE, NETWORK_NOTE, CommunityTools,
)
from eu4_supporter.community.usage import SearchUsage
from eu4_supporter.contracts import Progress, ToolUse
from eu4_supporter.credentials import SERVICE
from eu4_supporter.knowledge.store import SEED_DIR, KnowledgeBase

from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn

OPENAI_KEY = "sk-proj-TESTopenaiKEY_1234567890abcdef"
GEMINI_KEY = "AIzaTESTgeminiKEY_1234567890abcdefXYZ"
REDDIT = "https://www.reddit.com/r/eu4/comments/abc123/poland_rivals/"
REDDIT2 = "https://www.reddit.com/r/eu4/comments/def456/poland_ideas/"
WIKI = "https://eu4.paradoxwikis.com/Poland"
OPENAI_URL = "https://api.openai.com/v1/responses"
ROOT_Q = "Kogo wybrać na rywali?"
FOLLOW_Q = "A co, jeśli Moskwa jest już w sojuszu z Litwą?"


# --------------------------------------------------------------------------- atrapy

def openai_payload(response_id: str, text: str, *, searched: bool = True, cite: bool = True,
                   tokens: tuple[int, int] = (13000, 600)) -> dict:
    output: list[dict] = []
    if searched:
        output.append({"type": "web_search_call", "id": f"ws_{response_id}", "status": "completed",
                       "action": {"type": "search", "query": "eu4 poland rivals",
                                  "sources": [{"type": "url", "url": REDDIT2}]}})
    annotations = [{"type": "url_citation", "url": REDDIT, "title": "Poland rivals",
                    "start_index": 0, "end_index": 20}] if cite else []
    output.append({"type": "message", "status": "completed", "role": "assistant",
                   "content": [{"type": "output_text", "text": text, "annotations": annotations}]})
    return {"id": response_id, "status": "completed", "output": output,
            "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1], "total_tokens": sum(tokens)}}


def gemini_payload(text: str, *, grounded: bool = True) -> dict:
    meta = {
        "webSearchQueries": ["eu4 poland muscovy lithuania alliance"],
        "groundingChunks": [{"web": {"uri": REDDIT2, "title": "reddit.com"}}],
        "groundingSupports": [{"segment": {"startIndex": 0, "endIndex": 5}, "groundingChunkIndices": [0]}],
    } if grounded else {}
    return {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP",
                            "groundingMetadata": meta}],
            "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 100, "totalTokenCount": 1000}}


class Sequenced:
    """MockTransport: kolejne odpowiedzi z listy (ostatnia powtarzana), zapisuje ciała zapytań."""

    def __init__(self, *responses: dict | httpx.Response) -> None:
        self.responses = list(responses)
        self.bodies: list[dict] = []
        self.urls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.urls.append(str(request.url))
        self.bodies.append(json.loads(request.content))
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)


def grounded(summary: str = "- Rywale: Zakon i Moskwa.\nPatch: 1.37", *, provider: str = "openai",
             response_id: str | None = "resp_root", sources: list[Source] | None = None) -> ResearchResult:
    return ResearchResult(
        summary_pl=summary, provider=provider, model="fake-model", queries=["eu4 poland rivals"],
        sources=sources if sources is not None else [Source(REDDIT, "Poland rivals"), Source(WIKI, "Poland")],
        patch_note="1.37", usage={"total_tokens": 1000, "estimated_usd": 0.011, "searches": 1},
        response_id=response_id,
    )


class ThreadResearcher:
    """Atrapa badacza z dopytaniami: ``research`` daje korzeń, ``follow_up`` kolejne odpowiedzi."""

    def __init__(self, root: ResearchResult | None = None,
                 *follow: ResearchResult | CommunityError) -> None:
        self.root = root or grounded()
        self.follow = list(follow) or [grounded("- Wtedy rywalizuj z Zakonem.", response_id="resp_f")]
        self.calls: list[dict[str, Any]] = []
        self.follow_calls: list[dict[str, Any]] = []

    async def research(self, question, *, country_tag=None, country_name=None, max_sources=6, situation=""):
        self.calls.append({"question": question, "tag": country_tag})
        return self.root

    async def follow_up(self, question, *, provider, response_id, context, country_tag=None, country_name=None,
                        max_sources=6, situation=""):
        self.follow_calls.append({"question": question, "provider": provider, "response_id": response_id,
                                  "context": context, "tag": country_tag, "strict": STRICT_SEARCH.get()})
        answer = self.follow.pop(0) if len(self.follow) > 1 else self.follow[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 10, 12, 0)

    def __call__(self) -> datetime:
        return self.now

    def today(self):
        return self.now.date()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def kb(tmp_path: Path, clock: Clock) -> KnowledgeBase:
    return KnowledgeBase(tmp_path / "wiedza", seed_dir=SEED_DIR, today=clock.today)


def make_service(tmp_path: Path, kb: KnowledgeBase | None, clock: Clock, researcher: Any) -> CommunityService:
    return CommunityService(
        researcher, kb=kb, cache=ResultCache(tmp_path / "wiedza" / "cache", now=clock),
        usage=SearchUsage(tmp_path / "wiedza" / "uzycie_wyszukiwarki.json", today=clock.today),
        journal_path=tmp_path / "dziennik.jsonl", country_name=lambda tag: {"POL": "Poland"}.get(tag), now=clock,
    )


def research_id(text: str) -> str:
    first = text.splitlines()[0]
    assert first.startswith("[badanie r-") and first.endswith("]"), first
    return first[len("[badanie "):-1]


async def call(tools: CommunityTools, **args: Any) -> tuple[str, bool]:
    outcome = await tools.call(COMMUNITY_TOOL, args)
    return outcome.content[0]["text"], outcome.is_error


# --------------------------------------------------------------------------- kolejność i zapas

def test_default_order_is_openai_then_gemini_and_setup_hint_says_so() -> None:
    assert DEFAULT_ORDER == ("openai", "gemini") and provider_order() == ("openai", "gemini")
    assert "setup openai" in NO_KEYS and NO_KEYS.index("setup openai") < NO_KEYS.index("setup gemini")


async def test_openai_first_and_gemini_only_as_fallback(fake_keyring) -> None:
    fake_keyring.set_password(SERVICE, credentials.ACCOUNTS["openai"], OPENAI_KEY)
    fake_keyring.set_password(SERVICE, credentials.ACCOUNTS["gemini"], GEMINI_KEY)
    ok = Sequenced(openai_payload("resp_1", "- Rywale: Zakon i Moskwa.\nPatch: 1.37"))
    res = await CommunityResearcher.from_config(transport=httpx.MockTransport(ok)).research("Rywale Polski")
    assert res.provider == "openai" and res.response_id == "resp_1"
    assert ok.urls == [OPENAI_URL]

    quota = httpx.Response(429, json={"error": {"code": "insufficient_quota", "message": "no money"}})
    both = Sequenced(quota, gemini_payload("- Rywale: Zakon.\nPatch: 1.37"))
    res = await CommunityResearcher.from_config(transport=httpx.MockTransport(both)).research("Rywale Polski")
    assert res.provider == "gemini" and res.usage["fallback_from"] == ["openai"]
    assert both.urls[0] == OPENAI_URL and "generativelanguage" in both.urls[1]


async def test_first_provider_cap_only_when_fallback_has_key() -> None:
    import asyncio

    class Slow:
        name, model = "openai", "m"

        def __init__(self, has_key: bool = True) -> None:
            self.has_key = has_key
            self.calls = 0

        async def research(self, question, **kwargs):
            self.calls += 1
            await asyncio.sleep(0.3)
            return grounded()

    keyless = Slow(has_key=False)
    keyless.name = "gemini"
    res = await CommunityResearcher([Slow(), keyless], budget=5.0, first_share=0.05).research("Poland")
    assert res.provider == "openai" and keyless.calls == 0  # zapas bez klucza: pierwszy ma cały budżet


# --------------------------------------------------------------------------- OpenAI: wątek po stronie dostawcy

async def test_openai_follow_up_uses_previous_response_id_and_auto_tool_choice() -> None:
    transport = Sequenced(openai_payload("resp_2", "- Wtedy Zakon.\nPatch: 1.37", searched=False, cite=False))
    provider = OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(transport))
    res = await provider.follow_up(FOLLOW_Q, previous_response_id="resp_1", context="Original question: x",
                                   country_tag="POL", country_name="Poland")
    body = transport.bodies[0]
    assert body["previous_response_id"] == "resp_1" and body["tool_choice"] == "required" and body["store"] is True
    assert body["tools"][0]["filters"]["allowed_domains"]  # filtr domen zostaje
    assert "follow-up question: " + FOLLOW_Q in body["input"] and "Original question" not in body["input"]
    assert res.response_id == "resp_2" and res.usage["thread"] == "native" and res.usage["searches"] == 0
    assert OPENAI_KEY not in json.dumps(body)


async def test_openai_follow_up_without_live_thread_sends_context_and_requires_search() -> None:
    lost = httpx.Response(400, json={"error": {"code": "previous_response_not_found",
                                               "message": "Previous response with id 'resp_1' not found."}})
    transport = Sequenced(lost, openai_payload("resp_3", "- Zakon.\nPatch: 1.37"))
    provider = OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(transport))
    res = await provider.follow_up(FOLLOW_Q, previous_response_id="resp_1",
                                   context="Original question: Kogo na rywali?\nAnswer: - Zakon.")
    first, second = transport.bodies
    assert first["previous_response_id"] == "resp_1"
    assert "previous_response_id" not in second and second["tool_choice"] == "required"
    assert "Original question: Kogo na rywali?" in second["input"]
    assert res.usage["thread"] == "emulated"

    other = httpx.Response(400, json={"error": {"code": "invalid_request", "message": "bad"}})
    provider = OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(Sequenced(other)))
    with pytest.raises(CommunityError) as info:
        await provider.follow_up(FOLLOW_Q, previous_response_id="resp_1", context="x")
    assert info.value.kind == "api"  # zwykły błąd zapytania nie udaje zgubionego wątku


# --------------------------------------------------------------------------- id badań i limit

async def test_root_and_follow_up_ids_map_to_threads(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher(
        grounded(response_id="resp_root"),
        grounded("- Wtedy Zakon.", response_id="resp_f1"),
        grounded("- I sojusz z Czechami.", response_id="resp_f2"),
    )
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    text, error = await call(tools, question=ROOT_Q, country_tag="POL")
    root = research_id(text)
    assert not error and "Zakon i Moskwa" in text

    text, error = await call(tools, question=FOLLOW_Q, follow_up_of=root)
    first = research_id(text)
    assert not error and first != root and "Dopytanie 1/3 w wątku " + root in text
    assert researcher.follow_calls[0]["response_id"] == "resp_root"
    assert researcher.follow_calls[0]["provider"] == "openai" and researcher.follow_calls[0]["tag"] == "POL"

    # dopytanie do dopytania: dalej ten sam korzeń, wątek od ostatniej odpowiedzi
    text, error = await call(tools, question="A jakie idee wtedy?", follow_up_of=f"[badanie {first}]")
    assert not error and "Dopytanie 2/3 w wątku " + root in text
    assert researcher.follow_calls[1]["response_id"] == "resp_f1"
    context = researcher.follow_calls[1]["context"]
    assert context.startswith("Original question: " + ROOT_Q) and FOLLOW_Q in context
    assert len(researcher.calls) == 1


async def test_follow_up_limit_is_three_per_root(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher(grounded(), CommunityError("network", "Brak połączenia z OpenAI.", provider="openai"),
                                  grounded("- Rada.", response_id="resp_x"))
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])

    text, error = await call(tools, question="Pierwsze dopytanie o Litwę", follow_up_of=root)
    assert error and text == "Brak połączenia z OpenAI."  # błąd nie zjada limitu
    last = root
    for number in range(1, 4):
        text, error = await call(tools, question=f"Dopytanie numer {number} o Litwę", follow_up_of=last)
        assert not error, text
        last = research_id(text)
    text, error = await call(tools, question="Czwarte dopytanie o Litwę", follow_up_of=last)
    assert error and text == LIMIT_MESSAGE == "Limit dopytań w tym wątku (3) — zadaj nowe pytanie."
    assert len(researcher.follow_calls) == 4  # 1 nieudane + 3 udane, czwarte już bez zapytania

    # nowe pytanie to nowy wątek z nowym limitem
    fresh_root = research_id((await call(tools, question="Jakie idee wybrać Polską?", country_tag="POL"))[0])
    assert not (await call(tools, question="A druga grupa idei?", follow_up_of=fresh_root))[1]


async def test_unknown_or_expired_follow_up_is_one_line_error(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher()
    service = make_service(tmp_path, kb, clock, researcher)
    ticks = [1000.0]
    service.threads = ThreadRegistry(clock=lambda: ticks[0])
    tools = CommunityTools(service)
    progress: list[str] = []

    outcome = await tools.call(COMMUNITY_TOOL, {"question": FOLLOW_Q, "follow_up_of": "r-dead"},
                               progress=progress.append)
    text = outcome.content[0]["text"]
    assert outcome.is_error and "\n" not in text and "r-dead" in text and "zadaj nowe pytanie" in text
    assert progress == [] and researcher.follow_calls == []

    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])
    ticks[0] += THREAD_TTL + 1
    text, error = await call(tools, question=FOLLOW_Q, follow_up_of=root)
    assert error and "\n" not in text and root in text and "wygasłe" in text
    assert researcher.follow_calls == []


# --------------------------------------------------------------------------- Gemini: wątek udawany tekstem

async def test_gemini_follow_up_sends_capped_context_in_system_instruction() -> None:
    transport = Sequenced(gemini_payload("- Wtedy Zakon.\nPatch: 1.37"))
    provider = GeminiProvider(GEMINI_KEY, transport=httpx.MockTransport(transport))
    long_context = "Original question: " + ROOT_Q + "\n" + "Answer: " + "bardzo długa rada " * 1000
    res = await provider.follow_up(FOLLOW_Q, context=long_context, country_tag="POL", country_name="Poland",
                                   previous_response_id="resp_ignored")
    body = transport.bodies[0]
    system = body["systemInstruction"]["parts"][0]["text"]
    user = body["contents"][0]["parts"][0]["text"]
    assert "Original question: " + ROOT_Q in system and "NOT a source" in system
    start = system.index("Original question")
    end = system.index("\n\nThe player now asks")
    assert end - start <= FOLLOW_UP_CONTEXT_CAP
    assert "MUST run at least one web search" not in system  # nakaz szukania dopiero przy ponownej próbie
    assert user.startswith("Player's follow-up question: " + FOLLOW_Q)
    assert "resp_ignored" not in json.dumps(body)
    assert res.usage["thread"] == "emulated" and res.provider == "gemini"
    assert len(cap_context(long_context)) <= FOLLOW_UP_CONTEXT_CAP
    assert cap_context(long_context).startswith("Original question: " + ROOT_Q)


async def test_gemini_thread_follow_up_retries_strict_and_is_marked(tmp_path, kb, clock) -> None:
    transport = Sequenced(gemini_payload("- Rywale: Zakon i Moskwa.\nPatch: 1.37"),
                          gemini_payload("- Z pamięci modelu.", grounded=False),
                          gemini_payload("- Wtedy Zakon i Szwecja.\nPatch: 1.37"))
    gemini = GeminiProvider(GEMINI_KEY, transport=httpx.MockTransport(transport), resolve_budget=0.0)
    keyless_openai = OpenAIProvider(None)
    researcher = CommunityResearcher([keyless_openai, gemini])
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])

    text, error = await call(tools, question=FOLLOW_Q, follow_up_of=root)
    assert not error and "Zakon i Szwecja" in text
    assert "bez wątku po stronie dostawcy" in text and "z nakazem szukania" in text
    first, second = transport.bodies[1:3]
    for body in (first, second):
        assert "Original question: " + ROOT_Q in body["systemInstruction"]["parts"][0]["text"]
    assert "MUST run at least one web search" not in first["systemInstruction"]["parts"][0]["text"]
    assert "MUST run at least one web search" in second["systemInstruction"]["parts"][0]["text"]


# --------------------------------------------------------------------------- pamięć, notatki, liczniki

async def test_follow_up_is_cached_and_saved_as_note(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher(grounded(), grounded("- Wtedy rywalizuj z Zakonem i Szwecją.",
                                                       response_id="resp_f", sources=[Source(REDDIT2, "ideas")]))
    service = make_service(tmp_path, kb, clock, researcher)
    tools = CommunityTools(service)
    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])
    text, _ = await call(tools, question=FOLLOW_Q, follow_up_of=root)
    assert "Zapisałem to w notatkach" in text
    note_id = text.split("Zapisałem to w notatkach (id: ", 1)[1].split(")", 1)[0]
    note = kb.get(note_id)
    assert note is not None and f"Pytanie: {ROOT_Q} → {FOLLOW_Q}" in note.body
    assert note.sources[0].url == REDDIT2 and "POL" in note.tags

    entry = service.cache.get(ROOT_Q, "POL", service.patch, follow_up=FOLLOW_Q)
    assert entry is not None and entry.question == f"{ROOT_Q} → {FOLLOW_Q}"
    assert entry.key == cache_key(ROOT_Q, "POL", service.patch, FOLLOW_Q) != cache_key(
        f"{ROOT_Q} {FOLLOW_Q}", "POL", service.patch)
    assert service.cache.get(FOLLOW_Q, "POL", service.patch) is None  # samo dopytanie to inne pytanie

    # to samo dopytanie w innym wątku tego samego pytania: z pamięci, bez płatnego zapytania
    root2 = research_id((await call(tools, question="kogo wybrać na RYWALI", country_tag="POL"))[0])
    progress: list[str] = []
    outcome = await tools.call(COMMUNITY_TOOL, {"question": FOLLOW_Q.upper(), "follow_up_of": root2},
                               progress=progress.append)
    assert not outcome.is_error and "(z pamięci, 2026-12-10)" in outcome.content[0]["text"]
    assert len(researcher.follow_calls) == 1 and progress == []
    journal = [json.loads(x) for x in (tmp_path / "dziennik.jsonl").read_text(encoding="utf-8").splitlines()]
    assert journal[1]["follow_up_of"] == root and journal[1]["question"] == f"{ROOT_Q} → {FOLLOW_Q}"


async def test_native_follow_up_counts_zero_searches_but_tokens(tmp_path, kb, clock) -> None:
    transport = Sequenced(
        openai_payload("resp_1", "- Rywale: Zakon i Moskwa.\nPatch: 1.37", tokens=(13000, 600)),
        # model w wątku nie szukał, ale cytuje wynik poprzedniego wyszukiwania
        openai_payload("resp_2", "- Wtedy Zakon.\nPatch: 1.37", searched=False, cite=True, tokens=(14000, 300)),
        openai_payload("resp_3", "- Idee: Influence.\nPatch: 1.37", searched=False, cite=False, tokens=(15000, 200)),
        openai_payload("resp_4", "- Szwecja jako rywal.\nPatch: 1.37", searched=True, tokens=(16000, 200)),
    )
    researcher = CommunityResearcher([OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(transport))])
    service = make_service(tmp_path, kb, clock, researcher)
    tools = CommunityTools(service)
    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])
    assert service.usage.snapshot()["searches_today"] == 1

    text, error = await call(tools, question=FOLLOW_Q, follow_up_of=root)
    first = research_id(text)
    assert not error and "bez nowego wyszukiwania" in text
    snap = service.usage.snapshot()
    assert snap["searches_today"] == 1 and snap["calls_today"] == 2 and snap["tokens_today"] == 13600 + 14300

    text, error = await call(tools, question="A jakie idee wtedy?", follow_up_of=first)
    assert not error and REDDIT in text  # bez cytatów: źródła z poprzedniego badania
    assert transport.bodies[2]["previous_response_id"] == "resp_2"
    assert service.usage.snapshot()["searches_today"] == 1

    text, error = await call(tools, question="A kogo na trzeciego rywala?", follow_up_of=root)
    assert not error and "z nowym wyszukiwaniem" in text
    assert transport.bodies[3]["previous_response_id"] == "resp_1"
    snap = service.usage.snapshot()
    assert snap["searches_today"] == 2 and snap["calls_today"] == 4
    assert all(body["store"] is True for body in transport.bodies)
    assert [b["tool_choice"] for b in transport.bodies] == ["required", "required", "required", "required"]


# --------------------------------------------------------------------------- narzędzie, postęp, prompt, CLI

def test_tool_schema_has_follow_up_of() -> None:
    props = COMMUNITY_SPEC.input_schema["properties"]
    assert props["follow_up_of"]["type"] == "string" and "follow_up_of" not in COMMUNITY_SPEC.input_schema["required"]
    assert "follow_up_of" in COMMUNITY_SPEC.description and "[badanie r-3f9a]" in COMMUNITY_SPEC.description


async def test_agent_progress_memory_first_network_only_when_paying(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher()
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    use = ToolUse("c1", COMMUNITY_TOOL, {"question": ROOT_Q, "country_tag": "POL"})

    async def run(turn: int) -> list[str]:
        events: list[Any] = []
        model = FakeModel([tool_turn(use), text_turn("ok")])
        await Agent(FakeBridge(), model, events.append, clock=lambda: NOW, community=tools).ask(turn, "Rywale?")
        assert model.seen[1][-1]["content"][0]["content"][0]["text"].startswith("[badanie r-")
        # FakeModel dokłada własne linijki („notatka”): liczą się tylko linijki narzędzia
        return [e.text_pl for e in events if isinstance(e, Progress) and e.text_pl in (MEMORY_NOTE, NETWORK_NOTE)]

    assert await run(1) == [MEMORY_NOTE, NETWORK_NOTE]
    assert await run(2) == [MEMORY_NOTE]  # z pamięci: bez „Pytam społeczność…”
    assert MEMORY_NOTE == "Sprawdzam w pamięci…" and len(researcher.calls) == 1


def test_prompt_has_follow_up_paragraph() -> None:
    flat = " ".join(SYSTEM_PROMPT.split())
    # id badania znika razem z odczytami, więc dopytać można tylko w tej samej odpowiedzi
    assert ("W tej samej odpowiedzi możesz dopytać badacza w jego wątku (follow_up_of = id badania), gdy odpowiedź "
            "jest ogólna, sprzeczna albo nie dotyczy sytuacji gracza.") in flat
    policy = SYSTEM_PROMPT[SYSTEM_PROMPT.index("Wiedza zamiast zgadywania"):SYSTEM_PROMPT.index("Jak odpowiadasz")]
    assert "follow_up_of" in policy


def test_cli_ask_answers_from_memory_without_keys(tmp_path, kb, clock, monkeypatch, capsys) -> None:
    class Keyless:
        name, model, has_key = "openai", "m", False
        calls = 0

        async def research(self, question, **kwargs):
            Keyless.calls += 1
            raise CommunityError("no_key", "brak klucza", provider="openai")

    service = make_service(tmp_path, kb, clock, CommunityResearcher([Keyless()]))
    service.cache.put(ROOT_Q, "POL", service.patch, grounded())
    monkeypatch.setattr(cli, "make_ask_service", lambda: service)
    assert cli.main(["ask", "kogo wybrać na rywali", "--country", "pol"]) == 0
    out = capsys.readouterr().out
    assert "z pamięci" in out and "Zakon i Moskwa" in out and Keyless.calls == 0
    assert "[badanie" not in out  # id badania jest tylko dla modelu
    assert cli.main(["ask", "kogo wybrać na rywali", "--country", "POL", "--fresh"]) == 1
    assert Keyless.calls == 1 and "Błąd:" in capsys.readouterr().out


# --------------------------------------------------------------------------- pomiar na żywo 2026-12-10

PLC_Q = "Jak założyć Rzeczpospolitą Obojga Narodów jako Polska? Jakie są wymagania?"


async def test_native_follow_up_without_search_or_citations_is_shown_but_not_saved(tmp_path, kb, clock) -> None:
    """Na żywo: dopytanie „przed technologią 10?” bez wyszukiwania i bez cytatów dało błędne „nie da się”
    (gra: 8 po wydarzeniu flavor_pol.32), a z linkami poprzedniego badania wyglądało na potwierdzone."""
    transport = Sequenced(
        openai_payload("resp_1", "- Rywale: Zakon i Moskwa.\nPatch: 1.37"),
        openai_payload("resp_2", "- Nie, potrzebujesz technologii 10.\nPatch: 1.37", searched=False, cite=False),
    )
    researcher = CommunityResearcher([OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(transport))])
    service = make_service(tmp_path, kb, clock, researcher)
    tools = CommunityTools(service)
    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])
    community_notes = lambda: [n for n in kb.notes() if "spolecznosc" in n.tags and not n.seed]  # noqa: E731
    assert len(community_notes()) == 1

    text, error = await call(tools, question=FOLLOW_Q, follow_up_of=root)
    assert not error and research_id(text) != root
    assert "bez nowego wyszukiwania i bez cytatów" in text and "Nie zapisałem tego" in text
    assert REDDIT in text and "Zapisałem to w notatkach" not in text
    assert len(community_notes()) == 1
    assert service.cache.get(ROOT_Q, "POL", service.patch, follow_up=FOLLOW_Q) is None
    assert len(transport.bodies) == 2


async def test_reworded_commonwealth_question_hits_the_note(tmp_path, kb, clock) -> None:
    """Na żywo ta parafraza kosztowała drugie wyszukiwanie (nakładanie 0,375: „warunki/trzeba/spełnić/utworzyła”)."""
    service = make_service(tmp_path, kb, clock, ThreadResearcher(grounded("- Unia z Litwą, ADM 10.\nPatch: 1.37")))
    first = await service.ask(PLC_Q, "POL")
    assert first.origin == "fresh" and first.note_saved
    for question in ("Jakie warunki trzeba spełnić, żeby Polska utworzyła Rzeczpospolitą Obojga Narodów?",
                     "What are the requirements to form the Commonwealth as Poland?"):
        answer = service.lookup_sync(question, "POL")
        assert answer is not None and answer.origin == "note" and answer.note_id == first.note_id, question
    assert service.lookup_sync("Kiedy rozwiązać Rzeczpospolitą?", "POL") is None
    assert service.lookup_sync("Jak założyć Rzeczpospolitą jako Litwa? Jakie są wymagania?", "LIT") is None


async def test_openai_search_counter_counts_billed_calls_not_queries(tmp_path, kb, clock) -> None:
    """Na żywo jedno ``web_search_call`` miało 3 zapytania; OpenAI liczy opłatę za wywołanie."""
    payload = openai_payload("resp_1", "- Unia z Litwą.\nPatch: 1.37")
    payload["output"][0]["action"] = {"type": "search", "queries": ["a site:reddit.com", "b", "c"],
                                      "sources": [{"type": "url", "url": REDDIT2}]}
    transport = Sequenced(payload)
    researcher = CommunityResearcher([OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(transport))])
    service = make_service(tmp_path, kb, clock, researcher)
    answer = await service.ask(PLC_Q, "POL")
    assert answer.result is not None and len(answer.result.queries) == 3
    assert answer.searches == 1 and service.usage.snapshot()["searches_today"] == 1
    assert answer.result.usage["estimated_usd"] == pytest.approx((13000 * 0.10 + 600 * 0.50) / 1e6 + 0.01)


async def test_follow_ups_with_the_same_beginning_get_separate_notes(tmp_path, kb, clock) -> None:
    """Na żywo tytuł „PLC_Q → Czy da się to zrobić…” był ucięty, a notatka o tym samym tytule jest
    nadpisywana: inne dopytanie z tym samym początkiem zastąpiłoby cudzą radę."""
    researcher = ThreadResearcher(
        grounded("- Unia z Litwą, ADM 10.\nPatch: 1.37"),
        grounded("- Tak, ADM 8 po wydarzeniu.\nPatch: 1.37", response_id="resp_a", sources=[Source(REDDIT2, "a")]),
        grounded("- Tak, decyzją bez unii.\nPatch: 1.37", response_id="resp_b", sources=[Source(WIKI, "b")]),
    )
    service = make_service(tmp_path, kb, clock, researcher)
    root = await service.ask(PLC_Q, "POL")
    first = await service.follow_up("Czy da się to zrobić przed technologią administracyjną 10?",
                                    root.research_id, "POL")
    second = await service.follow_up("Czy da się to zrobić bez unii z Litwą?", root.research_id, "POL")
    assert first.note_saved and second.note_saved and first.note_id != second.note_id
    note = kb.get(first.note_id)
    assert note is not None and "ADM 8" in note.body
    assert note.title.startswith("Rady graczy (POL): Czy da się to zrobić przed technologią administracyjną 10? "
                                 "(dopytanie do: Jak założyć")
    assert f"Pytanie: {PLC_Q} → Czy da się to zrobić przed technologią administracyjną 10?" in note.body


# --------------------------------------------------------------------------- przegląd: czas życia wątków, limit, klucze

async def test_new_conversation_forgets_research_ids_and_limits(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher()
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    agent = Agent(FakeBridge(), FakeModel([]), lambda e: None, clock=lambda: NOW, community=tools)
    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])
    assert not (await call(tools, question=FOLLOW_Q, follow_up_of=root))[1]

    agent.reset()  # „Nowa rozmowa” w runtime woła Agent.reset
    text, error = await call(tools, question="A co z Czechami?", follow_up_of=root)
    assert error and root in text and "zadaj nowe pytanie" in text
    assert len(researcher.follow_calls) == 1

    # w nowej rozmowie to samo pytanie ma znowu pełną pulę dopytań
    again = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])
    assert "Dopytanie 1/3" in (await call(tools, question="A co z Czechami?", follow_up_of=again))[0]


async def test_reasking_the_same_question_does_not_reopen_the_follow_up_limit(tmp_path, kb, clock) -> None:
    researcher = ThreadResearcher(grounded(), grounded("- Rada.", response_id="resp_x"))
    tools = CommunityTools(make_service(tmp_path, kb, clock, researcher))
    root = research_id((await call(tools, question=ROOT_Q, country_tag="POL"))[0])
    for number in range(1, 4):
        assert not (await call(tools, question=f"Dopytanie numer {number} o Litwę", follow_up_of=root))[1]

    # to samo pytanie jeszcze raz (z pamięci, za darmo) i parafraza (ta sama notatka): nowe id, ten sam limit
    for question in (ROOT_Q, "jacy rywale dla Polski na start"):
        text, error = await call(tools, question=question, country_tag="POL")
        assert not error and "(z pamięci" in text
        again = research_id(text)
        assert again != root
        text, error = await call(tools, question="Dopytanie numer 4 o Litwę", follow_up_of=again)
        assert error and text == LIMIT_MESSAGE
    assert len(researcher.calls) == 1 and len(researcher.follow_calls) == 3


async def test_follow_up_to_follow_up_is_cached_under_the_whole_path(tmp_path, kb, clock) -> None:
    """„A co z tym?” po dopytaniu o Litwę i po dopytaniu o Moskwę to dwa różne pytania."""
    researcher = ThreadResearcher(
        grounded(),
        grounded("- Litwa: unia.", response_id="resp_lit", sources=[Source(REDDIT2, "lit")]),
        grounded("- Z Litwą: najpierw unia, potem PU.", response_id="resp_lit2", sources=[Source(REDDIT2, "lit2")]),
        grounded("- Moskwa: rywal.", response_id="resp_mos", sources=[Source(WIKI, "mos")]),
        grounded("- Z Moskwą: sojusz z Krymem.", response_id="resp_mos2", sources=[Source(WIKI, "mos2")]),
    )
    service = make_service(tmp_path, kb, clock, researcher)
    root = await service.ask(ROOT_Q, "POL")
    lit = await service.follow_up("A co z Litwą?", root.research_id)
    lit2 = await service.follow_up("A jak to zrobić najszybciej?", lit.research_id)
    service.new_conversation()  # pamięć dopytań przeżywa rozmowę (60 dni), limit i id nie
    root_b = await service.ask(ROOT_Q, "POL")
    assert root_b.origin == "cache"
    mos = await service.follow_up("A co z Moskwą?", root_b.research_id)
    mos2 = await service.follow_up("A jak to zrobić najszybciej?", mos.research_id)

    assert lit2.origin == "fresh" and "Z Litwą" in lit2.text
    assert mos2.origin == "fresh" and "Z Moskwą" in mos2.text and "(z pamięci" not in mos2.text
    assert len(researcher.follow_calls) == 4
    assert lit2.question == f"{ROOT_Q} → A co z Litwą? → A jak to zrobić najszybciej?"
    path = ("A co z Litwą?", "A jak to zrobić najszybciej?")
    assert service.cache.get(ROOT_Q, "POL", service.patch, follow_up=path) is not None
    assert service.cache.get(ROOT_Q, "POL", service.patch, follow_up=path[1]) is None
    # jedno dopytanie: klucz jak dotąd (zapisana pamięć dalej działa)
    assert cache_key(ROOT_Q, "POL", "1.37", ("A co z Litwą?",)) == cache_key(ROOT_Q, "POL", "1.37", "A co z Litwą?")
    note = kb.get(lit2.note_id)
    assert note is not None and note.title.startswith("Rady graczy (POL): A jak to zrobić najszybciej? (dopytanie do: ")

    # ta sama ścieżka w kolejnej rozmowie: z pamięci
    service.new_conversation()
    again = await service.ask(ROOT_Q, "POL")
    first = await service.follow_up("a co z litwą", again.research_id)
    second = await service.follow_up("A jak to zrobić NAJSZYBCIEJ?", first.research_id)
    assert first.origin == second.origin == "cache" and len(researcher.follow_calls) == 4


def test_registry_is_lru_and_clear_drops_everything() -> None:
    registry = ThreadRegistry(max_threads=2)
    a = registry.add(parent=None, question="a", country_tag=None, provider="openai", response_id="r1", answer="x")
    b = registry.add(parent=None, question="b", country_tag=None, provider="openai", response_id="r2", answer="y")
    assert registry.get(a.research_id) is a  # świeżo użyty
    registry.add(parent=None, question="c", country_tag=None, provider="openai", response_id="r3", answer="z")
    assert registry.get(a.research_id) is a and registry.get(b.research_id) is None
    child = registry.add(parent=a, question="d", country_tag=None, provider="openai", response_id="r4", answer="w")
    assert child.limit_key == a.limit_key == a.research_id and child.path == ("d",)
    assert registry.try_reserve(a.limit_key) and registry.used(a.limit_key) == 1
    registry.clear()
    assert registry.get(a.research_id) is None and registry.used(a.limit_key) == 0


async def test_follow_up_with_inherited_sources_is_not_journaled(tmp_path, kb, clock) -> None:
    transport = Sequenced(
        openai_payload("resp_1", "- Rywale: Zakon i Moskwa.\nPatch: 1.37"),
        openai_payload("resp_2", "- Nie, potrzebujesz technologii 10.\nPatch: 1.37", searched=False, cite=False),
    )
    researcher = CommunityResearcher([OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(transport))])
    service = make_service(tmp_path, kb, clock, researcher)
    root = await service.ask(ROOT_Q, "POL")
    answer = await service.follow_up(FOLLOW_Q, root.research_id)
    assert not answer.is_error and answer.result is not None and answer.result.usage["inherited_sources"]
    journal = (tmp_path / "dziennik.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(journal) == 1 and json.loads(journal[0])["research_id"] == root.research_id
