# -*- coding: utf-8 -*-
"""
Session dataclass — the single work primitive of the agent.

A Session is a persistent, standalone agent lane. Every session has its own
event stream, its own durable trigger queue, its own serial agent loop, and
its own loaded skills, todos and run budgets. The actions a session prints in
<actions> follow from its type alone (SessionType.BASE_ACTION_SETS).

Sessions never "end": a run (wake → work → final message) simply stops
enqueuing continuation triggers, and the session waits for its next input.
Sessions exist until the user deletes them (main is permanent).
"""

from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
import json
from typing import List, Dict, Any, Optional, Tuple

from agent_core.core.models.reasoning import ReasoningChoice
from agent_core.core.session.todo import TodoItem


class SessionType:
    """Allowed session types (plain constants — stored as strings)."""

    MAIN = "main"
    CHAT = "chat"
    AGENT_APP = "agent_app"
    # One memory-processing run: created when the run starts, deleted when
    # it ends. Never listed in the sidebar; Settings > Memory shows the run.
    MEMORY = "memory"

    ALL = (MAIN, CHAT, AGENT_APP, MEMORY)

    # Action sets whose schemas every session of a type prints in <actions>,
    # on top of the always-present "core". This is the whole list: nothing a
    # run does changes it. Loading more sets is a read (add_action_sets puts
    # their schemas into the session's event stream), so the printed list can
    # never accumulate across runs and the prompt prefix stays cacheable.
    BASE_ACTION_SETS: Dict[str, Tuple[str, ...]] = {
        MAIN: (),
        CHAT: (),
        AGENT_APP: ("file_operations", "code_execution", "a2app"),
        MEMORY: (),
    }


# The singleton main session id. All ambient input (integrations, scheduler,
# special workflows, restart notices, dead letters) lands here.
MAIN_SESSION_ID = "main"


def _stored_reasoning_effort(value: Any) -> Optional[str]:
    """A persisted reasoning choice, or None when absent or no longer valid
    (no choice: the session runs at the default level of the model in use).
    """
    return value if value in {choice.value for choice in ReasoningChoice} else None


