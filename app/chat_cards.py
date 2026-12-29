"""Cards the agent puts in the chat (send_message's ``card``).

The agent composes a card from parts (text, numbers, chart, table, field) and
buttons; the chat draws it under the message. A button runs one of the agent's
integration actions, sends an answer back to the agent, opens the window that
connects an app, or opens a page.

Two rules make a button safe to press:

- CraftBot, not the agent, says what an action button does. ``make_card``
  checks the button against the action's own input schema and lists every value
  it sends that is not already an editable field (``sends``), with the app and
  the account. A card cannot say one thing and do another.
- A card has one id and one stored record (``chat_cards`` in the chat storage),
  whichever chats show it. A fork shows the same card, so what was sent in one
  chat is sent in both. The record's state says what became of it:

  ``open``       waiting for the user
  ``running``    a button was pressed and its action runs
  ``done``       it ran (or the answer went to the agent)
  ``failed``     it did not run, and can be tried again
  ``unknown``    no answer came back: it may have happened
  ``discarded``  the user threw it away

``app/chat_card_press.py`` runs a pressed button.
"""

from __future__ import annotations

import math
import re
import uuid
from datetime import date, datetime, time
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Tuple
from urllib.parse import urlparse

MAX_PARTS = 8
MAX_BUTTONS = 3
MAX_POINTS = 24
MAX_COLUMNS = 6
MAX_ROWS = 50
MAX_TEXT = 2000
MAX_VALUE = 20_000

KINDS = ("text", "long", "number", "date", "time", "choice")
# A button can be pressed while the card is in one of these.
PRESSABLE = ("open", "failed", "unknown")

_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_REFERENCE = re.compile(r"\$([a-z][a-z0-9_]*)")
# What a field may not ask for: the answers are part of the conversation.
_SECRET = re.compile(
    r"\b(passwords?|passcode|passphrase|cvv|cvc|otp|pin|ssn|card number|"
    r"(api|private|secret)[ _-]?key|(client|app|api) secret|"
    r"(access|auth|api|bot|bearer|refresh)[ _-]?token|"
    r"(2fa|verification|recovery|security|backup|one[ -]time)[ _-]?codes?)\b|"
    r"^(secret|token)$",
    re.I,
)
# Inputs whose text runs to more than a line.
_LONG = {"body", "text", "message", "content", "description", "caption", "comment"}
# What leaving an input out means, where the user has to know it.
_LEFT_OUT = {("send_gmail", "to"): "yourself"}
# Characters an input box does not show, or that reorder the text around them:
# an address could look like another. Joiners stay, since emoji and Hindi use them.
_UNSEEN = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\xad\u200b\u2028-\u202e\u2060-\u206f\ufeff"
    "\U000e0000-\U000e007f]"
)


class Account(NamedTuple):
    """The connected account a button acts as."""

    identity: str
    label: str
    # The accounts the user can pick from, when the agent named none.
    choices: List[str]


class ActionInfo(NamedTuple):
    """What a card needs to know of an action a button runs."""

    name: str
    display_name: str
    integration: str
    input_schema: Dict[str, Dict[str, Any]]


# ── the agent's card, checked ──────────────────────────────────────────────


def _need(value: Any, kind: type, what: str) -> Any:
    if not isinstance(value, kind):
        name = {dict: "an object", list: "a list"}[kind]
        raise ValueError(f"{what} must be {name}.")
    return value


def _text(value: Any, what: str, limit: int, required: bool = True) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, type(None))):
        raise ValueError(f"{what} must be text.")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{what} is not a number the card can show.")
    text = "" if value is None else str(value).strip()
    if required and not text:
        raise ValueError(f"{what} is missing.")
    if len(text) > limit:
        raise ValueError(f"{what} has {len(text)} characters; the limit is {limit}.")
    return text


def _known(data: Dict[str, Any], allowed: Tuple[str, ...], what: str) -> None:
    extra = [key for key in data if key not in allowed]
    if extra:
        raise ValueError(
            f"{what} has no {', '.join(map(repr, extra))}. It takes: {', '.join(allowed)}."
        )


