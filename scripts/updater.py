#!/usr/bin/env python3
"""Installs an update of a git checkout while CraftBot is stopped.

app/updater.py starts a copy of this file, outside the checkout, and shuts
CraftBot down. The copy starts itself once more (``--detach``), so that it is
no child of the CraftBot it may have to end, and then:

1. waits for CraftBot to stop,
2. moves the checkout to the newest commit of the update branch,
3. installs the dependencies (install.py),
4. starts CraftBot again, the way it was started before,
5. watches that start until CraftBot is ready.

A step that fails puts the checkout and its dependencies back to the commit
it came from and starts that version, so an update never leaves the user
without CraftBot. The outcome is in ``STATE_ROOT/update_result.json``: the next
start says it in the main chat. Why a step failed is only in ``updater.log``.

Standard library only: it runs while the dependencies change.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

STOP_TIMEOUT_S = 90
#: A first start of a new version can download models, so only a start that
#: ended counts as failed; a slow one is left alone.
READY_TIMEOUT_S = 900
GIT_TIMEOUT_S = 300
INSTALL_TIMEOUT_S = 3600


class UpdateFailed(Exception):
    """A step failed; the message is for the log."""


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        SYNCHRONIZE, WAIT_TIMEOUT = 0x00100000, 0x102
        handle = kernel.OpenProcess(SYNCHRONIZE, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return
    import signal

    try:
        os.killpg(os.getpgid(pid), signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


class Updater:
    def __init__(
        self,
        root: Path,
        state: Path,
        branch: str,
        python: str,
        pid: int,
        start: List[str],
        console: bool,
    ) -> None:
        self.root, self.state, self.branch = root, state, branch
        self.python, self.pid = python, pid
        self.start_command, self.console = start, console
        self.log_file = root / "updater.log"
        self.start_lock = state / ".opening.lock"

    # ── Helpers ─────────────────────────────────────────────────────────

    def log(self, message: str) -> None:
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")

    def _run(self, command: List[str], timeout: float) -> str:
        """Run one step in the checkout. Its output goes to the log; raises
        UpdateFailed with its last line when it fails."""
        self.log("> " + " ".join(command))
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "PYTHONUTF8": "1"}
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            result = subprocess.run(
                command,
                cwd=self.root,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                creationflags=flags,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateFailed(f"{Path(command[0]).name}: {exc}") from exc
        output = result.stdout.decode("utf-8", errors="replace").strip()
        self.log(output)
        if result.returncode != 0:
            last = output.splitlines()[-1] if output else ""
            what = " ".join([Path(command[0]).stem, *command[1:2]])
            raise UpdateFailed(f"{what} failed: {last or result.returncode}")
        return output

    def _git(self, *args: str) -> str:
        return self._run(["git", *args], GIT_TIMEOUT_S)

    def _version(self) -> str:
        """What app.config.get_app_version reports for the checkout."""
        try:
            return (self.root / "VERSION").read_text(encoding="utf-8").strip()
        except OSError:
            pass
        try:
            defaults = self.root / "app" / "config" / "settings.default.json"
            return json.loads(defaults.read_text(encoding="utf-8"))["version"]
        except (OSError, ValueError, KeyError):
            return "?"

    def _save_result(self, status: str) -> None:
        """``version`` is the one that starts next."""
        (self.state / "update_result.json").write_text(
            json.dumps({"status": status, "version": self._version()}),
            encoding="utf-8",
        )

    # ── The start lock (craftbot.py _claim_start) ───────────────────────

    def _hold_starts(self) -> None:
        """Nothing else starts CraftBot while its files change: the desktop
        icon and other apps wait for the process that holds this lock."""
        try:
            self.start_lock.write_text(str(os.getpid()), encoding="utf-8")
        except OSError as exc:
            self.log(f"The start lock could not be written: {exc}")

    def _release_starts(self) -> None:
        try:
            if self.start_lock.read_text(encoding="utf-8").strip() == str(os.getpid()):
                self.start_lock.unlink()
        except OSError:
            pass

    # ── Steps ───────────────────────────────────────────────────────────

    def wait_for_stop(self) -> None:
        deadline = time.monotonic() + STOP_TIMEOUT_S
        while _alive(self.pid):
            if time.monotonic() > deadline:
                self.log(f"CraftBot (pid {self.pid}) did not stop; ending it")
                _kill_tree(self.pid)
                time.sleep(2)
                return
            time.sleep(0.5)

    def install(self) -> None:
        if not (self.root / "install.py").is_file():
            return
        # Without --no-launch, install.py starts CraftBot itself and waits for
        # it to end. Without --conda, it moves a conda installation to pip.
        options = ["--no-launch", *(["--conda"] if self._uses_conda() else [])]
        self._run([self.python, "install.py", *options], INSTALL_TIMEOUT_S)

    def _uses_conda(self) -> bool:
        if "--conda" in self.start_command or "--no-conda" in self.start_command:
            return "--conda" in self.start_command
        try:
            config = json.loads((self.root / "config.json").read_text(encoding="utf-8"))
            return config.get("use_conda") is True
        except (OSError, ValueError, AttributeError):
            return False

    def start(self) -> Optional[subprocess.Popen]:
        self.log("> " + " ".join(self.start_command))
        ready = self.state / ".agent-ready"
        ready.unlink(missing_ok=True)
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = (
                subprocess.CREATE_NEW_CONSOLE
                if self.console
                else subprocess.CREATE_NO_WINDOW
            )
        else:
            kwargs["start_new_session"] = True
        if os.name != "nt" or not self.console:
            log = open(self.state / "craftbot.log", "a", encoding="utf-8")
            kwargs.update(
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT
            )
        return subprocess.Popen(self.start_command, cwd=self.root, **kwargs)

    def wait_until_ready(self, process: subprocess.Popen) -> None:
        """Return when CraftBot is ready or only slow; raise when it ended."""
        ready = self.state / ".agent-ready"
        by_service = self.start_command[0] == "systemctl"
        deadline = time.monotonic() + READY_TIMEOUT_S
        while time.monotonic() < deadline:
            if ready.is_file():
                self.log("CraftBot is ready")
                return
            if process.poll() is not None and not by_service:
                raise UpdateFailed(
                    f"the new version did not start (exit code {process.returncode})"
                )
            time.sleep(1)
        if by_service:
            raise UpdateFailed("the new version did not start")
        self.log("CraftBot is still starting")

    def run(self) -> str:
        """Do the update. Returns the status it saved."""
        self.log("=" * 60)
        self._hold_starts()
        try:
            return self._update()
        finally:
            self._release_starts()

    def _update(self) -> str:
        self.wait_for_stop()
        before = None
        try:
            before = self._git("rev-parse", "HEAD")
            self._git("fetch", "origin", self.branch)
            self._git("merge", "--ff-only", "FETCH_HEAD")
            self.install()
            # Saved before the start, so the new version finds it.
            self._save_result("updated")
            process = self.start()
            try:
                self.wait_until_ready(process)
            except UpdateFailed:
                _kill_tree(process.pid)
                time.sleep(2)
                raise
            return "updated"
        except UpdateFailed as failure:
            self.log(f"UPDATE FAILED: {failure}")
            self.go_back(before)
            self._save_result("failed")
            self.start()
            return "failed"

    def go_back(self, before: Optional[str]) -> None:
        """Put the checkout and its dependencies back to ``before``. Files the
        user changed are kept (reset --keep refuses rather than drop them)."""
        try:
            if before and self._git("rev-parse", "HEAD") != before:
                self._git("reset", "--keep", before)
                self.install()
        except UpdateFailed as exc:
            self.log(f"Going back failed: {exc}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--branch", required=True)
    parser.add_argument("--python", required=True)
    parser.add_argument("--pid", required=True, type=int)
    parser.add_argument("--console", action="store_true")
    parser.add_argument("--detach", action="store_true")
    parser.add_argument("start", nargs="+", help="the command that starts CraftBot")
    args = parser.parse_args(argv)
    if args.detach:
        rest = [a for a in (argv or sys.argv[1:]) if a != "--detach"]
        flags = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if os.name == "nt"
            else {"start_new_session": True}
        )
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), *rest],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **flags,
        )
        return 0
    updater = Updater(
        args.root,
        args.state,
        args.branch,
        args.python,
        args.pid,
        args.start,
        args.console,
    )
    try:
        return 0 if updater.run() == "updated" else 1
    except Exception as exc:
        updater.log(f"UPDATER STOPPED: {type(exc).__name__}: {exc}")
        raise


if __name__ == "__main__":
    sys.exit(main())
