# -*- coding: utf-8 -*-
"""
ActionManager for executing actions with full lifecycle management.

This module provides the ActionManager class that handles both atomic and
hierarchical action execution, with optional hooks for external integrations
like chatserver reporting.
"""

from datetime import datetime
import platform
import json
import asyncio
import nest_asyncio
from typing import Optional, List, Dict, Any, Callable, Tuple
import re
import tempfile
import uuid
from pathlib import Path

from agent_core.core.action import Action
from agent_core.core.action.project_folder import inputs_in_project
from agent_core.decorators import profile, OperationCategory
from agent_core.core.protocols.action import ActionLibraryProtocol
from agent_core.core.protocols.database import DatabaseInterfaceProtocol
from agent_core.core.protocols.event_stream import EventStreamManagerProtocol
from agent_core.core.protocols.context import ContextEngineProtocol
from agent_core.core.protocols.state import StateManagerProtocol
from agent_core.core.action.action import (
    RUN_IN_BACKGROUND_INPUT,
    WAIT_FOR_RESULT_INPUT,
    BackgroundMode,
)
from agent_core.core.impl.action.background import (
    BACKGROUND_AFTER_S,
    ENDED as BACKGROUND_ENDED,
    STOP_REASON_TEXT,
    BackgroundTask,
    BackgroundTasks,
    StopReason,
    bind_task,
    unbind_task,
)
from agent_core.core.impl.action.chain import chain_stop_reason, split_chain
from agent_core.core.impl.action.context import (
    current_action_run_id,
    current_chain_position,
    current_run_carry,
    task_lifetime_note,
)
from agent_core.core.impl.action.executor import ActionExecutor
from agent_core.core.impl.action.idempotency import IdempotencyGuard
from agent_core.core.event_stream.event import (
    SESSION_ID_INPUT_KEY,
    ActionStatus,
    EventType,
)
from agent_core.utils.logger import logger

# ============================================================================
# Python 3.14 + nest_asyncio 1.6.0 compatibility shim for asyncio.wait_for.
# On 3.11+, asyncio.wait_for uses `async with asyncio.timeout(...)`, which
# calls asyncio.current_task() in __aenter__. nest_asyncio.apply() (below)
# patches the event loop's _run_once but does not propagate the task context
# variable when re-entering the loop, so current_task() returns None and
# wait_for raises "RuntimeError: Timeout should be used inside a task".
# Replace wait_for with an asyncio.wait-based equivalent that doesn't depend
# on current_task(). Installed just before nest_asyncio.apply() so every
# subsequent asyncio.wait_for caller (MCP stdio, action executor, etc.) picks
# it up. Safe to remove once nest_asyncio ships a 3.14-compatible release.
#
# What was installed is recorded in the two flags below, for the startup
# runtime line (app/startup_diagnostics.py).
WAIT_FOR_SHIM_INSTALLED = False
CURRENT_TASK_SHIM_INSTALLED = False
try:
    import sys as _compat_sys

    if _compat_sys.version_info >= (3, 11):
        import asyncio.tasks as _compat_asyncio_tasks

        async def _compat_wait_for(fut, timeout):
            if timeout is None:
                return await fut
            task = asyncio.ensure_future(fut)
            try:
                _done, pending = await asyncio.wait({task}, timeout=timeout)
            except asyncio.CancelledError:
                # Real wait_for GUARANTEES the wrapped future is cancelled
                # when the outer await is cancelled; asyncio.wait does NOT
                # cancel its input tasks, so without this branch a user
                # force-stop unwound the turn while the executing ACTION
                # kept running as an orphaned task — its message/file output
                # landed seconds after "Run stopped." (PR #410). Cancel the
                # inner task and AWAIT its unwind before re-raising: that
                # wait is what keeps the stop spinner honest — an action
                # whose sync body is mid-flight in a worker thread only
                # unwinds when the thread finishes, so settlement (and the
                # "Run stopped." bubble) waits for the last real work.
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
                raise
            if task in pending:
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
                raise asyncio.TimeoutError()
            return task.result()

        asyncio.wait_for = _compat_wait_for
        _compat_asyncio_tasks.wait_for = _compat_wait_for
        WAIT_FOR_SHIM_INSTALLED = True
        try:
            _compat_sys.stderr.write(
                "[compat-shim] asyncio.wait_for replaced (action/manager)\n"
            )
            _compat_sys.stderr.flush()
        except Exception:
            pass
except Exception as _compat_exc:
    logger.warning(
        f"[compat-shim] failed to install asyncio.wait_for replacement: {_compat_exc!r}"
    )
# ============================================================================

nest_asyncio.apply()

# ============================================================================
# Second half of the nest_asyncio/3.14 shim: heal asyncio.current_task().
# nest_asyncio forces the PURE-PYTHON asyncio.Task class, whose tasks
# register in the Python-side registry (asyncio.tasks._py_current_task) —
# but asyncio.current_task stays bound to the C-accelerated registry, so it
# returns None inside EVERY task, on EVERY loop, process-wide. Everything
# built on `async with asyncio.timeout(...)` then dies with "Timeout
# (context manager) should be used inside a task" — most visibly the entire
# aiohttp CLIENT (every request enters a timeout context), which is what
# broke the external A2App adapter self-check on 2026-08-24 while the
# aiohttp SERVER (no timeout context on the request path) kept working.
# Rebinding current_task to the Python registry fixes timeout/aiohttp under
# both plain awaits and nested re-entry (verified on 3.14.7 + aiohttp
# 3.14.3). The wait_for replacement above stays: its explicit
# cancellation-wait semantics are load-bearing for force-stop (PR #410).
try:
    import _asyncio as _compat_c_asyncio

    if asyncio.Task is not getattr(_compat_c_asyncio, "Task", None) and hasattr(
        asyncio.tasks, "_py_current_task"
    ):
        asyncio.current_task = asyncio.tasks._py_current_task
        asyncio.tasks.current_task = asyncio.tasks._py_current_task
        CURRENT_TASK_SHIM_INSTALLED = True
        try:
            _compat_sys.stderr.write(
                "[compat-shim] asyncio.current_task routed to the Python "
                "task registry (action/manager)\n"
            )
            _compat_sys.stderr.flush()
        except Exception:
            pass
except Exception as _compat_ct_exc:
    logger.warning(f"[compat-shim] current_task rebinding skipped: {_compat_ct_exc!r}")
# ============================================================================


def _is_chain(actions: List[Tuple[Action, Dict]]) -> bool:
    """Whether prepared ``actions`` form a chain (run in order, see
    agent_core.core.impl.action.chain) rather than a parallel batch."""
    return (
        split_chain(
            actions,
            group_of=lambda item: getattr(item[0], "chain_group", None),
            name_of=lambda item: item[0].name,
            limit=len(actions),
        )
        is not None
    )


