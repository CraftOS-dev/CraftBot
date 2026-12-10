# -*- coding: utf-8 -*-
"""
app.triggers.sources

Typed trigger sources and dedup-key builders.
"""

from __future__ import annotations

from enum import Enum


class TriggerSource(str, Enum):
    """Typed origin of a trigger. Stored in the ``triggers.source`` column.

    Every producer states its origin once, at emit time, instead of handlers
    string-matching payload fields across files.
    """

    # User input
    USER_MESSAGE = "user_message"
    # Scheduler
    SCHEDULED = "scheduled"
    SCHEDULED_ONCE = "scheduled_once"
    SCHEDULED_IMMEDIATE = "scheduled_immediate"
    # Run lifecycle
    RUN_CONTINUATION = "run_continuation"
    # A background task the session started ended or told the agent
    # something (agent_core/core/impl/action/background.py). Continues the
    # session's run when one is open (it waits for the task), starts one
    # when the session is idle.
    BACKGROUND_TASK = "background_task"
    RESTART_NOTICE = "restart_notice"
    LIMIT_REACHED = "limit_reached"
    # Background workflows (all land in the main session)
    MEMORY = "memory"
    CRON_JOB = "cron_job"
    PROACTIVE_HEARTBEAT = "proactive_heartbeat"
    PROACTIVE_PLANNER = "proactive_planner"
    ONBOARDING = "onboarding"
    SKILL_WORKFLOW = "skill_workflow"
    # Agent App (land in the project's session)
    AGENT_APP_DEV = "agent_app_dev"
    AGENT_APP_CRASH_FIX = "agent_app_crash_fix"
    AGENT_APP_IMPORT = "agent_app_import"
    # Lands in the ORIGIN session (the chat that ran agent_app_scaffold):
    # tells that agent the wizard finalized and which project resulted, so
    # later references ("add data to it") resolve without asking the user.
    AGENT_APP_CREATED = "agent_app_created"
    # An Agent App app fired a declared trigger at the agent (spec
    # TRIGGERS-PLAN): a validated agent_requests row exists and the bridge's
    # capability/consent/era gates all passed. Lands in the project's session.
    AGENT_APP_APP_REQUEST = "agent_app_app_request"
    FRAMEWORK_WORKFLOW = "framework_workflow"
    FRAMEWORK_TASK = "framework_task"
    # Catch-all for producers not yet migrated to TriggerService.
    LEGACY = "legacy"


# Dedup keys exist for work whose identity predates the trigger (a schedule
# occurrence) where a crash retry could mint a duplicate.


def scheduled_dedup_key(schedule_id: str, fire_target: float) -> str:
    """Dedup key for one fire of a recurring schedule.

    Bucketed to the scheduled minute: re-emitting the *same* fire (crash
    retry) dedups, while the next legitimate occurrence (a different
    minute) does not.
    """
    return f"scheduled:{schedule_id}:{int(fire_target // 60)}"


def scheduled_once_dedup_key(schedule_id: str) -> str:
    """Dedup key for a one-time scheduled task — one fire, ever, per id."""
    return f"scheduled-once:{schedule_id}"
