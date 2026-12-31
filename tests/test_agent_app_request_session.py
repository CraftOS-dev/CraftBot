"""Which session a request an Agent App sends CraftBot is worked in, and when.

A request goes to the session it began in: beside the app the person clicked
in, or where the agent ran the command that caused it. Every other one goes to
the app's one main session. The app here is a small server that speaks the
framework's task protocol; the bridge, host, sessions and origins are real.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp import ClientSession, web

from agent_core.core.impl.session.manager import SessionManager
from agent_core.core.session import Session, SessionType
from app.agent_app import framework, framework_commands, framework_host
from app.agent_app.framework_bridge import MAX_CHAIN, created_at, job_name
from app.agent_app.framework_store import HostStore, app_key

APP_ID = "notes"


class App:
    """The app: its tasks, and what CraftBot reported on them."""

    def __init__(self):
        self.tasks, self.reports, self.principal = {}, [], "owner"
        self.server = None

    def request(self, capability="tidy_up", at=None):
        """The app asks for work, as a click or its own timer makes it do."""
        number = len(self.tasks) + 1
        self.tasks[f"tsk_{number}"] = {
            "id": f"tsk_{number}",
            "app": APP_ID,
            "status": "working",
            "createdAt": _iso(time.time() if at is None else at),
            "request": {"capability": capability, "principal": self.principal},
            "claim": {"credentialId": "c", "principal": self.principal},
        }
        return self.tasks[f"tsk_{number}"]

    async def start(self):
        async def identity(request):
            return web.json_response({"app": {"id": APP_ID}, "protocol": "0.2"})

        async def whoami(request):
            return web.json_response(
                {"principal": self.principal, "principalName": "Ana"}
            )

        async def task(request):
            return web.json_response(self.tasks[request.match_info["id"]])

        async def report(request):
            found = self.tasks[request.match_info["id"]]
            body = await request.json()
            if request.match_info["what"] == "complete":
                found["status"] = body["status"]
                self.reports.append((found["id"], body.get("reason")))
            return web.json_response(found)

        app = web.Application()
        app.router.add_get("/api/_a2app", identity)
        app.router.add_get("/api/_a2app/whoami", whoami)
        app.router.add_get("/api/_a2app/tasks/{id}", task)
        app.router.add_post("/api/_a2app/tasks/{id}/{what}", report)
        self.server = web.AppRunner(app)
        await self.server.setup()
        site = web.TCPSite(self.server, "127.0.0.1", 0)
        await site.start()
        return site._server.sockets[0].getsockname()[1]


def _iso(at):
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class World:
    """CraftBot around the app: what its agent works on, and the sessions."""

    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.setattr(framework_host, "_host", None)
        monkeypatch.setenv("A2APP_HOME", str(tmp_path / "home"))
        root = tmp_path / "notes"
        root.mkdir()
        (root / "events.json").write_text(
            json.dumps({"events": [{"capability": "tidy_up"}, {"capability": "brief"}]})
        )
        self.app = App()
        self.row = {
            "path": str(root),
            "id": APP_ID,
            "name": "Notes",
            "status": "running",
        }
        self.started, self.told, self.shown, self.ended = [], [], [], []
        self.busy = set()

        async def list_apps():
            return {"status": "success", "data": {"apps": [self.row]}, "stderr": ""}

        async def emit(spec):
            self.started.append(spec)

        async def show(message):
            self.shown.append(message["data"])

        async def end_run(session_id, payload):
            self.ended.append(session_id)

        monkeypatch.setattr(framework, "list_apps", list_apps)
        monkeypatch.setattr(
            framework,
            "configured_cli",
            lambda: SimpleNamespace(home=framework.home()),
        )
        self.sessions = SessionManager(
            event_stream_manager=Mock(), workspace_root=tmp_path / "workspace"
        )
        self.host = framework_host.FrameworkHost(
            SimpleNamespace(
                session_manager=self.sessions,
                trigger_service=SimpleNamespace(emit=emit),
                event_stream_manager=SimpleNamespace(
                    log=lambda kind, text, **about: self.told.append(
                        (about["task_id"], text)
                    )
                ),
                at_work=lambda session_id: session_id in self.busy,
                end_run=end_run,
            ),
            store=HostStore(tmp_path / "host.sqlite3"),
        )
        self.host.broadcast = show
        self.bridge = self.host.bridge
        self.key = app_key(framework.home(), str(root), APP_ID)

        async def revision(path, app_id):
            return "r1"

        self.bridge.revision = revision

    def chat(self, session_id="a", app=True, **fields):
        session = Session(
            id=session_id, type=SessionType.CHAT, title=session_id, **fields
        )
        if app:
            session.show_app(self.key)
        self.sessions.sessions[session_id] = session
        return session

    async def deliver(self, task):
        """The framework's bridge hands CraftBot a request it claimed."""
        return await self.bridge.accept(
            {
                "a2app": True,
                "protocol": "0.2",
                "app": {"ref": self.row["path"], "id": APP_ID},
                "task": task,
                "credential": {"token": "t"},
            }
        )

    async def click(self, session_id="a", window="w1", capability="tidy_up"):
        """The person uses the app's page; the app asks for work at once."""
        await asyncio.sleep(0.03)
        with self.host.origins.during(self.key, session_id, window=window):
            task = self.app.request(capability)
        return await self.deliver(task)

    async def agent(self, session_id="a", chain=0, capability="tidy_up"):
        """The agent changes the app from a session; the app asks for work."""
        await asyncio.sleep(0.03)
        with self.host.origins.during(self.key, session_id, chain=chain):
            task = self.app.request(capability)
        return await self.deliver(task)

    async def routine(self, capability="brief"):
        """The app asks for work by itself."""
        await asyncio.sleep(0.03)
        return await self.deliver(self.app.request(capability))

    def run_of(self, task_id):
        return next(r for r in self.bridge.runs.values() if r["taskId"] == task_id)

    def finish(self, task_id):
        self.run_of(task_id)["authority"].active = False

    @property
    def main(self):
        return self.sessions.app_main_session(self.key)

    def apps_sessions(self):
        return [
            s
            for s in self.sessions.sessions.values()
            if s.type == SessionType.AGENT_APP
        ]


