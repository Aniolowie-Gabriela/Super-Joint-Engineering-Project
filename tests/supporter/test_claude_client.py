"""Przetwarzanie odpowiedzi Claude bez sieci."""

from __future__ import annotations

from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

from eu4_supporter.agent.claude import ClaudeClient, first_line, player_message, request_tools, to_model_turn
from eu4_supporter.agent.loop import waiting_for_search


def test_turn_collects_tool_uses_text_and_cited_sources():
    message = NS(stop_reason="end_turn", content=[
        NS(type="thinking", thinking="Sprawdzam"),
        NS(type="tool_use", id="t1", name="tongs_player", input={}),
        NS(type="web_search_tool_result", content=[
            NS(url="https://reddit.com/r/eu4/a", title="Wątek A"),
            NS(url="https://reddit.com/r/eu4/b", title="Wątek B"),
        ]),
        NS(type="text", text="Rada ", citations=[NS(url="https://reddit.com/r/eu4/b", title="Wątek B")]),
        NS(type="text", text="druga.", citations=None),
    ])
    turn = to_model_turn(message)
    assert [u.name for u in turn.tool_uses] == ["tongs_player"]
    assert turn.text == "Rada druga."
    assert [s.url for s in turn.sources] == ["https://reddit.com/r/eu4/b"]


def test_uncited_search_results_are_limited():
    results = [NS(url=f"https://reddit.com/{i}", title=str(i)) for i in range(10)]
    turn = to_model_turn(NS(stop_reason="end_turn", content=[NS(type="web_search_tool_result", content=results)]))
    assert len(turn.sources) == 4


def test_search_error_object_is_ignored():
    turn = to_model_turn(NS(stop_reason="end_turn", content=[
        NS(type="web_search_tool_result", content=NS(error_code="max_uses_exceeded"))]))
    assert turn.sources == []


def test_progress_forwarding():
    progress, text = [], []
    client = ClaudeClient.__new__(ClaudeClient)
    client._forward(NS(type="content_block_delta", delta=NS(type="text_delta", text="ab")), progress.append, text.append)
    client._forward(NS(type="content_block_start", content_block=NS(type="server_tool_use", name="web_search")),
                    progress.append, text.append)
    client._forward(NS(type="content_block_start", content_block=NS(type="server_tool_use", name="tool_search_tool_regex")),
                    progress.append, text.append)   # wczytanie opisu narzędzia to nie szukanie na wiki
    client._forward(NS(type="content_block_stop", content_block=NS(type="thinking", thinking="Otwieram widok\nszczegóły")),
                    progress.append, text.append)
    assert text == ["ab"]
    assert progress == ["Szukam na wiki i forum…", "Otwieram widok"]


def test_first_line_truncates():
    assert first_line("x" * 300).endswith("…") and len(first_line("x" * 300)) == 140


def test_player_messages_are_plain():
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    conn = anthropic.APIConnectionError(request=request)
    assert player_message(conn) == "Brak połączenia z internetem. Spróbuj za chwilę."
    auth = anthropic.AuthenticationError("bad", response=httpx2.Response(401, request=request), body=None)
    assert "klucz" in player_message(auth).lower()


@pytest.mark.parametrize("make", [
    lambda r: anthropic.PaymentRequiredError("x", response=httpx2.Response(402, request=r), body=None),
    lambda r: anthropic.BadRequestError("Your credit balance is too low to access the Anthropic API.",
                                        response=httpx2.Response(400, request=r), body=None),
])
def test_no_credit_does_not_send_the_player_to_a_new_conversation(make):
    message = player_message(make(httpx2.Request("POST", "https://api.anthropic.com/v1/messages")))
    assert "środki" in message and "rozmow" not in message


def test_tools_on_demand_come_with_a_search_that_is_always_there():
    tools = request_tools([{"name": "a"}, {"name": "b", "defer_loading": True}])
    assert tools[0]["type"].startswith("tool_search_tool_") and "defer_loading" not in tools[0]
    assert [t["name"] for t in tools[1:3]] == ["a", "b"]
    for web in tools[3:]:
        assert web["defer_loading"] is True and web["allowed_callers"] == ["direct"] and "cache_control" not in web
    assert [t["name"] for t in tools[3:]] == ["web_search", "web_fetch"]


def test_a_found_tool_goes_back_to_the_model_with_its_search():
    found = [NS(type="server_tool_use", id="s1", name="tool_search_tool_regex", input={"pattern": "tongs_units"}),
             NS(type="tool_search_tool_result", tool_use_id="s1", content=NS(tool_references=[NS(tool_name="tongs_units")]))]
    call = NS(type="tool_use", id="t1", name="tongs_units", input={})
    whole = to_model_turn(NS(stop_reason="tool_use", content=[*found, call]))
    assert whole.content == [*found, call] and [u.name for u in whole.tool_uses] == ["tongs_units"] and not whole.sources
    # odmowa po wyszukaniu: para zostaje, wywołanie odrzuconego modelu i szukanie bez wyniku znikają
    fallback, text = NS(type="fallback"), NS(type="text", text="Ok", citations=None)
    unanswered = NS(type="server_tool_use", id="s2", name="tool_search_tool_regex", input={})
    rest = to_model_turn(NS(stop_reason="end_turn", content=[*found, call, unanswered, fallback, text]))
    assert rest.content == [*found, fallback, text]


def test_a_search_for_a_tool_cut_in_the_middle_is_seen():
    asked = {"role": "assistant", "content": [NS(type="server_tool_use", id="s1", name="tool_search_tool_regex", input={})]}
    answer = {"role": "assistant", "content": [NS(type="tool_search_tool_result", tool_use_id="s1", content=None)]}
    assert waiting_for_search([asked]) and not waiting_for_search([asked, answer])


async def test_tools_and_conversation_stay_cached_between_questions():
    seen = {}

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

        async def get_final_message(self):
            return NS(stop_reason="end_turn", model="m", content=[NS(type="text", text="ok", citations=None)])

    def stream(**kwargs):
        seen.update(kwargs)
        return Stream()

    client = ClaudeClient(client=NS(beta=NS(messages=NS(stream=stream))))
    await client.stream_turn(system="s", messages=[], tools=[], on_progress=print, on_text=print)
    # gracz pyta co kilkanaście minut: domyślne 5 minut wygasałoby przed każdym pytaniem
    assert seen["cache_control"]["ttl"] == seen["system"][0]["cache_control"]["ttl"] == "1h"
