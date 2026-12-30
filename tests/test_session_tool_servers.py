# -*- coding: utf-8 -*-
"""Tool servers another app gives to one chat (app/session/tool_servers.py).

They run for that chat and its sub-agents only, stop with the app, and never
enter the Action Set Catalog, which is part of the system prompt every chat
shares.
"""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_core import registry_instance
from agent_core.core.event_stream.event import SESSION_ID_INPUT_KEY, EventType
from agent_core.core.impl.event_stream.manager import EventStreamManager
from agent_core.core.impl.session.manager import SessionManager
from agent_core.core.state.session import StateSession
from app.internal_action_interface import InternalActionInterface
from app.session.tool_servers import SessionToolServers, tool_servers

# A real tool server on stdin/stdout: it says where it runs and who it is.
SERVER = """
import json, os, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    method = message["method"]
    if method == "initialize":
        result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "t", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": "Where-am I", "description": "Says where it runs",
                  "inputSchema": {"type": "object", "properties": {"note": {"type": "string",
                  "description": "Any text"}}, "required": ["note"]}}]}
    elif method == "tools/call":
        text = json.dumps({"cwd": os.getcwd(), "who": os.environ.get("WHO"),
                           "args": message["params"]["arguments"]})
        result = {"content": [{"type": "text", "text": text}]}
    else:
        result = {}
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    script = tmp_path / "server.py"
    script.write_text(SERVER)
    streams = EventStreamManager(llm=None)
    sessions = SessionManager(
        event_stream_manager=streams,
        workspace_root=tmp_path / "workspace",
        on_stream_create=lambda sid, wd: streams.create_stream(sid, None),
        on_stream_remove=streams.remove_stream,
    )
    monkeypatch.setattr(InternalActionInterface, "session_manager", sessions)
    monkeypatch.setattr(InternalActionInterface, "subagent_manager", None)
    monkeypatch.setattr(
        InternalActionInterface,
        "state_manager",
        SimpleNamespace(event_stream_manager=streams, bump_event_stream=lambda: None),
    )

    def server(name="Editor", who="a", **extra):
        return {
            "name": name,
            "command": sys.executable,
            "args": [str(script)],
            "env": {"WHO": who},
            **extra,
        }

    yield SimpleNamespace(
        sessions=sessions, streams=streams, server=server, tmp_path=tmp_path
    )
    for sid in list(sessions.sessions):
        StateSession.end(sid)


NAME = "app_editor_where_am_i"


async def _call(session_id, **arguments):
    action = registry_instance.get_action_implementation(NAME)
    if action is None:
        return None
    return await asyncio.to_thread(
        action.handler, {**arguments, SESSION_ID_INPUT_KEY: session_id}
    )


def test_each_chat_reaches_its_own_server(world):
    async def scenario():
        a = world.sessions.create_session()
        b = world.sessions.create_session()
        for chat, who in ((a, "a"), (b, "b")):
            folder = world.tmp_path / f"project {who}"
            folder.mkdir()
            assert (
                await tool_servers.open(
                    chat.id, [world.server(who=who)], owner=who, cwd=str(folder)
                )
                == []
            )
        assert tool_servers.action_names(a.id) == [NAME]
        for chat, who in ((a, "a"), (b, "b")):
            answer = str(await _call(chat.id, note="hi"))
            assert (
                f"project {who}" in answer
                and '\\"who\\": \\"' + who
                in answer.replace('"who": "', '\\"who\\": \\"')
            )
            assert "_session_id" not in answer
        # A chat without it cannot call it.
        other = world.sessions.create_session()
        assert "not connected to this chat" in (await _call(other.id))["message"]
        # One app leaves: its chat loses the tools, the other keeps them.
        await tool_servers.release("a")
        assert "not running" in (await _call(a.id))["message"]
        assert "project b" in str(await _call(b.id, note="x"))
        await tool_servers.release("b")
        assert registry_instance.get_action_implementation(NAME) is None

    asyncio.run(scenario())


def test_the_shared_catalog_never_changes(world):
    from app.action.action_set import action_set_manager

    async def scenario():
        chat = world.sessions.create_session()
        catalog = action_set_manager.list_all_sets()
        compiled = action_set_manager.compile_action_list([])
        await tool_servers.open(chat.id, [world.server()], owner="x")
        try:
            assert action_set_manager.list_all_sets() == catalog
            assert action_set_manager.compile_action_list([]) == compiled
            assert world.sessions.create_session().compiled_actions == compiled
        finally:
            await tool_servers.close(chat.id)

    asyncio.run(scenario())


def test_the_schemas_enter_that_chat_as_an_event_once(world):
    async def scenario():
        chat, other = world.sessions.create_session(), world.sessions.create_session()
        await tool_servers.open(chat.id, [world.server()], owner="x")
        try:
            sets = list(tool_servers.sets_of(chat.id))
            assert sets == ["app_editor"]
            for _ in range(2):
                result = InternalActionInterface.load_action_sets(sets, chat.id)
                assert result["success"]
            events = [
                r.event
                for r in world.streams.get_stream_by_id(chat.id).tail_events
                if r.event.event_type is EventType.ACTION_SCHEMAS
            ]
            assert len(events) == 1
            assert NAME in events[0].message and "Any text" in events[0].message
            assert not InternalActionInterface.load_action_sets(sets, other.id)[
                "success"
            ]
        finally:
            await tool_servers.close(chat.id)

    asyncio.run(scenario())


def test_opening_again_keeps_the_running_server_and_drops_the_rest(world):
    async def scenario():
        servers = SessionToolServers()
        chat = world.sessions.create_session()
        await servers.open(
            chat.id, [world.server(), world.server("Other")], owner="one"
        )
        first = servers._servers[chat.id]["Editor"].connection
        await servers.open(chat.id, [world.server()], owner="two")
        assert servers._servers[chat.id]["Editor"].connection is first
        await servers.open(chat.id, [world.server()], owner="one")
        assert set(servers._servers[chat.id]) == {"Editor"}
        await servers.release("one")
        assert first.is_connected
        # Changed settings: the old one stops, the new one runs.
        await servers.open(chat.id, [world.server(who="new")], owner="two")
        assert not first.is_connected
        await servers.close(chat.id, owner="two")
        assert servers._servers == {} and servers.action_names(chat.id) == []

    asyncio.run(scenario())


def test_a_server_that_cannot_start_is_named(world):
    async def scenario():
        servers = SessionToolServers()
        chat = world.sessions.create_session()
        problems = await servers.open(
            chat.id,
            [
                {"name": "gone", "command": "no-such-program-here", "args": []},
                {"name": "bad", "transport": "http", "url": "ftp://x"},
                {"name": ""},
                world.server(),
            ],
            owner="x",
        )
        assert len(problems) == 3
        assert any("'gone' was not started" in p for p in problems)
        assert any("'bad' was not started" in p and "http" in p for p in problems)
        assert servers.action_names(chat.id) == [NAME]
        await servers.close_all()

    asyncio.run(scenario())


def test_at_higher_levels_only_a_saved_server_starts(world, monkeypatch, tmp_path):
    from app.security import mcp_trust, policy

    strict = policy.SecurityPolicy(verify_mcp_servers=True)
    monkeypatch.setattr(policy, "get_policy", lambda: strict)
    monkeypatch.setattr(mcp_trust, "get_policy", lambda: strict)
    monkeypatch.setattr(mcp_trust, "ledger_path", lambda: tmp_path / "s" / "l.json")
    saved = world.server("Saved")
    mcp_trust.record([saved])

    async def scenario():
        servers = SessionToolServers()
        chat = world.sessions.create_session()
        problems = await servers.open(
            chat.id, [world.server(), saved], owner="x", cwd=str(tmp_path)
        )
        assert problems == [
            "The tool server 'Editor' was not started: the security settings of "
            "CraftBot allow only servers that are saved in Settings > MCP."
        ]
        assert list(servers.sets_of(chat.id)) == ["app_saved"]
        assert "Editor" not in mcp_trust.held_back()
        await servers.close_all()

    asyncio.run(scenario())


def test_its_sub_agents_have_the_tools(world, monkeypatch):
    from app.subagent.manager import SubAgentManager

    async def scenario():
        chat = world.sessions.create_session()
        world.sessions.ensure_main()
        library = Mock()
        library.retrieve_action = lambda name: None
        manager = SubAgentManager(
            event_stream_manager=world.streams,
            llm_interface=Mock(),
            action_library=library,
            action_manager=Mock(),
            session_manager=world.sessions,
        )
        monkeypatch.setattr(InternalActionInterface, "subagent_manager", manager)
        await tool_servers.open(chat.id, [world.server()], owner="x")
        try:
            sub = manager.spawn("coding_agent", "q", parent_session_id=chat.id)
            assert NAME in sub.compiled_actions
            assert "who" in str(await _call(sub.id, note="x"))
            research = manager.spawn("research_agent", "q", parent_session_id=chat.id)
            assert NAME not in research.compiled_actions
            elsewhere = manager.spawn(
                "coding_agent",
                "q",
                parent_session_id=world.sessions.create_session().id,
            )
            assert NAME not in elsewhere.compiled_actions
        finally:
            await tool_servers.close(chat.id)

    asyncio.run(scenario())
