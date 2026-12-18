# -*- coding: utf-8 -*-
"""Memory processing runs in a memory session of its own.

Every path is pointed at tmp_path: no test reads or writes the real agent
file system, session queues or run record.
"""

import asyncio
import threading
import types

import pytest

import app.agent_base as agent_base
import app.memory.run_progress as run_progress
import app.memory.unprocessed_queue as queue
import app.ui_layer.settings.memory_settings as memory_settings
from agent_core.core.impl.event_stream.manager import UNPROCESSED_HEADER
from agent_core.core.session import Session, SessionType
from app.agent_base import AgentBase
from app.triggers.sources import TriggerSource


def _event(stamp: str, text: str) -> str:
    return f"[2026-12-17 {stamp}] [user message]: {text}\n"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    """Session queues, staging, run record and MEMORY.md under tmp_path."""
    sessions = tmp_path / "sessions"
    staging_dir = tmp_path / ".memory_staging"
    afs = tmp_path / "agent_file_system"
    sessions.mkdir()
    afs.mkdir()
    monkeypatch.setattr(queue, "AGENT_SESSIONS_ROOT", sessions)
    monkeypatch.setattr(queue, "MEMORY_STAGING_DIR", staging_dir)
    monkeypatch.setattr(queue, "STAGING_FILE", staging_dir / "EVENT_UNPROCESSED.md")
    monkeypatch.setattr(memory_settings, "MEMORY_STAGING_DIR", staging_dir)
    monkeypatch.setattr(memory_settings, "MEMORY_RUN_FILE", staging_dir / "run.json")
    monkeypatch.setattr(
        memory_settings, "MEMORY_LAST_RUN_FILE", staging_dir / "last_run.json"
    )
    monkeypatch.setattr(memory_settings, "AGENT_FILE_SYSTEM_PATH", afs)
    monkeypatch.setattr(run_progress, "MEMORY_STAGING_DIR", staging_dir)
    monkeypatch.setattr(run_progress, "RATES_FILE", staging_dir / "rates.json")
    (afs / "MEMORY.md").write_text("# Memory\n\n## Memory\n\n", encoding="utf-8")
    return types.SimpleNamespace(
        sessions=sessions, staging=staging_dir, afs=afs, tmp=tmp_path
    )


def _queue(paths, session_id: str, *events: str):
    path = paths.sessions / session_id / "EVENT_UNPROCESSED.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text(UNPROCESSED_HEADER + "".join(events), encoding="utf-8")
    return path


def _events_in(path) -> list:
    return queue._split_events(path.read_text(encoding="utf-8"))


def _process_all_staged():
    """What the memory-processor does: consumes the staged events."""
    queue.STAGING_FILE.write_text(UNPROCESSED_HEADER, encoding="utf-8")


# ─────────────────────────── queue cleanup ───────────────────────────


def test_events_added_during_the_run_stay_queued(paths):
    a = _queue(paths, "main", _event("10:00:00", "one"), _event("10:01:00", "two"))
    b = _queue(paths, "chat1", _event("10:00:30", "three"))
    lock = threading.Lock()

    count, staged = queue.build_staging(lock)
    assert count == 3
    # Main keeps chatting while the run works.
    with open(a, "a", encoding="utf-8") as f:
        f.write(_event("10:05:00", "said during the run"))
    _process_all_staged()

    queue.reconcile_sources(staged, lock)

    assert _events_in(a) == [_event("10:05:00", "said during the run")]
    assert _events_in(b) == []


def test_staged_events_not_processed_stay_queued(paths):
    a = _queue(paths, "main", _event("10:00:00", "one"), _event("10:01:00", "two"))
    lock = threading.Lock()
    _, staged = queue.build_staging(lock)
    # The processor consumed only the first event.
    queue.STAGING_FILE.write_text(
        UNPROCESSED_HEADER + _event("10:01:00", "two"), encoding="utf-8"
    )

    assert queue.staged_events_left() == 1
    queue.reconcile_sources(staged, lock)

    assert _events_in(a) == [_event("10:01:00", "two")]


def test_a_missing_staging_file_removes_nothing(paths):
    a = _queue(paths, "main", _event("10:00:00", "one"))
    lock = threading.Lock()
    _, staged = queue.build_staging(lock)
    queue.STAGING_FILE.unlink()

    assert queue.staged_events_left() is None
    queue.reconcile_sources(staged, lock)

    assert _events_in(a) == [_event("10:00:00", "one")]


