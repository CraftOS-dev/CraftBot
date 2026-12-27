"""Small helpers for reading what Composio answers."""

from __future__ import annotations

from typing import Any


def error_text(value: Any) -> str:
    """The message in a string or in a nested error object."""
    if isinstance(value, dict):
        for key in ("message", "error", "error_message", "detail"):
            if value.get(key):
                return error_text(value[key])
        return ""
    return str(value).strip() if value else ""


def compact(value: Any) -> Any:
    """``value`` without its empty fields."""
    if isinstance(value, dict):
        kept = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in kept.items() if v not in (None, "", [], {})}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value
