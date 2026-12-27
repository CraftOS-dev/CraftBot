"""Composio triggers: something that happens in a connected app reaches CraftBot.

Composio Connect (``client.py``) has no triggers. Composio's own command line
gets them for a personal account another way, and this does the same: the user
approves once more in the browser, which hands out a **user API key**, and with
it ``backend.composio.dev`` creates triggers and lets CraftBot listen to their
events (``listener.py``).

That key reaches everything in the user's Composio account, so it is kept
apart from the sign-in (``composio_triggers.json`` in the credentials folder),
never leaves the backend, and is revoked at Composio when triggers are turned
off or the account is disconnected.

The project behind Composio Connect belongs to the user's whole Composio
organisation: colleagues' connections and triggers live in it too. Only
triggers CraftBot made are ever listed, changed or listened to.

This module is the REST side and what is remembered; it knows nothing of the
agent. Functions raise ``TriggerError`` with a message for the user.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import httpx

from ...credentials_store import load_credential, save_credential
from ...logger import get_logger
from .text import error_text

logger = get_logger(__name__)

API_URL = "https://backend.composio.dev/api/v3.1"
APPROVE_URL = "https://dashboard.composio.dev/?cliKey="
TRIGGERS_FILE = "composio_triggers.json"
# What Composio's approval page says is asking.
SOURCE = "CraftBot"

_TIMEOUT = 40.0
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3
# An approval link with less time left than this is replaced by a new one.
_LINK_MARGIN = 120.0
_EVENTS_KEPT = 3600.0
_MAX_PAGES = 40

NOT_ON = "Composio triggers are not turned on."
KEY_LOST = (
    "Composio no longer accepts CraftBot's approval for triggers. Turn triggers "
    "on again in Settings > Integrations > Composio."
)


class TriggerError(Exception):
    """Why a trigger request failed, in words for the user."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


@dataclass
class ComposioTriggers:
    """Per Composio account: ``{key, org_id, project_id, user_id, triggers}``.

    ``triggers``: Composio's trigger id -> ``{app, event, name, app_account,
    instructions, settings, theirs}``. ``theirs``: it existed before CraftBot
    asked for it, so it is not CraftBot's to delete at Composio."""

    accounts: Dict[str, Dict[str, Any]] = field(default_factory=dict)


# ════════════════════════════════════════════════════════════════════════
# What is remembered
# ════════════════════════════════════════════════════════════════════════

_store_lock = threading.RLock()
_watchers: Set[Callable[[], None]] = set()


def watch(changed: Callable[[], None]) -> Callable[[], None]:
    """Call ``changed`` after every change, from any thread. Returns the undo."""
    with _store_lock:
        _watchers.add(changed)

    def stop() -> None:
        with _store_lock:
            _watchers.discard(changed)

    return stop


def remembered(account: str) -> Dict[str, Any]:
    """A copy of what is kept for one Composio account ({} when nothing)."""
    with _store_lock:
        saved = load_credential(TRIGGERS_FILE, ComposioTriggers) or ComposioTriggers()
        return copy.deepcopy(saved.accounts.get(account) or {})


def _change(account: str, edit: Callable[[Dict[str, Any]], None]) -> None:
    with _store_lock:
        saved = load_credential(TRIGGERS_FILE, ComposioTriggers) or ComposioTriggers()
        record = saved.accounts.get(account) or {}
        before = copy.deepcopy(record)
        edit(record)
        if record == before:
            return
        if record:
            saved.accounts[account] = record
        else:
            saved.accounts.pop(account, None)
        save_credential(TRIGGERS_FILE, saved)
        watchers = list(_watchers)
    for changed in watchers:
        try:
            changed()
        except RuntimeError:  # its event loop is closed
            pass


def is_on(account: str) -> bool:
    return bool(remembered(account).get("key"))


def own_triggers(account: str) -> Dict[str, Dict[str, Any]]:
    return remembered(account).get("triggers") or {}


# ════════════════════════════════════════════════════════════════════════
# REST
# ════════════════════════════════════════════════════════════════════════


def send_sync(
    method: str,
    path: str,
    headers: Dict[str, str],
    params: Optional[Dict[str, Any]],
    body: Optional[Dict[str, Any]],
) -> httpx.Response:
    """One request (tests replace this)."""
    return httpx.request(
        method,
        API_URL + path,
        headers=headers,
        params=params,
        json=body,
        timeout=_TIMEOUT,
    )