def test_item_diff_counts_edits_as_updates():
    before = {"a": "t1", "b": "t2", "c": "t3"}
    after = {"a": "t1", "b2": "t2", "d": "t4"}
    assert memory_settings.diff_memory_items(before, after) == (1, 1, 1)


# ─────────────────────────── the agent side ───────────────────────────


class _Sessions:
    def __init__(self):
        self.sessions = {}
        self.created = []

    def create_session(self, session_type, title=""):
        session = Session(
            id=f"mem{len(self.created) + 1}", type=session_type, title=title
        )
        self.sessions[session.id] = session
        self.created.append(session)
        return session

    def get(self, session_id):
        return self.sessions.get(session_id)


class _Triggers:
    def __init__(self):
        self.specs = []

    async def emit(self, spec):
        self.specs.append(spec)


@pytest.fixture
def agent(paths, monkeypatch):
    monkeypatch.setattr(agent_base, "is_memory_enabled", lambda: True)
    monkeypatch.setattr(agent_base, "get_memory_max_items", lambda: 100)
    monkeypatch.setattr(agent_base, "get_memory_prune_target", lambda: 50)
    a = AgentBase.__new__(AgentBase)
    a._memory_run = None
    a.session_manager = _Sessions()
    a.trigger_service = _Triggers()
    a.event_stream_manager = types.SimpleNamespace(file_lock=threading.Lock())
    a.session_runtime = types.SimpleNamespace(is_session_active=lambda sid: False)
    a.ui_controller = None
    a.deleted = []
    a.judged = 0

    async def delete_session(session_id):
        a.deleted.append(session_id)
        a.session_manager.sessions.pop(session_id, None)
        return True

    async def judge(on_progress=None):
        a.judged += 1
        if on_progress is not None:
            on_progress(1, 1)

    a.delete_session = delete_session
    a._run_entity_judge_pipeline = judge
    return a


def _run(coro_fn):
    """Run an async body, then let the tasks it scheduled finish."""

    async def body():
        result = await coro_fn()
        await asyncio.sleep(0.05)
        return result

    return asyncio.run(body())


def test_a_run_starts_in_a_new_memory_session(agent, paths):
    _queue(paths, "main", _event("10:00:00", "one"))

    assert _run(lambda: agent.start_memory_run("manual")) == "started"

    (session,) = agent.session_manager.created
    assert session.type == SessionType.MEMORY
    (spec,) = agent.trigger_service.specs
    assert spec.session_id == session.id
    assert spec.source == TriggerSource.MEMORY
    assert spec.payload["workflow_skills"] == ["memory-processor"]
    record = memory_settings.read_memory_run(in_flight=True)
    assert record["state"] == "running"
    assert record["origin"] == "manual"
    assert record["eventsStaged"] == 1
    status = agent.memory_run_status()
    assert [(st["id"], st["state"]) for st in status["steps"]] == [
        ("review", "active"),
        ("cleanup", "skipped"),
        ("link", "pending"),
    ]
    assert status["step"] == 1 and status["stepCount"] == 3


def test_one_run_at_a_time(agent, paths):
    _queue(paths, "main", _event("10:00:00", "one"))
    _run(lambda: agent.start_memory_run("schedule"))

    assert _run(lambda: agent.start_memory_run("manual")) == "running"
    assert len(agent.session_manager.created) == 1
    assert len(agent.trigger_service.specs) == 1


def test_nothing_starts_when_there_is_nothing_to_do(agent, paths, monkeypatch):
    assert _run(lambda: agent.start_memory_run("manual")) == "empty"
    monkeypatch.setattr(agent_base, "is_memory_enabled", lambda: False)
    _queue(paths, "main", _event("10:00:00", "one"))
    assert _run(lambda: agent.start_memory_run("manual")) == "disabled"
    assert agent.session_manager.created == []
    assert agent.trigger_service.specs == []