def _split_observation(outputs: Any) -> Tuple[str, str, Optional[Dict[str, Any]]]:
    """An action result as its event shows it: the compact JSON, the
    observation block that follows it (if any), and the block's metadata.

    An action may return ``_observation``: ``{"channel", "ref", "kind",
    "text", "stub", "replaces"}``. ``text`` is a delimited block (e.g. a
    browser page view, see agent_core.core.impl.llm.redaction) shown after
    the JSON in place of the ``replaces`` keys; once a newer observation on
    the same channel is logged, the event stream collapses it to ``stub``.
    The key is removed from ``outputs`` (it is no part of the result).
    """
    observation = (
        outputs.pop("_observation", None) if isinstance(outputs, dict) else None
    )
    if not (
        isinstance(observation, dict)
        and isinstance(observation.get("text"), str)
        and observation.get("ref")
    ):
        return _to_json(outputs, compact=True), "", None
    hidden = set(observation.get("replaces") or ())
    shown = {k: v for k, v in outputs.items() if k not in hidden}
    meta = {
        "channel": str(observation.get("channel") or "default"),
        "ref": str(observation["ref"]),
        "kind": observation.get("kind"),
        "stub": observation.get("stub")
        if isinstance(observation.get("stub"), str)
        else "",
    }
    for optional in ("signature", "same"):
        if isinstance(observation.get(optional), str):
            meta[optional] = observation[optional]
    return _to_json(shown, compact=True), observation["text"], meta


def _to_json(value: Any, *, compact: bool = False) -> str:
    """Serialize event data; compact new results without changing string contents."""
    try:
        layout = {"separators": (",", ":")} if compact else {"indent": 2}
        return json.dumps(value, ensure_ascii=False, default=str, **layout)
    except (TypeError, ValueError):
        return str(value)


# How an action_end's display line names each way a run can end.
_DISPLAY_STATUS: Dict[ActionStatus, str] = {
    ActionStatus.COMPLETED: "completed",
    ActionStatus.FAILED: "failed",
    ActionStatus.STOPPED: "stopped",
    ActionStatus.INTERRUPTED: "interrupted",
}

# How a background task's action_end words its end (stops name their reason).
_TASK_END_TEXT: Dict[ActionStatus, str] = {
    ActionStatus.COMPLETED: "completed",
    ActionStatus.FAILED: "failed",
    ActionStatus.STOPPED: "was stopped",
    ActionStatus.INTERRUPTED: "was interrupted",
}


