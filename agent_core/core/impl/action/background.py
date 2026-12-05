# -*- coding: utf-8 -*-
"""
core.impl.action.background

Background tasks: action calls that keep running after their turn.

Modeled on Claude Code's background tasks. A call of an action that may run
in the background (``BackgroundMode``) returns a handle with a task id at
once, and the task runs on while the agent continues. Its output goes to a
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

- ``task.write_output(text)``: output the agent reads with task_output.
- ``task.progress(detail)``: a status line for the chat (never the model).
- ``task.notify(text)``: tell the agent something now; it is notified.
- ``task.messages()``: what the agent sent with task_message.
- ``task.cancelled()``: whether the task is being stopped.
- ``task.on_stop(callback)``: called once, on a worker thread, at a stop.
- ``task.link_session(session_id)``: the session the task drives (a
  sub-agent's), so the chat can show its steps.
- ``task.register_process(proc)``: a child process whose tree a stop kills.

``run_process`` drives a child process as a task's work (shell actions).
"""

from __future__ import annotations

import asyncio
import secrets
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, Token
from enum import Enum
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    Awaitable,
    Callable,
    Deque,
    Dict,
    List,
    Optional,
    Tuple,
)

from agent_core.core.event_stream.event import ActionStatus, EventType
from agent_core.utils.logger import logger

if TYPE_CHECKING:
    import subprocess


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
    MAX_RUNTIME = "max_runtime"
    SHUTDOWN = "shutdown"
    STARTER_ENDED = "starter_ended"


STOP_REASON_TEXT: Dict[StopReason, str] = {
    StopReason.AGENT: "stopped with task_stop",
    StopReason.USER: "stopped by the user",
    StopReason.RUN_STOPPED: "stopped with the run",
    StopReason.SESSION_RESET: "stopped because its session was reset",
    StopReason.MAX_RUNTIME: "stopped at its maximum runtime",
    StopReason.SHUTDOWN: "stopped because CraftBot shut down",
    StopReason.STARTER_ENDED: "stopped because the agent that started it ended",
}

# How a task's run ends for each stop reason (its action_end status).
STOP_STATUS: Dict[StopReason, ActionStatus] = {
    reason: ActionStatus.STOPPED for reason in StopReason
}
STOP_STATUS[StopReason.MAX_RUNTIME] = ActionStatus.TIMED_OUT

