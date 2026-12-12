"""A reasoning ceiling lowers, never raises, the level a call runs at.

``reasoning_ceiling("low")`` caps every LLM call made in its context: a
sub-agent type that only needs small, concrete decisions runs cheaper than
the chat that spawned it, while a chat already set lower keeps its level.
The cap travels with the context into tasks and worker threads, the way the
calls are made.
"""

from __future__ import annotations

import asyncio

import pytest

from agent_core.core.impl.llm import interface as llm_interface
from agent_core.core.impl.llm.interface import LLMInterface, reasoning_ceiling
from agent_core.core.models.reasoning import ReasoningChoice as R


def _iface(requested: R) -> LLMInterface:
    iface = object.__new__(LLMInterface)
    iface._requested_reasoning_choice = lambda: requested
    return iface


@pytest.mark.parametrize(
    "requested, ceiling, expected",
    [
        (R.HIGH, "low", R.LOW),
        (R.MAX, "medium", R.MEDIUM),
        (R.MINIMAL, "low", R.MINIMAL),  # never raised
        (R.LOW, "low", R.LOW),
        (R.PROVIDER_DEFAULT, "low", R.LOW),  # unknown strength gives way
    ],
)
def test_the_ceiling_lowers_the_requested_level(requested, ceiling, expected):
    iface = _iface(requested)
    with reasoning_ceiling(ceiling):
        assert iface.reasoning_choice() is expected
    assert iface.reasoning_choice() is requested


def test_no_ceiling_changes_nothing():
    with reasoning_ceiling(None):
        assert _iface(R.HIGH).reasoning_choice() is R.HIGH


def test_the_ceiling_travels_into_tasks_and_threads():
    async def go():
        with reasoning_ceiling("low"):
            in_task = await asyncio.create_task(_ceiling())
            in_thread = await asyncio.to_thread(llm_interface._reasoning_ceiling.get)
        return in_task, in_thread, llm_interface._reasoning_ceiling.get()

    async def _ceiling():
        return llm_interface._reasoning_ceiling.get()

    in_task, in_thread, after = asyncio.run(go())
    assert in_task is R.LOW and in_thread is R.LOW and after is None


def test_an_unknown_level_is_refused():
    with pytest.raises(ValueError):
        with reasoning_ceiling("turbo"):
            pass
