"""Action chains: steps of one chain group run in order in one turn.

* The router keeps a chain whole (up to MAX_CHAIN_ACTIONS steps, plus an
  optional sub_task_end tail) instead of cutting a batch with
  non-parallelizable actions down to its first action. In a mixed batch,
  the actions that can run together run and one that must run alone is
  dropped with a reason.
* AgentStep never lets a chain run with a gap: once a step is refused, the
  steps after it do not run either.
* ActionManager runs the steps one after another, telling each one where it
  stands. It stops at the first failure or ``chain_break``, reports every
  step it did not reach (with that step's run id, so its row settles), runs
  the tail only after a clean chain, and never starts a step after a Stop.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_core.core.impl.action import router as router_module
from agent_core.core.impl.action.chain import (
    MAX_CHAIN_ACTIONS,
    chain_stop_reason,
    split_chain,
)
from agent_core.core.impl.action.context import current_chain_position
from agent_core.core.impl.action.manager import ActionManager
from agent_core.core.impl.action.router import ActionRouter
from agent_core.core.impl.action.step import AgentStep

BROWSER = {
    "mini_browser_click",
    "mini_browser_type",
    "mini_browser_select_option",
    "mini_browser_press_key",
}


def _action(name):
    group = "mini_browser" if name in BROWSER else None
    return SimpleNamespace(
        name=name,
        display_name=name.replace("_", " ").capitalize(),
        chain_group=group,
        parallelizable=name not in BROWSER | {"sub_task_end", "end_turn"},
        mode="ALL",
    )


def _decision(name, **params):
    return {"action_name": name, "parameters": params}


# ── the rule ────────────────────────────────────────────────────────────────


def _split(names, limit=None):
    return split_chain(
        names,
        group_of=lambda n: _action(n).chain_group,
        name_of=lambda n: n,
        limit=limit,
    )


def test_steps_of_one_group_are_a_chain():
    assert _split(["mini_browser_type", "mini_browser_click"]) == (
        ["mini_browser_type", "mini_browser_click"],
        [],
    )


def test_a_chain_may_end_with_sub_task_end():
    kept, overflow = _split(["mini_browser_click", "sub_task_end"])
    assert kept == ["mini_browser_click", "sub_task_end"] and overflow == []


@pytest.mark.parametrize(
    "names",
    [
        ["mini_browser_click"],  # one action is not a chain
        ["mini_browser_click", "web_search"],  # mixed
        ["end_turn", "mini_browser_click"],
        ["sub_task_end"],
    ],
)
def test_other_batches_are_not_chains(names):
    assert _split(names) is None


def test_a_long_chain_is_cut_and_its_tail_goes_with_the_cut():
    names = ["mini_browser_type"] * (MAX_CHAIN_ACTIONS + 2) + ["sub_task_end"]
    kept, overflow = _split(names)
    assert len(kept) == MAX_CHAIN_ACTIONS
    assert overflow == ["mini_browser_type", "mini_browser_type", "sub_task_end"]


def test_why_a_chain_stops():
    assert chain_stop_reason({"status": "success"}, 1, "click") is None
    assert "failed" in chain_stop_reason({"status": "error"}, 2, "click")
    assert "navigated" in chain_stop_reason(
        {"status": "success", "chain_break": "navigated"}, 1, "click"
    )
    assert chain_stop_reason(None, 1, "click")


# ── the router ──────────────────────────────────────────────────────────────


def _router():
    library = SimpleNamespace(retrieve_action=_action)
    return SimpleNamespace(action_library=library)


def _validate(decisions):
    return ActionRouter._validate_parallel_actions(_router(), decisions, False)


def test_the_router_keeps_a_chain_whole():
    decisions = [
        _decision("mini_browser_type", element_id=1, text="Ada"),
        _decision("mini_browser_type", element_id=2, text="ada@example.com"),
        _decision("mini_browser_click", element_id=3),
    ]
    validated = _validate(decisions)
    assert [d["action_name"] for d in validated] == [d["action_name"] for d in decisions]
    assert not any("_error" in d for d in validated)


def test_the_router_drops_steps_past_the_cap_with_a_reason():
    decisions = [_decision("mini_browser_click", element_id=i) for i in range(7)]
    validated = _validate(decisions)
    kept = [d for d in validated if "_error" not in d]
    dropped = [d for d in validated if "_error" in d]
    assert len(kept) == MAX_CHAIN_ACTIONS and len(dropped) == 2
    assert "chain runs at most" in dropped[0]["_error"]


def test_a_mixed_batch_runs_the_rest_and_drops_what_must_run_alone():
    decisions = [_decision("mini_browser_click", element_id=1), _decision("web_search", query="q")]
    validated = _validate(decisions)
    assert validated[0]["action_name"] == "web_search" and "_error" not in validated[0]
    assert validated[1]["action_name"] == "mini_browser_click"
    assert "cannot run in parallel" in validated[1]["_error"]
    assert "chain group" in validated[1]["_error"]


# ── preparing a chain ───────────────────────────────────────────────────────


def test_a_refused_step_stops_the_rest_of_its_chain():
    events = Mock()
    step = AgentStep(Mock(), SimpleNamespace(retrieve_action=_action), events)
    decisions = [
        {**_decision("mini_browser_type", element_id=1, text="x"), "_run_id": "r1"},
        {**_decision("mini_browser_click", element_id=2), "_run_id": "r2"},
        {**_decision("mini_browser_click", element_id=3), "_run_id": "r3"},
    ]

    def refuse_the_second(name, params):
        return "not allowed" if params.get("element_id") == 2 else None

    prepared, run_ids = step.prepare_with_ids(decisions, "s1", refuse_the_second)
    assert run_ids == ["r1"]
    logged = [call.kwargs for call in events.log.call_args_list]
    assert [e["action_id"] for e in logged] == ["r2", "r3"]
    assert "rest of its chain did not run" in logged[1]["message"]


def test_a_refusal_outside_a_chain_does_not_stop_the_others():
    events = Mock()
    library = SimpleNamespace(retrieve_action=_action)
    step = AgentStep(Mock(), library, events)
    decisions = [_decision("web_search", query="a"), _decision("web_search", query="b")]
    prepared, _ = step.prepare_with_ids(
        decisions, "s1", lambda name, params: "no" if params["query"] == "a" else None
    )
    assert len(prepared) == 1


# ── running a chain ─────────────────────────────────────────────────────────


def _manager(results):
    """An ActionManager whose single-action path is scripted: each step
    returns the next of ``results`` (a dict, or an exception to raise)."""
    manager = object.__new__(ActionManager)
    manager.event_stream_manager = Mock()
    ran = []

    async def execute_action(*, action, input_data, run_id, **kwargs):
        ran.append((action.name, run_id, current_chain_position.get()))
        outcome = results.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    manager.execute_action = execute_action
    return manager, ran


def _run_batch(manager, names, run_ids=None):
    actions = [(_action(n), {}) for n in names]
    return asyncio.run(
        manager.execute_actions_parallel(
            actions, context="", event_stream="", session_id="s1", run_ids=run_ids
        )
    )


def _not_run(manager):
    return [
        call.kwargs["action_id"]
        for call in manager.event_stream_manager.log.call_args_list
        if call.kwargs.get("action_output", {}).get("not_run")
    ]


def test_steps_run_in_order_and_know_where_they_stand():
    ok = {"status": "success"}
    manager, ran = _manager([dict(ok), dict(ok), dict(ok)])
    results = _run_batch(
        manager,
        ["mini_browser_type", "mini_browser_click", "sub_task_end"],
        ["r1", "r2", "r3"],
    )
    assert [r for r in results] == [ok, ok, ok]
    assert ran == [
        ("mini_browser_type", "r1", (0, 2)),
        ("mini_browser_click", "r2", (1, 2)),
        ("sub_task_end", "r3", None),  # the tail is no step
    ]
    assert current_chain_position.get() is None


def test_the_chain_stops_at_a_page_change_and_reports_the_rest():
    manager, ran = _manager(
        [{"status": "success", "chain_break": "the page changed to /next"}]
    )
    results = _run_batch(
        manager,
        ["mini_browser_click", "mini_browser_type", "sub_task_end"],
        ["r1", "r2", "r3"],
    )
    assert [name for name, _, _ in ran] == ["mini_browser_click"]
    assert results[1]["not_run"] and results[2]["not_run"]
    assert "the page changed to /next" in results[1]["error"]
    assert _not_run(manager) == ["r2", "r3"]  # their rows settle


def test_the_chain_stops_at_a_failure():
    manager, ran = _manager([{"status": "error", "error": "no such element"}])
    results = _run_batch(manager, ["mini_browser_click", "mini_browser_click"], ["a", "b"])
    assert len(ran) == 1 and results[1]["not_run"]


def test_a_stop_never_starts_the_next_step():
    manager, ran = _manager([asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        _run_batch(manager, ["mini_browser_click", "mini_browser_type"], ["a", "b"])
    assert len(ran) == 1
    assert _not_run(manager) == ["b"]


def test_a_parallel_batch_still_runs_in_parallel():
    manager, ran = _manager([{"status": "success"}, {"status": "success"}])
    _run_batch(manager, ["web_search", "web_fetch"])
    assert all(position is None for _, _, position in ran)
