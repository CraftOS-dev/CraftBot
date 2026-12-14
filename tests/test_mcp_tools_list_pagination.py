"""MCP tool discovery pagination.

tools/list is paginated by the MCP spec, so every page has to be fetched.
"""

import asyncio

from agent_core.core.impl.mcp import server
from agent_core.core.impl.mcp.config import MCPServerConfig
from agent_core.core.impl.mcp.server import MCPServerConnection

# More tools/list calls than any test needs. A fake that reaches it fails the
# test, so discovery that never stops fails instead of hanging the suite.
CALL_LIMIT = 50

TIMEOUT = {"error": {"code": -1, "message": "Request timeout"}}


class FakeTransport:
    is_connected = True

    def __init__(self, pages):
        # pages: a dict from cursor to page, or a function of the cursor. A
        # page holding "error" is sent as a JSON-RPC error, anything else as
        # the result.
        self.pages = pages
        self.list_params = []

    async def send_request(self, method, params=None):
        if method != "tools/list":
            raise AssertionError(f"unexpected method {method}")
        self.list_params.append(params)
        if len(self.list_params) > CALL_LIMIT:
            raise AssertionError("tools/list discovery did not stop")
        cursor = (params or {}).get("cursor")
        page = self.pages(cursor) if callable(self.pages) else self.pages[cursor]
        return page if "error" in page else {"result": page}


def _connection(transport):
    conn = MCPServerConnection(
        MCPServerConfig(name="fake", transport="stdio", command="fake")
    )
    conn._transport = transport
    return conn


def _tool(name):
    return {"name": name, "inputSchema": {}}


def _names(conn):
    return [t.name for t in conn.tools]


def test_discover_tools_follows_next_cursor():
    transport = FakeTransport(
        pages={
            None: {"tools": [_tool("a")], "nextCursor": "p2"},
            "p2": {"tools": [_tool("b")], "nextCursor": "p3"},
            "p3": {"tools": [_tool("c")]},
        }
    )
    conn = _connection(transport)

    asyncio.run(conn._discover_tools())

    assert _names(conn) == ["a", "b", "c"]
    assert transport.list_params == [{}, {"cursor": "p2"}, {"cursor": "p3"}]


def test_discover_tools_stops_on_repeated_cursor():
    transport = FakeTransport(
        pages={
            None: {"tools": [_tool("a")], "nextCursor": "loop"},
            "loop": {"tools": [_tool("b")], "nextCursor": "loop"},
        }
    )
    conn = _connection(transport)

    asyncio.run(conn._discover_tools())

    assert _names(conn) == ["a", "b"]
    assert transport.list_params == [{}, {"cursor": "loop"}]


def test_discover_tools_stops_at_the_page_cap(monkeypatch):
    monkeypatch.setattr(server, "MAX_TOOLS_LIST_PAGES", 5)
    # A server that hands out a fresh cursor on every page, forever.
    transport = FakeTransport(
        pages=lambda cursor: {
            "tools": [_tool(f"t{cursor or 0}")],
            "nextCursor": str(int(cursor or 0) + 1),
        }
    )
    conn = _connection(transport)

    asyncio.run(conn._discover_tools())

    assert len(transport.list_params) == 5
    assert _names(conn) == ["t0", "t1", "t2", "t3", "t4"]


def test_discover_tools_stops_on_a_non_string_cursor():
    transport = FakeTransport(
        pages={None: {"tools": [_tool("a")], "nextCursor": {"page": 2}}}
    )
    conn = _connection(transport)

    asyncio.run(conn._discover_tools())

    assert _names(conn) == ["a"]
    assert transport.list_params == [{}]


def test_first_discovery_keeps_the_pages_before_a_failed_page():
    transport = FakeTransport(
        pages={
            None: {"tools": [_tool("a")], "nextCursor": "p2"},
            "p2": TIMEOUT,
        }
    )
    conn = _connection(transport)

    asyncio.run(conn._discover_tools())

    assert _names(conn) == ["a"]


def test_refresh_keeps_the_current_tools_when_a_page_fails():
    pages = {
        None: {"tools": [_tool("a")], "nextCursor": "p2"},
        "p2": {"tools": [_tool("b")]},
    }
    conn = _connection(FakeTransport(pages=pages))
    asyncio.run(conn._discover_tools())

    pages["p2"] = TIMEOUT
    asyncio.run(conn.list_tools())

    assert _names(conn) == ["a", "b"]


def test_discover_tools_keeps_one_tool_per_name():
    # The list changed between pages, so "b" comes back on page 2.
    transport = FakeTransport(
        pages={
            None: {"tools": [_tool("a"), _tool("b")], "nextCursor": "p2"},
            "p2": {"tools": [_tool("b"), _tool("c")]},
        }
    )
    conn = _connection(transport)

    asyncio.run(conn._discover_tools())

    assert _names(conn) == ["a", "b", "c"]
