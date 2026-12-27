"""What the person had open in an app's view, beside the message they sent.

CraftBot's relay adds a script to the app's page (framework_view_relay). It
reports the page's address inside the app, its title and its heading; the
browser sends the latest report with each chat message, and the agent's copy
of that message states it in one short line.

Every value comes from the app's page. It is reduced to short single-line
text here and written as a quoted string, so it reads as data, never as
instructions.
"""

from __future__ import annotations

import json
from pathlib import Path


def _text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    printable = "".join(ch if ch.isprintable() else " " for ch in value)
    return " ".join(printable.split())[:limit]


def _quoted(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _is_app(app: tuple[str, str] | None, path: str, app_id: str) -> bool:
    """Whether the report is from this app, given as a session's own app."""
    from app.agent_app.framework_connections import is_connection

    if not app or not path or app[1] != app_id:
        return False
    if is_connection(path) or is_connection(app[0]):
        return path == app[0]
    return Path(path).resolve() == Path(app[0]).resolve()


def view_note(report, app: tuple[str, str] | None) -> str:
    """The line for the agent's copy of the message; empty without a view.

    `app` is the session's own app (Session.agent_app). The <session> block
    already names that one; any other app on screen is named here.
    """
    from app.agent_app.framework_connections import is_connection

    if not isinstance(report, dict):
        return ""
    name = _text(report.get("heading"), 120) or _text(report.get("title"), 120)
    route = _text(report.get("route"), 300)
    page = " at ".join(_quoted(text) for text in (name, route) if text)
    if not page:
        return ""
    app_name = _text(report.get("name"), 120)
    path = _text(report.get("path"), 400)
    app_id = _text(report.get("appId"), 80)
    if _is_app(app, path, app_id):
        return f"[On screen: {page}]"
    if not (app_name and path and app_id):
        return ""
    place = "address" if is_connection(path) else "directory"
    return (
        f"[On screen beside this chat: Agent App {_quoted(app_name)} "
        f"(id {app_id}; {place}: {path}): {page}]"
    )