@pytest.fixture
def play(tmp_path, monkeypatch):
    """Run a scene in CraftBot with the app running and allowed to ask."""

    def run(scene):
        world = World(tmp_path, monkeypatch)

        async def go():
            world.row["port"] = await world.app.start()
            attachment = await world.host.attach(world.row["path"], APP_ID)
            world.host.store.put(
                "attachment",
                world.key,
                {**attachment, "tasksAllowed": True, "capabilityFingerprint": "r1"},
            )
            async with ClientSession() as http:
                world.bridge.http = http
                try:
                    await scene(world)
                finally:
                    for monitor in world.bridge.monitors.values():
                        monitor.cancel()
                    await world.app.server.cleanup()

        asyncio.run(go())

    return run


# ── Where a request goes ─────────────────────────────────────────────────────


def test_work_asked_for_beside_a_session_is_done_there(play):
    async def scene(world):
        world.chat("a")
        assert (await world.click("a"))["sessionId"] == "a"
        assert (await world.agent("a", capability="brief"))["sessionId"] == "a"
        # In any kind of chat, and in the window the person clicked in.
        world.chat("b")
        assert (await world.click("b", window="w2"))["sessionId"] == "b"
        assert world.apps_sessions() == []

    play(scene)


def test_the_app_s_own_requests_share_its_one_main_session(play):
    async def scene(world):
        world.chat("a")
        ids = {(await world.routine(c))["sessionId"] for c in ("brief", "tidy_up")}
        for _ in range(20):
            ids.add(
                (await world.routine(f"made_up_{len(world.app.tasks)}"))["sessionId"]
            )
        assert ids == {world.main.id}
        assert (world.main.title, len(world.apps_sessions())) == ("Notes", 1)

    play(scene)


def test_requests_at_once_make_one_main_session(play):
    async def scene(world):
        found = await asyncio.gather(*(world.routine() for _ in range(5)))
        assert len({r["sessionId"] for r in found}) == 1
        assert len(world.apps_sessions()) == 1

    play(scene)


