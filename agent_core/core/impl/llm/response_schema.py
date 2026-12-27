# -*- coding: utf-8 -*-
"""The JSON schema a call's reply must match, for providers that can enforce one.

A caller that needs its reply in a fixed shape sets a schema for its call
(``response_schema``). Like the stream sink (streaming.py), the context
variable rides into the worker thread the call runs in, where a transport
that can enforce a schema asks for it (``current_response_schema``). Other
transports never look at it: their requests are sent exactly as before, and
the reply's text is parsed the same way whichever provider wrote it.

The Claude Code subscription client (claude_code_client.py) enforces it with
the CLI's ``--json-schema``.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, Optional

#: An action decision (ActionRouter._parse_parallel_action_decisions): the
#: shape only. Each action's parameters stay a free object, checked against
#: the action's own input schema later, so the list of actions is not here.
#: "reasoning" is optional because a host can turn that field off.
DECISION_SCHEMA: Dict[str, Any] = {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {
        "reasoning": {"type": "string"},
        "status": {"type": "string"},
        "actions": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "action_name": {"type": "string", "minLength": 1},
                    "description": {"type": "string"},
                    "parameters": {"type": "object"},
                },
                "required": ["action_name"],
            },
        },
    },
    "required": ["actions"],
}

_current_schema: ContextVar[Optional[Dict[str, Any]]] = ContextVar(
    "llm_response_schema", default=None
)


def current_response_schema() -> Optional[Dict[str, Any]]:
    """The schema the reply of the call in flight must match, or None."""
    return _current_schema.get()


@contextmanager
def response_schema(schema: Optional[Dict[str, Any]]) -> Iterator[None]:
    """Ask the LLM calls made inside the block for replies matching
    ``schema`` (None: no schema)."""
    token = _current_schema.set(schema)
    try:
        yield
    finally:
        _current_schema.reset(token)


__all__ = ["DECISION_SCHEMA", "current_response_schema", "response_schema"]
