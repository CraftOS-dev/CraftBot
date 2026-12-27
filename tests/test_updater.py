# -*- coding: utf-8 -*-

import asyncio
import json
from pathlib import Path

import pytest

from app import updater


INSIDE_WORK_TREE = ("git", "rev-parse", "--is-inside-work-tree")
CURRENT_BRANCH = ("git", "rev-parse", "--abbrev-ref", "HEAD")
FETCH_MAIN = ("git", "fetch", "origin", "main:refs/remotes/origin/main")
HEAD = ("git", "rev-parse", "HEAD")
ORIGIN_MAIN = ("git", "rev-parse", "origin/main")
COUNT_MAIN = ("git", "rev-list", "--left-right", "--count", "HEAD...origin/main")
SHOW_VERSION_FILE = ("git", "show", "origin/main:VERSION")
SHOW_SETTINGS_FILE = ("git", "show", "origin/main:app/config/settings.default.json")

LOCAL_REVISION = b"1111111111111111111111111111111111111111\n"
REMOTE_REVISION = b"2222222222222222222222222222222222222222\n"
LOCAL_AHEAD_REVISION = b"3333333333333333333333333333333333333333\n"

ON_MAIN = {INSIDE_WORK_TREE: b"true\n", CURRENT_BRANCH: b"main\n"}


def run(coro):
    return asyncio.run(coro)


def stub_git(monkeypatch, responses):
    calls = []

    async def fake_run_git(cmd, cwd):
        key = tuple(cmd)
        calls.append(key)
        if key not in responses:
            raise AssertionError(f"unexpected git command: {cmd}")
        return responses[key], b""

    monkeypatch.setattr(updater, "_run_git", fake_run_git)
    return calls


def test_source_update_reports_remote_version_when_behind(monkeypatch, tmp_path):
    """Behind main: report main's own version, with no commit suffix."""
    calls = stub_git(
        monkeypatch,
        {
            **ON_MAIN,
            FETCH_MAIN: b"",
            HEAD: LOCAL_REVISION,
            ORIGIN_MAIN: REMOTE_REVISION,
            COUNT_MAIN: b"0\t3\n",
            SHOW_VERSION_FILE: b"1.4.1\n",
        },
    )

    result = run(updater._check_source_update(tmp_path, "1.3.4", branch="main"))

    assert result == updater.UpdateStatus(True, "1.3.4", "1.4.1", None)
    assert FETCH_MAIN in calls


def test_source_update_falls_back_to_settings_default_for_remote_version(
    monkeypatch, tmp_path
):
    """No VERSION file on main: read the version out of settings.default.json."""

    async def fake_run_git(cmd, cwd):
        key = tuple(cmd)
        if key == SHOW_VERSION_FILE:
            raise RuntimeError("path 'VERSION' does not exist in 'origin/main'")
        responses = {
            **ON_MAIN,
            FETCH_MAIN: b"",
            HEAD: LOCAL_REVISION,
            ORIGIN_MAIN: REMOTE_REVISION,
            COUNT_MAIN: b"0\t3\n",
            SHOW_SETTINGS_FILE: b'{"version": "1.4.1"}',
        }
        if key not in responses:
            raise AssertionError(f"unexpected git command: {cmd}")
        return responses[key], b""

    monkeypatch.setattr(updater, "_run_git", fake_run_git)

    result = run(updater._check_source_update(tmp_path, "1.3.4", branch="main"))

    assert result == updater.UpdateStatus(True, "1.3.4", "1.4.1", None)


def test_source_update_keeps_local_version_when_remote_version_unreadable(
    monkeypatch, tmp_path
):
    """An unreadable remote version must not produce a placeholder string."""

    async def fake_run_git(cmd, cwd):
        key = tuple(cmd)
        if key in (SHOW_VERSION_FILE, SHOW_SETTINGS_FILE):
            raise RuntimeError("no such path")
        responses = {
            **ON_MAIN,
            FETCH_MAIN: b"",
            HEAD: LOCAL_REVISION,
            ORIGIN_MAIN: REMOTE_REVISION,
            COUNT_MAIN: b"0\t3\n",
        }
        if key not in responses:
            raise AssertionError(f"unexpected git command: {cmd}")
        return responses[key], b""

    monkeypatch.setattr(updater, "_run_git", fake_run_git)

    assert run(
        updater._check_source_update(tmp_path, "1.3.4", branch="main")
    ) == updater.UpdateStatus(True, "1.3.4", "1.3.4", None)