def _numbers(value: Any, what: str) -> Dict[str, Any]:
    items = _need(value, list, what)
    if not 1 <= len(items) <= 6:
        raise ValueError(f"{what} takes 1 to 6 items.")
    shown = []
    for n, item in enumerate(items, 1):
        _known(_need(item, dict, f"{what} {n}"), ("label", "value", "note"), what)
        shown.append(
            {
                "label": _text(item.get("label"), f"{what} {n} label", 80),
                "value": _text(item.get("value"), f"{what} {n} value", 40),
                "note": _text(item.get("note"), f"{what} {n} note", 120, False),
            }
        )
    return {"type": "numbers", "items": shown}


def _chart(value: Any, what: str) -> Dict[str, Any]:
    data = _need(value, dict, what)
    _known(data, ("kind", "labels", "values", "prefix", "suffix"), what)
    kind = data.get("kind", "bar")
    if kind not in ("bar", "line"):
        raise ValueError(f"{what} kind must be bar or line.")
    labels = _need(data.get("labels"), list, f"{what} labels")
    values = _need(data.get("values"), list, f"{what} values")
    if len(labels) != len(values) or not 2 <= len(values) <= MAX_POINTS:
        raise ValueError(
            f"{what} needs 2 to {MAX_POINTS} values and one label for each."
        )
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{what} values must be plain numbers, not {v!r}.")
    # Not stripped: " km" stands apart from its number.
    prefix, suffix = (data.get(key) or "" for key in ("prefix", "suffix"))
    _text(prefix, f"{what} prefix", 8, False)
    _text(suffix, f"{what} suffix", 12, False)
    return {
        "type": "chart",
        "kind": kind,
        "labels": [_text(label, f"{what} label", 40) for label in labels],
        "values": values,
        "prefix": str(prefix),
        "suffix": str(suffix),
    }


def _table(value: Any, what: str) -> Dict[str, Any]:
    data = _need(value, dict, what)
    _known(data, ("columns", "rows"), what)
    columns = _need(data.get("columns"), list, f"{what} columns")
    rows = _need(data.get("rows"), list, f"{what} rows")
    if not 1 <= len(columns) <= MAX_COLUMNS or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError(
            f"{what} takes up to {MAX_COLUMNS} columns and 1 to {MAX_ROWS} rows."
        )
    shown = []
    for n, row in enumerate(rows, 1):
        if not isinstance(row, list) or len(row) != len(columns):
            raise ValueError(f"{what} row {n} needs one value per column.")
        # Values stay as written: 2024 is a year as often as an amount.
        shown.append(
            [
                {True: "Yes", False: "No"}[cell]
                if isinstance(cell, bool)
                else _text(cell, f"{what} row {n}", 300, False)
                for cell in row
            ]
        )
    return {
        "type": "table",
        "columns": [_text(c, f"{what} column", 60, False) for c in columns],
        "rows": shown,
    }


def check_value(field: Dict[str, Any], value: str) -> str:
    """Why ``value`` does not fit the field, or ""."""
    if not value:
        return ""
    kind, label = field["kind"], field["label"]
    try:
        if kind == "choice" and value not in field["options"]:
            return f"{label}: choose one of the options."
        if kind == "number" and not math.isfinite(float(value)):
            raise ValueError
        if kind == "date":
            date.fromisoformat(value)
        if kind == "time":
            time.fromisoformat(value)
    except ValueError:
        return f"{label}: {value!r} is not a {kind}."
    return ""


