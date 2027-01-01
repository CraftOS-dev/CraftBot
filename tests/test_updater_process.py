"""scripts/updater.py on a real git checkout: it updates CraftBot, and puts
back the version it came from when a step fails."""

import importlib.util
import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "updater.py"
_spec = importlib.util.spec_from_file_location("craftbot_updater_script", SCRIPT)
updater_script = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(updater_script)

NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

# Stands in for CraftBot: writes the ready marker, notes which version runs.
RUN_PY = """
import pathlib, sys, time
state = pathlib.Path(sys.argv[1])
version = pathlib.Path("VERSION").read_text().strip()
with open(state / "starts.txt", "a") as f:
    f.write(version + chr(10))
if pathlib.Path("BROKEN_START").exists():
    sys.exit(3)
(state / ".agent-ready").write_text("1")
time.sleep(1)
"""
# The real one starts CraftBot at its end, and saves "no conda", unless told.
INSTALL_PY = """
import pathlib, sys
pathlib.Path("install_options.txt").write_text(" ".join(sys.argv[1:]))
if pathlib.Path("BROKEN_INSTALL").exists():
    print("No matching distribution found for nothing==9.9")
    sys.exit(1)
pathlib.Path("installed.txt").write_text(pathlib.Path("VERSION").read_text())
"""


def git(cwd, *args):
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        creationflags=NO_WINDOW,
    ).stdout.strip()


@pytest.fixture
def world(tmp_path):
    origin, root, state = (tmp_path / n for n in ("origin", "checkout", "state"))
    origin.mkdir()
    state.mkdir()
    git(origin, "init", "-q", "-b", "main")
    files = {
        "VERSION": "1.0.0",
        "run.py": textwrap.dedent(RUN_PY),
        "install.py": textwrap.dedent(INSTALL_PY),
        "SOUL.md": "shipped",
        ".gitignore": "installed.txt\ninstall_options.txt\nconfig.json\nupdater.log\n",
    }

    class World:
        def release(self, **changes):
            for name, text in {**files, **changes}.items():
                (origin / name).write_text(text)
            git(origin, "add", "-A")
            git(origin, "commit", "-q", "-m", changes.get("VERSION", "first"))

        def update(self, pid=None):
            if pid is None:
                ended = subprocess.Popen(
                    [sys.executable, "-c", ""], creationflags=NO_WINDOW
                )
                ended.wait()
                pid = ended.pid
            status = updater_script.Updater(
                root,
                state,
                "main",
                sys.executable,
                pid,
                [sys.executable, "run.py", str(state)],
                console=False,
            ).run()
            deadline = time.monotonic() + 20
            while not self.starts and time.monotonic() < deadline:
                time.sleep(0.1)
            return status

        @property
        def starts(self):
            try:
                return (state / "starts.txt").read_text().split()
            except OSError:
                return []

        @property
        def result(self):
            return json.loads((state / "update_result.json").read_text())

        @property
        def log(self):
            return (root / "updater.log").read_text(encoding="utf-8")

        def version(self):
            return (root / "VERSION").read_text()

    world = World()
    world.root, world.state, world.origin = root, state, origin
    world.release()
    git(tmp_path, "clone", "-q", str(origin), str(root))
    return world


def wait_for_starts(world, count):
    deadline = time.monotonic() + 20
    while len(world.starts) < count and time.monotonic() < deadline:
        time.sleep(0.1)
    return world.starts


def test_nothing_else_starts_craftbot_during_an_update(world):
    """The desktop icon and other apps wait for the holder of the start lock
    (craftbot.py _claim_start)."""
    read_lock = """
state = pathlib.Path("..") / "state"
(state / "seen.txt").write_text((state / ".opening.lock").read_text())
"""
    world.release(**{"VERSION": "1.1.0", "install.py": INSTALL_PY + read_lock})
    assert world.update() == "updated"
    assert (world.state / "seen.txt").read_text() == str(os.getpid())
    assert not (world.state / ".opening.lock").exists()


