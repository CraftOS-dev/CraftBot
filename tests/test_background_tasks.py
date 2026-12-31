# -*- coding: utf-8 -*-
"""Background tasks: action calls that keep running after their turn.

Covers agent_core/core/impl/action/background.py and its seams:
ActionManager (handle now, action_end later, stops, limits), the registry
and the model-facing schema, the fold rule that keeps a running task's
handle, the UI transformer, the trigger layer, and AgentBase's run that
waits for its tasks (park, resume, stop, restart recovery).
"""

from __future__ import annotations

import asyncio
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_core.core.action.action import (
    BACKGROUND_INPUT_SCHEMA,
    Action,
    BackgroundMode,
)
from agent_core.core.event_stream.event import ActionStatus, EventType
from agent_core.core.impl.action import background as bg
from agent_core.core.impl.action.manager import ActionManager


# ───────────────────────────── fixtures ─────────────────────────────

# Action code is exec'd from source, so what a test needs to share with it
# lives in a module the code imports.
support = types.ModuleType("bgtest_support")
support.gates = {}
support.threads = {}
sys.modules["bgtest_support"] = support


SLOW_ASYNC = """
async def slow(input_data):
    import bgtest_support
    await bgtest_support.gates[input_data["gate"]].wait()
    return {"status": "success", "value": input_data["gate"]}
"""

FAILING = """
def failing(input_data):
    return {"status": "error", "error": "it broke"}
"""

SYNC_THREAD = """
def where(input_data):
    import threading
    import bgtest_support
    bgtest_support.threads[input_data["key"]] = threading.current_thread().name
    return {"status": "success"}
"""

NOTIFYING = """
async def chatty(input_data):
    import asyncio
    import bgtest_support
    from agent_core.core.impl.action.background import current_task
    task = current_task()
    task.notify("first")
    task.notify("second")
    task.progress("halfway")
    await bgtest_support.gates[input_data["gate"]].wait()
    return {"status": "success"}
"""


def _action(code, name="probe", mode=BackgroundMode.OPTIONAL):
    return Action(
        name=name,
        description="probe",
        action_type="atomic",
        code=code,
        execution_mode="internal",
        background=mode.value,
    )


class _Events:
    """An event stream manager that records what is logged."""

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.logged = []

    def log(self, kind, message, severity="INFO", **kw):
        self.logged.append({"kind": kind, "message": message, **kw})
        return len(self.logged) - 1

    def has_stream(self, session_id):
        return True

    def get_stream_by_id(self, session_id):
        return SimpleNamespace(temp_dir=self.workspace / session_id)

    def of(self, event_type, action_id=None):
        return [
            e
            for e in self.logged
            if e.get("event_type") is event_type
            and (action_id is None or e.get("action_id") == action_id)
        ]


@pytest.fixture
def settings(monkeypatch):
    """Background settings for a test: overrides, else the shipped ones."""
    from agent_core.core.impl.settings.manager import DEFAULT_SETTINGS

    overrides = {}

    def setting(key):
        if key in overrides:
            return overrides[key]
        return DEFAULT_SETTINGS["background_tasks"][key]

    monkeypatch.setattr(bg, "setting", setting)
    return overrides


@pytest.fixture
def harness(tmp_path, settings):
    events = _Events(tmp_path)
    manager = ActionManager(
        action_library=Mock(),
        llm_interface=Mock(),
        db_interface=Mock(),
        event_stream_manager=events,
        context_engine=Mock(),
        state_manager=Mock(),
    )
    notified = []

    async def notifier(task, event):
        notified.append((task.id, event))

    manager.background.configure(notifier=notifier)
    support.gates.clear()
    support.threads.clear()
    return SimpleNamespace(manager=manager, events=events, notified=notified)


async def _run(manager, action, **params):
    return await manager.execute_action(
        action,
        context="",
        event_stream="",
        session_id="s1",
        input_data=dict(params),
    )


async def _settle(task, timeout=5.0):
    assert await task.wait(timeout), f"task {task.id} did not end"
    # The end's bookkeeping finishes right after the task is marked ended.
    for _ in range(50):
        if task.asyncio_task is None or task.asyncio_task.done():
            break
        await asyncio.sleep(0.02)


# ───────────────────────────── ActionManager ─────────────────────────────


