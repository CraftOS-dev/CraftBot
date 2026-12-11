# -*- coding: utf-8 -*-
"""Action chains: steps that run in order in one turn.

A non-parallelizable action normally runs alone in its turn, so a three-step
form costs three LLM round trips. A *chain* lets one decision list several
actions of the same ``chain_group`` (e.g. every ``mini_browser_*`` action
that works on the page). They run one after another in that turn, each
acting on what the model saw before the chain:

    type "Ada" into [42]  →  type "ada@example.com" into [43]  →  click [49]

Optionally a chain ends with one of ``CHAIN_TAIL_ACTIONS`` (``sub_task_end``),
which runs only if every step before it succeeded without changing what it
was meant to act on.

A chain stops at the first step that fails or whose result carries
``chain_break`` (its producer's way of saying the next steps' targets may be
gone, e.g. the page navigated). The remaining steps are reported as not run,
so the model re-plans from the fresh result.
"""

from __future__ import annotations

from typing import Any, Callable, List, Optional, Sequence, Tuple, TypeVar

#: Most steps one chain may hold (a tail action not counted).
MAX_CHAIN_ACTIONS = 5
#: Actions that may close a chain (they run only after a clean chain).
CHAIN_TAIL_ACTIONS = frozenset({"sub_task_end"})
#: Result key a step sets to stop the chain after it (a short reason).
CHAIN_BREAK_KEY = "chain_break"

T = TypeVar("T")


def split_chain(
    items: Sequence[T],
    *,
    group_of: Callable[[T], Optional[str]],
    name_of: Callable[[T], Optional[str]],
    limit: Optional[int] = None,
) -> Optional[Tuple[List[T], List[T]]]:
    """``(kept, overflow)`` when ``items`` form a chain, else None.

    A chain is two or more items whose steps all share one non-empty chain
    group, optionally followed by one tail action. ``kept`` is what runs: at
    most ``limit`` steps (MAX_CHAIN_ACTIONS), plus the tail when no step was
    cut. ``overflow`` is what was cut, including the tail if any step was.
    """
    limit = MAX_CHAIN_ACTIONS if limit is None else limit
    if limit < 1 or len(items) < 2:
        return None
    body = list(items)
    tail: List[T] = []
    if name_of(body[-1]) in CHAIN_TAIL_ACTIONS:
        tail = [body.pop()]
    if not body:
        return None
    groups = {group_of(item) for item in body}
    if len(groups) != 1:
        return None
    (group,) = groups
    if not group:
        return None
    kept, overflow = body[:limit], body[limit:]
    if overflow:
        return kept, overflow + tail
    return kept + tail, []


def chain_stop_reason(result: Any, step: int, name: str) -> Optional[str]:
    """Why the chain stops after step ``step`` (1-based) returned ``result``,
    or None when it goes on."""
    if not isinstance(result, dict):
        return f"step {step} ({name}) returned no result"
    if result.get("status") == "error":
        return f"step {step} ({name}) failed"
    reason = result.get(CHAIN_BREAK_KEY)
    if reason:
        return f"after step {step} ({name}) {reason}"
    return None