def test_a_finished_run_settles_records_and_deletes_its_session(agent, paths):
    main = _queue(paths, "main", _event("10:00:00", "one"), _event("10:01:00", "two"))
    _run(lambda: agent.start_memory_run("schedule"))
    session = agent.session_manager.created[0]
    session.total_input_tokens, session.total_output_tokens = 1000, 200
    # The run distils both events into one item; Main keeps chatting.
    _process_all_staged()
    (paths.afs / "MEMORY.md").write_text(
        "# Memory\n\n## Memory\n\n[2026-12-17 10:00:00] [fact] User likes tea\n",
        encoding="utf-8",
    )
    with open(main, "a", encoding="utf-8") as f:
        f.write(_event("10:05:00", "later"))

    _run(lambda: agent._finish_memory_run(session.id, "completed"))

    assert agent._memory_run is None
    assert agent.deleted == [session.id]
    assert agent.judged == 1
    assert _events_in(main) == [_event("10:05:00", "later")]
    assert not queue.STAGING_FILE.exists()
    assert memory_settings.read_memory_run(in_flight=True) is None
    record = memory_settings.read_memory_run()
    assert record["state"] == "completed"
    assert record["eventsProcessed"] == 2
    assert (record["itemsAdded"], record["itemsUpdated"], record["itemsRemoved"]) == (
        1,
        0,
        0,
    )
    assert record["tokens"] == 1200
    assert record["endedAt"]


def test_a_failed_run_keeps_its_events_and_records_the_error(agent, paths):
    main = _queue(paths, "main", _event("10:00:00", "one"))
    _run(lambda: agent.start_memory_run("schedule"))
    session_id = agent.session_manager.created[0].id

    _run(lambda: agent._finish_memory_run(session_id, "failed", error="No credits"))

    assert agent.deleted == [session_id]
    assert agent.judged == 0
    assert _events_in(main) == [_event("10:00:00", "one")]
    record = memory_settings.read_memory_run()
    assert (record["state"], record["error"], record["eventsProcessed"]) == (
        "failed",
        "No credits",
        0,
    )


def test_other_sessions_ending_leave_the_run_alone(agent, paths):
    _queue(paths, "main", _event("10:00:00", "one"))
    _run(lambda: agent.start_memory_run("schedule"))

    _run(lambda: agent._finish_memory_run("main", "completed"))
    _run(lambda: agent._finish_memory_run("chat1", "stopped"))

    assert agent._memory_run is not None
    assert agent.deleted == []


def test_a_run_the_last_process_left_is_cleared_at_boot(agent, paths):
    leftover = Session(id="old", type=SessionType.MEMORY)
    chat = Session(id="chat1", type=SessionType.CHAT)
    agent.session_manager.sessions = {"old": leftover, "chat1": chat}
    memory_settings.write_memory_run({"state": "running", "origin": "schedule"})

    _run(agent._clear_leftover_memory_sessions)

    assert agent.deleted == ["old"]
    assert memory_settings.read_memory_run(in_flight=True) is None
    assert memory_settings.read_memory_run()["state"] == "interrupted"


def test_memory_session_errors_never_become_chat_bubbles(agent):
    agent.session_manager.sessions["mem9"] = Session(id="mem9", type=SessionType.MEMORY)

    class _NoChat:
        @property
        def active_adapter(self):
            raise AssertionError("a memory session error reached the chat")

    agent.ui_controller = _NoChat()
    info = types.SimpleNamespace(message="Rate limited")
    _run(lambda: agent._display_react_error("mem9", info, critical=True))


# ─────────────────────────── never in the sidebar ───────────────────────────


def test_memory_sessions_are_not_listed():
    from agent_core.core.impl.session.manager import SessionManager

    manager = SessionManager.__new__(SessionManager)
    manager.sessions = {
        "main": Session(id="main", type=SessionType.MAIN),
        "chat1": Session(id="chat1", type=SessionType.CHAT),
        "mem1": Session(id="mem1", type=SessionType.MEMORY),
    }
    listed = {s.id for s in manager.list_sessions(include_archived=True)}
    assert listed == {"main", "chat1"}


def test_memory_session_updates_are_not_broadcast():
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    sessions = {
        "mem1": Session(id="mem1", type=SessionType.MEMORY),
        "chat1": Session(id="chat1", type=SessionType.CHAT),
    }
    adapter = BrowserAdapter.__new__(BrowserAdapter)
    adapter._controller = types.SimpleNamespace(
        agent=types.SimpleNamespace(
            session_manager=types.SimpleNamespace(get=sessions.get)
        )
    )
    sent = []

    async def broadcast(message):
        sent.append(message)

    adapter._broadcast = broadcast
    adapter._session_info = lambda s: {"id": s.id}

    asyncio.run(adapter.broadcast_session_updated("mem1"))
    asyncio.run(adapter.broadcast_session_updated("chat1"))

    assert [m["data"]["session"]["id"] for m in sent] == ["chat1"]


# ─────────────────────────── with the real session loop ───────────────────────────