def _duration(seconds: float) -> str:
    """A short duration for the model: 45s, 4m12s, 2h05m."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{(seconds % 3600) // 60:02d}m"


# Type aliases for hooks
OnActionStartHook = Callable[
    [str, Any, Dict, str, str], Any
]  # (run_id, action, inputs, parent_id, started_at) -> awaitable
OnActionEndHook = Callable[
    [str, Any, Dict, str, str, str], Any
]  # (run_id, action, outputs, status, parent_id, ended_at) -> awaitable
GetParentIdHook = Callable[[], Optional[str]]  # () -> parent_id or None


class ActionManager:
    """
    Executes actions, handling both atomic and hierarchical tasks.
    Persists every run into *action_history* (one document per run).

    Supports optional hooks for external integrations:
    - on_action_start: Called when an action starts (e.g., POST to chatserver)
    - on_action_end: Called when an action ends (e.g., PUT to chatserver)
    - get_parent_id: Called to resolve parent_id from current task context
    """

    def __init__(
        self,
        action_library: ActionLibraryProtocol,
        llm_interface,
        db_interface: DatabaseInterfaceProtocol,
        event_stream_manager: EventStreamManagerProtocol,
        context_engine: ContextEngineProtocol,
        state_manager: StateManagerProtocol,
        *,
        on_action_start: Optional[OnActionStartHook] = None,
        on_action_end: Optional[OnActionEndHook] = None,
        get_parent_id: Optional[GetParentIdHook] = None,
        idempotency_guard: Optional["IdempotencyGuard"] = None,
    ):
        """
        Build an ActionManager that can execute and track actions.

        Args:
            action_library: Source of action definitions and metadata.
            llm_interface: LLM client used for input resolution and routing.
            db_interface: Persistence layer for action history records.
            event_stream_manager: Publisher for execution events.
            context_engine: Provider for system prompts.
            state_manager: State controller for task progress updates.
            on_action_start: Optional hook called when action starts.
            on_action_end: Optional hook called when action ends.
            get_parent_id: Optional hook to resolve parent_id from task context.
            idempotency_guard: Optional guard consulted before/after actions
                flagged ``irreversible=True``: records intent
                before the side effect and prevents a completed run from
                being silently re-executed after a crash.
        """
        self.action_library = action_library
        self.llm_interface = llm_interface
        self.db_interface = db_interface
        self.event_stream_manager = event_stream_manager
        self.context_engine = context_engine
        self.state_manager = state_manager
        self.executor = ActionExecutor()

        # Track in-flight actions (a background task's run stays here until
        # the task ends, so inflight_ids answers for it too)
        self._inflight: Dict[str, Dict] = {}

        # Background tasks: runs that went on after their turn
        self.background = BackgroundTasks(event_stream_manager)
        self.background.bind_finish_run(self._force_finish)

        # Optional hooks for external integrations
        self._on_action_start = on_action_start
        self._on_action_end = on_action_end
        self._get_parent_id = get_parent_id
        self._idempotency_guard = idempotency_guard
        # Optional security gate (app/security/gate.py). It reviews every
        # action before it runs and sees every result; None costs nothing.
        self._action_gate = None
        self._run_observers: List[Callable[..., Any]] = []
        # Optional: the project folder a session works in, or None
        # (app/session/project_folder.py).
        self._project_folder_of: Optional[Callable[[Optional[str]], Optional[str]]] = (
            None
        )

    def add_run_observer(self, observer: Callable[..., Any]) -> None:
        """``await observer(run_id, action, input_data, session_id)`` runs
        right before each action, after every check. It must not raise."""
        if observer not in self._run_observers:
            self._run_observers.append(observer)

    def set_project_folder_lookup(
        self, lookup: Callable[[Optional[str]], Optional[str]]
    ) -> None:
        """Install how to find the project folder a session works in. Every
        action that runs in such a session gets its paths from that folder
        (agent_core/core/action/project_folder.py), sub-agents' included."""
        self._project_folder_of = lookup

    def set_action_gate(self, gate) -> None:
        """Install the gate every action passes through before it runs.

        ``gate.review(action, input_data, session_id=...)`` returns None to
        let the action run, or the output to return instead of running it.
        ``gate.after(action, rendered_output, session_id=...)`` returns the
        output text the agent reads. Both cover sub-agents, parallel batches,
        sub-actions and background tasks, since all of them run through
        execute_action.
        """
        self._action_gate = gate

    def _gate_after(self, action: Action, text: str, session_id: Optional[str]) -> str:
        """``text`` (part of a result) as the gate lets the agent read it."""
        if self._action_gate is None:
            return text
        try:
            return self._action_gate.after(action, text, session_id=session_id)
        except Exception as exc:
            logger.warning(f"Security gate after() failed: {exc}")
            return text

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------

    @profile("action_manager_execute_action", OperationCategory.ACTION_EXECUTION)
    async def execute_action(
        self,
        action: Action,
        context: str,
        event_stream: str,
        parent_id: Optional[str] = None,
        session_id: Optional[str] = None,
        is_running_task: bool = False,
        is_gui_task: bool = False,
        *,
        input_data: Optional[Dict] = None,
        run_id: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict:
        """
        Execute an action and persist the full run lifecycle.

        Args:
            action: Action definition to run.
            context: Textual context for the current conversation or task.
            event_stream: Serialized event stream for the prompt.
            parent_id: Optional run identifier when executing as a sub-action.
            session_id: Session identifier for logging.
            is_running_task: Whether part of an active task workflow.
            is_gui_task: Whether this is a GUI task.
            input_data: Pre-resolved action inputs.
            run_id: The run's id; generated when None. A streamed reply's
                action passes the id its row already shows.
            description: What the model said this call does (its decision's
                "description"), the run's line in the chat. None: it gave
                none.

        Returns:
            dict: Final output payload of the action execution.
        """
        # ───────────────────────────────────────────────────────────────
        # 1. Resolve inputs and setup
        # ───────────────────────────────────────────────────────────────

        current_platform = platform.system().lower()
        platform_code = action.platform_overrides.get(current_platform, {}).get(
            "code", action.code
        )
        action.code = platform_code

        if not isinstance(input_data, dict):
            logger.error(f"Provided action input is not a dict. action={action.name}")

        # Inject session_id into input_data so actions can access it
        # (used for per-session stream isolation and outbound routing)
        if input_data is None:
            input_data = {}
        if session_id:
            input_data[SESSION_ID_INPUT_KEY] = session_id

        # What the action runs with, and what the checks before it read: in a
        # chat with a project folder, paths start from it. The event log keeps
        # the input as the model wrote it: a changed one would not match the
        # call the model made, and the whole call would be sent to it again.
        logged_input = input_data
        folder = (
            self._project_folder_of(session_id) if self._project_folder_of else None
        )
        if folder:
            input_data = inputs_in_project(action, input_data, folder)

        logger.debug(f"[INPUT DATA] {input_data}")

        # Generate the run_id up front so it is available to every
        # event-stream log call for this execution — including the
        # idempotency-skipped path below, which emits action_end without
        # any matching action_start. Sharing the same run_id across all
        # events of one execution is how the UI pairs start/end correctly
        # when multiple parallel calls of the same action fire within the
        # same wall-clock second.
        run_id = run_id or str(uuid.uuid4())

        # ── Security gate ──
        # Before anything with a side effect, including the idempotency
        # ledger's intent record. A gate that fails blocks the action.
        if self._action_gate is not None:
            # An approval it asks for names the run it is about.
            run_token = current_action_run_id.set(run_id)
            try:
                blocked = await self._action_gate.review(
                    action, input_data, session_id=session_id
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception(f"Security gate failed for {action.name}")
                blocked = {
                    "status": "error",
                    "error": f"Blocked: the security check failed ({type(exc).__name__}).",
                    "error_code": "security_gate_error",
                }
            finally:
                current_action_run_id.reset(run_token)
            if blocked is not None:
                self._log_event_stream(
                    is_gui_task=is_gui_task,
                    event_kind="action_end",
                    event_type=EventType.ACTION_END,
                    event=(
                        f"Action {action.name} was not run: "
                        f"{_to_json(blocked, compact=True)}."
                    ),
                    display_message=f"{action.display_name} → not allowed",
                    action_name=action.name,
                    action_display_name=action.display_name,
                    action_id=run_id,
                    action_output=blocked,
                    session_id=session_id,
                )
                return blocked

        # ── Idempotency guard for irreversible actions ──
        # BEFORE the side effect: record intent durably, and refuse to
        # re-execute work the ledger shows as already completed (or as
        # interrupted mid-flight, where the effect may have happened).
        idem_key = None
        if getattr(action, "irreversible", False) and self._idempotency_guard:
            try:
                decision = self._idempotency_guard.begin(
                    action.name, input_data, session_id
                )
            except Exception as exc:
                logger.warning(f"Idempotency guard begin() failed: {exc}")
                decision = None
            if decision is not None:
                idem_key = decision.idem_key
                if not decision.proceed:
                    if decision.stored_output is not None:
                        skip_outputs = decision.stored_output
                        skip_message = (
                            f"Action {action.name} skipped — an identical run "
                            f"already completed; returning its stored output."
                        )
                    else:
                        skip_outputs = {
                            "status": "error",
                            "error": decision.note,
                            "error_code": "irreversible_uncertain",
                        }
                        skip_message = (
                            f"Action {action.name} blocked — a previous "
                            f"attempt was interrupted and its side effect may "
                            f"already have happened. See the action output."
                        )
                    self._log_event_stream(
                        is_gui_task=is_gui_task,
                        event_kind="action_end",
                        event_type=EventType.ACTION_END,
                        event=skip_message,
                        display_message=f"{action.display_name} → skipped (idempotent)",
                        action_name=action.name,
                        action_display_name=action.display_name,
                        action_id=run_id,
                        action_output=skip_outputs,
                        session_id=session_id,
                    )
                    return skip_outputs

        started_at = datetime.utcnow().isoformat()

        # Resolve parent_id using hook if available
        if not parent_id and self._get_parent_id:
            parent_id = self._get_parent_id()

        # Call on_action_start hook if provided
        if self._on_action_start:
            try:
                result = self._on_action_start(
                    run_id, action, input_data, parent_id, started_at
                )
                if asyncio.iscoroutine(result):
                    await result
            except Exception as exc:
                logger.warning(f"on_action_start hook failed: {exc}")
        for observer in self._run_observers:
            try:
                await observer(run_id, action, input_data, session_id)
            except Exception as exc:
                logger.warning(f"A run observer failed: {exc}")

        logger.debug(f"Executing action {action.name} (run_id={run_id})...")

        # Track in-flight
        self._inflight[run_id] = {
            "action": action,
            "inputs": input_data,
            "parent_id": parent_id,
            "session_id": session_id,
            "started_at": started_at,
            "is_gui_task": is_gui_task,
        }

        logger.info(f"Action {action.name} marked as in-flight.")

        # Log to event stream
        # Only pass session_id when is_running_task=True (task stream exists)
        # When no task exists, use global stream by not passing task_id
        pretty_input = _to_json(logged_input)
        self._log_event_stream(
            is_gui_task=is_gui_task,
            event_kind="action_start",
            event_type=EventType.ACTION_START,
            event=f"Running action {action.name} with input: {pretty_input}.",
            display_message=f"Running {action.display_name}",
            action_name=action.name,
            action_display_name=action.display_name,
            action_id=run_id,
            action_input=logged_input,
            action_description=description,
            # Always pass session_id when present so the event_stream_manager can route
            # to the correct task stream OR fall back to main_stream for transient
            # sessions (e.g. third-party email notification). Previously this gated on
            # is_running_task, which meant conversation-mode actions logged with
            # task_id=None and got attributed to whatever task_stream get_stream()
            # returned via STATE.current_task_id — leaking events into unrelated tasks.
            session_id=session_id,
        )

        # ── A call that may go on as a background task: the one that asks
        # returns its handle now, any other once it outlasts its turn ──
        if self._may_run_in_background(action, session_id):
            asked = (
                action.background == BackgroundMode.ALWAYS.value
                or input_data.get(RUN_IN_BACKGROUND_INPUT) is True
            )
            refusal = self.background.refusal(session_id) if asked else None
            if refusal is None:
                task = self._start_task(
                    action,
                    input_data,
                    run_id=run_id,
                    session_id=session_id,
                    parent_id=parent_id,
                    is_gui_task=is_gui_task,
                    in_background=asked,
                )
                if not asked and await self._ends_in_turn(task):
                    return task.result
                return self._continue_in_background(
                    task, action, is_gui_task=is_gui_task
                )
            refused = {"status": "error", "error": refusal}
            await self._finish_run(
                action,
                run_id=run_id,
                session_id=session_id,
                parent_id=parent_id,
                outputs=refused,
                status="error",
                action_status=ActionStatus.FAILED,
                is_gui_task=is_gui_task,
                idem_key=idem_key,
            )
            return refused

        logger.debug(f"Starting execution of action {action.name}...")

        was_cancelled = False
        run_token = current_action_run_id.set(run_id)
        # A run inside its turn is no background task, even when the code
        # that called it is one (a sub-agent's actions).
        task_token = bind_task(None)
        try:
            # ────────────────────────────────────────────────────────────
            # 2. Execute
            # ────────────────────────────────────────────────────────────

            status = ""
            outputs = {}

            logger.debug(f"Action type: {action.action_type}")

            if action.action_type == "atomic":
                try:
                    outputs = await self.execute_atomic_action(action, input_data)
                except Exception as e:
                    logger.error(
                        f"[ERROR] Failed to execute atomic action {action.name}: {e}",
                        exc_info=True,
                    )
                    raise e

                logger.debug(
                    f"[OUTPUT DATA] Completed execute_atomic_action: {outputs}"
                )

            else:
                logger.debug(f"Executing divisible action: {action.name}")
                try:
                    outputs = await self.execute_divisible_action(
                        action, input_data, run_id
                    )
                except Exception as e:
                    logger.error(
                        f"[ERROR] Failed to execute divisible action {action.name}: {e}",
                        exc_info=True,
                    )
                    raise e

            # Auto-save large base64 strings in action output to temp files
            # This prevents LLMs from truncating binary data when it appears in context
            outputs = self._extract_base64_to_files(outputs, action.name)

            logger.debug(
                f"[OUTPUT DATA] Final outputs for action {action.name}: {outputs}"
            )

            if status != "error":
                # If the action returned an error dict (either via exception path in
                # execute_atomic_action or an explicit failure from the action body),
                # treat the run as an error so on_action_end and runtime logs reflect it.
                if outputs and outputs.get("status") == "error":
                    status = "error"
                else:
                    status = "success"

        except asyncio.CancelledError:
            # A user force-stop cancelled the turn mid-action. Record the
            # outcome (the event stream and idempotency ledger must show the
            # action was cancelled), but DO NOT swallow the cancellation:
            # catching CancelledError without re-raising un-cancels the task,
            # and the react loop then treated "Action cancelled" as an
            # ordinary failed action and started the NEXT LLM call — a zombie
            # turn the stop's settlement wait could never catch, surfacing as
            # "Stop settlement timed out" + forceful finalize (observed live
            # 2026-08-07, PR #410). The re-raise happens AFTER persistence,
            # at the end of this method.
            status = "error"
            outputs = {"error": "Action cancelled", "error_code": "cancelled"}
            was_cancelled = True
        except Exception as e:
            status = "error"
            outputs = {"error": str(e)}
            logger.exception(f"[ERROR] Exception while executing action {action.name}")
        finally:
            unbind_task(task_token)
            current_action_run_id.reset(run_token)

        output_has_error = bool(outputs) and outputs.get("status") == "error"
        if was_cancelled:
            action_status = ActionStatus.STOPPED
        elif status == "error" or output_has_error:
            action_status = ActionStatus.FAILED
        else:
            action_status = ActionStatus.COMPLETED

        await self._finish_run(
            action,
            run_id=run_id,
            session_id=session_id,
            parent_id=parent_id,
            outputs=outputs,
            status=status,
            action_status=action_status,
            is_gui_task=is_gui_task,
            idem_key=idem_key,
        )

        if was_cancelled:
            # Bookkeeping is done (event stream + ledger show the cancelled
            # outcome); now let the stop actually stop the turn.
            raise asyncio.CancelledError()

        return outputs

    async def _finish_run(
        self,
        action: Action,
        *,
        run_id: str,
        session_id: Optional[str],
        parent_id: Optional[str],
        outputs: Dict,
        status: str,
        action_status: ActionStatus,
        is_gui_task: bool,
        idem_key: Optional[str] = None,
        message: Optional[str] = None,
        display_message: Optional[str] = None,
    ) -> None:
        """The end of an action run, in its turn or as a background task:
        the idempotency ledger, its action_end, the action count, the
        on_action_end hook and in-flight tracking."""
        ended_at = datetime.utcnow().isoformat()

        # ── Idempotency guard: record the outcome durably ──
        # AFTER the side effect, BEFORE anything that could fail below — a
        # crash between the side effect and this line is the §4.2 window the
        # ledger exists to shrink.
        if idem_key and self._idempotency_guard:
            try:
                self._idempotency_guard.complete(idem_key, status, outputs)
            except Exception as exc:
                logger.warning(f"Idempotency guard complete() failed: {exc}")

        # Re-resolve parent_id after execution if hook provided
        if not parent_id and self._get_parent_id:
            parent_id = self._get_parent_id()

        # ────────────────────────────────────────────────────────────────
        # 3. Persist final state
        # ────────────────────────────────────────────────────────────────

        logger.info(f"Action {action.name} completed with status: {status}.")

        # A result may end with an observation block (a browser page view)
        # that newer ones supersede; see _split_observation.
        rendered_output, observation_text, observation = _split_observation(outputs)
        if message is None and action_status is not ActionStatus.STOPPED:
            # The agent reads both parts; a stopped run returned nothing.
            rendered_output = self._gate_after(action, rendered_output, session_id)
            if observation_text:
                observation_text = self._gate_after(
                    action, observation_text, session_id
                )
        event_text = message or (
            f"Action {action.name} completed with output: {rendered_output}."
        )
        if observation_text and not message:
            event_text += f"\n{observation_text}"
        else:
            observation = None
        self._log_event_stream(
            is_gui_task=is_gui_task,
            event_kind="action_end",
            event_type=EventType.ACTION_END,
            event=event_text,
            display_message=display_message
            or f"{action.display_name} → {_DISPLAY_STATUS[action_status]}",
            action_name=action.name,
            action_display_name=action.display_name,
            action_id=run_id,
            action_output=outputs,
            action_status=action_status.value,
            observation=observation,
            # Always pass session_id when present so the event_stream_manager can route
            # to the correct task stream OR fall back to main_stream for transient
            # sessions (e.g. third-party email notification). Previously this gated on
            # is_running_task, which meant conversation-mode actions logged with
            # task_id=None and got attributed to whatever task_stream get_stream()
            # returned via STATE.current_task_id — leaking events into unrelated tasks.
            session_id=session_id,
        )

        # Emit waiting_for_user event when the action ends the run and the
        # session goes back to waiting for the user's next input.
        if outputs and outputs.get("end_turn", False):
            self._log_event_stream(
                is_gui_task=is_gui_task,
                event_kind="waiting_for_user",
                event_type=EventType.WAITING_FOR_USER,
                event="Agent is waiting for user response.",
                display_message=None,
                action_name=action.name,
                action_id=run_id,
                session_id=session_id,
            )

        logger.debug(f"Persisting final state for action {action.name}...")

        # Call on_action_end hook if provided
        if self._on_action_end:
            try:
                result = self._on_action_end(
                    run_id, action, outputs, status, parent_id, ended_at
                )
                if asyncio.iscoroutine(result):
                    await result
            except Exception as exc:
                logger.warning(f"on_action_end hook failed: {exc}")

        logger.debug(f"Final state for action {action.name} persisted.")
        self._inflight.pop(run_id, None)

        logger.debug(f"Action {action.name} removed from in-flight tracking.")

    # ------------------------------------------------------------------
    # Background tasks
    # ------------------------------------------------------------------

    def _may_run_in_background(self, action: Action, session_id: Optional[str]) -> bool:
        """Whether this call may go on as a background task."""
        mode = getattr(action, "background", BackgroundMode.NEVER.value)
        if mode == BackgroundMode.NEVER.value:
            return False
        # A task's handle and end are logged to its session's stream: a call
        # made for no session, or one without a stream (whose events would
        # land in the main session's), runs in its turn.
        return bool(session_id) and self.event_stream_manager.has_stream(session_id)

    async def _ends_in_turn(self, task: BackgroundTask) -> bool:
        """Wait for a call that started in its turn; whether it ended there.
        False once it has run for BACKGROUND_AFTER_S and the limits leave room
        for one more background task."""
        while True:
            try:
                ended, _ = await asyncio.wait(
                    {task.asyncio_task}, timeout=BACKGROUND_AFTER_S
                )
            except asyncio.CancelledError:
                # The turn was stopped: the call stops with it.
                await self.background.stop(task, StopReason.RUN_STOPPED)
                raise
            if ended:
                return True
            if task.running and self.background.refusal(task.session_id) is None:
                return False

    def _task_output_dir(self, session_id: str) -> Path:
        """Where a session's tasks write their output: its workspace."""
        esm = self.event_stream_manager
        try:
            if esm is not None and esm.has_stream(session_id):
                temp_dir = esm.get_stream_by_id(session_id).temp_dir
                if temp_dir is not None:
                    return Path(temp_dir) / "tasks"
        except Exception as exc:
            logger.debug(f"[BACKGROUND] No workspace for {session_id}: {exc}")
        return Path(tempfile.gettempdir()) / "craftbot_tasks" / session_id

    def _start_task(
        self,
        action: Action,
        input_data: Dict,
        *,
        run_id: str,
        session_id: str,
        parent_id: Optional[str],
        is_gui_task: bool,
        in_background: bool,
    ) -> BackgroundTask:
        """Start this run as a task: in the background, or in its turn."""
        task = self.background.create(
            run_id=run_id,
            session_id=session_id,
            action_name=action.name,
            # The run waits for the task unless the call says otherwise.
            wait_for_result=input_data.get(WAIT_FOR_RESULT_INPUT) is not False,
            output_dir=self._task_output_dir(session_id),
            carry=current_run_carry.get() or {},
            in_background=in_background,
        )
        task.asyncio_task = asyncio.ensure_future(
            self._run_background(
                task, action, input_data, parent_id=parent_id, is_gui_task=is_gui_task
            )
        )
        return task

    def _continue_in_background(
        self, task: BackgroundTask, action: Action, *, is_gui_task: bool
    ) -> Dict:
        """The task goes on in the background: return its handle. The
        handle's ACTION_BACKGROUND event takes the place of the run's
        action_end in the turn; the action_end comes when the task ends."""
        wait = task.wait_for_result
        handle = {
            "status": "running_in_background",
            "task_id": task.id,
            "wait_for_result": wait,
            "output_file": str(task.output_path) if task.output_path else None,
        }
        lifetime = task_lifetime_note.get()
        if lifetime:
            then = lifetime
        elif wait:
            then = (
                "This run waits for it: if you end your turn while it is "
                "running, the run continues when you are notified of its result."
            )
        else:
            then = "This run does not wait for it; you are notified if it ends."
        self._log_event_stream(
            is_gui_task=is_gui_task,
            event_kind="action_background",
            event_type=EventType.ACTION_BACKGROUND,
            event=(
                f"Action {action.name} is running as background task {task.id}. "
                f"{then} Do not poll it: task_output reads its output so far, "
                "task_stop stops it."
            ),
            display_message=f"{action.display_name} → running in background",
            action_name=action.name,
            action_display_name=action.display_name,
            action_id=task.run_id,
            # What the run carries goes with the logged handle (never into a
            # prompt: the model reads the message), so a restart that
            # interrupts the task wakes the run with its origin.
            action_output={**handle, "carry": task.carry},
            session_id=task.session_id,
        )
        self.background.started(task)
        logger.info(
            f"[BACKGROUND] {action.name} runs as task {task.id} "
            f"(session={task.session_id}, wait_for_result={wait})"
        )
        return handle

    async def _run_background(
        self,
        task: BackgroundTask,
        action: Action,
        input_data: Dict,
        *,
        parent_id: Optional[str],
        is_gui_task: bool,
    ) -> None:
        """A background task's body, then the end of its run."""
        run_token = current_action_run_id.set(task.run_id)
        task_token = bind_task(task)
        action_status = ActionStatus.FAILED
        outputs: Dict = {}
        try:
            outputs = await self.executor.execute_action(
                action,
                input_data,
                pool=self.background.thread_pool(),
                # A task runs until it ends or is stopped.
                no_timeout=True,
            )
            outputs = self._extract_base64_to_files(outputs, action.name)
            if not (outputs and outputs.get("status") == "error"):
                action_status = ActionStatus.COMPLETED
        except asyncio.CancelledError:
            reason = task.stop_reason or StopReason.SHUTDOWN
            outputs = {
                "status": "error",
                "error": f"Background task {STOP_REASON_TEXT[reason]}.",
            }
        except Exception as e:
            outputs = {"status": "error", "error": str(e)}
            logger.exception(f"[BACKGROUND] Task {task.id} ({action.name}) raised")
        finally:
            unbind_task(task_token)
            current_action_run_id.reset(run_token)
        if task.stop_reason is not None:
            # Stopped, whether its body unwound by cancellation or returned
            # on its own (cooperative stop): what it returned is kept.
            action_status = ActionStatus.STOPPED
        await self._end_background(
            task,
            action,
            outputs,
            action_status,
            parent_id=parent_id,
            is_gui_task=is_gui_task,
        )

    async def _end_background(
        self,
        task: BackgroundTask,
        action: Action,
        outputs: Dict,
        action_status: ActionStatus,
        *,
        parent_id: Optional[str],
        is_gui_task: bool,
    ) -> None:
        """The end of a background task's run (once), then its session is
        notified when the end is one the agent did not ask for."""
        if not task.in_background and action_status is ActionStatus.STOPPED:
            outputs = {"error": "Action cancelled", "error_code": "cancelled"}
        if not self.background.finish(task, action_status, outputs):
            return
        if not task.in_background:
            # It ended in its turn: an ordinary run.
            await self._finish_run(
                action,
                run_id=task.run_id,
                session_id=task.session_id,
                parent_id=parent_id,
                outputs=outputs,
                status="success" if action_status is ActionStatus.COMPLETED else "error",
                action_status=action_status,
                is_gui_task=is_gui_task,
            )
            return
        if task.stop_reason is StopReason.SHUTDOWN:
            # Not logged: the next boot finds the task unfinished in the
            # restored stream and records it as interrupted there.
            self._inflight.pop(task.run_id, None)
            return
        if action_status is ActionStatus.STOPPED and task.stop_reason is not None:
            how = STOP_REASON_TEXT[task.stop_reason]
        else:
            how = _TASK_END_TEXT[action_status]
        where = f" Full output: {task.output_path}." if task.output_path else ""
        # A stopped task keeps what it returned, so its output passes the
        # gate too.
        rendered_output = self._gate_after(
            action, _to_json(outputs, compact=True), task.session_id
        )
        await self._finish_run(
            action,
            run_id=task.run_id,
            session_id=task.session_id,
            parent_id=parent_id,
            # The end names its task, so its notification finds it in the
            # stream once the registry no longer holds the task (a restart,
            # or pruned after keep_ended_minutes).
            outputs={**outputs, "task_id": task.id},
            status="success" if action_status is ActionStatus.COMPLETED else "error",
            action_status=action_status,
            is_gui_task=is_gui_task,
            message=(
                f"Background task {task.id} ({action.name}) {how} after "
                f"{_duration(task.runtime_seconds())}, with output: "
                f"{rendered_output}.{where}"
            ),
            display_message=f"{action.display_name} → {how}",
        )
        if self.background.notifies_on_end(task):
            self.background.wake(task, BACKGROUND_ENDED)

    async def _force_finish(
        self, task: BackgroundTask, outputs: Dict, action_status: ActionStatus
    ) -> None:
        """End a stopped task whose body did not unwind in time (the
        registry's stop): its run ends now, and what the body does later is
        dropped because the task has ended."""
        entry = self._inflight.get(task.run_id) or {}
        action = entry.get("action")
        if action is None:
            self.background.finish(task, action_status, outputs)
            return
        await self._end_background(
            task,
            action,
            outputs,
            action_status,
            parent_id=entry.get("parent_id"),
            is_gui_task=bool(entry.get("is_gui_task")),
        )

    @profile(
        "action_manager_execute_actions_parallel", OperationCategory.ACTION_EXECUTION
    )
    async def execute_actions_parallel(
        self,
        actions: List[Tuple[Action, Dict]],
        context: str,
        event_stream: str,
        parent_id: Optional[str] = None,
        session_id: Optional[str] = None,
        is_running_task: bool = False,
        is_gui_task: bool = False,
        run_ids: Optional[List[Optional[str]]] = None,
        descriptions: Optional[List[Optional[str]]] = None,
    ) -> List[Dict]:
        """
        Execute multiple actions in parallel using asyncio.gather.

        Each action logs its own results to the event stream via execute_action().

        Args:
            actions: List of (Action, input_data) tuples to execute.
            context: Textual context for the current conversation or task.
            event_stream: Serialized event stream for the prompt.
            parent_id: Optional run identifier when executing as a sub-action.
            session_id: Session identifier for logging.
            is_running_task: Whether part of an active task workflow.
            is_gui_task: Whether this is a GUI task.
            run_ids: Each action's run id (execute_action); None entries,
                or no list, generate them.
            descriptions: Each action's description (execute_action); None
                entries, or no list: none.

        Returns:
            List[Dict]: List of output payloads from each action execution.
        """
        if not actions:
            return []
        ids = list(run_ids or [])
        ids += [None] * (len(actions) - len(ids))
        lines = list(descriptions or [])
        lines += [None] * (len(actions) - len(lines))

        if len(actions) > 1 and _is_chain(actions):
            return await self.execute_action_chain(
                actions,
                context=context,
                event_stream=event_stream,
                parent_id=parent_id,
                session_id=session_id,
                is_running_task=is_running_task,
                is_gui_task=is_gui_task,
                run_ids=ids,
                descriptions=lines,
            )

        if len(actions) == 1:
            # Single action - use existing method
            action, input_data = actions[0]
            result = await self.execute_action(
                action=action,
                context=context,
                event_stream=event_stream,
                parent_id=parent_id,
                session_id=session_id,
                is_running_task=is_running_task,
                is_gui_task=is_gui_task,
                input_data=input_data,
                run_id=ids[0],
                description=lines[0],
            )
            return [result]

        # Log parallel execution start (internal logging only, no display message)
        action_names = [a[0].name for a in actions]
        logger.info(
            f"[PARALLEL] Executing {len(actions)} actions in parallel: {action_names}"
        )

        # Create coroutines for parallel execution
        async def execute_single(
            action: Action,
            input_data: Dict,
            action_session_id: str,
            run_id: Optional[str],
            description: Optional[str],
        ) -> Dict:
            return await self.execute_action(
                action=action,
                context=context,
                event_stream=event_stream,
                parent_id=parent_id,
                session_id=action_session_id,
                is_running_task=is_running_task,
                is_gui_task=is_gui_task,
                input_data=input_data,
                run_id=run_id,
                description=description,
            )

        # All parallel actions run under the parent session_id. Real tasks
        # (not bare coroutines) so a cancelled batch can be awaited below.
        parallel_tasks = [
            asyncio.ensure_future(
                execute_single(action, input_data, session_id, run_id, description)
            )
            for (action, input_data), run_id, description in zip(actions, ids, lines)
        ]

        # Execute all actions in parallel
        try:
            results = await asyncio.gather(*parallel_tasks, return_exceptions=True)
        except asyncio.CancelledError:
            # User force-stop: gather cancels the children but raises without
            # waiting for their unwind — which includes each action's
            # cancelled-outcome bookkeeping and the wait for uninterruptible
            # thread bodies. Settling here keeps the stop contract (spinner
            # until the last in-flight action finalizes) for parallel batches
            # exactly as execute_action keeps it for single ones (PR #410).
            await asyncio.wait(parallel_tasks)
            raise

        # Process results, converting exceptions to error dicts.
        # BaseException, not Exception: a child's CancelledError would
        # otherwise pass isinstance() and leak an exception OBJECT into the
        # results list, crashing the status tally below.
        processed = []
        for i, result in enumerate(results):
            if isinstance(result, BaseException):
                logger.error(f"[PARALLEL] Action {actions[i][0].name} failed: {result}")
                processed.append(
                    {
                        "status": "error",
                        "error": str(result),
                        "action_name": actions[i][0].name,
                    }
                )
            else:
                processed.append(result)

        # Log completion (internal logging only, no display message)
        success_count = sum(1 for r in processed if r.get("status") != "error")
        logger.info(
            f"[PARALLEL] Execution complete: {success_count}/{len(actions)} succeeded"
        )

        return processed

    async def execute_action_chain(
        self,
        actions: List[Tuple[Action, Dict]],
        *,
        context: str,
        event_stream: str,
        parent_id: Optional[str] = None,
        session_id: Optional[str] = None,
        is_running_task: bool = False,
        is_gui_task: bool = False,
        run_ids: Optional[List[Optional[str]]] = None,
        descriptions: Optional[List[Optional[str]]] = None,
    ) -> List[Dict]:
        """Run a chain (see agent_core.core.impl.action.chain): its steps one
        after another, in order, then its tail action if every step ran
        cleanly.

        Each step runs like a single action (its own start/end events and
        run id). ``current_chain_position`` tells a step whether another
        follows (so it may skip work only the model's next look needs). The
        chain stops at the first step that fails or sets ``chain_break``;
        each step it did not reach gets an action_end saying so, with its
        run id, so its row settles. A Stop (CancelledError) is never caught
        between steps: the next step must not start after it.
        """
        ids = list(run_ids or [])
        ids += [None] * (len(actions) - len(ids))
        lines = list(descriptions or [])
        lines += [None] * (len(actions) - len(lines))
        steps = sum(1 for action, _ in actions if getattr(action, "chain_group", None))
        results: List[Dict] = []
        stop: Optional[str] = None
        index = 0
        try:
            for index, ((action, input_data), run_id) in enumerate(zip(actions, ids)):
                if stop is not None:
                    results.append(
                        self._log_chain_step_not_run(
                            action, run_id, session_id, is_gui_task, stop
                        )
                    )
                    continue
                token = current_chain_position.set(
                    (index, steps) if index < steps else None
                )
                try:
                    result = await self.execute_action(
                        action=action,
                        context=context,
                        event_stream=event_stream,
                        parent_id=parent_id,
                        session_id=session_id,
                        is_running_task=is_running_task,
                        is_gui_task=is_gui_task,
                        input_data=input_data,
                        run_id=run_id,
                        description=lines[index],
                    )
                finally:
                    current_chain_position.reset(token)
                results.append(result)
                if index < len(actions) - 1:
                    stop = chain_stop_reason(result, index + 1, action.name)
        except asyncio.CancelledError:
            for (action, _), run_id in list(zip(actions, ids))[index + 1 :]:
                self._log_chain_step_not_run(
                    action, run_id, session_id, is_gui_task, "the run was stopped"
                )
            raise
        logger.info(
            f"[CHAIN] {len(results)} step(s): "
            + ", ".join(a.name for a, _ in actions)
            + (f" (stopped: {stop})" if stop else "")
        )
        return results

    def _log_chain_step_not_run(
        self,
        action: Action,
        run_id: Optional[str],
        session_id: Optional[str],
        is_gui_task: bool,
        reason: str,
    ) -> Dict[str, Any]:
        error = (
            f"Not run: the chain stopped ({reason}). Nothing about this step "
            "failed; re-issue it if it is still needed, using the latest page "
            "view."
        )
        output = {"status": "error", "error": error, "not_run": True}
        self._log_event_stream(
            is_gui_task=is_gui_task,
            event_kind="action_end",
            event_type=EventType.ACTION_END,
            event=f"Action {action.name} was not run. {error}",
            display_message=f"{action.display_name} → not run",
            action_name=action.name,
            action_display_name=action.display_name,
            action_id=run_id,
            action_output=output,
            # It never started: shown like a run that was stopped, not failed.
            action_status=ActionStatus.STOPPED.value,
            session_id=session_id,
        )
        return output

    # ------------------------------------------------------------------
    # In-flight inspection
    # ------------------------------------------------------------------
    def inflight_ids(self, session_id: Optional[str] = None) -> set:
        """Run ids of actions currently executing.

        The UI mirrors action state by replaying event-stream records, so a
        single dropped ``action_end`` leaves a row spinning forever. This is
        the authoritative answer to "is that action still running?", used by
        the UI's end-of-run reconciliation to settle rows whose end event
        never arrived. Snapshotted into a set because the dict is mutated
        from the action tasks while the caller iterates.

        Args:
            session_id: Restrict to one session; ``None`` means every session.
        """
        entries = list(self._inflight.items())
        if session_id is None:
            return {run_id for run_id, _ in entries}
        return {
            run_id for run_id, entry in entries if entry.get("session_id") == session_id
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _log_event_stream(
        self,
        is_gui_task: bool,
        event_kind: str,
        event_type: EventType,
        event: str,
        display_message: Optional[str],
        action_name: str,
        session_id: Optional[str] = None,
        action_display_name: Optional[str] = None,
        action_id: Optional[str] = None,
        action_input: Optional[Dict] = None,
        action_description: Optional[str] = None,
        action_output: Optional[Dict] = None,
        action_status: Optional[str] = None,
        observation: Optional[Dict] = None,
    ) -> None:
        """Log action events to the unified event stream.

        Args:
            is_gui_task: Whether this is a GUI task (affects event kind labeling)
            event_kind: Free-text label used in the prompt-facing snapshot
                (e.g., ``"action_start"`` / ``"GUI action start"``).
            event_type: Closed-set category for UI routing.
            event: Full event message
            display_message: Short display message for UI
            action_name: Name of the action
            session_id: Task/session ID to ensure event goes to correct stream.
                       CRITICAL for concurrent task execution - without this,
                       events may go to the wrong task's stream.
            action_id: Stable identifier paired across an action's
                start and end events. Generated by ``ActionManager`` (as
                ``run_id`` locally) so the UI can pair start↔end across
                parallel calls of the same action.
            action_input: Structured input dict for action_start events.
            action_description: What the model said the call does, for
                action_start events (the action's line in the chat).
            action_output: Structured output dict for action_end events.
            action_status: How the run ended, for action_end events.
            observation: The observation block's metadata (see
                _split_observation), for action_end events that carry one.
        """
        if not self.event_stream_manager:
            logger.warning(
                f"No event stream manager to log to for event kind: {event_kind}"
            )
            return

        if is_gui_task:
            gui_event_labels = {
                "action_start": "GUI action start",
                "action_end": "GUI action end",
            }
            kind = gui_event_labels.get(event_kind, f"GUI {event_kind}")
        else:
            kind = event_kind

        self.event_stream_manager.log(
            kind,
            event,
            event_type=event_type,
            display_message=display_message,
            action_name=action_name,
            action_display_name=action_display_name,
            action_id=action_id,
            action_input=action_input,
            action_description=action_description,
            action_output=action_output,
            action_status=action_status,
            task_id=session_id,
            **({"observation": observation} if observation else {}),
        )

    # ------------------------------------------------------------------
    # Action execution primitives
    # ------------------------------------------------------------------

    @profile("action_manager_execute_atomic_action", OperationCategory.ACTION_EXECUTION)
    async def execute_atomic_action(self, action: Action, input_data: Dict) -> Dict:
        try:
            output = await self.executor.execute_action(action, input_data)

            logger.debug(f"The action output is:\n{output}")

            if "error" in output:
                logger.error(f"Action execution error: {output['error']}")
                return output

            logger.debug(f"[ACTION] Parsed action output: {output}")
            return output

        except Exception as e:
            logger.exception("Error occurred while executing atomic action")
            # Mark status=error so the caller (execute_action) propagates "error" to
            # the action_end event, the UI display_status, and the on_action_end hook.
            # Without this, the action is reported as "completed/success" despite raising.
            return {"status": "error", "error": f"Execution failed: {str(e)}"}

    @staticmethod
    def _parse_action_output(raw_output: str) -> Any:
        """Attempt to decode a JSON object from captured stdout."""
        if not raw_output:
            return {}

        ansi_escape = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")
        cleaned = ansi_escape.sub("", raw_output).strip()

        if not cleaned:
            return {}

        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            logger.debug(
                "Raw action output was not pure JSON; attempting to extract payload."
            )
            json_start_candidates = [
                idx for idx in (cleaned.find("{"), cleaned.find("[")) if idx != -1
            ]
            if not json_start_candidates:
                raise

            start = min(json_start_candidates)
            end_brace = cleaned.rfind("}")
            end_bracket = cleaned.rfind("]")
            end_candidates = [idx for idx in (end_brace, end_bracket) if idx != -1]
            if not end_candidates:
                raise

            end = max(end_candidates)
            candidate = cleaned[start : end + 1]
            parsed = json.loads(candidate)
            logger.debug("Recovered JSON payload from action output.")
            return parsed

    @profile(
        "action_manager_execute_divisible_action", OperationCategory.ACTION_EXECUTION
    )
    async def execute_divisible_action(self, action, input_data, parent_id) -> Dict:
        results = {}
        for sub in action.sub_actions:
            results[sub.name] = await self.execute_action(
                sub,
                context=str(input_data),
                event_stream="",
                parent_id=parent_id,
                input_data=input_data if isinstance(input_data, dict) else None,
            )
        return results

    @staticmethod
    def _extract_base64_to_files(data: dict, action_name: str) -> dict:
        """
        Scan action output for large base64 data URLs and save them to temp files.
        Replaces the base64 string with the file path so LLMs don't truncate it.
        """
        import tempfile
        import base64
        import re

        if not isinstance(data, dict):
            return data

        MIN_BASE64_LENGTH = 500  # Only process strings longer than this

        def process_value(key: str, value):
            if not isinstance(value, str) or len(value) < MIN_BASE64_LENGTH:
                return value

            # Check for data URL format: data:image/png;base64,iVBOR...
            match = re.match(r"^data:([\w/+.-]+);base64,(.+)$", value, re.DOTALL)
            if match:
                mime_type = match.group(1)
                b64_data = match.group(2)
                ext = {
                    "image/png": ".png",
                    "image/jpeg": ".jpg",
                    "image/gif": ".gif",
                    "image/webp": ".webp",
                    "application/pdf": ".pdf",
                }.get(mime_type, ".bin")

                try:
                    decoded = base64.b64decode(b64_data)
                    tmp = tempfile.NamedTemporaryFile(
                        delete=False,
                        suffix=ext,
                        prefix=f"{action_name}_{key}_",
                    )
                    tmp.write(decoded)
                    tmp.close()
                    logger.info(
                        f"[ACTION] Saved base64 {key} ({len(b64_data)} chars) to {tmp.name}"
                    )
                    return tmp.name
                except Exception as e:
                    logger.warning(f"[ACTION] Failed to extract base64 from {key}: {e}")

            return value

        result = {}
        for k, v in data.items():
            if isinstance(v, dict):
                result[k] = ActionManager._extract_base64_to_files(v, action_name)
            elif isinstance(v, list):
                result[k] = [
                    ActionManager._extract_base64_to_files(item, action_name)
                    if isinstance(item, dict)
                    else process_value(k, item)
                    if isinstance(item, str)
                    else item
                    for item in v
                ]
            else:
                result[k] = process_value(k, v)
        return result
