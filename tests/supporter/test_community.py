"""Badacz społeczności: Gemini (grounding) i OpenAI (web_search) na httpx.MockTransport, bez sieci i kluczy."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from pathlib import Path

import httpx2 as httpx
import keyring
import pytest

from eu4_supporter.community import __main__ as cli
from eu4_supporter.community import credentials
from eu4_supporter.community.base import (
    CommunityError, ResearchResult, Source, normalize_url, select_sources, split_patch,
)
from eu4_supporter.community.gemini import GeminiProvider
from eu4_supporter.community.gemini import map_error as gemini_map_error
from eu4_supporter.community.openai_provider import OpenAIProvider
from eu4_supporter.community.pricing import estimate_cost_usd
from eu4_supporter.community.prompt import build_prompt
from eu4_supporter.community.researcher import CommunityResearcher, render_for_model, to_note
from eu4_supporter.knowledge.store import KnowledgeBase

GEMINI_KEY = "AIzaTESTgeminiKEY_1234567890abcdefXYZ"
OPENAI_KEY = "sk-proj-TESTopenaiKEY_1234567890abcdef"
REDIR = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/"
SUMMARY = ("- Wybierz Moskwę i Zakon na rywali.\n- Sojusz z Austrią na start.\n"
           "- Spór: czy od razu dziedziczyć Litwę przez unię.\nPatch: 1.37")

REAL = {
    "aaa": "https://www.reddit.com/r/eu4/comments/abc123/poland_opening_guide/?utm_source=share&utm_medium=web",
    "bbb": "https://eu4.paradoxwikis.com/Poland_strategy",
    "ccc": "https://old.reddit.com/r/eu4/comments/abc123/poland_opening_guide",  # ten sam wątek
    "eee": "https://forum.paradoxplaza.com/forum/threads/poland-guide.12345/",
}


@pytest.fixture(autouse=True)
def fake_keyring(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {}

    def delete(service: str, account: str) -> None:
        from keyring.errors import PasswordDeleteError
        if (service, account) not in store:
            raise PasswordDeleteError("brak")
        del store[(service, account)]

    monkeypatch.setattr(keyring, "get_password", lambda s, a: store.get((s, a)))
    monkeypatch.setattr(keyring, "set_password", lambda s, a, v: store.__setitem__((s, a), v))
    monkeypatch.setattr(keyring, "delete_password", delete)
    for name in ("SUPPORTER_GEMINI_API_KEY", "SUPPORTER_OPENAI_API_KEY", "SUPPORTER_GEMINI_MODEL",
                 "SUPPORTER_OPENAI_MODEL", "SUPPORTER_COMMUNITY_PROVIDERS"):
        monkeypatch.delenv(name, raising=False)
    return store


# --------------------------------------------------------------------------- dane

def gemini_payload(text: str = SUMMARY, *, chunks: list[tuple[str, str]] | None = None,
                   supports: list[list[int]] | None = None) -> dict:
    chunks = chunks if chunks is not None else [
        (REDIR + "aaa", "reddit.com"), (REDIR + "bbb", "eu4.paradoxwikis.com"), (REDIR + "ccc", "reddit.com"),
        (REDIR + "ddd", "example.com"), (REDIR + "eee", "forum.paradoxplaza.com"),
    ]
    return {
        "candidates": [{
            "content": {"role": "model", "parts": [{"text": text}]},
            "finishReason": "STOP",
            "groundingMetadata": {
                "webSearchQueries": ["eu4 poland opening rivals 1444", "site:reddit.com/r/eu4 poland"],
                "searchEntryPoint": {"renderedContent": "<div>sugestie</div>"},
                "groundingChunks": [{"web": {"uri": u, "title": t}} for u, t in chunks],
                "groundingSupports": [
                    {"segment": {"startIndex": 0, "endIndex": 10, "text": "x"}, "groundingChunkIndices": ix}
                    for ix in (supports if supports is not None else [[0, 1], [0], [4]])
                ],
            },
        }],
        "usageMetadata": {"promptTokenCount": 200, "toolUsePromptTokenCount": 800,
                          "candidatesTokenCount": 150, "thoughtsTokenCount": 50, "totalTokenCount": 1200},
    }


class Recorder:
    """MockTransport: Gemini/OpenAI odpowiadają z ``api``, adresy Google przekierowują wg ``REAL``."""

    def __init__(self, api: httpx.Response | dict | Exception, *, redirects: dict[str, str] | None = None,
                 redirect_delay: float = 0.0) -> None:
        self.api = api
        self.redirects = REAL if redirects is None else redirects
        self.redirect_delay = redirect_delay
        self.requests: list[httpx.Request] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "vertexaisearch.cloud.google.com":
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            try:
                if self.redirect_delay:
                    await asyncio.sleep(self.redirect_delay)
                target = self.redirects.get(request.url.path.rsplit("/", 1)[-1])
                if target is None:
                    return httpx.Response(404, text="not found")
                if target == "TIMEOUT":
                    raise httpx.ConnectTimeout("slow", request=request)
                return httpx.Response(302, headers={"Location": target})
            finally:
                self.in_flight -= 1
        if isinstance(self.api, Exception):
            raise self.api
        if isinstance(self.api, httpx.Response):
            return self.api
        return httpx.Response(200, json=self.api)

    def api_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host != "vertexaisearch.cloud.google.com"]


def gemini(recorder: Recorder, **kwargs) -> GeminiProvider:
    return GeminiProvider(GEMINI_KEY, transport=httpx.MockTransport(recorder), **kwargs)


def openai_payload() -> dict:
    text = "- Rywale: Moskwa i Zakon.\n- Unia z Litwą przez dziedziczenie.\nPatch: 1.36"
    return {
        "id": "resp_1", "status": "completed",
        "output": [
            {"type": "web_search_call", "id": "ws_1", "status": "completed",
             "action": {"type": "search", "query": "eu4 poland rivals",
                        "sources": [{"type": "url", "url": "https://www.reddit.com/r/eu4/comments/zzz999/other/"}]}},
            {"type": "web_search_call", "id": "ws_2", "status": "completed",
             "action": {"type": "open_page", "url": "https://eu4.paradoxwikis.com/Poland"}},
            {"type": "message", "status": "completed", "role": "assistant", "content": [{
                "type": "output_text", "text": text,
                "annotations": [
                    {"type": "url_citation", "url": "https://www.reddit.com/r/eu4/comments/abc123/poland/?utm_source=openai",
                     "title": "Poland opening", "start_index": 0, "end_index": 25},
                    {"type": "url_citation", "url": "https://eu4.paradoxwikis.com/Poland?utm_source=openai",
                     "title": "Poland - Europa Universalis 4 Wiki", "start_index": 0, "end_index": 25},
                    {"type": "url_citation", "url": "https://www.reddit.com/r/eu4/comments/abc123/poland/",
                     "title": "Poland opening", "start_index": 26, "end_index": 60},
                ],
            }]},
        ],
        "usage": {"input_tokens": 3000, "output_tokens": 400, "total_tokens": 3400,
                  "output_tokens_details": {"reasoning_tokens": 250}},
    }


def result(provider: str = "gemini", *, sources: list[Source] | None = None, corroborated: bool = False,
           summary: str = "- Rada pierwsza.\n- Rada druga.", patch: str | None = "1.37") -> ResearchResult:
    return ResearchResult(
        summary_pl=summary, provider=provider, model="fake-model", queries=["q"], patch_note=patch,
        sources=sources if sources is not None else [
            Source("https://www.reddit.com/r/eu4/comments/abc123/poland/", "Poland opening"),
            Source("https://eu4.paradoxwikis.com/Poland", "Poland"),
            Source("https://forum.paradoxplaza.com/forum/threads/x.1/", "x"),
        ],
        usage={"estimated_usd": 0.0123}, corroborated=corroborated,
    )


class FakeProvider:
    def __init__(self, name: str, *, error: CommunityError | None = None, delay: float = 0.0,
                 res: ResearchResult | None = None) -> None:
        self.name, self.model = name, "fake-model"
        self.error, self.delay, self.res = error, delay, res
        self.calls: list[dict] = []

    async def research(self, question, *, country_tag=None, country_name=None, max_sources=6, situation=""):
        self.calls.append({"question": question, "tag": country_tag, "name": country_name})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.res or result(self.name)


# --------------------------------------------------------------------------- Gemini

async def test_gemini_request_shape_and_no_key_leak(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    recorder = Recorder(gemini_payload())
    provider = gemini(recorder)
    res = await provider.research("Jakich rywali wybrać?", country_tag="pol", country_name="Poland")

    api = recorder.api_requests()
    assert len(api) == 1
    req = api[0]
    assert req.method == "POST"
    assert str(req.url) == ("https://generativelanguage.googleapis.com/v1beta/models/"
                            "gemini-3.5-flash-lite:generateContent")
    assert req.headers["x-goog-api-key"] == GEMINI_KEY
    body = json.loads(req.content)
    assert body["tools"] == [{"google_search": {}}]
    prompt = body["contents"][0]["parts"][0]["text"]
    assert "Jakich rywali wybrać?" in prompt and "Poland (tag POL)" in prompt
    # polecenie osobno w systemInstruction: tylko tak flash-lite szuka przy polskim pytaniu (pomiar 2026-12-10)
    instruction = body["systemInstruction"]["parts"][0]["text"]
    assert "site:reddit.com/r/eu4" in instruction and "Polish" in instruction and "usernames" in instruction
    assert "site:reddit.com" not in prompt and "Jakich rywali" not in instruction
    # adresy pośrednie Google: bez klucza
    redirects = [r for r in recorder.requests if r.url.host == "vertexaisearch.cloud.google.com"]
    assert redirects and all("x-goog-api-key" not in r.headers for r in redirects)
    assert GEMINI_KEY not in caplog.text and GEMINI_KEY not in repr(provider)
    assert res.provider == "gemini" and res.model == "gemini-3.5-flash-lite"


async def test_gemini_parses_text_sources_and_resolves_redirects() -> None:
    res = await gemini(Recorder(gemini_payload())).research("Poland opening rivals 1444")
    assert res.summary_pl.startswith("- Wybierz Moskwę") and "Patch:" not in res.summary_pl
    assert res.patch_note == "1.37"
    assert res.queries == ["eu4 poland opening rivals 1444", "site:reddit.com/r/eu4 poland"]
    assert res.search_entry_html == "<div>sugestie</div>"
    urls = [s.url for s in res.sources]
    # reddit (bez śledzących parametrów, duplikat ze old.reddit usunięty), wiki, forum, potem nierozwinięty
    assert urls == [
        "https://www.reddit.com/r/eu4/comments/abc123/poland_opening_guide/",
        "https://eu4.paradoxwikis.com/Poland_strategy",
        "https://forum.paradoxplaza.com/forum/threads/poland-guide.12345",
        REDIR + "ddd",
    ]
    titles = [s.title for s in res.sources]
    assert titles[:3] == ["poland opening guide", "Poland strategy", "poland guide"]
    assert res.sources[3].redirect and res.sources[3].title == "example.com"
    assert res.corroborated  # wsparcie [0, 1]: reddit + wiki
    assert res.usage["input_tokens"] == 1000 and res.usage["output_tokens"] == 200
    assert res.usage["searches"] == 2 and res.usage["estimated_usd"] > 0


async def test_gemini_caps_sources() -> None:
    res = await gemini(Recorder(gemini_payload())).research("Poland", max_sources=2)
    assert [s.url for s in res.sources] == [
        "https://www.reddit.com/r/eu4/comments/abc123/poland_opening_guide/",
        "https://eu4.paradoxwikis.com/Poland_strategy",
    ]


async def test_gemini_redirect_failures_keep_redirect_and_concurrency_is_bounded() -> None:
    chunks = [(REDIR + f"r{i}", "reddit.com") for i in range(8)]
    redirects = {f"r{i}": f"https://www.reddit.com/r/eu4/comments/id{i}/t{i}/" for i in range(8)}
    redirects["r2"] = "TIMEOUT"
    recorder = Recorder(gemini_payload(chunks=chunks, supports=[]), redirects=redirects, redirect_delay=0.02)
    res = await gemini(recorder).research("Poland", max_sources=10)
    assert recorder.max_in_flight <= 3
    by_redirect = [s for s in res.sources if s.redirect]
    assert [s.url for s in by_redirect] == [REDIR + "r2"] and by_redirect[0].title == "reddit.com"
    assert len(res.sources) == 8
    assert not res.corroborated


async def test_gemini_resolution_budget_keeps_partial_results() -> None:
    chunks = [(REDIR + "aaa", "reddit.com")]
    recorder = Recorder(gemini_payload(chunks=chunks, supports=[[0]]), redirect_delay=0.5)
    res = await gemini(recorder, resolve_budget=0.05).research("Poland")
    assert res.sources == [Source(REDIR + "aaa", "reddit.com", redirect=True)]


@pytest.mark.parametrize(("status", "body", "kind"), [
    (400, {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                     "status": "INVALID_ARGUMENT", "details": [{"reason": "API_KEY_INVALID"}]}}, "bad_key"),
    (403, {"error": {"code": 403, "status": "PERMISSION_DENIED"}}, "bad_key"),
    (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                     "message": "quota GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}}, "rate_limit"),
    (429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                     "message": "quota GenerateRequestsPerDayPerProjectPerModel-FreeTier"}}, "quota"),
    (400, {"error": {"code": 400, "message": "Search grounding requires billing to be enabled."}}, "quota"),
    (503, {"error": {"code": 503, "status": "UNAVAILABLE"}}, "api"),
    (404, {"error": {"code": 404, "status": "NOT_FOUND"}}, "api"),
])
async def test_gemini_error_mapping(status: int, body: dict, kind: str) -> None:
    with pytest.raises(CommunityError) as info:
        await gemini(Recorder(httpx.Response(status, json=body))).research("Poland")
    error = info.value
    assert error.kind == kind and error.status == status and error.provider == "gemini"
    assert error.message_pl and GEMINI_KEY not in error.message_pl
    if kind == "quota":
        assert "AI Studio" in error.message_pl


@pytest.mark.parametrize(("exc", "fragment"), [
    (httpx.ConnectError("down"), "Brak połączenia"),
    (httpx.ReadTimeout("slow"), "na czas"),
])
async def test_gemini_network_errors(exc: Exception, fragment: str) -> None:
    with pytest.raises(CommunityError) as info:
        await gemini(Recorder(exc)).research("Poland")
    assert info.value.kind == "network" and fragment in info.value.message_pl


@pytest.mark.parametrize("payload", [gemini_payload(text="BRAK"), {"candidates": []},
                                     {"promptFeedback": {"blockReason": "SAFETY"}}])
async def test_gemini_empty_answers(payload: dict) -> None:
    with pytest.raises(CommunityError) as info:
        await gemini(Recorder(payload)).research("Poland")
    assert info.value.kind == "empty"


async def test_no_key_makes_no_request() -> None:
    recorder = Recorder(gemini_payload())
    with pytest.raises(CommunityError) as info:
        await GeminiProvider(None, transport=httpx.MockTransport(recorder)).research("Poland")
    assert info.value.kind == "no_key" and "setup gemini" in info.value.message_pl
    assert recorder.requests == []


# --------------------------------------------------------------------------- OpenAI

async def test_openai_request_shape_and_parsing(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    recorder = Recorder(openai_payload())
    provider = OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(recorder))
    res = await provider.research("Rywale Polski", country_tag="POL")

    req = recorder.requests[0]
    assert str(req.url) == "https://api.openai.com/v1/responses"
    assert req.headers["authorization"] == f"Bearer {OPENAI_KEY}"
    body = json.loads(req.content)
    assert body["model"] == "gpt-6-luna"
    tool = body["tools"][0]
    assert tool["type"] == "web_search"
    assert set(tool["filters"]["allowed_domains"]) == {"reddit.com", "eu4.paradoxwikis.com", "forum.paradoxplaza.com"}
    # store: true, bo tylko zapisaną odpowiedź da się kontynuować (previous_response_id przy dopytaniu)
    assert body["max_tool_calls"] == 3 and body["tool_choice"] == "required" and body["store"] is True
    assert "previous_response_id" not in body
    assert "Player's country: POL" in body["input"]
    assert OPENAI_KEY not in caplog.text and OPENAI_KEY not in repr(provider)

    assert res.summary_pl.startswith("- Rywale") and res.patch_note == "1.36"
    assert [s.url for s in res.sources] == [
        "https://www.reddit.com/r/eu4/comments/abc123/poland/", "https://eu4.paradoxwikis.com/Poland",
    ]
    assert res.queries == ["eu4 poland rivals"]
    assert res.usage["searches"] == 1 and res.usage["reasoning_tokens"] == 250
    assert res.corroborated  # ten sam fragment: reddit + wiki
    assert res.response_id == "resp_1"


@pytest.mark.parametrize(("status", "code", "kind"), [
    (401, "invalid_api_key", "bad_key"), (429, "insufficient_quota", "quota"),
    (429, "rate_limit_exceeded", "rate_limit"), (500, "server_error", "api"), (400, "invalid_request", "api"),
])
async def test_openai_error_mapping_scrubs_key(status: int, code: str, kind: str,
                                               caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    body = {"error": {"code": code, "message": f"Incorrect API key provided: {OPENAI_KEY[:12]}***cdef. {OPENAI_KEY}"}}
    provider = OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(Recorder(httpx.Response(status, json=body))))
    with pytest.raises(CommunityError) as info:
        await provider.research("Poland")
    assert info.value.kind == kind and info.value.provider == "openai"
    assert OPENAI_KEY not in info.value.detail and OPENAI_KEY[:12] not in info.value.detail
    assert OPENAI_KEY[:12] not in caplog.text


async def test_openai_falls_back_to_consulted_sources_and_empty() -> None:
    payload = openai_payload()
    payload["output"][2]["content"][0]["annotations"] = []
    res = await OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(Recorder(payload))).research("Poland")
    assert [s.url for s in res.sources] == ["https://www.reddit.com/r/eu4/comments/zzz999/other/"]
    assert not res.corroborated

    payload["output"] = [payload["output"][0]]
    payload["status"] = "incomplete"
    with pytest.raises(CommunityError) as info:
        await OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(Recorder(payload))).research("Poland")
    assert info.value.kind == "empty"


# --------------------------------------------------------------------------- badacz

async def test_quota_on_gemini_falls_back_to_openai() -> None:
    first = FakeProvider("gemini", error=CommunityError("quota", "limit", provider="gemini"))
    second = FakeProvider("openai")
    res = await CommunityResearcher([first, second]).research("Rywale Polski", country_tag="pol")
    assert res.provider == "openai" and res.usage["fallback_from"] == ["gemini"]
    assert second.calls[0]["tag"] == "POL"


@pytest.mark.parametrize("error", [
    CommunityError("rate_limit", "x", provider="gemini"), CommunityError("network", "x", provider="gemini"),
    CommunityError("no_key", "x", provider="gemini"), CommunityError("empty", "x", provider="gemini"),
    CommunityError("api", "x", provider="gemini", status=503),
])
async def test_fallback_kinds(error: CommunityError) -> None:
    second = FakeProvider("openai")
    res = await CommunityResearcher([FakeProvider("gemini", error=error), second]).research("Poland")
    assert res.provider == "openai"


@pytest.mark.parametrize("error", [
    CommunityError("bad_key", "zły klucz", provider="gemini"),
    CommunityError("api", "HTTP 400", provider="gemini", status=400),
])
async def test_no_fallback_on_bad_key_or_client_error(error: CommunityError) -> None:
    second = FakeProvider("openai")
    with pytest.raises(CommunityError) as info:
        await CommunityResearcher([FakeProvider("gemini", error=error), second]).research("Poland")
    assert info.value is error and second.calls == []


async def test_slow_first_provider_leaves_time_for_fallback() -> None:
    slow = FakeProvider("gemini", delay=5)
    second = FakeProvider("openai")
    res = await CommunityResearcher([slow, second], budget=4.0, first_share=0.05).research("Poland")
    assert res.provider == "openai" and res.usage["fallback_from"] == ["gemini"]


async def test_total_budget_gives_polish_timeout() -> None:
    with pytest.raises(CommunityError) as info:
        await CommunityResearcher([FakeProvider("gemini", delay=5)], budget=0.05).research("Poland")
    assert info.value.kind == "network" and "za długo" in info.value.message_pl


async def test_no_keys_at_all_gives_setup_hint_without_network() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"nie powinno być zapytania: {request.url}")

    researcher = CommunityResearcher.from_config(transport=httpx.MockTransport(fail))
    assert [p.name for p in researcher.providers] == ["openai", "gemini"]  # decyzja właściciela 2026-12-10
    with pytest.raises(CommunityError) as info:
        await researcher.research("Poland")
    assert info.value.kind == "no_key" and "setup openai" in info.value.message_pl
    assert info.value.message_pl.index("setup openai") < info.value.message_pl.index("setup gemini")


async def test_keys_from_keyring_and_env(fake_keyring, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_keyring[("EU4 Supporter", "gemini")] = GEMINI_KEY
    monkeypatch.setenv("SUPPORTER_OPENAI_API_KEY", OPENAI_KEY)
    monkeypatch.setenv("SUPPORTER_COMMUNITY_PROVIDERS", "OpenAI, gemini, nope")
    assert credentials.load_key("gemini") == GEMINI_KEY
    assert credentials.load_key("openai") == OPENAI_KEY
    researcher = CommunityResearcher.from_config()
    assert [p.name for p in researcher.providers] == ["openai", "gemini"]
    assert all(k[1] in ("gemini", "openai") for k in fake_keyring)


async def test_all_fail_reports_first_real_error() -> None:
    researcher = CommunityResearcher([
        FakeProvider("gemini", error=CommunityError("quota", "limit Gemini", provider="gemini")),
        FakeProvider("openai", error=CommunityError("no_key", "brak OpenAI", provider="openai")),
    ])
    with pytest.raises(CommunityError) as info:
        await researcher.research("Poland")
    assert info.value.message_pl == "limit Gemini"


# --------------------------------------------------------------------------- notatka i tekst dla modelu

def test_to_note_fits_knowledge_base(tmp_path: Path) -> None:
    sources = [Source(f"https://www.reddit.com/r/eu4/comments/id{i}/t/", f"wątek {i}") for i in range(11)]
    sources.append(Source(REDIR + "x", "reddit.com", redirect=True))
    res = result(sources=sources, summary="- " + "bardzo długa rada " * 200, patch="1.35–1.36")
    question = "Jak grać Polską, żeby " + "naprawdę " * 30 + "wygrać?"
    note = to_note(res, question, "pol")
    assert len(note["title"]) <= 120 and note["title"].startswith("Rady graczy (POL):")
    assert len(note["body"]) <= 1500 and "sprawdź w grze" in note["body"]
    assert note["kind"] == "strategia" and note["patch"] == "1.36"
    assert note["tags"][:2] == ["POL", "spolecznosc"] and len(note["tags"]) <= 12
    assert len(note["sources"]) == 10 and all("vertexaisearch" not in s["url"] for s in note["sources"])
    assert note["confidence"] == "do sprawdzenia"

    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=None, today=lambda: date(2026, 12, 10))
    saved = kb.save(**note)
    assert saved.created and saved.note.confidence == "do sprawdzenia"
    assert kb.search("Polska rady graczy", tag="spolecznosc", count_use=False)


def test_to_note_confidence_and_redirect_only_sources() -> None:
    assert to_note(result(corroborated=True), "Rywale Polski", "POL")["confidence"] == "prawdopodobne"
    one = [Source("https://www.reddit.com/r/eu4/comments/a1/x/", "x"),
           Source("https://www.reddit.com/r/eu4/comments/a1/x/comment/zz/", "x")]
    assert to_note(result(sources=one, corroborated=True), "Rywale", None)["confidence"] == "do sprawdzenia"
    only_redirect = to_note(result(sources=[Source(REDIR + "q", "reddit.com", redirect=True)]), "Rywale", "1X")
    assert only_redirect["sources"][0]["url"].startswith(REDIR) and only_redirect["tags"] == ["spolecznosc"]
    assert only_redirect["patch"] == "1.37"
    with pytest.raises(CommunityError):
        to_note(result(sources=[]), "Rywale", "POL")


def test_render_for_model() -> None:
    text = render_for_model(result(sources=[Source("https://eu4.paradoxwikis.com/Poland", "Poland"),
                                            Source(REDIR + "q", "reddit.com", redirect=True)]))
    assert "gemini / fake-model" in text and "patch 1.37" in text and "- Rada pierwsza." in text
    assert "1. Poland — https://eu4.paradoxwikis.com/Poland" in text and "2. reddit.com" in text
    assert "tymczasowy" in text and "do sprawdzenia" in text


def test_source_helpers_and_patch_split() -> None:
    assert normalize_url("https://old.reddit.com/r/eu4/comments/abc/x?utm_source=share#c") == \
        "https://www.reddit.com/r/eu4/comments/abc/x/"
    assert normalize_url("https://example.com/a/?utm_source=openai&id=5") == "https://example.com/a?id=5"
    picked = select_sources([Source("https://example.com/a", "A"), Source("https://example.com/a/", "A2"),
                             Source("https://www.reddit.com/r/eu4/comments/k/y/", "reddit.com")], 5)
    assert [s.title for s in picked] == ["y", "A"]
    assert split_patch("- a\nPatch: nieznany") == ("- a", None)
    assert split_patch("- a") == ("- a", None)
    assert "Player's country" not in build_prompt("q")


def test_cost_estimate() -> None:
    usage = {"input_tokens": 1_000_000, "output_tokens": 0, "searches": 2}
    assert estimate_cost_usd("openai", "gpt-6-luna", usage) == pytest.approx(0.10 + 0.02)
    assert estimate_cost_usd("gemini", "gemini-3.5-flash-lite", usage) == pytest.approx(0.30 + 0.028)
    assert estimate_cost_usd("gemini", "unknown-model", usage) is None


# --------------------------------------------------------------------------- CLI

def test_cli_setup_saves_key_without_printing_it(fake_keyring, monkeypatch, capsys) -> None:
    prompts: list[str] = []
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": prompts.append(prompt) or f"  {GEMINI_KEY}\n")
    assert cli.main(["setup", "gemini"]) == 0
    assert fake_keyring[("EU4 Supporter", "gemini")] == GEMINI_KEY
    out = capsys.readouterr().out
    assert GEMINI_KEY not in out and "Zapisałem klucz Gemini" in out and "check gemini" in out
    assert prompts and GEMINI_KEY not in prompts[0]


def test_cli_setup_rejects_claude_key_and_empty(fake_keyring, monkeypatch, capsys) -> None:
    claude_key = "sk-ant-api03-" + "x" * 40
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": claude_key)
    assert cli.main(["setup", "openai"]) == 1
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "")
    assert cli.main(["setup", "gemini"]) == 1
    assert fake_keyring == {}
    assert claude_key not in capsys.readouterr().out


def test_cli_forget(fake_keyring, capsys) -> None:
    fake_keyring[("EU4 Supporter", "openai")] = OPENAI_KEY
    fake_keyring[("EU4 Supporter", "anthropic")] = "sk-ant-zostaje"
    assert cli.main(["forget", "openai"]) == 0
    assert ("EU4 Supporter", "openai") not in fake_keyring and ("EU4 Supporter", "anthropic") in fake_keyring
    assert cli.main(["forget", "openai"]) == 0
    out = capsys.readouterr().out
    assert "Usunąłem klucz OpenAI" in out and "Nie było zapisanego klucza OpenAI" in out


def test_cli_check_prints_only_short_summary(monkeypatch, capsys) -> None:
    seen: list = []
    provider = FakeProvider("gemini")
    monkeypatch.setattr(cli, "make_researcher", lambda names: seen.append(names) or CommunityResearcher([provider]))
    assert cli.main(["check", "gemini"]) == 0
    out = capsys.readouterr().out
    assert seen == [["gemini"]] and provider.calls[0]["question"] == cli.CHECK_QUESTION
    assert "OK: gemini / fake-model, źródeł: 3" in out
    assert "1. Poland opening" in out and "2. Poland" in out and "3." not in out and "Rada" not in out


def test_cli_check_and_ask_count_toward_daily_search_limit(monkeypatch, tmp_path) -> None:
    from eu4_supporter.community.service import default_usage
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "make_researcher", lambda names: CommunityResearcher([FakeProvider("gemini")]))
    monkeypatch.setattr(cli, "country_name_for", lambda tag: None)
    assert cli.main(["check"]) == 0 and cli.main(["ask", "jakich rywali wybrać"]) == 0
    snapshot = default_usage().snapshot()
    assert snapshot["calls_today"] == 2 and snapshot["searches_today"] >= 2


def test_cli_check_error(monkeypatch, capsys) -> None:
    error = CommunityError("bad_key", "Google odrzucił klucz Gemini.", provider="gemini")
    monkeypatch.setattr(cli, "make_researcher", lambda names: CommunityResearcher([FakeProvider("gemini", error=error)]))
    assert cli.main(["check"]) == 1
    assert "Błąd: Google odrzucił klucz Gemini." in capsys.readouterr().out


def test_cli_ask(monkeypatch, capsys) -> None:
    provider = FakeProvider("openai")
    monkeypatch.setattr(cli, "make_researcher", lambda names: CommunityResearcher([provider]))
    monkeypatch.setattr(cli, "country_name_for", lambda tag: "Poland")
    assert cli.main(["ask", "jakich rywali wybrać", "--country", "pol"]) == 0
    out = capsys.readouterr().out
    assert provider.calls == [{"question": "jakich rywali wybrać", "tag": "POL", "name": "Poland"}]
    assert "- Rada pierwsza." in out and "Patch: 1.37" in out
    assert "1. Poland opening — https://www.reddit.com/r/eu4/comments/abc123/poland/" in out
    assert "openai / fake-model" in out and "0.0123 USD" in out


# --------------------------------------------------------------------------- przegląd: poprawność względem API

async def test_researcher_deadline_keeps_paid_gemini_answer_when_redirects_are_slow() -> None:
    """Rozwijanie linków Google nie może przekroczyć terminu badacza (wynik byłby stracony)."""
    from eu4_supporter.community.base import ATTEMPT_DEADLINE

    recorder = Recorder(gemini_payload(), redirect_delay=3.0)
    researcher = CommunityResearcher([gemini(recorder, resolve_budget=5.0)], budget=1.6)
    res = await researcher.research("Poland opening rivals 1444")
    assert res.provider == "gemini" and res.summary_pl.startswith("- Wybierz")
    assert res.sources and all(s.redirect for s in res.sources)
    assert ATTEMPT_DEADLINE.get() is None  # termin nie wycieka poza próbę


async def test_researcher_deadline_too_short_skips_redirect_resolution() -> None:
    recorder = Recorder(gemini_payload(), redirect_delay=3.0)
    res = await CommunityResearcher([gemini(recorder, resolve_budget=5.0)], budget=1.1).research("Poland")
    assert res.provider == "gemini"
    assert not [r for r in recorder.requests if r.url.host == "vertexaisearch.cloud.google.com"]


async def test_gemini_free_tier_grounding_400_falls_back_but_request_bug_does_not() -> None:
    unavailable = httpx.Response(400, json={"error": {
        "code": 400, "status": "FAILED_PRECONDITION",
        "message": "Grounding with Google Search is not available on the free tier."}})
    second = FakeProvider("openai")
    res = await CommunityResearcher([gemini(Recorder(unavailable)), second]).research("Poland")
    assert res.provider == "openai" and res.usage["fallback_from"] == ["gemini"]

    bug = httpx.Response(400, json={"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                               "message": 'Unknown name "google_search" at tools[0]'}})
    other = FakeProvider("openai")
    with pytest.raises(CommunityError) as info:
        await CommunityResearcher([gemini(Recorder(bug)), other]).research("Poland")
    assert info.value.kind == "api" and info.value.status == 400 and other.calls == []


async def test_unexpected_response_shapes_become_polish_errors() -> None:
    payload = gemini_payload()
    payload["candidates"][0]["groundingMetadata"]["groundingChunks"] = [{"web": "nie-słownik"}]
    with pytest.raises(CommunityError) as info:
        await gemini(Recorder(payload)).research("Poland")
    assert info.value.kind == "api" and "nieczytelną" in info.value.message_pl

    odd = {"status": "completed", "output": [{"type": "web_search_call", "action": "search"}]}
    provider = OpenAIProvider(OPENAI_KEY, transport=httpx.MockTransport(Recorder(odd)))
    with pytest.raises(CommunityError) as info:
        await provider.research("Poland")
    assert info.value.kind == "api" and "nieczytelną" in info.value.message_pl


# --------------------------------------------------------------------------- przegląd: sekrety, prywatność, koszt

async def test_first_provider_not_cut_when_fallback_has_no_key() -> None:
    """Zapas bez klucza: pierwszy dostawca dostaje cały budżet (przerwanie wyrzuciłoby opłacone wyszukiwanie)."""
    slow = FakeProvider("gemini", delay=0.3)
    keyless = FakeProvider("openai", error=CommunityError("no_key", "brak", provider="openai"))
    keyless.has_key = False
    res = await CommunityResearcher([slow, keyless], budget=5.0, first_share=0.05).research("Poland")
    assert res.provider == "gemini" and keyless.calls == []

    keyed = FakeProvider("openai")
    res = await CommunityResearcher([FakeProvider("gemini", delay=0.3), keyed], budget=5.0,
                                    first_share=0.05).research("Poland")
    assert res.provider == "openai" and len(keyed.calls) == 1


def test_providers_report_has_key_without_exposing_it() -> None:
    assert GeminiProvider(GEMINI_KEY).has_key and not GeminiProvider("  ").has_key
    assert OpenAIProvider(OPENAI_KEY).has_key and not OpenAIProvider(None).has_key


def test_prompt_asks_for_bounded_searches_and_carries_no_personal_data() -> None:
    prompt = build_prompt("Jakich rywali?", country_tag="POL", country_name="Poland")
    assert "at most 3 web searches" in prompt
    for private in (str(Path.home()), Path.home().name, "Users"):
        assert private not in prompt


async def test_gemini_error_echoing_key_is_scrubbed_from_detail_logs_and_message(
        caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    body = {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                      "message": f"quota PerDay for key {GEMINI_KEY} (masked {GEMINI_KEY[:10]}****)"}}
    with pytest.raises(CommunityError) as info:
        await gemini(Recorder(httpx.Response(429, json=body))).research("Poland")
    error = info.value
    assert error.kind == "quota"
    for text in (error.detail, error.message_pl, str(error), repr(error), caplog.text):
        assert GEMINI_KEY not in text and GEMINI_KEY[:10] not in text


def test_clean_summary_drops_inline_links_with_tracking() -> None:
    """e2e 2026-12-10: OpenAI wstawił w radę „([reddit.com](…?utm_source=openai))”; źródła idą osobną listą."""
    from eu4_supporter.community.base import clean_summary

    raw = ("- Dania lub Zakon mogą być rywalami na start. ([reddit.com](https://www.reddit.com/r/eu4/comments/hrbmuh"
           "?utm_source=openai))\n- Zobacz [wiki EU4](https://eu4.paradoxwikis.com/Rivals) o rywalach.")
    assert clean_summary(raw) == ("- Dania lub Zakon mogą być rywalami na start.\n"
                                  "- Zobacz wiki EU4 o rywalach.")
