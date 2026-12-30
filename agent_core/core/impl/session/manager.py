# -*- coding: utf-8 -*-
"""
Shared SessionManager for agent_core.

Owns the registry of persistent sessions (main / chat / agent_app), their
loaded capabilities (action sets + skills), todos, run budgets, workspace
directories, and their LLM session caches. Runtime-specific behavior is
injected via hooks:

State hooks:
- get_agent_property / set_agent_property: session-scoped state access

Event stream hooks:
- on_stream_create: called when a session is created to set up its stream
- on_stream_remove: called when a session is deleted to tear its stream down

Persistence hooks:
- on_session_persist: called on every session state change
- on_session_delete: called when a session is deleted
"""

import asyncio
import json
import re
import shutil
import uuid
from pathlib import Path
from typing import Callable, Iterable, List, Dict, Any, Optional

from agent_core.core.session import (
    Session,
    SessionType,
    TodoItem,
    MAIN_SESSION_ID,
)
from agent_core.core.session.project_instructions import read_project_instructions
from agent_core.core.state import StateSession
from agent_core.core.event_stream.event import EventType
from agent_core.core.impl.llm import LLMCallType
from agent_core.core.models.reasoning import ReasoningChoice

from agent_core.utils.logger import logger


# =============================================================================
# Hook Type Definitions
# =============================================================================

GetAgentPropertyHook = Callable[[str, Any], Any]
SetAgentPropertyHook = Callable[[str, Any], None]

OnStreamCreateHook = Callable[[str, Path], None]  # (session_id, workspace_dir)
OnStreamRemoveHook = Callable[[str], None]  # (session_id)

OnSessionPersistHook = Callable[[Session], None]
OnSessionDeleteHook = Callable[[str], None]  # (session_id)