def _request(
    method: str,
    path: str,
    headers: Dict[str, str],
    *,
    params: Optional[Dict[str, Any]] = None,
    body: Optional[Dict[str, Any]] = None,
    retry: bool = True,
) -> Dict[str, Any]:
    try:
        for attempt in range(_MAX_ATTEMPTS):
            r = send_sync(method, path, headers, params, body)
            last_try = attempt == _MAX_ATTEMPTS - 1
            if r.status_code not in _RETRY_STATUSES or not retry or last_try:
                break
            time.sleep(1.0 + attempt)
    except httpx.HTTPError as e:
        raise TriggerError(f"Couldn't reach Composio: {e or type(e).__name__}") from e
    try:
        data = r.json() if r.content else {}
    except ValueError:
        data = {}
    if r.status_code >= 400:
        reason = error_text(data) or f"error {r.status_code}"
        raise TriggerError(f"Composio refused: {reason}", r.status_code)
    return data if isinstance(data, dict) else {}


def _headers(record: Dict[str, Any]) -> Dict[str, str]:
    out = {"x-user-api-key": record["key"]}
    if record.get("project_id"):
        out["x-org-id"] = record["org_id"]
        out["x-project-id"] = record["project_id"]
    return out


def _call(account: str, method: str, path: str, **kwargs) -> Dict[str, Any]:
    """A request as this account. A key Composio refuses is forgotten; the
    triggers are kept, since they work again after a new approval."""
    record = remembered(account)
    if not record.get("key"):
        raise TriggerError(NOT_ON)
    try:
        return _request(method, path, _headers(record), **kwargs)
    except TriggerError as e:
        if e.status != 401:
            raise
        logger.warning("[COMPOSIO] The trigger key is no longer accepted")

        def drop(now: Dict[str, Any]) -> None:
            if now.get("key") == record["key"]:
                now.pop("key")
                now["lost"] = True

        _change(account, drop)
        raise TriggerError(KEY_LOST, 401) from e