def test_source_update_reports_no_update_when_level_with_main(monkeypatch, tmp_path):
    stub_git(
        monkeypatch,
        {
            **ON_MAIN,
            FETCH_MAIN: b"",
            HEAD: LOCAL_REVISION,
            ORIGIN_MAIN: LOCAL_REVISION,
        },
    )

    assert run(
        updater._check_source_update(tmp_path, "1.3.4", branch="main")
    ) == updater.UpdateStatus(False, "1.3.4", "1.3.4", None)


def test_source_update_declines_when_ahead_of_main(monkeypatch, tmp_path):
    """Local commits on main: ff-only cannot land, so offer nothing."""
    stub_git(
        monkeypatch,
        {
            **ON_MAIN,
            FETCH_MAIN: b"",
            HEAD: LOCAL_AHEAD_REVISION,
            ORIGIN_MAIN: REMOTE_REVISION,
            COUNT_MAIN: b"2\t0\n",
        },
    )

    assert run(
        updater._check_source_update(tmp_path, "1.3.4", branch="main")
    ) == updater.UpdateStatus(False, "1.3.4", "1.3.4", "main")


def test_source_update_declines_off_the_update_branch(monkeypatch, tmp_path):
    """A feature branch must never be offered an update that checks out main."""
    calls = stub_git(
        monkeypatch,
        {INSIDE_WORK_TREE: b"true\n", CURRENT_BRANCH: b"V1.4.2\n"},
    )

    assert run(
        updater._check_source_update(tmp_path, "1.4.2", branch="main")
    ) == updater.UpdateStatus(False, "1.4.2", "1.4.2", "V1.4.2")
    # Bails out before touching the network.
    assert FETCH_MAIN not in calls


def test_source_update_returns_none_outside_git_checkout(monkeypatch, tmp_path):
    async def fake_run_git(cmd, cwd):
        raise RuntimeError("not a git checkout")

    monkeypatch.setattr(updater, "_run_git", fake_run_git)

    assert run(updater._check_source_update(tmp_path, "1.3.4", branch="main")) is None


def test_check_for_update_prefers_the_checkout_over_release_tags(monkeypatch):
    """main is the source of truth: a higher stray tag must not override it."""

    async def level_with_main(project_root, current, branch=updater.UPDATE_BRANCH):
        return updater.UpdateStatus(False, current, current)

    async def newer_release_check(current):
        raise AssertionError("release check should not run for a git checkout")

    monkeypatch.setattr("app.config.get_app_version", lambda: "1.3.4")
    monkeypatch.setattr(updater, "_check_source_update", level_with_main)
    monkeypatch.setattr(updater, "_check_release_update", newer_release_check)

    assert run(updater.check_for_update()) == updater.UpdateStatus(
        False, "1.3.4", "1.3.4", None
    )


def test_check_for_update_reports_source_checkout_update(monkeypatch):
    async def fake_source_update(project_root, current, branch=updater.UPDATE_BRANCH):
        return updater.UpdateStatus(True, current, "1.4.1")

    async def unused_release_check(current):
        raise AssertionError("release check should not run for a git checkout")

    # A git checkout, whatever the folder the tests run from is.
    monkeypatch.setattr(updater, "can_self_update", lambda root: True)
    monkeypatch.setattr("app.config.get_app_version", lambda: "1.3.4")
    monkeypatch.setattr(updater, "_check_source_update", fake_source_update)
    monkeypatch.setattr(updater, "_check_release_update", unused_release_check)

    assert run(updater.check_for_update()) == updater.UpdateStatus(
        True, "1.3.4", "1.4.1", None
    )