def test_other_accounts_requests_go_to_the_main_session_and_stay_confined(play):
    async def scene(world):
        mine = (await world.routine())["sessionId"]
        for number in range(3):
            world.app.principal = f"usr_{number}"
            assert (await world.routine())["sessionId"] == mine
        assert len(world.apps_sessions()) == 1
        theirs = world.run_of("tsk_4")
        assert theirs["authority"].confined
        assert "sent from the app account 'Ana'" in theirs["prompt"]
        assert "sent from" not in world.run_of("tsk_1")["prompt"]

    play(scene)


def test_a_click_in_the_app_s_own_page_shows_the_work_in_that_window(play):
    async def scene(world):
        await world.click(None, window="w7")
        assert world.shown == [
            {
                "path": world.row["path"],
                "appId": APP_ID,
                "sessionId": world.main.id,
                "window": "w7",
            }
        ]
        # Beside a session, or by the app itself, nothing opens.
        world.chat("a")
        await world.click("a")
        await world.routine()
        assert len(world.shown) == 1

    play(scene)


def test_a_session_that_does_not_show_the_app_cannot_be_named_by_its_page(play):
    async def scene(world):
        world.chat("other", app=False)
        assert (await world.click("other"))["sessionId"] == world.main.id
        # The agent may work on any app from any chat.
        assert (await world.agent("other"))["sessionId"] == "other"

    play(scene)


def test_two_sessions_at_once_leave_it_to_the_main_session(play):
    async def scene(world):
        world.chat("a"), world.chat("b")
        with world.host.origins.during(world.key, "b"):
            answer = await world.click("a")
        assert answer["sessionId"] == world.main.id

    play(scene)


def test_a_request_made_before_or_after_what_was_done_did_not_begin_there(play):
    async def scene(world):
        world.chat("a")
        with world.host.origins.during(world.key, "a", window="w1"):
            pass
        for apart in (-5, 5):
            answer = await world.deliver(world.app.request(at=time.time() + apart))
            assert answer["sessionId"] == world.main.id

    play(scene)


def test_an_app_elsewhere_is_matched_by_its_own_clock(play):
    async def scene(world):
        # Its computer is ten minutes ahead.
        world.bridge.clocks["there"] = 600
        with world.host.origins.during("k", "a", window="w1") as act:
            task = {"createdAt": _iso(time.time() + 600)}
        row = {"connection": {"origin": "there"}}
        assert world.bridge._began(row, "k", "there", task) is act
        assert world.bridge._began({}, "k", "there", task) is None

    play(scene)


def test_the_time_of_a_request_in_every_way_apps_write_it():
    for text, part in (
        ("2026-12-23T09:31:22Z", 0),
        ("2026-12-23T09:31:22.617Z", 0.617),
        ("2026-12-23T09:31:22.6173349+00:00", 0.617334),
        ("2026-12-23T17:31:22.5+08:00", 0.5),
        ("2026-12-23T09:31:22", 0),
    ):
        at = created_at({"createdAt": text})
        assert at is not None and at % 1 == pytest.approx(part, abs=1e-3)
        whole = datetime(2026, 12, 23, 9, 31, 22, tzinfo=timezone.utc)
        assert int(at) == int(whole.timestamp())
    assert created_at({}) is None and created_at({"createdAt": "soon"}) is None


def test_a_routine_goes_where_the_person_asked_for_it(play):
    async def scene(world):
        world.chat("a", app=False)
        choose = world.host.choose_request_session
        await choose(world.row["path"], APP_ID, "brief", "a")
        assert (await world.routine("brief"))["sessionId"] == "a"
        # Only that kind of request, and only where the person did not click.
        assert (await world.routine("tidy_up"))["sessionId"] == world.main.id
        world.chat("b")
        assert (await world.click("b", capability="brief"))["sessionId"] == "b"
        with pytest.raises(ValueError, match="tidy_up, brief"):
            await choose(world.row["path"], APP_ID, "nothing", "a")
        # That chat is gone, or it was sent back.
        world.sessions.sessions.pop("a")
        assert (await world.routine("brief"))["sessionId"] == world.main.id
        await choose(world.row["path"], APP_ID, "brief", None)
        assert world.host.store.get("attachment", world.key)["requestSessions"] == {}

    play(scene)


# ── When it starts ───────────────────────────────────────────────────────────


