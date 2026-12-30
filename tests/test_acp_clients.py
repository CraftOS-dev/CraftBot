# -*- coding: utf-8 -*-
"""Apps connected through the ACP bridge (acp_clients.py), and how each of
their messages ends (message_outcomes.py).

An app gets the frames of the chats it opened and nothing else, can only do
what an app needs, and gets one outcome for each message.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_core import load_actions_from_directories
from agent_core.core.impl.event_stream.manager import EventStreamManager
from agent_core.core.impl.session.manager import SessionManager
from agent_core.core.session import SessionType
from agent_core.core.state.session import StateSession
from app.security.approvals import ApprovalBroker, Decision
from app.session.message_outcomes import (
    MessageOutcomes,
    Outcome,
    current_message_id,
    ids_of,
)
from app.session.project_folder import ProjectFolderError, browse
from app.ui_layer.adapters.acp_clients import PROTOCOL, AcpClients
from app.ui_layer.commands.base import Command
from app.ui_layer.commands.builtin.skill_invoke import SkillInvokeCommand
from app.ui_layer.commands.registry import CommandRegistry


REPO_ROOT = Path(__file__).resolve().parent.parent


class _Channel:
    def __init__(self):
        self.frames = []

    def send_text(self, text):
        self.frames.append(json.loads(text))

    def send_json(self, message):
        self.send_text(json.dumps(message))

    async def close(self):
        pass

    def of(self, kind):
        return [f["data"] for f in self.frames if f["type"] == kind]


class _Command(Command):
    def __init__(self, name):
        self._name = name

    name = property(lambda self: self._name)
    description = property(lambda self: f"About {self._name}")

    async def execute(self, args, adapter_id="", session_id=None):
        raise AssertionError("not run here")


class _LLM:
    model = "a-model"

    def reasoning_options(self):
        return None


class _Agent:
    def __init__(self, sessions):
        self.session_manager = sessions
        self.busy_sessions = set()
        self.message_outcomes = MessageOutcomes()
        self.triggers_restored = asyncio.Event()
        self.triggers_restored.set()
        self.llm = _LLM()
        self.queued = set()
        self.stopped = []

    def create_chat_session(self, *, project, session_id, opened_in, reasoning_effort):
        return self.session_manager.create_session(
            session_id=session_id,
            project_folder=project.folder,
            extra_folders=project.extra,
            opened_in=opened_in,
            reasoning_effort=reasoning_effort,
        )

    def message_is_open(self, message_id):
        return message_id in self.queued or self.message_outcomes.is_open(message_id)

    async def stop_messages(self, session_id, message_ids):
        self.stopped.append((session_id, message_ids))
        return True


class _Adapter:
    """What AcpClients uses of the browser adapter."""

    def __init__(self, agent):
        registry = CommandRegistry()
        for name in ("/help", "/clear", "/provider"):
            registry.register(_Command(name))
        registry.register(
            SkillInvokeCommand(None, "deep-research", "Research", "[topic]")
        )
        self.submitted = []
        self.created = []
        self.takes = True

        async def flush_session(session_id):
            return None

        self.controller = SimpleNamespace(
            agent=agent,
            command_registry=registry,
            flush_session=flush_session,
        )
        self.agent = agent
        self.tasks = []

    def run_task(self, work):
        task = asyncio.ensure_future(work)
        self.tasks.append(task)
        return task

    def on_loop(self, call, *args):
        call(*args)

    async def broadcast_session_created(self, session, client_id=None):
        self.created.append(session.id)

    async def submit_from_app(self, content, attachments, session_id, client_id):
        self.submitted.append((session_id, content, attachments, client_id))
        assert current_message_id.get() == client_id
        if self.takes and not content.startswith("/"):
            self.agent.message_outcomes.accepted(session_id, client_id)


@pytest.fixture(scope="module", autouse=True)
def actions():
    load_actions_from_directories(
        base_dir=str(REPO_ROOT), paths_to_scan=["app/data/action"]
    )


@pytest.fixture
def world(tmp_path, monkeypatch):
    ready = {"protocol": PROTOCOL, "version": "1.5.0", "setupNeeded": False}
    monkeypatch.setattr(AcpClients, "_state", staticmethod(lambda: ready))
    streams = EventStreamManager(llm=None)
    sessions = SessionManager(
        event_stream_manager=streams,
        workspace_root=tmp_path / "workspace",
        on_stream_create=lambda sid, wd: streams.create_stream(sid, None),
        on_stream_remove=streams.remove_stream,
    )
    agent = _Agent(sessions)
    adapter = _Adapter(agent)
    clients = AcpClients(adapter)
    agent.message_outcomes.set_listener(
        lambda settled: adapter.run_task(clients.report_outcome(settled))
    )
    project = tmp_path / "project"
    project.mkdir()

    def connect():
        channel = _Channel()
        ws = object()
        clients.attach(ws, channel)

        async def ask(kind, **data):
            await clients.handle(ws, {"type": kind, "requestId": "r", **data})
            reply = channel.frames[-1]
            while adapter.tasks:
                await asyncio.gather(adapter.tasks.pop())
            assert reply["type"] == "acp_reply" and reply["requestId"] == "r"
            return reply["data"]

        return SimpleNamespace(ws=ws, channel=channel, ask=ask)

    yield SimpleNamespace(
        agent=agent, adapter=adapter, clients=clients, connect=connect, project=project
    )
    for sid in list(sessions.sessions):
        StateSession.end(sid)


CHAT = "chat-0001"


def _open(world, app, session_id=CHAT, **more):
    more = {"create": True, "cwd": str(world.project), "app": "Ed", **more}
    return app.ask("session_open", sessionId=session_id, **more)


def test_opening_makes_one_chat_with_its_folder(world):
    async def scenario():
        app = world.connect()
        assert app.channel.of("acp_ready")[0]["protocol"] == PROTOCOL
        reply = await _open(world, app)
        assert reply["created"] and reply["session"]["cwd"] == str(world.project)
        session = world.agent.session_manager.get(CHAT)
        assert (session.project_folder, session.opened_in) == (str(world.project), "Ed")
        again = await _open(world, app)
        assert not again["created"] and world.adapter.created == [CHAT]
        for bad in ("short", "../../evil-id", "x" * 80):
            assert (await _open(world, app, bad))["error"]["code"] == "bad_request"
        gone = await _open(world, app, "chat-0002", cwd=str(world.project / "gone"))
        assert gone["error"]["code"] == "project_folder"
        assert "does not exist" in gone["error"]["message"]

    asyncio.run(scenario())


def test_private_chats_cannot_be_opened_or_listed(world):
    async def scenario():
        sessions = world.agent.session_manager
        sessions.ensure_main()
        private = sessions.create_session(title="My health")
        app = world.connect()
        await _open(world, app)
        unknown = await _open(world, app, "chat-unknown", create=False)
        for session_id in ("main", private.id):
            reply = await _open(world, app, session_id, cwd="", create=False)
            assert reply["error"] == unknown["error"], "it tells that the chat exists"
        listed = (await app.ask("session_list"))["sessions"]
        assert [s["id"] for s in listed] == [CHAT]
        elsewhere = await app.ask("session_list", cwd=str(world.project.parent))
        assert elsewhere["sessions"] == []
        assert "My health" not in json.dumps(app.channel.frames)

    asyncio.run(scenario())


def test_an_app_gets_only_the_frames_of_its_chats(world):
    async def scenario():
        one, two = world.connect(), world.connect()
        await _open(world, one)
        await _open(world, two, "chat-0002")
        world.agent.session_manager.create_session(session_id="private-1")
        send = world.clients.deliver
        for session_id in (CHAT, "chat-0002", "private-1", "main"):
            send(
                {
                    "type": "chat_message",
                    "data": {"sessionId": session_id, "content": session_id},
                }
            )
            send({"type": "session_updated", "data": {"session": {"id": session_id}}})
        send({"type": "init", "data": {"sessionId": CHAT}})
        send({"type": "settings_get", "data": {"sessionId": CHAT, "settings": {}}})
        send({"type": "chat_message", "data": {"content": "no session"}})
        assert [m["content"] for m in one.channel.of("chat_message")] == [CHAT]
        assert [m["content"] for m in two.channel.of("chat_message")] == ["chat-0002"]
        assert len(one.channel.of("session_updated")) == 1
        assert not one.channel.of("init") and not one.channel.of("settings_get")
        await world.clients.detach(one.ws)
        assert not world.clients.shows(CHAT) and world.clients.shows("chat-0002")

    asyncio.run(scenario())


def test_an_app_can_do_only_what_an_app_needs(world):
    async def scenario():
        app = world.connect()
        await _open(world, app)
        for kind in (
            "settings_update",
            "session_delete",
            "file_read",
            "agent_file_write",
            "command",
        ):
            assert (await app.ask(kind, sessionId=CHAT))["error"][
                "code"
            ] == "unknown_request"
        for kind in ("message", "session_stop", "session_close"):
            reply = await app.ask(kind, sessionId="main", content="x", clientId="m")
            assert reply["error"]["code"] == "session_unknown"
        assert world.adapter.submitted == []

    asyncio.run(scenario())


def test_commands_are_the_ones_for_a_chat(world):
    async def scenario():
        app = world.connect()
        reply = await _open(world, app)
        assert {c["name"]: c["hint"] for c in reply["commands"]} == {
            "help": "",
            "clear": "",
            "deep-research": "[topic]",
        }
        refused = await app.ask(
            "message", sessionId=CHAT, content="/provider x", clientId="m1"
        )
        assert refused["error"]["code"] == "command_not_offered"
        await app.ask("message", sessionId=CHAT, content="/help", clientId="m2")
        # A path is text, not a command.
        await app.ask(
            "message", sessionId=CHAT, content="/usr/bin/x fails", clientId="m3"
        )
        assert [s[1] for s in world.adapter.submitted] == ["/help", " /usr/bin/x fails"]
        ended = {d["clientId"]: d["outcome"] for d in app.channel.of("message_settled")}
        assert ended == {"m2": "command"}

    asyncio.run(scenario())


def test_each_message_gets_one_outcome(world):
    async def scenario():
        app = world.connect()
        await _open(world, app)
        outcomes = world.agent.message_outcomes
        await app.ask("message", sessionId=CHAT, content="Hi", clientId="m1")
        assert app.channel.of("message_settled") == []
        outcomes.read(CHAT, "run", ["m1"])
        outcomes.run_ended(
            CHAT, Outcome.FAILED, error={"category": "auth", "message": "Bad key"}
        )
        outcomes.run_ended(CHAT, Outcome.FINISHED)
        world.adapter.takes = False
        await app.ask("message", sessionId=CHAT, content="Hi", clientId="m2")
        assert app.channel.of("message_settled") == [
            {
                "sessionId": CHAT,
                "clientId": "m1",
                "outcome": "failed",
                "error": {"category": "auth", "message": "Bad key"},
            },
            {
                "sessionId": CHAT,
                "clientId": "m2",
                "outcome": "failed",
                "error": {
                    "category": "internal",
                    "message": "The message was not sent.",
                },
            },
        ]

    asyncio.run(scenario())


def test_after_a_reconnect_an_app_learns_how_its_messages_stand(world):
    async def scenario():
        await _open(world, world.connect())
        outcomes = world.agent.message_outcomes
        outcomes.accepted(CHAT, "waiting")
        outcomes.settle(CHAT, "ended", Outcome.FINISHED)
        world.agent.queued.add("queued")
        reply = await _open(
            world, world.connect(), awaiting=["waiting", "ended", "queued", "lost"]
        )
        assert {k: v["state"] for k, v in reply["messages"].items()} == {
            "waiting": "open",
            "ended": "finished",
            "queued": "open",
            "lost": "unknown",
        }

    asyncio.run(scenario())


def test_a_chat_keeps_its_folder(world, tmp_path):
    async def scenario():
        app = world.connect()
        await _open(world, app)
        other = await _open(world, app, cwd=str(tmp_path))
        assert other["error"]["code"] == "other_folder"
        assert str(world.project) in other["error"]["message"]

    asyncio.run(scenario())


def test_stop_names_the_messages_and_closing_keeps_the_chat(world):
    """What a stop does: tests/test_message_outcomes.py."""

    async def scenario():
        app = world.connect()
        await _open(world, app)
        await app.ask("session_stop", sessionId=CHAT, clientIds=["m1"])
        await app.ask("session_close", sessionId=CHAT)
        assert world.agent.stopped == [(CHAT, ["m1"])]
        assert world.agent.session_manager.get(CHAT) and not world.clients.shows(CHAT)

    asyncio.run(scenario())


def test_craftbot_stops_without_waiting_for_each_app(world):
    """An app that is slow to answer does not hold up the others, and none
    connects again to the CraftBot that is stopping."""

    async def scenario():
        waiting = []

        class Slow:
            async def close(self):
                waiting.append(self)
                while len(waiting) < 2:
                    await asyncio.sleep(0)

        for _ in range(2):
            world.clients.attach(Slow(), _Channel())
        await asyncio.wait_for(world.clients.close(), 5)
        assert world.clients.closed and not world.clients._clients

    asyncio.run(scenario())


def test_other_apps_can_be_turned_off(world, tmp_path, monkeypatch):
    """Settings > Security: on by default. Off disconnects the apps at once,
    refuses new ones, and stays off when the level changes."""
    from app.security import policy
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    store = policy.SecurityStore(tmp_path / "security.json")
    monkeypatch.setattr(policy, "_store", store)
    store.subscribe(lambda _: world.clients.policy_changed())
    assert all(policy.preset(level).allow_other_apps for level in policy.SecurityLevel)

    class Socket:
        def __init__(self):
            self.sent, self.closed = [], False

        async def send_json(self, message):
            self.sent.append(message)

        async def close(self):
            self.closed = True

    async def scenario():
        app = world.connect()
        await _open(world, app)
        socket = Socket()
        world.clients.attach(socket, _Channel())
        store.update({"log_prompts": False})
        assert world.clients.shows(CHAT) and not socket.closed

        store.update({"allow_other_apps": False})
        await asyncio.gather(*world.adapter.tasks)
        assert socket.closed and not world.clients.shows(CHAT)
        # The chat stays.
        assert world.agent.session_manager.get(CHAT)

        for level in policy.SecurityLevel:
            assert not store.set_level(level).allow_other_apps
            assert not store.policy.customized
        assert not policy.SecurityStore(store.path).policy.allow_other_apps
        refused = Socket()
        adapter = SimpleNamespace(_acp=world.clients)
        await BrowserAdapter._serve_acp(adapter, refused)
        assert refused.sent == [{"type": "acp_off"}] and not world.clients._clients
        assert store.update({"allow_other_apps": True}).allow_other_apps

    asyncio.run(scenario())


def test_nothing_stays_of_a_file_when_the_app_leaves(world):
    async def scenario():
        app = world.connect()
        await _open(world, app)
        file = world.project / "a.txt"
        file.write_text("before", encoding="utf-8")
        action = SimpleNamespace(name="write_file")
        await world.clients.before_action("run", action, {"file_path": str(file)}, CHAT)
        assert world.clients._old_texts == {"run": "before"}
        await world.clients.detach(app.ws)
        world.clients.deliver(
            {"type": "action_update", "data": {"id": "run", "sessionId": CHAT}}
        )
        assert world.clients._old_texts == {}

    asyncio.run(scenario())


def test_an_action_row_says_what_it_does_and_to_which_file(world):
    async def scenario():
        app = world.connect()
        await _open(world, app)
        file = world.project / "a.txt"
        file.write_text("before", encoding="utf-8")
        action = SimpleNamespace(name="write_file")
        await world.clients.before_action("run", action, {"file_path": str(file)}, CHAT)
        await world.clients.before_action(
            "new", action, {"file_path": str(file) + "2"}, CHAT
        )
        await world.clients.before_action(
            "else", action, {"file_path": str(file)}, "main"
        )
        for run in ("run", "new", "else"):
            world.clients.deliver(
                {
                    "type": "action_add",
                    "data": {
                        "id": run,
                        "itemType": "action",
                        "name": "Write file",
                        "sessionId": CHAT,
                        "input": json.dumps({"file_path": "a.txt", "content": "x"}),
                    },
                }
            )
        run, new, other = app.channel.of("action_add")
        assert (run["kind"], run["action"], run["paths"]) == (
            "edit",
            "write_file",
            [str(file)],
        )
        assert (run["oldText"], new["oldText"]) == ("before", None)
        assert "oldText" not in other

    asyncio.run(scenario())


def test_an_approval_waits_only_where_someone_can_answer(world):
    async def scenario():
        app = world.connect()
        await _open(world, app)
        broker = ApprovalBroker()

        async def notify(message):
            world.clients.deliver(message)

        broker.attach_ui(notify, world.clients.shows)
        assert broker.ui_available(CHAT) and not broker.ui_available("main")
        waiting = asyncio.ensure_future(
            broker.request(
                session_id=CHAT,
                action_name="run_shell",
                action_display_name="Run shell",
                effects=["execute"],
                reason="high_risk",
                reason_detail="",
                inputs={"command": "x"},
                timeout_s=5,
            )
        )
        await asyncio.sleep(0)
        (request,) = app.channel.of("security_approval_request")
        broker.resolve(request["id"], Decision.ALLOW_ONCE)
        assert (await waiting).allowed
        assert app.channel.of("security_approval_resolved")[0]["id"] == request["id"]

    asyncio.run(scenario())


# ── outcomes ────────────────────────────────────────────────────────────────


def test_a_run_settles_what_it_read_and_nothing_else():
    ended = []
    outcomes = MessageOutcomes()
    outcomes.set_listener(lambda s: ended.append((s.message_id, s.outcome.value)))
    for message_id in ("a", "b", "queued"):
        outcomes.accepted("chat", message_id)
    outcomes.accepted("other", "o")
    outcomes.read("chat", "one", ["a"])
    outcomes.read("chat", "two", ["b"])
    outcomes.run_ended("chat", Outcome.FINISHED, waiting={"two": ["task"]})
    assert ended == [("a", "finished")]
    outcomes.run_ended("chat", Outcome.STOPPED)
    assert ended == [("a", "finished"), ("b", "stopped")]
    assert outcomes.is_open("queued") and outcomes.is_open("o")
    outcomes.session_gone("chat")
    assert ended[-1] == ("queued", "stopped")
    assert outcomes.outcome_of("a").outcome is Outcome.FINISHED
    assert outcomes.outcome_of("o") is None


def test_ids_come_from_the_queued_messages_only():
    entries = [{"content": "x", "message_id": "m1"}, {"content": "y"}, "z"]
    assert ids_of({"queued_user_messages": entries}) == ["m1"]
    # A chat platform's own message id is not one of ours.
    assert ids_of({"message_id": "telegram"}) == [] and ids_of(None) == []


# ── the folder dialog ───────────────────────────────────────────────────────


def test_the_folder_dialog_lists_folders(tmp_path):
    for name in ("b", "A", ".hidden", "計画"):
        (tmp_path / name).mkdir()
    (tmp_path / "file.txt").write_text("x")
    listing = browse(str(tmp_path))
    assert [f["name"] for f in listing["folders"]] == ["A", "b", "計画"]
    assert listing["parent"] == str(tmp_path.parent) and listing["more"] == 0
    assert browse()["path"] == browse()["home"]
    for bad in (str(tmp_path / "gone"), str(tmp_path / "file.txt"), "relative"):
        with pytest.raises(ProjectFolderError):
            browse(bad)


def test_project_chats_are_plain_chats(world):
    async def scenario():
        await _open(world, world.connect())
        assert world.agent.session_manager.get(CHAT).type == SessionType.CHAT

    asyncio.run(scenario())