def test_check_for_update_falls_back_to_release_tags(monkeypatch):
    """No checkout to compare against (frozen build): use the tag list."""

    async def no_source_update(project_root, current, branch=updater.UPDATE_BRANCH):
        return None

    async def fake_release_check(current):
        return updater.UpdateStatus(True, current, "1.3.5")

    # A git checkout, whatever the folder the tests run from is.
    monkeypatch.setattr(updater, "can_self_update", lambda root: True)
    monkeypatch.setattr("app.config.get_app_version", lambda: "1.3.4")
    monkeypatch.setattr(updater, "_check_source_update", no_source_update)
    monkeypatch.setattr(updater, "_check_release_update", fake_release_check)

    assert run(updater.check_for_update()) == updater.UpdateStatus(
        True, "1.3.4", "1.3.5", None
    )


async def _no_progress(_message):
    return None


@pytest.fixture
def update_run(monkeypatch):
    """perform_update with a fake agent; nothing is launched or stopped."""

    class Run:
        busy = 0
        events = []

        def start(self, **options):
            return updater.perform_update(
                _no_progress,
                open_runs=lambda: self.busy,
                shutdown=lambda: self.events.append("stopped"),
                **options,
            )

    fake = Run()
    fake.events = []
    monkeypatch.setattr(updater, "_current", None)
    monkeypatch.setattr(updater, "can_self_update", lambda root: True)
    monkeypatch.setattr(
        updater, "_launch_updater", lambda root: fake.events.append("launched")
    )
    monkeypatch.setattr(updater, "QUIET_S", 0)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(updater.asyncio, "sleep", lambda _s: real_sleep(0.01))
    states = []
    updater.set_update_listener(lambda: states.append(updater.update_state()))
    fake.states = states
    yield fake
    updater.set_update_listener(lambda: None)


def test_an_update_waits_until_every_chat_is_done(update_run):
    async def scenario():
        update_run.busy = 2
        task = asyncio.create_task(update_run.start())
        await asyncio.sleep(0.1)
        assert update_run.events == []
        assert updater.update_state() == {"phase": "waiting", "sessions": 2}
        update_run.busy = 1
        await asyncio.sleep(0.1)
        assert updater.update_state() == {"phase": "waiting", "sessions": 1}
        update_run.busy = 0
        await task

    run(scenario())
    assert update_run.events == ["launched", "stopped"]
    # Never "waiting for 0 chats".
    assert update_run.states[-1] == {"phase": "installing", "sessions": 0}
    assert {"phase": "waiting", "sessions": 0} not in update_run.states


def test_the_user_can_start_a_waiting_update_now(update_run):
    async def scenario():
        update_run.busy = 1
        task = asyncio.create_task(update_run.start())
        await asyncio.sleep(0.05)
        updater.current_update().start_now()
        await task

    run(scenario())
    assert update_run.events == ["launched", "stopped"]


def test_an_update_asked_for_now_does_not_wait(update_run):
    update_run.busy = 3
    run(update_run.start(now=True))
    assert update_run.events == ["launched", "stopped"]


def test_the_user_can_cancel_a_waiting_update(update_run):
    async def scenario():
        update_run.busy = 1
        task = asyncio.create_task(update_run.start())
        await asyncio.sleep(0.05)
        updater.current_update().cancel()
        with pytest.raises(updater.UpdateCancelled):
            await task

    run(scenario())
    assert update_run.events == []
    assert updater.update_state()["phase"] == "idle"
    assert update_run.states[-1]["phase"] == "idle"


def test_an_updater_that_cannot_start_leaves_craftbot_running(update_run, monkeypatch):
    def fail(root):
        raise RuntimeError("no script")

    monkeypatch.setattr(updater, "_launch_updater", fail)
    with pytest.raises(RuntimeError, match="no script"):
        run(update_run.start())
    assert update_run.events == [] and updater.update_state()["phase"] == "idle"


@pytest.fixture
def launched(monkeypatch, tmp_path):
    """The command _launch_updater runs, for a CraftBot started as given."""
    from app import instance, paths

    monkeypatch.setattr(paths, "STATE_ROOT", tmp_path)

    def launch(platform, *command, console=False):
        import psutil

        class Process:
            def __init__(self, pid):
                pass

            def cmdline(self):
                return list(command)

            def exe(self):
                return "/env/python"

        ran = {}
        monkeypatch.setattr(updater.sys, "platform", platform)
        monkeypatch.setattr(updater, "_has_console_window", lambda: console)
        monkeypatch.setattr(instance, "read_pid_record", lambda: (77, 1.0))
        monkeypatch.setattr(instance, "live_pid", lambda record: 77)
        monkeypatch.setattr(psutil, "Process", Process)
        monkeypatch.setattr(
            updater.subprocess, "run", lambda args, **kw: ran.update(args=args, **kw)
        )
        updater._launch_updater(Path(__file__).resolve().parent.parent)
        return ran["args"]

    return launch