def _begun(world):
    return [spec.payload["app_request"].split(": ")[1] for spec in world.started]


def test_a_request_waits_for_the_session_and_the_agent_there_is_told(play):
    async def scene(world):
        world.chat("a")
        world.busy.add("a")
        answer = await world.agent("a")
        assert answer["queued"] and world.started == []
        # Were the agent to wait for the result, neither would ever finish.
        assert [who for who, _ in world.told] == ["a"]
        assert "Finish this run without waiting" in world.told[0][1]
        world.busy.clear()
        world.bridge.session_free("a")
        await asyncio.sleep(0.05)
        assert _begun(world) == ["Tidy up"]

    play(scene)


def test_what_the_person_asked_for_goes_before_the_app_s_routines(play):
    async def scene(world):
        first = world.host.main_session(world.row).id
        world.busy.add(first)
        for name in ("one", "two"):
            await world.routine(name)
        for name in ("mine", "mine too"):
            await world.click(None, capability=name)
        world.busy.clear()
        for number in (3, 4, 1, 2):
            world.bridge.session_free(first)
            world.bridge.session_free(first)  # asked twice, started once
            await asyncio.sleep(0.05)
            world.finish(f"tsk_{number}")
        assert _begun(world) == ["Mine", "Mine too", "One", "Two"]
        assert world.bridge.waiting == {}

    play(scene)


def test_an_open_question_does_not_hold_up_the_next_routine(play):
    async def scene(world):
        await world.routine("brief")
        asked = world.run_of("tsk_1")
        asked["ask"], asked["status"] = {"message": "Which day?"}, "input-required"
        await world.routine("tidy_up")
        assert _begun(world) == ["Brief", "Tidy up"]
        # The person's answer still goes to the request that asked.
        reply = SimpleNamespace(source="user_message", payload={})
        assert world.bridge.is_task_turn(world.main.id, reply)
        turns = []

        async def react(trigger):
            turns.append(trigger.payload["framework_task_key"])

        await world.bridge.run_turn(world.main.id, reply, react)
        assert turns == [asked["key"]]
        assert (asked["ask"], asked["status"]) == (None, "working")

    play(scene)


def test_an_answer_to_a_request_that_is_gone_is_still_read(play):
    async def scene(world):
        await world.routine()
        run = world.run_of("tsk_1")
        run["ask"] = {"message": "Which day?"}
        world.app.tasks["tsk_1"]["status"] = "canceled"
        read = []

        async def react(trigger):
            read.append(trigger)

        reply = SimpleNamespace(source="user_message", payload={})
        await world.bridge.run_turn(world.main.id, reply, react)
        assert read == [reply] and not run["authority"].active

    play(scene)


def test_a_run_that_lost_its_request_between_turns_does_not_stay_open(play):
    async def scene(world):
        await world.routine()
        run = world.run_of("tsk_1")
        run["authority"].active = False
        turn = SimpleNamespace(
            source="run_continuation", payload={"framework_task_key": run["key"]}
        )
        await world.bridge.run_turn(world.main.id, turn, None)
        assert world.ended == [world.main.id]

    play(scene)


def test_a_deleted_session_ends_its_request_and_passes_on_the_waiting_ones(play):
    async def scene(world):
        world.chat("a")
        await world.click("a")
        await world.click("a", capability="next")
        world.sessions.sessions.pop("a")
        await world.bridge.session_deleted("a")
        assert world.app.reports == [("tsk_1", "session_reset")]
        assert world.run_of("tsk_2")["sessionId"] == world.main.id
        assert _begun(world) == ["Tidy up", "Next"]

    play(scene)


def test_nothing_that_waits_starts_while_a_session_is_cleared(play):
    async def scene(world):
        world.chat("a")
        await world.click("a")
        await world.click("a", capability="next")
        with world.bridge.starting_over("a"):
            await world.bridge.end_in("a")
            await asyncio.sleep(0.05)
            assert _begun(world) == ["Tidy up"]
        await asyncio.sleep(0.05)
        assert _begun(world) == ["Tidy up", "Next"]

    play(scene)


# ── A request that causes the next one ───────────────────────────────────────


