"""An Agent App has any number of sessions, all of them under Chat & Task.

Opening an app starts nothing: the person starts sessions from its panel, the
app's own requests share its one main session, and any chat an app was opened
in is listed with that app. Which session a request goes to is tested in
test_agent_app_request_session.py.
"""

from __future__ import annotations

import asyncio
import json
from types import MethodType, SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_core.core.impl.session.manager import SessionManager
from agent_core.core.session import Session, SessionType
from app.agent_app import framework, framework_host
from app.agent_app.framework_store import HostStore, app_key

PATH, APP_ID = "C:/apps/notes", "notes"


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(framework_host, "_host", None)
    root = tmp_path / "notes"
    root.mkdir()
    (root / "events.json").write_text(
        json.dumps(
            {
                "events": [
                    {
                        "name": "note.added",
                        "capability": "summarize_note",
                        "description": "Summarize a note",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    row = {"path": str(root), "id": APP_ID, "name": "Notes", "status": "running"}

    async def list_apps():
        return {"status": "success", "data": {"apps": [row]}, "stderr": ""}

    monkeypatch.setattr(framework, "list_apps", list_apps)
    monkeypatch.setattr(
        framework, "configured_cli", lambda: SimpleNamespace(home=tmp_path / "home")
    )
    monkeypatch.setenv("A2APP_HOME", str(tmp_path / "home"))
    sessions = SessionManager(
        event_stream_manager=Mock(), workspace_root=tmp_path / "workspace"
    )
    made = framework_host.FrameworkHost(
        SimpleNamespace(session_manager=sessions),
        store=HostStore(tmp_path / "host.sqlite3"),
    )
    made.row, made.sessions = row, sessions
    made.key = app_key(framework.home(), str(root), APP_ID)
    return made


def _session(host, session_id, **fields):
    session = Session(id=session_id, type=SessionType.CHAT, title=session_id, **fields)
    host.sessions.sessions[session_id] = session
    return session


def test_opening_an_app_records_it_and_starts_no_session(host):
    attachment = asyncio.run(host.attach(host.row["path"], APP_ID))
    assert attachment["name"] == "Notes"
    assert "sessionId" not in attachment
    assert not any(
        s.type == SessionType.AGENT_APP for s in host.sessions.sessions.values()
    )


def test_an_app_has_one_main_session_named_after_it(host):
    main = host.main_session(host.row)
    assert host.main_session(host.row) is main
    assert (main.title, main.agent_app_framework_key) == ("Notes", host.key)
    assert main.shown_app_key == host.key
    # The person's first words in it do not rename it.
    assert not main.titled_by_request
    # Deleted by the person, the next request that needs one makes it again.
    host.sessions.sessions.pop(main.id)
    assert host.main_session(host.row).id != main.id


def test_sessions_the_person_starts_are_new_every_time(host):
    async def go():
        one = await host.new_session(host.row["path"], APP_ID)
        two = await host.new_session(host.row["path"], APP_ID)
        return one, two

    one, two = asyncio.run(go())
    assert one.id != two.id and one.titled_by_request
    # Neither is where the app's own requests go.
    assert host.sessions.app_main_session(host.key) is None


def test_a_client_with_one_chat_beside_the_app_shows_its_main_session(host):
    where = {"operation": "conversation", "path": host.row["path"], "appId": APP_ID}

    async def go():
        await host.new_session(host.row["path"], APP_ID)
        return await asyncio.gather(host.request(where), host.request(where))

    one, two = asyncio.run(go())
    assert one == two
    assert one["sessionId"] == host.sessions.app_main_session(host.key).id


def test_an_app_opened_in_a_chat_keeps_the_chat_in_its_list_after_it_closes(host):
    chat = _session(host, "chat")
    manager = host.sessions
    assert manager.show_app("chat", host.key)
    assert (chat.shown_app_key, chat.linked_app_keys) == (host.key, [host.key])
    manager.show_app("chat", "other")
    assert chat.linked_app_keys == ["other", host.key]
    manager.show_app("chat", None)
    assert (chat.shown_app_key, chat.linked_app_keys) == (None, ["other", host.key])
    assert not manager.show_app("gone", host.key)
    # Saved and read back as it was.
    restored = Session.from_dict(chat.to_dict())
    assert restored.linked_app_keys == ["other", host.key]
    assert restored.shown_app_key is None


def test_a_session_of_an_app_belongs_to_that_app_for_good(host):
    session = asyncio.run(host.new_session(host.row["path"], APP_ID))
    assert not host.sessions.show_app(session.id, "other")
    assert not host.sessions.show_app(session.id, None)
    assert (session.shown_app_key, session.linked_app_keys) == (host.key, [host.key])


def test_a_session_saved_before_apps_had_many_opens_with_its_app():
    saved = Session(
        id="old", type=SessionType.AGENT_APP, title="Notes", agent_app_framework_key="k"
    ).to_dict()
    for name in ("agent_app_main", "shown_app_key", "linked_app_keys"):
        saved.pop(name)
    session = Session.from_dict(saved)
    assert (session.shown_app_key, session.linked_app_keys) == ("k", ["k"])
    # The one conversation the app had is its main session.
    assert session.agent_app_main


@pytest.mark.parametrize("order", ["new old mid", "old mid new", "mid new old"])
def test_the_first_of_an_apps_saved_sessions_is_its_main_one(host, order):
    days = {"old": "2026-11-17", "mid": "2026-12-22", "new": "2026-12-23"}
    saved = {}
    host.sessions._on_session_persist = lambda s: saved.update({s.id: s.to_dict()})
    for name in order.split():
        before = Session(
            id=name,
            type=SessionType.AGENT_APP,
            agent_app_framework_key=host.key,
            created_at=days[name],
        ).to_dict()
        before.pop("agent_app_main")
        host.sessions.restore_session(Session.from_dict(before))
    assert host.main_session(host.row).id == "old"
    # Deleted, none of the others takes its place, after a restart neither.
    host.sessions.sessions.pop("old")
    assert {s["id"]: s["agent_app_main"] for s in saved.values()} == {
        "mid": False,
        "new": False,
    }
    assert host.main_session(host.row).id not in days


def test_another_account_in_a_connected_app_does_not_see_the_last_ones_sessions(host):
    chat = _session(host, "chat")
    chat.show_app(host.key)
    works = asyncio.run(host.new_session(host.row["path"], APP_ID))
    host.sessions.unlink_app(host.key)
    assert works.archived and works.agent_app_framework_key is None
    assert not chat.archived
    assert (chat.shown_app_key, chat.linked_app_keys) == (None, [])


# ── What the browser sends ───────────────────────────────────────────────────


def _adapter(host):
    from app.agent_base import AgentBase
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    adapter = BrowserAdapter.__new__(BrowserAdapter)
    agent = SimpleNamespace(session_manager=host.sessions)
    for name in ("create_chat_session",):
        setattr(agent, name, MethodType(getattr(AgentBase, name), agent))
    adapter._controller = SimpleNamespace(
        agent=agent,
        command_registry=SimpleNamespace(
            get=lambda name: SimpleNamespace(requires_session=False, starts_run=False)
        ),
    )
    adapter._framework_host = host
    adapter._session_info = lambda session: {"id": session.id}
    adapter.sent, adapter.submitted = [], []

    async def broadcast(message):
        adapter.sent.append(message)

    async def submit_message(message, session_id=None, **_):
        adapter.submitted.append((session_id, message))

    adapter._broadcast = broadcast
    adapter.submit_message = submit_message
    return adapter


def _send(adapter, message):
    async def go():
        await adapter._handle_ws_message(message)
        await asyncio.sleep(0)

    asyncio.run(go())


def test_the_first_message_from_an_apps_panel_makes_a_session_in_that_app(host):
    adapter = _adapter(host)
    app = {"path": host.row["path"], "appId": APP_ID}
    draft = f"new:framework:{json.dumps([host.row['path'], APP_ID])}"
    _send(
        adapter,
        {
            "type": "message",
            "content": "Tidy up",
            "sessionId": draft,
            "clientId": "c1",
            "agentApp": app,
        },
    )
    session_id, content = adapter.submitted[0]
    session = host.sessions.sessions[session_id]
    assert (session.type, session.agent_app_framework_key) == (
        SessionType.AGENT_APP,
        host.key,
    )
    assert content == "Tidy up"
    assert adapter.sent[0]["data"] == {
        "session": {"id": session_id},
        "clientId": "c1",
    }
    # The New Task page still makes a plain chat.
    _send(adapter, {"type": "message", "content": "Hi", "sessionId": "new"})
    assert host.sessions.sessions[adapter.submitted[1][0]].type == SessionType.CHAT


def test_a_command_from_an_apps_panel_opens_a_session_to_answer_in(host):
    adapter = _adapter(host)
    app = {"path": host.row["path"], "appId": APP_ID}
    _send(
        adapter,
        {
            "type": "command",
            "command": "/help",
            "sessionId": "new:framework:x",
            "clientId": "c1",
            "agentApp": app,
        },
    )
    assert adapter.submitted[0][0] in host.sessions.sessions
    assert adapter.sent[0]["data"]["startsRun"] is False
    # On the New Task page it answers in place, as before.
    _send(adapter, {"type": "command", "command": "/help", "sessionId": "new"})
    assert adapter.submitted[1][0] == "new"


def test_the_browser_sets_the_app_a_session_opens_with(host):
    adapter = _adapter(host)
    chat = _session(host, "chat")
    updated = []

    async def broadcast_session_updated(session_id):
        updated.append(session_id)

    adapter.broadcast_session_updated = broadcast_session_updated
    app = {"path": host.row["path"], "appId": APP_ID}
    _send(adapter, {"type": "session_app_set", "sessionId": "chat", "app": app})
    assert chat.shown_app_key == host.key
    _send(adapter, {"type": "session_app_set", "sessionId": "chat", "app": None})
    assert (chat.shown_app_key, chat.linked_app_keys) == (None, [host.key])
    _send(adapter, {"type": "session_app_set", "sessionId": "gone", "app": app})
    assert updated == ["chat", "chat"]


def test_the_panel_lists_each_session_with_its_newest_message(tmp_path):
    from app.usage.chat_storage import ChatStorage, StoredChatMessage

    storage = ChatStorage(str(tmp_path / "chat.db"))

    def add(session_id, style, content, timestamp):
        storage.insert_message(
            StoredChatMessage(
                message_id=f"{session_id}-{content[:9]}",
                sender="You",
                content=content,
                style=style,
                timestamp=timestamp,
                session_id=session_id,
            )
        )

    add("a", "user", "First", 1)
    add("a", "agent", "x" * 500, 2)
    add("b", "user", "Hello", 1)
    add("b", "user", "Go on", 3)
    # Written in the same instant: the later one is the newest.
    add("b", "system", "The app asked for a review", 3)
    assert storage.get_latest_messages(["a", "b", "none"]) == {
        "a": {"style": "agent", "content": "x" * 300, "timestamp": 2},
        "b": {
            "style": "system",
            "content": "The app asked for a review",
            "timestamp": 3,
        },
    }
