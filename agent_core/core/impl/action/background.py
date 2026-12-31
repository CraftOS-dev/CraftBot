# -*- coding: utf-8 -*-
"""
core.impl.action.background

Background tasks: action calls that keep running after their turn.

A call of an action that may run in the background (``BackgroundMode``)
returns a handle with a task id, at once when the call asks for it, else
when it is still running after BACKGROUND_AFTER_S, and the task runs on while
the agent continues, until it ends or is stopped. Its output goes to a
file the agent reads with ``task_output``; when it ends, its action_end goes
to the session's event stream and the session is notified through the
trigger queue (an idle session starts a run, a waiting run continues). The
agent controls its tasks with ``task_list``, ``task_output``, ``task_stop``
and ``task_message``, a chat's agent also those of the sub-agents it
spawned (the chat's task list shows them too).

This is ActionManager's registry of those runs, not a second runtime: a
background task is an action run still in flight (ActionManager keeps it in
``_inflight`` until it ends), and it ends through the same bookkeeping as
any other run.

Action code reaches its task through :func:`current_task` (imported inside
the action function), from the event loop or a worker thread alike:

- ``task.write_output(text)``: output the agent reads with task_output
  (written to its file at once; blocking file I/O).
- ``task.progress(detail)``: a status line for the chat (never the model).
- ``task.notify(text)``: tell the agent something now; it is notified.
- ``task.messages()``: what the agent sent with task_message.
- ``task.cancelled()``: whether the task is being stopped.
- ``task.link_session(session_id)``: the session the task drives (a
  sub-agent's), so the chat can show its steps.
- ``task.register_process(proc)``: a child process whose tree a stop kills.

``run_process`` drives a child process as a task's work (shell actions).
"""

from __future__ import annotations

import asyncio
import codecs
import io
import os
import secrets
import signal
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, Token
from enum import Enum
from pathlib import Path
from typing import (
    Any,
    Awaitable,
    BinaryIO,
    Callable,
    Deque,
    Dict,
    Iterator,
    List,
    Optional,
    Tuple,
)

from agent_core.core.event_stream.event import ActionStatus, EventType
from agent_core.utils.logger import logger


# ───────────────────────────── Settings ─────────────────────────────


def setting(key: str) -> float:
    """A ``background_tasks`` setting (settings.json), its shipped default
    when the file leaves it out or holds something unusable."""
    from agent_core.core.impl.settings.manager import DEFAULT_SETTINGS

    default = DEFAULT_SETTINGS["background_tasks"][key]
    try:
        from agent_core.core.impl.settings import settings_manager

        value = settings_manager.get("background_tasks", key, default=default)
    except Exception:
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        return default
    return value


# ───────────────────────────── Types ─────────────────────────────

RUNNING = "running"


class StopReason(str, Enum):
    """Why a background task was stopped (closed set)."""

    AGENT = "agent"
    USER = "user"
    RUN_STOPPED = "run_stopped"
    SESSION_RESET = "session_reset"
    SHUTDOWN = "shutdown"
    STARTER_ENDED = "starter_ended"


STOP_REASON_TEXT: Dict[StopReason, str] = {
    StopReason.AGENT: "stopped with task_stop",
    StopReason.USER: "stopped by the user",
    StopReason.RUN_STOPPED: "stopped with the run",
    StopReason.SESSION_RESET: "stopped because its session was reset",
    StopReason.SHUTDOWN: "stopped because CraftBot shut down",
    StopReason.STARTER_ENDED: "stopped because the agent that started it ended",
}

# Ends the agent is notified of. Stops are not: whoever stopped the task
# already knows (its action_end is still in the stream for the next turn to
# read). Except WAKING_STOPS of a task its run waits for.
NOTIFYING_ENDS = frozenset({ActionStatus.COMPLETED, ActionStatus.FAILED})

# Stops of a task its run waits for that notify the run, which would
# otherwise wait on nothing: the stops made outside the run (the user's, from
# the chat input). The agent's task_stop is made in its own turn, and the
# other stops end the run itself.
WAKING_STOPS = frozenset({StopReason.USER})

# The actions an agent controls its tasks with (app/data/action/
# background_tasks.py): an agent that can start tasks gets them.
CONTROL_ACTIONS = ("task_list", "task_output", "task_stop", "task_message")

# Listener events (BackgroundTasks.add_listener).
STARTED = "started"
PROGRESS = "progress"
NOTIFIED = "notified"
ENDED = "ended"

