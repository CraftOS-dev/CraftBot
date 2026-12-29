"""The hosted-tools client that some integrations share
(``craftos_integrations/providers/_mcp.py``)."""

from __future__ import annotations

import json

import httpx
import pytest

from craftos_integrations.providers._mcp import McpTools, parse_rpc
from craftos_integrations.providers._rest import ApiError, RestClient, RestCredential

from ._fake_api import FakeApi, error

URL = "https://mcp.acme.test/mcp"


class AcmeClient(RestClient):
    PLATFORM_ID = "acme"
    SERVICE = "Acme"


class FakeServer:
    """A hosted server: ``tools[name]`` answers with a tool result."""

    def __init__(self, api) -> None:
        self.tools = {}
        self.listed = [{"name": "a"}, {"name": "b"}]
        self.session = "s1"
        self.stream = False
        self.asked = []
        api.on("POST", URL, self)

    def __call__(self, request: httpx.Request):
        body = json.loads(request.content)
        method = body["method"]
        self.asked.append(method)
        if method == "notifications/initialized":
            return httpx.Response(202)
        headers = {}
        if method == "initialize":
            headers["mcp-session-id"] = self.session
            result = {"protocolVersion": "2025-03-26"}
        elif request.headers.get("mcp-session-id") != self.session:
            return error(404, {"message": "Session not found"})
        elif method == "tools/list":
            half = 1 if body["params"].get("cursor") else 0
            result = {"tools": self.listed[half : half + 1]}
            if not half:
                result["nextCursor"] = "2"
        else:
            answer = self.tools[body["params"]["name"]]
            result = answer(body["params"]["arguments"])
        message = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        if self.stream:
            note = {"jsonrpc": "2.0", "method": "notifications/progress"}
            text = "".join(
                f"event: message\ndata: {json.dumps(m)}\n\n" for m in (note, message)
            )
            headers["content-type"] = "text/event-stream"
            return httpx.Response(200, text=text, headers=headers)
        return httpx.Response(200, json=message, headers=headers)


def text(words, **more):
    return {"content": [{"type": "text", "text": words}], **more}


@pytest.fixture
def api(monkeypatch):
    return FakeApi(monkeypatch)


@pytest.fixture
def server(api):
    return FakeServer(api)


@pytest.fixture
def tools(server):
    client = AcmeClient()
    client.CREDENTIAL = RestCredential
    client.bind_credential({"access_token": "t1"}, lambda _c: None)
    return McpTools(client, URL)


def test_answers_as_data_or_text(server, tools):
    server.tools = {
        "json": lambda a: text(json.dumps({"got": a})),
        "data": lambda a: text("ignored", structuredContent={"n": 1}),
        "text": lambda a: text("Done."),
    }
    assert tools.call("json", {"x": 1}) == {"got": {"x": 1}}
    assert tools.call("data", {}) == {"n": 1}
    assert tools.call("text", {}) == "Done."
    # One session for all of them.
    assert server.asked[:2] == ["initialize", "notifications/initialized"]
    assert server.asked.count("initialize") == 1


def test_the_session_and_the_protocol_of_the_server_are_used(api, server, tools):
    server.tools = {"a": lambda a: text("ok")}
    tools.call("a", {})
    sent = api.calls[-1].headers
    assert (
        sent["mcp-session-id"] == "s1" and sent["mcp-protocol-version"] == "2025-03-26"
    )
    assert sent["authorization"] == "Bearer t1"


def test_an_event_stream(server, tools):
    server.stream = True
    server.tools = {"a": lambda a: text("ok")}
    assert tools.call("a", {}) == "ok"
    assert parse_rpc("text/event-stream", "data: {broken\n\n", 1) is None


def test_a_failed_tool_gives_its_words(server, tools):
    server.tools = {"a": lambda a: text("No such meeting", isError=True)}
    with pytest.raises(ApiError, match="^No such meeting$"):
        tools.call("a", {})


def test_an_ended_session_is_opened_again(server, tools):
    server.tools = {"a": lambda a: text("ok")}
    tools.call("a", {})
    server.session = "s2"
    assert tools.call("a", {}) == "ok"
    assert server.asked.count("initialize") == 2


def test_all_pages_of_the_tool_list_once(server, tools):
    assert sorted(tools.known()) == ["a", "b"]
    tools.known()
    assert server.asked.count("tools/list") == 2
    tools.known(fresh=True)
    assert server.asked.count("tools/list") == 4


def test_errors_of_the_protocol(api, tools):
    api.on(
        "POST",
        URL,
        lambda r: httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": json.loads(r.content).get("id"),
                "error": {"code": -32602, "message": "Unknown tool"},
            },
        ),
    )
    with pytest.raises(ApiError, match="Unknown tool"):
        tools.call("x", {})
    api.on("POST", URL, httpx.Response(200, text="<html>"))
    with pytest.raises(ApiError, match="Acme gave no answer"):
        tools.call("x", {})
