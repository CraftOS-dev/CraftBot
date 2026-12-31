# -*- coding: utf-8 -*-
"""
core.impl.event_stream.manager

Event stream manager that owns one event stream per session (the main
session included — it is just a session with the well-known id ``main``).

Also handles file-based event logging. Each session logs to files inside its
own workspace directory (agent_file_system/workspace/sessions/<id>/):
- EVENT.md: complete event history for that session
- EVENT_UNPROCESSED.md: that session's events pending memory processing

The memory pipeline later aggregates every session's EVENT_UNPROCESSED.md in
timestamp order (see app/memory/unprocessed_queue.py).
"""

from __future__ import annotations
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
import textwrap
import threading

from agent_core.core.impl.event_stream.event_stream import EventStream
from agent_core.core.event_stream.event import EventType
from agent_core.core.protocols.llm import LLMInterfaceProtocol
from agent_core.core.session import MAIN_SESSION_ID
from agent_core.utils.logger import logger
from agent_core.utils.file_utils import rotate_md_file_if_needed
from agent_core.core.state.base import get_state_or_none


# Import memory mode check (deferred to avoid circular imports)
def _is_memory_enabled() -> bool:
    """Check if memory mode is enabled. Returns True if unknown."""
    try:
        from app.ui_layer.settings.memory_settings import is_memory_enabled

        return is_memory_enabled()
    except ImportError:
        return True  # Default to enabled if settings module not available


# Header seeded into a session's EVENT_UNPROCESSED.md before its first event.
# The memory-processor skill reads events from a fixed line offset and deletes
# processed events by line number, so this header MUST stay exactly this shape
# (it mirrors app/data/agent_file_system_template/EVENT_UNPROCESSED.md).
UNPROCESSED_HEADER = (
    "# Unprocessed Event Log\n"
    "\n"
    "Agent DO NOT append to this file, only delete processed event during memory processing.\n"
    "\n"
    "## Overview\n"
    "\n"
    "This file store all the unprocessed events run by the agent.\n"
    "Once the agent run 'process memory' action, all the processed events will "
    "learned by the agent (move to MEMORY.md) and wiped from this file.\n"
    "\n"
    "## Unprocessed Events\n"
    "\n"
)


# The only event types logged to EVENT_UNPROCESSED.md: the conversation
# itself, i.e. user and agent messages on every platform. Every other event
# (actions, errors, system notes, requirements, triggers, ...) goes to
# EVENT.md only, so the memory processor reads dialogue and nothing else.
UNPROCESSED_EVENT_TYPES = frozenset({EventType.USER_MESSAGE, EventType.AGENT_MESSAGE})

# The longest line that queue_for_memory writes.
_QUEUE_LINE_CHARS = 1500