def test_an_optional_action_runs_in_its_turn_unless_asked(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        support.gates["g"].set()
        out = await _run(harness.manager, _action(SLOW_ASYNC), gate="g")
        assert out == {"status": "success", "value": "g"}
        ends = harness.events.of(EventType.ACTION_END)
        assert ends and ends[-1]["action_status"] == ActionStatus.COMPLETED.value
        assert not harness.events.of(EventType.ACTION_BACKGROUND)

    asyncio.run(scenario())


def test_a_background_call_returns_its_handle_and_ends_later(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        out = await _run(
            harness.manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        assert out["status"] == "running_in_background"
        task = harness.manager.background.get("s1", out["task_id"])
        assert task is not None and task.running and task.wait_for_result
        # The handle takes the action_end's place in the turn.
        handles = harness.events.of(EventType.ACTION_BACKGROUND)
        assert handles and handles[0]["action_output"]["task_id"] == task.id
        assert not harness.events.of(EventType.ACTION_END)
        # Still in flight: the UI's end-of-run reconciliation leaves its row.
        assert task.run_id in harness.manager.inflight_ids("s1")

        support.gates["g"].set()
        await _settle(task)
        end = harness.events.of(EventType.ACTION_END, task.run_id)[-1]
        assert end["action_status"] == ActionStatus.COMPLETED.value
        assert f"Background task {task.id}" in end["message"]
        # The end names its task: its notification finds it without the
        # registry (after a restart).
        assert end["action_output"]["task_id"] == task.id
        assert task.run_id not in harness.manager.inflight_ids("s1")
        # A natural end notifies the session.
        await asyncio.sleep(0.05)
        assert harness.notified == [(task.id, bg.ENDED)]

    asyncio.run(scenario())


def test_the_run_waits_for_a_background_call_unless_the_call_says(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        manager = harness.manager
        server = _action(SLOW_ASYNC)
        out = await _run(
            manager, server, gate="g", run_in_background=True, wait_for_result=False
        )
        assert out["wait_for_result"] is False
        out = await _run(manager, server, gate="g", run_in_background=True)
        assert out["wait_for_result"] is True
        waited = [t.id for t in manager.background.running("s1") if t.wait_for_result]
        assert waited == [out["task_id"]]
        support.gates["g"].set()
        for task in manager.background.running("s1"):
            await _settle(task)

    asyncio.run(scenario())


def test_a_failed_task_ends_failed_and_notifies(harness):
    async def scenario():
        out = await _run(harness.manager, _action(FAILING), run_in_background=True)
        task = harness.manager.background.get("s1", out["task_id"])
        await _settle(task)
        assert task.state == ActionStatus.FAILED.value
        end = harness.events.of(EventType.ACTION_END, task.run_id)[-1]
        assert end["action_status"] == ActionStatus.FAILED.value
        await asyncio.sleep(0.05)
        assert harness.notified == [(task.id, bg.ENDED)]

    asyncio.run(scenario())


def test_a_sync_task_body_runs_on_the_background_pool(harness):
    async def scenario():
        out = await _run(
            harness.manager, _action(SYNC_THREAD), key="k", run_in_background=True
        )
        task = harness.manager.background.get("s1", out["task_id"])
        await _settle(task)
        # Never one of the threads foreground actions run on.
        assert support.threads["k"].startswith("background-task")

    asyncio.run(scenario())


def test_a_stopped_task_ends_stopped_without_notifying(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        out = await _run(
            harness.manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        task = harness.manager.background.get("s1", out["task_id"])
        assert await harness.manager.background.stop(task, bg.StopReason.AGENT)
        await _settle(task)
        assert task.state == ActionStatus.STOPPED.value
        end = harness.events.of(EventType.ACTION_END, task.run_id)[-1]
        assert end["action_status"] == ActionStatus.STOPPED.value
        assert "stopped with task_stop" in end["message"]
        await asyncio.sleep(0.05)
        # Whoever stopped it knows; its action_end is in the stream.
        assert harness.notified == []
        # Stopping an ended task is a no-op.
        assert not await harness.manager.background.stop(task, bg.StopReason.AGENT)

    asyncio.run(scenario())


def test_the_users_stop_of_a_waited_for_task_notifies_its_run(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        manager = harness.manager
        waited = await _run(
            manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        server = await _run(
            manager,
            _action(SLOW_ASYNC),
            gate="g",
            run_in_background=True,
            wait_for_result=False,
        )
        for out in (waited, server):
            task = manager.background.get("s1", out["task_id"])
            assert await manager.background.stop(task, bg.StopReason.USER)
            await _settle(task)
            assert task.state == ActionStatus.STOPPED.value
        await asyncio.sleep(0.05)
        # The run waiting for the first would otherwise wait on nothing; it
        # does not wait for the second.
        assert harness.notified == [(waited["task_id"], bg.ENDED)]

    asyncio.run(scenario())


def test_a_body_that_cannot_unwind_is_ended_and_sealed(harness, settings):
    settings["stop_grace_seconds"] = 0.2
    stuck = """
def stuck(input_data):
    import time
    import bgtest_support
    bgtest_support.threads["release"].wait(10)
    from agent_core.core.impl.action.background import current_task
    current_task().write_output("late output")
    return {"status": "success"}
"""

    async def scenario():
        release = threading.Event()
        support.threads["release"] = release
        out = await _run(harness.manager, _action(stuck), run_in_background=True)
        task = harness.manager.background.get("s1", out["task_id"])
        await asyncio.sleep(0.1)
        await harness.manager.background.stop(task, bg.StopReason.USER)
        # Ended now, though its thread still runs.
        assert task.state == ActionStatus.STOPPED.value
        assert len(harness.events.of(EventType.ACTION_END, task.run_id)) == 1
        release.set()
        await asyncio.sleep(0.5)
        # The thread finished later: no second end, and its output dropped.
        assert len(harness.events.of(EventType.ACTION_END, task.run_id)) == 1
        assert not task.output_path.exists() or "late output" not in (
            task.output_path.read_text(encoding="utf-8")
        )

    asyncio.run(scenario())


def test_a_task_runs_until_it_ends_past_its_actions_timeout(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        action = _action(SLOW_ASYNC)
        action.timeout = 0.3
        out = await _run(harness.manager, action, gate="g", run_in_background=True)
        task = harness.manager.background.get("s1", out["task_id"])
        await asyncio.sleep(0.6)
        assert task.running
        support.gates["g"].set()
        await _settle(task)
        assert task.state == ActionStatus.COMPLETED.value
        await asyncio.sleep(0.05)
        assert harness.notified == [(task.id, bg.ENDED)]

    asyncio.run(scenario())


def test_notes_are_logged_together_and_notify_once(harness, settings):
    # Wide enough that a slow machine's 0.1 s sleeps stay inside it.
    settings["notify_interval_seconds"] = 1.5
    progress = []

    async def scenario():
        harness.manager.background.add_listener(
            lambda event, task: progress.append((event, task.detail))
        )
        support.gates["g"] = asyncio.Event()
        out = await _run(
            harness.manager, _action(NOTIFYING), gate="g", run_in_background=True
        )
        task = harness.manager.background.get("s1", out["task_id"])
        await asyncio.sleep(0.1)
        notes = harness.events.of(EventType.TASK_NOTIFICATION, task.run_id)
        # Notes sent together go together: one event, one notification.
        assert [n["display_message"] for n in notes] == ["first\nsecond"]
        assert harness.notified == [(task.id, bg.NOTIFIED)]
        # A later note within the interval waits for it, then goes.
        task.notify("third")
        await asyncio.sleep(0.1)
        assert len(harness.events.of(EventType.TASK_NOTIFICATION, task.run_id)) == 1
        for _ in range(100):
            if len(harness.notified) > 1:
                break
            await asyncio.sleep(0.05)
        notes = harness.events.of(EventType.TASK_NOTIFICATION, task.run_id)
        assert [n["display_message"] for n in notes] == ["first\nsecond", "third"]
        assert harness.notified == [(task.id, bg.NOTIFIED), (task.id, bg.NOTIFIED)]
        assert (bg.PROGRESS, "halfway") in progress
        support.gates["g"].set()
        await _settle(task)

    asyncio.run(scenario())


def test_the_limits_refuse_a_task_with_a_failed_action_end(harness, settings):
    settings["max_per_session"] = 1

    async def scenario():
        support.gates["g"] = asyncio.Event()
        first = await _run(
            harness.manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        second = await _run(
            harness.manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        assert second["status"] == "error"
        assert "limit is 1" in second["error"]
        assert harness.events.of(EventType.ACTION_END)[-1]["action_status"] == (
            ActionStatus.FAILED.value
        )
        support.gates["g"].set()
        await _settle(harness.manager.background.get("s1", first["task_id"]))

    asyncio.run(scenario())


def test_a_call_made_for_no_session_runs_in_its_turn(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        support.gates["g"].set()
        out = await harness.manager.execute_action(
            _action(SLOW_ASYNC),
            context="",
            event_stream="",
            session_id=None,
            input_data={"gate": "g", "run_in_background": True},
        )
        # No session to notify of its end: no task.
        assert out == {"status": "success", "value": "g"}
        assert not harness.manager.background.running()

    asyncio.run(scenario())


def test_a_sub_agents_call_may_go_on_in_the_background(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        out = await harness.manager.execute_action(
            _action(SLOW_ASYNC),
            context="",
            event_stream="",
            session_id="sub_1234",
            input_data={"gate": "g", "run_in_background": True},
        )
        assert out["status"] == "running_in_background"
        task = harness.manager.background.get("sub_1234", out["task_id"])
        assert task is not None and task.running
        support.gates["g"].set()
        await _settle(task)

    asyncio.run(scenario())


def test_a_foreground_cancel_is_recorded_as_stopped(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        run = asyncio.ensure_future(
            _run(
                harness.manager,
                _action(SLOW_ASYNC, mode=BackgroundMode.NEVER),
                gate="g",
            )
        )
        await asyncio.sleep(0.1)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        end = harness.events.of(EventType.ACTION_END)[-1]
        assert end["action_status"] == ActionStatus.STOPPED.value

    asyncio.run(scenario())


def test_stop_session_stops_only_the_waited_for_tasks_when_asked(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        manager = harness.manager
        waited = await _run(
            manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        server = await _run(
            manager,
            _action(SLOW_ASYNC),
            gate="g",
            run_in_background=True,
            wait_for_result=False,
        )
        stopped = await manager.background.stop_session(
            "s1", bg.StopReason.RUN_STOPPED, waiting_only=True
        )
        assert [t.id for t in stopped] == [waited["task_id"]]
        assert manager.background.get("s1", server["task_id"]).running
        await manager.background.stop_session("s1", bg.StopReason.SESSION_RESET)
        assert not manager.background.running("s1")

    asyncio.run(scenario())


def test_shutdown_does_not_log_the_ends(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        out = await _run(
            harness.manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        task = harness.manager.background.get("s1", out["task_id"])
        await harness.manager.background.shutdown()
        assert not task.running
        # The next boot records it as interrupted (AgentBase).
        assert not harness.events.of(EventType.ACTION_END, task.run_id)
        assert harness.notified == []

    asyncio.run(scenario())


def test_task_lookup_is_scoped_to_the_session(harness):
    async def scenario():
        support.gates["g"] = asyncio.Event()
        out = await _run(
            harness.manager, _action(SLOW_ASYNC), gate="g", run_in_background=True
        )
        background = harness.manager.background
        task = background.get("s1", out["task_id"])
        assert background.get("s1", task.run_id) is task
        assert background.get("other", out["task_id"]) is None
        support.gates["g"].set()
        await _settle(task)

    asyncio.run(scenario())


# ───────────────────────────── child processes ─────────────────────────────


READS_INPUT = (
    "import sys\n"
    "print('ready', flush=True)\n"
    "for line in sys.stdin:\n"
    "    print('got ' + line.strip(), flush=True)\n"
    "print('done', flush=True)\n"
)


def _task(tmp_path):
    tasks = bg.BackgroundTasks()
    task = tasks.create(
        run_id="r1",
        session_id="s1",
        action_name="run_shell",
        wait_for_result=True,
        output_dir=tmp_path / "tasks",
        carry={},
    )
    return tasks, task


def test_run_process_streams_output_and_gives_no_input(tmp_path, settings):
    import subprocess

    async def scenario():
        tasks, task = _task(tmp_path)
        process = subprocess.Popen(
            [sys.executable, "-u", "-c", READS_INPUT],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
        )
        # A message goes nowhere: the command reads end-of-file at once.
        task.send("hello")
        outcome = await asyncio.wait_for(
            asyncio.to_thread(bg.run_process, task, process), 20
        )
        assert outcome["return_code"] == 0 and not outcome["stopped"]
        assert "got" not in outcome["stdout"]
        text, skipped = await asyncio.to_thread(task.read_new_output, 10_000)
        assert "ready" in text and "done" in text and skipped == 0
        # A second read returns only what is new.
        assert await asyncio.to_thread(task.read_new_output, 10_000) == ("", 0)
        await tasks.shutdown()

    asyncio.run(scenario())


def test_a_stop_kills_the_process_run_process_drives(tmp_path, settings):
    import subprocess

    async def scenario():
        tasks, task = _task(tmp_path)
        process = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                "import time\nprint('up', flush=True)\ntime.sleep(60)",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
        )
        driving = asyncio.ensure_future(
            asyncio.to_thread(bg.run_process, task, process)
        )
        await asyncio.sleep(0.5)
        await tasks.stop(task, bg.StopReason.USER)
        outcome = await asyncio.wait_for(driving, 20)
        assert outcome["stopped"] is True
        assert process.poll() is not None
        await tasks.shutdown()

    asyncio.run(scenario())


def test_the_host_owns_a_tasks_process_while_it_runs(tmp_path, settings):
    import subprocess

    async def scenario():
        tasks, task = _task(tmp_path)
        owned = []
        tasks.configure(
            own_process=lambda t, pid, running: owned.append((t.id, pid, running))
        )
        process = subprocess.Popen(
            [sys.executable, "-c", "print('hi')"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        await asyncio.to_thread(bg.run_process, task, process)
        assert owned == [(task.id, process.pid, True), (task.id, process.pid, False)]
        await tasks.shutdown()

    asyncio.run(scenario())


# ───────────────────────────── commands that outlast their turn ─────────────────────────────

COMMAND = """
def command(input_data):
    import subprocess, sys
    from agent_core.core.impl.action.background import current_task, run_process
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", input_data["code"]],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        start_new_session=True,
    )
    outcome = run_process(current_task(), process, timeout=input_data.get("timeout"))
    ended_well = outcome["return_code"] == 0
    return {"status": "success" if ended_well else "error", **outcome}
"""
UNTIL_FILE = (
    "import os, time\nprint('up')\n"
    "while not os.path.exists({!r}): time.sleep(0.02)\nprint('done')"
)


@pytest.fixture
def commands(harness, monkeypatch):
    from agent_core.core.impl.action import manager as manager_module

    monkeypatch.setattr(manager_module, "BACKGROUND_AFTER_S", 1.0)
    return harness


def test_a_command_that_ends_in_its_turn_is_an_ordinary_run(commands, tmp_path):
    async def scenario():
        out = await _run(
            commands.manager, _action(COMMAND), code="print('x' * 9000)"
        )
        assert out["status"] == "success" and out["stdout"] == "x" * 9000
        end = commands.events.of(EventType.ACTION_END)[-1]
        assert end["message"].startswith("Action probe completed with output")
        assert not commands.events.of(EventType.ACTION_BACKGROUND)
        assert not commands.manager.background.tasks("s1") and not commands.notified
        assert not (tmp_path / "s1").exists()

    asyncio.run(scenario())


def test_a_command_that_outlasts_its_turn_goes_on_in_the_background(commands, tmp_path):
    async def scenario():
        go = tmp_path / "go"
        code = UNTIL_FILE.format(str(go))
        out = await _run(commands.manager, _action(COMMAND), code=code)
        assert out["status"] == "running_in_background" and out["wait_for_result"]
        task = commands.manager.background.get("s1", out["task_id"])
        # What it wrote in its turn is in the task's output.
        text, _ = await asyncio.to_thread(task.read_new_output, 1000)
        assert text == "up\n"
        assert not commands.events.of(EventType.ACTION_END)
        go.touch()
        await _settle(task)
        assert task.result["stdout"] == "up\ndone"
        assert len(commands.events.of(EventType.ACTION_END)) == 1
        await asyncio.sleep(0.05)
        assert commands.notified == [(task.id, bg.ENDED)]

    asyncio.run(scenario())


def test_only_its_own_timeout_ends_a_command_in_the_background(
    commands, tmp_path, monkeypatch
):
    monkeypatch.setattr(bg, "IN_TURN_TIMEOUT_S", 1.5)

    async def scenario():
        code = UNTIL_FILE.format(str(tmp_path / "never"))
        run = _action(COMMAND)
        limited, free = await asyncio.gather(
            _run(commands.manager, run, code=code, timeout=2),
            _run(commands.manager, run, code=code),
        )
        tasks = commands.manager.background
        limited = tasks.get("s1", limited["task_id"])
        await _settle(limited)
        assert limited.result["timed_out"] == 2
        await asyncio.sleep(0.5)
        free = tasks.get("s1", free["task_id"])
        assert free.running
        await tasks.stop(free, bg.StopReason.AGENT)

    asyncio.run(scenario())


def test_a_command_waits_in_its_turn_while_the_background_is_full(
    commands, tmp_path, settings
):
    settings["max_per_session"] = 1

    async def scenario():
        go = tmp_path / "go"
        run, tasks = _action(COMMAND), commands.manager.background
        code = UNTIL_FILE.format(str(go))
        first = await _run(commands.manager, run, code=code)
        second = asyncio.ensure_future(_run(commands.manager, run, code=code))
        await asyncio.sleep(1.5)
        assert not second.done() and len(tasks.running("s1")) == 1
        await tasks.stop(tasks.get("s1", first["task_id"]), bg.StopReason.AGENT)
        # The place that came free is its own.
        assert (await second)["status"] == "running_in_background"
        go.touch()
        await _settle(tasks.running("s1")[0])

    asyncio.run(scenario())


def test_a_stop_ends_a_command_in_its_turn(commands, tmp_path):
    async def scenario():
        pid = tmp_path / "pid"
        code = (
            f"import os, time\nopen({str(pid)!r}, 'w').write(str(os.getpid()))\n"
            "time.sleep(60)"
        )
        run = asyncio.ensure_future(
            _run(commands.manager, _action(COMMAND), code=code)
        )
        while not (pid.exists() and pid.read_text()):
            await asyncio.sleep(0.02)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        import psutil

        assert not psutil.pid_exists(int(pid.read_text()))
        end = commands.events.of(EventType.ACTION_END)[-1]
        assert end["action_status"] == ActionStatus.STOPPED.value
        assert not commands.manager.inflight_ids("s1")

    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX sessions")
def test_what_a_command_leaves_running_does_not_hold_it(commands, tmp_path):
    async def scenario():
        go = tmp_path / "go"
        code = (
            "import subprocess, sys\nprint('started')\n"
            f"subprocess.Popen([sys.executable, '-c', {UNTIL_FILE.format(str(go))!r}],"
            " start_new_session=True)"
        )
        out = await _run(commands.manager, _action(COMMAND), code=code)
        task = commands.manager.background.get("s1", out["task_id"])
        await _settle(task, 8)
        assert task.result["status"] == "success"
        assert "started" in task.result["stdout"]
        go.touch()

    asyncio.run(scenario())


# ───────────────────────────── registry and schema ─────────────────────────────


def test_an_irreversible_action_cannot_run_in_the_background():
    from agent_core.core.action_framework.registry import action

    with pytest.raises(ValueError):

        @action(
            name="bgtest_irreversible",
            irreversible=True,
            background="optional",
        )
        def bgtest_irreversible(input_data):
            return {}


@pytest.fixture
def probe_actions():
    """Register test actions in the global registry, and remove them after:
    other tests read every registered action."""
    from agent_core.core.action_framework.registry import registry_instance

    names = []
    yield names
    for name in names:
        registry_instance._registry.pop(name, None)


def test_optional_actions_get_the_background_inputs_in_their_schema(probe_actions):
    from agent_core.core.action_framework.registry import action, registry_instance

    probe_actions.extend(["bgtest_optional", "bgtest_never"])

    @action(
        name="bgtest_optional",
        input_schema={"x": {"type": "string", "required": True}},
        background="optional",
    )
    def bgtest_optional(input_data):
        return {}

    @action(name="bgtest_never")
    def bgtest_never(input_data):
        return {}

    optional = registry_instance.find_action_by_name("bgtest_optional")
    assert set(BACKGROUND_INPUT_SCHEMA) <= set(optional["input_schema"])
    assert "x" in optional["input_schema"]
    assert optional["background"] == "optional"
    assert Action.from_dict(optional).background == "optional"

    never = registry_instance.find_action_by_name("bgtest_never")
    assert not set(BACKGROUND_INPUT_SCHEMA) & set(never["input_schema"])


def test_the_shell_and_sub_agent_actions_may_run_in_the_background():
    import app.data.action.run_shell  # noqa: F401
    import app.data.action.spawn_subagent  # noqa: F401
    from agent_core.core.action_framework.registry import registry_instance

    found = registry_instance.find_action_by_name("run_shell")
    assert found["background"] == "optional"
    assert "run_in_background" in found["input_schema"]
    # The old flag is gone, not aliased.
    assert "background" not in found["input_schema"]
    spawn = registry_instance.find_action_by_name("spawn_subagent")
    assert spawn["background"] == "always"


# ───────────────────────────── the event stream ─────────────────────────────


class _FakeLLM:
    consecutive_failures = 0
    _max_consecutive_failures = 5

    def generate_response(self, user_prompt=None, prompt_name=None, **kw):
        return "SUMMARY OF OLD EVENTS"


def _fold_with(handle_ended: bool):
    from agent_core.core.impl.event_stream.event_stream import EventStream

    es = EventStream(llm=_FakeLLM())
    es.log(
        "action_background",
        "Action probe is running as background task abcd1234.",
        event_type=EventType.ACTION_BACKGROUND,
        action_name="probe",
        action_id="run-1",
        action_output={"task_id": "abcd1234"},
    )
    if handle_ended:
        es.log(
            "action_end",
            "Background task abcd1234 (probe) completed.",
            event_type=EventType.ACTION_END,
            action_name="probe",
            action_id="run-1",
            action_status="completed",
        )
    for i in range(400):
        es.log("action_end", f"filler {i} with enough words to add up tokens")
    es.mark_delivered()
    es.summarize_by_LLM(keep_tokens=100)
    return [r.event.event_type for r in es.tail_events]


def test_a_fold_keeps_a_running_tasks_handle():
    assert EventType.ACTION_BACKGROUND in _fold_with(handle_ended=False)


def test_a_fold_folds_an_ended_tasks_handle():
    assert EventType.ACTION_BACKGROUND not in _fold_with(handle_ended=True)


def test_action_status_survives_persistence():
    from agent_core.core.event_stream.event import Event

    event = Event(
        message="m", kind="action_end", severity="INFO", action_status="stopped"
    )
    assert Event.from_dict(event.to_dict()).action_status == "stopped"


# ───────────────────────────── the UI transformer ─────────────────────────────


def _event(**kw):
    from agent_core.core.event_stream.event import Event

    kw.setdefault("message", "m")
    kw.setdefault("kind", "k")
    kw.setdefault("severity", "INFO")
    return Event(**kw)


def test_a_rows_status_comes_from_how_the_run_ended():
    from app.ui_layer.events.transformer import EventTransformer

    def row(action_status, output):
        ui = EventTransformer.transform(
            _event(
                event_type=EventType.ACTION_END,
                action_name="probe",
                action_id="r1",
                action_output=output,
                action_status=action_status,
            ),
            "s1",
        )
        return ui.data["status"]

    # A stopped run reads as cancelled, though its output has no status.
    assert row("stopped", {"error": "Action cancelled"}) == "cancelled"
    assert row("completed", {"status": "success"}) == "completed"
    assert row("interrupted", {"status": "error"}) == "error"
    # An action_end written before action_status existed.
    assert row(None, {"status": "error"}) == "error"
    assert row(None, {"status": "success"}) == "completed"


def test_a_background_handle_keeps_the_row_running():
    from app.ui_layer.events.event_types import UIEventType
    from app.ui_layer.events.transformer import EventTransformer

    ui = EventTransformer.transform(
        _event(
            event_type=EventType.ACTION_BACKGROUND,
            action_name="probe",
            action_id="r1",
            action_output={"task_id": "abcd1234", "wait_for_result": True},
        ),
        "s1",
    )
    assert ui.type is UIEventType.ACTION_UPDATE
    assert ui.data["background"] == {"taskId": "abcd1234"}
    note = _event(event_type=EventType.TASK_NOTIFICATION, action_id="r1")
    assert EventTransformer.transform(note, "s1") is None


def test_task_state_that_arrives_before_its_row_is_kept_for_it():
    from app.ui_layer.adapters.browser_adapter import BrowserActionPanelComponent
    from app.ui_layer.components.types import ActionItem

    sent = []

    async def broadcast(message):
        sent.append(message)

    async def scenario():
        panel = BrowserActionPanelComponent.__new__(BrowserActionPanelComponent)
        panel._adapter = SimpleNamespace(_broadcast=broadcast)
        panel._items = []
        panel._pending_background = {}
        panel._trim_at = 10_000
        panel._storage = None
        await panel.update_item_background(
            "r1", {"taskId": "abcd", "childSessionId": "sub_1"}
        )
        await panel.add_item(
            ActionItem(
                id="r1",
                name="Probe",
                status="running",
                item_type="action",
                session_id="s1",
            )
        )
        assert sent[-1]["data"]["background"]["taskId"] == "abcd"
        await panel.update_item_background("r1", {"detail": "step 2"})
        assert sent[-1]["type"] == "action_update"
        assert sent[-1]["data"]["background"] == {
            "taskId": "abcd",
            "childSessionId": "sub_1",
            "detail": "step 2",
        }

    asyncio.run(scenario())


# ───────────────────────────── triggers ─────────────────────────────


def test_a_stop_drops_queued_task_notifications():
    from agent_core.core.trigger import Trigger
    from app.triggers.runtime import SessionRuntimeManager
    from app.triggers.sources import TriggerSource

    async def scenario():
        async def react(trigger):
            pass

        runtime = SessionRuntimeManager(react=react)
        queue = runtime._ensure_queue("s1")
        for source in (
            TriggerSource.BACKGROUND_TASK,
            TriggerSource.RUN_CONTINUATION,
            TriggerSource.USER_MESSAGE,
        ):
            await queue.put(
                Trigger(
                    fire_at=0,
                    priority=5,
                    next_action_description="x",
                    source=source.value,
                )
            )
        assert await runtime._purge_continuations("s1") == 2
        assert [t.source for t in await queue.list_triggers()] == ["user_message"]

    asyncio.run(scenario())


def test_merged_notifications_keep_every_task_id():
    from agent_core.core.trigger import Trigger
    from app.triggers.runtime import _merge_triggers

    base = Trigger(
        fire_at=0,
        priority=5,
        next_action_description="a",
        source="background_task",
        payload={"background_task_ids": ["t1"]},
    )
    extra = Trigger(
        fire_at=0,
        priority=5,
        next_action_description="b",
        source="background_task",
        payload={"background_task_ids": ["t2"]},
    )
    merged = _merge_triggers(base, [extra])
    assert merged.payload["background_task_ids"] == ["t1", "t2"]


# ───────────────────────────── AgentBase ─────────────────────────────


class _Background:
    def __init__(self, waiting=(), running=()):
        self.waiting = list(waiting)
        self._running = list(running)
        self.stopped = []

    def running(self, session_id=None):
        # A task without its own flags: the run waits for it while listed in
        # ``waiting``, and it belongs to the chat's run (run key "r1").
        return [
            t
            if hasattr(t, "wait_for_result")
            else SimpleNamespace(
                wait_for_result=t.id in self.waiting, carry={"run_key": "r1"}, **vars(t)
            )
            for t in self._running
        ]

    async def stop_session(self, session_id, reason, *, waiting_only=False):
        self.stopped.append((session_id, reason, waiting_only))
        return list(self._running) if waiting_only else []


def _agent(background, **extra):
    from app.agent_base import AgentBase

    agent = AgentBase.__new__(AgentBase)
    agent.action_manager = SimpleNamespace(background=background)
    agent.waiting_runs = {}
    agent.busy_sessions = set()
    agent.run_states = []
    agent.logged = []
    # The real run-state bookkeeping; the run states it sends are recorded.
    agent.ui_controller = SimpleNamespace(
        event_bus=SimpleNamespace(
            emit=lambda event: agent.run_states.append(
                (
                    event.data["session_id"],
                    event.data["state"],
                    event.data["waiting_on"],
                )
            )
        )
    )
    agent._notify_mini_browser = lambda *a, **k: None
    agent._persist_session_stream = lambda session_id: None
    agent.event_stream_manager = SimpleNamespace(
        log=lambda kind, message, **kw: agent.logged.append((kind, message, kw))
    )
    for key, value in extra.items():
        setattr(agent, key, value)
    return agent


def test_a_run_that_ends_its_turn_with_tasks_running_waits_for_them():
    from app.agent_base import AgentBase

    task = SimpleNamespace(id="t1", action_name="spawn_subagent")
    background = _Background(waiting=["t1"], running=[task])
    ended = []

    async def on_run_end(session, payload):
        ended.append(session.id)

    agent = _agent(
        background,
        state_manager=SimpleNamespace(bump_event_stream=lambda: None),
        session_manager=SimpleNamespace(touch_session=lambda sid: None),
        _on_run_end=on_run_end,
    )
    session = SimpleNamespace(id="s1")
    trigger = SimpleNamespace(payload={"run_key": "r1"})
    asyncio.run(AgentBase._finalize_turn(agent, session, trigger, {"run_ends": True}))
    assert ended == []
    assert agent.waiting_runs == {"s1": {"r1": ["t1"]}}
    assert agent.run_states[-1] == ("s1", "running", ["t1"])
    assert "waiting for background task(s) t1 (spawn_subagent)" in agent.logged[-1][1]

    # No task left to wait for: the run ends as before.
    background.waiting = []
    asyncio.run(AgentBase._finalize_turn(agent, session, trigger, {"run_ends": True}))
    assert ended == ["s1"]


def test_another_run_of_the_session_does_not_wait_for_the_chat_runs_tasks():
    from app.agent_base import AgentBase

    task = SimpleNamespace(id="t1", action_name="run_shell")
    ended = []

    async def on_run_end(session, payload):
        ended.append(payload["run_source"])

    agent = _agent(
        _Background(waiting=["t1"], running=[task]),
        state_manager=SimpleNamespace(bump_event_stream=lambda: None),
        session_manager=SimpleNamespace(touch_session=lambda sid: None),
        _on_run_end=on_run_end,
    )
    # The chat's run waits for its build.
    agent.waiting_runs["s1"] = {"r1": ["t1"]}
    # A memory run in the same session ends: it started no task, so it ends
    # (its cleanup runs) and the chat's run still waits.
    trigger = SimpleNamespace(payload={"run_key": "r2", "run_source": "memory"})
    asyncio.run(
        AgentBase._finalize_turn(
            agent, SimpleNamespace(id="s1"), trigger, {"run_ends": True}
        )
    )
    assert ended == ["memory"]
    assert agent.waiting_runs == {"s1": {"r1": ["t1"]}}


def test_stopping_a_waiting_run_stops_its_tasks_and_settles_it():
    from app.agent_base import AgentBase

    task = SimpleNamespace(id="t1", action_name="spawn_subagent")
    background = _Background(waiting=["t1"], running=[task])
    stopped_runs = []

    async def request_stop(session_id, **kw):
        return False  # no turn in flight, nothing queued

    async def on_run_stopped(session_id):
        stopped_runs.append(session_id)

    agent = _agent(
        background,
        session_runtime=SimpleNamespace(request_stop=request_stop),
        _on_run_stopped=on_run_stopped,
        _notify_mini_browser=lambda *a, **k: None,
    )
    agent.waiting_runs["s1"] = {"r1": ["t1"]}
    assert asyncio.run(AgentBase.request_run_stop(agent, "s1")) is True
    assert background.stopped == [("s1", bg.StopReason.RUN_STOPPED, True)]
    assert stopped_runs == ["s1"]
    assert "s1" not in agent.waiting_runs


def test_stopping_an_app_task_stops_only_the_tasks_its_run_waits_for():
    from app.agent_base import AgentBase

    # An Agent App task's run is keyed by its framework_task_key.
    mine = SimpleNamespace(
        id="t1",
        wait_for_result=True,
        carry={"framework_task_key": "k1", "run_key": "k1"},
    )
    other = SimpleNamespace(
        id="t2",
        wait_for_result=True,
        carry={"framework_task_key": "k2", "run_key": "k2"},
    )
    server = SimpleNamespace(
        id="t3",
        wait_for_result=False,
        carry={"framework_task_key": "k1", "run_key": "k1"},
    )
    stopped, settled = [], []

    class Background(_Background):
        async def stop(self, task, reason):
            stopped.append((task.id, reason))
            return True

    async def request_stop(session_id, **kw):
        assert kw == {"framework_task_key": "k1"}
        return False  # the app task's run is between turns, waiting

    async def on_run_stopped(session_id):
        settled.append(session_id)

    agent = _agent(
        Background(running=[mine, other, server]),
        session_runtime=SimpleNamespace(request_stop=request_stop),
        _on_run_stopped=on_run_stopped,
        _notify_mini_browser=lambda *a, **k: None,
    )
    agent.waiting_runs["s1"] = {"k1": ["t1"], "k2": ["t2"]}
    assert (
        asyncio.run(AgentBase.request_run_stop(agent, "s1", framework_task_key="k1"))
        is True
    )
    # Its waited task stops; another run's task and its server go on, and so
    # does the other run's wait.
    assert stopped == [("t1", bg.StopReason.RUN_STOPPED)]
    assert settled == ["s1"] and agent.waiting_runs == {"s1": {"k2": ["t2"]}}


def test_a_session_without_a_stream_runs_the_call_in_its_turn(harness):
    async def scenario():
        harness.events.has_stream = lambda session_id: session_id != "transient"
        support.gates["g"] = asyncio.Event()
        support.gates["g"].set()
        out = await harness.manager.execute_action(
            _action(SLOW_ASYNC),
            context="",
            event_stream="",
            session_id="transient",
            input_data={"gate": "g", "run_in_background": True},
        )
        # Its handle and end would land in the main stream: no task.
        assert out == {"status": "success", "value": "g"}
        assert not harness.manager.background.running()

    asyncio.run(scenario())


def test_a_stop_cancels_the_turn_without_waiting_for_its_tasks():
    from app.agent_base import AgentBase

    task = SimpleNamespace(id="t1", action_name="spawn_subagent")
    background = _Background(waiting=["t1"], running=[task])
    order = []

    async def scenario():
        cancelled = asyncio.Event()

        async def stop_session(session_id, reason, *, waiting_only=False):
            # A task slow to unwind (a sub-agent mid-action).
            try:
                await asyncio.wait_for(cancelled.wait(), 2)
            except asyncio.TimeoutError:
                pass
            order.append("tasks stopped")
            return [task]

        async def request_stop(session_id, **kw):
            order.append("turn cancelled")
            cancelled.set()
            return True

        background.stop_session = stop_session
        agent = _agent(
            background,
            session_runtime=SimpleNamespace(request_stop=request_stop),
            _notify_mini_browser=lambda *a, **k: None,
        )
        assert await AgentBase.request_run_stop(agent, "s1") is True

    asyncio.run(scenario())
    # The turn stops at once, not after its tasks unwind.
    assert order == ["turn cancelled", "tasks stopped"]


def test_a_notification_already_read_takes_no_turn():
    from app.agent_base import AgentBase

    def record(event_type, action_id, delivered, task_id=None):
        return SimpleNamespace(
            delivered=delivered,
            event=SimpleNamespace(
                event_type=event_type,
                action_id=action_id,
                action_output={"task_id": task_id} if task_id else None,
            ),
        )

    class Background(_Background):
        def get(self, session_id, task_id):
            return SimpleNamespace(run_id="run-t1") if task_id == "t1" else None

    records = [
        record(EventType.ACTION_END, "run-t1", True),
        # The turn that just ran: its own events wait for the next request.
        record(EventType.ACTION_START, "run-x", False),
        record(EventType.ACTION_END, "run-x", False),
    ]
    agent = _agent(Background())
    agent.event_stream_manager = SimpleNamespace(
        has_stream=lambda sid: True,
        get_stream_by_id=lambda sid: SimpleNamespace(tail_events=records),
    )
    assert AgentBase._task_news_unread(agent, "s1", ["t1"]) is False
    # A note of the task no request carried yet.
    records.append(record(EventType.TASK_NOTIFICATION, "run-t1", False))
    assert AgentBase._task_news_unread(agent, "s1", ["t1"]) is True
    # A task gone from the registry (a restart, or pruned): its end names it.
    records.append(record(EventType.ACTION_END, "run-z", False, task_id="zzzz"))
    assert AgentBase._task_news_unread(agent, "s1", ["zzzz"]) is True


def test_a_waiting_runs_wake_takes_its_turn_after_another_run_read_the_news():
    from app.agent_base import AgentBase

    class Background(_Background):
        def get(self, session_id, task_id):
            return SimpleNamespace(run_id="run-t1")

    # The chat run's build ended while another run's turn ran, and that turn
    # read its end.
    read = SimpleNamespace(
        delivered=True,
        event=SimpleNamespace(
            event_type=EventType.ACTION_END, action_id="run-t1", action_output=None
        ),
    )
    agent = _agent(Background())
    agent.event_stream_manager = SimpleNamespace(
        has_stream=lambda sid: True,
        get_stream_by_id=lambda sid: SimpleNamespace(tail_events=[read]),
    )
    wake = {"run_key": "r1", "background_task_ids": ["t1"]}
    # No run waits for it: nothing is new, no turn.
    assert AgentBase._wake_is_stale(agent, "s1", wake) is True
    # The chat run waits for it: its wake is how it goes on.
    agent.waiting_runs["s1"] = {"r1": ["t1"]}
    assert AgentBase._wake_is_stale(agent, "s1", wake) is False


def test_a_tasks_wake_takes_its_own_turn_beside_another_runs_work():
    from agent_core.core.trigger import Trigger
    from app.triggers.runtime import SessionRuntimeManager, _compatible_message_origins
    from app.triggers.sources import TriggerSource

    def trigger(source, **payload):
        return Trigger(
            fire_at=0,
            priority=5,
            next_action_description="x",
            source=source.value,
            payload=payload,
        )

    user = trigger(
        TriggerSource.USER_MESSAGE, queued_user_messages=[{"content": "also do Y"}]
    )
    other_run = trigger(TriggerSource.RUN_CONTINUATION, run_key="r2")
    wake = trigger(
        TriggerSource.BACKGROUND_TASK, run_key="r1", background_task_ids=["t1"]
    )
    # Merged into another run's turn, the wake's run_key would be lost (a
    # merge keeps the base's payload) and run r1 would wait forever.
    for work in (user, other_run):
        assert not _compatible_message_origins(work, wake)
        assert not _compatible_message_origins(wake, work)
    # Its own run's work, and other work beside no wake, still share a turn.
    same_run = trigger(TriggerSource.RUN_CONTINUATION, run_key="r1")
    assert _compatible_message_origins(same_run, wake)
    assert _compatible_message_origins(user, other_run)

    async def scenario():
        async def react(trigger):
            pass

        queue = SessionRuntimeManager(react=react)._ensure_queue("s1")
        await queue.put(user)
        await queue.put(wake)
        base = await queue.get()
        extras = await queue.pop_due_batch(
            predicate=lambda other: _compatible_message_origins(base, other)
        )
        # The user's message runs first; the wake stays queued for its own.
        assert base is user and extras == []
        assert [t.source for t in await queue.list_triggers()] == ["background_task"]

    asyncio.run(scenario())


def test_a_turn_that_asks_a_question_ends_the_run_while_its_task_runs():
    from app.agent_base import AgentBase

    task = SimpleNamespace(id="t1", action_name="spawn_subagent")
    ended = []

    async def on_run_end(session, payload):
        ended.append(session.id)

    agent = _agent(
        _Background(waiting=["t1"], running=[task]),
        state_manager=SimpleNamespace(bump_event_stream=lambda: None),
        session_manager=SimpleNamespace(touch_session=lambda sid: None),
        _on_run_end=on_run_end,
    )
    output = {"run_ends": True, "awaiting_answer": True}
    session, trigger = SimpleNamespace(id="s1"), SimpleNamespace(payload={})
    asyncio.run(AgentBase._finalize_turn(agent, session, trigger, output))
    # It waits for the user's answer, not behind the task.
    assert ended == ["s1"] and agent.waiting_runs == {}


def test_app_task_runs_of_one_session_each_wait_for_their_own_tasks():
    from app.agent_base import AgentBase

    def waited(task_id, key):
        return SimpleNamespace(
            id=task_id,
            action_name="run_shell",
            wait_for_result=True,
            carry={"framework_task_key": key, "run_key": key},
        )

    agent = _agent(
        _Background(running=[waited("t1", "k1"), waited("t2", "k2")]),
        state_manager=SimpleNamespace(bump_event_stream=lambda: None),
        session_manager=SimpleNamespace(touch_session=lambda sid: None),
    )
    session = SimpleNamespace(id="s1")

    def end_turn(key):
        trigger = SimpleNamespace(payload={"framework_task_key": key, "run_key": key})
        asyncio.run(
            AgentBase._finalize_turn(agent, session, trigger, {"run_ends": True})
        )

    end_turn("k1")
    end_turn("k2")
    # Neither wait replaces the other, and each holds only its own task.
    assert agent.waiting_runs == {"s1": {"k1": ["t1"], "k2": ["t2"]}}
    # k1's task ends: its run takes its turn, then ends; k2 still waits, so
    # the session stays open.
    assert AgentBase._take_wait(agent, "s1", "k1") is True
    AgentBase._emit_run_state(agent, "s1", "idle")
    assert agent.run_states[-1] == ("s1", "running", ["t2"])
    assert "s1" in agent.busy_sessions
    # k2's run ends too: now the session is idle.
    assert AgentBase._take_wait(agent, "s1", "k2") is True
    AgentBase._emit_run_state(agent, "s1", "idle")
    assert agent.run_states[-1] == ("s1", "idle", [])
    assert "s1" not in agent.busy_sessions


def test_tasks_a_restart_interrupted_are_recorded_and_their_run_woken():
    from agent_core.core.event_stream.event import Event, EventRecord
    from app.agent_base import AgentBase
    from app.triggers.sources import TriggerSource

    def record(**kw):
        kw.setdefault("message", "m")
        kw.setdefault("kind", "k")
        kw.setdefault("severity", "INFO")
        return EventRecord(event=Event(**kw))

    stream = SimpleNamespace(
        tail_events=[
            record(
                event_type=EventType.ACTION_BACKGROUND,
                action_name="spawn_subagent",
                action_id="run-a",
                action_output={"task_id": "aaaa", "wait_for_result": True},
            ),
            # A run that came from Telegram: its handle keeps that.
            record(
                event_type=EventType.ACTION_BACKGROUND,
                action_name="run_shell",
                action_id="run-d",
                action_output={
                    "task_id": "dddd",
                    "wait_for_result": True,
                    "carry": {"platform": "telegram", "contact_id": "42"},
                },
            ),
            record(
                event_type=EventType.ACTION_BACKGROUND,
                action_name="run_shell",
                action_id="run-b",
                action_output={"task_id": "bbbb", "wait_for_result": False},
            ),
            record(
                event_type=EventType.ACTION_BACKGROUND,
                action_name="run_shell",
                action_id="run-c",
                action_output={"task_id": "cccc", "wait_for_result": True},
            ),
            record(event_type=EventType.ACTION_END, action_id="run-c"),
        ]
    )
    emitted = []

    async def emit(spec):
        emitted.append(spec)

    agent = _agent(_Background(), trigger_service=SimpleNamespace(emit=emit))
    agent.event_stream_manager = SimpleNamespace(
        get_all_streams_with_ids=lambda: [("s1", stream)],
        log=lambda kind, message, **kw: agent.logged.append((kind, message, kw)),
    )
    asyncio.run(AgentBase._recover_interrupted_tasks(agent))
    ends = {kw["action_id"]: kw for _, _, kw in agent.logged}
    # Only the three that never ended, as interrupted.
    assert set(ends) == {"run-a", "run-b", "run-d"}
    assert all(
        kw["action_status"] == ActionStatus.INTERRUPTED.value for kw in ends.values()
    )
    # Only the runs that waited for one are woken, each with its origin.
    assert all(spec.source is TriggerSource.BACKGROUND_TASK for spec in emitted)
    assert sorted((spec.payload for spec in emitted), key=len) == [
        {"background_task_ids": ["aaaa"]},
        {
            "platform": "telegram",
            "contact_id": "42",
            "background_task_ids": ["dddd"],
        },
    ]


def test_a_start_after_a_crash_stops_processes_tasks_left_running(
    tmp_path, monkeypatch
):
    import subprocess

    from app import process_ledger
    from app.agent_base import AgentBase

    # A ledger of the test's own (never the real one).
    ledger = process_ledger.ProcessLedger(tmp_path / "owned_processes.json")
    monkeypatch.setattr(process_ledger, "get_ledger", lambda scope="agent": ledger)
    sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
    left, ended = subprocess.Popen(sleep), subprocess.Popen(sleep)
    try:
        task = SimpleNamespace(id="aaaa", session_id="s1", action_name="run_shell")
        AgentBase._own_background_process(task, left.pid, True)
        AgentBase._own_background_process(task, ended.pid, True)
        AgentBase._own_background_process(task, ended.pid, False)
        # The crash: the next start stops the one still recorded, only it.
        AgentBase._reap_background_processes()
        assert left.wait(timeout=20) is not None
        assert ended.poll() is None
        assert not ledger.entries(process_ledger.ROLE_BACKGROUND_TASK)
    finally:
        for process in (left, ended):
            if process.poll() is None:
                process.kill()


# ───────────────────────────── sub-agents ─────────────────────────────


def _sub_runner(tasks):
    from app.subagent.runner import SubAgentRunner

    runner = SubAgentRunner.__new__(SubAgentRunner)
    runner.sub = SimpleNamespace(
        id="sub_1",
        iterations=1,
        compiled_actions=["run_shell", "sub_task_end"],
        is_terminal=lambda: False,
    )
    runner.definition = SimpleNamespace(early_end_guard=None)
    runner.manager = SimpleNamespace(
        action_manager=SimpleNamespace(background=tasks),
        event_stream_manager=SimpleNamespace(log=lambda *a, **kw: None),
    )
    return runner


def _sub_task(tasks, *, wait=True, session_id="sub_1"):
    return tasks.create(
        run_id=f"run-{len(tasks.running())}-{session_id}",
        session_id=session_id,
        action_name="run_shell",
        wait_for_result=wait,
        output_dir=None,
        carry={},
    )


def test_a_task_is_waited_on_without_a_timeout_and_for_a_message(settings):
    async def scenario():
        tasks = bg.BackgroundTasks()
        task = _sub_task(tasks)
        ended = asyncio.ensure_future(task.wait())
        message = asyncio.ensure_future(task.wait_for_message())
        await asyncio.sleep(0.05)
        assert not ended.done() and not message.done()
        # task_message may run on a worker thread: its message wakes it.
        await asyncio.to_thread(task.send, "status?")
        await asyncio.wait_for(message, 2)
        # A message already queued is there at once.
        await asyncio.wait_for(task.wait_for_message(), 1)
        assert task.messages() == ["status?"]
        tasks.finish(task, ActionStatus.COMPLETED, {})
        assert await asyncio.wait_for(ended, 2) is True
        await tasks.shutdown()

    asyncio.run(scenario())


def test_a_sub_agent_ends_while_a_task_it_started_runs(settings):
    async def scenario():
        tasks = bg.BackgroundTasks()
        runner = _sub_runner(tasks)
        # Nothing holds it; the task stops at its end.
        _sub_task(tasks, wait=False)
        assert runner._check("sub_task_end", {}) is None
        await tasks.shutdown()

    asyncio.run(scenario())


def test_a_task_handle_says_what_its_run_sets_about_its_lifetime(harness):
    from agent_core.core.impl.action.context import task_lifetime_note

    async def scenario():
        support.gates["g"] = asyncio.Event()
        token = task_lifetime_note.set("It stops when you end.")
        try:
            out = await harness.manager.execute_action(
                _action(SLOW_ASYNC),
                context="",
                event_stream="",
                session_id="sub_1234",
                input_data={
                    "gate": "g",
                    "run_in_background": True,
                    "wait_for_result": False,
                },
            )
        finally:
            task_lifetime_note.reset(token)
        task = harness.manager.background.get("sub_1234", out["task_id"])
        # The call's own wait_for_result is kept.
        assert out["wait_for_result"] is False and task.wait_for_result is False
        handle = harness.events.of(EventType.ACTION_BACKGROUND)[-1]["message"]
        assert "It stops when you end. Do not poll it" in handle
        support.gates["g"].set()
        await _settle(task)

    asyncio.run(scenario())


@pytest.mark.parametrize("in_background", [False, True])
def test_a_sub_agents_turns_say_what_happens_to_its_tasks_and_only_inside(
    settings, in_background
):
    from agent_core.core.impl.action.context import task_lifetime_note
    from app.subagent import runner as runner_module

    async def scenario():
        tasks = bg.BackgroundTasks()
        runner = _sub_runner(tasks)
        seen = []
        state = {"done": False}

        async def turn():
            seen.append(task_lifetime_note.get())
            state["done"] = True

        runner._turn = turn
        runner.sub.is_terminal = lambda: state["done"]
        runner._take_spawner_messages = lambda: None
        # A background sub-agent's turns run inside its spawn_subagent task.
        driving = _sub_task(tasks, session_id="chat") if in_background else None
        bound = bg.bind_task(driving)
        try:
            await runner._turns()
        finally:
            bg.unbind_task(bound)
        expected = (
            runner_module._RUNS_ON_AFTER_YOU_END
            if in_background
            else runner_module._STOPS_WHEN_YOU_END
        )
        assert seen == [expected]
        # The spawning turn's own calls say nothing of the sort.
        assert task_lifetime_note.get() is None
        await tasks.shutdown()

    asyncio.run(scenario())


def test_a_sub_agents_tasks_stop_when_it_ends_before_its_stream_goes(monkeypatch):
    from app.subagent import manager as manager_module

    order = []

    class Runner:
        def __init__(self, manager, sub):
            pass

        async def run(self):
            order.append("run")

    async def stop_session(session_id, reason, *, waiting_only=False):
        order.append(("stop", session_id, reason))
        return []

    monkeypatch.setattr(manager_module, "SubAgentRunner", Runner)
    monkeypatch.setattr(manager_module, "add_subagent_log_sink", lambda *a: None)
    monkeypatch.setattr(manager_module, "remove_subagent_log_sink", lambda sink: None)
    manager = manager_module.SubAgentManager.__new__(manager_module.SubAgentManager)
    manager.action_manager = SimpleNamespace(
        background=SimpleNamespace(stop_session=stop_session)
    )
    manager.release = lambda sub_id: order.append(("release", sub_id))
    sub = SimpleNamespace(
        id="sub_1",
        agent_type="general_agent",
        parent_session_id="c",
        repository=None,
        worktree=None,
    )
    asyncio.run(manager.run(sub))
    assert order == [
        "run",
        ("stop", "sub_1", bg.StopReason.STARTER_ENDED),
        ("release", "sub_1"),
    ]


@pytest.mark.parametrize(
    "result, expected",
    [
        ("My report.", "My report.\n\n{notes}"),
        (None, "{notes}"),
    ],
)
def test_a_sub_agents_result_names_the_tasks_stopped_at_its_end(result, expected):
    from app.subagent.manager import SubAgentManager

    stopped = [
        SimpleNamespace(id="aaaa", action_name="run_shell"),
        SimpleNamespace(id="bbbb", action_name="spawn_subagent"),
    ]

    async def stop_session(session_id, reason, *, waiting_only=False):
        assert (session_id, reason, waiting_only) == (
            "sub_1",
            bg.StopReason.STARTER_ENDED,
            False,
        )
        return stopped

    manager = SubAgentManager.__new__(SubAgentManager)
    manager.action_manager = SimpleNamespace(
        background=SimpleNamespace(stop_session=stop_session)
    )
    sub = SimpleNamespace(id="sub_1", result=result)
    asyncio.run(manager._stop_tasks(sub))
    notes = (
        "Background task aaaa (run_shell) was stopped when the sub-agent ended.\n"
        "Background task bbbb (spawn_subagent) was stopped when the sub-agent "
        "ended."
    )
    assert sub.result == expected.format(notes=notes)


def test_a_sub_agent_that_can_start_tasks_gets_their_controls():
    from app.subagent.manager import SubAgentManager

    modes = {"run_shell": "optional", "read_file": "never"}
    manager = SubAgentManager.__new__(SubAgentManager)
    manager.action_library = SimpleNamespace(
        retrieve_action=lambda name: (
            SimpleNamespace(background=modes[name]) if name in modes else None
        )
    )
    plain = ["read_file", "sub_task_end"]
    assert manager._with_task_controls(plain) == plain
    assert manager._with_task_controls(["run_shell", "sub_task_end"]) == [
        "run_shell",
        "sub_task_end",
        *bg.CONTROL_ACTIONS,
    ]


def test_a_sub_agents_work_belongs_to_the_chat_that_spawned_it():
    from app.subagent.manager import SubAgentManager

    manager = SubAgentManager.__new__(SubAgentManager)
    manager.subagents = {
        "sub_a": SimpleNamespace(parent_session_id="chat"),
        "sub_b": SimpleNamespace(parent_session_id="sub_a"),
    }
    assert manager.chat_of("sub_b") == "chat"
    assert manager.chat_of("chat") == "chat"


def test_a_chats_agent_reaches_the_tasks_of_its_sub_agents(settings):
    async def scenario():
        tasks = bg.BackgroundTasks()
        tasks.configure(chat_of=lambda s: {"sub_a": "chat"}.get(s, s))
        own = _sub_task(tasks, session_id="chat")
        subs = _sub_task(tasks, session_id="sub_a")
        _sub_task(tasks, session_id="other")
        assert tasks.get("chat", subs.id) is subs
        assert [t.id for t in tasks.tasks("chat")] == [own.id, subs.id]
        assert subs.snapshot()["session_id"] == "sub_a"
        # A sub-agent reaches only its own; another chat none of them.
        assert tasks.get("sub_a", subs.id) is subs
        assert tasks.get("sub_a", own.id) is None
        assert tasks.get("other", subs.id) is None
        # Its own running tasks stay its own (limits, waits, stops).
        assert tasks.running("chat") == [own]
        await tasks.shutdown()

    asyncio.run(scenario())
