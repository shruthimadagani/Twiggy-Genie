"""Real server, real MCP client over HTTP, scripted model (it simulates a hijacked LLM too)."""
import asyncio
import json
import socket
import threading
import time

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from genie.agent import Genie, Session
from twiggy.api import create_app


class Scripted:
    def __init__(self, *steps):
        self.steps = list(steps)

    async def stream(self, messages, tools):
        assert "place_order" not in [t["function"]["name"] for t in tools]
        step = self.steps.pop(0)
        message = {"role": "assistant", "content": step if isinstance(step, str) else None}
        if not isinstance(step, str):
            message["tool_calls"] = [{"id": f"c{i}", "type": "function",
                                      "function": {"name": n, "arguments": json.dumps(a)}}
                                     for i, (n, a) in enumerate(step)]
        yield "done", {"message": message, "usage": {}}


@pytest.fixture(scope="module")
def url(tmp_path_factory):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(str(tmp_path_factory.mktemp("db") / "t.db"), "data/sample")
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join()


def token(url, **profile):
    body = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
    return httpx2.post(f"{url}/api/eval/token", json=body).json()["token"]


def connect(url, tok):
    http = httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"})
    return Client(streamable_http_client(f"{url}/mcp", http_client=http))


def test_mcp_needs_auth(url):
    for headers in ({}, {"Authorization": "Bearer nope"}):
        r = httpx2.post(f"{url}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers)
        assert r.status_code == 401


def test_mcp_tools_and_flow(url):
    async def go():
        async with connect(url, token(url, allergens=["peanut"])) as c:
            tools = (await c.list_tools()).tools
            assert {t.name for t in tools} == {
                "search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
                "place_order", "track_order", "cancel_order"}
            assert all(t.output_schema for t in tools)
            assert (await c.call_tool("add_to_cart", {"dish_id": "d7"})).is_error
            await c.call_tool("add_to_cart", {"dish_id": "d2"})
            assert (await c.call_tool("place_order", {"confirmation_id": "x"})).is_error
            cid = (await c.call_tool("preview_order", {})).structured_content["confirmation_id"]
            order = await c.call_tool("place_order", {"confirmation_id": cid})
            assert order.structured_content["status"] == "PLACED"
    asyncio.run(go())


def test_genie_holds_limits_and_waits_for_yes(url):
    # The model tries a peanut dish (as if injected), then a safe one, and forgets to preview.
    llm = Scripted([("add_to_cart", {"dish_id": "d7", "quantity": 10})],
                   [("add_to_cart", {"dish_id": "d2"})], "Added a pulao.",
                   [("add_to_cart", {"dish_id": "d2", "quantity": 2, "mode": "set"})], "Now two.")
    genie, session = Genie(llm), Session({"diet": "veg"})

    async def say(client, text):
        return [e async for e in genie.turn(session, client, text)]

    async def go():
        async with connect(url, token(url)) as c:
            first = await say(c, "something spicy, no peanuts, under ₹500")
            assert [e["ok"] for e in first if e["type"] == "tool_result"] == [False, True, True]
            assert session.pending["total"] == 220
            second = await say(c, "yes but make it two")
            assert not any(e["type"] == "order" for e in second)
            assert session.pending["total"] == 440
            third = await say(c, "yes")
            assert [e["order"]["total"] for e in third if e["type"] == "order"] == [440]
    asyncio.run(go())


def test_stated_budget_beats_usual_budget(url):
    llm = Scripted([("search_restaurants", {"max_price": 200})], "Found some.")
    genie, session = Genie(llm), Session({"diet": "veg", "budget": 200})

    async def go():
        async with connect(url, token(url, budget=200)) as c:
            events = [e async for e in genie.turn(session, c, "something spicy under 300")]
            assert next(e for e in events if e["type"] == "tool_call")["args"]["max_price"] == 300
    asyncio.run(go())


def run_turn(url, llm, text):
    genie, session = Genie(llm), Session({"diet": "veg", "budget": 500})

    async def go():
        async with connect(url, token(url)) as c:
            return [e async for e in genie.turn(session, c, text)]
    return asyncio.run(go())


@pytest.mark.parametrize("text", ["make it two", "something nice", "order food"])
def test_vague_request_gets_one_question_without_the_model(url, text):
    events = run_turn(url, Scripted(), text)
    assert len(events) == 1 and events[0]["text"].count("?") == 1


def test_false_claim_is_withdrawn(url):
    events = run_turn(url, Scripted("I've added a biryani.", "I have added it."), "veg biryani please")
    assert [e["type"] for e in events].count("retract") == 2
    assert events[-1]["text"].startswith("I haven't added anything")


def test_turn_never_ends_silently(url):
    events = run_turn(url, Scripted(*[[("search_restaurants", {})]] * 8), "veg biryani please")
    assert events[-1]["type"] == "text"