class SessionManager:
    """
    Registry and lifecycle owner for persistent agent sessions.

    Sessions are never "ended" by the agent — they exist until the user
    deletes them. There is no task lifecycle: a session's runs start when a
    trigger wakes it and stop when the agent finishes without enqueuing a
    continuation.
    """

    def __init__(
        self,
        event_stream_manager,
        llm_interface=None,
        context_engine=None,
        workspace_root: Optional[Path] = None,
        *,
        get_agent_property: Optional[GetAgentPropertyHook] = None,
        set_agent_property: Optional[SetAgentPropertyHook] = None,
        on_stream_create: Optional[OnStreamCreateHook] = None,
        on_stream_remove: Optional[OnStreamRemoveHook] = None,
        on_session_persist: Optional[OnSessionPersistHook] = None,
        on_session_delete: Optional[OnSessionDeleteHook] = None,
    ):
        self.event_stream_manager = event_stream_manager
        self.llm_interface = llm_interface
        self.context_engine = context_engine
        self.sessions: Dict[str, Session] = {}
        self.workspace_root = workspace_root or Path(".")

        self._get_agent_property = get_agent_property or (lambda name, default: default)
        self._set_agent_property = set_agent_property or (lambda name, value: None)

        self._on_stream_create = on_stream_create
        self._on_stream_remove = on_stream_remove
        self._on_session_persist = on_session_persist
        self._on_session_delete = on_session_delete

    # ─────────────────────── Lookup ──────────────────────────────────────────

    def get(self, session_id: Optional[str]) -> Optional[Session]:
        """Look up a session by its id."""
        if not session_id:
            return None
        return self.sessions.get(session_id)

    @property
    def main(self) -> Optional[Session]:
        """The permanent main session."""
        return self.sessions.get(MAIN_SESSION_ID)

    def list_sessions(self, include_archived: bool = False) -> List[Session]:
        """The sidebar's sessions: main first, then agent_app, then chats
        newest-first. Memory sessions are never listed."""
        sessions = [
            s
            for s in self.sessions.values()
            if s.type != SessionType.MEMORY and (include_archived or not s.archived)
        ]

        type_rank = {SessionType.MAIN: 0, SessionType.AGENT_APP: 1, SessionType.CHAT: 2}

        # Newest-first within each type bucket (two-pass stable sort)
        sessions.sort(key=lambda s: s.last_active_at, reverse=True)
        sessions.sort(key=lambda s: type_rank.get(s.type, 3))
        return sessions

    # ─────────────────────── Creation ─────────────────────────────────────────

    def ensure_main(self) -> Session:
        """Create the main session if it does not exist yet."""
        existing = self.sessions.get(MAIN_SESSION_ID)
        if existing:
            return existing
        return self.create_session(
            session_type=SessionType.MAIN,
            title="Main",
            session_id=MAIN_SESSION_ID,
        )

    def create_session(
        self,
        session_type: str = SessionType.CHAT,
        title: str = "",
        session_id: Optional[str] = None,
        selected_skills: Optional[List[str]] = None,
        agent_app_project_id: Optional[str] = None,
        agent_app_framework_key: Optional[str] = None,
        agent_app_framework_pending: bool = False,
        agent_app_main: bool = False,
        gui_mode: bool = False,
        reasoning_effort: Optional[ReasoningChoice] = None,
        project_folder: Optional[str] = None,
        extra_folders: Iterable[str] = (),
        opened_in: Optional[str] = None,
    ) -> Session:
        """
        Create a new persistent session.

        Args:
            session_type: main | chat | agent_app.
            title: Sidebar title ("New chat" placeholder until auto-titled).
            session_id: Explicit id (main / agent-app); random hex otherwise.
            selected_skills: Skills to preload (slash-command entry, Agent App).
            agent_app_project_id: Backing project for agent_app sessions.
            agent_app_framework_key: The Agent App the session works in.
            agent_app_main: Whether the session is that app's main one.
            gui_mode: Whether the session starts in GUI mode.
            reasoning_effort: The session's reasoning choice (the draft
                chat's picker value when a draft becomes a session); None
                stores no choice, so each request runs at the default level
                of the model serving it.
            project_folder: The user's project the session works in, an
                existing folder (app/session/project_folder.py checks it).
            extra_folders: More folders of that project.
            opened_in: Name of the app the chat is started from, when that is
                not CraftBot.

        Returns:
            The created Session.
        """
        if session_type not in SessionType.ALL:
            raise ValueError(f"Unknown session type: {session_type}")
        sid = session_id or uuid.uuid4().hex[:12]
        if sid in self.sessions:
            return self.sessions[sid]

        workspace_dir = self._prepare_workspace_dir(sid)

        session = Session(
            id=sid,
            type=session_type,
            title=title or ("Main" if session_type == SessionType.MAIN else "New chat"),
            selected_skills=list(selected_skills or []),
            workspace_dir=str(workspace_dir),
            project_folder=project_folder,
            extra_folders=list(extra_folders),
            opened_in=opened_in,
            agent_app_project_id=agent_app_project_id,
            agent_app_framework_key=agent_app_framework_key,
            agent_app_framework_pending=agent_app_framework_pending,
            agent_app_main=agent_app_main,
            gui_mode=gui_mode,
            reasoning_effort=(
                reasoning_effort.value if reasoning_effort is not None else None
            ),
        )
        session.show_app(agent_app_framework_key)
        self._compile_actions(session)
        self.sessions[sid] = session

        # Per-session isolated state (counters, current todo, ...)
        StateSession.start(sid, current_session=session, gui_mode=gui_mode)

        # Set up the session's event stream via hook
        if self._on_stream_create:
            self._on_stream_create(sid, workspace_dir)
        # Preloaded skills bring their instructions into the new stream.
        for skill_name in session.selected_skills:
            self._log_skill_instructions(sid, skill_name)
        self.log_project_instructions(sid)

        self._persist(session)

        # Create LLM session caches so every session benefits from
        # incremental context deltas from its very first run.
        if self.llm_interface and self.context_engine:
            self._create_session_caches(sid)

        logger.debug(f"[SessionManager] Session {sid} ({session_type}) created")
        return session

    # ─────────────────────── Deletion / clearing ─────────────────────────────

    def delete_session(self, session_id: str) -> bool:
        """Delete a session permanently. The main session cannot be deleted."""
        session = self.sessions.get(session_id)
        if not session:
            return False
        if session.type == SessionType.MAIN:
            logger.warning("[SessionManager] Refusing to delete the main session")
            return False

        self.sessions.pop(session_id, None)
        StateSession.end(session_id)

        if self._on_stream_remove:
            self._on_stream_remove(session_id)

        if self._on_session_delete:
            try:
                self._on_session_delete(session_id)
            except Exception as e:
                logger.warning(
                    f"[SessionManager] Delete persistence failed for {session_id}: {e}"
                )

        # Drop the session's LLM caches
        if self.llm_interface:
            try:
                self.llm_interface.remove_session_caches(session_id)
            except Exception:
                pass

        if session.workspace_dir:
            shutil.rmtree(session.workspace_dir, ignore_errors=True)

        logger.info(f"[SessionManager] Session {session_id} deleted")
        return True

    def clear_session(self, session_id: str) -> bool:
        """Start a session over as a new session.

        Everything the agent knows about the session goes back to what
        create_session gives it: event stream, LLM session state, todos,
        token counters, loaded skills and per-session runtime state; a session
        titled from its first request goes back to "New chat" so its next
        request titles it again. Its identity stays: id, type, workspace
        folder, project folder, Agent App, reasoning choice and GUI mode. The
        caller stops any run first.
        """
        session = self.sessions.get(session_id)
        if not session:
            return False

        session.todos = []
        session.reset_run_counters()
        session.total_input_tokens = 0
        session.total_output_tokens = 0
        session.total_cache_tokens = 0
        session.selected_skills = []
        session.forked_from, session.forked_at = None, 0.0
        if session.titled_by_request:
            session.title = "New chat"
        StateSession.end(session_id)
        StateSession.start(
            session_id, current_session=session, gui_mode=session.gui_mode
        )

        # Only the session's own stream: get_stream_by_id falls back to the
        # main session's, which a clear of another session must never touch.
        if self.event_stream_manager and self.event_stream_manager.has_stream(
            session_id
        ):
            self.event_stream_manager.get_stream_by_id(session_id).clear()
            self.log_project_instructions(session_id)

        # Forget the session's conversation on the LLM side and register it
        # afresh, as create_session does, so the next request starts a new
        # session prefix. Caches shared with other sessions are kept.
        if self.llm_interface and self.context_engine:
            self.llm_interface.restart_session(session_id)
            self._create_session_caches(session_id)

        self._persist(session)
        logger.info(f"[SessionManager] Session {session_id} started over")
        return True

    def rename_session(self, session_id: str, title: str) -> bool:
        """Rename a session (sidebar title)."""
        session = self.sessions.get(session_id)
        if not session or not title.strip():
            return False
        session.title = title.strip()
        self._persist(session)
        return True

    def mark_framework_creation(self, session_id: str, title: str) -> Session:
        """Keep an unregistered app's build conversation in the Agent App group."""
        session = self.sessions[session_id]
        if (
            session.type == SessionType.MAIN
            or session.agent_app_project_id
            or session.agent_app_framework_key
        ):
            raise ValueError("This session cannot become an app creation conversation.")
        session.type = SessionType.AGENT_APP
        session.agent_app_framework_pending = True
        session.title = title
        self._compile_actions(session)
        self._persist(session)
        return session

    def bind_framework_app(
        self, session_id: str, key: str, *, previous_key: str | None = None
    ) -> Session:
        """Give the conversation that built an app its app, keeping history.

        It becomes the app's main session. Main and legacy app sessions cannot
        be adopted. The host must first verify that this conversation belongs
        to this app.
        """
        session = self.sessions[session_id]
        replacing = False
        if previous_key and session.agent_app_framework_key == previous_key:
            old, new = json.loads(previous_key), json.loads(key)
            # The host may continue an unfinished creation after re-scaffolding
            # its allocated directory. Never move a chat across profiles/paths.
            replacing = (
                session.type == SessionType.AGENT_APP
                and len(old) == len(new) == 3
                and Path(old[0]).resolve() == Path(new[0]).resolve()
                and Path(old[1]).resolve() == Path(new[1]).resolve()
            )
        if (
            session.id == MAIN_SESSION_ID
            or session.type == SessionType.MAIN
            or session.agent_app_project_id
            or (session.agent_app_framework_key not in (None, key) and not replacing)
        ):
            raise ValueError("This session cannot become the app's conversation.")
        session.type = SessionType.AGENT_APP
        session.agent_app_framework_key = key
        session.agent_app_framework_pending = False
        session.agent_app_main = self.app_main_session(key) in (None, session)
        # Re-scaffolding can give the app a new id: the old key names nothing.
        session.linked_app_keys = []
        session.show_app(key)
        self._compile_actions(session)
        self._persist(session)
        return session

    def app_main_session(self, key: str) -> Optional[Session]:
        """An Agent App's main session, or None when it has none."""
        return next(
            (
                session
                for session in self.sessions.values()
                if session.agent_app_main and session.agent_app_framework_key == key
            ),
            None,
        )

    def show_app(self, session_id: str, key: Optional[str]) -> bool:
        """Open an Agent App beside a chat, or none (key None). A session of an
        app belongs to that app and shows no other."""
        session = self.sessions.get(session_id)
        if not session or session.agent_app_framework_key:
            return False
        session.show_app(key)
        self._persist(session)
        return True

    def unlink_app(self, key: str) -> None:
        """Take an Agent App off every session (its account changed). Sessions
        that worked in it are archived."""
        for session in self.sessions.values():
            if key not in (session.agent_app_framework_key, *session.linked_app_keys):
                continue
            session.linked_app_keys = [k for k in session.linked_app_keys if k != key]
            if session.shown_app_key == key:
                session.shown_app_key = None
            if session.agent_app_framework_key == key:
                session.agent_app_framework_key = None
                session.archived = True
            self._persist(session)

    def set_reasoning_effort(self, session_id: str, choice: ReasoningChoice) -> bool:
        """Set a session's reasoning choice (the chat input's picker).

        Takes effect from the session's next LLM request.
        """
        session = self.sessions.get(session_id)
        if not session:
            return False
        session.reasoning_effort = choice.value
        self._persist(session)
        return True

    # ─────────────────────── Restore ─────────────────────────────────────────

    def restore_session(self, session: Session) -> Session:
        """Register a session loaded from persistence at boot.

        Compiles the action list (the installed action registry may have
        changed between runs) and re-registers per-session state, including
        its LLM session caches, but does NOT touch the persisted event
        stream — the caller restores that.
        """
        if session.agent_app_main:
            # Every session an app had before it had a main one is saved as
            # its main one. The first stays that; saved so, the others never
            # take its place once it is deleted.
            other = self.app_main_session(session.agent_app_framework_key)
            if other:
                later = max(session, other, key=lambda s: s.created_at)
                later.agent_app_main = False
                self._persist(later)
        self._compile_actions(session)
        if not session.workspace_dir:
            session.workspace_dir = str(self._prepare_workspace_dir(session.id))
        else:
            Path(session.workspace_dir).mkdir(parents=True, exist_ok=True)

        self.sessions[session.id] = session
        StateSession.start(
            session.id, current_session=session, gui_mode=session.gui_mode
        )

        # LLM session caches live in memory, so a restored session has none.
        # Without them every turn takes the stateless path and resends the
        # whole prompt, of which only the system prompt hits the KV cache.
        if self.llm_interface and self.context_engine:
            self._create_session_caches(session.id)
        return session

    # ─────────────────────── Todo Management ─────────────────────────────────

    def update_todos(
        self, session_id: str, todos: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Update the todo list for a session.

        Args:
            session_id: The session whose todos to update.
            todos: List of todo dictionaries with content, status, and
                   optional active_form.

        Returns:
            The updated todo list as dictionaries.
        """
        session = self.sessions.get(session_id)
        if not session:
            logger.warning(f"[SessionManager] No session {session_id} to update todos")
            return []

        # Strip status suffixes that LLMs sometimes append to content
        def _clean_content(s: str) -> str:
            return re.sub(
                r"\s*-\s*(completed|in_progress|in progress|pending|done)\s*$",
                "",
                s,
                flags=re.IGNORECASE,
            ).strip()

        existing_by_content: Dict[str, TodoItem] = {
            _clean_content(t.content): t for t in session.todos
        }

        new_todos: List[TodoItem] = []
        for t_dict in todos:
            raw_content = t_dict.get("content", "")
            content = _clean_content(raw_content)
            new_status = t_dict.get("status", "pending")

            existing = existing_by_content.get(content)
            if existing:
                existing.status = new_status
                existing.content = content
                existing.active_form = t_dict.get("active_form", existing.active_form)
                new_todos.append(existing)
            else:
                t_dict_clean = {**t_dict, "content": content}
                new_todos.append(TodoItem.from_dict(t_dict_clean))

        session.todos = new_todos
        self._persist(session)

        # Track the current in-progress todo's ID for parent_action_id
        in_progress_todo = next(
            (t for t in session.todos if t.status == "in_progress"),
            None,
        )
        state = StateSession.get_or_none(session_id)
        if state:
            state.set_agent_property(
                "current_todo_action_id",
                in_progress_todo.id if in_progress_todo else None,
            )

        logger.debug(
            f"[SessionManager] Updated {len(session.todos)} todos for {session_id}"
        )
        return [t.to_dict() for t in session.todos]

    def get_todos(self, session_id: str) -> List[Dict[str, Any]]:
        """Get a session's current todo list as dictionaries."""
        session = self.sessions.get(session_id)
        if not session:
            return []
        return [t.to_dict() for t in session.todos]

    # ─────────────────────── Capability Management ───────────────────────────

    @staticmethod
    def _compile_actions(session: Session) -> None:
        """Compile the actions a session prints in <actions>.

        A function of the session's type (and GUI mode) only, so it is
        recomputed rather than stored: a set loaded during a run delivers its
        schemas through the event stream and never lands here.
        """
        from app.action.action_set import action_set_manager

        session.compiled_actions = action_set_manager.compile_action_list(
            session.base_action_sets, mode="GUI" if session.gui_mode else "CLI"
        )

    def add_skill(self, session_id: str, skill_name: str) -> bool:
        """Load a skill into a session (additive).

        Its instructions enter the session's event stream as one event, which
        a fold keeps verbatim while the skill is loaded. Nothing above the
        stream changes, so the session's cached prompt prefix stays valid.
        """
        session = self.sessions.get(session_id)
        if not session:
            return False
        if skill_name not in session.selected_skills:
            session.selected_skills.append(skill_name)
            self._persist(session)
        self._log_skill_instructions(session_id, skill_name)
        return True

    def remove_skill(self, session_id: str, skill_name: str) -> bool:
        """Unload a skill from a session: an unload marker follows its
        instructions in the stream, and the next fold drops them."""
        session = self.sessions.get(session_id)
        if not session:
            return False
        if skill_name in session.selected_skills:
            session.selected_skills.remove(skill_name)
            self._persist(session)
        self._log_skill_unloaded(session_id, skill_name)
        return True

    def restore_instructions(self) -> None:
        """Give every loaded skill its instructions in its session's stream.

        Run at boot once skills are initialized (sessions restore before
        that): a skill the stream does not hold as loaded, e.g. a session
        saved before skills were delivered as events, gets them now.
        """
        for session in list(self.sessions.values()):
            for skill_name in session.selected_skills:
                self._log_skill_instructions(session.id, skill_name)

    async def restore_project_instructions(self) -> None:
        """Give every chat the instructions of its project that changed while
        CraftBot was closed. Reads the folders off the event loop."""
        folders = {s.id: s.project_folder for s in self.sessions.values()}
        for folder in dict.fromkeys(filter(None, folders.values())):
            instructions = await asyncio.to_thread(read_project_instructions, folder)
            for session_id, its_folder in folders.items():
                if its_folder == folder:
                    self._log_project_instructions(session_id, instructions)

    def log_project_instructions(self, session_id: str) -> None:
        """Log the project folder's instructions file (AGENTS.md) into the
        session's stream, unless the stream already holds the same text. Run
        when the chat gets its folder and when it is opened again."""
        session = self.sessions.get(session_id)
        if session is not None and session.project_folder:
            self._log_project_instructions(
                session_id, read_project_instructions(session.project_folder)
            )

    def _log_project_instructions(
        self, session_id: str, instructions: Optional[str]
    ) -> None:
        stream = self._session_stream(session_id)
        if stream is None or not instructions:
            return
        if instructions == stream.project_instructions():
            return
        self.event_stream_manager.log(
            "project_instructions",
            instructions,
            event_type=EventType.PROJECT_INSTRUCTIONS,
            task_id=session_id,
            to_memory=False,
        )

    def _session_stream(self, session_id: str):
        manager = self.event_stream_manager
        if manager is None or not manager.has_stream(session_id):
            return None
        return manager.get_stream_by_id(session_id)

    def _log_skill_instructions(self, session_id: str, skill_name: str) -> None:
        """Log ``skill_name``'s instructions into the session's stream unless
        the stream already holds the skill as loaded."""
        stream = self._session_stream(session_id)
        if stream is None or skill_name in stream.loaded_skills():
            return
        from agent_core.core.impl.skill.manager import skill_manager

        instructions = skill_manager.get_skill_instructions([skill_name])
        if not instructions:
            return
        self.event_stream_manager.log(
            "skill_instructions",
            f"Skill '{skill_name}' loaded. Follow these skill instructions for "
            f"the current work until it is unloaded:\n\n{instructions}",
            event_type=EventType.SKILL_INSTRUCTIONS,
            skill_name=skill_name,
            task_id=session_id,
            to_memory=False,
        )

    def _log_skill_unloaded(self, session_id: str, skill_name: str) -> None:
        """Log the unload marker of a skill the session's stream holds as
        loaded."""
        stream = self._session_stream(session_id)
        if stream is None or skill_name not in stream.loaded_skills():
            return
        self.event_stream_manager.log(
            "skill_unloaded",
            f"Skill '{skill_name}' was unloaded: stop following its instructions.",
            event_type=EventType.SKILL_UNLOADED,
            skill_name=skill_name,
            task_id=session_id,
            to_memory=False,
        )

    def get_compiled_actions(self, session_id: str) -> List[str]:
        """Get a session's compiled action list."""
        session = self.sessions.get(session_id)
        return session.compiled_actions.copy() if session else []

    # ─────────────────────── Run bookkeeping ─────────────────────────────────

    def start_run(self, session_id: str) -> None:
        """Reset the run's usage counters when a fresh run wakes the session."""
        session = self.sessions.get(session_id)
        if not session:
            return
        session.reset_run_counters()
        session.touch()
        self._persist(session)

    def touch_session(self, session_id: str) -> None:
        """Mark activity on a session and persist it."""
        session = self.sessions.get(session_id)
        if not session:
            return
        session.touch()
        self._persist(session)

    def persist(self, session_id: str) -> None:
        """Persist a session's current state."""
        session = self.sessions.get(session_id)
        if session:
            self._persist(session)

    # ─────────────────────── LLM session caches ──────────────────────────────

    def rebuild_session_caches(self, session_id: str) -> None:
        """Re-register LLM session caches (after provider switch)."""
        if not self.llm_interface or not self.context_engine:
            return
        if session_id not in self.sessions:
            return
        self._create_session_caches(session_id)

    def _create_session_caches(self, session_id: str) -> None:
        """Create LLM session caches for a session."""
        try:
            system_prompt = self.context_engine.make_decision_system_prompt(session_id)
            for call_type in [
                LLMCallType.REASONING,
                LLMCallType.ACTION_SELECTION,
                LLMCallType.GUI_REASONING,
                LLMCallType.GUI_ACTION_SELECTION,
            ]:
                cache_id = self.llm_interface.create_session_cache(
                    session_id, call_type, system_prompt
                )
                if cache_id:
                    logger.debug(
                        f"[SessionManager] Created session cache {cache_id} "
                        f"for {session_id}:{call_type}"
                    )
        except Exception as e:
            logger.warning(
                f"[SessionManager] Failed to create session caches for "
                f"{session_id}: {e}"
            )

    # ─────────────────────── Internal Helpers ────────────────────────────────

    def _persist(self, session: Session) -> None:
        """Persist session state via hook."""
        if self._on_session_persist:
            try:
                self._on_session_persist(session)
            except Exception as e:
                logger.warning(
                    f"[SessionManager] Failed to persist session {session.id}: {e}"
                )

    def _prepare_workspace_dir(self, session_id: str) -> Path:
        """Create the persistent workspace directory for a session."""
        ws_root = self.workspace_root / "sessions"
        ws_root.mkdir(parents=True, exist_ok=True)
        session_dir = ws_root / self._sanitize_id(session_id)
        session_dir.mkdir(parents=True, exist_ok=True)
        return session_dir

    @staticmethod
    def _sanitize_id(s: str) -> str:
        """Sanitize a string for use as a directory name."""
        s = s.strip()
        s = re.sub(r"[^A-Za-z0-9._-]+", "_", s)
        s = re.sub(r"_+", "_", s)
        return s.strip("._-") or "session"