# How long a call that may run in the background stays in its turn before it
# goes on as a background task.
BACKGROUND_AFTER_S = 60.0

# How long a command that is still in its turn may run when its call set no
# timeout. Only one the limits keep there gets this far; in the background a
# command runs until it ends.
IN_TURN_TIMEOUT_S = 600.0

# Threads for the calls still in their turn, on top of max_running.
IN_TURN_THREADS = 16

# How often the chat's view of a task's progress may change.
_PROGRESS_INTERVAL_S = 0.5


_current_task: ContextVar[Optional["BackgroundTask"]] = ContextVar(
    "current_background_task", default=None
)


def current_task() -> Optional["BackgroundTask"]:
    """The background task the calling action code runs as, or None when
    the call runs inside its turn."""
    return _current_task.get()


def bind_task(task: Optional["BackgroundTask"]) -> Token:
    """Make ``task`` the current task of this context (None: a run inside
    its turn). ActionManager binds it around a run; reset with the token."""
    return _current_task.set(task)


def unbind_task(token: Token) -> None:
    _current_task.reset(token)


# ───────────────────────────── The task ─────────────────────────────


class BackgroundTask:
    """One background task: an action run that outlives its turn.

    Thread-safe: action code calls it from the event loop or from a worker
    thread. Once the task has ended every call is a no-op, so work that
    outlives a stop cannot reach the stream or the chat.
    """

    def __init__(
        self,
        registry: "BackgroundTasks",
        *,
        task_id: str,
        run_id: str,
        session_id: str,
        action_name: str,
        wait_for_result: bool,
        output_path: Optional[Path],
        carry: Dict[str, Any],
        in_background: bool = True,
    ) -> None:
        self._registry = registry
        self.id = task_id
        self.run_id = run_id
        self.session_id = session_id
        self.action_name = action_name
        self.wait_for_result = wait_for_result
        self.output_path = output_path
        self.carry = dict(carry)
        # False while the call is still in its turn: until it goes on in the
        # background (BackgroundTasks.started) it is no task to anyone else.
        self.in_background = in_background
        self.started_at = time.time()
        self.ended_at: Optional[float] = None
        self.state: str = RUNNING
        self.stop_reason: Optional[StopReason] = None
        self.result: Optional[Dict[str, Any]] = None
        self.detail: Optional[str] = None
        self.child_session_id: Optional[str] = None
        self.notifications = 0
        self.asyncio_task: Optional[asyncio.Task] = None
        self._lock = threading.RLock()
        self._cancel = threading.Event()
        self._done: Optional[asyncio.Event] = None
        self._inbox: Deque[str] = deque()
        self._inbox_ready: Optional[asyncio.Event] = None
        self._read_offset = 0
        self._output: Optional[BinaryIO] = None
        self._held: List[str] = []  # output written while in its turn
        self._notes: List[str] = []
        self._last_note_at = 0.0
        self._note_handle: Optional[asyncio.TimerHandle] = None
        self._progress_handle: Optional[asyncio.TimerHandle] = None

    # ── State ──

    @property
    def running(self) -> bool:
        return self.state == RUNNING

    @property
    def kill_key(self) -> str:
        """The cancellation-registry key its child processes go under."""
        return f"task_{self.id}"

    def runtime_seconds(self) -> float:
        return (self.ended_at or time.time()) - self.started_at

    def snapshot(self) -> Dict[str, Any]:
        """What task_list and the chat show of the task."""
        return {
            "task_id": self.id,
            "session_id": self.session_id,
            "action": self.action_name,
            "state": self.state,
            "wait_for_result": self.wait_for_result,
            "runtime_seconds": round(self.runtime_seconds()),
            "detail": self.detail,
            "child_session_id": self.child_session_id,
            "output_file": str(self.output_path) if self.output_path else None,
            "stop_reason": self.stop_reason.value if self.stop_reason else None,
        }

    # ── For action code ──

    def write_output(self, text: str) -> None:
        """Append to the task's output file, at once: a read that follows
        sees it. Blocking file I/O: call it off the event loop."""
        if not text or self.output_path is None:
            return
        with self._lock:
            if self.running and self.in_background:
                self._append_output(text)
            elif self.running:
                self._held.append(text)

    def progress(self, detail: Optional[str] = None) -> None:
        """Set the task's status line in the chat. UI only: the model never
        sees it."""
        if not self.running:
            return
        if detail is not None:
            self.detail = detail.strip()[:300] or self.detail
        if self.in_background:
            self._registry._call_on_loop(self._registry._queue_progress, self)

    def notify(self, text: str) -> None:
        """Tell the agent something now: it is logged to the session's event
        stream and the session is notified. Notes arriving faster than the
        notify interval are delivered together."""
        if not text or not text.strip() or not self.running:
            return
        self._registry._call_on_loop(self._registry._queue_note, self, text.strip())

    def messages(self) -> List[str]:
        """Messages the agent sent with task_message since the last call."""
        with self._lock:
            drained = list(self._inbox)
            self._inbox.clear()
        return drained

    def cancelled(self) -> bool:
        """Whether the task is being stopped. Long loops check it."""
        return self._cancel.is_set()

    def link_session(self, session_id: str) -> None:
        """The session this task drives (a sub-agent's): the chat shows its
        steps under the task."""
        self.child_session_id = session_id
        self.progress()

    def register_process(self, proc: "subprocess.Popen") -> None:
        """A child process whose whole tree a stop kills (and, through the
        host, the next start kills when a crash left it running)."""
        from agent_core.core.impl.action.cancellation import register_process

        register_process(self.kill_key, proc)
        self._registry._own_process(self, proc.pid, True)

    def unregister_process(self, proc: "subprocess.Popen") -> None:
        from agent_core.core.impl.action.cancellation import unregister_process

        unregister_process(self.kill_key, proc)
        self._registry._own_process(self, proc.pid, False)

    # ── For the agent's controls ──

    def send(self, message: str) -> bool:
        """Queue a message for the task (task_message). False once it ended."""
        if not self.running:
            return False
        with self._lock:
            self._inbox.append(message)
        self._registry._call_on_loop(self._inbox_ready.set)
        return True

    def read_new_output(self, max_chars: int) -> Tuple[str, int]:
        """Output written since the agent last read it, at most the newest
        ``max_chars``; and how many characters were left out before them.
        Blocking file I/O: call it off the event loop."""
        if self.output_path is None:
            return "", 0
        with self._lock:
            offset = self._read_offset
            try:
                size = self.output_path.stat().st_size
            except OSError:
                return "", 0
            if size < offset:
                # The file was rotated (_append_output).
                offset = 0
            try:
                with open(self.output_path, "rb") as f:
                    f.seek(offset)
                    data = f.read()
            except OSError:
                return "", 0
            self._read_offset = offset + len(data)
        text = data.decode("utf-8", errors="replace")
        if len(text) > max_chars:
            return text[-max_chars:], len(text) - max_chars
        return text, 0

    async def wait(self, timeout: Optional[float] = None) -> bool:
        """Wait for the task to end, at most ``timeout`` seconds (None: until
        it ends); whether it has."""
        if not self.running:
            return True
        if self._done is None:
            return False
        try:
            await asyncio.wait_for(self._done.wait(), timeout)
        except asyncio.TimeoutError:
            return False
        return True

    async def wait_for_message(self) -> None:
        """Wait until a message for the task is queued (task_message). On
        the event loop."""
        while True:
            with self._lock:
                if self._inbox:
                    return
            # No await between the check and the clear: a send() after the
            # check sets the event after this clear, on this loop.
            self._inbox_ready.clear()
            await self._inbox_ready.wait()

    def _append_output(self, text: str) -> None:
        """Append to the output file (under the task's lock). A file past
        its size cap is first moved to <id>.log.1, replacing the one there."""
        path = self.output_path
        try:
            if self._output is None:
                path.parent.mkdir(parents=True, exist_ok=True)
                self._output = open(path, "ab")
            else:
                cap = float(setting("output_file_max_mb")) * 1024 * 1024
                if cap > 0 and self._output.tell() > cap:
                    self._close_output()
                    path.replace(path.with_name(path.name + ".1"))
                    self._read_offset = 0
                    self._output = open(path, "ab")
            self._output.write(text.encode("utf-8", errors="replace"))
            self._output.flush()
        except OSError as e:
            logger.debug(f"[BACKGROUND] Output write failed for {self.id}: {e}")

    def _close_output(self) -> None:
        """Close the output file (under the task's lock)."""
        if self._output is not None:
            try:
                self._output.close()
            except OSError:
                pass
            self._output = None


