# -*- coding: utf-8 -*-
"""
app.usage.task_attribution

Shared helper for attributing LLM/VLM usage to the session the call was made
for.

Called from the `_report_usage` hooks in both `app.llm.interface` and
`app.vlm_interface`. It bumps cumulative token counters on that Session
object and emits a `TASK_TOKEN_UPDATE` UI event so the browser can tick its
display while the run progresses.
"""

from __future__ import annotations

from agent_core.core.hooks.types import UsageEventData


def attribute_usage_to_current_task(event: UsageEventData) -> None:
    """Bump per-session token counters and emit a UI tick.

    The session is the one the call's context is bound to
    (StateSession.bind: each session's loop, and titling); sub-agents and
    background tasks inherit their spawner's binding, and LLM worker threads
    inherit the caller's. Not the global STATE mirror, which holds the most
    recent turn's session: another chat's while chats run at once.

    Best-effort: any failure here is swallowed so that token tracking can
    never break an in-flight LLM/VLM call. A call made for no session is not
    attributed.
    """
    try:
        from agent_core.core.state.session import StateSession
        from app.state.agent_state import STATE
        from app.logger import logger

        bound = StateSession.bound()
        session = bound.current_session if bound is not None else None
        if session is None:
            logger.debug(
                f"[TOKEN_ATTR] skipped: the call was made for no session "
                f"(event: in={event.input_tokens} out={event.output_tokens} cached={event.cached_tokens})"
            )
            return

        session.input_tokens = (session.input_tokens or 0) + int(
            event.input_tokens or 0
        )
        session.output_tokens = (session.output_tokens or 0) + int(
            event.output_tokens or 0
        )
        session.cache_tokens = (session.cache_tokens or 0) + int(
            event.cached_tokens or 0
        )

        # Cumulative session totals — survive reset_run_counters(), which
        # clears the per-run counters above at the start of every run.
        session.total_input_tokens = (session.total_input_tokens or 0) + int(
            event.input_tokens or 0
        )
        session.total_output_tokens = (session.total_output_tokens or 0) + int(
            event.output_tokens or 0
        )
        session.total_cache_tokens = (session.total_cache_tokens or 0) + int(
            event.cached_tokens or 0
        )

        logger.info(
            f"[TOKEN_ATTR] session={session.id} +in={event.input_tokens} "
            f"+out={event.output_tokens} +cached={event.cached_tokens} "
            f"-> run: in={session.input_tokens} out={session.output_tokens} "
            f"cache={session.cache_tokens} "
            f"| session: in={session.total_input_tokens} "
            f"out={session.total_output_tokens} cache={session.total_cache_tokens}"
        )

        bus = STATE.event_bus
        if bus is None:
            logger.warning(
                f"[TOKEN_ATTR] session={session.id} counters bumped but no event_bus "
                f"on STATE (UI will not update until next broadcast)"
            )
            return

        from app.ui_layer.events import UIEvent, UIEventType

        bus.emit(
            UIEvent(
                type=UIEventType.TASK_TOKEN_UPDATE,
                data={
                    "task_id": session.id,
                    "input_tokens": session.input_tokens,
                    "output_tokens": session.output_tokens,
                    "cache_tokens": session.cache_tokens,
                },
                task_id=session.id,
            )
        )
    except Exception as e:
        try:
            from app.logger import logger

            logger.warning(f"[TOKEN_ATTR] attribution failed: {e}", exc_info=True)
        except Exception:
            pass
