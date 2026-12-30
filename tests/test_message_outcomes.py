# -*- coding: utf-8 -*-
"""How a message from another app ends (app/session/message_outcomes.py).

The real agent runs here: its message intake, trigger queue, turns, stops and
restarts. Only the model's turn is scripted. An app waits for the one outcome
of each message, so a message that never ends leaves the app waiting forever,
and a wrong outcome makes the user send it again.
"""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from agent_core.core.impl.event_stream.manager import EventStreamManager
from agent_core.core.impl.llm.errors import LLMConsecutiveFailureError
from agent_core.core.impl.memory import injector
from agent_core.core.impl.session.manager import SessionManager
from agent_core.core.state.session import StateSession
from app.agent_base import AgentBase
from app.internal_action_interface import InternalActionInterface
from app.session.message_outcomes import MessageOutcomes
from app.state.state_manager import StateManager
from app.triggers import SessionRuntimeManager, TriggerService, TriggerStore
from app.ui_layer.adapters.acp_clients import PROTOCOL, AcpClients
from app.ui_layer.commands.registry import CommandRegistry

CHAT = "chat-0001"


class _Channel:
    def __init__(self):
        self.frames = []

    def send_text(self, text):
        self.frames.append(json.loads(text))

    def send_json(self, message):
        self.send_text(json.dumps(message))

    async def close(self):
        pass


class _Socket:
    async def close(self):
        pass


class _Background:
    """The background tasks a run started."""

    def __init__(self):
        self.tasks = []

    def running(self, session_id=None):
        return list(self.tasks)

    async def stop_session(self, session_id, reason, *, waiting_only=False):
        stopped, self.tasks = self.tasks, []
        return stopped


class _ReplyStream:
    def finish(self, decisions):
        pass

    def started_tasks(self, decisions):
        return []

    async def abort(self, cancel_actions=False):
        pass


async def _nothing(*args, **kwargs):
    return None