def _stop_work(kill_key: str) -> None:
    """A stop's blocking part (worker thread): the task's registered process
    trees."""
    try:
        from agent_core.core.impl.action.cancellation import kill_session_processes

        kill_session_processes(kill_key)
    except Exception as e:
        logger.warning(f"[BACKGROUND] Process kill failed for {kill_key}: {e}")


# ───────────────────────────── The registry ─────────────────────────────

# finish_run(task, outputs, status): ActionManager's end of an action run.
FinishRun = Callable[["BackgroundTask", Dict[str, Any], ActionStatus], Awaitable[None]]
# notifier(task, event): wake the task's session (the host's trigger queue).
Notifier = Callable[["BackgroundTask", str], Awaitable[None]]
Listener = Callable[[str, "BackgroundTask"], None]
# own_process(task, pid, running): the host records a task's child process
# while it runs (True) and forgets it after (False), so its next start can
# kill one a crash left running. Called on the thread that started it.
OwnProcess = Callable[["BackgroundTask", int, bool], None]
# chat_of(session_id): the chat a session's work belongs to (the host's: a
# sub-agent's is the chat that spawned it); that chat's agent controls its
# tasks.
ChatOf = Callable[[str], str]


class BackgroundTasks:
    """The background tasks of every session (owned by ActionManager)."""

    def __init__(self, event_stream_manager: Any = None) -> None:
        self._event_stream_manager = event_stream_manager
        self._tasks: Dict[str, BackgroundTask] = {}
        self._listeners: List[Listener] = []
        self._notifier: Optional[Notifier] = None
        self._own: Optional[OwnProcess] = None
        self._chat_of: Optional[ChatOf] = None
        self._finish_run: Optional[FinishRun] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = threading.Lock()
        self._pool: Optional[ThreadPoolExecutor] = None

    # ── Wiring ──

    def configure(
        self,
        *,
        notifier: Optional[Notifier] = None,
        own_process: Optional[OwnProcess] = None,
        chat_of: Optional[ChatOf] = None,
    ) -> None:
        """Host wiring: how a session is notified, where tasks' child
        processes are recorded (None: nowhere), and the chat a session's
        work belongs to (None: every session is its own)."""
        if notifier is not None:
            self._notifier = notifier
        if own_process is not None:
            self._own = own_process
        if chat_of is not None:
            self._chat_of = chat_of

    def bind_finish_run(self, finish_run: FinishRun) -> None:
        self._finish_run = finish_run

    def add_listener(self, listener: Listener) -> None:
        """``listener(event, task)`` on the event loop for STARTED, PROGRESS,
        NOTIFIED and ENDED. Must not block or raise."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def thread_pool(self) -> ThreadPoolExecutor:
        """Where background tasks' sync action code runs: a pool of its own,
        so long tasks never hold the threads foreground actions run on."""
        if self._pool is None:
            self._pool = ThreadPoolExecutor(
                # Every task at the limit, and the calls still in their turn.
                max_workers=max(1, int(setting("max_running"))) + IN_TURN_THREADS,
                thread_name_prefix="background-task",
            )
        return self._pool

    # ── Starting ──

    def refusal(self, session_id: str) -> Optional[str]:
        """Why no further task may start now (the limits), or None."""
        per_session = int(setting("max_per_session"))
        total = int(setting("max_running"))
        running = self.running()
        mine = [t for t in running if t.session_id == session_id]
        if len(mine) >= per_session:
            return (
                f"Cannot start another background task: {len(mine)} are running "
                f"in this session (the limit is {per_session}). Stop one with "
                "task_stop, or wait for one to finish."
            )
        if len(running) >= total:
            return (
                f"Cannot start another background task: {len(running)} are "
                f"running (the limit is {total}). Stop one with task_stop, or "
                "wait for one to finish."
            )
        return None

    def create(
        self,
        *,
        run_id: str,
        session_id: str,
        action_name: str,
        wait_for_result: bool,
        output_dir: Optional[Path],
        carry: Dict[str, Any],
        in_background: bool = True,
    ) -> BackgroundTask:
        """A new task (on the event loop), registered unless it starts in its
        turn (``in_background`` False; ``started`` registers it then)."""
        self._loop = asyncio.get_running_loop()
        self._prune()
        with self._lock:
            task_id = secrets.token_hex(4)
            while task_id in self._tasks:
                task_id = secrets.token_hex(4)
            task = BackgroundTask(
                self,
                task_id=task_id,
                run_id=run_id,
                session_id=session_id,
                action_name=action_name,
                wait_for_result=wait_for_result,
                output_path=(output_dir / f"{task_id}.log") if output_dir else None,
                carry=carry,
                in_background=in_background,
            )
            if in_background:
                self._tasks[task_id] = task
        task._done = asyncio.Event()
        task._inbox_ready = asyncio.Event()
        return task

    def started(self, task: BackgroundTask) -> None:
        """The task runs in the background from now on (on the event loop):
        its session has it, with the output it wrote in its turn."""
        with task._lock:
            task.in_background = True
            held, task._held = "".join(task._held), []
            if held:
                task._append_output(held)
        with self._lock:
            self._tasks[task.id] = task
        self._emit(STARTED, task)

    # ── Lookup ──

    def get(self, session_id: Optional[str], task_id: str) -> Optional[BackgroundTask]:
        """A task this session's agent controls (its own, or a sub-agent's
        it spawned) by its task id (or its action run id)."""
        task_id = (task_id or "").strip()
        task = self._tasks.get(task_id) or self.by_run(task_id)
        if task is None or (
            session_id is not None and not self._reaches(session_id, task)
        ):
            return None
        return task

    def by_run(self, run_id: str) -> Optional[BackgroundTask]:
        return next((t for t in list(self._tasks.values()) if t.run_id == run_id), None)

    def tasks(self, session_id: str) -> List[BackgroundTask]:
        """The tasks a session's agent controls (its own, and those of the
        sub-agents it spawned): running ones (oldest first), then ended ones
        still kept (newest first)."""
        self._prune()
        mine = [t for t in list(self._tasks.values()) if self._reaches(session_id, t)]
        running = sorted((t for t in mine if t.running), key=lambda t: t.started_at)
        ended = sorted(
            (t for t in mine if not t.running),
            key=lambda t: t.ended_at or 0,
            reverse=True,
        )
        return running + ended

    def _reaches(self, session_id: str, task: BackgroundTask) -> bool:
        """Whether a session's agent controls the task: its own, or one of
        a sub-agent whose work belongs to that session (chat_of)."""
        if task.session_id == session_id:
            return True
        return (
            self._chat_of is not None and self._chat_of(task.session_id) == session_id
        )

    def running(self, session_id: Optional[str] = None) -> List[BackgroundTask]:
        """A session's own running tasks (every session's: None)."""
        return [
            t
            for t in list(self._tasks.values())
            if t.running and (session_id is None or t.session_id == session_id)
        ]

    # ── Ending ──

    def finish(
        self,
        task: BackgroundTask,
        status: ActionStatus,
        result: Dict[str, Any],
    ) -> bool:
        """Record the task's end. False when it had already ended (each task
        ends once, whichever of its body or a forced stop gets there first)."""
        with task._lock:
            if not task.running:
                return False
            task.state = status.value
            task.result = result
            task.ended_at = time.time()
            task._close_output()
        for handle in (task._note_handle, task._progress_handle):
            if handle is not None:
                handle.cancel()
        if task._done is not None:
            task._done.set()
        if task.in_background:
            self._emit(ENDED, task)
        return True

    def notifies_on_end(self, task: BackgroundTask) -> bool:
        """Whether the agent is notified of this task's end: an end nobody
        asked for, or a stop outside the run of a task the run waits for."""
        try:
            status = ActionStatus(task.state)
        except ValueError:
            return False
        if status in NOTIFYING_ENDS:
            return True
        return task.wait_for_result and task.stop_reason in WAKING_STOPS

    async def stop(self, task: BackgroundTask, reason: StopReason) -> bool:
        """Stop a running task: its process trees, then its run is
        cancelled. Waits up to stop_grace_seconds for the run to
        unwind; a body that cannot (a thread mid-call) is ended now and its
        later output dropped. False when it was not running."""
        if not task.running:
            return False
        grace = float(setting("stop_grace_seconds"))
        if task.stop_reason is None:
            logger.info(
                f"[BACKGROUND] Stopping task {task.id} ({task.action_name}) of "
                f"{task.session_id}: {STOP_REASON_TEXT[reason]}"
            )
            task.stop_reason = reason
            task._cancel.set()
            await asyncio.get_running_loop().run_in_executor(
                None, _stop_work, task.kill_key
            )
            if task.asyncio_task is not None and not task.asyncio_task.done():
                task.asyncio_task.cancel()
        if task.asyncio_task is not None and not task.asyncio_task.done():
            await asyncio.wait({task.asyncio_task}, timeout=grace)
        if task.running and self._finish_run is not None:
            logger.warning(
                f"[BACKGROUND] Task {task.id} ({task.action_name}) did not unwind "
                f"within {grace}s of its stop; ending it now."
            )
            await self._finish_run(
                task,
                {
                    "status": "error",
                    "error": f"Background task {STOP_REASON_TEXT[task.stop_reason]}.",
                },
                ActionStatus.STOPPED,
            )
        return True

    async def stop_session(
        self,
        session_id: str,
        reason: StopReason,
        *,
        waiting_only: bool = False,
    ) -> List[BackgroundTask]:
        """Stop a session's running tasks (only those its run waits for, when
        ``waiting_only``); the tasks that were stopped."""
        targets = [
            t for t in self.running(session_id) if t.wait_for_result or not waiting_only
        ]
        if targets:
            await asyncio.gather(*(self.stop(t, reason) for t in targets))
        return targets

    async def shutdown(self) -> None:
        """Stop every task at exit. Their ends are not logged: the next boot
        finds them unfinished in the restored streams (AgentBase)."""
        tasks = self.running()
        if tasks:
            await asyncio.gather(
                *(self.stop(t, StopReason.SHUTDOWN) for t in tasks),
                return_exceptions=True,
            )
        for task in list(self._tasks.values()):
            with task._lock:
                task._close_output()
        if self._pool is not None:
            self._pool.shutdown(wait=False)

    # ── Internals ──

    def _prune(self) -> None:
        keep = float(setting("keep_ended_minutes")) * 60
        now = time.time()
        with self._lock:
            for task_id in [
                tid
                for tid, t in self._tasks.items()
                if not t.running and t.ended_at and now - t.ended_at > keep
            ]:
                self._tasks.pop(task_id, None)

    def _call_on_loop(self, fn: Callable[..., None], *args: Any) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            fn(*args)
        else:
            loop.call_soon_threadsafe(fn, *args)

    def _own_process(self, task: BackgroundTask, pid: int, running: bool) -> None:
        if self._own is None:
            return
        try:
            self._own(task, pid, running)
        except Exception as e:
            logger.warning(
                f"[BACKGROUND] Could not record process {pid} of {task.id}: {e}"
            )

    def _emit(self, event: str, task: BackgroundTask) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, task)
            except Exception as e:
                logger.warning(f"[BACKGROUND] Listener failed on {event}: {e}")

    def _queue_progress(self, task: BackgroundTask) -> None:
        """Loop thread: emit PROGRESS at most every _PROGRESS_INTERVAL_S."""
        if not task.running or task._progress_handle is not None:
            return
        task._progress_handle = self._loop.call_later(
            _PROGRESS_INTERVAL_S, self._emit_progress, task
        )

    def _emit_progress(self, task: BackgroundTask) -> None:
        task._progress_handle = None
        if task.running:
            self._emit(PROGRESS, task)

    def _queue_note(self, task: BackgroundTask, text: str) -> None:
        """Loop thread: deliver notes at most once per notify interval."""
        if not task.running:
            return
        task._notes.append(text)
        if task._note_handle is not None:
            return
        interval = float(setting("notify_interval_seconds"))
        delay = max(0.0, interval - (time.time() - task._last_note_at))
        task._note_handle = self._loop.call_later(delay, self._flush_notes, task)

    def _flush_notes(self, task: BackgroundTask) -> None:
        task._note_handle = None
        notes, task._notes = task._notes, []
        if not notes or not task.running:
            return
        task._last_note_at = time.time()
        task.notifications += len(notes)
        text = "\n".join(notes)
        if self._event_stream_manager is not None:
            try:
                self._event_stream_manager.log(
                    "background task notification",
                    f"Background task {task.id} ({task.action_name}): {text}",
                    event_type=EventType.TASK_NOTIFICATION,
                    display_message=text,
                    action_name=task.action_name,
                    action_id=task.run_id,
                    task_id=task.session_id,
                )
            except Exception as e:
                logger.warning(f"[BACKGROUND] Could not log a note of {task.id}: {e}")
        self._emit(NOTIFIED, task)
        self.wake(task, NOTIFIED)

    def wake(self, task: BackgroundTask, event: str) -> None:
        """Notify the task's session (event loop thread)."""
        if self._notifier is None:
            return

        async def deliver() -> None:
            try:
                await self._notifier(task, event)
            except Exception as e:
                logger.error(
                    f"[BACKGROUND] Could not notify session {task.session_id} "
                    f"of task {task.id}: {e}",
                    exc_info=True,
                )

        asyncio.ensure_future(deliver())


