"""The computer stays awake while CraftBot works, and only then."""

import sys

import pytest

from app import keep_awake
from app.keep_awake import KeepAwake


class Hold:
    def __init__(self):
        self.running, self.released = True, False

    def alive(self):
        return self.running

    def release(self):
        self.released = True


@pytest.fixture
def awake():
    class State:
        mode, working = "working", False
        holds = []

    state = State()
    state.holds = []

    def acquire():
        state.holds.append(Hold())
        return state.holds[-1]

    state.keeper = KeepAwake(lambda: state.mode, lambda: state.working, acquire)
    return state


def test_it_holds_during_work_and_lets_go_after_it(awake):
    awake.keeper.update()
    assert not awake.keeper.active
    awake.working = True
    awake.keeper.update()
    assert awake.keeper.active
    awake.working = False
    # The gap between two turns of a run does not end the hold.
    awake.keeper.update()
    assert awake.keeper.active
    for _ in range(keep_awake._LINGER_POLLS):
        awake.keeper.update()
    assert not awake.keeper.active
    assert len(awake.holds) == 1 and awake.holds[0].released


def test_modes(awake):
    awake.mode = "always"
    awake.keeper.update()
    assert awake.keeper.active
    awake.mode = "never"
    awake.working = True
    awake.keeper.update()
    assert not awake.keeper.active
    awake.mode = "working"
    awake.keeper.update()
    assert awake.keeper.active
    awake.keeper.stop()
    assert awake.holds[-1].released


def test_a_hold_the_system_ends_is_taken_again_a_few_times(awake):
    awake.mode = "always"
    for _ in range(10):
        awake.keeper.update()
        if awake.holds:
            awake.holds[-1].running = False
    assert len(awake.holds) == keep_awake._MAX_REFUSALS


@pytest.mark.parametrize("result", [None, OSError("denied")])
def test_a_system_without_the_feature_is_not_asked_forever(result):
    asked = []

    def acquire():
        asked.append(1)
        if isinstance(result, Exception):
            raise result
        return result

    keeper = KeepAwake(lambda: "always", lambda: True, acquire)
    for _ in range(10):
        keeper.update()
    assert not keeper.active and len(asked) == keep_awake._MAX_REFUSALS


@pytest.mark.skipif(sys.platform != "win32", reason="Windows power requests")
def test_windows_reports_the_request():
    import ctypes

    def system_required():
        state = ctypes.c_ulong()
        ctypes.WinDLL("powrprof").CallNtPowerInformation(
            16, None, 0, ctypes.byref(state), 4
        )
        return bool(state.value & 1)

    if system_required():
        pytest.skip("another program keeps this computer awake")
    hold = keep_awake._acquire()
    try:
        assert system_required()
    finally:
        hold.release()
    assert not system_required()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX tools")
def test_the_posix_tool_ends_with_this_process():
    import os

    command = keep_awake._hold_command()
    assert command is None or any(str(os.getpid()) in part for part in command)