# Ends the agent is notified of. Stops are not: whoever stopped the task
# already knows (its action_end is still in the stream for the next turn to
# read). Except WAKING_STOPS of a task its run waits for.
NOTIFYING_ENDS = frozenset(
    {ActionStatus.COMPLETED, ActionStatus.FAILED, ActionStatus.TIMED_OUT}
)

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
        display_name: str,
        wait_for_result: bool,
        output_path: Optional[Path],
        carry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> None:
        self._registry = registry
        self.id = task_id
        self.run_id = run_id
        self.session_id = session_id
        self.action_name = action_name
        self.display_name = display_name
        self.wait_for_result = wait_for_result
        self.output_path = output_path
        self.carry = dict(carry)
        self.parameters = parameters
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
        self._stop_callbacks: List[Callable[[], None]] = []
        self._read_offset = 0
        self._notes: List[str] = []
        self._last_note_at = 0.0
        self._note_handle: Optional[asyncio.TimerHandle] = None
        self._progress_handle: Optional[asyncio.TimerHandle] = None
        self._deadline_handle: Optional[asyncio.TimerHandle] = None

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
        """Append to the task's output (written off the event loop)."""
        if not text or not self.running or self.output_path is None:
            return
        self._registry._write(self, text)

    def progress(self, detail: Optional[str] = None) -> None:
        """Set the task's status line in the chat. UI only: the model never
        sees it."""
        if not self.running:
            return
        if detail is not None:
            self.detail = detail.strip()[:300] or self.detail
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

    def on_stop(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` once, on a worker thread, when the task is
        stopped (it may block, e.g. to kill something)."""
        with self._lock:
            if not self._cancel.is_set():
                self._stop_callbacks.append(callback)
                return
        _run_quietly(callback)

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
        self._registry._flush_writes()
        with self._lock:
            offset = self._read_offset
            try:
                size = self.output_path.stat().st_size
            except OSError:
                return "", 0
            if size < offset:
                # The file was rotated (BackgroundTasks._append).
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

    def _take_stop_callbacks(self) -> List[Callable[[], None]]:
        with self._lock:
            self._cancel.set()
            callbacks, self._stop_callbacks = self._stop_callbacks, []
        return callbacks


def _run_quietly(callback: Callable[[], None]) -> None:
    try:
        callback()
    except Exception as e:
        logger.warning(f"[BACKGROUND] Stop callback failed: {e}")


def _stop_work(kill_key: str, callbacks: List[Callable[[], None]]) -> None:
    """A stop's blocking part (worker thread): the task's callbacks, then
    its registered process trees."""
    for callback in callbacks:
        _run_quietly(callback)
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
        self._io = ThreadPoolExecutor(max_workers=1, thread_name_prefix="task-output")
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
                max_workers=max(1, int(setting("max_running"))),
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
        display_name: str,
        wait_for_result: bool,
        output_dir: Optional[Path],
        carry: Dict[str, Any],
        parameters: Dict[str, Any],
    ) -> BackgroundTask:
        """Register a new task (on the event loop)."""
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
                display_name=display_name,
                wait_for_result=wait_for_result,
                output_path=(output_dir / f"{task_id}.log") if output_dir else None,
                carry=carry,
                parameters=parameters,
            )
            self._tasks[task_id] = task
        task._done = asyncio.Event()
        task._inbox_ready = asyncio.Event()
        max_runtime = float(setting("max_runtime_minutes")) * 60
        if max_runtime > 0:
            task._deadline_handle = self._loop.call_later(
                max_runtime, self._expire, task
            )
        return task

    def started(self, task: BackgroundTask) -> None:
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

    def waiting_ids(self, session_id: str) -> List[str]:
        """Running tasks of the session its run waits for."""
        return [t.id for t in self.running(session_id) if t.wait_for_result]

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
        for handle in (task._deadline_handle, task._note_handle, task._progress_handle):
            if handle is not None:
                handle.cancel()
        if task._done is not None:
            task._done.set()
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
        """Stop a running task: its stop callbacks and process trees, then
        its run is cancelled. Waits up to stop_grace_seconds for the run to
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
            callbacks = task._take_stop_callbacks()
            await asyncio.get_running_loop().run_in_executor(
                None, _stop_work, task.kill_key, callbacks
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
                STOP_STATUS[task.stop_reason],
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
        if self._pool is not None:
            self._pool.shutdown(wait=False)
        self._io.shutdown(wait=True)

    # ── Internals ──

    def _expire(self, task: BackgroundTask) -> None:
        if task.running:
            asyncio.ensure_future(self.stop(task, StopReason.MAX_RUNTIME))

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

    def _write(self, task: BackgroundTask, text: str) -> None:
        try:
            self._io.submit(self._append, task, text)
        except RuntimeError:
            # Shut down (exit in progress): the output is no longer read.
            pass

    def _flush_writes(self) -> None:
        """Wait for queued output writes (off the event loop)."""
        try:
            self._io.submit(lambda: None).result(timeout=10)
        except Exception:
            pass

    @staticmethod
    def _append(task: BackgroundTask, text: str) -> None:
        """Output writer thread: append, rotating a file past its size cap
        (the older half is kept as <id>.log.1)."""
        path = task.output_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            cap = float(setting("output_file_max_mb")) * 1024 * 1024
            if cap > 0 and path.exists() and path.stat().st_size > cap:
                with task._lock:
                    path.replace(path.with_name(path.name + ".1"))
                    task._read_offset = 0
            with open(path, "a", encoding="utf-8", errors="replace") as f:
                f.write(text)
        except OSError as e:
            logger.debug(f"[BACKGROUND] Output write failed for {task.id}: {e}")


# ───────────────────────────── Child processes ─────────────────────────────


def run_process(
    task: BackgroundTask,
    process: "subprocess.Popen",
    *,
    timeout: Optional[float] = None,
    tail_chars: int = 4000,
) -> Dict[str, Any]:
    """Drive a child process as a background task's work (worker thread).

    Its stdout and stderr go to the task's output as they are written (the
    newest line is the task's status line), lines the agent sends with
    task_message go to its stdin when it has one, and a stop kills its tree.
    ``process`` must have been started with text-mode pipes for stdout and
    stderr. Returns ``{return_code, stdout, stderr, stopped, timed_out}``,
    the streams' last ``tail_chars`` characters each.
    """
    task.register_process(process)
    tails: Dict[str, str] = {"stdout": "", "stderr": ""}

    def pump(stream: Any, key: str) -> None:
        try:
            for line in iter(stream.readline, ""):
                task.write_output(line)
                tails[key] = (tails[key] + line)[-tail_chars:]
                if line.strip():
                    task.progress(line)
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

    timed_out = False
    deadline = time.monotonic() + timeout if timeout else None
    try:
        while process.poll() is None:
            for message in task.messages():
                if process.stdin is None:
                    continue
                try:
                    process.stdin.write(
                        message if message.endswith("\n") else message + "\n"
                    )
                    process.stdin.flush()
                except (OSError, ValueError):
                    pass
            if task.cancelled():
                # The stop kills the tree (task.kill_key); wait for the exit.
                try:
                    process.wait(timeout=10)
                except Exception:
                    pass
                break
            if deadline is not None and time.monotonic() > deadline:
                timed_out = True
                _stop_work(task.kill_key, [])
                try:
                    process.wait(timeout=10)
                except Exception:
                    pass
                break
            time.sleep(0.2)
    finally:
        for thread in pumps:
            thread.join(timeout=5)
        if process.stdin is not None:
            try:
                process.stdin.close()
            except Exception:
                pass
        task.unregister_process(process)

    return {
        "return_code": process.returncode,
        "stdout": tails["stdout"].strip(),
        "stderr": tails["stderr"].strip(),
        "stopped": task.cancelled(),
        "timed_out": timed_out,
    }


__all__ = [
    "CONTROL_ACTIONS",
    "BackgroundTask",
    "BackgroundTasks",
    "StopReason",
    "STOP_REASON_TEXT",
    "STOP_STATUS",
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
