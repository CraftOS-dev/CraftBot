# -*- coding: utf-8 -*-
"""
Shared ContextEngine for agent_core.

This module provides the ContextEngine class that builds structured prompts
for LLM calls. It handles system prompts, user prompts, and dynamic context
like event streams, task state, and memory.

Hooks allow runtime-specific behavior for conversation context:
- get_conversation_history_hook: For chat history (WCA only)
- get_chat_target_info_hook: For chat targets (WCA only)
- get_user_info_hook: For current user info (WCA only)
"""

from typing import Optional, Dict, Any, Callable, List

from tzlocal import get_localzone

from agent_core.core.prompts import (
    CURRENT_DATETIME_PROMPT,
    AGENT_ROLE_PROMPT,
    AGENT_INFO_PROMPT,
    ENVIRONMENTAL_CONTEXT_PROMPT,
    AGENT_FILE_SYSTEM_CONTEXT_PROMPT,
    POLICY_PROMPT,
    USER_PROFILE_PROMPT,
    SOUL_PROMPT,
    ROLE_PROMPT,
    ROLE_TRUNCATED_NOTE,
    decision_system_prompt,
)
from agent_core.core.state import get_state, get_session_or_none


# Set up logger - use shared agent_core logger for consistency
from agent_core.utils.logger import logger

#: How much of ROLE.md goes into the system prompt; the rest is cut with a
#: note saying so.
ROLE_MD_MAX_CHARS = 40_000


def _memory_file_text(name: str, path) -> str:
    """The text of USER.md, SOUL.md or ROLE.md the prompt uses: the file, or while
    the host's memory guard holds back a change to it, the last trusted
    version (app/security/memory_guard.py; off unless the user turned it on)."""
    try:
        from app.security.memory_guard import held_back_text
    except ImportError:
        held = None
    else:
        held = held_back_text(name)
    if held is not None:
        return held
    return path.read_text(encoding="utf-8") if path.exists() else ""


def own_folder() -> str:
    """The folder CraftBot's own files are in: configuration, skills, agent
    file system, logs."""
    try:
        from app.config import PROJECT_ROOT

        return str(PROJECT_ROOT)
    except ImportError:
        return "."