def _pages(account: str, path: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    cursor = None
    for _ in range(_MAX_PAGES):
        page = _call(
            account,
            "GET",
            path,
            params={**params, "limit": 50, **({"cursor": cursor} if cursor else {})},
        )
        items += [i for i in page.get("items") or [] if isinstance(i, dict)]
        cursor = page.get("next_cursor")
        if not cursor:
            break
    return items


# ════════════════════════════════════════════════════════════════════════
# Turning triggers on and off
# ════════════════════════════════════════════════════════════════════════


@dataclass
class Approval:
    id: str
    verifier: str
    code: str
    ends: float  # epoch seconds

    @property
    def shown(self) -> Dict[str, Any]:
        return {"link": APPROVE_URL + self.id, "code": self.code}


_approvals: Dict[str, Approval] = {}
_approval_lock = threading.RLock()


def ask_approval(account: str) -> Dict[str, Any]:
    """The page where the user approves, as ``{link, code}``. While one is open
    it is returned again, so a second ask never cancels the first."""
    with _approval_lock:
        now = _approvals.get(account)
        if now is not None and now.ends - time.time() > _LINK_MARGIN:
            return now.shown
        verifier = secrets.token_urlsafe(32)
        digest = hashlib.sha256(verifier.encode()).digest()
        opened = _request(
            "POST",
            "/cli/create-session",
            {},
            body={
                "scope": "user",
                "source": SOURCE,
                "code_challenge": base64.urlsafe_b64encode(digest)
                .rstrip(b"=")
                .decode(),
                "code_challenge_method": "S256",
            },
            retry=False,
        )
        session = str(opened.get("id") or "")
        # Without the challenge anyone who saw the link could fetch the key.
        bound = opened.get("code_challenge_method") == "S256"
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", session) or not bound:
            raise TriggerError("Composio did not open an approval page. Try again.")
        try:
            ends = datetime.fromisoformat(
                str(opened.get("expiresAt")).replace("Z", "+00:00")
            ).timestamp()
        except ValueError:
            ends = time.time() + 600
        now = Approval(session, verifier, str(opened.get("code") or ""), ends)
        _approvals[account] = now
        return now.shown


def open_approval(account: str) -> Dict[str, Any]:
    """``{link, code}`` of the approval the user has open, else {}."""
    with _approval_lock:
        asked = _approvals.get(account)
        return asked.shown if asked is not None else {}


def cancel_approval(account: str) -> None:
    with _approval_lock:
        _approvals.pop(account, None)


def approval_state(
    account: str, email: str, known_accounts: Callable[[], Set[str]]
) -> str:
    """``on``, ``waiting``, ``ran_out`` or ``off`` (nothing was asked).

    The first look after the user approved is the one that gets the key, so
    looks go one at a time. ``email``: the Composio account CraftBot is signed
    in to; an approval by another one is refused. ``known_accounts``: ids of
    the app accounts CraftBot sees, to tell the user's organisations apart."""
    with _approval_lock:
        if is_on(account):
            _approvals.pop(account, None)
            return "on"
        asked = _approvals.get(account)
        if asked is None:
            return "off"
        if time.time() > asked.ends:
            _approvals.pop(account, None)
            return "ran_out"
        try:
            now = _request(
                "GET",
                "/cli/get-session",
                {"x-cli-session-secret": asked.verifier},
                params={"id": asked.id},
            )
        except TriggerError as e:
            if e.status in (404, 410):
                _approvals.pop(account, None)
                return "ran_out"
            raise
        if now.get("status") != "linked":
            return "waiting"
        _approvals.pop(account, None)
        key = str(now.get("api_key") or "")
        if not key:  # handed out before, in an answer that never arrived
            return "ran_out"
        try:
            who = str((now.get("account") or {}).get("email") or "").strip()
            if email and who and who.lower() != email.strip().lower():
                raise TriggerError(
                    f"That was the Composio account {who}, but CraftBot is connected "
                    f"to {email}. Turn triggers on again and approve with that one."
                )
            place = _find_project(key, known_accounts)
        except Exception:
            _revoke(key)
            raise

        def keep(record: Dict[str, Any]) -> None:
            record.pop("lost", None)
            record.update(key=key, **place)

        _change(account, keep)
        return "on"


def _find_project(key: str, known_accounts: Callable[[], Set[str]]) -> Dict[str, str]:
    """The project behind Composio Connect: ``{org_id, project_id, user_id}``.

    Each organisation has one. Someone in several gets the one that holds the
    app accounts CraftBot already sees."""
    base = {"x-user-api-key": key}
    info = _request("GET", "/auth/session/info", base)
    first = str((((info.get("project") or {}).get("org")) or {}).get("id") or "")
    listed = _request("GET", "/org/list", base).get("organizations") or []
    orgs = list(dict.fromkeys([first, *(str(o.get("id") or "") for o in listed)]))
    orgs = [o for o in orgs if o][:10]
    if not orgs:
        raise TriggerError("Composio named no organisation for this account.")
    known = known_accounts() if len(orgs) > 1 else set()
    fallback: Dict[str, str] = {}
    for org in orgs:
        found = _request(
            "POST", "/org/consumer/project/resolve", {**base, "x-org-id": org}
        )
        place = {
            "org_id": str(found.get("org_id") or org),
            "project_id": str(found.get("project_nano_id") or ""),
            "user_id": str(found.get("consumer_user_id") or ""),
        }
        if not place["project_id"] or not place["user_id"]:
            continue
        fallback = fallback or place
        if not known:
            break
        accounts = _request(
            "GET",
            "/connected_accounts",
            _headers({"key": key, **place}),
            params={"user_ids": place["user_id"], "statuses": "ACTIVE", "limit": 50},
        )
        if known & {i for a in accounts.get("items") or [] for i in _ids(a)}:
            return place
    if not fallback:
        raise TriggerError("Composio offers no triggers for this account.")
    return fallback


def _revoke(key: str) -> bool:
    try:
        _request("POST", "/api_key_revocation", {}, body={"api_keys": [key]})
        return True
    except TriggerError as e:
        logger.warning(f"[COMPOSIO] Revoking the trigger key failed: {e}")
        return False


def turn_off(account: str) -> None:
    """Delete CraftBot's triggers at Composio, revoke the key, forget both."""
    cancel_approval(account)
    record = remembered(account)
    try:
        if record.get("key"):
            for trigger_id, trigger in (record.get("triggers") or {}).items():
                _delete(account, trigger_id, trigger)
            if not _revoke(record["key"]):
                raise TriggerError(
                    "Composio did not take back the approval. Check your connection "
                    "and try again."
                )
    except TriggerError as e:
        if e.status != 401:  # a key it no longer accepts is already taken back
            raise
    _change(account, dict.clear)


def forget(account: str) -> None:
    """``turn_off`` for an account that is being disconnected: always ends with
    nothing kept here, whatever Composio answers."""
    try:
        turn_off(account)
    except TriggerError as e:
        logger.warning(
            f"[COMPOSIO] Triggers of a disconnected account not cleaned up: {e} "
            "The key can be revoked in the Composio dashboard."
        )
        _change(account, dict.clear)


# ════════════════════════════════════════════════════════════════════════
# The events an app offers
# ════════════════════════════════════════════════════════════════════════

_event_types: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}