def _real_runtime(agent, tmp_path, react):
    """The real session loop and durable trigger store (on tmp_path), with the
    agent's delete path: settle the session's rows and tear down its lane."""
    from app.triggers import TriggerService
    from app.triggers.runtime import SessionRuntimeManager
    from app.triggers.store import TriggerStore

    runtime = SessionRuntimeManager(react)
    store = TriggerStore(db_path=str(tmp_path / "triggers.db"))
    agent.trigger_service = TriggerService(store, runtime)
    agent.session_runtime = runtime

    async def delete_session(session_id):
        await agent.trigger_service.cancel_sessions([session_id])
        agent.deleted.append(session_id)
        return True

    agent.delete_session = delete_session
    return runtime, store


async def _until(predicate, seconds=5.0):
    for _ in range(int(seconds / 0.02)):
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("timed out")


def test_the_session_goes_after_its_last_turn_settles(agent, paths, tmp_path):
    turns = []

    async def react(trigger):
        # The run's last turn ends it (_finalize_turn -> _on_run_end).
        turns.append(trigger.session_id)
        _process_all_staged()
        await agent._finish_memory_run(trigger.session_id, "completed")

    async def scenario():
        runtime, store = _real_runtime(agent, tmp_path, react)
        await runtime.start()
        try:
            _queue(paths, "main", _event("10:00:00", "one"))
            assert await agent.start_memory_run("manual") == "started"
            sid = agent.session_manager.created[0].id
            await _until(lambda: sid not in runtime._loops)
            assert turns == [sid]
            assert agent.deleted == [sid]
            row = store.get(1)
            assert (row["session_id"], row["status"], row["resolution"]) == (
                sid,
                "DONE",
                "completed",
            )
        finally:
            await runtime.stop()

    asyncio.run(scenario())
    assert memory_settings.read_memory_run()["state"] == "completed"


def test_a_stopped_run_settles_from_inside_its_own_loop(agent, paths, tmp_path):
    async def scenario():
        running = asyncio.Event()

        async def react(trigger):
            running.set()
            await asyncio.Event().wait()

        runtime, store = _real_runtime(agent, tmp_path, react)
        # The stop finalizer runs inside the session's own loop task.
        runtime.set_stop_finalizer(lambda sid: agent._finish_memory_run(sid, "stopped"))
        await runtime.start()
        try:
            main = _queue(paths, "main", _event("10:00:00", "one"))
            await agent.start_memory_run("manual")
            sid = agent.session_manager.created[0].id
            await asyncio.wait_for(running.wait(), 5)
            assert await runtime.request_stop(sid) is True
            await _until(lambda: sid not in runtime._loops)
            assert agent.deleted == [sid]
            assert _events_in(main) == [_event("10:00:00", "one")]
        finally:
            await runtime.stop()

    asyncio.run(scenario())
    assert memory_settings.read_memory_run()["state"] == "stopped"


# ─────────────────────────── progress and time left ───────────────────────────


def _progress(events=40, lines=200, pruning=False, items=10, target=5):
    return run_progress.new_progress(events, lines, pruning, items, target, now=1000.0)


def test_a_first_run_estimates_once_real_work_is_counted(paths):
    p = _progress(events=40, lines=200)
    status = run_progress.status(p, {}, now=1030.0)
    assert status["remainingSeconds"] is None  # nothing to estimate from yet
    assert status["progress"] == 0

    # The first batch of messages is saved: 10 of 40 after 60 seconds.
    run_progress.observe(p, left=30, items=12, added=2, now=1060.0)
    status = run_progress.status(p, {}, now=1060.0)
    review = status["steps"][0]
    assert (review["state"], review["done"], review["total"]) == ("active", 10, 40)
    # 60 s per 10 messages: about 180 s for the other 30.
    assert status["remainingSeconds"] == 180
    assert status["slow"] is False


def test_history_moves_the_bar_but_never_past_the_next_batch(paths):
    p = _progress(events=40, lines=200)  # a batch is 50 of 200 lines
    rates = {"review": 3.0, "link_seconds": 20.0}  # 120 s of review expected

    # 100 s in, nothing counted yet: time says 83%, the bar stops at one batch.
    status = run_progress.status(p, rates, now=1100.0)
    review_share = 120 / (120 + 20)
    assert status["progress"] == pytest.approx(0.25 * review_share, abs=1e-3)
    assert status["remainingSeconds"] == round(120 * 0.75 + 20)

    # Well past the estimate: the label says so.
    assert run_progress.status(p, rates, now=1200.0)["slow"] is True


