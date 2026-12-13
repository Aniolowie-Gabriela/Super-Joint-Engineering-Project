"""Reddit przez oficjalne API: klient (token, limity, błędy), parsowanie, narzędzia w pętli agenta,
zbieracz notatek i polecenia gracza. Sieć to wyłącznie httpx MockTransport; keyring to atrapa (conftest)."""

from __future__ import annotations

import asyncio
import base64
import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx2 as httpx
import pytest

from eu4_supporter.agent.claude import COMMUNITY_TOOLS
from eu4_supporter.agent.loop import Agent
from eu4_supporter.agent.prompts import SYSTEM_PROMPT
from eu4_supporter.config import COMMUNITY_DOMAINS
from eu4_supporter.contracts import ActionDone, Progress, ToolUse, TurnFinished
from eu4_supporter.credentials import SERVICE
from eu4_supporter.knowledge import KnowledgeBase
from eu4_supporter.knowledge.store import MAX_BODY, MAX_TAGS
from eu4_supporter.reddit import __main__ as cli
from eu4_supporter.reddit import credentials as reddit_credentials
from eu4_supporter.reddit.client import RedditClient, RedditError, platform_name, user_agent
from eu4_supporter.reddit.credentials import RedditCredentials
from eu4_supporter.reddit.harvest import copies_source, country_name, harvest, topic_query
from eu4_supporter.reddit.models import (
    OLD_PATCH_LABEL, normalize_url, parse_post_id, patch_label, patch_of, render_posts, to_timestamp,
)
from eu4_supporter.reddit.tools import REDDIT_NAMES, RedditTools
from tests.supporter.test_agent_loop import NOW, FakeBridge, FakeModel, text_turn, tool_turn

SECRET = "s3cr3t-NEVER-PRINT"
CREDS = RedditCredentials("abcdefghij1234", SECRET, "Gracz")
NEW = to_timestamp(date(2024, 6, 1))     # 1.37
MID = to_timestamp(date(2023, 12, 1))    # 1.36
OLD = to_timestamp(date(2022, 6, 1))     # przed 1.35


# --------------------------------------------------------------------------- atrapy API

def post(pid: str, title: str = "Poland rivals guide", *, score: int = 100, comments: int = 20,
         created: float = NEW, selftext: str = "Rival Muscovy early.", **extra: Any) -> dict[str, Any]:
    data = {"id": pid, "name": f"t3_{pid}", "title": title, "selftext": selftext, "score": score,
            "num_comments": comments, "created_utc": created, "permalink": f"/r/eu4/comments/{pid}/some_title/",
            "link_flair_text": "Tip", "author": "PosterName", "over_18": False, "removed_by_category": None}
    data.update(extra)
    return {"kind": "t3", "data": data}


def comment(cid: str, body: str, *, score: int = 10, author: str = "SomeUser", **extra: Any) -> dict[str, Any]:
    data = {"id": cid, "body": body, "score": score, "author": author, "created_utc": NEW,
            "permalink": f"/r/eu4/comments/x/t/{cid}/", "stickied": False, "depth": 0}
    data.update(extra)
    return {"kind": "t1", "data": data}


def listing(*children: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "Listing", "data": {"children": list(children), "after": None}}


def thread_payload(head: dict[str, Any], *comments: dict[str, Any]) -> list[dict[str, Any]]:
    return [listing(head), listing(*comments)]


class Api:
    """Reddit w pamięci: token na www.reddit.com, reszta na oauth.reddit.com wg ścieżki."""

    def __init__(self, routes: dict[str, Any] | None = None) -> None:
        self.routes = routes or {}
        self.requests: list[httpx.Request] = []
        self.token_calls = 0
        self.token_status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "www.reddit.com" and request.url.path == "/api/v1/access_token":
            self.token_calls += 1
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"message": "Unauthorized"})
            return httpx.Response(200, json={"access_token": f"tok{self.token_calls}", "token_type": "bearer",
                                             "expires_in": 3600, "scope": "read"})
        route = self.routes.get(request.url.path)
        if route is None:
            return httpx.Response(404, json={"message": "Not Found"})
        if callable(route):
            return route(request)
        return route if isinstance(route, httpx.Response) else httpx.Response(200, json=route)

    def api(self) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == "oauth.reddit.com"]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def make_client(api: Api, creds: RedditCredentials | None = CREDS) -> tuple[RedditClient, Clock]:
    clock = Clock()
    return RedditClient(creds, transport=httpx.MockTransport(api), clock=clock, sleep=clock.sleep), clock


SEARCH = "/r/eu4/search"


