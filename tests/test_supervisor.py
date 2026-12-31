"""The agent is started again after a crash, within limits, and each crash
leaves a report that the next start shows once."""

import asyncio
import os
import signal

import pytest

from app import instance, paths, supervisor

ACCESS_VIOLATION = 0xC0000005 if os.name == "nt" else -signal.SIGSEGV
CTRL_C = 0xC000013A if os.name == "nt" else -signal.SIGINT
OWNER = (4242, 1000.0)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A CraftBot whose agent exits with the codes a test queues."""

    class World:
        codes = []
        launches = 0
        slept = []
        now = 0.0
        ready = True
        owner = OWNER

        def launch(self):
            self.launches += 1
            marker = paths.AGENT_READY_FILE
            marker.write_text("1") if self.ready else marker.unlink(missing_ok=True)
            return self.codes.pop(0)

        def sleep(self, seconds):
            self.slept.append(seconds)
            self.now += seconds

        def run(self):
            return supervisor.run_agent(
                self.launch, sleep=self.sleep, clock=lambda: self.now
            )

    world = World()
    world.codes, world.slept = [], []
    monkeypatch.setattr(paths, "STATE_ROOT", tmp_path)
    monkeypatch.setattr(paths, "AGENT_READY_FILE", tmp_path / ".agent-ready")
    reports = tmp_path / "crash_reports"
    monkeypatch.setattr(supervisor, "REPORTS_DIR", reports)
    monkeypatch.setattr(
        supervisor, "NATIVE_TRACEBACK_FILE", reports / "native_traceback.txt"
    )
    monkeypatch.setattr(instance, "read_pid_record", lambda: world.owner)
    monkeypatch.setattr(
        instance, "live_pid", lambda record: record[0] if record else None
    )
    return world


def _reports():
    return sorted(supervisor.REPORTS_DIR.glob("crash_*.txt"))


def test_a_crashed_agent_is_started_again(world):
    world.codes = [ACCESS_VIOLATION, 1, 0]
    assert world.run() == 0
    assert world.launches == 3
    assert world.slept == [2.0, 4.0]
    assert len(_reports()) >= 1


@pytest.mark.parametrize("code", [0, CTRL_C])
def test_a_normal_end_is_not_a_crash(world, code):
    world.codes = [code]
    assert world.run() == supervisor.exit_status(code)
    assert world.launches == 1 and not _reports()


def test_a_first_start_that_fails_is_not_repeated(world):
    world.ready = False
    world.codes = [1]
    assert world.run() == 1
    assert world.launches == 1 and not _reports()


def test_a_start_that_fails_after_a_crash_counts_as_a_failure(world):
    world.codes = [1, 1, 0]
    real = world.launch

    def launch():
        world.ready = world.launches == 0
        return real()

    world.launch = launch
    assert world.run() == 0
    assert world.launches == 3


def test_it_gives_up_after_the_limit(world):
    world.codes = [1] * 20
    assert world.run() == supervisor.EXIT_GAVE_UP
    assert world.launches == supervisor.FAILURE_LIMIT
    assert world.slept == [2.0, 4.0, 8.0, 16.0, 30.0, 2.0]


def test_a_frozen_agent_is_started_again_and_the_report_says_so(world):
    world.codes = [supervisor.EXIT_FROZEN, 0]
    assert world.run() == 0
    assert world.launches == 2
    text = _reports()[0].read_text(encoding="utf-8")
    assert "Cause: it did not respond for 5 minutes" in text


def test_rare_crashes_never_reach_the_limit(world):
    world.codes = [1] * 12 + [0]
    real = world.launch

    def launch():
        world.now += 3600
        return real()

    world.launch = launch
    assert world.run() == 0
    assert set(world.slept) == {2.0}


@pytest.mark.parametrize("change", ["gone", "replaced"])
def test_a_stop_is_not_taken_for_a_crash(world, change):
    """`craftbot.py stop` ends the agent a moment before this process."""
    world.codes = [1, 0]

    def sleep(_seconds):
        world.owner = None if change == "gone" else (5555, 2000.0)

    world.sleep = sleep
    assert world.run() == 1
    assert world.launches == 1 and not _reports()


def test_main_py_started_by_hand_only_runs_the_agent(world):
    world.owner = None
    world.codes = [1]
    assert world.run() == 1
    assert world.launches == 1 and not _reports()


def test_the_report_says_what_happened(world, tmp_path):
    for run, line in (("20260101000000", "old run"), ("20260102000000", "last words")):
        log = tmp_path / "logs" / run / "all.log"
        log.parent.mkdir(parents=True)
        log.write_text(f"{line}\n", encoding="utf-8")
    supervisor.REPORTS_DIR.mkdir()
    supervisor.NATIVE_TRACEBACK_FILE.write_text("File core.py, line 7 in decode")
    report = supervisor.write_report(ACCESS_VIOLATION, 0.0, "9.9.9")
    text = report.read_text(encoding="utf-8")
    assert supervisor.describe_exit(ACCESS_VIOLATION) in text
    assert "9.9.9" in text and "line 7 in decode" in text
    assert "last words" in text and "old run" not in text


def test_only_the_newest_reports_stay_and_each_is_shown_once(world):
    supervisor.REPORTS_DIR.mkdir()
    for n in range(1, 8):
        (supervisor.REPORTS_DIR / f"crash_2025010{n}000000.txt").write_text("x")
    supervisor.write_report(1, 0.0, "1")
    assert len(_reports()) == supervisor.MAX_REPORTS
    assert supervisor.new_reports() == _reports()
    assert supervisor.take_new_reports() == _reports()
    assert supervisor.new_reports() == supervisor.take_new_reports() == []


def test_a_crash_is_one_short_message_in_the_chat(world, monkeypatch):
    from types import SimpleNamespace

    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    shown = []

    async def display(*message):
        shown.append(message)

    named = SimpleNamespace(state=SimpleNamespace(agent_name="Sage"))
    monkeypatch.setattr("app.onboarding.onboarding_manager", named)
    supervisor.REPORTS_DIR.mkdir()
    for n in (1, 2):  # it can crash again before it is ready
        (supervisor.REPORTS_DIR / f"crash_2025010{n}000000.txt").write_text("log")
    adapter = SimpleNamespace(_display_chat_message=display)
    for _start in range(2):
        asyncio.run(BrowserAdapter._report_crashes(adapter))
    ((sender, message, style),) = shown
    assert (sender, style) == ("Sage", "agent")
    assert "\n" not in message and "crash_" not in message


def test_exit_codes_pass_through_a_parent_process():
    """main.py ends with the agent's code: the real one must arrive."""
    import subprocess
    import sys

    code = ACCESS_VIOLATION
    child = subprocess.run(
        [sys.executable, "-c", f"import sys; sys.exit({supervisor.exit_status(code)})"]
    )
    assert child.returncode == (code if os.name == "nt" else 128 - code)
