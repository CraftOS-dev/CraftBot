"""Composio operations: find, connect and run any app Composio offers.

One set, ``composio``. The surface is small on purpose: Composio finds the
right tools for a task and hands over their input schemas, so its 140,000+
app tools need no operation of their own.

Running tools is two operations. ``run_composio_read_tools`` takes tools whose
names say they only read; it may repeat and retry. ``run_composio_tools`` runs
anything and is flagged destructive, so an interrupted send is never repeated
by itself.

Intentionally NOT exposed:
- Composio's own wait tool: ``wait_for_composio_app`` also knows a second
  account from the first.
- Renewing every sign-in at once (``reinitiate_all``): it replaces working
  connections; ``connect_composio_app`` renews one app.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op
from .client import MAX_TOOLS_PER_CALL

_SETS = ("composio",)

_SESSION = {
    "type": "string",
    "required": False,
    "description": "session_id from search_composio_tools, for steps of the same task.",
    "example": "trs_8Kd2",
}
_APP = {
    "type": "string",
    "required": True,
    "description": "Composio app id or name.",
    "example": "googlesheets",
}
_APP_ACCOUNT = {
    "type": "string",
    "required": False,
    "description": (
        "Which of the app's accounts, by id or nickname. Needed only when the app "
        "has several."
    ),
    "example": "work",
}


def _tools_input(which: str) -> Dict[str, Any]:
    return {
        "type": "array",
        "required": True,
        "description": (
            f"{which}, up to {MAX_TOOLS_PER_CALL} that do not depend on each other. "
            "Each: `tool` (its slug), `arguments` (exact names from its schema) and, "
            "when the app has several accounts, `app_account` (account id)."
        ),
        "items": {"type": "object"},
        "example": [
            {"tool": "GMAIL_FETCH_EMAILS", "arguments": {"query": "is:unread"}}
        ],
    }


_SAVE = {
    "type": "boolean",
    "required": False,
    "description": (
        "Keep the full results in Composio's sandbox and return a preview, for "
        "large results to process with run_composio_python."
    ),
    "example": False,
}


def build_operations() -> List[Operation]:
    return [
        client_op(
            "search_composio_tools",
            "search_tools",
            description=(
                "Find the Composio tools for a task in any app, with their input "
                "schemas and whether the app is connected. Start here."
            ),
            tags=_SETS,
            input_schema={
                "tasks": {
                    "type": "array",
                    "required": True,
                    "description": (
                        "One English sentence per separate step, naming the app when "
                        "known. No names, emails or ids: those go in known_fields."
                    ),
                    "items": {"type": "string"},
                    "example": ["create an issue in Linear"],
                },
                "known_fields": {
                    "type": "string",
                    "required": False,
                    "description": "Inputs already known, as key:value pairs.",
                    "example": "team:Design, assignee:sam@example.com",
                },
                "session_id": _SESSION,
                "fresh": {
                    "type": "boolean",
                    "required": False,
                    "description": (
                        "Search the tool list directly, when a first search missed "
                        "the tool or its plan does not fit."
                    ),
                    "example": False,
                },
            },
        ),
        client_op(
            "get_composio_tool_schemas",
            "get_tool_schemas",
            description=(
                "Input schemas of Composio tools, for those search_composio_tools "
                "named without one."
            ),
            tags=_SETS,
            input_schema={
                "tools": {
                    "type": "array",
                    "required": True,
                    "description": "Tool slugs from search_composio_tools.",
                    "items": {"type": "string"},
                    "example": ["LINEAR_CREATE_LINEAR_ISSUE"],
                },
                "session_id": _SESSION,
            },
        ),
        client_op(
            "run_composio_read_tools",
            "read_with_tools",
            description=(
                "Run Composio tools that only read: get, list, search or fetch. "
                "Anything else is refused; use run_composio_tools."
            ),
            tags=_SETS,
            input_schema={
                "tools": _tools_input("The tools to run"),
                "session_id": _SESSION,
                "save_to_workbench": _SAVE,
            },
        ),
        client_op(
            "run_composio_tools",
            "run_tools",
            description=(
                "Run Composio tools that send, create, change or delete something "
                "in the user's apps. Reads go to run_composio_read_tools."
            ),
            destructive=True,
            parallelizable=False,
            tags=_SETS,
            input_schema={
                "tools": _tools_input("The tools to run"),
                "session_id": _SESSION,
                "save_to_workbench": _SAVE,
            },
        ),
        client_op(
            "search_composio_apps",
            "search_apps",
            description=(
                "Look up which apps Composio offers and how each signs in. Says "
                "nothing about what is connected."
            ),
            tags=_SETS,
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "App name or kind. Empty: the most used apps.",
                    "example": "project management",
                },
                "limit": {
                    "type": "integer",
                    "required": False,
                    "description": "How many apps, up to 50. Default 20.",
                    "example": 20,
                },
            },
        ),
        client_op(
            "list_composio_connections",
            "list_connections",
            description=(
                "The user's connected Composio apps and their accounts, or the "
                "state of the apps you name."
            ),
            tags=_SETS,
            input_schema={
                "apps": {
                    "type": "array",
                    "required": False,
                    "description": "App ids or names to check.",
                    "items": {"type": "string"},
                    "example": ["linear", "googlesheets"],
                },
            },
        ),
        client_op(
            "connect_composio_app",
            "connect_app",
            description=(
                "Get the sign-in link for an app that is not connected. Give the "
                "user the link, then call wait_for_composio_app."
            ),
            parallelizable=False,
            tags=_SETS,
            input_schema={
                "app": _APP,
                "nickname": {
                    "type": "string",
                    "required": False,
                    "description": "Name for the new account.",
                    "example": "work",
                },
                "another_account": {
                    "type": "boolean",
                    "required": False,
                    "description": "Add one more account to an app already connected.",
                    "example": False,
                },
            },
        ),
        client_op(
            "wait_for_composio_app",
            "wait_for_app",
            description=(
                "Wait until the user has finished signing in to an app. Returns "
                "its accounts, or waiting when the time runs out."
            ),
            tags=_SETS,
            input_schema={
                "app": _APP,
                "timeout_seconds": {
                    "type": "integer",
                    "required": False,
                    "description": "How long to wait, up to 300. Default 120.",
                    "example": 120,
                },
            },
        ),
        client_op(
            "rename_composio_app_account",
            "rename_app_account",
            description="Give one of an app's connected accounts a nickname.",
            parallelizable=False,
            tags=_SETS,
            input_schema={
                "app": _APP,
                "nickname": {
                    "type": "string",
                    "required": True,
                    "description": "The new nickname.",
                    "example": "work",
                },
                "app_account": _APP_ACCOUNT,
            },
        ),
        client_op(
            "disconnect_composio_app",
            "disconnect_app",
            description=(
                "Remove one connected account of an app from the user's Composio. "
                "Using it again needs a new sign-in."
            ),
            destructive=True,
            parallelizable=False,
            tags=_SETS,
            input_schema={"app": _APP, "app_account": _APP_ACCOUNT},
        ),
        client_op(
            "list_composio_triggers",
            "list_triggers",
            description=(
                "The Composio triggers that are on and, for an app, the events a "
                "trigger can watch for, with their settings."
            ),
            tags=_SETS,
            input_schema={
                "app": {**_APP, "required": False},
                "event": {
                    "type": "string",
                    "required": False,
                    "description": "One event of the app, for its details only.",
                    "example": "GMAIL_NEW_GMAIL_MESSAGE",
                },
            },
        ),
        client_op(
            "create_composio_trigger",
            "create_trigger",
            description=(
                "Have an event in a connected app start a run from now on, such as "
                "a new email or a new issue. Only when the user asked for it. The "
                "same event and settings again changes its instructions."
            ),
            parallelizable=False,
            tags=_SETS,
            input_schema={
                "app": _APP,
                "event": {
                    "type": "string",
                    "required": True,
                    "description": "Event id from list_composio_triggers.",
                    "example": "GMAIL_NEW_GMAIL_MESSAGE",
                },
                "settings": {
                    "type": "object",
                    "required": False,
                    "description": (
                        "The event's settings, by the exact keys listed. Narrow it "
                        "where you can: every event costs a run."
                    ),
                    "example": {"query": "from:billing@example.com"},
                },
                "instructions": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "What to do each time, as the user put it. Empty: just tell "
                        "the user."
                    ),
                    "example": "Summarize the invoice and tell me the amount",
                },
                "app_account": _APP_ACCOUNT,
            },
        ),
        client_op(
            "delete_composio_trigger",
            "delete_trigger",
            description="Stop a Composio trigger for good.",
            destructive=True,
            parallelizable=False,
            tags=_SETS,
            input_schema={
                "trigger_id": {
                    "type": "string",
                    "required": True,
                    "description": "Id from list_composio_triggers.",
                    "example": "ti_8Kd2",
                },
            },
        ),
        client_op(
            "run_composio_python",
            "run_python",
            description=(
                "Run Python in Composio's remote sandbox: bulk tool runs and "
                "results saved there. Has run_composio_tool(slug, args) and "
                "stops after 4 minutes. Not for local files."
            ),
            destructive=True,  # its code can send and delete
            parallelizable=False,
            tags=_SETS,
            input_schema={
                "code": {
                    "type": "string",
                    "required": True,
                    "description": "Python code; print what you need back.",
                    "example": "import json\nprint(len(json.load(open('/tmp/r.json'))))",
                },
                "session_id": _SESSION,
            },
        ),
        client_op(
            "run_composio_shell",
            "run_shell",
            description=(
                "Run a shell command in Composio's remote sandbox, on files a tool "
                "run saved there. Not for local files."
            ),
            parallelizable=False,
            tags=_SETS,
            input_schema={
                "command": {
                    "type": "string",
                    "required": True,
                    "description": "Bash command.",
                    "example": "jq '.items | length' /tmp/result.json",
                },
                "session_id": _SESSION,
            },
        ),
    ]
