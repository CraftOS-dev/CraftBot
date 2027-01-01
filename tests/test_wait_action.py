"""The wait action: any length, and it still ends early when it should."""

import time
from types import SimpleNamespace

import pytest

from agent_core.core.impl.action import background as bg
from app.data.action.wait import wait
from app.internal_action_interface import InternalActionInterface


@pytest.fixture
def clock(monkeypatch):
    """Time that passes only when the action sleeps."""
    now = {"t": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: now["t"])
    monkeypatch.setattr(time, "sleep", lambda s: now.__setitem__("t", now["t"] + s))
    monkeypatch.setattr(
        InternalActionInterface, "user_message_waiting", lambda session_id: False
    )
    return now


@pytest.mark.parametrize("seconds", [5, 61, 7200])
def test_it_waits_the_whole_time_asked(clock, seconds):
    out = wait({"seconds": seconds})
    assert out == {"status": "success", "waited_seconds": seconds}
    assert clock["t"] - 1000.0 == seconds


def test_a_chat_message_ends_a_long_wait(clock, monkeypatch):
    monkeypatch.setattr(
        InternalActionInterface,
        "user_message_waiting",
        lambda session_id: clock["t"] >= 1100.0,
    )
    out = wait({"seconds": 7200, "_session_id": "main"})
    assert out["waited_seconds"] == 100 and "ended early" in out["message"]


def test_a_stop_ends_a_long_wait(clock, monkeypatch):
    task = SimpleNamespace(cancelled=lambda: clock["t"] >= 1100.0)
    monkeypatch.setattr(bg, "current_task", lambda: task)
    assert wait({"seconds": 7200})["waited_seconds"] == 100


@pytest.mark.parametrize("seconds", [-1, float("inf"), float("nan"), "soon"])
def test_a_time_that_never_ends_or_is_no_time_is_refused(clock, seconds):
    assert wait({"seconds": seconds})["status"] == "error"