def _field(data: Dict[str, Any], what: str) -> Dict[str, Any]:
    _known(data, ("field", "label", "value", "kind", "options"), what)
    name = data["field"]
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError(f"{what} name must be lowercase_with_underscores.")
    options = [
        _text(o, f"{what} option", 80)
        for o in _need(data.get("options") or [], list, f"{what} options")
    ]
    kind = data.get("kind") or ("choice" if options else None)
    if kind is not None and kind not in KINDS:
        raise ValueError(f"{what} kind must be one of: {', '.join(KINDS)}.")
    if (kind == "choice") != (2 <= len(options) <= 12):
        raise ValueError(f"{what}: kind choice goes with 2 to 12 options.")
    label = _text(data.get("label"), f"{what} label", 80, False) or _readable(name)
    if _SECRET.search(label) or _SECRET.search(name.replace("_", " ")):
        raise ValueError(
            f"{what} asks for a secret. What is typed on a card becomes part of "
            "the conversation, so never ask for one there. (Label a postal PIN "
            "code 'Postal code'.)"
        )
    value = _text(data.get("value"), f"{what} value", MAX_VALUE, False)
    unseen = _UNSEEN.search(value)
    if unseen:
        raise ValueError(
            f"{what} value holds a character the user cannot see "
            f"(U+{ord(unseen[0]):04X}). Write it without that character."
        )
    if kind is None:
        kind = "long" if name in _LONG or "\n" in value or len(value) > 80 else "text"
    field = {
        "type": "field",
        "name": name,
        "label": label,
        "kind": kind,
        "options": options,
        "value": value,
        "required": True,
        "placeholder": "",
    }
    # The user must see the value that is sent, so it has to be one the
    # field can show.
    problem = check_value(field, value)
    if problem:
        raise ValueError(f"{what} value: {problem}")
    return field


def _part(raw: Any, what: str) -> Dict[str, Any]:
    data = _need(raw, dict, what)
    if "field" in data:
        return _field(data, what)
    makers: Dict[str, Callable[[Any, str], Dict[str, Any]]] = {
        "text": lambda v, w: {"type": "text", "text": _text(v, w, MAX_TEXT)},
        "numbers": _numbers,
        "chart": _chart,
        "table": _table,
    }
    if len(data) != 1 or next(iter(data)) not in makers:
        raise ValueError(
            f"{what} must be one of: {{text}}, {{numbers}}, {{chart}}, {{table}} "
            f"or {{field, ...}}; it has {', '.join(map(str, data)) or 'nothing'}."
        )
    ((name, value),) = data.items()
    return makers[name](value, f"{what} {name}")


# ── buttons ────────────────────────────────────────────────────────────────