def test_requests_that_cause_each_other_stop_and_ask_the_person(play):
    async def scene(world):
        world.chat("a")
        await world.click("a")
        for number in range(1, MAX_CHAIN + 1):
            run = world.run_of(f"tsk_{number}")
            assert (run["chain"], run["authority"].held) == (number, False)
            world.finish(f"tsk_{number}")
            await world.agent("a", chain=run["chain"])
        held = world.run_of(f"tsk_{MAX_CHAIN + 1}")
        assert held["authority"].held
        assert "Do not work on it yet" in held["prompt"]
        # No command changes the app, so nothing more is caused.
        marker = framework_commands.task_authority.set(held["authority"])
        try:
            with pytest.raises(PermissionError, match="Ask the user first"):
                await framework_commands.command(
                    "a2app", [held["authority"].target, "notes", "tidy"]
                )
        finally:
            framework_commands.task_authority.reset(marker)
        # The person answers: it goes on, and counts from the start.
        held["ask"] = {"message": "Go on?"}

        async def react(trigger):
            assert not held["authority"].held

        reply = SimpleNamespace(source="user_message", payload={})
        await world.bridge.run_turn("a", reply, react)
        assert held["chain"] == 0
        # What the person does starts from the beginning too.
        world.finish(held["taskId"])
        await world.click("a")
        assert world.run_of(f"tsk_{MAX_CHAIN + 2}")["chain"] == 1

    play(scene)


# ── What the agent runs ──────────────────────────────────────────────────────


def test_a_command_is_noted_with_its_session_and_app(play, monkeypatch):
    from agent_core.core.state.session import StateSession

    async def scene(world):
        port = world.row["port"]
        monkeypatch.setitem(framework._last_listed, framework.home(), [world.row])
        monkeypatch.setattr(
            StateSession, "bound", lambda: SimpleNamespace(session_id="a")
        )
        for name in (
            "Notes",
            APP_ID,
            world.row["path"],
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}/",
        ):
            with framework_commands._noted("a2app", [name, "notes"]) as act:
                assert (act.session_id, act.window, act.chain) == ("a", None, 0), name
                assert world.host.origins.find(world.key, time.time(), 0) is act
        # During a request's work it is one more in the row.
        world.bridge.executing["a"] = {
            "authority": SimpleNamespace(target="http://127.0.0.1:1"),
            "grantKey": world.key,
            "chain": 3,
        }
        with framework_commands._noted("a2app", ["http://127.0.0.1:1", "x"]) as act:
            assert act.chain == 3
        # Building and unknown apps cause no requests.
        for surface, name in (("agent-app", "Notes"), ("a2app", "Unknown")):
            with framework_commands._noted(surface, [name]) as act:
                assert act is None

    play(scene)


def test_a_job_s_name_in_words():
    assert job_name("morning_brief") == "Morning brief"
    assert job_name("notes.tidy-up") == "Notes tidy up"


# ── The agent's side: its runs, Stop, clear and delete ───────────────────────


def _agent(world):
    """The real agent's run state and session controls over this world."""
    from app.agent_base import AgentBase
    from app.session.message_outcomes import MessageOutcomes

    agent = AgentBase.__new__(AgentBase)
    agent.busy_sessions, agent.waiting_runs = world.busy, {}
    agent.message_outcomes = MessageOutcomes()
    agent.session_manager = world.sessions
    agent.ui_controller = None
    agent.event_stream_manager = None
    agent.trigger_service = world.host.agent.trigger_service

    async def nothing(*args, **kwargs):
        return False

    agent.trigger_service.cancel_sessions = nothing
    agent.action_manager = SimpleNamespace(
        background=SimpleNamespace(stop_session=nothing)
    )
    agent.session_runtime = SimpleNamespace(request_stop=nothing)
    for quiet in ("_notify_mini_browser", "_persist_session_stream"):
        setattr(agent, quiet, lambda *args, **kwargs: None)
    agent._persist_llm_session = lambda session_id: None
    world.host.agent = agent
    return agent