class EventStreamManager:
    def __init__(
        self,
        llm: LLMInterfaceProtocol,
        agent_file_system_path: Optional[Path] = None,
        on_stream_persist: Optional[Callable[[str, "EventStream"], None]] = None,
        on_stream_remove_persist: Optional[Callable[[str], None]] = None,
    ) -> None:
        # Per-session event streams, keyed by session_id. The main session's
        # stream always exists so early boot logging has a destination.
        self._streams: Dict[str, EventStream] = {
            MAIN_SESSION_ID: EventStream(llm=llm, temp_dir=None)
        }
        self.llm = llm

        # File-based event logging
        self._agent_file_system_path = agent_file_system_path
        self._file_lock = threading.Lock()

        # Session persistence hooks
        self._on_stream_persist = on_stream_persist
        self._on_stream_remove_persist = on_stream_remove_persist

        # Called with (session_id, stream) just BEFORE a stream is dropped,
        # so pollers can drain whatever they have not read yet. See
        # add_removal_listener.
        self._removal_listeners: List[Callable[[str, "EventStream"], None]] = []

        self._report_folds_to_file(self._streams[MAIN_SESSION_ID])

    # ───────────────────────────── lifecycle ─────────────────────────────

    def _report_folds_to_file(self, stream: EventStream) -> None:
        """Record the stream's folds in its session's EVENT.md."""
        stream.on_fold = lambda text: self._log_to_files(
            "summarization", text, EventType.SYSTEM, stream.temp_dir, to_memory=False
        )

    @property
    def event_stream(self) -> EventStream:
        """Current stream based on context. Backward-compatible property.

        Returns the current turn's session stream if resolvable, otherwise
        the main session's stream.
        """
        state = get_state_or_none()
        if state:
            session_id = state.get_agent_property("current_task_id", "")
            if session_id and session_id in self._streams:
                return self._streams[session_id]
        return self._streams[MAIN_SESSION_ID]

    def get_stream(self) -> EventStream:
        """Return the current turn's event stream."""
        return self.event_stream

    def get_main_stream(self) -> EventStream:
        """Get the main session's event stream."""
        return self._streams[MAIN_SESSION_ID]

    def create_stream(self, session_id: str, temp_dir=None) -> EventStream:
        """Create a session's event stream (idempotent: returns existing)."""
        existing = self._streams.get(session_id)
        if existing is not None:
            if temp_dir is not None:
                existing.temp_dir = temp_dir
            return existing
        stream = EventStream(llm=self.llm, temp_dir=temp_dir)
        self._report_folds_to_file(stream)
        self._streams[session_id] = stream
        logger.debug(f"[EventStreamManager] Created stream for session {session_id}")
        return stream

    def add_removal_listener(
        self, listener: Callable[[str, "EventStream"], None]
    ) -> None:
        """Register a callback invoked just BEFORE a stream is removed.

        The UI reads event streams by polling, so anything logged in the
        window between the last poll and the stream being dropped would
        otherwise never be seen — a sub-agent's final `action_end` is the
        common case, and it leaves that action rendered as "running"
        forever. Listeners get one last synchronous chance to drain.
        """
        self._removal_listeners.append(listener)

    def remove_stream(self, session_id: str) -> None:
        """Remove a session's event stream on session deletion."""
        if session_id == MAIN_SESSION_ID:
            logger.warning(
                "[EventStreamManager] Refusing to remove the main session's stream"
            )
            return
        stream = self._streams.get(session_id)
        if stream is not None:
            # Last chance for pollers to read what they have not seen.
            for listener in list(self._removal_listeners):
                try:
                    listener(session_id, stream)
                except Exception:
                    logger.exception(
                        "[EventStreamManager] Removal listener failed for "
                        f"session {session_id}"
                    )
        removed = self._streams.pop(session_id, None)
        if removed:
            logger.debug(
                f"[EventStreamManager] Removed stream for session {session_id}"
            )

    def get_stream_by_id(self, session_id: str) -> EventStream:
        """Explicit lookup by session_id (falls back to the main stream)."""
        return self._streams.get(session_id, self._streams[MAIN_SESSION_ID])

    def has_stream(self, session_id: str) -> bool:
        """Whether a dedicated stream exists for this session."""
        return session_id in self._streams

    def snapshot_main(self, include_summary: bool = True) -> str:
        """Snapshot the main session's event stream."""
        return self.get_main_stream().to_prompt_snapshot(
            include_summary=include_summary
        )

    def snapshot_by_id(self, session_id: str, include_summary: bool = True) -> str:
        """Snapshot a specific session's stream."""
        return self.get_stream_by_id(session_id).to_prompt_snapshot(
            include_summary=include_summary
        )

    def get_all_streams(self) -> list[EventStream]:
        """Get all event streams (used by the UI to watch every session)."""
        return list(self._streams.values())

    def get_all_streams_with_ids(self) -> list[tuple[str, EventStream]]:
        """Get all event streams with their session IDs.

        Used by the UI to watch events from all sessions and associate
        events with their source session.

        Returns:
            List of (session_id, stream) tuples, main session first.
        """
        # Snapshot first: streams are created and removed from the agent's
        # tasks while the UI iterates, and a dict mutated mid-iteration
        # raises RuntimeError straight into the UI's event pump.
        streams = list(self._streams.items())
        result = [(MAIN_SESSION_ID, self._streams[MAIN_SESSION_ID])]
        result.extend(
            (sid, stream) for sid, stream in streams if sid != MAIN_SESSION_ID
        )
        return result

    def clear_all(self) -> None:
        """Clear all session streams (main stays registered, emptied)."""
        for stream in self._streams.values():
            stream.clear()
        main = self._streams[MAIN_SESSION_ID]
        self._streams.clear()
        self._streams[MAIN_SESSION_ID] = main

    # ───────────────────────── file-based logging ─────────────────────────

    @property
    def file_lock(self) -> threading.Lock:
        """Held while an event is written to a session's EVENT.md and
        EVENT_UNPROCESSED.md. A memory run holds it to read and rewrite the
        unprocessed queues, which sessions keep appending to while it works."""
        return self._file_lock

    def _should_skip_unprocessed(self) -> bool:
        """
        Check if logging to EVENT_UNPROCESSED.md should be skipped.

        Returns:
            True while memory is disabled in settings.
        """
        return not _is_memory_enabled()

    def _should_skip_event_type(self, event_type: Optional[EventType]) -> bool:
        """
        Check if this event type should be skipped for EVENT_UNPROCESSED.md.

        Only user and agent messages are written (UNPROCESSED_EVENT_TYPES);
        every other type is skipped.

        Args:
            event_type: The event's typed category (None for untyped events)

        Returns:
            True if this event type should not be written to EVENT_UNPROCESSED.md
        """
        return event_type not in UNPROCESSED_EVENT_TYPES

    def clear_event_log(self, session_id: str) -> None:
        """Empty a session's EVENT.md (the session is starting over).

        The agent greps EVENT.md to recover detail its context no longer
        holds, so a cleared conversation must not stay there. Its
        EVENT_UNPROCESSED.md is kept: those events still go to long-term
        memory at the next memory run.
        """
        stream = self._streams.get(session_id)
        if stream is None or stream.temp_dir is None:
            return
        with self._file_lock:
            event_file = Path(stream.temp_dir) / "EVENT.md"
            try:
                if event_file.exists():
                    event_file.write_text("", encoding="utf-8")
            except OSError as e:
                logger.warning(f"[EventStreamManager] Failed to clear EVENT.md: {e}")

    def queue_for_memory(self, notes: List[Tuple[Optional[str], str]]) -> bool:
        """Hand notes that are no part of a conversation to long-term memory,
        as (day "YYYY-MM-DD" or None for now, text) pairs. They wait in the
        main session's queue for the next memory run. A long one takes several
        lines: read_file cuts a line at 2,000 characters. False when memory is
        off."""
        folder = self._streams[MAIN_SESSION_ID].temp_dir
        if folder is None or self._should_skip_unprocessed():
            return False
        now = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            textwrap.fill(
                f"[{f'{day} 12:00:00' if day else now}] [user message]: {text}",
                width=_QUEUE_LINE_CHARS,
                subsequent_indent="  ",
                break_on_hyphens=False,
            )
            + "\n"
            for day, text in notes
        ]
        queue = Path(folder) / "EVENT_UNPROCESSED.md"
        with self._file_lock:
            if not queue.exists():
                queue.write_text(UNPROCESSED_HEADER, encoding="utf-8")
            with open(queue, "a", encoding="utf-8") as f:
                f.writelines(lines)
        return True

    def _log_to_files(
        self,
        kind: str,
        message: str,
        event_type: Optional[EventType],
        temp_dir: Optional[Path],
        to_memory: bool = True,
        event_md_message: Optional[str] = None,
    ) -> None:
        """
        Append an event to the writing session's EVENT.md and (optionally)
        EVENT_UNPROCESSED.md. EVENT.md is never trimmed: it is the session's
        full history.

        Both files live in the session's own workspace directory (``temp_dir``
        = ``agent_file_system/workspace/sessions/<id>/``), so each session keeps
        an isolated event log and memory-staging queue. This method is
        thread-safe and handles file I/O errors gracefully. Events are written
        in the format: [YYYY-MM-DD HH:MM:SS] [kind]: message

        Args:
            kind: Event category (e.g., "action", "trigger")
            message: Event message content
            event_type: Typed category; decides whether the event also goes
                to EVENT_UNPROCESSED.md
            temp_dir: The writing session's workspace dir. ``None`` during very
                early boot (main stream before its workspace is wired) — the
                event stays in memory and no file is written.
            to_memory: False skips EVENT_UNPROCESSED.md for this event
                regardless of its type (see log()).
            event_md_message: Written to EVENT.md in place of ``message``
                (the pointer to an output the stream saved to a file).
        """
        if temp_dir is None:
            return

        # Format: [YYYY-MM-DD HH:MM:SS] [kind]: message — LOCAL time, in the
        # canonical stamp format shared with MEMORY.md items.
        timestamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
        event_line = f"[{timestamp}] [{kind}]: {message}\n"
        event_md_line = (
            event_line
            if event_md_message is None
            else f"[{timestamp}] [{kind}]: {event_md_message}\n"
        )

        with self._file_lock:
            # Always write to EVENT.md (create if doesn't exist)
            try:
                event_file = temp_dir / "EVENT.md"
                with open(event_file, "a", encoding="utf-8") as f:
                    f.write(event_md_line)
            except Exception as e:
                logger.warning(f"[EventStreamManager] Failed to write to EVENT.md: {e}")

            # Write to EVENT_UNPROCESSED.md unless:
            # 1. Memory is disabled
            # 2. Event is not a user or agent message
            # 3. The producer opted the event out (to_memory=False)
            if (
                to_memory
                and not self._should_skip_unprocessed()
                and not self._should_skip_event_type(event_type)
            ):
                try:
                    unprocessed_file = temp_dir / "EVENT_UNPROCESSED.md"
                    # Seed the standard header on first write so the
                    # memory-processor skill's fixed line offsets stay valid.
                    if not unprocessed_file.exists():
                        unprocessed_file.write_text(
                            UNPROCESSED_HEADER, encoding="utf-8"
                        )
                    rotate_md_file_if_needed(unprocessed_file)
                    with open(unprocessed_file, "a", encoding="utf-8") as f:
                        f.write(event_line)
                except Exception as e:
                    logger.warning(
                        f"[EventStreamManager] Failed to write to EVENT_UNPROCESSED.md: {e}"
                    )

    # ───────────────────────────── utilities ─────────────────────────────

    def log(
        self,
        kind: str,
        message: str,
        severity: str = "INFO",
        *,
        event_type: Optional[EventType] = None,
        display_message: str | None = None,
        action_name: str | None = None,
        action_display_name: str | None = None,
        action_id: str | None = None,
        action_input: Optional[dict] = None,
        action_description: Optional[str] = None,
        action_output: Optional[dict] = None,
        platform: Optional[str] = None,
        continue_work: Optional[bool] = None,
        questions: Optional[List[dict]] = None,
        attachments: Optional[List[str]] = None,
        ui_artifact: Optional[dict] = None,
        card: Optional[dict] = None,
        schema_actions: Optional[List[str]] = None,
        skill_name: Optional[str] = None,
        action_status: Optional[str] = None,
        observation: Optional[dict] = None,
        task_id: str | None = None,
        to_memory: bool = True,
    ) -> int:
        """
        Log directly to a session's event stream.

        Args:
            kind: Event family such as ``"action_start"`` or ``"warn"``.
            message: Main event text.
            severity: Importance level, defaulting to ``"INFO"``.
            display_message: Optional trimmed message for UI surfaces.
            action_name: Optional action label for file-based externalization.
            task_id: The session id whose stream receives the event. If None,
                     falls back to the current turn's stream. (The parameter
                     keeps its historical name because every producer in the
                     codebase passes it as a keyword.)
            to_memory: False keeps the event out of EVENT_UNPROCESSED.md even
                when its type is a user or agent message (EVENT.md still gets
                it). For status lines typed AGENT_MESSAGE only so the chat
                renders them as agent bubbles.

        Returns:
            Index of the logged event within the target stream's tail.
        """
        logger.debug(
            f"Process Started - Logging event to stream: [{severity}] {kind} - {message}"
        )
        # Use explicit session id if provided (for cross-session isolation);
        # otherwise fall back to the current turn's stream.
        if task_id is not None and task_id in self._streams:
            stream = self._streams[task_id]
        elif task_id is not None:
            # Session id provided but stream not found — fall back to the MAIN
            # stream so no event is silently attributed to whatever session
            # happens to be active.
            logger.warning(
                f"[EVENT_STREAM] Stream not found for session_id={task_id!r}, "
                f"falling back to main stream."
            )
            stream = self._streams[MAIN_SESSION_ID]
        else:
            stream = self.get_stream()
        logged: List = []
        idx = stream.log(
            kind,
            message,
            severity,
            event_type=event_type,
            display_message=display_message,
            action_name=action_name,
            action_display_name=action_display_name,
            action_id=action_id,
            action_input=action_input,
            action_description=action_description,
            action_output=action_output,
            platform=platform,
            continue_work=continue_work,
            questions=questions,
            attachments=attachments,
            ui_artifact=ui_artifact,
            card=card,
            schema_actions=schema_actions,
            skill_name=skill_name,
            action_status=action_status,
            on_logged=logged.append,
            observation=observation,
        )

        # Also log to the writing session's markdown files for persistence.
        # `stream` is the resolved per-session stream, so stream.temp_dir points
        # at that session's workspace dir (its own EVENT.md / EVENT_UNPROCESSED.md).
        # An output the stream saved to a file goes to EVENT.md as the same
        # pointer; EVENT_UNPROCESSED.md keeps the full text.
        stored = logged[0].event.message if logged else None
        self._log_to_files(
            kind,
            message,
            event_type,
            stream.temp_dir,
            to_memory,
            event_md_message=stored if stored not in (None, message.strip()) else None,
        )

        return idx

    def snapshot(self, include_summary: bool = True) -> str:
        """Return a prompt snapshot of the current turn's stream."""
        stream = self.get_stream()
        if not stream:
            return "(no events)"
        return stream.to_prompt_snapshot(include_summary=include_summary)
