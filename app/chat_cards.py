"""Ready-made cards the agent shows in chat (the ``show_card`` action).

The agent sends only a card type and its data. This module checks them and
returns the shape the chat draws, so the browser never gets a card it cannot
render. To add a card: a check here, a line in show_card's description and a
component in the frontend's ChatCard.tsx.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, time
from typing import Any, Callable, Dict, List, NamedTuple

_TITLES = {
    "numbers": "Key numbers",
    "comparison": "Comparison",
    "email": "Email",
    "chart": "Chart",
    "table": "Table",
    "links": "Links",
    "issue": "Issue",
    "form": "Form",
    "connect": "Connect an app",
    "event": "Calendar event",
    "message": "Message",
    "mascot": "CraftBot",
}

# A form's answers go into the chat, so the model reads them.
_SECRET = re.compile(
    r"pass ?(word|code|phrase)|\bpin\b|\botp\b|\bcvv\b|secret|token|api.?key|"
    r"card number|private key",
    re.IGNORECASE,
)

_ADDRESS = re.compile(r"[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+")


def _text(value: Any, name: str, limit: int, required: bool = True) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValueError(f"{name} is missing.")
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text.")
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f"{name} is longer than {limit} characters.")
    return value


def _rows(value: Any, name: str, low: int, high: int) -> List[Any]:
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise ValueError(f"{name} must be a list of {low} to {high} items.")
    return value


def _item(value: Any, name: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object.")
    return value


def _numbers(data: Dict[str, Any]) -> Dict[str, Any]:
    items = []
    for n, raw in enumerate(_rows(data.get("items"), "items", 1, 4), 1):
        raw = _item(raw, f"items[{n}]")
        trend = raw.get("trend")
        if trend not in (None, "", "up", "down"):
            raise ValueError(f"items[{n}].trend must be up or down.")
        items.append(
            {
                "label": _text(raw.get("label"), f"items[{n}].label", 40),
                "value": _text(raw.get("value"), f"items[{n}].value", 24),
                "note": _text(raw.get("note"), f"items[{n}].note", 60, False),
                "trend": trend or None,
            }
        )
    return {"title": _text(data.get("title"), "title", 80, False), "items": items}


def _comparison(data: Dict[str, Any]) -> Dict[str, Any]:
    options = [
        _text(option, f"options[{n}]", 40)
        for n, option in enumerate(_rows(data.get("options"), "options", 2, 3), 1)
    ]
    if len(set(options)) != len(options):
        raise ValueError("options must have different names.")

    def named(value: Any, name: str) -> List[int]:
        """The options that ``value`` (a name, or a list of names) points at."""
        names = value if isinstance(value, list) else [value] if value else []
        unknown = [n for n in names if n not in options]
        if unknown:
            raise ValueError(f"{name} must use names from options: {options}.")
        return [options.index(n) for n in names]

    rows = []
    for n, raw in enumerate(_rows(data.get("rows"), "rows", 1, 6), 1):
        raw = _item(raw, f"rows[{n}]")
        values = raw.get("values")
        if not isinstance(values, list) or len(values) != len(options):
            raise ValueError(f"rows[{n}].values needs one value for each option.")
        rows.append(
            {
                "label": _text(raw.get("label"), f"rows[{n}].label", 30),
                "values": [
                    v if isinstance(v, bool) else _text(v, f"rows[{n}].values", 40)
                    for v in values
                ],
                "best": named(raw.get("best"), f"rows[{n}].best"),
            }
        )
    pick = named(data.get("pick"), "pick")
    if len(pick) > 1:
        raise ValueError("pick must be one option.")
    return {
        "title": _text(data.get("title"), "title", 80, False),
        "options": options,
        "rows": rows,
        "pick": pick[0] if pick else None,
        "reason": _text(data.get("reason"), "reason", 160, False),
    }


def _email(data: Dict[str, Any]) -> Dict[str, Any]:
    """An email the user finishes and sends on the card; any part may be empty."""
    return {
        "title": "",
        "to": _text(data.get("to"), "to", 500, False),
        "subject": _text(data.get("subject"), "subject", 300, False),
        "body": _text(data.get("body"), "body", 20000, False),
        "status": "open",
        "error": "",
    }


def ready_email(data: Any) -> Dict[str, str]:
    """The email as the user sends it from the card. Raises ValueError when
    it cannot be sent as it is."""
    email = {k: _email(_item(data, "email"))[k] for k in ("to", "subject", "body")}
    addresses = [a.strip() for a in email["to"].split(",") if a.strip()]
    if not addresses or not all(_ADDRESS.fullmatch(a) for a in addresses):
        raise ValueError("Enter a valid email address.")
    if not email["subject"] and not email["body"]:
        raise ValueError("The email is empty.")
    email["to"] = ", ".join(addresses)
    # One line: a line break must not start another email header.
    email["subject"] = " ".join(email["subject"].split())
    return email


def _chart(data: Dict[str, Any]) -> Dict[str, Any]:
    if data.get("kind") not in ("bar", "line"):
        raise ValueError("kind must be bar or line.")
    labels = [
        _text(v, f"labels[{n}]", 24)
        for n, v in enumerate(_rows(data.get("labels"), "labels", 2, 12), 1)
    ]
    values = _rows(data.get("values"), "values", 2, 12)
    if len(values) != len(labels):
        raise ValueError("values needs one number for each label.")
    if any(
        isinstance(v, bool)
        or not isinstance(v, (int, float))
        or abs(v) > 1e15
        or v != v
        for v in values
    ):
        raise ValueError("values must be plain numbers.")
    return {
        "title": _text(data.get("title"), "title", 80, False),
        "kind": data["kind"],
        "labels": labels,
        "values": values,
        "prefix": _text(data.get("prefix"), "prefix", 6, False),
        "suffix": _text(data.get("suffix"), "suffix", 12, False),
        "x_label": _text(data.get("x_label"), "x_label", 40, False),
        "y_label": _text(data.get("y_label"), "y_label", 40, False),
    }


def _table(data: Dict[str, Any]) -> Dict[str, Any]:
    columns = [
        _text(v, f"columns[{n}]", 40)
        for n, v in enumerate(_rows(data.get("columns"), "columns", 2, 6), 1)
    ]
    rows = []
    for n, row in enumerate(_rows(data.get("rows"), "rows", 1, 30), 1):
        if not isinstance(row, list) or len(row) != len(columns):
            raise ValueError(f"rows[{n}] needs one value for each column.")
        rows.append(
            [
                v
                if isinstance(v, (int, float)) and not isinstance(v, bool)
                else _text(
                    str(v) if isinstance(v, bool) else v, f"rows[{n}]", 200, False
                )
                for v in row
            ]
        )
    title = _text(data.get("title"), "title", 80, False)
    return {"title": title, "columns": columns, "rows": rows}


def _url(value: Any, name: str) -> str:
    url = _text(value, name, 2000)
    if not re.match(r"https?://[^\s/]+", url):
        raise ValueError(f"{name} must start with https://")
    return url


def _links(data: Dict[str, Any]) -> Dict[str, Any]:
    items = []
    for n, raw in enumerate(_rows(data.get("items"), "items", 1, 6), 1):
        raw = _item(raw, f"items[{n}]")
        items.append(
            {
                "title": _text(raw.get("title"), f"items[{n}].title", 140),
                "url": _url(raw.get("url"), f"items[{n}].url"),
                "note": _text(raw.get("note"), f"items[{n}].note", 200, False),
            }
        )
    return {"title": _text(data.get("title"), "title", 80, False), "items": items}


def _issue(data: Dict[str, Any]) -> Dict[str, Any]:
    if data.get("app") not in ("github", "jira"):
        raise ValueError("app must be github or jira.")
    if data.get("state") not in ("open", "progress", "done", "closed"):
        raise ValueError("state must be open, progress, done or closed.")
    return {
        "title": _text(data.get("title"), "title", 200),
        "app": data["app"],
        "key": _text(data.get("key"), "key", 60, False),
        "url": _url(data.get("url"), "url"),
        "state": data["state"],
        "note": _text(data.get("note"), "note", 200, False),
    }


def _form(data: Dict[str, Any]) -> Dict[str, Any]:
    fields = []
    for n, raw in enumerate(_rows(data.get("fields"), "fields", 1, 8), 1):
        raw = _item(raw, f"fields[{n}]")
        label = _text(raw.get("label"), f"fields[{n}].label", 60)
        if _SECRET.search(label):
            raise ValueError(
                f"fields[{n}] asks for a secret. Answers go into the chat; send "
                "the user to Settings for passwords, keys and tokens."
            )
        kind = raw.get("kind") or "text"
        if kind not in ("text", "number", "date", "select"):
            raise ValueError(f"fields[{n}].kind must be text, number, date or select.")
        options = []
        if kind == "select":
            options = [
                _text(v, f"fields[{n}].options", 60)
                for v in _rows(raw.get("options"), f"fields[{n}].options", 2, 12)
            ]
        value = _text(raw.get("value"), f"fields[{n}].value", 300, False)
        fields.append(
            {"label": label, "kind": kind, "options": options, "value": value}
        )
    if len({f["label"] for f in fields}) != len(fields):
        raise ValueError("fields must have different labels.")
    return {"title": _text(data.get("title"), "title", 80, False), "fields": fields}


def _connect(data: Dict[str, Any]) -> Dict[str, Any]:
    from craftos_integrations.service import is_connected, list_all

    app = _text(data.get("app"), "app", 60).lower().replace(" ", "_")
    if app not in list_all():
        raise ValueError(f"CraftBot has no integration {app}.")
    if is_connected(app):
        raise ValueError(f"{app} is already connected; go on without a card.")
    return {"title": "", "app": app, "reason": _text(data.get("reason"), "reason", 160)}


def _event(data: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": "",
        "name": _text(data.get("name"), "name", 200, False),
        "date": _text(data.get("date"), "date", 10, False),
        "start": _text(data.get("start"), "start", 5, False),
        "end": _text(data.get("end"), "end", 5, False),
        "people": _text(data.get("people"), "people", 1000, False),
        "status": "open",
        "error": "",
    }


def _message(data: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": "",
        "app": _text(data.get("app"), "app", 30),
        "to": _text(data.get("to"), "to", 200, False),
        "text": _text(data.get("text"), "text", 5000, False),
        "post": data.get("post") is True,
    }


def _mascot(data: Dict[str, Any]) -> Dict[str, Any]:
    if data.get("mood") not in ("happy", "sorry", "thinking"):
        raise ValueError("mood must be happy, sorry or thinking.")
    return {"title": "", "mood": data["mood"]}


class Ready(NamedTuple):
    """What pressing the button on a card does, and how the agent hears it."""

    values: Dict[str, str]
    provider: str
    operation: str
    payload: Dict[str, Any]
    done: str


def _email_ready(values: Any) -> Ready:
    email = ready_email(values)
    done = f"sent the email. To: {email['to']}. Subject: {email['subject']}."
    return Ready(email, "gmail", "send_gmail", dict(email), done)


def _event_ready(values: Any) -> Ready:
    event = _event(_item(values, "event"))
    if not event["name"]:
        raise ValueError("Give the event a name.")
    try:
        day = date.fromisoformat(event["date"])
        start, end = (
            time.fromisoformat(event["start"]),
            time.fromisoformat(event["end"]),
        )
    except ValueError:
        raise ValueError("Choose a date, a start and an end time.") from None
    if end <= start:
        raise ValueError("The end must be after the start.")
    people = [p.strip() for p in event["people"].split(",") if p.strip()]
    if not all(_ADDRESS.fullmatch(p) for p in people):
        raise ValueError("Enter valid email addresses for the people.")
    event_data: Dict[str, Any] = {
        "summary": event["name"],
        "start": {"dateTime": datetime.combine(day, start).astimezone().isoformat()},
        "end": {"dateTime": datetime.combine(day, end).astimezone().isoformat()},
    }
    if people:
        event_data["attendees"] = [{"email": p} for p in people]
    return Ready(
        {k: event[k] for k in ("name", "date", "start", "end", "people")},
        "google_calendar",
        "create_google_calendar_event",
        {"event_data": event_data, "send_updates": "all" if people else "none"},
        f"added the event {event['name']} on {event['date']} at {event['start']}.",
    )


_READY: Dict[str, Callable[[Any], Ready]] = {
    "email": _email_ready,
    "event": _event_ready,
}


def ready(card_type: Any, values: Any) -> Ready:
    """What the button on a stored card does with what the user filled in.
    Raises ValueError when something on it is missing or wrong."""
    if card_type not in _READY:
        raise ValueError("This card has nothing to send.")
    return _READY[card_type](values)


_CHECKS: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    "numbers": _numbers,
    "comparison": _comparison,
    "email": _email,
    "chart": _chart,
    "table": _table,
    "links": _links,
    "issue": _issue,
    "form": _form,
    "connect": _connect,
    "event": _event,
    "message": _message,
    "mascot": _mascot,
}


def make_card(card_type: Any, data: Any) -> Dict[str, Any]:
    """The checked card, in the shape a chat message stores. Raises ValueError
    with a sentence the agent can act on."""
    check = _CHECKS.get(card_type) if isinstance(card_type, str) else None
    if check is None:
        raise ValueError(f"type must be one of: {', '.join(_CHECKS)}.")
    checked = check(_item(data, "data"))
    return {
        "id": uuid.uuid4().hex,
        "title": checked["title"] or _TITLES[card_type],
        "revision": 1,
        # A card has no page to open in the output panel.
        "closed": True,
        "card": {"type": card_type, "data": checked},
    }