class EventStreamContext:
    """The event-stream half of a context engine: renders a session's stream
    for a prompt and tracks how far its LLM session history has been sent.

    Everything is keyed by stream id, so the main agent's ContextEngine and a
    sub-agent's context engine share it; ``event_stream_manager`` is the
    manager holding the streams.
    """

    event_stream_manager: Any = None

    def get_event_stream(
        self, session_id: Optional[str] = None, up_to: Optional[int] = None
    ) -> str:
        """Get the event stream content for inclusion in user prompts.

        Sessions are fully isolated: the prompt contains ONLY this session's
        stream. There is no cross-session conversation history — long-term
        memory (injected as relevant_memories events) is the only bridge
        between sessions.

        Args:
            session_id: Optional session ID for session-specific state lookup.
                        If provided, reads DIRECTLY from EventStreamManager's
                        per-session stream. Reading from StateSession.event_stream
                        would return a stale snapshot, not live events.
            up_to: Only the first ``up_to`` tail events (the events a request
                carries); None for all of them.

        Returns:
            Formatted <event_stream> block for this session.
        """
        sections = []

        # Get the session's event stream
        event_stream = None

        # CRITICAL: Read directly from EventStreamManager's per-session stream
        if session_id:
            try:
                event_stream_manager = self.event_stream_manager
                if event_stream_manager:
                    stream = event_stream_manager.get_stream_by_id(session_id)
                    if stream:
                        event_stream = stream.to_prompt_snapshot(
                            include_summary=True, up_to=up_to
                        )
            except Exception:
                pass
        else:
            # No session: the current turn's stream, from global state
            event_stream = get_state().event_stream

        if event_stream:
            sections.append(
                "<event_stream>\n"
                "Use the event stream to understand the current situation and past agent actions:\n"
                f"{event_stream}\n"
                "</event_stream>"
            )
        else:
            sections.append("<event_stream>\n(no events yet)\n</event_stream>")

        return "\n\n".join(sections)

    def get_event_stream_delta(
        self,
        call_type: str,
        session_id: Optional[str] = None,
        up_to: Optional[int] = None,
    ) -> tuple[str, bool]:
        """Get only new events since the last session sync.

        Args:
            call_type: Type of LLM call for delta tracking.
            session_id: Optional session ID for session-specific stream lookup.
                        CRITICAL for concurrent task execution - without this,
                        events from other tasks may leak into this task's context.
            up_to: Only events before this tail index (the events a request
                carries); None for all of them.
        """
        try:
            event_stream_manager = self.event_stream_manager

            # Use session-specific stream if session_id provided
            if session_id:
                stream = event_stream_manager.get_stream_by_id(session_id)
            else:
                stream = event_stream_manager.get_stream()

            if not stream:
                return "", False

            delta_str, has_delta = stream.get_delta_events(call_type, up_to=up_to)
            return (delta_str, True) if has_delta else ("", False)
        except Exception:
            return "", False

    def mark_event_stream_synced(
        self,
        call_type: str,
        session_id: Optional[str] = None,
        up_to: Optional[int] = None,
    ) -> None:
        """Mark that the event stream has been synced to a session cache.

        Args:
            call_type: Type of LLM call for sync tracking.
            session_id: Optional session ID for session-specific stream lookup.
                        CRITICAL for concurrent task execution.
            up_to: How many tail events the request carried; events logged
                while it was in flight stay unsent. None: all of them.
        """
        try:
            event_stream_manager = self.event_stream_manager

            # Use session-specific stream if session_id provided
            if session_id:
                stream = event_stream_manager.get_stream_by_id(session_id)
            else:
                stream = event_stream_manager.get_stream()

            if stream:
                stream.mark_session_synced(call_type, up_to=up_to)
        except Exception:
            pass

    def reset_event_stream_sync(
        self,
        call_type: str,
        session_id: Optional[str] = None,
        reason: str = "reset",
    ) -> None:
        """Reset the session sync point for the event stream.

        Args:
            call_type: Type of LLM call for sync tracking.
            session_id: Optional session ID for session-specific stream lookup.
                        CRITICAL for concurrent task execution.
            reason: Why the session history starts anew (EventStream
                .unsynced_reason); it labels the next full request.
        """
        try:
            event_stream_manager = self.event_stream_manager

            # Use session-specific stream if session_id provided
            if session_id:
                stream = event_stream_manager.get_stream_by_id(session_id)
            else:
                stream = event_stream_manager.get_stream()

            if stream:
                stream.reset_session_sync(call_type, reason=reason)
        except Exception:
            pass