def _readable(name: str) -> str:
    """``send_updates`` and ``dateTime`` as a label: Send updates, Date time."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ").split()
    return " ".join(words).capitalize() if words else name


def _reference(value: Any, names: Any) -> Optional[str]:
    """The field ``value`` stands for (``"$subject"``), or None when it is
    plain text. A price such as ``$100`` is text."""
    match = _REFERENCE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    if match[1] not in names:
        raise ValueError(
            f"{value} names no field of this card. Its fields: "
            f"{', '.join(names) or 'none'}."
        )
    return match[1]


def _walk(value: Any, path: Tuple[str, ...], names: Any):
    """Every single value in ``value``, as (path, value, field name)."""
    if isinstance(value, dict) and value:
        for key, item in value.items():
            yield from _walk(item, (*path, str(key)), names)
    elif isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value):
        for n, item in enumerate(value, 1):
            # The only one of its kind needs no number.
            yield from _walk(item, (*path, str(n)) if len(value) > 1 else path, names)
    else:
        yield path, value, _reference(value, names)


def _shown_value(value: Any) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(_shown_value(v) for v in value) or "None"
    if value is None or value == {}:
        return "None"
    return _shown_text(value) if isinstance(value, str) else str(value)


def _shown_text(text: str) -> str:
    """``text`` with the characters that hide or reorder text spelled out, as
    on an approval card, and a timestamp (2026-12-30T13:00:00+05:30) the way
    people read one, zone included."""
    from app.security.approvals import show_hidden

    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d(:00(\.0+)?)?(Z|[+-]\d\d:\d\d)?", text):
        return show_hidden(text)
    try:
        when = datetime.fromisoformat(re.sub(r"(:00)(\.0+)", r"\1", text).replace("Z", "+00:00"))
    except ValueError:
        return text
    zone = when.strftime("%z")
    zone = f" (UTC{zone[:3]}:{zone[3:]})" if zone.strip("+-0") else " (UTC)" if zone else ""
    return f"{when:%a} {when.day} {when:%b %Y, %H:%M}{zone}"


_PYTHON_TYPES = {
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
    "array": (list,),
    "object": (dict,),
}


def _checked_params(
    params: Dict[str, Any], schema: Dict[str, Any], action: str
) -> Dict[str, Any]:
    unknown = [key for key in params if key not in schema]
    if unknown:
        raise ValueError(
            f"{action} has no {', '.join(map(repr, unknown))}. Its inputs: "
            f"{', '.join(schema)}."
        )
    checked = {}
    for key, value in params.items():
        wanted = schema[key].get("type")
        if wanted == "string" and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = str(value)
        types = _PYTHON_TYPES.get(wanted)
        if types and value is not None and not isinstance(value, str):
            if not isinstance(value, types) or (bool not in types and isinstance(value, bool)):
                raise ValueError(f"{action} {key} must be of type {wanted}.")
        elif types and str not in types and isinstance(value, str) and not value.startswith("$"):
            raise ValueError(f"{action} {key} must be of type {wanted}.")
        if value is not None:
            checked[key] = value
    return checked


def _draft_fields(
    name: str,
    schema: Dict[str, Any],
    params: Dict[str, Any],
    parts: List[Dict[str, Any]],
    alone: bool,
) -> Dict[str, Dict[str, Any]]:
    """The fields the user fills in for this action, by name. Those the agent
    did not make are added to ``parts``, and ``params`` refers to each."""
    fields = {p["name"]: p for p in parts if p["type"] == "field"}
    if "account" in schema and "account" in fields:
        raise ValueError(
            "Leave the account field out: when several accounts are connected, the "
            "card lets the user pick one."
        )
    given = bool(fields)
    # A field named like an input is that input.
    for key in [k for k in fields if k in schema]:
        if key not in params:
            params[key] = f"${key}"
        elif _reference(params[key], fields) != key:
            raise ValueError(
                f"{key} is both a field and a fixed value in params. Leave it out "
                "of params to send what the field holds."
            )

    def add(key: str, value: str) -> Dict[str, Any]:
        field = _field({"field": key, "value": value}, f"field {key}")
        parts.append(field)
        fields[key] = field
        params[key] = f"${key}"
        return field

    for key, spec in schema.items():
        value, required = params.get(key), bool(spec.get("required"))
        if key == "account" or _reference(value, fields) is not None:
            continue
        if required and value in (None, ""):
            # What the action cannot do without, the user fills in.
            if spec.get("type") not in ("string", "integer", "number"):
                raise ValueError(f"{name} needs {key}.")
            field = add(key, "")
            if spec["type"] != "string":
                field["kind"] = "number"
        elif not alone:
            continue
        elif isinstance(value, str) and spec.get("type") == "string":
            # The action's text is editable. One bare word in an optional input
            # is a setting (calendar "primary", updates "all"): the card lists
            # it with the rest.
            if required or not (value.isascii() and value.isalnum()):
                add(key, value)
        elif value is None and not given and (name, key) in _LEFT_OUT:
            add(key, "")["placeholder"] = _LEFT_OUT[name, key]
    return fields


def _set_account(
    account: Account,
    schema: Dict[str, Any],
    params: Dict[str, Any],
    parts: List[Dict[str, Any]],
    fields: Dict[str, Dict[str, Any]],
    alone: bool,
) -> str:
    """Pin the account in ``params``, or let the user pick one when the agent
    named none. Returns the account the card names beside the action."""
    if "account" not in schema or not account.identity:
        return account.label
    if not (alone and account.choices):
        # The account on the card is the one used, whatever is primary later.
        params["account"] = account.identity
        return account.label
    fields["account"] = _field(
        {"field": "account", "value": account.identity, "options": account.choices},
        "account",
    )
    first = next((n for n, p in enumerate(parts) if p["type"] == "field"), len(parts))
    parts.insert(first, fields["account"])
    params["account"] = "$account"
    return ""


def _what_it_sends(
    name: str,
    schema: Dict[str, Any],
    params: Dict[str, Any],
    fields: Dict[str, Dict[str, Any]],
) -> Tuple[List[Dict[str, str]], List[str]]:
    """Every value the action gets: as a row to show, or as the name of the
    field that holds it, whose label then says which input it is."""
    sends = [
        {"label": _readable(key), "value": meaning}
        for (action, key), meaning in _LEFT_OUT.items()
        if action == name and key not in params
    ]
    bound = []
    for path, value, field in _walk(params, (), fields):
        row = " › ".join(_readable(p) for p in (path[1:] if len(path) > 1 else path))
        if field is not None:
            bound.append(field)
        if path == ("account",):
            continue
        if field is None:
            sends.append({"label": row, "value": _shown_value(value)})
            continue
        target = fields[field]
        # The agent's own label stays, next to what the value is really for.
        if target["label"].lower() != row.lower() and not target["label"].endswith(f"({row})"):
            target["label"] = f"{target['label']} ({row})"
        # A field the agent left empty is one it could not fill in.
        target["required"] = not target["placeholder"] and (
            bool(schema[path[0]].get("required")) or not target["value"]
        )
    return sends, bound


def _action_button(
    raw: Dict[str, Any],
    label: str,
    parts: List[Dict[str, Any]],
    find_action: Callable[[str], Optional[ActionInfo]],
    find_account: Callable[[str, Any], Account],
    alone: bool,
) -> Dict[str, Any]:
    """A button that runs an integration's action. ``alone``: it is the card's
    only button, so the card is its draft and the action's text is editable."""
    name = _text(raw.get("action"), "action", 120)
    info = find_action(name)
    if info is None:
        raise ValueError(
            f"{name!r} is not an integration action. A button runs the actions of "
            "connected apps, by their exact name; load the app's action set to see them."
        )
    schema = info.input_schema
    params = _checked_params(
        dict(_need(raw.get("params") or {}, dict, "params")), schema, name
    )
    fields = _draft_fields(name, schema, params, parts, alone)
    account = _set_account(
        find_account(info.integration, params.get("account")),
        schema, params, parts, fields, alone,
    )
    sends, bound = _what_it_sends(name, schema, params, fields)
    return {
        "type": "action",
        "label": label or info.display_name,
        "action": name,
        "params": params,
        "runs": info.display_name,
        "integration": info.integration,
        "account": account,
        "sends": sends,
        "fields": bound,
    }


