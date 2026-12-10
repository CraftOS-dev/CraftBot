"""SessionRuntimeManager loop regressions (issue #224, Phase 0).

The session (trigger consumer) loop's exits, including the regression where
a turn error containing braces crashed loguru inside the failure handler and
killed the loop silently, and the loop-exit record's session.

No test sleeps for timing: loops are driven by events, and every wait has a
generous hang guard only.
"""

from __future__ import annotations

import asyncio
import time

import pytest
from loguru import logger

from agent_core.core.trigger import Trigger
from app.triggers.runtime import SessionRuntimeManager

SECRET = "sk-test-SENTINEL-0123456789"
HANG_GUARD_S = 10


@pytest.fixture
def log_lines():
    """Capture loguru output synchronously (no enqueue) as plain text.

    diagnose/backtrace are on, as in the app's own sinks, so a test proves
    that nothing reaching the log can expand local variable values.
    """
    lines: list[str] = []
    sink = logger.add(
        lambda m: lines.append(str(m)),
        level="DEBUG",
        format="{level}|{message}\n{exception}",
        backtrace=True,
        diagnose=True,
    )
    try:
        yield lines
    finally:
        logger.remove(sink)


def _joined(lines: list[str]) -> str:
    return "\n".join(lines)


# ───────────────────────── Session (trigger consumer) loop ──────────────────


class _Service:
    """Minimal TriggerService stand-in recording settlement."""

    def __init__(self, fail_claim: bool = False):
        self.fail_claim = fail_claim
        self.acked: list[str] = []
        self.nacked: list[tuple[str, str]] = []

    def claim(self, trig):
        if self.fail_claim:
            raise RuntimeError("store unavailable")

    async def ack(self, trig):
        self.acked.append(trig.next_action_description)

    async def nack(self, trig, error):
        self.nacked.append((trig.next_action_description, error))

    def on_evicted(self, *args):
        pass


def _trigger(desc: str, session_id: str = "s1") -> Trigger:
    return Trigger(time.time(), 1, desc, session_id=session_id, source="test")


async def _settle_loop(task: asyncio.Task) -> None:
    """Wait for a loop task to finish, then let its done-callbacks run."""
    await asyncio.wait({task}, timeout=HANG_GUARD_S)
    assert task.done(), "session loop did not finish"
    await asyncio.sleep(0)


def test_turn_error_with_braces_is_logged_nacked_and_the_loop_survives(log_lines):
    """Regression: `exc_info=True` made loguru str.format() the message, so
    an error text containing braces raised KeyError inside the handler — the
    loop died, the rows were never nacked, and nothing was logged."""

    async def scenario():
        done = asyncio.Event()
        bad_started = asyncio.Event()
        ran: list[str] = []

        async def react(trig):
            ran.append(trig.next_action_description)
            if trig.next_action_description == "bad":
                bad_started.set()
                raise RuntimeError("bad {'id': 1}")
            done.set()

        runtime = SessionRuntimeManager(react)
        service = _Service()
        runtime.bind_service(service)
        await runtime.start()
        await runtime.dispatch(_trigger("bad"))
        # Dispatch the second trigger only once the first is claimed, so the
        # two are not aggregated into one turn.
        await asyncio.wait_for(bad_started.wait(), HANG_GUARD_S)
        await runtime.dispatch(_trigger("good"))
        await asyncio.wait_for(done.wait(), HANG_GUARD_S)
        loop_alive = not runtime._loops["s1"].done()
        await runtime.stop()
        return ran, service, loop_alive

    ran, service, loop_alive = asyncio.run(scenario())
    assert ran == ["bad", "good"]
    assert loop_alive
    assert [desc for desc, _ in service.nacked] == ["bad"]
    assert service.acked == ["good"]

    failed = [line for line in log_lines if "Turn failed for s1" in line]
    assert len(failed) == 1
    assert "bad {'id': 1}" in failed[0]
    assert "Traceback (most recent call last)" in failed[0]
    assert "exited unexpectedly" not in _joined(log_lines)


def test_stop_finalizer_error_with_braces_is_logged_and_the_loop_survives(
    log_lines,
):
    """Regression: the force-stop path's finalize-failure log had the same
    `exc_info=True` + f-string bug. A finalizer error containing braces
    raised KeyError inside the handler and killed the session loop, so the
    next trigger for that session never ran."""

    async def scenario():
        in_turn = asyncio.Event()
        after_ran = asyncio.Event()
        ran: list[str] = []

        async def react(trig):
            ran.append(trig.next_action_description)
            if trig.next_action_description == "after":
                after_ran.set()
                return
            in_turn.set()
            await asyncio.Event().wait()  # runs until the stop cancels it

        async def failing_finalizer(session_id):
            api_key = SECRET  # noqa: F841 — must not reach the log
            raise RuntimeError("finalize {'k': 1}")

        runtime = SessionRuntimeManager(react)
        service = _Service()
        runtime.bind_service(service)
        runtime.set_stop_finalizer(failing_finalizer)
        await runtime.start()
        await runtime.dispatch(_trigger("long"))
        await asyncio.wait_for(in_turn.wait(), HANG_GUARD_S)

        # Returns once the stop has fully settled (finalizer included).
        stopped = await asyncio.wait_for(runtime.request_stop("s1"), HANG_GUARD_S)
        loop_alive_after_stop = not runtime._loops["s1"].done()

        await runtime.dispatch(_trigger("after"))
        await asyncio.wait_for(after_ran.wait(), HANG_GUARD_S)
        await runtime.stop()
        return stopped, loop_alive_after_stop, ran, service

    stopped, loop_alive, ran, service = asyncio.run(scenario())
    assert stopped is True
    assert loop_alive
    assert ran == ["long", "after"]
    # A user stop acks the stopped turn's rows; the next turn acks normally.
    assert service.acked == ["long", "after"]
    assert service.nacked == []

    text = _joined(log_lines)
    failed = [line for line in log_lines if "Stop finalize failed for s1" in line]
    assert len(failed) == 1
    assert failed[0].startswith("ERROR|")
    assert "finalize {'k': 1}" in failed[0]
    assert "Traceback (most recent call last)" in failed[0]
    assert "failing_finalizer" in failed[0]
    assert "exited unexpectedly" not in text
    assert SECRET not in text