def _one_type(schema: Dict[str, Any]) -> Dict[str, Any]:
    """``schema`` with an "X or null" choice reduced to X."""
    for key in ("anyOf", "oneOf"):
        options = [
            s
            for s in schema.get(key) or []
            if isinstance(s, dict) and s.get("type") != "null"
        ]
        if options:
            return {**options[0], **{k: v for k, v in schema.items() if k != key}}
    return schema


def event_settings(config: Any) -> List[Dict[str, Any]]:
    """An event's settings from its JSON schema, the required ones first."""
    config = config if isinstance(config, dict) else {}
    needed = config.get("required") or []
    rows = []
    for key, raw in (config.get("properties") or {}).items():
        if not isinstance(raw, dict) or (raw.get("deprecated") and key not in needed):
            continue
        schema = _one_type(raw)
        kind = schema.get("type")
        kind = (
            next((k for k in kind if k != "null"), "")
            if isinstance(kind, list)
            else kind
        )
        row = {
            "key": key,
            "label": str(schema.get("title") or key.replace("_", " ").capitalize()),
            "type": kind or "string",
            "required": key in needed,
            "help": str(schema.get("description") or "").strip(),
            "default": schema.get("default"),
            "options": schema.get("enum"),
            "example": next(iter(schema.get("examples") or []), None),
        }
        rows.append({k: v for k, v in row.items() if v not in (None, "", [])})
    return sorted(rows, key=lambda row: not row["required"])


def _about(item: Dict[str, Any]) -> str:
    """What an event is, and what the user first sets up in the app for it."""
    parts = [item.get("description")]
    if item.get("requires_webhook_endpoint_setup"):
        parts.append(item.get("instructions"))
    return "\n".join(str(p).strip() for p in parts if p)


def app_events(account: str, app: str) -> List[Dict[str, Any]]:
    """``{event, name, description, instant, settings}`` per event of an app."""
    kept = _event_types.get(app)
    if kept and time.monotonic() - kept[0] < _EVENTS_KEPT:
        return kept[1]
    rows = [
        {
            "event": str(item["slug"]),
            # "New Gmail Message Received Trigger"
            "name": re.sub(r"\s+trigger$", "", item.get("name") or "", flags=re.I)
            or str(item["slug"]),
            "description": _about(item),
            "instant": "webhook" in (item.get("types") or [item.get("type")]),
            "settings": event_settings(item.get("config")),
        }
        for item in _pages(account, "/triggers_types", {"toolkit_slugs": app})
        if item.get("slug")
    ]
    _event_types[app] = (time.monotonic(), rows)
    return rows


def find_event(account: str, app: str, wanted: str) -> Dict[str, Any]:
    """The one event of an app that an id or a name stands for."""
    events = app_events(account, app)
    if not events:
        raise TriggerError(f"Composio has no triggers for {app}.")
    text = (wanted or "").strip().lower()
    for event in events:
        if text in (event["event"].lower(), event["name"].lower()):
            return event
    options = ", ".join(e["event"] for e in events)
    raise TriggerError(f"{app} has no event '{wanted}'. It has: {options}.")


def _typed(row: Dict[str, Any], value: Any) -> Any:
    kind, text = row["type"], str(value).strip()
    if kind == "integer":
        return int(text)
    if kind == "number":
        number = float(text)
        return int(number) if number.is_integer() else number
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        return {"true": True, "false": False}[text.lower()]
    if kind == "array":
        if isinstance(value, list):
            return value
        return [part.strip() for part in text.split(",") if part.strip()]
    if kind == "object":
        value = json.loads(text) if isinstance(value, str) else value
        if not isinstance(value, dict):
            raise ValueError
        return value
    return text


