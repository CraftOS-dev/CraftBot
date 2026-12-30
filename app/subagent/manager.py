# -*- coding: utf-8 -*-
"""
SubAgentManager — registry and lifecycle owner for sub-agents.

A deliberate parallel to ``SessionManager`` with NONE of the side effects
that would make a sub-agent visible in the UI as a chat, persist it, or
report it to a chatserver. A sub-agent gets its own event stream and its
own LLM session history; nothing of the spawning session's context.

Lifecycle:

- :meth:`spawn` — register a new ``SubAgent`` and create its event stream.
- :meth:`run` — drive it until its run ends (SubAgentRunner), then
  :meth:`release` it. Both ``spawn_subagent`` and the Agent-App verifier
  start sub-agents this way. A sub-agent spawned with worktree isolation
  gets its git worktree as its run starts; when the run is over an unchanged
  worktree is removed, and a changed one is named in its result
  (:mod:`app.subagent.worktree`).
- :meth:`end` — mark it terminal (status + result + breadcrumb event).
  Called from inside the ``sub_task_end`` action, so the stream stays alive:
  the action's ``action_end`` still has to be logged to it.
- :meth:`resume` — make it run again after an end: a background sub-agent
  that ended with background tasks still running sleeps until one ends,
  then takes turns again (SubAgentRunner).
- :meth:`release` — drop its stream, LLM session and record once the run
  is over. Background tasks it started that still run then stop first, so
  nothing it started outlives it, their ends are logged to its stream, and
  its result names them.

A sub-agent that has an action which may run in the background also gets the
actions that control background tasks (task_list, task_output, ...).
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, List, Optional

from agent_core.core.action.action import BackgroundMode
from agent_core.core.event_stream.event import EventType
from agent_core.core.impl.action.background import CONTROL_ACTIONS, StopReason
from agent_core.core.session import MAIN_SESSION_ID
from app.logger import add_subagent_log_sink, logger, remove_subagent_log_sink
from app.session.project_folder import project_of
from app.session.tool_servers import tool_servers
from app.subagent import worktree
from app.subagent.registry import get_subagent_definition
from app.subagent.runner import SubAgentRunner
from app.subagent.types import SubAgent

# The one isolation a sub-agent can be spawned with: a git worktree of its own.
WORKTREE_ISOLATION = "worktree"

if TYPE_CHECKING:
    from agent_core.core.impl.action.library import ActionLibrary
    from agent_core.core.impl.action.manager import ActionManager
    from app.event_stream import EventStreamManager
    from app.llm import LLMInterface
    from app.session.session_manager import SessionManager

# Observers of sub-agent starts and ends, called as fn(event, sub) with event
# "spawn", "end" or "resume" (sub.status says the state: "running" again on a
# resume). The interface adapter uses this to tell clients which
# session a sub-agent's activity belongs to. Observers must not raise and must
# not block; a failing observer is logged and skipped.
_LIFECYCLE_OBSERVERS: List[Callable[[str, SubAgent], None]] = []


def add_lifecycle_observer(observer: Callable[[str, SubAgent], None]) -> None:
    if observer not in _LIFECYCLE_OBSERVERS:
        _LIFECYCLE_OBSERVERS.append(observer)


def _notify_lifecycle(event: str, sub: SubAgent) -> None:
    for observer in list(_LIFECYCLE_OBSERVERS):
        try:
            observer(event, sub)
        except Exception as e:
            logger.warning(f"[SubAgentManager] lifecycle observer failed: {e}")


class SubAgentManager:
    """Owns the lifecycle of all in-flight sub-agents."""

    def __init__(
        self,
        event_stream_manager: "EventStreamManager",
        llm_interface: "LLMInterface",
        action_library: "ActionLibrary",
        action_manager: "ActionManager",
        session_manager: "SessionManager",
    ):
        self.event_stream_manager = event_stream_manager
        self.llm_interface = llm_interface
        self.action_library = action_library
        self.action_manager = action_manager
        self.session_manager = session_manager
        self.subagents: Dict[str, SubAgent] = {}

    # ------------------------------------------------------------------
    # Spawn / run
    # ------------------------------------------------------------------

    def spawn(
        self,
        agent_type: str,
        query: str,
        parent_session_id: Optional[str] = None,
        isolation: Optional[str] = None,
        repository: Optional[str] = None,
    ) -> SubAgent:
        """
        Register a new sub-agent and set up its isolated event stream.

        Args:
            agent_type: Name of a sub-agent type registered in
                :mod:`app.subagent.registry`.
            query: The full instruction for the sub-agent. Must be
                self-contained — the sub-agent has no access to the
                parent's context.
            parent_session_id: The session whose turn spawns it.
            isolation: "worktree": it works in a git worktree of its own of
                ``repository`` (app.subagent.worktree), created when its run
                starts.
            repository: A path inside the git repository to isolate.

        Raises:
            ValueError: for an unknown ``agent_type``, an unknown
                ``isolation``, or ``isolation`` and ``repository`` given one
                without the other.
        """
        definition = get_subagent_definition(agent_type)
        if isolation not in (None, WORKTREE_ISOLATION):
            raise ValueError(
                f"Unknown isolation {isolation!r}; the only one is "
                f"{WORKTREE_ISOLATION!r}."
            )
        if bool(isolation) != bool(repository):
            raise ValueError(
                "isolation='worktree' and repository (a path in the git "
                "repository to isolate) go together."
            )
        sub = SubAgent(
            id=f"sub_{uuid.uuid4().hex[:8]}",
            agent_type=agent_type,
            parent_session_id=parent_session_id,
            query=query,
            compiled_actions=self._with_task_controls(
                definition.compiled_actions
                + (
                    tool_servers.action_names(self.chat_of(parent_session_id or ""))
                    if definition.app_tools
                    else []
                )
            ),
            repository=repository,
            project=project_of(parent_session_id),
        )
        self.subagents[sub.id] = sub
        from app.security.content import runs as security_runs

        # The security gate treats the sub-agent as part of the spawning run.
        security_runs.link_child(sub.id, parent_session_id)

        # Its workspace lives inside the spawning session's: oversized action
        # outputs are saved there (EventStream._externalize_message), so the
        # parent can still read paths the result cites, and they go with
        # that session's workspace.
        workspace = self._parent_workspace(parent_session_id) / sub.id
        workspace.mkdir(parents=True, exist_ok=True)
        self.event_stream_manager.create_stream(sub.id, temp_dir=workspace)
        self.event_stream_manager.log(
            kind="subagent_start",
            message=f"Sub-agent of type '{agent_type}' started.",
            event_type=EventType.INTERNAL,
            display_message=f"subagent[{agent_type}] start",
            task_id=sub.id,
        )

        logger.info(
            f"[SubAgentManager] Spawned {sub.id} type={agent_type} "
            f"parent={parent_session_id}"
        )
        _notify_lifecycle("spawn", sub)
        return sub

    async def run(self, sub: SubAgent) -> SubAgent:
        """Drive ``sub`` until its run ends, then release it.

        Its log lines are tagged "sub:<type>:<id>" and also go to a file of
        their own inside the spawning session's log folder.
        """
        tag = f"sub:{sub.agent_type}:{sub.id.removeprefix('sub_')}"
        log_session = sub.parent_session_id or MAIN_SESSION_ID
        sink = add_subagent_log_sink(tag, log_session)
        try:
            with logger.contextualize(agent=tag, session=log_session):
                try:
                    if sub.repository:
                        sub.worktree = await asyncio.to_thread(
                            worktree.create,
                            sub.repository,
                            sub.id,
                            self._parent_workspace(sub.parent_session_id) / sub.id,
                        )
                        if sub.project:
                            sub.project = sub.project.in_worktree(sub.worktree)
                    await SubAgentRunner(self, sub).run()
                except worktree.WorktreeError as e:
                    self.end(sub.id, "error", str(e))
                except Exception as e:
                    # A bug, not the model: the runner ends runs itself.
                    logger.exception(f"[SubAgentManager] {sub.id} crashed: {e}")
                    self.end(sub.id, "error", f"(sub-agent crashed: {e})")
                finally:
                    await self._stop_tasks(sub)
                    await self._finish_worktree(sub)
                    self.release(sub.id)
        finally:
            remove_subagent_log_sink(sink)
        return sub

    async def _finish_worktree(self, sub: SubAgent) -> None:
        """Remove its worktree when unchanged; otherwise its result names
        the worktree and branch holding its changes."""
        if sub.worktree is None:
            return
        note = await asyncio.to_thread(worktree.finish, sub.worktree)
        if note:
            sub.result = f"{sub.result}\n\n{note}" if sub.result else note

    async def _stop_tasks(self, sub: SubAgent) -> None:
        """Stop the background tasks a sub-agent started that still run when
        it ends: nothing it started outlives it. Its result names each one,
        so the spawning agent knows what was stopped. Before its stream is
        released, so their ends are logged to it (a stream gone sends them
        to main's)."""
        try:
            stopped = await self.action_manager.background.stop_session(
                sub.id, StopReason.STARTER_ENDED
            )
        except Exception as e:
            logger.warning(f"[SubAgentManager] Could not stop {sub.id}'s tasks: {e}")
            return
        if not stopped:
            return
        notes = "\n".join(
            f"Background task {task.id} ({task.action_name}) was stopped when "
            "the sub-agent ended."
            for task in stopped
        )
        sub.result = f"{sub.result}\n\n{notes}" if sub.result else notes

    def _with_task_controls(self, actions: List[str]) -> List[str]:
        """The definition's actions, plus the background-task controls when
        one of them may run in the background."""
        if not any(self._may_run_in_background(name) for name in actions):
            return actions
        return actions + [name for name in CONTROL_ACTIONS if name not in actions]

    def _may_run_in_background(self, name: str) -> bool:
        action = self.action_library.retrieve_action(name)
        return action is not None and action.background != BackgroundMode.NEVER.value

    def _parent_workspace(self, parent_session_id: Optional[str]) -> Path:
        """The spawning session's workspace (the main session's when there
        is no spawning session)."""
        session = (
            self.session_manager.get(parent_session_id) or self.session_manager.main
        )
        return Path(session.workspace_dir)

    # ------------------------------------------------------------------
    # Lookup
    # ------------------------------------------------------------------

    def get(self, sub_id: str) -> Optional[SubAgent]:
        return self.subagents.get(sub_id)

    def chat_of(self, session_id: str) -> str:
        """The chat a session's work belongs to: a sub-agent's is the chat
        that spawned it (through any sub-agents between), any other
        session's is itself. The chat lists its sub-agents' background
        tasks, and its agent controls them."""
        sub = self.subagents.get(session_id)
        while sub is not None and sub.parent_session_id:
            session_id = sub.parent_session_id
            sub = self.subagents.get(session_id)
        return session_id

    # ------------------------------------------------------------------
    # End — status update only, no resource teardown
    # ------------------------------------------------------------------

    def end(self, sub_id: str, status: str, result: str) -> None:
        """
        Mark a sub-agent terminal.

        Sets the status/result and writes one ``subagent_end`` breadcrumb
        to the child stream. The stream stays alive: this is called from
        inside the ``sub_task_end`` action, whose ``action_end`` the
        ActionManager logs after the action body returns. :meth:`run`
        releases it once the run is over.

        Idempotent — repeat calls on a terminal sub-agent are ignored.
        """
        sub = self.subagents.get(sub_id)
        if sub is None:
            logger.warning(f"[SubAgentManager] end() on unknown sub-agent: {sub_id}")
            return
        if sub.is_terminal():
            logger.debug(
                f"[SubAgentManager] end() called on already-terminal {sub_id} "
                f"(status={sub.status}); ignoring"
            )
            return

        sub.terminate(status=status, result=result)

        # Final breadcrumb on the child's stream (parent stream untouched).
        self.event_stream_manager.log(
            kind="subagent_end",
            message=f"Sub-agent ended with status '{status}'.",
            event_type=EventType.INTERNAL,
            display_message=f"subagent[{sub.agent_type}] {status}",
            task_id=sub_id,
        )

        logger.info(
            f"[SubAgentManager] Ended {sub_id} status={status} "
            f"iterations={sub.iterations}"
        )
        _notify_lifecycle("end", sub)

    def resume(self, sub_id: str) -> None:
        """Make an ended sub-agent run again: a background sub-agent woken by
        one of its background tasks or a message (SubAgentRunner). A
        breadcrumb in its stream, and the chat shows it running again."""
        sub = self.subagents[sub_id]
        sub.resume()
        self.event_stream_manager.log(
            kind="subagent_resume",
            message="Sub-agent resumed.",
            event_type=EventType.INTERNAL,
            display_message=f"subagent[{sub.agent_type}] resumed",
            task_id=sub_id,
        )
        logger.info(f"[SubAgentManager] Resumed {sub_id}")
        _notify_lifecycle("resume", sub)

    # ------------------------------------------------------------------
    # Release — resource teardown
    # ------------------------------------------------------------------

    def release(self, sub_id: str) -> None:
        """
        Drop a finished sub-agent: its event stream (the removal listeners
        drain it to the UI and close its Mini Browser tabs), its LLM session
        and its record. Idempotent.
        """
        if self.event_stream_manager.has_stream(sub_id):
            self.event_stream_manager.remove_stream(sub_id)
        self.llm_interface.end_all_session_caches(sub_id)
        from app.security.content import runs as security_runs

        security_runs.forget(sub_id)
        if self.subagents.pop(sub_id, None) is not None:
            logger.debug(f"[SubAgentManager] Released {sub_id}")


__all__ = ["SubAgentManager"]