def test_a_request_starts_when_the_session_s_run_ends_or_waits(play):
    async def scene(world):
        agent = _agent(world)
        world.chat("a"), world.chat("b")
        for session_id in ("a", "b"):
            agent._emit_run_state(session_id, "running")
            await world.click(session_id)
        assert world.started == []
        agent._emit_run_state("a", "idle")
        await asyncio.sleep(0.05)
        assert [spec.session_id for spec in world.started] == ["a"]
        # A run that waits for a long background task takes no turns.
        agent.waiting_runs["b"] = {"run": ["server"]}
        agent._emit_run_state("b", "running", waiting_on=["server"])
        await asyncio.sleep(0.05)
        assert [spec.session_id for spec in world.started] == ["a", "b"]

    play(scene)


def test_stop_ends_the_request_being_worked_and_no_other(play):
    async def scene(world):
        agent = _agent(world)
        world.chat("a")
        await world.click("a")
        await world.click("a", capability="next")
        await agent.request_run_stop("a")
        await asyncio.sleep(0.05)
        assert world.app.reports == [("tsk_1", "user_stopped")]
        assert _begun(world) == ["Tidy up", "Next"]
        # One that waits for an answer is not being worked.
        run = world.run_of("tsk_2")
        run["ask"], run["status"] = {"message": "Which day?"}, "input-required"
        await agent.request_run_stop("a")
        assert run["authority"].active

    play(scene)


def test_clearing_or_deleting_a_session_keeps_the_requests_that_wait(play):
    async def scene(world):
        agent = _agent(world)
        world.sessions.clear_session = lambda session_id: True
        world.chat("a")
        await world.click("a")
        await world.click("a", capability="next")
        await world.click("a", capability="last")
        assert await agent.clear_session("a")
        await asyncio.sleep(0.05)
        assert _begun(world) == ["Tidy up", "Next"]
        await agent.delete_session("a")
        await asyncio.sleep(0.05)
        assert [reason for _, reason in world.app.reports] == ["session_reset"] * 2
        assert (world.started[-1].session_id, _begun(world)[-1]) == (
            world.main.id,
            "Last",
        )

    play(scene)


def test_a_request_fails_with_the_run_that_was_halted(play):
    """The model cannot be reached: the request must not stay open, or it
    would hold up every later one of the app."""

    async def scene(world):
        agent = _agent(world)
        agent.event_stream_manager = SimpleNamespace(log=lambda *a, **k: None)
        agent.state_manager = SimpleNamespace(bump_event_stream=lambda: None)
        agent._classify_react_error = lambda error: (
            True,
            error,
            SimpleNamespace(message="No credits left"),
        )

        async def quiet(*args, **kwargs):
            pass

        agent._display_react_error = agent._finish_memory_run = quiet
        await world.routine("brief")
        await world.routine("tidy_up")
        assert _begun(world) == ["Brief"]
        run = world.run_of("tsk_1")

        async def react(trigger):
            agent._emit_run_state(world.main.id, "running")
            await agent._handle_react_error(RuntimeError("no"), world.main.id, {})

        turn = SimpleNamespace(
            source="framework_task", payload={"framework_task_key": run["key"]}
        )
        await world.bridge.run_turn(world.main.id, turn, react)
        await asyncio.sleep(0.05)
        assert world.app.reports == [("tsk_1", "run_ended_without_result")]
        assert _begun(world) == ["Brief", "Tidy up"]

    play(scene)


def test_an_app_that_moved_since_the_last_list_is_found(play, monkeypatch):
    async def scene(world):
        old = {**world.row, "port": 1}
        monkeypatch.setitem(framework._last_listed, framework.home(), [old])
        assert (await world.routine())["sessionId"] == world.main.id
        # Known where it is, it is not listed again: that takes seconds.
        monkeypatch.setitem(framework._last_listed, framework.home(), [world.row])
        monkeypatch.setattr(framework, "list_apps", None)
        assert (await world.routine())["sessionId"] == world.main.id

    play(scene)


def test_the_chat_says_which_app_asked_and_for_what(play):
    async def scene(world):
        agent = _agent(world)
        await world.routine("brief")
        said = []
        agent.ui_controller = SimpleNamespace(
            event_bus=SimpleNamespace(
                emit=lambda event: said.append(event.data["message"])
            )
        )
        spec = world.started[0]
        agent._announce_trigger(
            SimpleNamespace(source=spec.source.value, payload=spec.payload),
            world.main.id,
        )
        assert said == ["📩 Notes asked for: Brief"]

    play(scene)
