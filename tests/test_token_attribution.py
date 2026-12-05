# -*- coding: utf-8 -*-
"""
Tests for per-session LLM token attribution.

Verifies that `attribute_usage_to_current_task` bumps the cumulative token
counters on the session the call was made for (the one its context is bound
to) and emits a TASK_TOKEN_UPDATE event on the bus so the browser can tick
its per-session token display; and that the per-run token count the run
limits check lands on that session too, while other chats run at once.
"""

from __future__ import annotations

import asyncio

import pytest

from agent_core.core.hooks.types import UsageEventData
from agent_core.core.session import Session
from agent_core.core.state.session import StateSession
from app.state.agent_state import STATE, get_session_props
from app.ui_layer.events.event_bus import EventBus
from app.ui_layer.events.event_types import UIEvent, UIEventType
from app.usage.task_attribution import attribute_usage_to_current_task


@pytest.fixture
def fresh_state():
    """Snapshot and restore STATE.current_session / STATE.event_bus per test,
    and drop the test's sessions from the StateSession registry."""
    prev_session = STATE.current_session
    prev_bus = STATE.event_bus
    before = set(StateSession.get_all_session_ids())
    yield
    STATE.current_session = prev_session
    STATE.event_bus = prev_bus
    for session_id in set(StateSession.get_all_session_ids()) - before:
        StateSession.end(session_id)


def _session(session_id: str) -> Session:
    session = Session(id=session_id)
    StateSession.start(session_id, current_session=session)
    return session


def _make_event(input_tokens=100, output_tokens=50, cached_tokens=20):
    return UsageEventData(
        service_type="llm_anthropic",
        provider="anthropic",
        model="claude-sonnet-4-6",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cached_tokens=cached_tokens,
    )


def test_a_call_made_for_no_session_is_not_attributed(fresh_state):
    """Outside any bound session, attribution is a silent no-op, whatever
    session the global mirror last held."""
    other = _session("other")
    STATE.current_session = other
    STATE.event_bus = EventBus()
    # Must not raise
    attribute_usage_to_current_task(_make_event())
    assert STATE.event_bus.get_history() == []
    assert other.input_tokens == 0


def test_increments_counters_on_the_bound_session(fresh_state):
    """A single call bumps the session's three counters."""
    session = _session("s1")
    STATE.event_bus = EventBus()

    with StateSession.bind("s1"):
        attribute_usage_to_current_task(_make_event(100, 50, 20))

    assert session.input_tokens == 100
    assert session.output_tokens == 50
    assert session.cache_tokens == 20


def test_the_global_mirror_does_not_steal_a_bound_call(fresh_state):
    """Another chat's turn left in STATE.current_session gets nothing."""
    mine, other = _session("mine"), _session("other")
    STATE.current_session = other
    STATE.event_bus = EventBus()

    with StateSession.bind("mine"):
        attribute_usage_to_current_task(_make_event(100, 50, 20))

    assert mine.input_tokens == 100
    assert other.input_tokens == 0


def test_accumulates_across_multiple_calls(fresh_state):
    """Counters accumulate, not overwrite."""
    session = _session("s2")
    STATE.event_bus = EventBus()

    with StateSession.bind("s2"):
        attribute_usage_to_current_task(_make_event(100, 50, 20))
        attribute_usage_to_current_task(_make_event(40, 10, 5))
        attribute_usage_to_current_task(_make_event(7, 3, 0))

    assert session.input_tokens == 147
    assert session.output_tokens == 63
    assert session.cache_tokens == 25


def test_emits_task_token_update_event(fresh_state):
    """Each attribution emits a TASK_TOKEN_UPDATE carrying running totals."""
    _session("s3")
    bus = EventBus()
    STATE.event_bus = bus

    captured: list[UIEvent] = []
    bus.subscribe(UIEventType.TASK_TOKEN_UPDATE, captured.append)

    with StateSession.bind("s3"):
        attribute_usage_to_current_task(_make_event(100, 50, 20))
        attribute_usage_to_current_task(_make_event(40, 10, 5))

    assert len(captured) == 2

    # First event: counters at first call's values
    assert captured[0].type == UIEventType.TASK_TOKEN_UPDATE
    assert captured[0].task_id == "s3"
    assert captured[0].data == {
        "task_id": "s3",
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_tokens": 20,
    }

    # Second event: cumulative running totals
    assert captured[1].data == {
        "task_id": "s3",
        "input_tokens": 140,
        "output_tokens": 60,
        "cache_tokens": 25,
    }


def test_works_without_event_bus(fresh_state):
    """If no bus is registered, counters still update; no crash."""
    session = _session("s4")
    STATE.event_bus = None  # explicit

    with StateSession.bind("s4"):
        attribute_usage_to_current_task(_make_event(100, 50, 20))

    assert session.input_tokens == 100
    assert session.output_tokens == 50
    assert session.cache_tokens == 20


def test_handles_none_token_fields_as_zero(fresh_state):
    """Sessions restored from older persistence may have None token fields."""
    session = _session("s5")
    session.input_tokens = None  # type: ignore[assignment]
    session.output_tokens = None  # type: ignore[assignment]
    session.cache_tokens = None  # type: ignore[assignment]
    STATE.event_bus = EventBus()

    with StateSession.bind("s5"):
        attribute_usage_to_current_task(_make_event(10, 5, 1))

    assert session.input_tokens == 10
    assert session.output_tokens == 5
    assert session.cache_tokens == 1


def test_chats_running_at_once_each_bill_their_own_calls(fresh_state):
    """Two session loops whose LLM calls finish interleaved, on worker
    threads as the LLM layer makes them: each session gets its own tokens,
    in its counters and in the per-run count its limits check."""
    a, b = _session("chat_a"), _session("chat_b")
    STATE.event_bus = EventBus()

    def llm_call(tokens: int) -> None:
        # What the LLM layer does at the end of a call (worker thread).
        props = get_session_props()
        props.set_property("token_count", props.get_property("token_count", 0) + tokens)
        attribute_usage_to_current_task(_make_event(tokens, 1, 0))

    async def session_loop(session_id: str, tokens: int, other_started, started):
        with StateSession.bind(session_id):
            started.set()
            await other_started.wait()
            # The global mirror points at whichever turn started last.
            STATE.current_session = StateSession.get(session_id).current_session
            await asyncio.sleep(0)
            for _ in range(3):
                await asyncio.to_thread(llm_call, tokens)
                await asyncio.sleep(0)

    async def scenario():
        a_started, b_started = asyncio.Event(), asyncio.Event()
        await asyncio.gather(
            session_loop("chat_a", 100, b_started, a_started),
            session_loop("chat_b", 7, a_started, b_started),
        )

    asyncio.run(scenario())
    assert (a.input_tokens, b.input_tokens) == (300, 21)
    assert get_session_props("chat_a").get_property("token_count") == 300
    assert get_session_props("chat_b").get_property("token_count") == 21


def test_a_sub_agent_or_background_task_bills_its_spawners_session(fresh_state):
    """Work a session starts (a sub-agent, a background task) inherits the
    session's binding, so its calls count toward the spawning chat."""
    parent = _session("parent")
    STATE.event_bus = EventBus()

    async def spawned_work():
        await asyncio.to_thread(attribute_usage_to_current_task, _make_event(40, 4, 0))

    async def scenario():
        with StateSession.bind("parent"):
            task = asyncio.ensure_future(spawned_work())
        # The turn that spawned it has moved on; the work still bills it.
        await task

    asyncio.run(scenario())
    assert parent.input_tokens == 40
