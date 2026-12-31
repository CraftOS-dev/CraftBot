"""Restarts the agent after a crash, and keeps a report of each crash.

main.py runs the agent (``python -m app.main``) as a child process and waits
for it. When the child dies on its own, main.py starts it again: after a
short pause that doubles with each failure, and not more than
``FAILURE_LIMIT`` failures in ``FAILURE_WINDOW_S``. Queued work survives a
crash in the trigger store, so the new process continues it.

An agent that is still there but frozen counts as a crash too: it shows every
``ALIVE_EVERY_S`` that its event loop runs, and is killed after
``FROZEN_AFTER_S`` without a sign. Not while it starts or exits: both can take
long.

Not a crash: an exit with code 0 (/exit, an update), Ctrl+C, and an agent
that never finished its first start (its error is on the screen, and it would
fail again). Nothing is restarted or reported either once the CraftBot that
started this process is gone or was replaced (app/instance.py).

Reports are text files in ``STATE_ROOT/crash_reports``; the newest
``MAX_REPORTS`` are kept. The next start says in the main chat that CraftBot
is back; the reports themselves stay in the folder.

Standard library only: main.py imports this before the agent's dependencies.
"""

from __future__ import annotations

import os
import platform
import signal
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from app import instance, paths

FAILURE_LIMIT = 6
FAILURE_WINDOW_S = 15 * 60
_FIRST_DELAY_S = 2.0
_MAX_DELAY_S = 30.0

#: Exit code after the last allowed failure. The systemd unit does not
#: restart CraftBot for it (craftbot.py).
EXIT_GAVE_UP = 86

ALIVE_EVERY_S = 10
FROZEN_AFTER_S = 5 * 60
#: The exit code run_agent gets for an agent that was killed because it froze.
EXIT_FROZEN = 87

MAX_REPORTS = 5
_LOG_TAIL_LINES = 80
_TRACEBACK_LINES = 200
_LINE_CHARS = 400

REPORTS_DIR: Path = paths.STATE_ROOT / "crash_reports"
#: Where the running agent's faulthandler writes when the process dies in
#: native code (app/main.py).
NATIVE_TRACEBACK_FILE: Path = REPORTS_DIR / "native_traceback.txt"
_SHOWN_FILE = "last_shown"

_WINDOWS_CODES = {
    0xC0000005: "access violation",
    0xC0000017: "out of memory",
    0xC000001D: "illegal instruction",
    0xC00000FD: "stack overflow",
    0xC0000142: "a DLL failed to start",
    0xC0000374: "heap corruption",
    0xC0000409: "fast fail",
}
_WINDOWS_CTRL_C = 0xC000013A


# ── Exit codes ──────────────────────────────────────────────────────────


def exit_status(code: int) -> int:
    """``code`` from subprocess as a value sys.exit passes on unchanged:
    a signal (negative on POSIX) becomes 128+n, a Windows status its signed
    form."""
    if os.name == "nt":
        return code - 2**32 if code >= 2**31 else code
    return 128 - code if code < 0 else code


def stopped_by_user(code: int) -> bool:
    """An exit that is not a failure: normal, or Ctrl+C."""
    return code in (0, -signal.SIGINT, 128 + signal.SIGINT, _WINDOWS_CTRL_C)


def describe_exit(code: int) -> str:
    if code == EXIT_FROZEN:
        return f"it did not respond for {FROZEN_AFTER_S // 60} minutes"
    if os.name == "nt":
        name = _WINDOWS_CODES.get(code)
        text = f"0x{code:08X}" if code >= 2**31 else str(code)
        return f"{name} (exit code {text})" if name else f"exit code {text}"
    if code < 0:
        try:
            return f"{signal.Signals(-code).name} (signal {-code})"
        except ValueError:
            return f"signal {-code}"
    return f"exit code {code}"


# ── Reports ─────────────────────────────────────────────────────────────


