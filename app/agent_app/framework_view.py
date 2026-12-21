"""What the person had open in an app's view, beside the message they sent.

CraftBot frames every app through its own relay and adds its own script to the
app's page (framework_views). That script reports the page's address inside
the app, its title and its heading to CraftBot's frame; the browser sends the
latest report with each chat message, and the agent's copy of that message
states it in one short line. Nothing else rides on a message: which app a
session belongs to is said once, in the <session> block.

Every value comes from the app's page. It is reduced to short single-line
text here and written as a quoted string, so it reads as data, never as
instructions.
"""

from __future__ import annotations

import json
import os

# The longest each reported field may be.
_TEXT = {"heading": 120, "title": 120, "route": 300}


def _text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    printable = "".join(ch if ch.isprintable() else " " for ch in value)
    return " ".join(printable.split())[:limit]


def _quoted(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def reported_view(report) -> dict:
    """The report's known fields, each short and on one line."""
    if not isinstance(report, dict):
        return {}
    return {
        name: text
        for name, limit in _TEXT.items()
        if (text := _text(report.get(name), limit))
    }


def on_screen(report) -> str:
    """The page as one phrase: its name (the heading, or the title when the
    page has no heading) and its address inside the app."""
    view = reported_view(report)
    name, route = view.get("heading") or view.get("title"), view.get("route")
    if name and route:
        return f"{_quoted(name)} at {_quoted(route)}"
    return _quoted(name or route) if name or route else ""


def same_app(report, path, app_id) -> bool:
    """Whether the report names this app (the frame the browser read it from)."""
    from app.agent_app.framework_connections import is_connection

    if not isinstance(report, dict) or not path or report.get("appId") != app_id:
        return False
    seen = report.get("path")
    if not isinstance(seen, str):
        return False
    if is_connection(path):
        return seen == path
    return os.path.normcase(os.path.abspath(seen)) == os.path.normcase(
        os.path.abspath(path)
    )


def view_note(report, *, own_chat: bool) -> str:
    """The line for the agent's copy of the message; empty without a view.

    In the app's own chat the <session> block already names the app. Any
    other chat has no such line, so this one names the app it showed.
    """
    from app.agent_app.framework_connections import is_connection

    page = on_screen(report)
    if not page:
        return ""
    if own_chat:
        return f"[On screen: {page}]"
    name = _text(report.get("name"), 120)
    path = _text(report.get("path"), 400)
    app_id = _text(report.get("appId"), 80)
    if not (name and path and app_id):
        return ""
    place = "address" if is_connection(path) else "directory"
    return (
        f"[On screen beside this chat: Agent App {_quoted(name)} "
        f"(id {app_id}; {place}: {path}): {page}]"
    )