def _start_of(args):
    return args[args.index("--") + 1 :]


def test_craftbot_starts_again_the_way_it_was_started(launched, tmp_path):
    args = launched("darwin", "python", "run.py", "--conda", "--backend-port", "8926")
    root = str(Path(__file__).resolve().parent.parent / "run.py")
    assert _start_of(args) == [
        "/env/python",
        root,
        "--conda",
        "--backend-port",
        "8926",
    ]
    assert args[:3] == [
        updater.sys.executable,
        str(tmp_path / "run" / "updater.py"),
        "--detach",
    ]
    assert args[args.index("--pid") + 1] == "77" and "--console" not in args


def test_a_terminal_edition_without_its_console_starts_its_backend(launched):
    start = _start_of(launched("linux", "python3", "run.py", "--tui"))
    assert start[2:] == ["--tui", "--backend-only"]
    start = _start_of(launched("win32", "python", "run.py", "--tui", console=True))
    assert start[2:] == ["--tui"]


def test_a_systemd_service_is_started_by_systemd(launched):
    args = launched("linux", "python3", "run.py", "--service")
    assert args[0] == "systemd-run" and "--detach" not in args
    assert _start_of(args) == ["systemctl", "--user", "start", "craftbot"]


def test_the_outcome_is_reported_once(monkeypatch, tmp_path):
    from app import paths

    monkeypatch.setattr(paths, "STATE_ROOT", tmp_path)
    assert updater.take_update_result() is None
    (tmp_path / "update_result.json").write_text('{"status": "updated"}')
    assert updater.take_update_result() == {"status": "updated"}
    assert updater.take_update_result() is None


def test_no_update_is_offered_where_git_cannot_apply_it(monkeypatch):
    """Docker images, ZIP downloads and managed installs have no .git."""

    async def must_not_probe(*args, **kwargs):
        raise AssertionError("no update check for an install without git")

    monkeypatch.setattr("app.config.get_app_version", lambda: "1.3.4")
    monkeypatch.setattr(updater, "can_self_update", lambda root: False)
    monkeypatch.setattr(updater, "_check_source_update", must_not_probe)
    monkeypatch.setattr(updater, "_check_release_update", must_not_probe)

    assert run(updater.check_for_update()) == updater.UpdateStatus(
        False, "1.3.4", "1.3.4", None
    )


def test_perform_update_refuses_without_git_and_keeps_running(update_run, monkeypatch):
    monkeypatch.setattr(updater, "can_self_update", lambda root: False)
    with pytest.raises(RuntimeError, match="cannot update itself"):
        run(update_run.start())
    assert update_run.events == []


def test_can_self_update_needs_a_git_work_tree(tmp_path):
    assert updater.can_self_update(tmp_path) is False


@pytest.mark.parametrize("status", ["updated", "failed"])
def test_the_outcome_is_one_short_message(monkeypatch, tmp_path, status):
    from types import SimpleNamespace

    from app import paths
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    shown = []

    async def display(*message):
        shown.append(message)

    named = SimpleNamespace(state=SimpleNamespace(agent_name="Sage"))
    monkeypatch.setattr("app.onboarding.onboarding_manager", named)
    monkeypatch.setattr(paths, "STATE_ROOT", tmp_path)
    (tmp_path / "update_result.json").write_text(
        json.dumps({"status": status, "version": "1.5.1"})
    )
    assert updater.was_updated()
    adapter = SimpleNamespace(_display_chat_message=display)
    for _start in range(2):
        run(BrowserAdapter._report_update(adapter))
    ((sender, message, style),) = shown
    assert (sender, style) == ("Sage", "agent")
    assert "1.5.1" in message and "\n" not in message
    assert not updater.was_updated()
