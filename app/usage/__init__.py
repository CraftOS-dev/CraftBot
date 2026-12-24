# -*- coding: utf-8 -*-
"""
app.usage

Local usage tracking module for CraftBot.
Provides SQLite-based storage for LLM/VLM token usage, chat history and
LLM call capture.
"""

from app.usage.storage import (
    UsageEvent,
    UsageStorage,
    get_usage_storage,
)

from app.usage.reporter import (
    UsageReporter,
    get_usage_reporter,
    report_usage,
)

from app.usage.chat_storage import (
    StoredChatMessage,
    ChatStorage,
    get_chat_storage,
)

from app.usage.action_storage import (
    StoredActionItem,
    ActionStorage,
    get_action_storage,
)

from app.usage.llm_call_storage import (
    LLMCallRow,
    LLMCallStorage,
    get_llm_call_storage,
)

__all__ = [
    # Storage
    "UsageEvent",
    "UsageStorage",
    "get_usage_storage",
    # Reporter
    "UsageReporter",
    "get_usage_reporter",
    "report_usage",
    # Chat Storage
    "StoredChatMessage",
    "ChatStorage",
    "get_chat_storage",
    # Action Storage
    "StoredActionItem",
    "ActionStorage",
    "get_action_storage",
    # LLM Call Storage (prompt profiler / eval)
    "LLMCallRow",
    "LLMCallStorage",
    "get_llm_call_storage",
]
