# -*- coding: utf-8 -*-
"""
ActionRouter for action selection based on user queries and task context.

This module provides the ActionRouter class that selects actions
based on user queries using LLM reasoning.
"""

from __future__ import annotations

import asyncio
import json
import ast
import sys
from typing import Callable, Optional, List, Dict, Any, Tuple

from agent_core.core.impl.action.chain import MAX_CHAIN_ACTIONS, split_chain
from agent_core.core.impl.action.reply_stream import stray_after, stray_before

from agent_core.core.hooks.usage import to_thread_with_usage
from agent_core.core.state import StateSession, get_state, get_session_or_none
from agent_core.decorators import profile, OperationCategory
from agent_core.core.protocols.action import ActionLibraryProtocol
from agent_core.core.protocols.context import ContextEngineProtocol
from agent_core.core.protocols.llm import LLMInterfaceProtocol
from agent_core.core.impl.llm import LLMCallType
from agent_core.core.impl.llm.errors import LLMConsecutiveFailureError
from agent_core.core.errors import ClassifiedError, ErrorCategory, ErrorInfo
from agent_core.core.prompts import (
    EVENT_STREAM_SUMMARY_ON_HISTORY_PROMPT,
    NO_NEW_EVENTS_PROMPT,
    SELECT_ACTION_INSTRUCTIONS,
    SELECT_ACTION_PROMPT,
    decision_system_prompt,
)
from agent_core.core.prompts.action import asks_for_reasoning, without_reasoning
from agent_core.core.impl.llm.interface import LLMContextOverflowError, LLMReply
from agent_core.core.impl.llm.rate_limit import wait_out_rate_limit
from agent_core.core.impl.llm.response_schema import (
    DECISION_SCHEMA,
    response_schema,
)
from agent_core.core.impl.llm.streaming import streaming_to
from agent_core.core.event_stream.event import EventType
from agent_core import get_event_stream_manager
from agent_core.utils.logger import logger
from agent_core.utils.token import count_tokens


# How much of the last folded event's line a summary request quotes to mark
# where the fold ends (its time, kind and the start of its message).
_FOLD_MARKER_CHARS = 300