def _connect_button(raw: Dict[str, Any], label: str) -> Dict[str, Any]:
    """A button that opens the window that connects an app."""
    from craftos_integrations.service import is_connected, list_all

    app = _text(raw.get("connect"), "connect", 60).lower().replace(" ", "_")
    if app not in list_all():
        raise ValueError(f"CraftBot has no integration {app}.")
    if is_connected(app):
        raise ValueError(f"{app} is already connected; go on without this button.")
    return {"type": "connect", "label": label, "integration": app}


def _button(raw: Any, what: str, parts, find_action, find_account, alone) -> Dict[str, Any]:
    data = _need(raw, dict, what)
    label = _text(data.get("label"), f"{what} label", 40, "action" not in data)
    if "action" in data:
        _known(data, ("label", "action", "params"), what)
        return _action_button(data, label, parts, find_action, find_account, alone)
    if "connect" in data:
        _known(data, ("label", "connect"), what)
        return _connect_button(data, label)
    if "url" in data:
        _known(data, ("label", "url"), what)
        url = _text(data.get("url"), f"{what} url", 2000)
        address = urlparse(url)
        if address.scheme not in ("http", "https") or not address.hostname:
            raise ValueError(f"{what} url must be a full web address.")
        return {"type": "link", "label": label, "url": url, "host": address.hostname}
    _known(data, ("label",), what)
    names = [p["name"] for p in parts if p["type"] == "field"]
    return {"type": "reply", "label": label, "fields": names}