def test_an_update_installs_and_starts_the_new_version(world):
    world.release(VERSION="2.0.0")
    assert world.update() == "updated"
    assert world.version() == "2.0.0"
    assert (world.root / "installed.txt").read_text() == "2.0.0"
    assert world.starts == ["2.0.0"]
    assert world.result == {"status": "updated", "version": "2.0.0"}


@pytest.mark.parametrize("conda", [True, False])
def test_the_installer_keeps_the_kind_of_installation(world, conda):
    """It must not start CraftBot itself: it would wait for its end."""
    (world.root / "config.json").write_text(json.dumps({"use_conda": conda}))
    world.release(VERSION="2.0.0")
    assert world.update() == "updated"
    options = (world.root / "install_options.txt").read_text().split()
    assert options == ["--no-launch", *(["--conda"] if conda else [])]


def test_a_failed_install_goes_back(world):
    before = git(world.root, "rev-parse", "HEAD")
    world.release(VERSION="2.0.0", BROKEN_INSTALL="x")
    assert world.update() == "failed"
    assert git(world.root, "rev-parse", "HEAD") == before
    assert (world.root / "installed.txt").read_text() == "1.0.0"
    assert wait_for_starts(world, 1) == ["1.0.0"]
    # The user hears the outcome; why it failed is for the log.
    assert world.result == {"status": "failed", "version": "1.0.0"}
    assert "No matching distribution" in world.log


def test_a_version_that_does_not_start_goes_back(world):
    world.release(VERSION="2.0.0", BROKEN_START="x")
    assert world.update() == "failed"
    assert world.version() == "1.0.0"
    assert wait_for_starts(world, 2) == ["2.0.0", "1.0.0"]
    assert "exit code 3" in world.log


def test_without_a_network_the_old_version_starts_again(world):
    git(world.root, "remote", "set-url", "origin", str(world.root / "missing"))
    assert world.update() == "failed"
    assert wait_for_starts(world, 1) == ["1.0.0"]
    assert "UPDATE FAILED: git fetch failed" in world.log


def test_a_file_the_user_changed_is_kept(world):
    (world.root / "SOUL.md").write_text("mine")
    world.release(VERSION="2.0.0", BROKEN_INSTALL="x")
    assert world.update() == "failed"
    assert (world.root / "SOUL.md").read_text() == "mine"
    # An update that would replace it does not happen.
    world.release(VERSION="3.0.0", **{"SOUL.md": "new"})
    assert world.update() == "failed"
    assert (world.root / "SOUL.md").read_text() == "mine"
    assert world.version() == "1.0.0"


def test_it_waits_for_craftbot_to_stop(world):
    world.release(VERSION="2.0.0")
    running = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(3)"], creationflags=NO_WINDOW
    )
    started = time.monotonic()
    assert world.update(running.pid) == "updated"
    assert time.monotonic() - started >= 2


def test_the_hand_over_outlives_the_process_that_starts_it(world, tmp_path):
    """The command app/updater.py runs returns at once; the copy it leaves
    behind waits for CraftBot and does the update."""
    world.release(VERSION="2.0.0")
    craftbot = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(2)"], creationflags=NO_WINDOW
    )
    copy = tmp_path / "updater.py"
    copy.write_bytes(SCRIPT.read_bytes())
    subprocess.run(
        [
            sys.executable,
            str(copy),
            "--detach",
            *("--root", str(world.root), "--state", str(world.state)),
            *("--branch", "main", "--python", sys.executable),
            *("--pid", str(craftbot.pid)),
            "--",
            *(sys.executable, "run.py", str(world.state)),
        ],
        check=True,
        timeout=30,
        creationflags=NO_WINDOW,
    )
    craftbot.wait()  # reaped, as run.py is by its own parent
    assert wait_for_starts(world, 1) == ["2.0.0"]
    assert world.result["status"] == "updated"
