"""CraftBot updater — version checking, update, and restart logic.

This module is the single source of truth for all update operations.
Both the /update command and browser adapter handlers call into this module.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Awaitable, Callable, List, NamedTuple, Optional, Tuple


# ---------------------------------------------------------------------------
# Version helpers
# ---------------------------------------------------------------------------


def parse_version(version_str: str) -> Tuple[int, ...]:
    """Parse 'X.Y.Z' into an (X, Y, Z) integer tuple."""
    parts = version_str.strip().lstrip("vV").split(".")
    return tuple(int(p) for p in parts)


def is_newer(remote: str, local: str) -> bool:
    """Return True if *remote* version is strictly newer than *local*."""
    try:
        return parse_version(remote) > parse_version(local)
    except (ValueError, AttributeError):
        return False


class UpdateStatus(NamedTuple):
    """Result of an update check.

    ``branch`` is set only when the checkout sits off the update channel
    (a feature branch, or diverged from it). The UI uses it to explain why
    no update is offered instead of showing a misleading version comparison.
    """

    available: bool
    current: str
    latest: str
    branch: Optional[str] = None


# ---------------------------------------------------------------------------
# Remote version check
# ---------------------------------------------------------------------------

GITHUB_REPO = "CraftOS-dev/CraftBot"
GITHUB_TAGS_URL = f"https://api.github.com/repos/{GITHUB_REPO}/tags"
GITHUB_LATEST_RELEASE_URL = GITHUB_TAGS_URL
UPDATE_BRANCH = "main"
GIT_PROBE_TIMEOUT = 15

# Version file lookup on the remote branch, mirroring the order used by
# config.get_app_version so the reported version matches what the updated
# checkout will report once it restarts. settings.json is the user's runtime
# copy and is not tracked; the shipped default carries the version.
REMOTE_VERSION_SOURCES = ("VERSION", "app/config/settings.default.json")


#: Why perform_update refuses outside a git checkout. check_for_update offers
#: no update there.
NOT_SELF_UPDATABLE = (
    "This copy of CraftBot was not installed from a git checkout, so it "
    "cannot update itself. Install the new version the same way you "
    "installed this one."
)


def can_self_update(project_root: Path) -> bool:
    """True when the code root is a git work tree.

    The update path is git (scripts/updater.py). A Docker image, a ZIP
    download and a launcher-managed install have no .git, and an update
    could only fail there.
    """
    return (Path(project_root) / ".git").exists()


async def check_for_update() -> UpdateStatus:
    """Check whether a newer version is available on the update channel.

    ``main`` is the only update channel. For a git checkout it is the sole
    source of truth: being level with ``origin/main`` means up to date, even
    if a stray tag elsewhere sorts higher. Release tags are only consulted
    when the git probe is inconclusive — frozen builds and tarball installs,
    which have no checkout to compare against.

    Returns:
        UpdateStatus(available, current_version, latest_version, branch)
    """
    from app.config import get_app_version

    current = get_app_version()
    project_root = Path(__file__).resolve().parent.parent

    # Never offer an update this installation cannot apply.
    if not can_self_update(project_root):
        return UpdateStatus(False, current, current)

    source_update = await _check_source_update(project_root, current)
    if source_update is not None:
        return source_update

    return await _check_release_update(current)


async def _check_source_update(
    project_root: Path,
    current: str,
    branch: str = UPDATE_BRANCH,
) -> Optional[UpdateStatus]:
    """Check whether this git checkout is behind the update branch.

    Only a checkout sitting *on* the update branch is eligible for an update:
    updating runs ``git checkout main``, so offering it from a feature branch
    would switch the user off their work. Anything off-channel reports no
    update and names the branch instead.

    Returns ``None`` when the probe is inconclusive so callers can fall back to
    the release-tag check instead of blocking update checks on git-specific
    failures.
    """
    # A git-based update check is only meaningful in a source checkout. This
    # used to test sys.frozen as a proxy for that; the agent is no longer
    # frozen, so the test silently started passing and every installed
    # machine began spawning git processes that can only ever answer "not a
    # repository" - on machines that may not have git at all.
    from app import paths

    if not paths.is_dev_checkout():
        return None

    try:
        inside, _ = await _run_git(
            ["git", "rev-parse", "--is-inside-work-tree"], str(project_root)
        )
        if _decode_git_stdout(inside) != "true":
            return None

        head_branch_stdout, _ = await _run_git(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], str(project_root)
        )
        head_branch = _decode_git_stdout(head_branch_stdout)
        if head_branch != branch:
            return UpdateStatus(False, current, current, head_branch or "HEAD")

        await _run_git(
            ["git", "fetch", "origin", f"{branch}:refs/remotes/origin/{branch}"],
            str(project_root),
        )
        local_stdout, _ = await _run_git(
            ["git", "rev-parse", "HEAD"], str(project_root)
        )
        remote_stdout, _ = await _run_git(
            ["git", "rev-parse", f"origin/{branch}"], str(project_root)
        )

        local_revision = _decode_git_stdout(local_stdout)
        remote_revision = _decode_git_stdout(remote_stdout)
        if not local_revision or not remote_revision:
            return None
        if local_revision == remote_revision:
            return UpdateStatus(False, current, current)

        count_stdout, _ = await _run_git(
            [
                "git",
                "rev-list",
                "--left-right",
                "--count",
                f"HEAD...origin/{branch}",
            ],
            str(project_root),
        )
        ahead_text, behind_text = _decode_git_stdout(count_stdout).split()
        ahead = int(ahead_text)
        behind = int(behind_text)

        # Local commits on top of main: a ff-only pull cannot land, and the
        # checkout would need a merge the updater must not perform silently.
        if ahead > 0:
            return UpdateStatus(False, current, current, head_branch)

        if behind > 0:
            latest = await _remote_version(project_root, branch) or current
            return UpdateStatus(True, current, latest)

        return UpdateStatus(False, current, current)
    except Exception:
        return None


async def _remote_version(project_root: Path, branch: str) -> Optional[str]:
    """Read the app version recorded on ``origin/<branch>`` without checking out.

    Returns ``None`` if no version can be read, so callers fall back to the
    local version rather than displaying a placeholder.
    """
    for source in REMOTE_VERSION_SOURCES:
        try:
            stdout, _ = await _run_git(
                ["git", "show", f"origin/{branch}:{source}"], str(project_root)
            )
        except Exception:
            continue

        raw = _decode_git_stdout(stdout)
        if not raw:
            continue

        if source.endswith(".json"):
            try:
                version = json.loads(raw).get("version", "")
            except (json.JSONDecodeError, AttributeError):
                continue
        else:
            version = raw

        version = version.strip().lstrip("vV") if isinstance(version, str) else ""
        if version:
            return version

    return None


async def _check_release_update(current: str) -> UpdateStatus:
    """Check GitHub release tags against the local app version.

    Fallback path for installs with no git checkout to compare against.
    """
    import aiohttp

    try:
        headers = {"Accept": "application/vnd.github.v3+json"}
        async with aiohttp.ClientSession() as session:
            async with session.get(
                GITHUB_TAGS_URL,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                tags = await resp.json(content_type=None)
    except Exception:
        # Network error — treat as "no update available".
        return UpdateStatus(False, current, current)

    if not tags or not isinstance(tags, list):
        return UpdateStatus(False, current, current)

    # Find the highest semver tag. GitHub tags are not guaranteed sorted.
    latest = "0.0.0"
    for tag in tags:
        name = tag.get("name", "")
        try:
            if parse_version(name) > parse_version(latest):
                latest = name.strip().lstrip("vV")
        except (ValueError, AttributeError):
            continue

    if is_newer(latest, current):
        return UpdateStatus(True, current, latest)
    return UpdateStatus(False, current, current)


# ---------------------------------------------------------------------------
# Perform update
# ---------------------------------------------------------------------------

#: No chat may have worked for this long before CraftBot stops for the update.
QUIET_S = 3


class UpdateCancelled(Exception):
    """The user cancelled the update while it waited."""


def _changed() -> None:
    """Replaced by set_update_listener."""


def set_update_listener(listener: Callable[[], None]) -> None:
    """``listener`` is called after every change of ``update_state()``."""
    global _changed
    _changed = listener


class UpdateRun:
    """One update: waits for the work in progress, then hands over to
    scripts/updater.py and stops CraftBot."""

    def __init__(self, open_runs: Callable[[], int], shutdown: Callable[[], None]):
        self._open_runs = open_runs
        self._shutdown = shutdown
        self._now = False
        self._cancelled = False
        self.phase = "waiting"  # then "installing"
        self.sessions = open_runs()

    def start_now(self) -> None:
        """Do not wait: the work in progress stops with CraftBot."""
        self._now = True

    def cancel(self) -> None:
        if self.phase == "waiting":
            self._cancelled = True

    async def wait_for_work(self) -> None:
        """Return once every chat finished its work, or start_now was called."""
        quiet_polls = 0
        while not self._now:
            sessions = self._open_runs()
            if sessions != self.sessions:
                self.sessions = sessions
                _changed()
            quiet_polls = 0 if sessions else quiet_polls + 1
            if quiet_polls > QUIET_S:
                break
            await asyncio.sleep(1)
            if self._cancelled:
                raise UpdateCancelled()

    async def run(self, progress: Callable[[str], Awaitable[None]]) -> None:
        from app.i18n import tui

        _changed()
        await self.wait_for_work()
        self.phase = "installing"
        _changed()
        _launch_updater(Path(__file__).resolve().parent.parent)
        await progress(tui("update_restarting"))
        await asyncio.sleep(1)  # let the UI show the message
        self._shutdown()


_current: Optional[UpdateRun] = None


def current_update() -> Optional[UpdateRun]:
    """The update that waits or installs now, if any."""
    return _current


def update_state() -> dict:
    """The update in progress, for the interfaces: ``phase`` is "idle",
    "waiting" (for ``sessions`` chats) or "installing"."""
    if _current is None:
        return {"phase": "idle", "sessions": 0}
    waits = _current.phase == "waiting" and _current.sessions > 0
    return {
        "phase": "waiting" if waits else "installing",
        "sessions": _current.sessions,
    }


async def perform_update(
    progress: Callable[[str], Awaitable[None]],
    *,
    open_runs: Callable[[], int],
    shutdown: Callable[[], None],
    now: bool = False,
) -> None:
    """Update CraftBot once the work in progress is done, or ``now``.

    ``open_runs`` says how many chats work now; ``shutdown`` stops CraftBot
    the normal way, so its state is saved. Everything after that happens in
    scripts/updater.py, outside this process. Raises UpdateCancelled when
    the user cancels while it waits.
    """
    global _current

    if not can_self_update(Path(__file__).resolve().parent.parent):
        raise RuntimeError(NOT_SELF_UPDATABLE)
    if _current is not None:
        # Asked again: the user does not want to wait.
        _current.start_now()
        return
    _current = UpdateRun(open_runs, shutdown)
    if now:
        _current.start_now()
    try:
        await _current.run(progress)
    except BaseException:
        _current = None
        _changed()
        raise


def _start_command(root: Path) -> Tuple[int, List[str]]:
    """(pid, command) of the running run.py: what to wait for, and how to
    start CraftBot again the way the user started it."""
    import psutil

    from app import instance

    pid = instance.live_pid(instance.read_pid_record())
    if pid is not None:
        try:
            process = psutil.Process(pid)
            command = process.cmdline()
            entry = next(
                i for i, part in enumerate(command) if Path(part).name == "run.py"
            )
            return pid, [
                process.exe(),
                str(root / "run.py"),
                *command[entry + 1 :],
            ]
        except (StopIteration, psutil.Error):
            pass
    return os.getpid(), [sys.executable, str(root / "run.py")]


def _has_console_window() -> bool:
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def _launch_updater(root: Path) -> None:
    """Start scripts/updater.py from a copy outside the checkout: the update
    replaces the files of the checkout."""
    from app import paths

    source = root / "scripts" / "updater.py"
    if not source.is_file():
        raise RuntimeError(f"Updater script not found: {source}")
    copy = paths.STATE_ROOT / "run" / "updater.py"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(source.read_bytes())

    pid, start = _start_command(root)
    console = _has_console_window()
    # Started once more by itself, so it is no child of CraftBot's processes.
    prefix, detach = [], ["--detach"]
    if sys.platform.startswith("linux") and "--service" in start:
        # systemd ends every process of the service when CraftBot stops: the
        # updater needs a unit of its own, and starts the service again.
        prefix, detach = ["systemd-run", "--user", "--collect", "--quiet"], []
        start = ["systemctl", "--user", "start", "craftbot"]
    elif not console and "--tui" in start and "--backend-only" not in start:
        # The terminal the client ran in belongs to the user's shell again.
        start = [*start, "--backend-only"]
    command = [
        *prefix,
        sys.executable,
        str(copy),
        *detach,
        *("--root", str(root)),
        *("--state", str(paths.STATE_ROOT)),
        *("--branch", UPDATE_BRANCH),
        *("--python", sys.executable),
        *("--pid", str(pid)),
        *(["--console"] if console else []),
        "--",
        *start,
    ]
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    subprocess.run(
        command,
        cwd=str(paths.STATE_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        check=True,
        **kwargs,
    )


def _result_file() -> Path:
    """Where scripts/updater.py saves the outcome of an update."""
    from app import paths

    return paths.STATE_ROOT / "update_result.json"


def was_updated() -> bool:
    """This start follows an update, and the user was not told yet."""
    return _result_file().is_file()


def take_update_result() -> Optional[dict]:
    """The outcome of the last update, once."""
    path = _result_file()
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
    except (OSError, ValueError):
        return None
    return result if isinstance(result, dict) else None


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _decode_git_stdout(stdout: bytes) -> str:
    return stdout.decode("utf-8", errors="replace").strip()


async def _run_git(
    cmd: list, cwd: str, timeout: int = GIT_PROBE_TIMEOUT
) -> Tuple[bytes, bytes]:
    """Run a git command asynchronously; raise on non-zero exit."""
    env = os.environ.copy()
    env.setdefault("GIT_TERMINAL_PROMPT", "0")

    kwargs = {}
    if sys.platform == "win32":
        # Without this, spawning git.exe from this windowless process makes
        # Windows flash a new console window per invocation (visible to the
        # user every time an update check runs, e.g. on Settings page load).
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **kwargs,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        proc.kill()
        stdout, stderr = await proc.communicate()
        raise RuntimeError(
            f"{' '.join(cmd)} timed out after {timeout} seconds"
        ) from exc

    if proc.returncode != 0:
        err = (
            stderr.decode("utf-8", errors="replace").strip()
            or stdout.decode("utf-8", errors="replace").strip()
        )
        raise RuntimeError(
            f"{' '.join(cmd)} failed (exit {proc.returncode}): {err[:500]}"
        )
    return stdout, stderr