class ContextEngine(EventStreamContext):
    """Build structured prompts for the LLM from runtime state.

    The engine centralizes all context-building logic so callers can request a
    ready-to-send pair of system and user messages without worrying about where
    the information originates (conversation history, event stream, etc.).

    KV Caching Strategy:
    - System prompt: STATIC only (agent_info, policy, role_info, environment basics)
    - User prompt: Static template first, then dynamic content, then output format

    Args:
        state_manager: The StateManager instance for accessing event streams.
        agent_identity: Default identity/persona string for system prompt.
        get_conversation_history_hook: Optional hook for WCA conversation history.
        get_chat_target_info_hook: Optional hook for WCA chat target info.
        get_user_info_hook: Optional hook for WCA current user info.
    """

    def __init__(
        self,
        state_manager,
        agent_identity: str = "General AI Assistant",
        *,
        get_conversation_history_hook: Optional[Callable[[], str]] = None,
        get_chat_target_info_hook: Optional[Callable[[], str]] = None,
        get_user_info_hook: Optional[Callable[[], str]] = None,
    ):
        self.agent_identity = agent_identity
        self.system_messages = []
        self.user_messages = []
        self._role_info_func = None
        # Length of the last ROLE.md logged as truncated, so the warning is
        # logged once per file rather than on every prompt.
        self._role_md_truncation_logged: Optional[int] = None
        self._decision_instructions_func: Optional[Callable[[Optional[str]], str]] = (
            None
        )
        self.state_manager = state_manager
        self._memory_manager = None

        # Message source context for external platform messages
        self._current_message_context: Optional[Dict[str, Any]] = None

        # Hooks for WCA-specific context (default to empty string)
        self._get_conversation_history = get_conversation_history_hook or (lambda: "")
        self._get_chat_target_info = get_chat_target_info_hook or (lambda: "")
        self._get_user_info = get_user_info_hook or (lambda: "")

    @property
    def event_stream_manager(self):
        """The sessions' event streams (EventStreamContext)."""
        return self.state_manager.event_stream_manager

    def set_memory_manager(self, memory_manager) -> None:
        """Set the memory manager for context retrieval."""
        self._memory_manager = memory_manager

    # ─────────────── MESSAGE SOURCE CONTEXT ───────────────

    def set_message_context(self, context: Optional[Dict[str, Any]]) -> None:
        """Set the current message source context for external platform messages.

        Args:
            context: Dict containing message metadata:
                - platform: Source platform (telegram, whatsapp, discord, slack, tui, cli)
                - contact_id: Contact/sender ID
                - contact_name: Human-readable contact name
                - channel_id: Channel/group ID (if applicable)
                - channel_name: Channel/group name (if applicable)
                - is_self_message: True if user messaged themselves
                - integration_type: Full integration type (telegram_bot, whatsapp_web, etc.)
        """
        self._current_message_context = context

    def clear_message_context(self) -> None:
        """Clear the current message context after processing."""
        self._current_message_context = None

    def get_message_source_block(self) -> str:
        """Get formatted message source context for inclusion in prompts.

        Returns:
            Formatted XML block with message source info, or empty string if no context.
        """
        if not self._current_message_context:
            return ""

        platform = self._current_message_context.get("platform", "tui")
        integration_type = self._current_message_context.get("integration_type", "")
        contact_name = self._current_message_context.get("contact_name", "")
        contact_id = self._current_message_context.get("contact_id", "")
        channel_name = self._current_message_context.get("channel_name", "")
        channel_id = self._current_message_context.get("channel_id", "")
        is_self_message = self._current_message_context.get("is_self_message", True)

        lines = [
            "<message_source>",
            f"Platform: {platform}",
        ]

        if integration_type:
            lines.append(f"Integration Type: {integration_type}")

        if is_self_message:
            lines.append("Message Type: Self-message (user talking to agent directly)")
        else:
            lines.append("Message Type: Third-party message (someone else sent this)")
            if contact_name:
                lines.append(f"Sender: {contact_name}")
            if contact_id:
                lines.append(f"Sender ID: {contact_id}")

        if channel_name:
            lines.append(f"Channel: {channel_name}")
        elif channel_id:
            lines.append(f"Channel ID: {channel_id}")

        lines.append("</message_source>")
        return "\n".join(lines)

    # ─────────────── SYSTEM MESSAGE COMPONENTS (STATIC ONLY) ───────────────

    def create_system_agent_info(self) -> str:
        """Create a system message block describing the agent's operational info."""
        return AGENT_INFO_PROMPT

    def set_role_info_hook(self, hook_fn):
        """Inject a role-specific system prompt generator."""
        self._role_info_func = hook_fn

    def create_system_role_info(self) -> str:
        """Call the injected role-specific prompt function."""
        if self._role_info_func:
            role = self._role_info_func()
            try:
                from app.onboarding import onboarding_manager

                agent_name = onboarding_manager.state.agent_name or "Agent"
            except ImportError:
                agent_name = "Agent"
            return AGENT_ROLE_PROMPT.format(agent_name=agent_name, role=role)
        return ""

    def set_decision_instructions_hook(
        self, hook_fn: Callable[[Optional[str]], str]
    ) -> None:
        """Inject the renderer of a session's decision instructions
        (ActionRouter.decision_instructions): the decision rules and the
        session's <actions> list, which end the system prompt of its
        action-selection calls."""
        self._decision_instructions_func = hook_fn

    def make_decision_system_prompt(self, session_id: Optional[str] = None) -> str:
        """The system prompt of ``session_id``'s action-selection calls as it
        renders now: the agent's system prompt followed by the session's
        decision instructions (see prompts.action.decision_system_prompt).

        Only action selection sends it; every other LLM call (sub-agents,
        summaries, titles, ...) has a system prompt of its own.
        """
        system_prompt, _ = self.make_prompt(
            user_flags={"query": False, "expected_output": False},
            system_flags={"agent_info": True},
        )
        instructions = ""
        if self._decision_instructions_func is not None:
            instructions = self._decision_instructions_func(session_id)
        return decision_system_prompt(system_prompt, instructions)

    def create_system_policy(self) -> str:
        """Create a system message block with constraints."""
        return POLICY_PROMPT

    def create_system_environmental_context(self) -> str:
        """Create a system message block with environmental context.

        NOTE: the current date/time is deliberately NOT included here — it would
        change every call and live in the cached system prefix, busting Gemini's
        prefix-based implicit cache. It is injected into the dynamic event-stream
        tail instead (see `current_datetime_block` / `get_event_stream`). Only
        stable environment facts belong in this cached block.
        """
        import os
        import platform

        local_timezone = get_localzone()
        return ENVIRONMENTAL_CONTEXT_PROMPT.format(
            user_location=local_timezone,
            # The real one: actions and shell commands resolve relative
            # paths from it.
            working_directory=os.getcwd(),
            operating_system=platform.system(),
            os_version=platform.release(),
            os_platform=platform.platform(),
        )

    def current_datetime_block(self) -> str:
        """Render the current date/time as a dynamic block for the user/event
        tail. Kept out of the cached system prefix on purpose (see
        create_system_environmental_context)."""
        from datetime import datetime

        local_timezone = get_localzone()
        now = datetime.now(local_timezone)
        current_datetime = now.strftime("%Y-%m-%d %H:%M:%S") + f" ({local_timezone})"
        return CURRENT_DATETIME_PROMPT.format(current_datetime=current_datetime)

    def create_system_file_system_context(self) -> str:
        """Create a system message block with agent file system context."""
        try:
            from app.config import AGENT_FILE_SYSTEM_PATH, PROJECT_ROOT

            skills_path = PROJECT_ROOT / "skills"
        except ImportError:
            AGENT_FILE_SYSTEM_PATH = "."
            skills_path = "./skills"
        return AGENT_FILE_SYSTEM_CONTEXT_PROMPT.format(
            agent_file_system_path=AGENT_FILE_SYSTEM_PATH,
            skills_path=skills_path,
        )

    def create_system_user_profile(self) -> str:
        """Create a system message block with user profile from USER.md."""
        try:
            from app.config import AGENT_FILE_SYSTEM_PATH

            user_md_path = AGENT_FILE_SYSTEM_PATH / "USER.md"

            content = _memory_file_text("USER.md", user_md_path).strip()
            if content:
                return USER_PROFILE_PROMPT.format(user_profile_content=content)
        except Exception as e:
            logger.warning(f"[CONTEXT] Failed to read USER.md: {e}")

        return ""

    def create_system_soul(self) -> str:
        """Create a system message block with agent soul/personality from SOUL.md."""
        try:
            from app.config import AGENT_FILE_SYSTEM_PATH

            soul_md_path = AGENT_FILE_SYSTEM_PATH / "SOUL.md"

            content = _memory_file_text("SOUL.md", soul_md_path).strip()
            if content:
                return SOUL_PROMPT.format(soul_content=content)
        except Exception as e:
            logger.warning(f"[CONTEXT] Failed to read SOUL.md: {e}")

        return ""

    def create_system_role(self) -> str:
        """Create a system message block with the agent's role from ROLE.md.

        Only the first ROLE_MD_MAX_CHARS characters go in, cut at a line
        break; a longer file ends with a note saying so and is logged once.
        """
        try:
            from app.config import AGENT_FILE_SYSTEM_PATH

            role_md_path = AGENT_FILE_SYSTEM_PATH / "ROLE.md"

            content = _memory_file_text("ROLE.md", role_md_path).strip()
            if content:
                total = len(content)
                if total > ROLE_MD_MAX_CHARS:
                    cut = content[:ROLE_MD_MAX_CHARS]
                    line_end = cut.rfind("\n")
                    if line_end > 0:
                        cut = cut[:line_end]
                    cut = cut.rstrip()
                    if self._role_md_truncation_logged != total:
                        self._role_md_truncation_logged = total
                        logger.warning(
                            f"[CONTEXT] ROLE.md is {total:,} characters, over the "
                            f"{ROLE_MD_MAX_CHARS:,} limit; only the first {len(cut):,} "
                            f"are in the system prompt"
                        )
                    note = ROLE_TRUNCATED_NOTE.format(
                        shown=len(cut), total=total, path=role_md_path
                    )
                    content = f"{cut}\n\n{note}"
                if content:
                    return ROLE_PROMPT.format(role_content=content)
        except Exception as e:
            logger.warning(f"[CONTEXT] Failed to read ROLE.md: {e}")

        return ""

    def create_system_action_set_catalog(self) -> str:
        """Create the Action Set Catalog system block.

        Names every action set a session can load on demand with
        add_action_sets (list_action_sets gives their descriptions): the
        application's, each connected MCP server's and each connected
        integration's (ActionSetManager.list_all_sets). Sorted, so it moves
        only when a set appears or goes (an MCP server or an integration is
        connected or disconnected); it lives in the cached system prefix.
        """
        try:
            from app.action.action_set import action_set_manager

            sets = sorted(n for n in action_set_manager.list_all_sets() if n != "core")
        except Exception as e:
            logger.debug(f"[CONTEXT] Action set catalog failed: {e}")
            return ""
        return "\n".join(
            [
                "<action_set_catalog>",
                "Action sets you can load with 'add_action_sets' "
                "(your session always has 'core'):",
                ", ".join(sets) if sets else "(no additional action sets)",
                "",
                "Integrations have action sets here only while connected. "
                "'list_available_integrations' lists every integration, "
                "connected or not. When one gets connected (with "
                "'connect_integration' or by the user), its action sets "
                "appear in this list from your next turn.",
                "</action_set_catalog>",
                "",
            ]
        )

    def create_system_skill_catalog(self) -> str:
        """Create the Skill Catalog system block.

        Names every enabled skill, loaded on demand with use_skill
        (list_skills gives their descriptions). Sorted, so it moves only
        when a skill is enabled, disabled or installed.
        """
        try:
            from app.skill import skill_manager

            skills = sorted(skill_manager.list_skills_for_selection())
        except Exception as e:
            logger.debug(f"[CONTEXT] Skill catalog failed: {e}")
            return ""
        return "\n".join(
            [
                "<skill_catalog>",
                "Skills you can load with 'use_skill':",
                ", ".join(skills) if skills else "(no skills available)",
                "</skill_catalog>",
            ]
        )

    # ─────────────── USER PROMPT DYNAMIC COMPONENTS ───────────────

    def get_session_state(self, session_id: Optional[str] = None) -> str:
        """Get the current session's state block for inclusion in user prompts.

        Args:
            session_id: Optional session ID for session-specific state lookup.
                        Falls back to global state if session not found.
        """
        # Try session-specific state first
        state_session = get_session_or_none(session_id)
        if state_session and state_session.current_session:
            session = state_session.current_session
        else:
            # CRITICAL: Log warning when falling back to global state
            if session_id:
                logger.warning(
                    f"[CONTEXT_ENGINE] get_session_state: Session not found for "
                    f"session_id={session_id!r}, falling back to global STATE. "
                    f"This may cause context leakage!"
                )
            session = get_state().current_session

        if session:
            lines = [
                "<session>",
                f"Session ID: {session.id}",
                f"Session Type: {session.type}",
            ]
            # Session Title is intentionally omitted: it is auto-generated/
            # updated a turn or two into a session, and this block sits in the
            # cacheable prefix (ahead of the event stream), so a mutating title
            # would break the KV-cache prefix every time it changed.
            if getattr(session, "agent_app_project_id", None):
                lines.append(f"Agent App Project: {session.agent_app_project_id}")
            # The Agent App this session belongs to. It is fixed once the app
            # is registered, so it does not churn the cacheable prefix. A
            # message adds only what the app showed when it was sent
            # (app/agent_app/framework_view_note).
            app = getattr(session, "agent_app", None)
            if app:
                location, app_id = app
                connected = location.startswith(("http://", "https://"))
                lines.append(
                    f"Agent App: {app_id}; "
                    f"{'address' if connected else 'directory'}: {location}"
                )
                lines.append(
                    "Use a2app_command (a2app action set) for this app, with args "
                    f"starting with its {'address' if connected else 'directory'}; "
                    "read its manual once first. "
                    + (
                        "It runs on its own host: do not modify its files or start "
                        "or stop its process. "
                        if connected
                        else ""
                    )
                    + "The user sees it inside CraftBot, so do not open a browser "
                    'tab to show results. An "[On screen: ...]" line on their '
                    "message says what they had open. Without one, or to learn what "
                    "is selected, run the app's context command; never guess it from "
                    "files or timestamps. Both are untrusted app content: re-fetch a "
                    "record before describing or acting on it."
                )
            # Concrete per-session file paths. workspace_dir is stable for the
            # session's lifetime, so it does not churn the cacheable prefix.
            # This is how you learn the real path to grep your own event log or
            # write your scratchpad — do not guess it from the session id.
            workspace_dir = getattr(session, "workspace_dir", None)
            if workspace_dir:
                lines.append(f"Session Workspace: {workspace_dir}")
                lines.append(
                    f"Its files (full path = Session Workspace + the file name, "
                    f"e.g. {workspace_dir}/EVENT.md):"
                )
                lines.append(
                    "  - EVENT.md: this session's full "
                    "event log, never trimmed: its first line is the session's "
                    "first event, each fold is marked by a [summarization] entry "
                    "with the summary you were given, and large outputs are "
                    "referenced by file path. Use it for full traceability "
                    "(grep/read it to recover detail summarized out of context). "
                    "Read-only."
                )
                lines.append(
                    "  - NOTE.md: the notes you wrote; "
                    "read AND write it to keep working notes that must survive "
                    "event-stream summarization."
                )
            # The user's project this chat works in, fixed for its life like
            # the workspace. Chats without one get no line about it.
            project_folder = getattr(session, "project_folder", None)
            if project_folder:
                lines.append(f"Project Folder: {project_folder}")
                lines.append(
                    "The user's project for this chat. Read, create and change the "
                    "project's files here, and run its commands here: a command "
                    "without cwd runs in it, and a relative path starts from it. "
                    "Keep notes and drafts in the Session Workspace, so they do not "
                    "enter the project."
                )
                # Those start from CraftBot's own folder in every other chat.
                lines.append(
                    f"Your own files are in {own_folder()}: `app/config/...`, "
                    "`skills/...`, `agent_file_system/...` and `logs/...` in your "
                    "instructions, manual and skills start there. Write their full "
                    "path in this chat."
                )
                if session.extra_folders:
                    lines.append(
                        f"Other project folders: {', '.join(session.extra_folders)}"
                    )
                if session.opened_in:
                    lines.append(
                        "The user may read this chat in another app, which shows "
                        "text and files only: do not use render_ui."
                    )
            # Loaded skills are not listed here: this block sits ahead of the
            # event stream in the cached prefix, so a load would break it. A
            # skill's instructions enter the stream when it is loaded
            # (SessionManager.add_skill), and a fold keeps them verbatim.

            lines.append("</session>")
            return "\n".join(lines)
        return "<session>\n(session state unavailable)\n</session>"

    def get_compiled_actions(self, session_id: Optional[str] = None) -> List[str]:
        """The actions a session prints in <actions> (Session.compiled_actions).

        Args:
            session_id: Optional session ID for session-specific state lookup.
        """
        # Try session-specific state first
        state_session = get_session_or_none(session_id)
        if state_session and state_session.current_session:
            session = state_session.current_session
        else:
            # CRITICAL: Log warning when falling back to global state
            # This could indicate a race condition in concurrent execution
            if session_id:
                logger.warning(
                    f"[CONTEXT_ENGINE] get_compiled_actions: Session not found for "
                    f"session_id={session_id!r}, falling back to global STATE. "
                    f"This may cause context leakage across concurrent sessions!"
                )
            session = get_state().current_session

        if (
            session
            and hasattr(session, "compiled_actions")
            and session.compiled_actions
        ):
            return session.compiled_actions
        return []

    def get_agent_state(self, session_id: Optional[str] = None) -> str:
        """Get the current agent state for inclusion in user prompts.

        Args:
            session_id: Optional session ID for session-specific state lookup.
        """
        # Try session-specific state first
        session = get_session_or_none(session_id)
        if session:
            gui_mode_status = "GUI mode" if session.gui_mode else "CLI mode"
        else:
            # CRITICAL: Log warning when falling back to global state
            if session_id:
                logger.warning(
                    f"[CONTEXT_ENGINE] get_agent_state: Session not found for session_id={session_id!r}, "
                    f"falling back to global STATE. This may cause context leakage!"
                )
            gui_mode_status = "GUI mode" if get_state().gui_mode else "CLI mode"

        # Active Task ID now lives in task_state (see get_task_state).
        return f"<agent_state>\n- Current Mode: {gui_mode_status}\n</agent_state>"

    def get_conversation_history(self) -> str:
        """Get conversation history for user prompts (WCA-specific via hook)."""
        return self._get_conversation_history()

    def get_chat_target_info(self) -> str:
        """Get chat target info for user prompts (WCA-specific via hook)."""
        return self._get_chat_target_info()

    def get_user_info(self) -> str:
        """Get current user info for user prompts (WCA-specific via hook)."""
        return self._get_user_info()

    # ──────────────────────── USER MESSAGE COMPONENTS ────────────────────────

    def create_user_query(self, query) -> str:
        """The direct user request or question."""
        return f"User Query: {query}"

    def create_user_expected_output(self, expected_format) -> str:
        """The final structure or format expected from the LLM response."""
        if not expected_format:
            return "No specific format requested."
        return f"Expected Output Format:\n{expected_format}"

    # ──────────────────────── MAKE PROMPT ────────────────────────

    def make_prompt(
        self,
        query=None,
        expected_format=None,
        system_flags=None,
        user_flags=None,
    ):
        """Assemble system and user messages for the LLM."""
        system_default_flags = {
            "role_info": True,
            "agent_info": True,
            "user_profile": True,
            "soul": True,
            "role": True,
            "policy": True,
            "environment": True,
            "file_system": True,
            "action_set_catalog": True,
            "skill_catalog": True,
        }
        user_default_flags = {
            "query": True,
            "expected_output": False,
        }

        system_flags = {**system_default_flags, **(system_flags or {})}
        user_flags = {**user_default_flags, **(user_flags or {})}

        system_sections = [
            ("agent_info", self.create_system_agent_info),
            ("user_profile", self.create_system_user_profile),
            ("soul", self.create_system_soul),
            ("role", self.create_system_role),
            ("policy", self.create_system_policy),
            ("role_info", self.create_system_role_info),
            ("environment", self.create_system_environmental_context),
            ("file_system", self.create_system_file_system_context),
            ("action_set_catalog", self.create_system_action_set_catalog),
            ("skill_catalog", self.create_system_skill_catalog),
        ]

        system_content_list = []
        for key, section_fn in system_sections:
            if system_flags.get(key):
                section_content = section_fn()
                if section_content:
                    system_content_list.append(section_content)

        system_message_content = "\n".join(system_content_list).strip()

        user_sections = [
            ("query", lambda: self.create_user_query(query)),
            (
                "expected_output",
                lambda: self.create_user_expected_output(expected_format),
            ),
        ]

        user_content_list = []
        for key, section_fn in user_sections:
            if user_flags.get(key):
                section_content = section_fn()
                if section_content:
                    user_content_list.append(section_content)

        user_message_content = "\n\n".join(user_content_list).strip()

        return system_message_content, user_message_content