def check_settings(event: Dict[str, Any], given: Any) -> Dict[str, Any]:
    """``given`` with the types the event wants; empty values are left out."""
    if given and not isinstance(given, dict):
        raise TriggerError("`settings` must be an object.")
    rows = {row["key"]: row for row in event["settings"]}
    out: Dict[str, Any] = {}
    for key, value in (given or {}).items():
        if value is None or value == "" or value == []:
            continue
        if key not in rows:
            names = ", ".join(rows) or "none"
            raise TriggerError(
                f"{event['event']} has no setting '{key}'. It has: {names}."
            )
        try:
            out[key] = _typed(rows[key], value)
        except (ValueError, KeyError):
            raise TriggerError(
                f"'{value}' does not fit {rows[key]['label']}."
            ) from None
        options = rows[key].get("options")
        if options and out[key] not in options:
            raise TriggerError(
                f"{rows[key]['label']} is one of: {', '.join(map(str, options))}."
            )
    for key, row in rows.items():
        if row["required"] and key not in out and "default" in row:
            out[key] = row["default"]
    missing = [
        f"{row['label']} ({key})"
        for key, row in rows.items()
        if row["required"] and key not in out
    ]
    if missing:
        raise TriggerError(f"{event['name']} needs: {', '.join(missing)}.")
    return out


# ════════════════════════════════════════════════════════════════════════
# Triggers
# ════════════════════════════════════════════════════════════════════════


def _ids(app_account: Dict[str, Any]) -> Set[str]:
    """The ids one app account goes by: Composio Connect names it by its
    ``word_id`` (gmail_red-castle), this API by its ``ca_`` id."""
    return {str(app_account[k]) for k in ("id", "word_id") if app_account.get(k)}


def _app_account_id(account: str, app: str, wanted: str, only_one: bool) -> str:
    record = remembered(account)
    found = [
        a
        for a in _pages(
            account,
            "/connected_accounts",
            {
                "toolkit_slugs": app,
                "user_ids": record.get("user_id") or "",
                "statuses": "ACTIVE",
            },
        )
        if not a.get("is_disabled")
    ]
    match = next((a for a in found if wanted in _ids(a)), None)
    if match is None and only_one and len(found) == 1:
        match = found[0]
    if match is None:
        raise TriggerError(
            "Composio's trigger approval does not cover this app account. Turn "
            "triggers off and on again, approving in the Composio organisation the "
            "app is connected in."
        )
    return str(match["id"])


def _at_composio(account: str) -> Dict[str, Dict[str, Any]]:
    """The user's triggers at Composio, disabled ones too, by id."""
    user = remembered(account).get("user_id") or ""
    items = _pages(
        account,
        "/trigger_instances/active",
        {"user_ids": user, "show_disabled": "true"},
    )
    return {str(i["id"]): i for i in items if i.get("id")}


def create(
    account: str,
    app: str,
    event: Dict[str, Any],
    settings: Any,
    *,
    app_account: str = "",
    only_one: bool = True,
    instructions: str = "",
) -> str:
    """Turn one event on → its trigger id. The same event with the same
    settings is one trigger at Composio, so asking twice changes only the
    instructions."""
    config = check_settings(event, settings)
    target = _app_account_id(account, app, app_account, only_one)
    before = set(_at_composio(account))
    made = _call(
        account,
        "POST",
        f"/trigger_instances/{event['event']}/upsert",
        body={
            # Both: an account with two-factor sign-in on requires the owner's id.
            "user_id": remembered(account).get("user_id"),
            "connected_account_id": target,
            "trigger_config": config,
        },
    )
    trigger_id = str(made.get("trigger_id") or "")
    if not trigger_id:
        raise TriggerError("Composio did not create the trigger. Try again.")

    def keep(record: Dict[str, Any]) -> None:
        triggers = record.setdefault("triggers", {})
        known = triggers.get(trigger_id)
        theirs = known.get("theirs") if known else trigger_id in before
        triggers[trigger_id] = {
            "app": app,
            "event": event["event"],
            "name": event["name"],
            "app_account": app_account,
            "instructions": instructions.strip(),
            "settings": config,
            **({"theirs": True} if theirs else {}),
        }

    _change(account, keep)
    return trigger_id


