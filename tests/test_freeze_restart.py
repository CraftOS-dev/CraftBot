"""An agent that is still there but frozen is killed, so it is started again;
one that is slow, starting or exiting is left alone. Real processes, standard
library only: .github/workflows/startup.yml runs this on every system."""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app import instance, paths, supervisor

ROOT = Path(__file__).resolve().parents[1]
EVERY, LIMIT = 0.1, 2.0

#: An agent that starts, then does what the test puts in ``work``.
AGENT = """
import asyncio, re, sys, time
from pathlib import Path
from app import paths, supervisor

paths.AGENT_READY_FILE = Path(sys.argv[1])
supervisor.ALIVE_EVERY_S = {every}

async def main():
{before}
    paths.AGENT_READY_FILE.write_text("1")
    alive = asyncio.create_task(supervisor.show_alive())
    await asyncio.sleep(0.5)
{work}

asyncio.run(main())
"""


@pytest.fixture(autouse=True)
def configured_context_window():
    """Override the suite's model fixture: this must need only the stdlib."""


@pytest.fixture
def run(tmp_path, monkeypatch):
    marker = tmp_path / ".agent-ready"
    marker.write_text("1")  # left by an earlier agent
    monkeypatch.setattr(paths, "AGENT_READY_FILE", marker)
    monkeypatch.setattr(supervisor, "ALIVE_EVERY_S", EVERY)
    monkeypatch.setattr(supervisor, "FROZEN_AFTER_S", LIMIT)
    monkeypatch.setattr(instance, "read_pid_record", lambda: (4242, 1.0))
    monkeypatch.setattr(instance, "live_pid", lambda record: 4242)
    started = []

    def run(work, before=""):
        code = AGENT.format(
            every=EVERY,
            before=textwrap.indent(before, "    "),
            work=textwrap.indent(work, "    "),
        )
        started.append(
            subprocess.Popen([sys.executable, "-c", code, str(marker)], cwd=ROOT)
        )
        return supervisor.wait_for_agent(started[-1])

    yield run
    for process in started:
        process.kill()


@pytest.mark.parametrize(
    "freeze",
    [
        "time.sleep(60)",
        # Holds the interpreter lock: no other thread of the agent runs either.
        "re.match(r'(a+)+$', 'a' * 60 + 'b')",
    ],
    ids=["event-loop", "every-thread"],
)
def test_a_frozen_agent_is_killed(run, freeze):
    assert run(freeze) == supervisor.EXIT_FROZEN


def test_a_busy_agent_is_left_alone(run):
    work = "for _ in range(4):\n    time.sleep(0.7)\n    await asyncio.sleep(0.3)\n"
    assert run(work + "sys.exit(5)") == 5


def test_a_slow_start_is_not_a_freeze(run):
    assert run("sys.exit(5)", before="time.sleep(3)") == 5


def test_a_slow_exit_is_not_a_freeze(run):
    work = "alive.cancel()\nawait asyncio.sleep(0)\ntime.sleep(3)\nsys.exit(5)"
    assert run(work) == 5


def test_a_removed_marker_is_not_a_freeze(run):
    work = "alive.cancel()\npaths.AGENT_READY_FILE.unlink()\ntime.sleep(3)\nsys.exit(5)"
    assert run(work) == 5


def test_an_agent_nothing_would_start_again_is_left_alone(run, monkeypatch):
    """main.py run by hand."""
    monkeypatch.setattr(instance, "live_pid", lambda record: None)
    assert run("time.sleep(3)\nsys.exit(5)") == 5
