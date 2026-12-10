# -*- coding: utf-8 -*-
"""
core.impl.action.cancellation

Per-session registry of kill handles for force-stopping a run.

Cancelling a turn's asyncio task aborts LLM calls and async actions, but it
cannot reach real OS work already in flight: a shell command spawned by
``run_shell`` (blocking a pool thread in ``communicate()``) or the python
child of a sandboxed action (spawned inside a ProcessPoolExecutor worker).
This module is the one place such work is registered so a user stop can
kill it.

Two mechanisms, one kill call:

- ``register_process`` / ``unregister_process``: in-process registry of
  ``subprocess.Popen`` handles, used by actions running in the main process
  (thread-pool actions like ``run_shell``).
- ``mark_subprocess`` / ``unmark_subprocess``: pid marker FILES under the
  system temp dir, used by code running in a DIFFERENT process (the
  sandboxed-action pool worker) where no in-memory registry can be shared.
  A marker records the pid AND its start time: a marker can outlive its
  process (crash, reboot), and by then the OS may have handed the pid to an
  unrelated program. A marker is only acted on while both still match.

``kill_session_processes(session_id)`` kills both kinds, entire process
trees included, and is safe to call at any time (missing/exited processes
are ignored). It is blocking (taskkill / killpg) — call it from a worker
thread, not the event loop.

``link_child_session(owner, session_id)`` puts a sub-agent's session under
the key that runs it (the spawning session, or the background task it runs
as): killing the owner kills the sub-agent's processes too.

``was_killed(proc)`` lets an action that holds a registered handle tell a
stop apart from its own command failing: both end in a non-zero exit code.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import weakref
from pathlib import Path
from typing import Dict, Optional, Set

from agent_core.utils.logger import logger

_lock = threading.Lock()
# session_id -> {pid: Popen}. Popen handles registered by in-process actions.
_procs: Dict[str, Dict[int, subprocess.Popen]] = {}
# Handles a stop killed. Weak: an entry lasts only as long as its action
# still holds the handle, so nothing here needs clearing.
_killed: "weakref.WeakSet[subprocess.Popen]" = weakref.WeakSet()
# owner key -> the sub-agent sessions a kill of the owner reaches.
_children: Dict[str, Set[str]] = {}


def _marker_dir(session_id: str) -> Path:
    return Path(tempfile.gettempdir()) / "craftbot_run_cancel" / session_id


# ─────────────────────── In-process Popen registry ───────────────────────


def register_process(session_id: str, proc: subprocess.Popen) -> None:
    """Register a live child process as killable when this session is stopped."""
    if not session_id or proc is None or proc.pid is None:
        return
    with _lock:
        _procs.setdefault(session_id, {})[proc.pid] = proc


def unregister_process(session_id: str, proc: subprocess.Popen) -> None:
    """Remove a child process from the kill set (it finished normally)."""
    if not session_id or proc is None or proc.pid is None:
        return
    with _lock:
        session = _procs.get(session_id)
        if session:
            session.pop(proc.pid, None)
            if not session:
                _procs.pop(session_id, None)


def link_child_session(owner: str, session_id: str) -> None:
    """Make a kill of ``owner`` also kill ``session_id``'s processes (a
    sub-agent's session, under the session or task that runs it)."""
    if not owner or not session_id or owner == session_id:
        return
    with _lock:
        _children.setdefault(owner, set()).add(session_id)


def unlink_child_session(owner: str, session_id: str) -> None:
    """Undo ``link_child_session`` (the sub-agent ended)."""
    with _lock:
        children = _children.get(owner)
        if children:
            children.discard(session_id)
            if not children:
                _children.pop(owner, None)


def was_killed(proc: subprocess.Popen) -> bool:
    """Whether a user stop killed this process, so its exit is not a failure."""
    with _lock:
        return proc in _killed


# ─────────────────────── Cross-process pid markers ───────────────────────

# psutil's create_time can wobble by a fraction of a second between reads.
_START_TIME_TOLERANCE_S = 1.0


def _start_time(pid: int) -> Optional[float]:
    """When `pid` started, or None if it is gone or can't be inspected."""
    try:
        import psutil

        return psutil.Process(pid).create_time()
    except Exception:
        return None


def _marker_still_ours(marker: Path) -> Optional[int]:
    """The marker's pid if that pid is still the process that was marked."""
    try:
        pid = int(marker.stem)
        raw = marker.read_text(encoding="utf-8").strip()
        mtime = marker.stat().st_mtime
    except (ValueError, OSError):
        return None
    actual = _start_time(pid)
    if actual is None:
        return None
    try:
        recorded = float(json.loads(raw).get("started"))
    except Exception:
        recorded = None
    if recorded is not None:
        return pid if abs(actual - recorded) <= _START_TIME_TOLERANCE_S else None
    # Legacy marker (bare pid): it was written after the child spawned, so a
    # process that started after the marker is a recycled pid, not ours.
    return pid if actual <= mtime + _START_TIME_TOLERANCE_S else None


def mark_subprocess(session_id: str, pid: int) -> None:
    """Record a child pid from ANOTHER process (e.g. a pool worker).

    The main process cannot hold the Popen handle, so the pid is written as
    a marker file that ``kill_session_processes`` scans.
    """
    if not session_id or not pid:
        return
    try:
        d = _marker_dir(session_id)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{pid}.pid").write_text(
            json.dumps({"pid": pid, "started": _start_time(pid)}), encoding="utf-8"
        )
    except Exception:
        pass  # markers are best-effort; never fail the action over them


def unmark_subprocess(session_id: str, pid: int) -> None:
    """Remove a pid marker (the child exited normally)."""
    if not session_id or not pid:
        return
    try:
        (_marker_dir(session_id) / f"{pid}.pid").unlink(missing_ok=True)
    except Exception:
        pass


# ─────────────────────── Kill ───────────────────────


def _kill_tree(pid: int) -> None:
    """Kill a process and its descendants. Missing processes are fine."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        else:
            import signal

            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                os.kill(pid, signal.SIGKILL)
    except Exception as e:
        logger.debug(f"[CANCEL] Kill of pid {pid} failed (likely already gone): {e}")


def kill_session_processes(session_id: str) -> int:
    """Force-kill every process registered/marked for a session, and for
    the sub-agent sessions linked under it.

    Returns the number of kill targets attempted. Blocking — run in a
    worker thread.
    """
    return _kill_session(session_id, set())


def _kill_session(session_id: str, seen: Set[str]) -> int:
    if not session_id or session_id in seen:
        return 0
    seen.add(session_id)

    with _lock:
        handles = list(_procs.pop(session_id, {}).values())
        children = list(_children.get(session_id, ()))

    killed = 0
    for proc in handles:
        if proc.poll() is None:
            # Marked BEFORE the kill: the action's communicate() returns the
            # instant the process dies, and must already see the mark.
            with _lock:
                _killed.add(proc)
            _kill_tree(proc.pid)
            killed += 1
            try:
                proc.wait(timeout=5)
            except Exception:
                pass

    # Cross-process markers (sandboxed action children).
    try:
        d = _marker_dir(session_id)
        if d.is_dir():
            for marker in d.glob("*.pid"):
                pid = _marker_still_ours(marker)
                if pid is not None:
                    _kill_tree(pid)
                    killed += 1
                marker.unlink(missing_ok=True)
    except Exception as e:
        logger.debug(f"[CANCEL] Marker sweep failed for {session_id}: {e}")

    if killed:
        logger.info(
            f"[CANCEL] Force-killed {killed} process tree(s) for session {session_id}"
        )
    for child in children:
        killed += _kill_session(child, seen)
    return killed