def restart(account: str, trigger_id: str) -> str:
    """Turn a trigger Composio stopped or lost on again → its id now."""
    trigger = own_trigger(account, trigger_id)
    now = create(
        account,
        trigger["app"],
        find_event(account, trigger["app"], trigger["event"]),
        trigger.get("settings"),
        app_account=trigger.get("app_account") or "",
        instructions=trigger.get("instructions") or "",
    )
    if now != trigger_id:
        drop(account, trigger_id)
    return now


def list_own(account: str) -> List[Dict[str, Any]]:
    """CraftBot's triggers. ``problem`` says why one no longer reports."""
    own = own_triggers(account)
    if not own:
        return []
    listed = _at_composio(account)
    out = []
    for trigger_id, trigger in own.items():
        now = listed.get(trigger_id)
        row = {"id": trigger_id, **{k: v for k, v in trigger.items() if k != "theirs"}}
        if now is None:
            row["problem"] = "Composio no longer has this trigger."
        elif now.get("disabled_at"):
            row["problem"] = (
                error_text(now.get("disabled_reason"))
                or "Composio stopped this trigger."
            )
        elif now.get("type") == "poll":
            row["checked_every"] = now.get("polling_interval")
        out.append({k: v for k, v in row.items() if v not in (None, "", {})})
    return out


def own_trigger(account: str, trigger_id: str) -> Dict[str, Any]:
    trigger = own_triggers(account).get(trigger_id)
    if trigger is None:
        raise TriggerError(f"CraftBot has no trigger '{trigger_id}'.")
    return trigger


def set_instructions(account: str, trigger_id: str, instructions: str) -> None:
    own_trigger(account, trigger_id)

    def edit(record: Dict[str, Any]) -> None:
        trigger = record.get("triggers", {}).get(trigger_id)
        if trigger is not None:
            trigger["instructions"] = instructions.strip()

    _change(account, edit)


def _delete(account: str, trigger_id: str, trigger: Dict[str, Any]) -> None:
    if not trigger.get("theirs"):
        try:
            _call(account, "DELETE", f"/trigger_instances/manage/{trigger_id}")
        except TriggerError as e:
            if e.status != 404:  # already gone
                raise
    drop(account, trigger_id)


def drop(account: str, trigger_id: str) -> None:
    """Forget a trigger here only."""

    def edit(record: Dict[str, Any]) -> None:
        record.get("triggers", {}).pop(trigger_id, None)

    _change(account, edit)


def delete(account: str, trigger_id: str) -> Dict[str, Any]:
    trigger = own_trigger(account, trigger_id)
    _delete(account, trigger_id, trigger)
    return trigger


def delete_for(account: str, app: str, app_accounts: Iterable[str]) -> None:
    """Delete the triggers of app accounts that were just disconnected."""
    gone = set(app_accounts)
    for trigger_id, trigger in own_triggers(account).items():
        if trigger.get("app") == app and trigger.get("app_account") in gone:
            try:
                _delete(account, trigger_id, trigger)
            except TriggerError as e:
                logger.warning(f"[COMPOSIO] Trigger {trigger_id} not deleted: {e}")
                drop(account, trigger_id)


# ════════════════════════════════════════════════════════════════════════
# The event stream (see listener.py)
# ════════════════════════════════════════════════════════════════════════


def stream_details(account: str) -> Dict[str, str]:
    """``{url, channel}`` of the stream that carries the project's events."""
    found = _call(account, "GET", "/cli/realtime/credentials")
    key, cluster = (
        str(found.get("pusher_key") or ""),
        str(found.get("pusher_cluster") or ""),
    )
    project = remembered(account).get("project_id")
    # Both go into a host name and a path.
    if not re.fullmatch(r"\w{4,64}", key) or not re.fullmatch(
        r"[a-z0-9-]{2,24}", cluster
    ):
        raise TriggerError("Composio sent no usable event stream.")
    if found.get("project_id") != project:
        raise TriggerError("Composio opened the event stream of another project.")
    return {
        "url": (
            f"wss://ws-{cluster}.pusher.com/app/{key}"
            "?protocol=7&client=craftbot&version=1.0"
        ),
        "channel": f"private-cli-{project}",
    }


def stream_auth(account: str, channel: str, socket_id: str) -> str:
    found = _call(
        account,
        "POST",
        "/cli/realtime/auth",
        body={"channel_name": channel, "socket_id": socket_id},
    )
    if not found.get("auth"):
        raise TriggerError("Composio refused the event stream.")
    return str(found["auth"])