class CraftBot:
    """One process of CraftBot; another one on the same folder is a restart.
    ``turns``: what each turn does, a result or an async function."""

    def __init__(self, folder, *turns):
        self.folder = folder
        self.turns = list(turns)
        self.done = []
        streams = EventStreamManager(llm=None)
        agent = self.agent = AgentBase.__new__(AgentBase)
        agent.event_stream_manager = streams
        agent.session_manager = SessionManager(
            event_stream_manager=streams,
            workspace_root=folder / "workspace",
            on_stream_create=lambda sid, wd: streams.create_stream(sid, None),
            on_stream_remove=streams.remove_stream,
        )
        agent.state_manager = StateManager(streams)
        agent.state_manager.bind_session_manager(agent.session_manager)
        agent.trigger_store = TriggerStore(str(folder / "triggers.db"))
        agent.session_runtime = SessionRuntimeManager(agent.react, 3)
        agent.trigger_service = TriggerService(
            agent.trigger_store, agent.session_runtime
        )
        agent.session_runtime.set_stop_finalizer(agent._on_run_stopped)
        agent.session_runtime.set_claim_listener(agent._on_turn_claimed)
        agent.triggers_restored = asyncio.Event()
        agent.busy_sessions, agent.waiting_runs = set(), {}
        agent.folding_sessions = set()
        agent.message_outcomes = MessageOutcomes()
        agent.action_manager = SimpleNamespace(background=_Background())
        agent.ui_controller = agent._memory_run = None
        agent.llm = SimpleNamespace(
            model="m",
            reset_failure_counter=lambda: None,
            reasoning_options=lambda: None,
        )
        for name in (
            "_persist_session_stream",
            "_persist_llm_session",
            "_notify_mini_browser",
        ):
            setattr(agent, name, lambda *args, **kwargs: None)
        agent._auto_title_session = agent._chase_missing_reply = _nothing
        agent._open_reply_stream = lambda *args, **kwargs: _ReplyStream()
        agent.agent_step = SimpleNamespace(prepare=lambda *args: ([], [], []))

        async def select(trigger_data, reply_stream=None):
            return [], ""

        async def execute(prepared, trigger_data, *args, **kwargs):
            self.done.append(trigger_data.session_id)
            turn = self.turns.pop(0) if self.turns else {"run_ends": True}
            return await turn() if callable(turn) else turn

        agent._select_action, agent._execute_actions = select, execute
        InternalActionInterface.session_manager = agent.session_manager
        InternalActionInterface.state_manager = agent.state_manager
        InternalActionInterface.subagent_manager = None

        async def submit(content, attachments, session_id, client_id):
            await self.write(content, session_id)

        self.tasks = set()
        adapter = SimpleNamespace(
            controller=SimpleNamespace(
                agent=agent,
                command_registry=CommandRegistry(),
                flush_session=_nothing,
            ),
            run_task=self.run_task,
            broadcast_session_created=_nothing,
            submit_from_app=submit,
        )
        self.clients = AcpClients(adapter)
        agent.message_outcomes.set_listener(
            lambda settled: self.run_task(self.clients.report_outcome(settled))
        )

    def run_task(self, work):
        task = asyncio.ensure_future(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def start(self):
        await self.agent.trigger_service.rehydrate()
        self.agent.triggers_restored.set()
        await self.agent.session_runtime.start()

    async def stop(self):
        await self.agent.session_runtime.stop()
        StateSession.end(CHAT)

    async def write(self, text, session_id=CHAT):
        """The user writes in a CraftBot window."""
        await self.agent._handle_chat_message({"text": text, "session_id": session_id})

    async def app(self, **more):
        """An app with the chat open; ``app.opened`` is what it was told."""
        project = self.folder / "project"
        project.mkdir(exist_ok=True)
        app = App(self)
        app.opened = await app.ask(
            "session_open", cwd=str(project), create=True, app="Editor", **more
        )
        assert "error" not in app.opened
        return app

    def waits_for_a_task(self):
        """A turn that starts a build in the background and waits for it."""

        async def turn():
            trigger = self.agent.session_runtime._turn_triggers[CHAT]
            carry = {"run_key": trigger.payload["run_key"]}
            self.agent.action_manager.background.tasks.append(
                SimpleNamespace(
                    id="build",
                    action_name="run_shell",
                    wait_for_result=True,
                    carry=carry,
                    run_id="row",
                )
            )
            return {"run_ends": True}

        return turn


class App:
    def __init__(self, craftbot):
        self.craftbot, self.channel, self.socket = craftbot, _Channel(), _Socket()
        craftbot.clients.attach(self.socket, self.channel)

    async def ask(self, kind, **data):
        before = len(self.channel.frames)
        request = {"type": kind, "requestId": "r", "sessionId": CHAT, **data}
        await self.craftbot.clients.handle(self.socket, request)
        return next(
            f["data"] for f in self.channel.frames[before:] if f["type"] == "acp_reply"
        )

    async def send(self, message_id, text="Hi"):
        assert await self.ask("message", content=text, clientId=message_id) == {}

    @property
    def ended(self):
        frames = [f for f in self.channel.frames if f["type"] == "message_settled"]
        assert len({f["data"]["clientId"] for f in frames}) == len(frames)
        return {f["data"]["clientId"]: f["data"]["outcome"] for f in frames}


async def until(condition, seconds=20.0):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "it never happened"
        await asyncio.sleep(0.01)


def forever():
    return asyncio.Event().wait()


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    ready = {"protocol": PROTOCOL, "version": "1", "setupNeeded": False}
    monkeypatch.setattr(AcpClients, "_state", staticmethod(lambda: ready))
    monkeypatch.setattr(injector, "memory_event_message", lambda query: None)
    for name in ("session_manager", "state_manager", "subagent_manager"):
        monkeypatch.setattr(InternalActionInterface, name, None)


# ── stop ────────────────────────────────────────────────────────────────────


def test_a_message_ends_with_its_run_or_its_stop(tmp_path):
    async def scenario():
        craftbot = CraftBot(tmp_path, {"run_ends": True}, forever)
        await craftbot.start()
        app = await craftbot.app()
        await app.send("m1")
        await until(lambda: app.ended == {"m1": "finished"})
        await app.send("m2")
        await until(lambda: len(craftbot.done) == 2)
        await app.ask("session_stop", clientIds=["m2"])
        await until(lambda: app.ended.get("m2") == "stopped")
        await craftbot.stop()

    asyncio.run(scenario())


def test_stop_while_the_chat_waits_for_its_turn(tmp_path):
    """Three other chats work: the message left the queue, but no turn runs."""

    async def scenario():
        craftbot = CraftBot(tmp_path, forever, forever, forever)
        await craftbot.start()
        for number in range(3):
            other = f"other-chat-{number}"
            craftbot.agent.session_manager.create_session(session_id=other)
            await craftbot.write("Work", other)
        await until(lambda: len(craftbot.done) == 3)
        app = await craftbot.app()
        await app.send("m1")
        await until(lambda: CHAT in craftbot.agent.session_runtime._turns)
        await app.ask("session_stop", clientIds=["m1"])
        await until(lambda: app.ended == {"m1": "stopped"})
        await craftbot.stop()

    asyncio.run(scenario())


def test_stop_during_the_memory_search(tmp_path, monkeypatch):
    searching = []

    def search(query):
        searching.append(query)
        time.sleep(0.5)

    monkeypatch.setattr(injector, "memory_event_message", search)

    async def scenario():
        craftbot = CraftBot(tmp_path)
        await craftbot.start()
        app = await craftbot.app()
        await app.send("m1")
        await until(lambda: searching)
        await app.ask("session_stop", clientIds=["m1"])
        await until(lambda: app.ended == {"m1": "stopped"})
        assert craftbot.done == []
        await craftbot.stop()

    asyncio.run(scenario())


def test_stop_ends_only_the_work_of_the_app(tmp_path):
    """The user works in the CraftBot window; the message from the app waits
    behind that. Its stop takes it from the queue, and the work goes on."""

    async def scenario():
        craftbot = CraftBot(tmp_path, forever)
        await craftbot.start()
        app = await craftbot.app()
        await craftbot.write("From the window")
        await until(lambda: len(craftbot.done) == 1)
        await app.send("m1")
        await until(lambda: craftbot.agent.message_is_open("m1"))
        assert (await app.ask("session_stop", clientIds=["m1"]))["stopped"]
        await until(lambda: app.ended == {"m1": "stopped"})
        assert not craftbot.agent.session_runtime.has_pending(CHAT)
        await app.ask("session_close")
        assert CHAT in craftbot.agent.busy_sessions
        await craftbot.stop()

    asyncio.run(scenario())


def test_closing_a_chat_in_one_app_leaves_the_other_app_alone(tmp_path):
    async def scenario():
        craftbot = CraftBot(tmp_path, forever)
        await craftbot.start()
        one, other = await craftbot.app(), await craftbot.app()
        await one.send("m1")
        await until(lambda: len(craftbot.done) == 1)
        await other.ask("session_close")
        await asyncio.sleep(0.2)
        assert one.ended == {} and CHAT in craftbot.agent.busy_sessions
        await craftbot.stop()

    asyncio.run(scenario())


def test_clear_keeps_the_tools_of_the_app(tmp_path, monkeypatch):
    """Their schemas are in the event stream, which /clear empties."""
    from app.session.tool_servers import tool_servers

    given = []
    monkeypatch.setattr(tool_servers, "deliver", given.append)

    async def scenario():
        craftbot = CraftBot(tmp_path)
        await craftbot.start()
        await craftbot.app()
        given.clear()
        assert await craftbot.agent.clear_session(CHAT)
        assert given == [CHAT]
        await craftbot.stop()

    asyncio.run(scenario())


# ── runs beside each other ──────────────────────────────────────────────────


def test_a_failed_run_does_not_end_the_one_that_waits(tmp_path):
    """The first run waits for a build; the second one fails."""

    async def scenario():
        craftbot = CraftBot(tmp_path)

        async def fail():
            raise LLMConsecutiveFailureError(5, RuntimeError("no credit"))

        craftbot.turns = [craftbot.waits_for_a_task(), fail]
        await craftbot.start()
        app = await craftbot.app()
        await app.send("m1", "Build it")
        await until(lambda: CHAT in craftbot.agent.waiting_runs)
        await app.send("m2")
        await until(lambda: app.ended)
        assert app.ended == {"m2": "failed"}
        await app.ask("session_stop", clientIds=["m1"])
        await until(lambda: app.ended == {"m1": "stopped", "m2": "failed"})
        await craftbot.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize("event", ["a new message", "an error it recovers from"])
def test_a_run_that_changed_its_key_ends_its_messages(tmp_path, event):
    """Beside a run that waits for a build, these make the run go on under
    another key. The app must not wait for the build."""

    async def scenario():
        craftbot = CraftBot(tmp_path)

        async def second():
            if event == "a new message":
                await craftbot.write("One more thing")
                return {"run_ends": False}
            raise RuntimeError("one bad turn")

        craftbot.turns = [craftbot.waits_for_a_task(), second, {"run_ends": True}]
        await craftbot.start()
        app = await craftbot.app()
        await app.send("m1", "Build it")
        await until(lambda: CHAT in craftbot.agent.waiting_runs)
        await app.send("m2")
        await until(lambda: app.ended == {"m2": "finished"})
        await craftbot.stop()

    asyncio.run(scenario())


# ── restart ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("turns", [0, 1])
def test_a_restart_in_the_middle_of_the_work(tmp_path, turns):
    """The run goes on after the restart, also from a later turn: the app is
    told that its message is open, and then how it ended."""

    async def scenario():
        craftbot = CraftBot(tmp_path, *[{"run_ends": False}] * turns, forever)
        await craftbot.start()
        app = await craftbot.app()
        await app.send("m1")
        await until(lambda: len(craftbot.done) == turns + 1)
        await craftbot.stop()

        again = CraftBot(tmp_path)
        again.agent.session_manager.create_session(
            session_id=CHAT, project_folder=str(tmp_path / "project")
        )
        # The app is back before CraftBot has read its saved work.
        opening = asyncio.ensure_future(again.app(awaiting=["m1", "lost"]))
        await asyncio.sleep(0.1)
        assert not opening.done()
        await again.start()
        app = await opening
        assert app.opened["messages"]["lost"] == {"state": "unknown"}
        assert app.opened["messages"]["m1"]["state"] in ("open", "finished")
        if app.opened["messages"]["m1"]["state"] == "open":
            await until(lambda: app.ended == {"m1": "finished"})
        await again.stop()

    asyncio.run(scenario())


def test_a_message_that_comes_twice_runs_once(tmp_path):
    """The app sends it again when the connection was lost before the answer."""

    async def scenario():
        gate = asyncio.Event()

        async def turn():
            await gate.wait()
            return {"run_ends": True}

        craftbot = CraftBot(tmp_path, turn)
        await craftbot.start()
        app = await craftbot.app()
        await app.send("m1")
        await app.send("m1")
        await until(lambda: craftbot.done)
        await app.send("m1")
        gate.set()
        await until(lambda: app.ended == {"m1": "finished"})
        await app.send("m1")
        await asyncio.sleep(0.2)
        assert len(craftbot.done) == 1
        await craftbot.stop()

    asyncio.run(scenario())


def test_an_error_before_the_turn_does_not_lose_the_message(tmp_path):

    async def scenario():
        craftbot = CraftBot(tmp_path)
        read = craftbot.agent._extract_trigger_data
        errors = [RuntimeError("once")]

        def flaky(trigger, session_id):
            if errors:
                raise errors.pop()
            return read(trigger, session_id)

        craftbot.agent._extract_trigger_data = flaky
        await craftbot.start()
        app = await craftbot.app()
        await app.send("m1")
        await until(lambda: "m1" in app.ended)
        await craftbot.stop()

    asyncio.run(scenario())