@dataclass
class Session:
    """
    A persistent agent session.

    Attributes:
        id: Unique identifier (``main`` for the main session).
        type: One of SessionType.ALL — main | chat | agent_app | memory.
        title: Human-readable title shown in the sidebar (auto-generated
            for chat sessions after the first exchange, renamable).
        created_at: ISO timestamp when the session was created.
        last_active_at: ISO timestamp of the last run activity.
        archived: Soft-hide flag (session kept, hidden from the sidebar).
        compiled_actions: Action names printed in <actions>, compiled from
            the type's base sets by the SessionManager at create/restore.
            Runtime only: derived, never persisted.
        selected_skills: Skills currently loaded into this session.
        todos: Current todo list for the active run.
        workspace_dir: Persistent scratch directory for this session.
        project_folder: The user's project this chat works in, or None. Its
            tools use it for relative paths and as the folder of commands and
            searches (agent_core/core/action/project_folder.py). Fixed for the
            life of the session: it is part of the cached <session> block.
        extra_folders: More folders of the user's that belong to that
            project. Fixed as well.
        opened_in: Name of the app the chat was started from (an ACP client),
            or None when it was started in CraftBot. Fixed as well.
        agent_app_project_id: Historical identity retained for older saved conversations.
        agent_app_framework_key: Registry identity of the Agent App this session
            works in, separate from the legacy project id. An app can have any
            number of sessions.
        agent_app_main: Whether this is its app's main session: where the
            app's own requests go, like Main for the agent. Each app has one.
        shown_app_key: The Agent App that opens beside this session, or None.
        linked_app_keys: Every Agent App this session has shown, latest first.
            It lists the session in those apps' panels.
        forked_from: The session this one is a copy of (app/session/fork.py),
            made at ``forked_at`` (epoch seconds). Or None.
        gui_mode: Whether this session drives the GUI action space.
        reasoning_effort: The session's reasoning choice (a ReasoningChoice
            value, picked in the chat input). None while the user has never
            picked one: each request then runs at the default level of the
            model serving it, so the session follows a model switch.
        input_tokens/output_tokens/cache_tokens: LLM usage breakdown for
            the current run.
        total_input_tokens/total_output_tokens/total_cache_tokens: the same
            breakdown accumulated across every run in this session.
    """

    id: str
    type: str = SessionType.CHAT
    title: str = ""
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    last_active_at: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    archived: bool = False
    # Capabilities
    compiled_actions: List[str] = field(default_factory=list)
    selected_skills: List[str] = field(default_factory=list)
    # Backup of CLI actions when in GUI mode (internal use only)
    _saved_cli_actions: List[str] = field(default_factory=list)
    # Run state
    todos: List[TodoItem] = field(default_factory=list)
    workspace_dir: Optional[str] = None
    project_folder: Optional[str] = None
    extra_folders: List[str] = field(default_factory=list)
    opened_in: Optional[str] = None
    agent_app_project_id: Optional[str] = None
    agent_app_framework_key: Optional[str] = None
    agent_app_framework_pending: bool = False
    agent_app_main: bool = False
    shown_app_key: Optional[str] = None
    linked_app_keys: List[str] = field(default_factory=list)
    forked_from: Optional[str] = None
    forked_at: float = 0.0
    gui_mode: bool = False
    reasoning_effort: Optional[str] = None
    # Per-run usage counters
    input_tokens: int = 0
    output_tokens: int = 0
    cache_tokens: int = 0
    # Cumulative session totals — deliberately NOT cleared by
    # reset_run_counters(); they span every run in this session.
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_tokens: int = 0

    @property
    def agent_app(self) -> Optional[Tuple[str, str]]:
        """(location, id) of the Agent App this session belongs to, from its
        registry identity: a JSON list ending in the app's location (its
        directory, or its URL when it is connected by one) and its id."""
        try:
            _, location, app_id = json.loads(self.agent_app_framework_key or "")
        except (TypeError, ValueError):
            return None
        if not all(isinstance(part, str) and part for part in (location, app_id)):
            return None
        return location, app_id

    def show_app(self, key: Optional[str]) -> None:
        """Open an Agent App beside this session (None: no app). An app it has
        shown keeps the session in its list."""
        self.shown_app_key = key
        if key:
            self.linked_app_keys = [
                key,
                *(linked for linked in self.linked_app_keys if linked != key),
            ]

    @property
    def base_action_sets(self) -> List[str]:
        """The action sets this session prints in <actions> (besides core)."""
        return list(SessionType.BASE_ACTION_SETS[self.type])

    @property
    def titled_by_request(self) -> bool:
        """Whether the user's first request names this session. Main, an app's
        build and an app's main session have a name from the start."""
        if self.agent_app_main or self.agent_app_framework_pending:
            return False
        return self.type in (SessionType.CHAT, SessionType.AGENT_APP)

    def touch(self) -> None:
        """Update last_active_at to now."""
        self.last_active_at = datetime.utcnow().isoformat()

    def reset_run_counters(self) -> None:
        """Reset per-run usage counters (called when a new run starts)."""
        self.input_tokens = 0
        self.output_tokens = 0
        self.cache_tokens = 0

    def get_current_todo(self) -> Optional[TodoItem]:
        """
        Return the todo item that should be worked on next.

        First looks for any todo marked as in_progress, then falls back
        to the first pending todo. Returns None if all todos are completed.
        """
        for todo in self.todos:
            if todo.status == "in_progress":
                return todo
        for todo in self.todos:
            if todo.status == "pending":
                return todo
        return None

    def all_todos_completed(self) -> bool:
        """Check if all todos are completed."""
        if not self.todos:
            return True
        return all(t.status == "completed" for t in self.todos)

    def to_dict(self) -> Dict[str, Any]:
        """Return a dictionary representation of the session."""
        return {
            "id": self.id,
            "type": self.type,
            "title": self.title,
            "created_at": self.created_at,
            "last_active_at": self.last_active_at,
            "archived": self.archived,
            "selected_skills": self.selected_skills,
            "todos": [todo.to_dict() for todo in self.todos],
            "workspace_dir": self.workspace_dir,
            "project_folder": self.project_folder,
            "extra_folders": self.extra_folders,
            "opened_in": self.opened_in,
            "agent_app_project_id": self.agent_app_project_id,
            "agent_app_framework_key": self.agent_app_framework_key,
            "agent_app_framework_pending": self.agent_app_framework_pending,
            "agent_app_main": self.agent_app_main,
            "shown_app_key": self.shown_app_key,
            "linked_app_keys": self.linked_app_keys,
            "forked_from": self.forked_from,
            "forked_at": self.forked_at,
            "gui_mode": self.gui_mode,
            "reasoning_effort": self.reasoning_effort,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_tokens": self.cache_tokens,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_cache_tokens": self.total_cache_tokens,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Session":
        """Create a Session from a dictionary."""
        todos = [TodoItem.from_dict(t) for t in data.get("todos", [])]
        app_key = data.get("agent_app_framework_key")
        return cls(
            id=data["id"],
            type=data.get("type", SessionType.CHAT),
            title=data.get("title", ""),
            created_at=data.get("created_at", datetime.utcnow().isoformat()),
            last_active_at=data.get("last_active_at", datetime.utcnow().isoformat()),
            archived=data.get("archived", False),
            selected_skills=data.get("selected_skills", []),
            todos=todos,
            workspace_dir=data.get("workspace_dir"),
            project_folder=data.get("project_folder"),
            extra_folders=list(data.get("extra_folders", [])),
            opened_in=data.get("opened_in"),
            agent_app_project_id=data.get("agent_app_project_id"),
            agent_app_framework_key=app_key,
            agent_app_framework_pending=data.get("agent_app_framework_pending", False),
            agent_app_main=data.get("agent_app_main", bool(app_key)),
            shown_app_key=data.get("shown_app_key", app_key),
            linked_app_keys=list(
                data.get("linked_app_keys", [app_key] if app_key else [])
            ),
            forked_from=data.get("forked_from"),
            forked_at=data.get("forked_at", 0.0),
            gui_mode=data.get("gui_mode", False),
            reasoning_effort=_stored_reasoning_effort(data.get("reasoning_effort")),
            input_tokens=data.get("input_tokens", 0),
            output_tokens=data.get("output_tokens", 0),
            cache_tokens=data.get("cache_tokens", 0),
            total_input_tokens=data.get("total_input_tokens", 0),
            total_output_tokens=data.get("total_output_tokens", 0),
            total_cache_tokens=data.get("total_cache_tokens", 0),
        )
