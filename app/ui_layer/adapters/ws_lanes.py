# -*- coding: utf-8 -*-
"""
Concurrency lanes for messages from one browser connection.

Messages used to be handled strictly one after another per connection, so a
single slow request (a model connection test, an update check, an app launch)
held up everything else from that tab. Each message now runs as its own task,
and only messages in the same lane wait for each other, in arrival order.

Lanes follow what handlers change: messages about the same chat session, the
same Agent App project or the same settings domain stay serialized, so their
read-modify-write handling never interleaves; unrelated domains run
concurrently. Unknown message types share one "general" lane, which keeps the
previous one-at-a-time behaviour for anything not classified here.
"""

from __future__ import annotations

from typing import Any, Mapping

# Messages about one chat session: serialized per session.
_SESSION_TYPES = frozenset(
    {
        "message",
        "command",
        "session_delete",
        "session_rename",
        "session_clear",
        "session_seen",
        "chat_history",
        "chat_attachment_upload",
        "option_click",
        "question_response",
    }
)

# Types with a lane of their own.
_TYPE_LANES = {
    # Read-only framework view resolution must not queue behind legacy launches.
    "agent_app_framework_open": "framework_view",
    # A stop (a run's, or one background task's) must never wait behind
    # other work.
    "session_stop": "session_stop",
    "background_task_stop": "session_stop",
    "session_list": "sessions",
    "enhance_prompt": "enhance",
    "check_update": "update",
    "do_update": "update",
    "playbook_list": "playbooks",
    "open_file": "os",
    "open_folder": "os",
    "command_list": "skills",
    "create_skill_from_session": "skills",
    "reset": "reset",
    # Mini Browser: page loads never hold up the live view's input, live
    # input (kept in order in its own lane, and coalesced by
    # app/mini_browser/ws.py) never holds up the controls, closing the
    # browser and taking or handing back control never wait behind either,
    # and a Chromium install (minutes) never holds up anything.
    "mini_browser_navigate": "mini_browser_nav",
    "mini_browser_history": "mini_browser_nav",
    "mini_browser_tab": "mini_browser_nav",
    "mini_browser_input": "mini_browser_input",
    "mini_browser_control": "mini_browser_control",
    "mini_browser_shutdown": "mini_browser_shutdown",
    "mini_browser_install": "mini_browser_install",
}

# Message-type prefix → lane; first match wins.
_PREFIX_LANES = (
    ("agent_app_", "agent_app"),
    ("file_", "workspace"),
    ("memory_", "memory"),
    ("skill_", "skills"),
    ("mcp_", "mcp"),
    ("integration_", "integrations"),
    ("whatsapp_", "integrations"),
    ("proactive_", "proactive"),
    ("scheduler_", "proactive"),
    ("model_", "model"),
    ("provider_", "model"),
    ("ollama_", "model"),
    ("openrouter_", "model"),
    ("slow_mode_", "model"),
    ("decision_reasoning_", "model"),
    ("local_llm_", "local_llm"),
    ("onboarding_", "onboarding"),
    ("settings_", "settings"),
    ("agent_file_", "settings"),
    ("agent_profile_picture_", "settings"),
    ("dashboard_", "dashboard"),
    ("subscribe_dashboard_", "dashboard"),
    ("unsubscribe_dashboard_", "dashboard"),
    # The password vault before the general Mini Browser prefix.
    ("mini_browser_vault_", "mini_browser_vault"),
    ("mini_browser_", "mini_browser"),
)

GENERAL_LANE = "general"


def message_lane(message: Mapping[str, Any]) -> str:
    """The lane a browser message runs in (see module docstring)."""
    msg_type = str(message.get("type") or "")
    if msg_type == "agent_app_framework_request":
        return f"framework_request:{message.get('requestId') or ''}"
    if msg_type == "agent_app_framework_lifecycle":
        # The shared framework binding coordinates per app across connections.
        return f"framework_lifecycle:{message.get('requestId') or ''}"
    if msg_type in _SESSION_TYPES:
        return f"session:{message.get('sessionId') or 'main'}"
    if msg_type in _TYPE_LANES:
        return _TYPE_LANES[msg_type]
    for prefix, lane in _PREFIX_LANES:
        if msg_type.startswith(prefix):
            project_id = message.get("projectId")
            if lane == "agent_app" and project_id:
                return f"agent_app:{project_id}"
            return lane
    return GENERAL_LANE
