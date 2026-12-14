"""Execution-scoped context for in-process actions.

``current_input_data`` holds the full ``input_data`` dict of the action
currently executing in this context. It exists so cross-cutting helpers
deep inside an action's call tree (e.g. multi-account routing reading the
``account`` hint) can see routing keys without threading them through
every action function signature.

Scope rules:
  - Set only by the internal executors (``_atomic_action_internal*``),
    reset in a ``finally`` — never leaks across actions.
  - Sync actions run in a thread pool inside a copy of the caller's
    context; the executor wraps the call and sets the var inside the worker
    thread (see ``run_with_input_context``).
  - Sandboxed (subprocess) actions cannot see it at all — helpers must
    treat a ``None`` value as "no context available".
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Callable, Dict, Optional, Tuple

current_input_data: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "current_input_data", default=None
)

# Trusted turn origin, set by the host around action execution and inherited
# by asyncio tasks and copied thread contexts. Kept separate from action
# inputs so a sender/LLM cannot claim owner status in tool parameters.
current_message_origin: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "current_message_origin", default=None
)

# Run id of the action executing in this context (ActionManager.execute_action
# sets it around the run). A chat message the action records carries it, so
# the message the chat showed while the reply was written becomes this one.
current_action_run_id: ContextVar[Optional[str]] = ContextVar(
    "current_action_run_id", default=None
)

# What the current run carries from turn to turn (the host's trigger payload
# keys: origin, workflow, run source), set by the host around a turn. A
# background task started in the turn keeps a copy, so the turn its result
# wakes continues the same run with the same origin and permissions.
current_run_carry: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "current_run_carry", default=None
)

# What the handles of a run's background tasks say about the tasks'
# lifetime, when the run sets it (a sub-agent's: they stop when it ends,
# or, for a background sub-agent, run on and wake it).
task_lifetime_note: ContextVar[Optional[str]] = ContextVar(
    "task_lifetime_note", default=None
)

# (step index, number of steps) of the chain step executing in this context
# (ActionManager.execute_action_chain); None outside a chain and for a
# chain's tail action. A step that is not the last can skip work only the
# model's next look needs (e.g. the browser's page view).
current_chain_position: ContextVar[Optional[Tuple[int, int]]] = ContextVar(
    "current_chain_position", default=None
)


def run_with_input_context(
    function_to_call: Callable[[dict], dict], input_data: dict
) -> dict:
    """Call a sync action with ``current_input_data`` set for its duration.

    Used as the thread-pool target, run inside a copy of the caller's
    context: the var is set (and reset) inside the thread so it scopes to
    this action alone.
    """
    token = current_input_data.set(input_data)
    try:
        return function_to_call(input_data)
    finally:
        current_input_data.reset(token)