def _tail(path: Path, lines: int) -> List[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return [line.rstrip("\n")[:_LINE_CHARS] for line in deque(f, maxlen=lines)]
    except OSError:
        return []


def _newest_run_log() -> Optional[Path]:
    """all.log of the last process run (app/logger.py names its folder by the
    start time)."""
    runs = sorted((paths.STATE_ROOT / "logs").glob("[0-9]" * 14 + "/all.log"))
    return runs[-1] if runs else None


def write_report(code: int, started: float, version: str) -> Path:
    """Write the report of a crash that just happened; drop the oldest ones."""
    now = datetime.now()
    minutes = int((time.time() - started) // 60)
    parts = [
        "CraftBot crash report",
        f"Time: {now:%Y-%m-%d %H:%M:%S}",
        f"Cause: {describe_exit(code)}",
        f"Had been running for: {minutes // 60} h {minutes % 60} min",
        f"CraftBot: {version}",
        f"Python: {platform.python_version()}",
        f"System: {platform.platform()}",
    ]
    traceback = _tail(NATIVE_TRACEBACK_FILE, _TRACEBACK_LINES)
    if traceback:
        parts += ["", "Traceback of the crash", *traceback]
    log = _newest_run_log()
    if log is not None:
        parts += ["", f"Last lines of {log}", *_tail(log, _LOG_TAIL_LINES)]
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report = REPORTS_DIR / f"crash_{now:%Y%m%d%H%M%S}.txt"
    report.write_text("\n".join(parts) + "\n", encoding="utf-8")
    for old in _reports()[:-MAX_REPORTS]:
        try:
            old.unlink()
        except OSError:
            pass
    return report


def _reports() -> List[Path]:
    return sorted(REPORTS_DIR.glob("crash_*.txt"))


def new_reports() -> List[Path]:
    """The reports the user has not seen yet, oldest first."""
    try:
        last = (REPORTS_DIR / _SHOWN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        last = ""
    return [report for report in _reports() if report.name > last]


def take_new_reports() -> List[Path]:
    """``new_reports()``, and from now on they count as seen."""
    new = new_reports()
    if new:
        (REPORTS_DIR / _SHOWN_FILE).write_text(new[-1].name, encoding="utf-8")
    return new


# ── Freezes ─────────────────────────────────────────────────────────────


async def show_alive() -> None:
    """Runs in the agent from its ready marker on: gives the marker a new time
    for as long as the event loop runs. Cancelled when the agent exits, and
    the time 0 then says it is not watched any more."""
    import asyncio

    try:
        while True:
            _set_alive(None)
            await asyncio.sleep(ALIVE_EVERY_S)
    finally:
        _set_alive((0, 0))


def _set_alive(times: Optional[Tuple[int, int]]) -> None:
    try:
        os.utime(paths.AGENT_READY_FILE, times)
    except OSError:
        pass


def _alive_at() -> float:
    try:
        return paths.AGENT_READY_FILE.stat().st_mtime
    except OSError:
        return 0


def wait_for_agent(process: subprocess.Popen) -> int:
    """The exit code of a started agent; EXIT_FROZEN if it had to be killed."""
    frozen = threading.Event()
    threading.Thread(
        target=_kill_when_frozen, args=(process, _alive_at(), frozen), daemon=True
    ).start()
    code = process.wait()
    return EXIT_FROZEN if frozen.is_set() else code


def _kill_when_frozen(
    process: subprocess.Popen, before: float, frozen: threading.Event
) -> None:
    """``before`` is the time an earlier agent left on the marker: until it
    changes, this one is still starting."""
    last, silent = before, 0
    while True:
        # Rounds are counted, not clock time: a computer that slept for hours
        # is one round late, not frozen.
        time.sleep(ALIVE_EVERY_S)
        if process.poll() is not None:
            return
        now = _alive_at()
        silent = silent + 1 if now and now == last != before else 0
        last = now
        # Without the CraftBot that started it, nothing would start it again.
        if (
            silent * ALIVE_EVERY_S >= FROZEN_AFTER_S
            and instance.live_pid(instance.read_pid_record()) is not None
        ):
            frozen.set()
            process.kill()
            return


# ── Restart ─────────────────────────────────────────────────────────────


class Restarts:
    """How long to wait before the next start, or None to give up."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failures: List[float] = []

    def next_delay(self) -> Optional[float]:
        now = self._clock()
        self._failures = [t for t in self._failures if now - t < FAILURE_WINDOW_S]
        self._failures.append(now)
        count = len(self._failures)
        if count >= FAILURE_LIMIT:
            return None
        return min(_MAX_DELAY_S, _FIRST_DELAY_S * 2 ** (count - 1))


def run_agent(
    launch: Callable[[], int],
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Run the agent until it ends for good. ``launch`` runs one agent process
    and returns its exit code. Returns the exit status for this process."""
    owner = instance.read_pid_record()

    def owner_runs() -> bool:
        return (
            instance.live_pid(owner) is not None
            and instance.read_pid_record() == owner
        )

    restarts = Restarts(clock)
    was_ready = False
    while True:
        started = time.time()
        code = launch()
        # The marker names the agent process that finished its start.
        was_ready = was_ready or paths.AGENT_READY_FILE.is_file()
        if stopped_by_user(code) or not was_ready or owner is None:
            return exit_status(code)
        delay = restarts.next_delay()
        # Whoever stops CraftBot stops the agent a moment before this
        # process. The pause comes first, so a stop is not taken for a crash.
        sleep(delay or _FIRST_DELAY_S)
        if not owner_runs():
            return exit_status(code)
        try:
            report = write_report(code, started, _version())
            print(f"\nCraftBot stopped unexpectedly: {describe_exit(code)}.")
            print(f"  Report: {report}")
        except Exception as exc:  # never let the report stop the restart
            print(f"\nCraftBot stopped unexpectedly; no report written: {exc}")
        if delay is None:
            print(
                f"  It failed {FAILURE_LIMIT} times in "
                f"{FAILURE_WINDOW_S // 60} minutes and is not started again.",
                flush=True,
            )
            return EXIT_GAVE_UP
        print("  Starting it again.", flush=True)


def _version() -> str:
    from app.config import get_app_version

    return get_app_version()

