# -*- coding: utf-8 -*-
"""
SubAgentRunner — drives one sub-agent until its run ends.

A sub-agent runs the main agent's turn on a context of its own: the same
ActionRouter (requests, retries, folds, session caching), the same AgentStep
(reasoning event, prepared actions) and the same
ActionManager.execute_actions_parallel. What is its own:

- its context (SubAgentContextEngine) and the two decision templates;
- the check on every chosen action: only the definition's actions run, a
  sub-agent with worktree isolation writes files only inside its worktree,
  and the definition's early_end_guard may refuse a sub_task_end (up to
  MAX_END_REFUSALS times; then the end goes through);
- how the run ends: sub_task_end (the action ends it), an error (failed),
  or the spawning run being stopped (failed, and the cancellation
  propagates). It has no turn or time limit.
- as a background task (spawn_subagent with run_in_background): each turn
  takes the instructions the spawning agent sent (task_message) and reports
  its step to the task (the chat's status line and the task's output).
- its own background tasks: it ends whenever it calls
  sub_task_end, and waits for a task with task_output (block). A task of a
  foreground sub-agent still running when it ends is stopped by
  SubAgentManager, which names it in the result. A background sub-agent
  (spawn_subagent with run_in_background) leaves its tasks running: its
  result goes to the spawning agent at once (a note of its task, which the
  spawning run then no longer waits for), and it sleeps until one of them
  ends or the spawning agent sends it a message, then takes turns again.
  Its task ends with its final result, once it ends with none running.
  Their handles say which.

It runs on the event loop of the turn that spawned it, so stopping that run
stops the sub-agent. SubAgentManager.run wraps it (log sink, release).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional

from agent_core.core.action.project_folder import in_folder
from agent_core.core.event_stream.event import EventType
from agent_core.core.impl.action import ActionRouter, AgentStep
from agent_core.core.impl.action.background import current_task
from agent_core.core.impl.action.context import task_lifetime_note
from agent_core.core.impl.llm import LLMCallType, LLMConsecutiveFailureError
from agent_core.core.impl.llm.interface import reasoning_ceiling
from agent_core.core.prompts import decision_system_prompt
from app.logger import logger
from app.subagent.context_engine import (
    SUBAGENT_DECISION_INSTRUCTIONS,
    SUBAGENT_DECISION_PROMPT,
    SubAgentContextEngine,
)
from app.subagent.registry import SUB_TASK_END_ACTION, get_subagent_definition
from app.subagent.types import SubAgent

if TYPE_CHECKING:
    from app.subagent.manager import SubAgentManager


# The session history a sub-agent's decisions continue (the router's).
_CALL_TYPE = LLMCallType.ACTION_SELECTION

# How many sub_task_end calls a definition's early_end_guard may refuse; the
# next end goes through.
MAX_END_REFUSALS = 3

# The file writes a sub-agent with worktree isolation may make only inside its
# worktree (their target is ``file_path``).
_FILE_WRITE_ACTIONS = frozenset({"write_file", "stream_edit"})

# What the handles of its background tasks say about their lifetime.
_STOPS_WHEN_YOU_END = (
    "If it is still running when you end, it is stopped; when you need its "
    "result, wait for it with task_output (block=true)."
)
_RUNS_ON_AFTER_YOU_END = (
    "It keeps running after you end, and you continue when it ends; when you "
    "need its result now, wait for it with task_output (block=true)."
)


class SubAgentRunner:
    """Drives a single sub-agent to a terminal state."""

    def __init__(self, manager: "SubAgentManager", sub: SubAgent):
        self.manager = manager
        self.sub = sub
        self.definition = get_subagent_definition(sub.agent_type)
        self.context = SubAgentContextEngine(sub, manager.event_stream_manager)
        self.router = ActionRouter(
            manager.action_library,
            manager.llm_interface,
            self.context,
            instructions=self.definition.decision_instructions
            or SUBAGENT_DECISION_INSTRUCTIONS,
            user_prompt=self.definition.decision_prompt or SUBAGENT_DECISION_PROMPT,
            prompt_name=f"SUBAGENT_{sub.agent_type.upper()}",
            decision_reasoning=self._decision_reasoning_enabled,
        )
        self.step = AgentStep(
            self.router, manager.action_library, manager.event_stream_manager
        )
        # Whether its run ended on an error (_fail): then it does not sleep
        # on its tasks, which stop with it.
        self._errored = False

    def _decision_reasoning_enabled(self) -> bool:
        """Settings > Model > Step reasoning, for the provider in use."""
        from app.config import get_decision_reasoning

        return get_decision_reasoning(
            getattr(self.manager.llm_interface, "provider", None)
        )

    async def run(self) -> None:
        """Take turns until the sub-agent ends."""
        sub = self.sub
        logger.info(f"[SubAgentRunner] starting {sub.id} type={sub.agent_type}")
        # Register the session history the router's requests continue, on
        # the system prompt they send.
        self.manager.llm_interface.create_session_cache(
            sub.id,
            _CALL_TYPE,
            decision_system_prompt(
                self.context.make_prompt()[0], self.router.decision_instructions(sub.id)
            ),
        )
        try:
            # Every call this run makes (decisions, folds) runs at most at the
            # type's reasoning level; the ceiling travels with the context
            # into the tasks and threads the calls run in.
            with reasoning_ceiling(self.definition.reasoning):
                await self._turns()
                while await self._sleep_until_woken():
                    await self._turns()
        except asyncio.CancelledError:
            self.manager.end(
                sub.id, "failed", "(sub-agent stopped with the run that spawned it)"
            )
            raise
        logger.info(
            f"[SubAgentRunner] {sub.id} done. status={sub.status} "
            f"iterations={sub.iterations}"
        )

    async def _turns(self) -> None:
        # Its task handles say what happens to a task when it ends.
        token = task_lifetime_note.set(
            _STOPS_WHEN_YOU_END if current_task() is None else _RUNS_ON_AFTER_YOU_END
        )
        try:
            await self._take_turns()
        finally:
            task_lifetime_note.reset(token)

    async def _sleep_until_woken(self) -> bool:
        """As a background task, after it ended itself with background tasks
        still running: its result goes to the spawning agent now, and it
        sleeps until one of them ends or the spawning agent sends it a
        message; then it takes turns again (True). False: its run is over
        (it runs in the foreground, ended on an error, or has no task
        running)."""
        task = current_task()
        if task is None or self._errored:
            return False
        sub = self.sub
        running = self.manager.action_manager.background.running(sub.id)
        if not running:
            return False
        names = ", ".join(f"{t.id} ({t.action_name})" for t in running)
        # The spawning run has the result: it no longer waits for this task.
        task.wait_for_result = False
        task.notify(
            f"Sub-agent result ({sub.status}): {sub.result}\n\n"
            f"Its background task(s) {names} keep running. It continues when "
            "one ends or you send it a message (task_message), and you are "
            "notified of what it reports then. task_stop on one of them stops "
            f"that task; task_stop {task.id} stops the sub-agent and them."
        )
        task.progress(f"Waiting for its background task(s) {names}")
        wakers = [asyncio.ensure_future(t.wait()) for t in running]
        wakers.append(asyncio.ensure_future(task.wait_for_message()))
        try:
            await asyncio.wait(wakers, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waker in wakers:
                waker.cancel()
        self.manager.resume(sub.id)
        return True

    async def _take_turns(self) -> None:
        sub = self.sub
        while not sub.is_terminal():
            sub.iterations += 1
            self._take_spawner_messages()
            try:
                await self._turn()
            except LLMConsecutiveFailureError as e:
                # Out of credits, auth, repeated provider errors: name the
                # real cause, not the generic retry message.
                info = e.last_error_info
                self._fail(info.message if info is not None else str(e))
            except Exception as e:
                # The router gave up (unparseable or wrong-format replies,
                # provider errors) after its own retries: the run ends, as a
                # main-agent run does.
                self._fail(str(e))

    async def _turn(self) -> None:
        sub = self.sub
        decisions, reasoning = await self.step.decide(sub.query, sub.id)
        await self._report_turn(decisions, reasoning)
        prepared, run_ids, descriptions = self.step.prepare(
            decisions, sub.id, check=self._check
        )
        if prepared:
            await self.manager.action_manager.execute_actions_parallel(
                actions=prepared,
                context=reasoning,
                event_stream="",
                session_id=sub.id,
                is_running_task=True,
                run_ids=run_ids,
                descriptions=descriptions,
            )

    def _take_spawner_messages(self) -> None:
        """Instructions the spawning agent sent (task_message) enter the
        sub-agent's stream before its next decision."""
        task = current_task()
        if task is None:
            return
        for message in task.messages():
            self.manager.event_stream_manager.log(
                "instruction from the agent that spawned you",
                message,
                event_type=EventType.TRIGGER,
                task_id=self.sub.id,
            )

    async def _report_turn(self, decisions: list, reasoning: str) -> None:
        """As a background task: this turn's step, as the task's status line
        (the chat) and output (task_output, written off the loop)."""
        task = current_task()
        if task is None:
            return
        names = [d.get("action_name") for d in decisions if d.get("action_name")]
        step = ", ".join(names) or "deciding"
        task.progress(f"Turn {self.sub.iterations}: {step}")
        lines = [f"Turn {self.sub.iterations}: {step}"]
        if reasoning:
            lines.append(reasoning.strip())
        await asyncio.to_thread(task.write_output, "\n".join(lines) + "\n\n")

    def _check(self, action_name: str, parameters: Dict[str, Any]) -> Optional[str]:
        """Why a chosen action may not run, or None (AgentStep.prepare)."""
        sub, definition = self.sub, self.definition
        if action_name not in sub.compiled_actions:
            return (
                f"'{action_name}' is not one of your actions. You can only use: "
                f"{', '.join(sub.compiled_actions)}."
            )
        outside = self._write_outside_worktree(action_name, parameters)
        if outside:
            return outside
        guard = definition.early_end_guard
        if action_name == SUB_TASK_END_ACTION and guard is not None:
            try:
                refusal = guard(sub, parameters)
            except Exception as e:
                logger.warning(
                    f"[SubAgentRunner] {sub.id} early_end_guard failed "
                    f"(allowing the end): {e}"
                )
                return None
            if refusal and sub.end_refusals < MAX_END_REFUSALS:
                sub.end_refusals += 1
                return refusal
            if refusal:
                # A guard that keeps refusing would loop the sub-agent
                # forever: the end goes through, and its caller handles a
                # result the guard refused.
                logger.warning(
                    f"[SubAgentRunner] {sub.id} early_end_guard refused "
                    f"{MAX_END_REFUSALS} ends; allowing this one"
                )
        return None

    def _write_outside_worktree(
        self, action_name: str, parameters: Dict[str, Any]
    ) -> Optional[str]:
        """With worktree isolation: why a file write into the shared checkout
        may not run (the same file in its worktree is the one to edit), or
        None."""
        if action_name not in _FILE_WRITE_ACTIONS:
            return None
        worktree = self.sub.worktree
        if worktree is None:
            return None
        written = str(parameters.get("file_path") or "")
        if self.sub.project is not None:
            written = in_folder(written, self.sub.project.folder)
        target = Path(written).resolve()
        repository = Path(worktree.repository).resolve()
        own = Path(worktree.path).resolve()
        if not target.is_relative_to(repository) or target.is_relative_to(own):
            return None
        return (
            f"{target} is in the shared checkout {repository}; you work in your "
            f"worktree. Write {own / target.relative_to(repository)} instead."
        )

    def _fail(self, cause: str) -> None:
        sub = self.sub
        logger.error(f"[SubAgentRunner] {sub.id} turn {sub.iterations} failed: {cause}")
        self.manager.event_stream_manager.log(
            kind="subagent_error",
            message=f"Turn {sub.iterations} failed: {cause}",
            severity="ERROR",
            event_type=EventType.ERROR,
            task_id=sub.id,
        )
        self._errored = True
        self.manager.end(sub.id, "failed", f"(sub-agent stopped on an error: {cause})")


__all__ = ["SubAgentRunner"]