def test_normal_shutdown_logs_cancellation_and_no_crash(log_lines):
    async def scenario():
        done = asyncio.Event()

        async def react(trig):
            done.set()

        runtime = SessionRuntimeManager(react)
        runtime.bind_service(_Service())
        await runtime.start()
        await runtime.dispatch(_trigger("work"))
        await asyncio.wait_for(done.wait(), HANG_GUARD_S)
        task = runtime._loops["s1"]
        await runtime.stop()
        await asyncio.sleep(0)
        return task

    task = asyncio.run(scenario())
    assert task.cancelled()
    text = _joined(log_lines)
    assert "[SessionRuntime] Loop started for session s1" in text
    assert text.count("[SessionRuntime] Loop cancelled for session s1") == 1
    assert "exited unexpectedly" not in text
    assert "[SessionRuntime] Stopped" in text


def test_removing_a_session_logs_its_loop_cancellation(log_lines):
    async def scenario():
        done = asyncio.Event()

        async def react(trig):
            done.set()

        runtime = SessionRuntimeManager(react)
        await runtime.start()
        await runtime.dispatch(_trigger("work", session_id="s2"))
        await asyncio.wait_for(done.wait(), HANG_GUARD_S)
        await runtime.remove_session("s2")
        await asyncio.sleep(0)
        await runtime.stop()

    asyncio.run(scenario())
    assert "[SessionRuntime] Loop cancelled for session s2" in _joined(log_lines)


def test_an_unexpected_loop_exception_is_logged_and_still_propagates(log_lines):
    """claim() runs outside the turn's try: an error there ends the loop. It
    used to vanish (stop() swallows it); it must now be logged, and the task
    must still carry the original exception."""

    async def scenario():
        async def react(trig):  # never reached
            raise AssertionError("turn should not run")

        runtime = SessionRuntimeManager(react)
        runtime.bind_service(_Service(fail_claim=True))
        await runtime.start()
        await runtime.dispatch(_trigger("work"))
        task = runtime._loops["s1"]
        await _settle_loop(task)
        await runtime.stop()
        return task

    task = asyncio.run(scenario())
    assert not task.cancelled()
    assert isinstance(task.exception(), RuntimeError)
    crashed = [line for line in log_lines if "exited unexpectedly" in line]
    assert len(crashed) == 1
    assert crashed[0].startswith("ERROR|")
    assert "Loop for session s1" in crashed[0]
    assert "RuntimeError: store unavailable" in crashed[0]
    assert "Traceback (most recent call last)" in crashed[0]


def test_a_crashed_loop_restarts_on_the_next_trigger(log_lines):
    """Behaviour is unchanged by the logging: a dead loop is replaced on the
    next dispatch, as before."""

    async def scenario():
        done = asyncio.Event()
        service = _Service(fail_claim=True)

        async def react(trig):
            done.set()

        runtime = SessionRuntimeManager(react)
        runtime.bind_service(service)
        await runtime.start()
        await runtime.dispatch(_trigger("first"))
        await _settle_loop(runtime._loops["s1"])
        service.fail_claim = False
        await runtime.dispatch(_trigger("second"))
        await asyncio.wait_for(done.wait(), HANG_GUARD_S)
        await runtime.stop()
        return service

    service = asyncio.run(scenario())
    assert service.acked == ["second"]


def test_loop_exit_is_logged_to_the_crashed_sessions_log(log_lines):
    """The exit callback runs in the context of whoever started the loop.
    When session A's turn dispatches into session B and B's loop crashes,
    the record must carry session=B (B's session.log), not A."""
    records: list[dict] = []
    sink = logger.add(lambda m: records.append(m.record), level="DEBUG")

    class _FailForB(_Service):
        def claim(self, trig):
            if trig.session_id == "B":
                api_key = SECRET  # noqa: F841 — must not reach the log
                raise RuntimeError("store unavailable {'session': 'B'}")

    async def scenario():
        a_done = asyncio.Event()

        async def react(trig):
            await runtime.dispatch(_trigger("for B", session_id="B"))
            a_done.set()

        runtime = SessionRuntimeManager(react)
        runtime.bind_service(_FailForB())
        await runtime.start()
        await runtime.dispatch(_trigger("in A", session_id="A"))
        await asyncio.wait_for(a_done.wait(), HANG_GUARD_S)
        await _settle_loop(runtime._loops["B"])
        await runtime.stop()

    try:
        asyncio.run(scenario())
    finally:
        logger.remove(sink)

    crashed = [r for r in records if "exited unexpectedly" in r["message"]]
    assert len(crashed) == 1
    assert "Loop for session B" in crashed[0]["message"]
    assert crashed[0]["extra"].get("session") == "B"
    assert "store unavailable {'session': 'B'}" in crashed[0]["message"]
    assert "Traceback (most recent call last)" in crashed[0]["message"]
    assert SECRET not in _joined(log_lines)
