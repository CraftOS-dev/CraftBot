# -*- coding: utf-8 -*-
"""
Sub-agent runtime record.

Per-type configuration (system prompt, allowed actions) lives
in :mod:`app.subagent.definitions`, one file per type registered through
:mod:`app.subagent.registry`. This module holds only the record of one run.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

from app.session.project_folder import Project
from app.subagent.worktree import Worktree


# Terminal statuses. Anything else means the sub-agent is still running.
SUBAGENT_TERMINAL_STATUSES = frozenset({"completed", "failed", "error"})


@dataclass
class SubAgent:
    """
    A single sub-agent run.

    Not a Session: it is never persisted, never listed in the UI and lives
    only until its run ends. Its LLM usage is attributed to the spawning
    session by the LLM layer.
    """

    id: str
    agent_type: str
    # The session whose turn spawned it (None: none, the main session's
    # workspace and browser are used).
    parent_session_id: Optional[str]
    query: str
    compiled_actions: List[str]

    # Isolation (spawn_subagent isolation="worktree"): the repository it
    # works on in a git worktree of its own, and that worktree once created.
    repository: Optional[str] = None
    worktree: Optional[Worktree] = None

    # The project folder it works in: that of the chat it works for, or the
    # same place in its worktree. None in a chat without one.
    project: Optional[Project] = None

    # Lifecycle. Allowed statuses: running | completed | failed | error.
    status: str = "running"
    result: Optional[str] = None
    # Turns taken (each turn is one decision, which may batch actions).
    iterations: int = 0
    # sub_task_end calls its definition's early_end_guard refused.
    end_refusals: int = 0

    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    ended_at: Optional[str] = None

    def is_terminal(self) -> bool:
        """True once the sub-agent has reached any terminal status."""
        return self.status in SUBAGENT_TERMINAL_STATUSES

    def terminate(self, status: str, result: str) -> None:
        """Set the terminal status, result, and ``ended_at`` together."""
        self.status = status
        self.result = result
        self.ended_at = datetime.utcnow().isoformat()

    def resume(self) -> None:
        """Running again after an end (a background sub-agent woken by one
        of its background tasks): its next end sets a new result."""
        self.status = "running"
        self.result = None
        self.ended_at = None


__all__ = [
    "SUBAGENT_TERMINAL_STATUSES",
    "SubAgent",
]