def _without_repeats(
    parts: List[Dict[str, Any]], buttons: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """The parts, less any text whose every line the card shows anyway: agents
    like to write a draft out above the fields that hold it."""
    shown = [p["value"] for p in parts if p["type"] == "field"]
    for button in buttons:
        shown += [button.get("account", ""), *(s["value"] for s in button.get("sends", ()))]
    lines = {line.strip() for value in shown for line in value.splitlines()}

    def repeats(text: str) -> bool:
        # "**To:** a@x.com" says what the field To says.
        plain = (line.replace("**", "").strip() for line in text.splitlines())
        return all(
            not line or line in lines or line.partition(":")[2].strip() in lines - {""}
            for line in plain
        )

    return [p for p in parts if p["type"] != "text" or not repeats(p["text"])]


def make_card(
    raw: Any,
    *,
    find_action: Optional[Callable[[str], Optional[ActionInfo]]] = None,
    find_account: Optional[Callable[[str, Any], Account]] = None,
) -> Dict[str, Any]:
    """The agent's card, checked, in the shape the chat stores and draws.

    Blocking (it reads the connected accounts): call it off the event loop.

    Raises:
        ValueError: with a message the agent can act on.
    """
    find_action = find_action or integration_action
    find_account = find_account or connected_account
    data = _need(raw, dict, "card")
    _known(data, ("title", "parts", "buttons"), "card")
    raw_parts = _need(data.get("parts") or [], list, "parts")
    raw_buttons = _need(data.get("buttons") or [], list, "buttons")
    if not raw_parts and not raw_buttons:
        raise ValueError("card is empty: give it parts or buttons.")
    if len(raw_parts) > MAX_PARTS or len(raw_buttons) > MAX_BUTTONS:
        raise ValueError(
            f"A card is small: at most {MAX_PARTS} parts and {MAX_BUTTONS} buttons."
        )
    parts = [_part(part, f"part {n}") for n, part in enumerate(raw_parts, 1)]
    names = [p["name"] for p in parts if p["type"] == "field"]
    if len(set(names)) != len(names):
        raise ValueError("Two fields have the same name.")
    buttons = [
        _button(b, f"button {n}", parts, find_action, find_account, len(raw_buttons) == 1)
        for n, b in enumerate(raw_buttons, 1)
    ]
    used = {name for b in buttons for name in b.get("fields", ())}
    unused = [name for name in names if name not in used]
    if unused:
        raise ValueError(
            f"No button uses the field {', '.join(unused)}. Put it in an action's "
            'params as "$name", or add a button with only a label, which sends the '
            "fields back to you."
        )
    card = {
        "id": uuid.uuid4().hex,
        "title": _text(data.get("title"), "title", 120, False),
        "parts": _without_repeats(parts, buttons),
        "buttons": buttons,
        "state": {"status": "open", "button": None, "values": {}, "error": ""},
    }
    return with_text(card)


def waits(card: Dict[str, Any]) -> bool:
    """Whether the card waits for the user: a button that acts or answers."""
    return any(b["type"] != "link" for b in card["buttons"])


# ── what a button looks up ─────────────────────────────────────────────────


def integration_action(name: str) -> Optional[ActionInfo]:
    """An integration's action by its exact name, or None. Other actions (the
    shell, files, settings) cannot be put behind a button."""
    from agent_core.core.action_framework.registry import ActionRegistry

    found = ActionRegistry().get_action_implementation(name)
    if found is None or not found.metadata.integration:
        return None
    meta = found.metadata
    return ActionInfo(meta.name, meta.display_name, meta.integration, meta.input_schema or {})


def connected_account(integration: str, hint: Any) -> Account:
    """The account an action of this app would use."""
    from craftos_integrations.core.accounts import AccountResolutionError

    from app.integrations import get_system

    accounts = get_system().accounts
    try:
        identity = accounts.resolve(integration, hint)
    except AccountResolutionError as exc:
        raise ValueError(
            f"{exc} Connect it first: a button {{label, connect: '{integration}'}} lets "
            "the user do that."
        ) from None
    connected = accounts.list_accounts(integration)
    alias = next((a.alias for a in connected if a.identity == identity), None)
    choices = [] if hint else [a.identity for a in connected]
    # As many as a choice can show; beyond that the card names the primary one.
    return Account(
        identity,
        f"{identity} ({alias})" if alias else identity,
        choices if 2 <= len(choices) <= 12 else [],
    )


# ── what the user filled in ────────────────────────────────────────────────


def filled(
    card: Dict[str, Any], button: Dict[str, Any], raw: Any
) -> Tuple[Dict[str, str], str]:
    """The card's field values as the user left them, and what is wrong with
    them for this button ("" when nothing is)."""
    raw = raw if isinstance(raw, dict) else {}
    values, problem = {}, ""
    for field in card["parts"]:
        if field["type"] != "field":
            continue
        name = field["name"]
        value = raw.get(name, card["state"]["values"].get(name, field["value"]))
        value = value.strip() if isinstance(value, str) else ""
        values[name] = value[:MAX_VALUE]
        if problem or name not in button.get("fields", ()):
            continue
        if not value and field["required"]:
            problem = f"Fill in {field['label']}."
        elif len(value) > MAX_VALUE:
            problem = f"{field['label']} is too long."
        else:
            problem = check_value(field, value)
    return values, problem


def button_inputs(
    button: Dict[str, Any], values: Dict[str, str], schema: Dict[str, Any]
) -> Dict[str, Any]:
    """The inputs a pressed action button runs with: its params, with each
    ``$name`` replaced by what the field holds. An empty field leaves its
    input out."""

    def fill(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [fill(v) for v in value]
        name = _reference(value, values)
        return value if name is None else values[name]

    inputs = {}
    for key, value in button["params"].items():
        bound = _reference(value, values) is not None
        value = fill(value)
        if bound:
            if value == "":
                continue
            kind = (schema.get(key) or {}).get("type")
            if kind == "integer":
                value = int(float(value))
            elif kind == "number":
                value = float(value)
            elif kind == "boolean":
                value = value.lower() in ("yes", "true", "1", "on")
            elif kind == "array":
                value = [v.strip() for v in re.split(r"[,\n]", value) if v.strip()]
        inputs[key] = value
    return inputs


# ── the card in words ──────────────────────────────────────────────────────


_ENDED = {
    "running": "running",
    "done": "done",
    "failed": "it failed",
    "unknown": "no answer came back, so it may have happened",
    "discarded": "the user discarded the card",
}


def card_text(card: Dict[str, Any]) -> str:
    """The card in words: what the agent remembers, what Copy and Reply take,
    what other chats and the terminal show."""
    lines = [card["title"]] if card["title"] else []
    state = card["state"]
    for part in card["parts"]:
        kind = part["type"]
        if kind == "text":
            lines.append(part["text"])
        elif kind == "numbers":
            lines += [
                f"{i['label']}: {i['value']}" + (f" ({i['note']})" if i["note"] else "")
                for i in part["items"]
            ]
        elif kind == "chart":
            lines.append(
                "; ".join(
                    f"{label}: {part['prefix']}{value}{part['suffix']}"
                    for label, value in zip(part["labels"], part["values"])
                )
            )
        elif kind == "table":
            lines += [" | ".join(row) for row in [part["columns"], *part["rows"]]]
        else:
            value = state["values"].get(part["name"], part["value"])
            lines.append(f"{part['label']}: {value or '(empty)'}")
    for button in card["buttons"]:
        if button["type"] == "action":
            fixed = "".join(f"; {s['label']}: {s['value']}" for s in button["sends"])
            by = f" as {button['account']}" if button["account"] else ""
            lines.append(f"[{button['label']}] {button['runs']}{by}{fixed}")
        elif button["type"] == "link":
            lines.append(f"[{button['label']}] {button['url']}")
        else:
            lines.append(f"[{button['label']}]")
    if state["status"] in _ENDED:
        pressed = state["button"]
        what = f"{card['buttons'][pressed]['label']}: " if pressed is not None else ""
        error = f" ({state['error']})" if state["error"] else ""
        lines.append(f"→ {what}{_ENDED[state['status']]}{error}")
    return "\n".join(lines)


def with_text(card: Dict[str, Any]) -> Dict[str, Any]:
    """The card with its words (``text``) as they are now."""
    return {**card, "text": card_text(card)}
