# -*- coding: utf-8 -*-
"""
Sub-agent registry.

Every sub-agent type lives in its own module under :mod:`app.subagent.definitions`
and calls :func:`register_subagent` at import time. That gives each type a
single place where its prompt and allowed actions are defined.

``sub_task_end`` is the universal terminator action. The registry appends
it to every definition's action list automatically; it must NEVER be
listed by the definition itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Dict, Iterable, List, Optional, Tuple

if TYPE_CHECKING:
    from app.subagent.types import SubAgent

from app.logger import logger


# The action that ends a sub-agent's run. Auto-injected by the registry so
# definitions cannot accidentally omit it or list it twice.
SUB_TASK_END_ACTION = "sub_task_end"

# A veto on premature sub_task_end calls: (sub, parameters) → rejection text,
# or None to allow the end.
EarlyEndGuard = Callable[["SubAgent", Dict[str, object]], Optional[str]]


@dataclass(frozen=True)
class SubAgentDefinition:
    """Frozen per-type configuration.

    Fields:
        name: The agent_type string used by ``spawn_subagent``.
        description: One short sentence describing what this type does and
            any special query requirement (e.g. "must include a DoD").
            Shown to the spawning agent in the ``spawn_subagent`` action's
            description — keep it tight: ~80–120 chars, no trailing period
            needed.
        system_prompt: The type's own system prompt: its role, workflow,
            rules and ending. The runtime appends the decision instructions
            (batching rules, reply format, the <actions> list) and the
            environment, so the prompt never lists actions or the format.
        actions: Frozen tuple of action names this type may invoke,
            INCLUDING ``sub_task_end`` (auto-injected). Anything outside
            this set is refused by the runner.
        early_end_guard: Optional veto on premature sub_task_end calls. The
            runner logs the rejection into the sub's stream (costing one
            turn) and the loop continues. After MAX_END_REFUSALS refusals
            (runner.py) the end goes through, so the caller must handle a
            result the guard would refuse.
        reasoning: Optional reasoning ceiling ("low", "medium", ...) for
            every LLM call of this type. It only ever lowers the chat's own
            choice (see agent_core ``reasoning_ceiling``); None runs at the
            chat's choice.
        decision_instructions: Optional replacement for
            SUBAGENT_DECISION_INSTRUCTIONS (batching rules, reply format and
            the ``{action_candidates}`` slot).
        decision_prompt: Optional replacement for SUBAGENT_DECISION_PROMPT
            (the first request's user message, with ``{query}``,
            ``{session_state}`` and ``{event_stream}``).
        app_tools: Whether it also gets the tools another app gives to the
            chat it works for (app/session/tool_servers.py).
    """

    name: str
    description: str
    system_prompt: str
    actions: Tuple[str, ...]
    early_end_guard: Optional[EarlyEndGuard] = None
    reasoning: Optional[str] = None
    decision_instructions: Optional[str] = None
    decision_prompt: Optional[str] = None
    app_tools: bool = False

    @property
    def compiled_actions(self) -> List[str]:
        """Mutable list copy for handing to a :class:`SubAgent`."""
        return list(self.actions)


# Process-wide registry. Populated by ``register_subagent`` calls in
# ``app.subagent.definitions.*`` modules at import time.
_REGISTRY: Dict[str, SubAgentDefinition] = {}


def register_subagent(
    *,
    name: str,
    description: str,
    system_prompt: str,
    actions: Iterable[str],
    early_end_guard: Optional[EarlyEndGuard] = None,
    reasoning: Optional[str] = None,
    decision_instructions: Optional[str] = None,
    decision_prompt: Optional[str] = None,
    app_tools: bool = False,
) -> None:
    """Register a sub-agent type.

    Args:
        name: Unique agent_type identifier (e.g. ``"research_agent"``).
        description: One short sentence shown to the spawning agent in
            the ``spawn_subagent`` action description. Keep it tight.
        system_prompt: The type's own system prompt (see
            :class:`SubAgentDefinition`).
        actions: Action names this type may invoke. ``sub_task_end`` is
            auto-appended; do NOT list it here.
        early_end_guard: Optional veto on premature sub_task_end calls.
        reasoning: Optional reasoning ceiling for this type's LLM calls.
        decision_instructions: Optional decision instructions (see
            :class:`SubAgentDefinition`).
        decision_prompt: Optional first-request prompt.
        app_tools: Whether it gets the tools another app gives to its chat.

    Raises:
        ValueError: if ``name`` is already registered, ``description`` is
            empty, ``actions`` contains ``sub_task_end`` (which is
            auto-injected), or ``actions`` is empty after de-duplication.
    """
    if name in _REGISTRY:
        raise ValueError(
            f"Sub-agent type {name!r} is already registered. "
            "Each definition file should call register_subagent exactly once."
        )

    description = (description or "").strip()
    if not description:
        raise ValueError(
            f"Definition for {name!r} has no description. Every sub-agent "
            "needs a one-line description for the spawn_subagent action."
        )

    cleaned: List[str] = []
    seen = set()
    for action in actions:
        if action == SUB_TASK_END_ACTION:
            raise ValueError(
                f"Definition for {name!r} listed {SUB_TASK_END_ACTION!r} "
                "explicitly. This action is auto-injected by the registry — "
                "remove it from the actions list."
            )
        if action in seen:
            continue
        seen.add(action)
        cleaned.append(action)

    if not cleaned:
        raise ValueError(
            f"Definition for {name!r} has no actions. Every sub-agent "
            "needs at least one tool besides sub_task_end."
        )

    cleaned.append(SUB_TASK_END_ACTION)

    _REGISTRY[name] = SubAgentDefinition(
        name=name,
        description=description,
        system_prompt=system_prompt,
        actions=tuple(cleaned),
        early_end_guard=early_end_guard,
        reasoning=reasoning,
        decision_instructions=decision_instructions,
        decision_prompt=decision_prompt,
        app_tools=app_tools,
    )
    logger.debug(f"[SubAgentRegistry] Registered {name!r} with {len(cleaned)} actions")


def get_subagent_definition(name: str) -> SubAgentDefinition:
    """Look up a sub-agent definition or raise ``ValueError``."""
    defn = _REGISTRY.get(name)
    if defn is None:
        raise ValueError(
            f"Unknown sub-agent type: {name!r}. "
            f"Registered types: {list_subagent_names()}"
        )
    return defn


def list_subagent_names() -> List[str]:
    """Return the sorted list of registered sub-agent type names."""
    return sorted(_REGISTRY)


__all__ = [
    "SUB_TASK_END_ACTION",
    "EarlyEndGuard",
    "SubAgentDefinition",
    "register_subagent",
    "get_subagent_definition",
    "list_subagent_names",
]