# ───────────────────────────── Child processes ─────────────────────────────


def _as_it_comes(stream: Any) -> Iterator[str]:
    """What a process writes to a text pipe, a block at a time as it arrives:
    line by line, a million lines would slow every session down."""
    decoder = io.IncrementalNewlineDecoder(
        codecs.getincrementaldecoder(stream.encoding)(stream.errors), translate=True
    )
    for data in iter(lambda: stream.buffer.read1(65536), b""):
        yield decoder.decode(data)
    yield decoder.decode(b"", final=True)


def _ask_to_stop(process: "subprocess.Popen") -> None:
    """Give a command past its time half a second to clean up (POSIX)."""
    if os.name == "nt":
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=0.5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_process(
    task: BackgroundTask,
    process: "subprocess.Popen",
    *,
    timeout: Optional[float] = None,
    tail_chars: int = 4000,
) -> Dict[str, Any]:
    """Drive a child process as a background task's work (worker thread).

    Its stdout and stderr go to the task's output as they are written (the
    newest line is the task's status line), and a stop kills its tree.
    ``process`` must have been started with text-mode pipes for stdout and
    stderr, and stdin from the null device (a prompt reads end-of-file). It
    runs until it exits, the task is stopped, or it has run for ``timeout``
    seconds (None: no limit in the background, IN_TURN_TIMEOUT_S in its turn).
    What it started and left running keeps running. Returns
    ``{return_code, stdout, stderr, stopped, timed_out}`` (``timed_out``: the
    limit it ran past, or None), the streams whole when it ended in its turn,
    else their last ``tail_chars`` characters each.
    """
    task.register_process(process)
    kept: Dict[str, List[str]] = {"stdout": [], "stderr": []}
    timed_out: Optional[float] = None

    def pump(stream: Any, key: str) -> None:
        try:
            for text in _as_it_comes(stream):
                task.write_output(text)
                kept[key].append(text)
                if task.in_background or not task.running:
                    kept[key] = ["".join(kept[key])[-tail_chars:]]
                if text.strip():
                    task.progress(text.rstrip().rsplit("\n", 1)[-1])
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    pumps = [
        threading.Thread(target=pump, args=(stream, key), daemon=True)
        for stream, key in ((process.stdout, "stdout"), (process.stderr, "stderr"))
        if stream is not None
    ]
    for thread in pumps:
        thread.start()

    started = time.monotonic()
    try:
        while process.poll() is None:
            elapsed = time.monotonic() - started
            limit = timeout
            if limit is None and not task.in_background:
                limit = IN_TURN_TIMEOUT_S
            if limit is not None and elapsed >= limit:
                timed_out = limit
                _ask_to_stop(process)
            if timed_out is not None or task.cancelled():
                # Killed here too: a stop made as it started missed it.
                _stop_work(task.kill_key)
                try:
                    process.wait(timeout=10)
                except Exception:
                    pass
                break
            # A quick command is seen to end at once; a long one costs nothing.
            time.sleep(min(0.2, 0.001 + elapsed / 20))
    finally:
        # The output ends with the command, unless something it left running
        # holds the pipes.
        until = time.monotonic() + 5
        for thread in pumps:
            thread.join(timeout=max(0.0, until - time.monotonic()))
        task.unregister_process(process)

    texts = {key: "".join(lines) for key, lines in kept.items()}
    if task.in_background:
        texts = {key: text[-tail_chars:] for key, text in texts.items()}
    return {
        "return_code": process.returncode,
        "stdout": texts["stdout"].strip(),
        "stderr": texts["stderr"].strip(),
        "stopped": task.cancelled(),
        "timed_out": timed_out,
    }


__all__ = [
    "CONTROL_ACTIONS",
    "BackgroundTask",
    "BackgroundTasks",
    "StopReason",
    "STOP_REASON_TEXT",
    "STARTED",
    "PROGRESS",
    "NOTIFIED",
    "ENDED",
    "bind_task",
    "current_task",
    "run_process",
    "setting",
    "unbind_task",
]