def ok_search(*children: dict[str, Any], headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(200, json=listing(*children), headers=headers or {})


# --------------------------------------------------------------------------- token, User-Agent

def test_user_agent_format_uses_stored_username():
    ua = user_agent("Gracz")
    assert re.fullmatch(rf"{platform_name()}:eu4-supporter:v\d+\.\d+\.\d+ \(by /u/Gracz\)", ua)
    assert platform_name() == "windows" or not platform_name().startswith("win")


async def test_token_is_fetched_once_cached_and_renewed_after_expiry():
    api = Api({SEARCH: ok_search(post("a1"))})
    client, clock = make_client(api)
    await client.search("Poland rivals")
    await client.search("Poland ideas")
    assert api.token_calls == 1
    token_request = api.requests[0]
    assert token_request.method == "POST" and token_request.url.params == httpx.QueryParams()
    form = parse_qs(token_request.content.decode())
    assert form == {"grant_type": ["client_credentials"], "scope": ["read"]}
    basic = base64.b64decode(token_request.headers["authorization"].split()[1]).decode()
    assert basic == f"{CREDS.client_id}:{SECRET}"
    assert token_request.headers["user-agent"] == user_agent("Gracz")
    for request in api.api():
        assert request.headers["authorization"] == "bearer tok1"
        assert request.headers["user-agent"] == user_agent("Gracz")
    clock.now += 3600 - 59  # w marginesie minuty przed wygaśnięciem
    await client.search("Poland trade")
    assert api.token_calls == 2 and api.api()[-1].headers["authorization"] == "bearer tok2"


async def test_401_refreshes_token_once_then_reports_bad_credentials():
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        return httpx.Response(401) if calls["n"] == 1 else ok_search(post("a1"))

    api = Api({SEARCH: flaky})
    client, _ = make_client(api)
    assert [p.id for p in await client.search("x")] == ["a1"]
    assert api.token_calls == 2

    api = Api({SEARCH: httpx.Response(401)})
    client, _ = make_client(api)
    with pytest.raises(RedditError) as err:
        await client.search("x")
    assert err.value.code == "bad_credentials" and api.token_calls == 2 and len(api.api()) == 2
    assert "python -m eu4_supporter.reddit setup" in err.value.message_pl


async def test_rejected_app_credentials_on_token():
    api = Api()
    api.token_status = 401
    client, _ = make_client(api)
    with pytest.raises(RedditError) as err:
        await client.search("x")
    assert err.value.code == "bad_credentials" and api.api() == []
    assert SECRET not in str(err.value) and SECRET not in repr(CREDS)


@pytest.mark.parametrize(("response", "code", "words"), [
    (httpx.Response(403), "forbidden", "403"),
    (httpx.Response(500), "server", "chwil"),
    (httpx.Response(200, text="<html>"), "bad_response", "nieczytelną"),
    (httpx.Response(200, json={"oops": 1}), "bad_response", "nieczytelną"),
])
async def test_error_mapping_to_short_polish_messages(response, code, words):
    client, _ = make_client(Api({SEARCH: response}))
    with pytest.raises(RedditError) as err:
        await client.search("x")
    assert err.value.code == code and words in err.value.message_pl
    assert "\n" not in err.value.message_pl and len(err.value.message_pl) < 120


@pytest.mark.parametrize("exc", [httpx.ConnectError, httpx.ReadTimeout])
async def test_network_errors(exc):
    def broken(request):
        raise exc("boom", request=request)

    client, _ = make_client(Api({SEARCH: broken}))
    with pytest.raises(RedditError) as err:
        await client.search("x")
    assert err.value.code == "network" and err.value.message_pl.startswith("Brak połączenia z Redditem")


async def test_missing_credentials():
    client, _ = make_client(Api(), creds=None)
    with pytest.raises(RedditError) as err:
        await client.search("x")
    assert err.value.code == "no_credentials" and "setup" in err.value.message_pl


async def test_rate_limit_waits_briefly_when_reset_is_near():
    api = Api({SEARCH: ok_search(post("a1"), headers={"X-Ratelimit-Remaining": "0.0", "X-Ratelimit-Used": "100",
                                                       "X-Ratelimit-Reset": "3"})})
    client, clock = make_client(api)
    await client.search("x")
    await client.search("y")
    assert clock.slept == [3.0] and len(api.api()) == 2


async def test_rate_limit_fails_fast_instead_of_blocking_the_player():
    api = Api({SEARCH: ok_search(post("a1"), headers={"X-Ratelimit-Remaining": "0", "X-Ratelimit-Reset": "120"})})
    client, clock = make_client(api)
    await client.search("x")
    with pytest.raises(RedditError) as err:
        await client.search("y")
    assert err.value.code == "rate_limited" and "120 s" in err.value.message_pl
    assert clock.slept == [] and len(api.api()) == 1


async def test_429_short_wait_retries_long_wait_fails():
    calls = {"n": 0}

    def limited(request):
        calls["n"] += 1
        return httpx.Response(429, headers={"Retry-After": "2"}) if calls["n"] == 1 else ok_search(post("a1"))

    client, clock = make_client(Api({SEARCH: limited}))
    assert [p.id for p in await client.search("x")] == ["a1"]
    assert clock.slept == [2.0]

    api = Api({SEARCH: httpx.Response(429, headers={"X-Ratelimit-Reset": "300"})})
    client, clock = make_client(api)
    with pytest.raises(RedditError) as err:
        await client.search("x")
    assert err.value.code == "rate_limited" and clock.slept == [] and len(api.api()) == 1


# --------------------------------------------------------------------------- wyszukiwanie i wątek

async def test_search_params_and_parsing_skip_deleted_removed_and_nsfw():
    api = Api({SEARCH: ok_search(
        post("a1", score=500, selftext="Ask u/SomeUser about it. " + "x" * 500),
        post("del", selftext="[deleted]", author="[deleted]"),
        post("rem", removed_by_category="moderator"),
        post("nsfw", over_18=True),
        post("old", created=OLD),
    )})
    client, _ = make_client(api)
    posts = await client.search("Poland  rivals", sort="top", time="year", limit=5)
    params = api.api()[0].url.params
    assert api.api()[0].url.path == "/r/eu4/search"
    assert params["q"] == "Poland rivals" and params["restrict_sr"] == "1" and params["sort"] == "top"
    assert params["t"] == "year" and params["limit"] == "5" and params["raw_json"] == "1" and params["type"] == "link"
    assert [p.id for p in posts] == ["a1", "old"]
    first = posts[0]
    assert first.permalink == "https://www.reddit.com/r/eu4/comments/a1/some_title/"
    assert "SomeUser" not in first.selftext and "u/…" in first.selftext and len(first.selftext) <= 300
    assert first.flair == "Tip" and first.score == 500


async def test_search_after_date_filters_old_posts_and_asks_for_more():
    api = Api({SEARCH: ok_search(post("new"), post("mid", created=MID), post("old", created=OLD))})
    client, _ = make_client(api)
    posts = await client.search("x", limit=8, after_date=date(2023, 4, 18))
    assert [p.id for p in posts] == ["new", "mid"]
    assert int(api.api()[0].url.params["limit"]) >= 24


async def test_thread_keeps_top_comments_and_skips_deleted_sticky_and_automoderator():
    long_body = "Take Muscovy as rival. " * 60
    api = Api({"/comments/abc123": thread_payload(
        post("abc123"),
        comment("c1", "Low score advice", score=2),
        comment("c2", long_body, score=90),
        comment("c3", "[deleted]", score=500, author="[deleted]"),
        comment("c4", "[removed]", score=400),
        comment("c5", "Rules reminder", score=300, author="AutoModerator"),
        comment("c6", "Pinned note", score=200, stickied=True),
        comment("c7", "Mention u/OtherPlayer for details", score=50),
        {"kind": "more", "data": {"count": 12, "children": ["x1", "x2"]}},
    )})
    client, _ = make_client(api)
    thread = await client.thread("https://www.reddit.com/r/eu4/comments/abc123/poland/", top_comments=3)
    request = api.api()[0]
    assert request.url.path == "/comments/abc123"
    assert request.url.params["depth"] == "1" and request.url.params["sort"] == "top"
    assert [c.id for c in thread.comments] == ["c2", "c7", "c1"]
    assert len(thread.comments[0].body) <= 700 and thread.comments[0].body.endswith("…")
    assert "OtherPlayer" not in thread.comments[1].body
    from eu4_supporter.reddit.models import render_thread
    text = render_thread(thread)
    for name in ("SomeUser", "PosterName", "AutoModerator", "OtherPlayer"):
        assert name not in text
    assert "https://www.reddit.com/r/eu4/comments/abc123/some_title/" in text


async def test_thread_removed_post_and_bad_id():
    api = Api({"/comments/gone1": thread_payload(post("gone1", selftext="[removed]"), comment("c1", "x"))})
    client, _ = make_client(api)
    with pytest.raises(RedditError) as err:
        await client.thread("gone1")
    assert err.value.code == "removed"
    with pytest.raises(RedditError) as err:
        await client.thread("not an id!")
    assert err.value.code == "bad_input"
    with pytest.raises(RedditError) as err:
        await client.thread("zzz999")
    assert err.value.code == "not_found"


def test_post_id_parsing():
    assert parse_post_id("1abc2d") == "1abc2d"
    assert parse_post_id("t3_1ABC2D") == "1abc2d"
    assert parse_post_id("/r/eu4/comments/1abc2d/title/") == "1abc2d"
    assert parse_post_id("https://old.reddit.com/r/eu4/comments/1abc2d/title/?sort=top") == "1abc2d"
    assert parse_post_id("https://example.com/x y") is None


def test_patch_dates_and_old_patch_marking():
    assert patch_of(to_timestamp(date(2023, 4, 17))) is None
    assert patch_of(to_timestamp(date(2023, 4, 18))) == "1.35"
    assert patch_of(to_timestamp(date(2023, 11, 6))) == "1.36"
    assert patch_of(to_timestamp(datetime(2024, 5, 8, 0, 0, tzinfo=UTC))) == "1.37"
    assert patch_label(OLD) == OLD_PATCH_LABEL and "stary patch" in OLD_PATCH_LABEL
    from eu4_supporter.reddit.models import parse_post
    text = render_posts([parse_post(post("n1")["data"]), parse_post(post("o1", created=OLD)["data"])])
    first, second = text.split("\n\n")
    assert "patch 1.37" in first and "stary patch" in second and "id: o1" in second
    assert "Brak wyników" in render_posts([])


def test_normalize_url_for_dedupe():
    assert normalize_url("https://www.reddit.com/r/eu4/comments/a1/t/") == normalize_url("http://old.reddit.com/r/eu4/comments/a1/t?x=1")


# --------------------------------------------------------------------------- narzędzia w pętli agenta

def make_agent(turns, reddit: RedditTools | None, kb: KnowledgeBase | None = None):
    events: list = []
    bridge = FakeBridge()
    model = FakeModel(turns)
    tools_seen: list = []
    stream_turn = model.stream_turn

    async def recording(**kwargs):
        tools_seen.append([t["name"] for t in kwargs["tools"]])
        return await stream_turn(**kwargs)

    model.stream_turn = recording
    agent = Agent(bridge, model, events.append, clock=lambda: NOW, knowledge=kb, reddit=reddit)
    return agent, bridge, model, events, tools_seen


async def test_agent_runs_reddit_tools_locally_without_pausing(tmp_path):
    api = Api({SEARCH: ok_search(post("a1", title="Poland rivals in 1.37")),
               "/comments/a1": thread_payload(post("a1"), comment("c1", "Rival Muscovy and Teutons.", score=40))})
    client, _ = make_client(api)
    kb = KnowledgeBase(tmp_path / "wiedza", seed_dir=None)
    search = ToolUse("r1", "reddit_search", {"query": "Poland rivals", "limit": 3})
    read = ToolUse("r2", "reddit_thread", {"post_id": "https://www.reddit.com/r/eu4/comments/a1/x/"})
    agent, bridge, model, events, tools_seen = make_agent(
        [tool_turn(search), tool_turn(read), text_turn("Według graczy na Reddicie: Moskwa.")], RedditTools(client), kb)
    await agent.ask(1, "Kogo na rywali?")
    assert isinstance(events[-1], TurnFinished)
    assert bridge.calls == [] and bridge.pause_calls == 0 and not [e for e in events if isinstance(e, ActionDone)]
    assert tools_seen[0][-5:] == ["knowledge_search", "knowledge_save", "knowledge_list_tags",
                                  "reddit_search", "reddit_thread"]
    found = model.seen[1][-1]["content"][0]
    assert "is_error" not in found and "https://www.reddit.com/r/eu4/comments/a1/" in found["content"][0]["text"]
    assert "Rival Muscovy" in model.seen[2][-1]["content"][0]["content"][0]["text"]
    notes = [e.text_pl for e in events if isinstance(e, Progress)]
    assert "Szukam na Reddicie…" in notes and "Czytam wątek z Reddita…" in notes


async def test_agent_without_reddit_hides_tools_and_hints_setup():
    call = ToolUse("r1", "reddit_search", {"query": "Poland rivals"})
    agent, _b, model, events, tools_seen = make_agent([tool_turn(call), text_turn("Z wiki.")], None)
    await agent.ask(1, "Kogo na rywali?")
    assert not set(tools_seen[0]) & REDDIT_NAMES
    result = model.seen[1][-1]["content"][0]
    text = result["content"][0]["text"]
    assert result["is_error"] is True and "python -m eu4_supporter.reddit setup" in text and "wiki" in text
    assert isinstance(events[-1], TurnFinished)


async def test_reddit_tool_errors_are_short_and_keep_the_turn_going():
    api = Api({SEARCH: httpx.Response(403)})
    client, _ = make_client(api)
    outcome = await RedditTools(client).call("reddit_search", {"query": "Poland"})
    assert outcome.is_error and "403" in outcome.content[0]["text"] and "wiki" in outcome.content[0]["text"]
    outcome = await RedditTools(make_client(Api(), creds=None)[0]).call("reddit_thread", {"post_id": "a1"})
    assert outcome.is_error and "setup" in outcome.content[0]["text"]


async def test_agent_validates_reddit_input(tmp_path):
    client, _ = make_client(Api())
    bad = ToolUse("r1", "reddit_search", {"query": "Poland", "sort": "hot", "limit": 50})
    agent, _b, model, _e, _t = make_agent([tool_turn(bad), text_turn("ok")], RedditTools(client))
    await agent.ask(1, "x")
    assert model.seen[1][-1]["content"][0]["is_error"] is True


def test_tools_only_from_saved_credentials(fake_keyring):
    assert RedditTools.from_saved() is None
    fake_keyring.set_password(SERVICE, "reddit_client_id", CREDS.client_id)
    fake_keyring.set_password(SERVICE, "reddit_client_secret", SECRET)
    assert RedditTools.from_saved() is None  # bez nazwy konta nie ma poprawnego User-Agenta
    fake_keyring.set_password(SERVICE, "reddit_username", "u/Gracz")
    tools = RedditTools.from_saved()
    assert tools is not None and tools.client.credentials == CREDS


def test_env_fallback(monkeypatch):
    monkeypatch.setenv(reddit_credentials.ENV_CLIENT_ID, CREDS.client_id)
    monkeypatch.setenv(reddit_credentials.ENV_SECRET, SECRET)
    monkeypatch.setenv(reddit_credentials.ENV_USERNAME, "Gracz")
    assert reddit_credentials.load_credentials() == CREDS


def test_runtime_passes_reddit_tools_to_agent(tmp_path, monkeypatch):
    from tests.supporter.test_runtime import Bridge, Model, wait_for
    from eu4_supporter import credentials, runtime as runtime_mod
    from eu4_supporter.config import Settings
    from eu4_supporter.contracts import StatusChanged

    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(credentials, "load_api_key", lambda: "sk-ant-test")
    events: list = []
    tools = RedditTools(make_client(Api())[0])
    rt = runtime_mod.SupporterRuntime(events.append, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings(), reddit_factory=lambda: tools)
    rt.start()
    try:
        wait_for(events, StatusChanged)
        assert rt.agent.reddit is tools
    finally:
        rt.shutdown()
    rt = runtime_mod.SupporterRuntime(events.append, bridge_factory=Bridge, model_factory=lambda key: Model(),
                                      settings=Settings())
    rt.start()
    try:
        wait_for(events, StatusChanged)
        assert rt.reddit is None and rt.agent.reddit is None  # brak danych w (atrapie) keyringa
    finally:
        rt.shutdown()


def test_prompt_order_and_web_domains_without_reddit():
    assert "reddit.com" not in COMMUNITY_DOMAINS
    for tool in COMMUNITY_TOOLS:
        assert not any("reddit" in d for d in tool["allowed_domains"])
        assert "eu4.paradoxwikis.com" in tool["allowed_domains"] and "forum.paradoxplaza.com" in tool["allowed_domains"]
    policy = SYSTEM_PROMPT[SYSTEM_PROMPT.index("Wiedza zamiast zgadywania"):]
    assert policy.index("knowledge_search") < policy.index("reddit_search") < policy.index("reddit_thread") \
        < policy.index("web_search") < policy.index("knowledge_save")
    assert "1.35" in policy and "stary patch" in policy and "permalink" in policy


# --------------------------------------------------------------------------- zbieracz

class FakeDecider:
    def __init__(self, answers: dict[str, dict[str, Any]]) -> None:
        self.answers = answers
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0

    async def decide_json(self, *, system, content, schema):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        await asyncio.sleep(0.01)
        self.active -= 1
        text = content[0]["text"]
        self.calls.append(text)
        assert schema["additionalProperties"] is False and set(schema["required"]) == set(schema["properties"])
        for key, answer in self.answers.items():
            if key in text:
                return answer
        return {"useful": False, "title": "", "advice": "", "tags": [], "comments_agree": True}


def answer(title: str, advice: str, *, agree: bool = True, tags: list[str] | None = None) -> dict[str, Any]:
    return {"useful": True, "title": title, "advice": advice, "tags": tags or ["rywale"], "comments_agree": agree}


COPIED = "Always rival Muscovy because their claims on Novgorod block your expansion to the east."


def harvest_api() -> Api:
    searches = {
        "Poland rivals": [post("a1", "Poland rivals 1.37", score=500, comments=80),
                          post("known1", "Known thread", score=900, comments=90),
                          post("old1", "Ancient rivals", score=999, comments=99, created=OLD),
                          post("few1", "Tiny thread", score=50, comments=2),
                          post("a2", "Rivals disagreement", score=200, comments=40)],
        "Poland idea groups": [post("b1", "Poland idea groups", score=300, comments=30),
                               post("a1", "Poland rivals 1.37", score=500, comments=80),
                               post("b2", "Copy thread", score=100, comments=10),
                               post("b3", "Useless thread", score=90, comments=9)],
        "Poland opening": [],
    }

    def search(request):
        return ok_search(*searches.get(request.url.params["q"], []))

    def comments(pid: str, title: str, *bodies: str):
        return thread_payload(post(pid, title, selftext="Thoughts, u/SomeUser?"),
                              *(comment(f"{pid}c{i}", body, score=50 - i) for i, body in enumerate(bodies)))

    return Api({
        SEARCH: search,
        "/comments/a1": comments("a1", "Poland rivals 1.37", "Muscovy and the Teutons are good rivals.", "Agree, ask u/SomeUser."),
        "/comments/a2": comments("a2", "Rivals disagreement", "Rival Austria.", "No, Austria is an ally."),
        "/comments/b1": comments("b1", "Poland idea groups", "Take Influence then Administrative.", "Diplomatic works too."),
        "/comments/b2": comments("b2", "Copy thread", COPIED),
        "/comments/b3": comments("b3", "Useless thread", "lol"),
    })


@pytest.fixture
def kb(tmp_path: Path) -> KnowledgeBase:
    base = KnowledgeBase(tmp_path / "wiedza", seed_dir=None, today=lambda: date(2026, 12, 10))
    base.save(title="Stara notatka", kind="strategia", body="Coś już wiem.", tags=["POL"],
              sources=[{"url": "https://reddit.com/r/eu4/comments/known1/some_title"}], confidence="prawdopodobne")
    return base


async def test_harvest_saves_short_sourced_notes_and_skips_known(kb, tmp_path):
    api = harvest_api()
    client, _ = make_client(api)
    model = FakeDecider({
        "Poland rivals 1.37": answer("Rywale dla Polski", "Weź Moskwę i Zakon Krzyżacki na rywali, bo blokują ekspansję.",
                                     tags=["rywale", "x" * 40] + [f"t{i}" for i in range(20)]),
        "Rivals disagreement": answer("Austria jako rywal Polski", "Gracze się spierają: rywal albo sojusznik.",
                                      agree=False),
        "Poland idea groups": answer("Idee dla Polski", "Najpierw idee wpływu, potem administracyjne. " * 60,
                                     tags=["idee"]),
        "Copy thread": answer("Skopiowana rada", COPIED),
    })
    report = await harvest("pol", "rywale, idee,otwarcie", reddit=client, model=model, kb=kb, max_threads=10)

    assert report.queries == ["Poland rivals", "Poland idea groups", "Poland opening"]
    picked = [c.post.id for c in report.picked]
    assert "known1" not in picked and "old1" not in picked and "few1" not in picked
    assert picked.count("a1") == 1 and set(picked) == {"a1", "a2", "b1", "b2", "b3"}
    assert report.skipped_known == 1 and report.threads_read == 5
    assert report.saved == 3 and report.merged == 0 and report.rejected == 1 and report.not_useful == 1
    assert model.max_active <= 2 and report.tokens_in > 0 and report.tokens_out > 0
    assert all("SomeUser" not in call and "PosterName" not in call for call in model.calls)

    rivals = kb.find_by_title("Rywale dla Polski")
    assert rivals.kind == "strategia" and rivals.confidence == "prawdopodobne" and rivals.patch == "1.37"
    assert [s.url for s in rivals.sources] == ["https://www.reddit.com/r/eu4/comments/a1/some_title/"]
    assert {"POL", "rywale", "reddit"} <= set(rivals.tags) and len(rivals.tags) <= MAX_TAGS
    assert all(len(t) <= 30 for t in rivals.tags)
    assert kb.find_by_title("Austria jako rywal Polski").confidence == "do sprawdzenia"
    ideas = kb.find_by_title("Idee dla Polski")
    assert len(ideas.body) <= MAX_BODY and "patch 1.37" in ideas.body
    assert kb.find_by_title("Skopiowana rada") is None
    for path in (tmp_path / "wiedza").glob("*.md"):
        text = path.read_text(encoding="utf-8")
        assert "SomeUser" not in text and "PosterName" not in text and COPIED not in text
    summary = report.summary_pl()
    assert "przeczytałem 5 wątków" in summary and "nowe notatki: 3" in summary and "tokenów" in summary

    # drugi przebieg: wszystko już znane, nic nowego do czytania
    again = await harvest("POL", "rywale", reddit=client, model=model, kb=kb, max_threads=10)
    assert again.picked == [] and again.threads_read == 0 and again.skipped_known >= 2


async def test_harvest_merges_into_existing_title(kb):
    kb.save(title="Rywale dla Polski", kind="strategia", body="Krótka stara rada.", tags=["POL"],
            sources=[{"url": "https://www.reddit.com/r/eu4/comments/zz9/t/"}], confidence="pewne")
    client, _ = make_client(harvest_api())
    model = FakeDecider({"Poland rivals 1.37": answer("Rywale dla Polski", "Weź Moskwę na rywala.")})
    report = await harvest("POL", "rywale", reddit=client, model=model, kb=kb, max_threads=1)
    note = kb.find_by_title("Rywale dla Polski")
    assert report.merged == 1 and "Krótka stara rada." in note.body and "Moskwę" in note.body
    assert note.confidence == "prawdopodobne" and len(note.sources) == 2


async def test_harvest_never_merges_into_non_reddit_note_so_clean_cannot_delete_it(kb, monkeypatch, capsys, tmp_path):
    # Notatka z wiki o tym samym tytule: rada z Reddita idzie obok, a `clean` zostawia wiki nietkniętą.
    kb.save(title="Rywale dla Polski", kind="strategia", body="Rada z wiki.", tags=["POL"],
            sources=[{"url": "https://eu4.paradoxwikis.com/Poland"}], confidence="pewne")
    client, _ = make_client(harvest_api())
    model = FakeDecider({"Poland rivals 1.37": answer("Rywale dla Polski", "Weź Moskwę na rywala.")})
    report = await harvest("POL", "rywale", reddit=client, model=model, kb=kb, max_threads=1)
    wiki = kb.find_by_title("Rywale dla Polski")
    assert report.saved == 1 and report.merged == 0
    assert wiki.body == "Rada z wiki." and wiki.confidence == "pewne" and len(wiki.sources) == 1
    reddit_note = kb.find_by_title("Rywale dla Polski (r/eu4 a1)")
    assert reddit_note is not None and "Moskwę" in reddit_note.body
    monkeypatch.setattr(cli.KnowledgeBase, "open_default", classmethod(lambda cls: kb))
    feed_input(monkeypatch, "TAK")
    assert cli.main(["clean"]) == 0
    kb.reload()
    assert kb.find_by_title("Rywale dla Polski").body == "Rada z wiki."
    assert kb.find_by_title("Rywale dla Polski (r/eu4 a1)") is None


async def test_harvest_dry_run_reads_nothing_and_saves_nothing(kb):
    api = harvest_api()
    client, _ = make_client(api)
    model = FakeDecider({})
    before = len(kb.notes())
    report = await harvest("POL", ["rywale"], reddit=client, model=model, kb=kb, max_threads=2, dry_run=True)
    assert [c.post.id for c in report.picked] == ["a1", "a2"]
    assert model.calls == [] and len(kb.notes()) == before
    assert all(r.url.path == SEARCH for r in api.api())
    assert "nic nie zapisałem" in report.summary_pl() and "tokenów" in report.summary_pl()


async def test_harvest_stops_on_rate_limit_without_waiting(kb):
    api = harvest_api()
    api.routes["/comments/a1"] = httpx.Response(429, headers={"Retry-After": "120"})
    client, clock = make_client(api)
    report = await harvest("POL", "rywale", reddit=client, model=FakeDecider({}), kb=kb, max_threads=2,
                           concurrency=1)
    assert report.stopped.startswith("Reddit chwilowo ogranicza") and report.threads_read == 0
    assert clock.slept == [] and "Przerwałem" in report.summary_pl()


def test_country_names_and_queries():
    assert country_name("pol") == "Poland"
    assert country_name("XYZ", lambda tag: "Xyzland") == "Xyzland"
    assert country_name("XYZ", lambda tag: None) == "XYZ"
    assert topic_query("Poland", "Idee") == "Poland idea groups"
    assert topic_query("Poland", "colonial range") == "Poland colonial range"
    assert copies_source("Zawsze " + COPIED.upper() + " koniec", [COPIED])
    assert not copies_source("Weź Moskwę na rywala.", [COPIED])


def test_copies_source_catches_every_verbatim_copy_of_60_chars():
    # 62 znaki skopiowane z miejsca, które nie wypada na wielokrotności starego kroku 15
    copied = "rival muscovy early because novgorod claims block the east now"
    assert len(copied) == 62
    assert copies_source("Rada: " + copied + ".", ["abcdefg " + copied + " and more text after it"])
    assert not copies_source("Rada: " + copied[:59] + ".", ["abcdefg " + copied])


def test_scrub_removes_user_profile_links_too():
    from eu4_supporter.reddit.models import scrub
    text = scrub("See https://www.reddit.com/user/SomeUser/ and /user/Other_1 or u/Third")
    assert "SomeUser" not in text and "Other_1" not in text and "Third" not in text


def test_clean_matches_only_reddit_hosts():
    from eu4_supporter.reddit.models import is_reddit_url
    assert is_reddit_url("https://www.reddit.com/r/eu4/comments/a1/t/")
    assert is_reddit_url("https://old.reddit.com/r/eu4/") and is_reddit_url("https://reddit.com/x")
    assert is_reddit_url("https://redd.it/a1")
    assert not is_reddit_url("https://notreddit.com/r/eu4") and not is_reddit_url("https://eu4.paradoxwikis.com/")


def test_invalid_stored_username_or_id_disables_reddit_instead_of_crashing(monkeypatch, caplog):
    monkeypatch.setenv(reddit_credentials.ENV_CLIENT_ID, CREDS.client_id)
    monkeypatch.setenv(reddit_credentials.ENV_SECRET, SECRET)
    monkeypatch.setenv(reddit_credentials.ENV_USERNAME, "Zbyszek Łódź")
    with caplog.at_level("WARNING"):
        assert reddit_credentials.load_credentials() is None
    assert "Zbyszek" not in caplog.text and SECRET not in caplog.text
    monkeypatch.setenv(reddit_credentials.ENV_USERNAME, "Gracz")
    monkeypatch.setenv(reddit_credentials.ENV_CLIENT_ID, "id z\nnową linią")
    assert reddit_credentials.load_credentials() is None


@pytest.mark.parametrize("bad", ["inf", "nan", "1e999"])
async def test_non_finite_rate_limit_headers_give_reddit_error_not_crash(bad):
    api = Api({SEARCH: httpx.Response(429, headers={"Retry-After": bad, "X-Ratelimit-Reset": bad,
                                                    "X-Ratelimit-Remaining": bad})})
    client, clock = make_client(api)
    with pytest.raises(RedditError) as err:
        await client.search("x")
    assert err.value.code == "rate_limited" and all(s <= 5 for s in clock.slept)
    await client.aclose()


# --------------------------------------------------------------------------- polecenia gracza

def feed_input(monkeypatch, *answers: str) -> None:
    it = iter(answers)
    monkeypatch.setattr("builtins.input", lambda prompt="": next(it))


def test_setup_saves_to_keyring_and_never_prints_secret(monkeypatch, capsys, fake_keyring):
    feed_input(monkeypatch, CREDS.client_id, "/u/Gracz")
    prompts: list[str] = []
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": prompts.append(prompt) or SECRET)
    assert cli.main(["setup"]) == 0
    out = capsys.readouterr()
    assert SECRET not in out.out + out.err and "check" in out.out
    assert fake_keyring.store == {(SERVICE, "reddit_client_id"): CREDS.client_id,
                                  (SERVICE, "reddit_client_secret"): SECRET,
                                  (SERVICE, "reddit_username"): "Gracz"}
    assert prompts and "nie widać" in prompts[0]


def test_setup_rejects_bad_input_without_saving(monkeypatch, capsys, fake_keyring):
    feed_input(monkeypatch, "to nie jest id")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": pytest.fail("nie pytamy o sekret"))
    assert cli.main(["setup"]) == 1 and fake_keyring.store == {}
    feed_input(monkeypatch, CREDS.client_id, "x")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": SECRET)
    assert cli.main(["setup"]) == 1 and fake_keyring.store == {}
    assert SECRET not in capsys.readouterr().out


def test_check_without_and_with_credentials(monkeypatch, capsys, fake_keyring):
    assert cli.main(["check"]) == 1
    assert capsys.readouterr().out.strip().startswith("Błąd: Reddit nie jest skonfigurowany")
    reddit_credentials.save_credentials(CREDS.client_id, SECRET, "Gracz")
    api = Api({SEARCH: ok_search(post("a1"))})
    monkeypatch.setattr(cli, "RedditClient", lambda creds: RedditClient(creds, transport=httpx.MockTransport(api)))
    assert cli.main(["check"]) == 0
    out = capsys.readouterr().out
    assert out.strip() == cli.CHECK_OK and SECRET not in out
    api.routes[SEARCH] = httpx.Response(403)
    assert cli.main(["check"]) == 1
    assert capsys.readouterr().out.strip().startswith("Błąd: Reddit odmówił dostępu (403)")


def test_forget_and_clean(monkeypatch, capsys, fake_keyring, tmp_path):
    reddit_credentials.save_credentials(CREDS.client_id, SECRET, "Gracz")
    assert cli.main(["forget"]) == 0 and fake_keyring.store == {}
    monkeypatch.setenv("SUPPORTER_DATA_DIR", str(tmp_path))
    base = KnowledgeBase.open_default()
    base.save(title="Z Reddita", kind="strategia", body="Rada.", tags=["POL"],
              sources=[{"url": "https://www.reddit.com/r/eu4/comments/a1/t/"}], confidence="prawdopodobne")
    base.save(title="Z wiki", kind="strategia", body="Rada.", tags=["POL"],
              sources=[{"url": "https://eu4.paradoxwikis.com/Poland"}], confidence="prawdopodobne")
    feed_input(monkeypatch, "nie")
    assert cli.main(["clean"]) == 0 and len(list(base.user_dir.glob("*.md"))) == 2
    feed_input(monkeypatch, "TAK")
    assert cli.main(["clean"]) == 0
    assert [p.stem for p in base.user_dir.glob("*.md")] == ["z-wiki"]
    assert "Usunąłem 1 notatek" in capsys.readouterr().out


def test_harvest_cli_needs_credentials(capsys):
    assert cli.main(["harvest", "--country", "POL", "--topics", "rywale"]) == 1
    assert "setup" in capsys.readouterr().out


def test_no_username_or_secret_in_reddit_logs(caplog):
    with caplog.at_level("DEBUG"):
        asyncio.run(_one_search())
    assert SECRET not in caplog.text


async def _one_search() -> None:
    client, _ = make_client(Api({SEARCH: ok_search(post("a1"))}))
    await client.search("x")
    await client.aclose()


def test_tool_output_is_json_free_text():
    # tekst dla modelu: krótkie bloki, nie surowy JSON z API
    from eu4_supporter.reddit.models import parse_post
    text = render_posts([parse_post(post("a1")["data"])])
    with pytest.raises(ValueError):
        json.loads(text)