def test_the_cleanup_counts_down_from_the_fullest_memory(paths):
    p = _progress(events=10, lines=20, pruning=True, items=200, target=135)
    run_progress.observe(p, left=0, items=204, added=4, now=1050.0)
    steps = {st["id"]: st for st in run_progress.status(p, {}, now=1050.0)["steps"]}
    assert steps["review"]["state"] == "done" and steps["review"]["result"] == 4
    assert steps["cleanup"]["state"] == "active"
    assert steps["cleanup"]["total"] == 69  # 204 down to about 135

    run_progress.observe(p, left=0, items=180, added=4, now=1080.0)
    cleanup = run_progress.status(p, {}, now=1080.0)["steps"][1]
    assert (cleanup["done"], cleanup["total"]) == (24, 69)


def test_completed_runs_teach_the_estimates(paths):
    p = _progress(events=40, lines=200)
    run_progress.observe(p, left=0, items=12, added=2, now=1080.0)
    run_progress.end_agent_steps(p, added=2, removed=0, now=1080.0)
    run_progress.start_link(p, 1080.0)
    run_progress.link_progress(p, 5, 5)
    run_progress.end_link(p, 1090.0)

    run_progress.learn_rates(p)
    assert run_progress.read_rates() == {
        "review": 2.0,
        "link_seconds": 10.0,
        "link": 2.0,
    }

    # The next run moves halfway toward its own times.
    p = _progress(events=10, lines=50)
    run_progress.observe(p, left=0, items=12, added=2, now=1040.0)
    run_progress.end_agent_steps(p, added=2, removed=0, now=1040.0)
    run_progress.start_link(p, 1040.0)
    run_progress.end_link(p, 1040.0)
    run_progress.learn_rates(p)
    assert run_progress.read_rates()["review"] == pytest.approx(3.0)


def test_a_run_ends_only_after_linking(agent, paths):
    main = _queue(paths, "main", _event("10:00:00", "one"))
    _run(lambda: agent.start_memory_run("manual"))
    session_id = agent.session_manager.created[0].id

    async def body():
        gate = asyncio.Event()

        async def slow_judge(on_progress=None):
            on_progress(0, 3)
            await gate.wait()

        agent._run_entity_judge_pipeline = slow_judge
        _process_all_staged()
        await agent._finish_memory_run(session_id, "completed")
        await asyncio.sleep(0.01)
        status = agent.memory_run_status()
        assert [st["state"] for st in status["steps"]] == ["done", "skipped", "active"]
        assert status["steps"][2]["total"] == 3
        # A new run waits for this one, linking included.
        assert await agent.start_memory_run("manual") == "running"
        gate.set()
        await asyncio.sleep(0.01)
        assert agent.memory_run_status() is None

    asyncio.run(body())
    assert _events_in(main) == []
    assert memory_settings.read_memory_run()["state"] == "completed"


def test_stop_during_linking_records_a_stopped_run(agent, paths):
    _queue(paths, "main", _event("10:00:00", "one"))
    _run(lambda: agent.start_memory_run("manual"))
    session_id = agent.session_manager.created[0].id

    async def body():
        async def endless_judge(on_progress=None):
            await asyncio.Event().wait()

        agent._run_entity_judge_pipeline = endless_judge
        _process_all_staged()
        await agent._finish_memory_run(session_id, "completed")
        await asyncio.sleep(0.01)
        assert await agent.stop_memory_run() is True
        await asyncio.sleep(0.01)

    asyncio.run(body())
    assert agent._memory_run is None
    assert memory_settings.read_memory_run()["state"] == "stopped"


def test_stop_while_the_agent_works_stops_its_session(agent, paths):
    main = _queue(paths, "main", _event("10:00:00", "one"))
    _run(lambda: agent.start_memory_run("manual"))
    session_id = agent.session_manager.created[0].id
    stopped = []

    async def request_run_stop(sid, **_):
        stopped.append(sid)
        # The runtime settles the cancelled turn through _on_run_stopped.
        await agent._finish_memory_run(sid, "stopped")
        return True

    agent.request_run_stop = request_run_stop
    assert _run(agent.stop_memory_run) is True
    assert stopped == [session_id]
    assert agent.deleted == [session_id]
    assert _events_in(main) == [_event("10:00:00", "one")]
    assert memory_settings.read_memory_run()["state"] == "stopped"
    assert _run(agent.stop_memory_run) is False