def _summary_from_reply(raw: Optional[str]) -> Optional[str]:
    """The summary in a summary request's JSON reply ({"summary": ...}), or
    None when the reply holds none."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        start = text.find("{")
        if start == -1:
            return None
        try:
            parsed, _ = json.JSONDecoder().raw_decode(text[start:])
        except ValueError:
            return None
    summary = parsed.get("summary") if isinstance(parsed, dict) else None
    if not isinstance(summary, str) or not summary.strip():
        return None
    return summary.strip()


CHAIN_OVERFLOW_ERROR = (
    "Action dropped: a chain runs at most {limit} steps, so this one and the "
    "ones after it did not run. Nothing about them failed: re-issue what is "
    "still needed after reading the page view the chain returned."
)
# Ends the error of an action dropped for running alone.
CHAIN_HINT = (
    " (Only actions of one chain group, such as mini_browser_* steps on one "
    "page, may be listed together: they run in order.)"
)


def _chain_of(
    actions: List[Dict[str, Any]], retrieve: Callable[[str], Any]
) -> Optional[Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    """``(kept, overflow)`` when the decided ``actions`` form a chain (see
    agent_core.core.impl.action.chain), else None. Module-level, so callers
    that validate with a bare router (tests) get the same rule."""

    def group_of(decision: Dict[str, Any]) -> Optional[str]:
        act = retrieve(decision.get("action_name") or "")
        return getattr(act, "chain_group", None) if act is not None else None

    return split_chain(
        actions, group_of=group_of, name_of=lambda d: d.get("action_name")
    )


#: Why a decision reply with text written to be read outside its JSON object
#: is asked again (see _parse_action_decision).
STRAY_TEXT_ERROR = (
    "the reply has text outside its JSON object. Only the JSON object is "
    "read: text outside it is never shown to the user and never run. Put "
    "anything the user should read in a send_message action inside the "
    "object, and reply with that one object"
)


def _decision_object(text: str) -> Optional[Tuple[int, int, Dict[str, Any]]]:
    """The decision in ``text``, with where it starts and ends: the first
    balanced ``{...}`` that parses as a JSON object holding "actions" or
    "action_name", else the first that parses as an object at all (its
    format error then says what is wrong). Scans with string awareness so
    braces inside JSON strings don't confuse the match. None when no object
    parses."""
    first = None
    start = text.find("{")
    while start != -1:
        end = None
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        obj = None
        if end is not None:
            try:
                obj = json.loads(text[start:end])
            except json.JSONDecodeError:
                pass
        if not isinstance(obj, dict):
            start = text.find("{", start + 1)  # try the next '{'
            continue
        if "actions" in obj or "action_name" in obj:
            return start, end, obj
        if first is None:
            first = (start, end, obj)
        start = text.find("{", end)
    return first


def _is_visible_in_mode(action, GUI_mode: bool) -> bool:
    """
    Returns True if the action should be visible under the given GUI_mode.
    - Empty/missing mode is visible in both modes.
    - 'GUI' is visible only when GUI_mode=True.
    - 'CLI' is visible only when GUI_mode=False.
    - 'ALL' is visible when GUI_mode=False and GUI_mode=True.
    """
    mode = getattr(action, "mode", None)
    if not mode:  # None, "", or falsy -> visible in both
        return True
    if mode == "ALL":
        return True
    m = str(mode).strip().upper()
    if GUI_mode:
        return m == "GUI"
    else:
        return m == "CLI"


class ActionRouter:
    """
    Selects actions based on user queries, with an LLM verifying correctness
    or creating new actions on the fly.

    The one decision loop of every agent: the main agent's sessions and each
    sub-agent. What differs between them is their context (the context
    engine: system prompt, session state, actions, event stream) and the two
    prompt templates; the requests, retries, folds and session caching are
    the same.
    """

    def __init__(
        self,
        action_library: ActionLibraryProtocol,
        llm_interface: LLMInterfaceProtocol,
        context_engine: ContextEngineProtocol,
        prompt_filter: Optional[Callable[[str], str]] = None,
        *,
        instructions: str = SELECT_ACTION_INSTRUCTIONS,
        user_prompt: str = SELECT_ACTION_PROMPT,
        prompt_name: str = "SELECT_ACTION",
        decision_reasoning: Optional[Callable[[], bool]] = None,
    ):
        """
        Initialize the router responsible for selecting or creating actions.

        Args:
            action_library: Repository for storing and retrieving action definitions.
            llm_interface: LLM client used to reason about which action to run.
            context_engine: Provider of system prompts and context formatting.
            prompt_filter: Optional host hook applied to every rendered set of
                decision instructions, e.g. to drop a capability rule while
                that capability is unavailable. A failing filter is skipped.
            instructions: Template of the decision instructions that end the
                system prompt ({action_candidates}).
            user_prompt: Template of a decision's user message
                ({session_state}, {event_stream}, {query}).
            prompt_name: Name the decision calls are captured under.
            decision_reasoning: Optional host hook: whether a reply carries
                a "reasoning" field. When it returns False, the rendered
                instructions' reply format and examples leave the field out.
                Without the hook (or when it fails) the field stays.
        """
        self.action_library = action_library
        self.llm_interface = llm_interface
        self.context_engine = context_engine
        self.prompt_filter = prompt_filter
        self.decision_reasoning = decision_reasoning
        self.instructions = instructions
        self.user_prompt = user_prompt
        self.prompt_name = prompt_name
        # Per session: held while a decision is made, so a fold the user asks
        # for (fold_session) never lands while a request is in flight.
        self._decision_locks: Dict[str, asyncio.Lock] = {}
        # Per session history ("<task_id>:<call_type>"): the decision
        # instructions its system prompt carries. A history keeps the ones it
        # started with until it starts anew (first call, fold, reset), as it
        # did when they were part of its first user message, so a change in
        # what renders now (the Mini Browser rule dropping after a failed
        # launch) never breaks the cached prefix of a history in progress.
        self._history_instructions: Dict[str, str] = {}

    def _filter_prompt(self, prompt: str) -> str:
        """``prompt`` through the host's prompt_filter (unchanged on failure)."""
        if self.prompt_filter is None:
            return prompt
        try:
            filtered = self.prompt_filter(prompt)
        except Exception as e:
            logger.debug(f"[ACTION] prompt filter failed: {e}")
            return prompt
        return filtered if isinstance(filtered, str) else prompt

    def _reasoning_requested(self) -> bool:
        """Whether replies carry a "reasoning" field (the host's
        decision_reasoning hook; True without it or when it fails)."""
        if self.decision_reasoning is None:
            return True
        try:
            return bool(self.decision_reasoning())
        except Exception as e:
            logger.debug(f"[ACTION] decision_reasoning hook failed: {e}")
            return True

    @profile("action_router_select_action", OperationCategory.ACTION_ROUTING)
    async def select_action_in_session(
        self,
        query: str,
        session_id: Optional[str] = None,
        reply_stream=None,
    ) -> List[Dict[str, Any]]:
        """
        The one action-selection call for a session turn.
        Supports parallel action selection - returns a list of actions.

        Args:
            query: The turn's instruction (the trigger description).
            session_id: Session ID for session-specific state lookup.
            reply_stream: The turn's ReplyStream (reply_stream.py), which
                follows the reply as the model writes it and may start
                complete actions before it ends. Decisions it started carry
                ``_started``; each decision of a streamed reply carries the
                ``_run_id`` its run uses.

        Returns:
            List[Dict[str, Any]]: List of decision payloads, each with
            ``action_name``, ``parameters``, and ``reasoning`` for execution.

        Raises:
            ValueError: If LLM returns invalid format 3 times consecutively.
        """
        async with self._decision_lock(session_id):
            return await self._select_action(query, session_id, reply_stream)

    async def fold_session(self, session_id: str, *, on_history: bool = True) -> int:
        """Fold a session's event stream now (/fold, or main gone idle).

        The same fold a request that would not fit gets (see _fold), made
        between decisions: it waits for one in flight, and the session's next
        request starts afresh from the folded stream. Unlike a budget fold it
        never drops events without a summary; a failed summary call raises.

        ``on_history``: write the summary on the session's history, which the
        provider serves from its cache while that is warm. False sends the
        standalone summary call instead: the folded events alone, at a cost
        that does not depend on any provider's cache (the idle fold, made
        when the cache may be gone).

        Returns how many tokens the stream shrank by (0: nothing to fold).
        """
        async with self._decision_lock(session_id):
            manager = get_event_stream_manager()
            if manager is None or not manager.has_stream(session_id):
                return 0
            stream = manager.get_stream_by_id(session_id)
            # The session's reasoning choice sets the input budget the fold
            # keeps half the room of; its turns run bound the same way.
            with StateSession.bind(session_id):
                system_prompt, static_prompt, history_prompt = self._fold_prompts(
                    session_id
                )
                # Only delivered events fold, and on the session path the
                # session's history holds every one of them: the summary is
                # written on it (when there is none, the standalone call is).
                history = (
                    (session_id, LLMCallType.ACTION_SELECTION, history_prompt)
                    if on_history
                    else None
                )
                # The summary call blocks: off the event loop.
                return await wait_out_rate_limit(
                    to_thread_with_usage,
                    self._fold,
                    stream,
                    system_prompt,
                    static_prompt,
                    prune=False,
                    history=history,
                )

    def foldable_share(self, session_id: str) -> float:
        """How much of the model's input budget a fold of ``session_id`` would
        collapse now: the events older than the recent tail a fold keeps, as
        a fraction of the budget. What a fold cannot shrink (the system
        prompt, the kept tail) is not counted, so the share is near zero
        right after a fold on any window."""
        manager = get_event_stream_manager()
        if manager is None or not manager.has_stream(session_id):
            return 0.0
        stream = manager.get_stream_by_id(session_id)
        with StateSession.bind(session_id):
            system_prompt, static_prompt, _ = self._fold_prompts(session_id)
            budget = self.llm_interface.input_budget()
            if budget <= 0:
                return 0.0
            keep = self._keep_tokens(stream, system_prompt, static_prompt)
            return stream.foldable_tokens(keep) / budget

    def _fold_prompts(self, session_id: str) -> Tuple[str, Optional[str], str]:
        """The prompts a fold of ``session_id`` between decisions is measured
        and written against: the system prompt its next history starts on,
        the prompt around the stream, and the system prompt the history in
        progress continues on. Caller binds the session."""
        # The prompt around the stream as the session's decisions
        # render it (the next turn's query is unknown here). A session
        # without a turn since boot has no state to render it from.
        static_prompt = None
        instructions = ""
        if get_session_or_none(session_id) is not None:
            session_state, instructions = self._decision_inputs(session_id)
            static_prompt = self._decision_prompt(session_state, "")
        # The fold starts the session's next history, which carries
        # the instructions as they render now.
        base_prompt, _ = self.context_engine.make_prompt(
            user_flags={"query": False, "expected_output": False},
            system_flags={"agent_info": True},
        )
        system_prompt = decision_system_prompt(base_prompt, instructions)
        history_prompt = decision_system_prompt(
            base_prompt,
            self._history_instructions.get(
                f"{session_id}:{LLMCallType.ACTION_SELECTION}", instructions
            ),
        )
        return system_prompt, static_prompt, history_prompt

    def _decision_lock(self, session_id: Optional[str]) -> asyncio.Lock:
        return self._decision_locks.setdefault(session_id or "", asyncio.Lock())

    def decision_instructions(self, session_id: Optional[str] = None) -> str:
        """The decision instructions of ``session_id`` as they render now:
        the instructions template with the session's <actions> list, through
        the host's prompt_filter. They end the system prompt of the session's
        action-selection calls (ContextEngine.make_decision_system_prompt)."""
        # The session's <actions> list (fixed by its type)
        compiled_actions = self.context_engine.get_compiled_actions(session_id)

        # Use static compiled list - NO RAG SEARCH
        action_candidates = self._build_candidates_from_compiled_list(
            compiled_actions, GUI_mode=False, ignore_actions=None
        )
        logger.info(
            f"ActionRouter using compiled action list: {len(action_candidates)} actions"
        )
        rendered = self.instructions.format(
            action_candidates=self._format_candidates(action_candidates)
        )
        if not self._reasoning_requested():
            rendered = without_reasoning(rendered)
        return self._filter_prompt(rendered)

    def _decision_inputs(self, session_id: Optional[str]) -> Tuple[str, str]:
        """The session state block and the decision instructions of a
        session's decision call."""
        return (
            self.context_engine.get_session_state(session_id=session_id),
            self.decision_instructions(session_id),
        )

    def _decision_prompt(
        self,
        session_state: str,
        query: str,
        event_stream: str = "",
    ) -> str:
        """The user message of a decision call; without ``event_stream``, its
        static part."""
        return self.user_prompt.format(
            session_state=session_state,
            event_stream=event_stream,
            query=query,
        )

    async def _select_action(
        self, query: str, session_id: Optional[str], reply_stream=None
    ) -> List[Dict[str, Any]]:
        """select_action_in_session, holding the session's decision lock."""
        # Build the instruction prompt for the LLM
        session_state, instructions = self._decision_inputs(session_id)

        decision_prompt_name = self.prompt_name
        static_prompt = self._decision_prompt(session_state, query)

        def render_prompt(up_to: Optional[int] = None) -> str:
            # Rendered from the CURRENT stream, so a fold made while deciding
            # (see _prompt_for_decision) is reflected in what is sent; with
            # ``up_to``, from the events the request carries.
            return self._decision_prompt(
                session_state,
                query,
                self.context_engine.get_event_stream(
                    session_id=session_id, up_to=up_to
                ),
            )

        full_prompt = render_prompt()

        max_format_retries = 3
        correction: Optional[str] = None

        for attempt in range(max_format_retries):
            decision = await self._prompt_for_decision(
                full_prompt,
                is_task=True,
                static_prompt=static_prompt,
                call_type=LLMCallType.ACTION_SELECTION,
                session_id=session_id,
                prompt_name=decision_prompt_name,
                render_prompt=render_prompt,
                instructions=instructions,
                correction=correction,
                reply_stream=reply_stream,
            )
            # The request whose reply this is, when the reply streamed.
            reply_attempt = reply_stream.current if reply_stream is not None else None

            # Parse parallel action decisions with format error detection
            actions, format_error = self._parse_parallel_action_decisions(decision)

            if format_error and reply_attempt is not None and reply_attempt.has_started:
                # Asking again would run the started actions a second time.
                logger.warning(
                    f"[REPLY STREAM] Reply ended malformed after its actions "
                    f"started ({format_error}); keeping the started actions"
                )
                decision = reply_attempt.salvage()
                actions, format_error = self._parse_parallel_action_decisions(decision)

            if format_error:
                # LLM returned wrong format - retry with feedback
                logger.warning(
                    f"[FORMAT ERROR] Attempt {attempt + 1}/{max_format_retries}: {format_error}"
                )

                if attempt < max_format_retries - 1:
                    # A session history holding the reply gets the feedback as
                    # its next turn; anything else resends the prompt with it.
                    # The correct format shown is the one this history's
                    # instructions ask for (with or without "reasoning").
                    history_instructions = self._history_instructions.get(
                        f"{session_id}:{LLMCallType.ACTION_SELECTION}", instructions
                    )
                    correction = self._format_error_feedback(
                        attempt + 1,
                        decision,
                        format_error,
                        with_reasoning=asks_for_reasoning(history_instructions),
                    )
                    continue
                else:
                    raise ValueError(
                        f"LLM output format error after {max_format_retries} attempts. "
                        f"Last error: {format_error}. Run aborted to prevent token waste."
                    )
            correction = None

            if not actions:
                # Empty action list (no format error) - return empty decision for backward compatibility
                return [
                    {
                        "action_name": "",
                        "parameters": {},
                        "reasoning": decision.get("reasoning", ""),
                        "status": decision.get("status"),
                    }
                ]

            if reply_attempt is not None:
                self._mark_stream_indices(decision)
            # Validate and filter parallel actions
            validated_actions = self._validate_parallel_actions(
                actions,
                GUI_mode=False,
                started=reply_attempt.started if reply_attempt is not None else None,
            )
            if reply_attempt is not None:
                # Each action's run carries the id its streamed row shows.
                for action in validated_actions:
                    run_id = reply_attempt.run_id_for(action.get("_stream_index"))
                    if run_id:
                        action["_run_id"] = run_id

            if validated_actions:
                action_names = [a.get("action_name") for a in validated_actions]
                logger.info(
                    f"[PARALLEL] Selected {len(validated_actions)} action(s): {action_names}"
                )
                return validated_actions

            logger.warning(
                f"No valid actions found during selection attempt {attempt + 1}"
            )

        raise ValueError("Invalid selected action returned by LLM after retries.")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _fold(
        self,
        stream,
        system_prompt: str,
        static_prompt: Optional[str],
        *,
        prune: bool = True,
        history: Optional[Tuple[str, str, str]] = None,
    ) -> int:
        """Fold ``stream``, keeping as much recent history as the budget allows.

        A fold keeps context.keep_recent_tokens of recent events, but never
        more than half of the room the model's input budget leaves after
        what a fold does not shrink: the system prompt, the prompt around
        the event stream (``static_prompt``), the running summary and the
        instructions of loaded skills and of the project. So
        every fold frees at least half of that room for new events, whatever
        the model's window. ``prune``: see EventStream.summarize_by_LLM.

        ``history``: (task_id, call_type, system prompt) of the session
        history that holds every event being folded. The summary is then
        asked for on that history, whose input the provider serves from its
        cache (_summary_on_history); without one, the standalone summary
        call is sent the folded events.

        Returns how many tokens the stream shrank by.
        """
        return stream.summarize_by_LLM(
            keep_tokens=self._keep_tokens(stream, system_prompt, static_prompt),
            prune=prune,
            summarizer=self._summary_on_history(*history) if history else None,
        )

    def _keep_tokens(
        self, stream, system_prompt: str, static_prompt: Optional[str]
    ) -> int:
        """Recent event tokens a fold of ``stream`` keeps verbatim (see _fold)."""
        from app.config import get_keep_recent_tokens

        room = (
            self.llm_interface.input_budget()
            - count_tokens(system_prompt)
            - count_tokens(static_prompt or "")
            - count_tokens(stream.head_summary or "")
            # Loaded skills' and the project's instructions: a fold keeps
            # them verbatim.
            - stream.loaded_instruction_tokens()
        )
        return min(get_keep_recent_tokens(), max(room, 0) // 2)

    def _summary_on_history(
        self, task_id: str, call_type: str, system_prompt: str
    ) -> Callable[[Any], Optional[str]]:
        """A fold's summarizer for a session whose history holds the events
        being folded: it asks for the summary as a side request on that
        history (nothing joins it) and reads the summary from the JSON reply.
        None (no history to continue, no summary in the reply) and errors
        fall back to the standalone summary call."""

        def summarize(last_event) -> Optional[str]:
            marker = last_event.compact_line()
            if len(marker) > _FOLD_MARKER_CHARS:
                marker = marker[:_FOLD_MARKER_CHARS] + " ..."
            raw = self.llm_interface.generate_side_response_with_session(
                task_id,
                call_type,
                EVENT_STREAM_SUMMARY_ON_HISTORY_PROMPT.format(last_event=marker),
                system_prompt,
                prompt_name="EVENT_STREAM_SUMMARIZATION",
                call_metadata={"request": "summary", "on": "history"},
            )
            return _summary_from_reply(raw)

        return summarize

    def _checkpoint(self, stream, task_id: str, call_type: str) -> None:
        """Tell the LLM interface how far the session history now covers the
        stream (it saves the history as of this point, so a restart can
        continue the session on the provider's cached prefix)."""
        self.llm_interface.checkpoint_session(
            task_id, call_type, stream.sync_marker(call_type) if stream else None
        )

    def _mark_sent(
        self,
        stream,
        task_id: str,
        call_type: str,
        session_id: str,
        up_to: Optional[int],
    ) -> bool:
        """After a session call: the events it carried (the stream's first
        ``up_to``) count as sent, only if the session history recorded the
        exchange. A fallback provider's answer is recorded in a history of
        its own, so they go again with this session's next request instead
        of being lost to it. Events logged while the call was in flight were
        not in it either; they stay unsent too.

        Returns whether the history recorded the exchange."""
        if not self.llm_interface.session_turn_recorded(task_id, call_type):
            logger.info(
                f"[SESSION CACHE] The history did not record this exchange for "
                f"{call_type}; its events go with the next request"
            )
            return False
        self.context_engine.mark_event_stream_synced(
            call_type, session_id=session_id, up_to=up_to
        )
        self._checkpoint(stream, task_id, call_type)
        return True

    def _redact_superseded(self, stream: Any, task_id: str, call_type: str) -> None:
        """Bring ``call_type``'s session history in line with the stream:
        observation blocks the stream collapsed since the last request are
        collapsed in the history too (LLMInterface.redact_session_history)."""
        take = getattr(stream, "take_observation_redactions", None)
        if not callable(take):
            return
        stubs = take(call_type)
        redact = getattr(self.llm_interface, "redact_session_history", None)
        if stubs and callable(redact):
            try:
                redact(task_id, call_type, stubs)
            except Exception as exc:  # the request goes out regardless
                logger.warning(
                    f"[SESSION CACHE] Could not collapse old observations: {exc}"
                )

    async def _prompt_for_decision(
        self,
        prompt: str,
        is_task: bool = False,
        static_prompt: Optional[str] = None,
        call_type: str = LLMCallType.ACTION_SELECTION,
        session_id: Optional[str] = None,
        prompt_name: Optional[str] = None,
        render_prompt: Optional[Callable[[], str]] = None,
        instructions: str = "",
        correction: Optional[str] = None,
        reply_stream=None,
    ) -> Dict[str, Any]:
        """
        Prompt the LLM for an action decision with session caching support.

        Args:
            prompt: The full prompt to send to the LLM.
            is_task: Whether this is a task-related call.
            static_prompt: Optional static portion for caching.
            call_type: Type of LLM call for cache keying.
            session_id: Optional session ID for session-specific state lookup.
            prompt_name: Identity of the named prompt, tagged onto the captured
                LLM call for per-prompt profiling.
            instructions: The decision instructions as they render now
                (decision_instructions). They end the system prompt; a session
                history in progress keeps the ones it started with.
            correction: Feedback on the previous reply, which failed (a retry).
                A session history continues with it as its next turn, after
                any new events; a full request carries it already (``prompt``
                ends with it).
            reply_stream: The turn's ReplyStream: each request streams its
                reply to a new attempt of it (the decision request only: a
                fold's summary call never streams). A reply whose actions
                already started is never asked for again: what it holds is
                the decision (ReplyAttempt.salvage).
        """
        max_retries = 3
        last_error: Optional[Exception] = None
        # Feedback given here on a failed attempt: a reply that did not parse,
        # or (stateless only) a provider error. ``correction`` is the caller's.
        attempt_feedback = ""
        # Whether this decision runs on a session history (set per attempt).
        session_path = False

        def full_request(up_to: Optional[int]) -> str:
            """The whole user message, carrying the stream's first ``up_to``
            events (rendered now, so it holds exactly the events marked sent
            after it), then any retry feedback."""
            base = prompt if render_prompt is None else render_prompt(up_to=up_to)
            return base + (correction or "") + attempt_feedback

        # One fold per decision: a fold keeps at most its keep target of what
        # the model has read (new events count against it), so a request that
        # still does not fit is carrying new events too large to send in full.
        # Those are collapsed to pointers once; if it still does not fit, that
        # is a configuration problem, not something another fold can solve.
        folded = False

        # Get current task_id for session cache (if running in a task)
        # Use session_id if provided, otherwise fall back to global state
        if session_id:
            current_task_id = session_id
        elif is_task:
            session = get_session_or_none(session_id)
            if session:
                current_task_id = session.session_id
            else:
                current_task_id = get_state().get_agent_property("current_task_id", "")
        else:
            current_task_id = ""

        history_key = f"{current_task_id}:{call_type}"

        for attempt in range(max_retries):
            # KV CACHING: System prompt is STATIC only (no dynamic content)
            # agent_info is included for all modes to provide consistent agent context
            base_prompt, _ = self.context_engine.make_prompt(
                user_flags={"query": False, "expected_output": False},
                system_flags={"agent_info": True},
            )
            # With the instructions as they render now: what a new session
            # history starts on, and what every stateless request carries.
            system_prompt = decision_system_prompt(base_prompt, instructions)

            raw_response = None
            sent_prompt = ""
            # Whether a session history recorded this attempt's exchange.
            recorded = False

            # CRITICAL: Use session-specific stream to prevent event leakage
            effective_session_id = session_id or current_task_id
            stream = None
            if current_task_id and is_task:
                event_stream_manager = get_event_stream_manager()
                if event_stream_manager:
                    stream = event_stream_manager.get_stream_by_id(effective_session_id)
            # The events this request carries: the ones in the stream now.
            # Anything logged while it is in flight (other code paths write to
            # a session's stream at any time) is left for the next request.
            point = stream.get_event_count() if stream is not None else None
            # Where this request streams its reply (None: it does not).
            reply_attempt = (
                reply_stream.begin_attempt()
                if reply_stream is not None
                and call_type == LLMCallType.ACTION_SELECTION
                else None
            )
            reply_sink = reply_attempt.sink if reply_attempt is not None else None

            try:
                # Use session cache if we're in a task context AND session is registered
                if current_task_id and is_task:
                    has_session = self.llm_interface.has_session_cache(
                        current_task_id, call_type
                    )

                    session_path = has_session
                    if has_session:
                        # Session is registered (complex task) - use session caching
                        has_synced_before = (
                            stream.has_session_sync(call_type) if stream else False
                        )

                        if has_synced_before:
                            # Observations the history was sent that a newer
                            # one superseded since: the history gets the same
                            # stubs the stream already shows.
                            self._redact_superseded(stream, current_task_id, call_type)
                            # We've made calls before - send only delta events
                            # CRITICAL: Pass session_id to get delta from the correct stream
                            delta_events, has_delta = (
                                self.context_engine.get_event_stream_delta(
                                    call_type,
                                    session_id=effective_session_id,
                                    up_to=point,
                                )
                            )
                            # The history continues on the instructions it
                            # started with (after a restart: the ones that
                            # render now, kept from here on).
                            history_prompt = decision_system_prompt(
                                base_prompt,
                                self._history_instructions.setdefault(
                                    history_key, sys.intern(instructions)
                                ),
                            )
                            request_kind = "delta"
                            if attempt_feedback or correction:
                                # A retry: the history holds the failed reply,
                                # so the feedback is its next turn (after any
                                # new events) instead of a whole new prompt.
                                feedback = (attempt_feedback or correction).lstrip("\n")
                                delta_events = (
                                    f"{delta_events}\n\n{feedback}"
                                    if has_delta
                                    else feedback
                                )
                                has_delta = True
                                request_kind = "correction"
                            if not has_delta:
                                # Nothing logged since the last request: the
                                # history still holds everything, so the turn
                                # says so (a reset would resend it all uncached).
                                delta_events = NO_NEW_EVENTS_PROMPT

                            if (
                                not folded
                                and render_prompt is not None
                                and not self.llm_interface.fits_context(
                                    current_task_id,
                                    call_type,
                                    history_prompt,
                                    delta_events,
                                )
                            ):
                                # The next request would exceed the budget: fold the
                                # stream now and start a fresh session from it.
                                logger.info(
                                    f"[SESSION CACHE] Next request exceeds the context "
                                    f"budget; folding the event stream for {call_type}"
                                )
                                # The history in progress holds every event
                                # being folded: the summary is written on it.
                                # The summary call blocks: off the event loop.
                                await wait_out_rate_limit(
                                    to_thread_with_usage,
                                    self._fold,
                                    stream,
                                    system_prompt,
                                    static_prompt,
                                    history=(
                                        current_task_id,
                                        call_type,
                                        history_prompt,
                                    ),
                                )
                                folded = True
                                # The fold reshaped the tail; the new history
                                # carries what it holds now.
                                point = stream.get_event_count()
                                self.context_engine.reset_event_stream_sync(
                                    call_type,
                                    session_id=effective_session_id,
                                    reason="fold",
                                )
                                has_synced_before = False
                            else:
                                # Send only the new events
                                logger.info(
                                    f"[SESSION CACHE] Sending delta events for {call_type}"
                                )
                                with (
                                    streaming_to(reply_sink),
                                    response_schema(DECISION_SCHEMA),
                                ):
                                    raw_response = await wait_out_rate_limit(
                                        self.llm_interface.generate_response_with_session_async,
                                        task_id=current_task_id,
                                        call_type=call_type,
                                        user_prompt=delta_events,
                                        system_prompt_for_new_session=history_prompt,
                                        prompt_name=prompt_name,
                                        call_metadata={"request": request_kind},
                                    )
                                sent_prompt = delta_events
                                recorded = self._mark_sent(
                                    stream,
                                    current_task_id,
                                    call_type,
                                    effective_session_id,
                                    point,
                                )

                        if not has_synced_before:
                            # First call with session - send full prompt to establish session.
                            # Also reached after the stream folds (the fold clears the
                            # sync point); any accumulated turns are stale by then.
                            reason = (
                                stream.unsynced_reason(call_type)
                                if stream
                                else "unknown"
                            )
                            self.llm_interface.reset_session_history(
                                current_task_id, call_type
                            )
                            # The new history starts on the instructions as
                            # they render now and keeps them.
                            self._history_instructions[history_key] = sys.intern(
                                instructions
                            )
                            logger.info(
                                f"[SESSION CACHE] Creating new session for {call_type} ({reason})"
                            )
                            metadata = {"request": "full", "reason": reason}
                            if attempt_feedback or correction:
                                # A retry whose failed reply the history does
                                # not hold: the prompt ends with the feedback.
                                metadata["feedback"] = True
                            sent_prompt = full_request(point)
                            with (
                                streaming_to(reply_sink),
                                response_schema(DECISION_SCHEMA),
                            ):
                                raw_response = await wait_out_rate_limit(
                                    self.llm_interface.generate_response_with_session_async,
                                    task_id=current_task_id,
                                    call_type=call_type,
                                    user_prompt=sent_prompt,
                                    system_prompt_for_new_session=system_prompt,
                                    prompt_name=prompt_name,
                                    call_metadata=metadata,
                                )
                            recorded = self._mark_sent(
                                stream,
                                current_task_id,
                                call_type,
                                effective_session_id,
                                point,
                            )
                    else:
                        # No session registered (simple task) - use prefix cache / regular response
                        sent_prompt = full_request(point)
                        with streaming_to(reply_sink), response_schema(DECISION_SCHEMA):
                            raw_response = await wait_out_rate_limit(
                                self.llm_interface.generate_response_async,
                                system_prompt,
                                sent_prompt,
                                prompt_name=prompt_name,
                                usage_key=f"{current_task_id}:{call_type}",
                                call_metadata={"request": "stateless"},
                            )
                        # The prompt carried the stream's first ``point``
                        # events; a later fold may collapse any of them now.
                        if stream is not None:
                            stream.mark_delivered(point)
                else:
                    # Not in task context - use regular response
                    sent_prompt = full_request(None)
                    with streaming_to(reply_sink), response_schema(DECISION_SCHEMA):
                        raw_response = await wait_out_rate_limit(
                            self.llm_interface.generate_response_async,
                            system_prompt,
                            sent_prompt,
                            prompt_name=prompt_name,
                        )

                # Validate response before parsing
                if not raw_response or (
                    isinstance(raw_response, str) and not raw_response.strip()
                ):
                    logger.error(
                        f"[ACTION ROUTER] LLM returned empty response on attempt {attempt + 1}. "
                        f"System prompt length: {len(system_prompt)}, User prompt length: {len(sent_prompt)}"
                    )

                decision, parse_error = self._parse_action_decision(raw_response)
                if (
                    decision is None
                    and reply_attempt is not None
                    and reply_attempt.has_started
                ):
                    # Asking again would run the started actions a second time.
                    logger.warning(
                        f"[REPLY STREAM] Reply did not parse after its actions "
                        f"started ({parse_error}); keeping the started actions"
                    )
                    decision, parse_error = reply_attempt.salvage(), None
                if session_path and stream is not None:
                    # The reply the history now ends with, which the next
                    # delta refers to instead of repeating what it holds.
                    stream.set_reply_in_history(
                        call_type, decision if recorded else None
                    )
                if decision is not None:
                    decision.setdefault("parameters", {})
                    decision["parameters"] = self._ensure_parameters(
                        decision.get("parameters")
                    )
                    return decision

                feedback_error = parse_error or "unknown parsing error"
                last_error = ValueError(
                    f"Unable to parse action decision on attempt {attempt + 1}: {feedback_error}"
                )
                logger.warning(
                    f"Failed to parse LLM decision on attempt {attempt + 1}: "
                    f"{raw_response} | error={feedback_error}"
                )
                if (
                    isinstance(raw_response, LLMReply)
                    and raw_response.cut_off
                    and stream is not None
                ):
                    # The next attempt's request carries the warning.
                    stream.log(
                        "warning",
                        "Your previous reply was cut off: it reached the output "
                        "limit before it finished, so none of it was used. Keep "
                        "each reply small: split large content across several "
                        "actions, e.g. write a long file one section at a time.",
                        event_type=EventType.INTERNAL,
                    )
                # A session history holding the reply gets the feedback as its
                # next turn; anything else resends the prompt with it.
                attempt_feedback = self._parse_error_feedback(
                    attempt + 1, raw_response, feedback_error
                )
            except LLMContextOverflowError:
                # The request could not fit (pre-flight, or the provider said so).
                # Fold once and retry with a prompt rendered from the folded stream.
                if render_prompt is None or not (current_task_id and is_task):
                    raise
                stream = get_event_stream_manager().get_stream_by_id(
                    session_id or current_task_id
                )
                if stream is None:
                    raise
                if not folded:
                    logger.warning(
                        f"[SESSION CACHE] Request exceeded the context budget; folding "
                        f"the event stream and retrying once for {call_type}"
                    )
                    # The summary call blocks: off the event loop.
                    await wait_out_rate_limit(
                        to_thread_with_usage,
                        self._fold,
                        stream,
                        system_prompt,
                        static_prompt,
                    )
                    folded = True
                elif not stream.collapse_undelivered_oversize():
                    # Folded, and the new events have nothing left to shrink.
                    raise
                # The next attempt renders the folded stream afresh.
                self.llm_interface.reset_session_history(current_task_id, call_type)
                self.context_engine.reset_event_stream_sync(
                    call_type,
                    session_id=session_id or current_task_id,
                    reason="overflow",
                )
                continue
            except LLMConsecutiveFailureError:
                if reply_attempt is not None and reply_attempt.has_started:
                    # The reply broke off after its actions started: they are
                    # the decision (the next request meets the failure latch).
                    logger.warning(
                        "[REPLY STREAM] Provider failed after the reply's actions "
                        "started; keeping the started actions"
                    )
                    return reply_attempt.salvage()
                # Fatal: LLM is in a broken state - re-raise immediately, do not retry
                raise
            except RuntimeError as e:
                if reply_attempt is not None and reply_attempt.has_started:
                    # Asking again would run the started actions a second time.
                    logger.warning(
                        f"[REPLY STREAM] Provider error after the reply's actions "
                        f"started ({e}); keeping the started actions"
                    )
                    return reply_attempt.salvage()
                # LLM provider error (empty response, API error, auth failure, etc.)
                # — a recognized, user-actionable failure, not a code bug. The
                # attempt-number bookkeeping stays in the log only; the
                # user-facing message (ClassifiedError.info.message) stays
                # short and skips it.
                error_msg = str(e)
                logger.error(
                    f"[ACTION ROUTER] LLM provider error on attempt {attempt + 1}: {error_msg}"
                )
                last_error = ClassifiedError(
                    ErrorInfo(
                        category=ErrorCategory.UNKNOWN,
                        code="ACTION_DECISION_FAILED",
                        title="Action decision failed",
                        message=(
                            f"{error_msg.rstrip('.')}. Check LLM configuration, "
                            f"API credentials, and service availability."
                        ),
                    )
                )
                # After 3 attempts, give up
                if attempt >= max_retries - 1:
                    raise last_error
                # The model produced nothing to correct: a session history
                # sends the same request again. A stateless retry carries a
                # note about the failure in the prompt.
                if not session_path:
                    attempt_feedback = self._parse_error_feedback(
                        attempt + 1,
                        f"[LLM ERROR] {error_msg}",
                        "LLM provider failed - retrying",
                    )
            except Exception as e:
                if reply_attempt is not None and reply_attempt.has_started:
                    logger.warning(
                        f"[REPLY STREAM] Error after the reply's actions started "
                        f"({e}); keeping the started actions"
                    )
                    return reply_attempt.salvage()
                # Unexpected error
                logger.error(
                    f"[ACTION ROUTER] Unexpected error on attempt {attempt + 1}: {e}",
                    exc_info=True,
                )
                last_error = RuntimeError(
                    f"Unexpected error in action selection on attempt {attempt + 1}: {e}"
                )
                if attempt >= max_retries - 1:
                    raise last_error
                if not session_path:
                    attempt_feedback = self._parse_error_feedback(
                        attempt + 1,
                        f"[ERROR] {str(e)}",
                        "An unexpected error occurred - retrying",
                    )

        if last_error:
            raise last_error
        raise ValueError("Unable to parse LLM decision")

    def _parse_action_decision(
        self, raw: str
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        # Check for empty or None response from LLM
        if not raw or (isinstance(raw, str) and not raw.strip()):
            logger.error("LLM returned empty response")
            return (
                None,
                "LLM returned an empty response. This may indicate an API error or the model failed to generate output.",
            )

        # Normalize Windows/encoding artifacts (BOM, CRLF, etc.)
        # This handles Windows CRLF line endings and encoding issues
        normalized = raw

        # Remove BOM if present (Windows encoding artifact)
        if normalized.startswith("\ufeff"):
            normalized = normalized[1:]

        # Normalize line endings to LF (convert CRLF to LF)
        normalized = normalized.replace("\r\n", "\n")

        # Remove any remaining carriage returns
        normalized = normalized.replace("\r", "")

        # Strip all leading/trailing whitespace
        normalized = normalized.strip()

        if not normalized:
            logger.error(
                f"Response was empty after normalization. Original: {repr(raw)}"
            )
            return (
                None,
                "LLM response was empty or only contained whitespace after normalization.",
            )

        try:
            parsed = json.loads(normalized)
        except json.JSONDecodeError as json_error:
            try:
                parsed = ast.literal_eval(normalized)
            except Exception as eval_error:
                # Models wrap the object in a code fence, or begin a tool
                # call in their own format and then write the decision; the
                # object is the decision then, taken without a retry.
                found = _decision_object(normalized)
                if found is None:
                    logger.error(f"Unable to parse action decision: {repr(normalized)}")
                    return (
                        None,
                        f"json error: {json_error}; literal_eval error: {eval_error}",
                    )
                start, end, parsed = found
                # Text written to be read outside the object (an answer, a
                # corrected second decision) would be lost without a word,
                # so the reply is asked for again.
                stray = stray_before(normalized[:start]) or stray_after(
                    normalized[end:]
                )
                if stray:
                    logger.warning(
                        f"Decision reply has text outside its JSON object: {stray[:300]!r}"
                    )
                    return None, STRAY_TEXT_ERROR

        if not isinstance(parsed, dict):
            logger.error(f"Parsed action decision is not a dict: {repr(normalized)}")
            return None, "parsed value is not a dictionary"

        return parsed, None

    def _parse_error_feedback(
        self,
        attempt: int,
        raw_response: str,
        error_message: str,
    ) -> str:
        """The feedback a retry gives on a reply that did not parse; a full
        prompt ends with it, a session history gets it as its next turn."""
        return (
            f"\n\nPrevious attempt {attempt} failed to parse because: {error_message}. "
            "Review your last reply above (shown in the RAW RESPONSE section) and return a corrected response. "
            "You must return ONLY a JSON object with action_name and parameters fields. "
            "Do not include any additional commentary, code fences, or explanatory text.\n\n"
            "RAW RESPONSE:\n"
            f"{raw_response}\n"
            "--- End of RAW RESPONSE ---\n"
            "Respond now with the corrected JSON object."
        )

    def _format_error_feedback(
        self,
        attempt: int,
        decision: Dict[str, Any],
        format_error: str,
        *,
        with_reasoning: bool = True,
    ) -> str:
        """
        Format error feedback to help the LLM correct its output; a full
        prompt ends with it, a session history gets it as its next turn.

        Args:
            attempt: Current attempt number.
            decision: The parsed decision that had format issues.
            format_error: Detailed error message explaining what was wrong.
            with_reasoning: Whether the correct format shown includes the
                "reasoning" field (as the history's instructions ask).

        Returns:
            The feedback block.
        """
        try:
            raw_response = json.dumps(decision, indent=2, ensure_ascii=False)
        except Exception:
            raw_response = str(decision)

        reasoning_line = (
            '  "reasoning": "<your reasoning here>",\n' if with_reasoning else ""
        )
        return (
            f"\n\n{'=' * 60}\n"
            f"⚠️ OUTPUT FORMAT ERROR (Attempt {attempt}/3)\n"
            f"{'=' * 60}\n\n"
            f"{format_error}\n\n"
            f"YOUR INCORRECT RESPONSE:\n"
            f"```json\n{raw_response}\n```\n\n"
            f"CORRECT FORMAT REQUIRED:\n"
            f"```json\n"
            f"{{\n"
            f"{reasoning_line}"
            f'  "status": "<what this step does, for the user>",\n'
            f'  "actions": [\n'
            f"    {{\n"
            f'      "action_name": "<action from available actions>",\n'
            f'      "description": "<what this action does, for the user>",\n'
            f'      "parameters": {{\n'
            f'        "<param_name>": <value>\n'
            f"      }}\n"
            f"    }}\n"
            f"  ]\n"
            f"}}\n"
            f"```\n\n"
            f"⚠️ This is attempt {attempt} of 3. If you fail again, the task will be ABORTED.\n"
            f"Return ONLY the corrected JSON object with the exact format shown above.\n"
            f"{'=' * 60}\n"
        )

    def _format_candidates(self, candidates: List[Dict[str, Any]]) -> str:
        """Format action candidates with compact schema for reduced prompt size.

        Delegates to ``agent_core.core.action_framework.format_action_candidates``
        so the format stays in sync with the sub-agent prompt builder.
        """
        from agent_core.core.action_framework import format_action_candidates

        return format_action_candidates(candidates)

    def _format_action_names(self, names: List[str]) -> str:
        if not names:
            return "[]"
        return json.dumps(names, indent=2, ensure_ascii=False)

    def _format_event_stream(self, event_stream: str | list | dict | None) -> str:
        if not event_stream:
            return "No prior events available."
        if isinstance(event_stream, (list, dict)):
            return json.dumps(event_stream, indent=2, ensure_ascii=False)
        return str(event_stream)

    def _ensure_parameters(self, parameters: Any) -> Dict[str, Any]:
        if isinstance(parameters, dict):
            return parameters
        return {}

    def _parse_parallel_action_decisions(
        self, decision: Dict[str, Any]
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """
        Parse LLM response for parallel action format.

        Expected format: {"reasoning": "...", "status": "...", "actions": [{"action_name": "...", "description": "...", "parameters": {...}}, ...]}

        Each action carries the reply's reasoning and its status line (what
        the chat shows while the step runs; optional, never a format error),
        and keeps its own "description" (its line in the chat; optional too).

        Returns:
            Tuple of (actions_list, format_error_message).
            If format_error_message is not None, the LLM response was in wrong format.
        """
        if decision is None:
            return [], "Response is empty or null"

        reasoning = decision.get("reasoning", "")
        status = decision.get("status")

        # Detect common format errors and provide helpful feedback
        format_error = self._detect_format_error(decision)
        if format_error:
            return [], format_error

        # Parse "actions" array format
        if "actions" in decision and isinstance(decision["actions"], list):
            actions = []
            for idx, action in enumerate(decision["actions"]):
                if isinstance(action, dict):
                    # Check for wrong key names within action items
                    action_error = self._detect_action_item_error(action, idx)
                    if action_error:
                        return [], action_error

                    if action.get("action_name"):
                        action["reasoning"] = reasoning
                        action["status"] = status
                        action["parameters"] = self._ensure_parameters(
                            action.get("parameters")
                        )
                        actions.append(action)

            if not actions:
                return [], (
                    "The 'actions' array is empty or contains no valid action items. "
                    "Each action item must have an 'action_name' field."
                )
            return actions, None

        return [], "Response is missing the required 'actions' array"

    def _detect_format_error(self, decision: Dict[str, Any]) -> Optional[str]:
        """
        Detect common LLM output format errors and return a helpful error message.

        Returns:
            Error message if format is wrong, None if format looks correct.
        """
        # The examples below show only the "actions" shape; the full format
        # (with or without "reasoning") follows in _format_error_feedback.
        # Check for "response" key - LLM trying to respond conversationally
        if "response" in decision and "actions" not in decision:
            return (
                "WRONG FORMAT: You returned a 'response' key instead of the required format. "
                "Do NOT respond conversationally. You MUST return a JSON object with an 'actions' array. "
                'Example: {"actions": [{"action_name": "send_message", "parameters": {"message": "..."}}]}'
            )

        # Check for "action" key instead of "actions" array
        if "action" in decision and "actions" not in decision:
            action_value = decision.get("action", "")
            args_value = decision.get("args", decision.get("parameters", {}))
            return (
                f"WRONG FORMAT: You used 'action' key instead of 'actions' array. "
                f"The correct format uses 'actions' (plural) as an array. "
                f'Correct your response to: {{"actions": [{{"action_name": "{action_value}", "parameters": {args_value}}}]}}'
            )

        # Check for "args" at top level (wrong structure)
        if "args" in decision and "actions" not in decision:
            return (
                "WRONG FORMAT: You used 'args' at the top level. "
                'The correct format is: {"actions": [{"action_name": "...", "parameters": {...}}]}. '
                "'parameters' should be inside each action item, not at the top level."
            )

        # Check for "message" at top level (trying to send message without proper format)
        if "message" in decision and "actions" not in decision:
            msg = decision.get("message", "")
            return (
                f"WRONG FORMAT: You tried to send a message directly. "
                f'Use the proper action format: {{"actions": [{{"action_name": "send_message", "parameters": {{"message": "{msg[:50]}..."}}}}]}}'
            )

        # Check if actions exists but is not a list
        if "actions" in decision and not isinstance(decision["actions"], list):
            return (
                "WRONG FORMAT: 'actions' must be an array/list, not a single object. "
                'Even for a single action, wrap it in an array: {"actions": [{...}]}'
            )

        return None

    def _detect_action_item_error(
        self, action: Dict[str, Any], idx: int
    ) -> Optional[str]:
        """
        Detect format errors within an action item.

        Returns:
            Error message if format is wrong, None if format looks correct.
        """
        # Check for "action" instead of "action_name"
        if "action" in action and "action_name" not in action:
            action_value = action.get("action", "")
            return (
                f"WRONG FORMAT in action item {idx}: You used 'action' instead of 'action_name'. "
                f'The correct key is \'action_name\'. Example: {{"action_name": "{action_value}", "parameters": {{...}}}}'
            )

        # Check for "args" instead of "parameters"
        if "args" in action and "parameters" not in action:
            return (
                f"WRONG FORMAT in action item {idx}: You used 'args' instead of 'parameters'. "
                f'The correct key is \'parameters\'. Example: {{"action_name": "...", "parameters": {{...}}}}'
            )

        # Check for "name" instead of "action_name"
        if "name" in action and "action_name" not in action:
            name_value = action.get("name", "")
            return (
                f"WRONG FORMAT in action item {idx}: You used 'name' instead of 'action_name'. "
                f'The correct key is \'action_name\'. Example: {{"action_name": "{name_value}", "parameters": {{...}}}}'
            )

        return None

    def early_start_kind(self, action: Dict[str, Any]) -> str:
        """How a complete action of a streaming reply may start before the
        reply ends (ReplyStream): "run" when it exists, is visible, and may
        run alongside others; "block" when it must run alone (nothing after
        it starts early, so the reply's end decides as without streaming);
        "hold" when it waits for the reply's end (unknown or hidden)."""
        action_name = action.get("action_name") or ""
        act = self.action_library.retrieve_action(action_name) if action_name else None
        if act is None or not _is_visible_in_mode(act, False):
            return "hold"
        if not getattr(act, "parallelizable", True):
            return "block"
        return "run"

    @staticmethod
    def _mark_stream_indices(decision: Dict[str, Any]) -> None:
        """Number the reply's action objects as its stream did (the n-th
        object of the "actions" array), so each parsed action finds the run
        id and early start of its streamed object."""
        items = decision.get("actions") if isinstance(decision, dict) else None
        if not isinstance(items, list):
            return
        ordinal = 0
        for item in items:
            if isinstance(item, dict):
                item.setdefault("_stream_index", ordinal)
                ordinal += 1

    def _validate_streamed_actions(
        self,
        actions: List[Dict[str, Any]],
        GUI_mode: bool,
        started: Dict[int, Any],
    ) -> List[Dict[str, Any]]:
        """_validate_parallel_actions for a reply some of whose actions
        started while it streamed (``started``: their stream indices).

        Those already run, so they are kept (``_started``) and the batch is
        validated around them: an unknown or hidden action is marked as an
        error, and a non-parallelizable one cannot run alongside the started
        ones, so it is dropped with an error saying so.
        """
        actions = actions[:20]
        running = [a for a in actions if a.get("_stream_index") in started]
        running_names = ", ".join(a.get("action_name", "") for a in running)
        drop_end_turn = any(
            a.get("action_name")
            in ("send_telegram_bot_message", "send_telegram_text_message")
            for a in actions
        )
        validated: List[Dict[str, Any]] = []
        dropped: List[Dict[str, Any]] = []
        for action in actions:
            if action.get("_stream_index") in started:
                action["_started"] = True
                validated.append(action)
                continue
            action_name = action.get("action_name", "")
            if not action_name or (drop_end_turn and action_name == "end_turn"):
                continue
            act = self.action_library.retrieve_action(action_name)
            if not act or not _is_visible_in_mode(act, GUI_mode):
                dropped_action = action.copy()
                dropped_action["_error"] = (
                    f"Action '{action_name}' not found or not visible in current mode"
                )
                dropped.append(dropped_action)
                continue
            if not getattr(act, "parallelizable", True):
                logger.warning(
                    f"[PARALLEL] Non-parallelizable '{action_name}' after actions "
                    f"that already started ({running_names}); dropping it"
                )
                dropped_action = action.copy()
                dropped_action["_error"] = (
                    f"Action dropped: '{action_name}' cannot run in parallel, and "
                    f"{running_names} had already started while your reply was "
                    f"being written, so '{action_name}' did not run. Nothing about "
                    "it failed: re-issue it ALONE in your next turn, after "
                    "re-reading any state those actions just changed."
                )
                dropped.append(dropped_action)
                continue
            validated.append(action)
        return validated + dropped

    def _validate_parallel_actions(
        self,
        actions: List[Dict[str, Any]],
        GUI_mode: bool,
        started: Optional[Dict[int, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Validate and filter parallel actions.

        Rules:
        - Max 20 actions per batch
        - A non-parallelizable action (action.parallelizable=False) in a batch
          with others is dropped with an error and the others run; a batch of
          only non-parallelizable actions runs its first one
        - Validate each action exists and is visible in current mode

        Args:
            actions: List of parsed action decisions.
            GUI_mode: Whether in GUI mode.
            started: Stream indices of the actions the reply started while
                it streamed (_validate_streamed_actions); None or empty when
                none did.

        Returns:
            Validated list of actions, then the dropped ones with their errors.
        """
        if not actions:
            return []
        if started:
            return self._validate_streamed_actions(actions, GUI_mode, started)

        # Cap at 20 actions
        actions = actions[:20]

        # A standalone end_turn is non-parallelizable and otherwise wins
        # over the reply, discarding it. Telegram auto-replies end the run
        # on successful delivery themselves. Never let a redundant stop
        # suppress the send (including when the LLM puts end_turn first).
        if any(
            a.get("action_name")
            in ("send_telegram_bot_message", "send_telegram_text_message")
            for a in actions
        ):
            actions = [a for a in actions if a.get("action_name") != "end_turn"]

        dropped_actions = []

        # A chain (actions of one chain group, optionally closed by a tail
        # action like sub_task_end) runs in order in this turn instead of
        # being cut to its first action.
        chain = _chain_of(actions, self.action_library.retrieve_action)
        if chain is not None:
            actions, overflow = chain
            for action_dict in overflow:
                dropped_action = action_dict.copy()
                dropped_action["_error"] = CHAIN_OVERFLOW_ERROR.format(
                    limit=MAX_CHAIN_ACTIONS
                )
                dropped_actions.append(dropped_action)

        # Outside a chain, a non-parallelizable action runs alone. In a batch
        # with others, as in _validate_streamed_actions, the others run and it
        # is dropped with an error telling the agent to re-issue it alone once
        # it has their results: an action that ends the run (sub_task_end)
        # never ends it before the work sent with it has run. Only a batch of
        # non-parallelizable actions alone runs its first one.
        def _parallelizable(action_dict):
            name = action_dict.get("action_name", "")
            act = self.action_library.retrieve_action(name) if name else None
            return act is None or getattr(act, "parallelizable", True)

        waiting = (
            [] if chain is not None else [a for a in actions if not _parallelizable(a)]
        )
        if waiting and len(actions) > 1:
            others = [a for a in actions if _parallelizable(a)]
            if others:
                ran = ", ".join(a.get("action_name", "") for a in others)
                for action_dict in waiting:
                    name = action_dict.get("action_name")
                    logger.warning(
                        f"[PARALLEL] Non-parallelizable '{name}' in a batch with "
                        f"{ran}; running those and dropping it"
                    )
                    dropped_action = action_dict.copy()
                    dropped_action["_error"] = (
                        f"Action dropped: '{name}' cannot run in parallel, so it "
                        f"did not run while {ran} ran. Nothing about it failed: "
                        "re-issue it ALONE in your next turn, after reading "
                        "their results." + CHAIN_HINT
                    )
                    dropped_actions.append(dropped_action)
                actions = others
            else:
                non_parallel_name = waiting[0].get("action_name")
                logger.warning(
                    f"[PARALLEL] Batch of {len(actions)} non-parallelizable "
                    f"actions. Running only: {non_parallel_name}"
                )
                for action_dict in waiting[1:]:
                    dropped_action = action_dict.copy()
                    dropped_action["_error"] = (
                        f"Action dropped: '{non_parallel_name}' cannot run in "
                        f"parallel, so it ran ALONE and the other "
                        f"{len(waiting) - 1} action(s) in this batch did not "
                        "run. Nothing about them failed: re-issue them, ONE "
                        "non-parallelizable action per turn, after re-reading "
                        f"any state the '{non_parallel_name}' call just "
                        "changed. Do not re-send the same multi-action batch: "
                        "it will be cut the same way." + CHAIN_HINT
                    )
                    dropped_actions.append(dropped_action)
                actions = waiting[:1]

        # Validate each action exists and is visible
        validated = []
        for action in actions:
            action_name = action.get("action_name", "")
            if not action_name:
                continue
            act = self.action_library.retrieve_action(action_name)
            if act and _is_visible_in_mode(act, GUI_mode):
                validated.append(action)
            else:
                # Mark as error instead of silently dropping
                dropped_action = action.copy()
                dropped_action["_error"] = (
                    f"Action '{action_name}' not found or not visible in current mode"
                )
                dropped_actions.append(dropped_action)
                logger.warning(
                    f"[PARALLEL] Action '{action_name}' not found or not visible, marking as error"
                )

        # Append dropped actions with error status so they get logged
        validated.extend(dropped_actions)

        return validated

    def _build_candidates_from_compiled_list(
        self,
        compiled_actions: List[str],
        GUI_mode: bool,
        ignore_actions: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Build action candidate list from pre-compiled action names.
        """
        ignore_actions = ignore_actions or []
        candidates = []

        for name in compiled_actions:
            if name in ignore_actions:
                continue

            act = self.action_library.retrieve_action(name)
            if not act:
                continue

            if not _is_visible_in_mode(act, GUI_mode):
                continue

            candidates.append(
                {
                    "name": act.name,
                    "description": act.description,
                    "type": act.action_type,
                    "input_schema": act.input_schema,
                    "output_schema": act.output_schema,
                }
            )

        return candidates
