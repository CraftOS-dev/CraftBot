"""monday.com client: the platform GraphQL API at api.monday.com/v2.

One POST per request (JSON body ``{query, variables}``), the ``API-Version``
header pinned on every call, and the ``Authorization`` header carrying a
personal API token as-is or an OAuth 2.1 access token as ``Bearer``.
Files go to ``/v2/file`` as GraphQL multipart (``variables[file]``).

Errors arrive as HTTP 200 with an ``errors`` list whose
``extensions.code`` names the cause. Rate limits (per-minute complexity
budget, minute and concurrency limits, 429) are retried after
``retry_in_seconds`` or ``Retry-After``; the daily call limit is reported,
never retried. OAuth tokens refresh ahead of expiry and once on a 401;
monday rotates refresh tokens on every use, so refreshes are serialized.

Agent-facing helpers live here too: column values given by column title
with plain values ("Status": "Done", "Due": "2026-12-10", "Owner":
"ada@example.com") are turned into monday's per-type JSON, and items come
back as ``{column title: text}``.
"""

from __future__ import annotations

import asyncio
import html
import json
import mimetypes
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...config import ConfigStore
from ...logger import get_logger

logger = get_logger(__name__)

API_URL = "https://api.monday.com/v2"
FILE_URL = "https://api.monday.com/v2/file"
# Pinned: a dated version never changes under us (monday ships quarterly).
API_VERSION = "2026-10"
AUTHORIZE_URL = "https://auth.monday.com/oauth2/authorize"
TOKEN_URL = "https://auth.monday.com/oauth_ms/oauth/token"
MONDAY_CLIENT_ID_KEY = "MONDAY_SHARED_CLIENT_ID"
MONDAY_CLIENT_SECRET_KEY = "MONDAY_SHARED_CLIENT_SECRET"

API_TIMEOUT = 60.0
_UPLOAD_TIMEOUT = httpx.Timeout(60.0, write=900.0)
_DOWNLOAD_TIMEOUT = httpx.Timeout(60.0, read=300.0)
_REFRESH_MARGIN = 300.0
_MAX_ATTEMPTS = 4
_MAX_WAIT = 60.0
_COLUMNS_TTL = 120.0
# Rate-limit codes worth a wait-and-retry (monday's extensions.code values).
_RETRY_CODES = {
    "COMPLEXITY_BUDGET_EXHAUSTED",
    "ComplexityException",
    "RATE_LIMIT_EXCEEDED",
    "MINUTE_LIMIT_EXCEEDED",
    "CONCURRENCY_LIMIT_EXCEEDED",
    "IP_RATE_LIMIT_EXCEEDED",
    "RESOURCE_PROTECTION_LIMIT_EXCEEDED",
}
_DAILY_LIMIT_CODE = "DAILY_LIMIT_EXCEEDED"


@dataclass
class MondayCredential:
    access_token: str = ""
    # "token" (personal API token) or "oauth" (OAuth 2.1 grant).
    auth_kind: str = "token"
    refresh_token: str = ""
    # Epoch seconds the OAuth access token stops working; 0 = never.
    token_expiry: float = 0.0
    user_id: str = ""
    email: str = ""
    name: str = ""
    account_id: str = ""
    account_name: str = ""
    account_slug: str = ""
    # Plan tier (free, basic, standard, pro, enterprise): sets the default
    # listener interval, since monday caps API calls per day by plan.
    tier: str = ""


@dataclass
class MondayConfig:
    """Runtime knobs, read fresh from ``monday_config.json``."""

    # Report the user's monday.com notifications (mentions, assignments,
    # replies, due dates) to the agent.
    notifications: bool = True
    # Boards (names, ids or links) whose changes are reported.
    watch_boards: List[str] = field(default_factory=list)
    # Also report board changes made by the connected user.
    include_my_changes: bool = False
    # Minutes between checks; 0 = by plan (each check is one API call).
    check_minutes: int = 0


MONDAY = IntegrationSpec(
    name="monday",
    cred_class=MondayCredential,
    cred_file="monday.json",
    platform_id="monday",
)


# ════════════════════════════════════════════════════════════════════════
# Small helpers
# ════════════════════════════════════════════════════════════════════════


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value).strip()


def auth_header(token: str, kind: str) -> str:
    """Personal tokens go as-is; OAuth access tokens as ``Bearer``."""
    return f"Bearer {token}" if kind == "oauth" else token


def _errors_of(body: Any) -> List[Dict[str, Any]]:
    if not isinstance(body, dict):
        return []
    errors = [e for e in (body.get("errors") or []) if isinstance(e, dict)]
    if body.get("error_message") or body.get("error_code"):
        errors.append(
            {
                "message": body.get("error_message") or body.get("error_code"),
                "extensions": {"code": body.get("error_code")},
            }
        )
    return errors


def _code(error: Dict[str, Any]) -> str:
    ext = error.get("extensions")
    return str(ext.get("code") or "") if isinstance(ext, dict) else ""


def _retry_seconds(error: Dict[str, Any], response: Optional[httpx.Response]) -> float:
    ext = error.get("extensions") if isinstance(error, dict) else None
    wait = ext.get("retry_in_seconds") if isinstance(ext, dict) else None
    if wait is None and response is not None:
        wait = response.headers.get("Retry-After")
    try:
        return min(_MAX_WAIT, max(1.0, float(wait)))
    except (TypeError, ValueError):
        return 5.0


def _json_value(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return raw
    return raw


def text_to_html(text: str) -> str:
    """Plain text to update HTML: paragraphs on blank lines, line breaks kept."""
    paragraphs = re.split(r"\n\s*\n", (text or "").replace("\r\n", "\n").strip())
    return "".join(
        "<p>" + "<br>".join(html.escape(line) for line in p.split("\n")) + "</p>"
        for p in paragraphs
        if p.strip()
    )


_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_filename(name: str) -> str:
    cleaned = _UNSAFE_NAME.sub("_", Path(name).name).strip(" .")
    return cleaned or "file"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path


# ── column settings and values ──────────────────────────────────────────


def column_labels(column: Dict[str, Any]) -> List[str]:
    """Status or dropdown labels from a column's settings (the current list
    shape and the older ``{"0": "Done"}`` map both appear)."""
    settings = _json_value(column.get("settings"))
    if not isinstance(settings, dict):
        return []
    labels = settings.get("labels")
    if isinstance(labels, dict):
        return [
            str(v) for _, v in sorted(labels.items(), key=lambda kv: str(kv[0])) if v
        ]
    if isinstance(labels, list):
        out = []
        for entry in labels:
            if isinstance(entry, dict):
                name = entry.get("label") or entry.get("name")
                if name and not entry.get("is_deactivated"):
                    out.append(str(name))
            elif isinstance(entry, str):
                out.append(entry)
        return out
    return []


def column_summary(column: Dict[str, Any]) -> Dict[str, Any]:
    out = {
        "id": column.get("id"),
        "title": column.get("title"),
        "type": column.get("type"),
    }
    if column.get("description"):
        out["description"] = column["description"]
    labels = column_labels(column)
    if labels:
        out["labels"] = labels
    return out


def resolve_column(columns: List[Dict[str, Any]], key: str) -> Optional[Dict[str, Any]]:
    """The column a caller means by ``key``: its id, else its exact title,
    else its title ignoring case (only when that is unambiguous)."""
    for col in columns:
        if col.get("id") == key:
            return col
    for col in columns:
        if col.get("title") == key:
            return col
    folded = [c for c in columns if str(c.get("title") or "").lower() == key.lower()]
    return folded[0] if len(folded) == 1 else None


_DATE_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})(?:[ T](\d{1,2}:\d{2}(?::\d{2})?))?")


def _date_value(value: Any) -> Any:
    if isinstance(value, dict):
        return value
    m = _DATE_TIME.match(str(value).strip())
    if not m:
        return str(value)
    out = {"date": m.group(1)}
    if m.group(2):
        t = m.group(2)
        out["time"] = t if t.count(":") == 2 else f"{t}:00"
    return out


def _ids(values: Any) -> List[int]:
    items = values if isinstance(values, list) else [values]
    out = []
    for v in items:
        try:
            out.append(int(str(v).strip()))
        except ValueError:
            continue
    return out


def plain_column_value(col_type: str, value: Any) -> Any:
    """monday's JSON for a plain value in a column of ``col_type``.

    Dicts are taken as monday's own format and pass through. ``None``
    clears the column. People and tags need lookups and are handled by
    the client."""
    if value is None:
        return "" if col_type in ("text", "numbers", "name") else {}
    if isinstance(value, dict):
        return value
    if col_type in ("text", "numbers", "name"):
        return str(value)
    if col_type == "long_text":
        return {"text": str(value)}
    if col_type == "status":
        if isinstance(value, int) and not isinstance(value, bool):
            return {"index": value}
        return {"label": str(value)}
    if col_type == "dropdown":
        labels = value if isinstance(value, list) else [value]
        if all(isinstance(v, int) and not isinstance(v, bool) for v in labels):
            return {"ids": labels}
        return {"labels": [str(v) for v in labels]}
    if col_type == "date":
        return _date_value(value)
    if col_type == "timeline":
        if isinstance(value, list) and len(value) == 2:
            start, end = value
        else:
            parts = re.split(
                r"\s+to\s+|\s*/\s*|\s+-\s+", str(value).strip(), maxsplit=1
            )
            start, end = (parts + [parts[0]])[:2]
        return {"from": str(start).strip()[:10], "to": str(end).strip()[:10]}
    if col_type == "checkbox":
        truthy = value is True or str(value).strip().lower() in (
            "true",
            "yes",
            "1",
            "checked",
            "done",
        )
        return {"checked": "true"} if truthy else {}
    if col_type == "email":
        address = str(value).strip()
        return {"email": address, "text": address}
    if col_type == "link":
        url = str(value).strip()
        return {"url": url, "text": url}
    if col_type == "rating":
        return {"rating": int(value)}
    if col_type == "hour":
        m = re.match(r"^(\d{1,2}):(\d{2})", str(value).strip())
        return {"hour": int(m.group(1)), "minute": int(m.group(2))} if m else str(value)
    if col_type in ("board_relation", "dependency"):
        return {"item_ids": _ids(value)}
    if col_type == "phone":
        return str(value)
    return value


def item_view(item: Dict[str, Any], full: bool = False) -> Dict[str, Any]:
    """An item as the agent reads it: values keyed by column title (empty
    ones left out). ``full`` adds every column with id, type and raw value."""
    values: Dict[str, Any] = {}
    columns: List[Dict[str, Any]] = []
    for cv in item.get("column_values") or []:
        if not isinstance(cv, dict):
            continue
        title = (cv.get("column") or {}).get("title") or cv.get("id")
        text = cv.get("text")
        if text in (None, ""):
            text = cv.get("display_value")
        if text not in (None, ""):
            values[title] = text
        if full:
            columns.append(
                {
                    "id": cv.get("id"),
                    "title": title,
                    "type": cv.get("type"),
                    "text": text or "",
                    "value": _json_value(cv.get("value")),
                }
            )
    out: Dict[str, Any] = {"id": item.get("id"), "name": item.get("name")}
    group = item.get("group") or {}
    if group:
        out["group"] = group.get("title")
        out["group_id"] = group.get("id")
    board = item.get("board") or {}
    if board:
        out["board_id"] = board.get("id")
        out["board"] = board.get("name")
    for key in ("url", "state", "created_at", "updated_at"):
        if item.get(key):
            out[key] = item[key]
    out["values"] = values
    if full:
        out["columns"] = columns
        if item.get("subitems"):
            out["subitems"] = [item_view(s) for s in item["subitems"]]
        if item.get("parent_item"):
            out["parent_item"] = item["parent_item"]
        if item.get("assets"):
            out["files"] = item["assets"]
        if item.get("creator"):
            out["creator"] = (item["creator"] or {}).get("name")
    return out


# ── docs ────────────────────────────────────────────────────────────────

_BLOCK_PREFIX = {
    "large_title": "# ",
    "medium_title": "## ",
    "small_title": "### ",
    "bulleted_list": "- ",
    "numbered_list": "1. ",
    "quote": "> ",
}


def block_text(block: Dict[str, Any]) -> str:
    """One doc block as a line of Markdown-like text."""
    kind = str(block.get("type") or "")
    content = _json_value(block.get("content"))
    if kind == "divider":
        return "---"
    text = ""
    if isinstance(content, dict):
        delta = content.get("deltaFormat") or []
        parts = []
        for op in delta if isinstance(delta, list) else []:
            insert = op.get("insert") if isinstance(op, dict) else None
            if isinstance(insert, str):
                parts.append(insert)
            elif isinstance(insert, dict):
                mention = insert.get("mention") or {}
                parts.append(str(mention.get("text") or mention.get("name") or ""))
        text = "".join(parts).rstrip("\n")
        if kind == "check_list":
            return ("[x] " if content.get("checked") else "[ ] ") + text
    elif isinstance(content, str):
        text = content
    if kind == "code":
        return f"```\n{text}\n```"
    return _BLOCK_PREFIX.get(kind, "") + text


# ── activity ────────────────────────────────────────────────────────────

_EVENTS = {
    "create_pulse": "Item created",
    "delete_pulse": "Item deleted",
    "archive_pulse": "Item archived",
    "restore_pulse": "Item restored",
    "update_name": "Item renamed",
    "move_pulse_into_group": "Item moved to another group",
    "move_pulse_into_board": "Item moved in from another board",
    "move_pulse_from_board": "Item moved to another board",
    "create_group": "Group created",
    "delete_group": "Group deleted",
    "update_group_name": "Group renamed",
    "create_column": "Column added",
    "delete_column": "Column deleted",
    "add_owner": "Owner added",
    "subscribe": "Subscriber added",
}


def _value_text(value: Any) -> str:
    value = _json_value(value)
    if value in (None, "", {}):
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, dict):
        label = value.get("label")
        if isinstance(label, dict):
            return str(label.get("text") or "")
        for key in ("text", "date", "name", "email", "url", "phone"):
            if value.get(key):
                return str(value[key])
        if value.get("personsAndTeams"):
            return f"{len(value['personsAndTeams'])} person(s)"
        if value.get("checked") is not None:
            return "checked" if str(value["checked"]).lower() == "true" else "unchecked"
    return json.dumps(value, ensure_ascii=False)[:80]


def activity_line(log: Dict[str, Any]) -> str:
    """One activity log entry as a sentence."""
    event = str(log.get("event") or "")
    data = _json_value(log.get("data"))
    data = data if isinstance(data, dict) else {}
    item = data.get("pulse_name") or data.get("name") or ""
    if event == "update_column_value":
        column = data.get("column_title") or data.get("column_id") or "a column"
        new = data.get("textual_value") or _value_text(data.get("value"))
        old = data.get("previous_textual_value") or _value_text(
            data.get("previous_value")
        )
        change = f"{old or 'empty'} -> {new or 'empty'}"
        return (
            f"{item}: {column} changed ({change})"
            if item
            else f"{column} changed ({change})"
        )
    if event == "update_name":
        prev = data.get("previous_value") or data.get("previous_name")
        new = data.get("value") or data.get("name") or item
        return f"Item renamed: {_value_text(prev) or '?'} -> {_value_text(new)}"
    label = (
        _EVENTS.get(event)
        or event.replace("pulse", "item").replace("_", " ").capitalize()
    )
    dest = data.get("dest_group")
    group = (dest.get("title") if isinstance(dest, dict) else None) or data.get(
        "group_title"
    )
    out = f"{label}: {item}" if item else label
    if group and event == "move_pulse_into_group":
        out += f" (to {group})"
    return out


# ════════════════════════════════════════════════════════════════════════
# Sync helpers (connect time)
# ════════════════════════════════════════════════════════════════════════

ME_QUERY = "query { me { id name email account { id name slug tier } } }"


def fetch_me_sync(token: str, kind: str) -> Dict[str, Any]:
    """``me`` for a token: ``{ok, result}`` or ``{error, details}``."""
    try:
        r = httpx.post(
            API_URL,
            json={"query": ME_QUERY},
            headers={
                "Authorization": auth_header(token, kind),
                "API-Version": API_VERSION,
                "Content-Type": "application/json",
            },
            timeout=30.0,
        )
    except Exception as e:
        return {"error": f"Couldn't reach monday.com: {e}"}
    if r.status_code == 401:
        return {"error": "unauthorized", "details": {"status": 401}}
    try:
        body = r.json()
    except ValueError:
        return {
            "error": f"monday.com answered {r.status_code}",
            "details": r.text[:200],
        }
    errors = _errors_of(body)
    me = ((body or {}).get("data") or {}).get("me") if isinstance(body, dict) else None
    if errors or not me:
        message = "; ".join(str(e.get("message")) for e in errors) or "no user returned"
        return {
            "error": message,
            "details": {"status": r.status_code, "errors": errors},
        }
    return {"ok": True, "result": me}


def credential_from_me(
    token: str, kind: str, me: Dict[str, Any], **extra: Any
) -> Dict[str, Any]:
    account = me.get("account") or {}
    return asdict(
        MondayCredential(
            access_token=token,
            auth_kind=kind,
            user_id=_text(me.get("id")),
            email=_text(me.get("email")),
            name=_text(me.get("name")),
            account_id=_text(account.get("id")),
            account_name=_text(account.get("name")),
            account_slug=_text(account.get("slug")),
            tier=_text(account.get("tier")).lower(),
            **extra,
        )
    )


# ════════════════════════════════════════════════════════════════════════
# Client
# ════════════════════════════════════════════════════════════════════════

ITEM_FIELDS = """
id name state url created_at updated_at
group { id title }
board { id name }
column_values {
  id type text value column { title }
  ... on MirrorValue { display_value }
  ... on BoardRelationValue { display_value }
  ... on DependencyValue { display_value }
}
"""

ITEM_FULL_FIELDS = (
    ITEM_FIELDS
    + """
creator { name }
parent_item { id name }
assets { id name file_extension file_size }
subitems { id name column_values { id type text column { title } } }
"""
)

UPDATE_FIELDS = """
id text_body created_at item_id
creator { id name }
assets { id name }
replies { id text_body created_at creator { id name } }
"""


@register_client
class MondayClient(BasePlatformClient):
    """monday.com for one account (see ``provider.py``)."""

    spec = MONDAY
    PLATFORM_ID = MONDAY.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[MondayCredential] = None
        self._persist = None
        self._refresh_lock = threading.Lock()
        self._columns: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._item_boards: Dict[str, str] = {}

    # ── credential plumbing ──────────────────────────────────────────────

    def bind_credential(self, credential: Dict[str, Any], persist) -> None:
        known = set(MondayCredential.__dataclass_fields__)
        self._cred = MondayCredential(
            **{k: v for k, v in (credential or {}).items() if k in known}
        )
        self._persist = persist

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> MondayCredential:
        if self._cred is None:
            raise RuntimeError("monday client used before bind_credential()")
        return self._cred

    @property
    def user_id(self) -> str:
        return self._cred.user_id if self._cred else ""

    @property
    def tier(self) -> str:
        return self._cred.tier if self._cred else ""

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Dict[str, Any]:
        return {
            "error": "monday.com has no messaging; post an update on an item instead."
        }

    # ── token lifecycle (OAuth only; personal tokens never expire) ───────

    def _refresh_sync(self, seen_token: str = "") -> bool:
        cred = self._load()
        with self._refresh_lock:
            if seen_token and cred.access_token != seen_token:
                return True  # another call refreshed while we waited
            if cred.auth_kind != "oauth" or not cred.refresh_token:
                return False
            client_id = ConfigStore.get_oauth(MONDAY_CLIENT_ID_KEY)
            secret = ConfigStore.get_oauth(MONDAY_CLIENT_SECRET_KEY)
            if not (client_id and secret):
                logger.warning(
                    "[MONDAY] Cannot refresh: CraftBot's monday app is not configured."
                )
                return False
            try:
                r = httpx.post(
                    TOKEN_URL,
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": cred.refresh_token,
                        "client_id": client_id,
                        "client_secret": secret,
                    },
                    timeout=30.0,
                )
            except Exception as e:
                logger.warning(f"[MONDAY] Token refresh failed: {e}")
                return False
            if r.status_code != 200:
                logger.warning(
                    f"[MONDAY] Token refresh failed ({r.status_code}): {r.text[:200]}"
                )
                return False
            data = r.json()
            if not data.get("access_token"):
                return False
            cred.access_token = data["access_token"]
            # Refresh tokens rotate and are single use: keep the new one now.
            cred.refresh_token = data.get("refresh_token") or cred.refresh_token
            expires_in = float(data.get("expires_in") or 0)
            cred.token_expiry = time.time() + expires_in if expires_in else 0.0
            if self._persist:
                self._persist(asdict(cred))
            return True

    def _token_sync(self) -> str:
        cred = self._load()
        if (
            cred.auth_kind == "oauth"
            and cred.token_expiry
            and time.time() > cred.token_expiry - _REFRESH_MARGIN
        ):
            self._refresh_sync(cred.access_token)
        return cred.access_token

    # ── transport ────────────────────────────────────────────────────────

    def _headers(self, token: str) -> Dict[str, str]:
        return {
            "Authorization": auth_header(token, self._load().auth_kind),
            "API-Version": API_VERSION,
        }

    def _request_sync(self, send) -> Dict[str, Any]:
        """Run ``send(headers)`` with refresh on 401 and rate-limit retries;
        returns ``{ok, result: data, warnings?}`` or ``{error, details}``."""
        refreshed = False
        last_error: Dict[str, Any] = {"error": "monday.com request failed"}
        for attempt in range(_MAX_ATTEMPTS):
            token = self._token_sync()
            try:
                r = send(self._headers(token))
            except Exception as e:
                return {"error": f"monday.com request failed: {e}"}
            if r.status_code == 401:
                cred = self._load()
                if cred.auth_kind == "oauth" and not refreshed:
                    refreshed = True
                    if self._refresh_sync(token):
                        continue
                return {
                    "error": "monday.com rejected the sign-in. Reconnect monday.com in Settings.",
                    "details": {"status": 401},
                }
            if r.status_code == 429 or r.status_code >= 500:
                last_error = {
                    "error": f"monday.com is busy ({r.status_code}); try again shortly.",
                    "details": {"status": r.status_code},
                }
                if attempt < _MAX_ATTEMPTS - 1:
                    time.sleep(_retry_seconds({}, r))
                    continue
                return last_error
            try:
                body = r.json()
            except ValueError:
                return {
                    "error": f"monday.com answered {r.status_code}",
                    "details": {"status": r.status_code, "body": r.text[:300]},
                }
            errors = _errors_of(body)
            codes = {_code(e) for e in errors}
            if codes & _RETRY_CODES and attempt < _MAX_ATTEMPTS - 1:
                time.sleep(
                    _retry_seconds(
                        next(e for e in errors if _code(e) in _RETRY_CODES), r
                    )
                )
                continue
            data = body.get("data") if isinstance(body, dict) else None
            if errors:
                message = "; ".join(str(e.get("message") or _code(e)) for e in errors)
                if _DAILY_LIMIT_CODE in codes:
                    message = (
                        "monday.com's daily API limit for this account's plan is used up; "
                        "it resets at midnight UTC."
                    )
                has_data = isinstance(data, dict) and any(
                    v is not None for v in data.values()
                )
                if not has_data:
                    return {"error": message, "details": {"errors": errors}}
                return {"ok": True, "result": data, "warnings": [message]}
            if r.status_code != 200:
                return {
                    "error": f"monday.com answered {r.status_code}",
                    "details": {"status": r.status_code, "body": r.text[:300]},
                }
            return {"ok": True, "result": data if data is not None else {}}
        return last_error

    def _gql_sync(
        self, query: str, variables: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        payload = {"query": query, "variables": variables or {}}
        return self._request_sync(
            lambda headers: httpx.post(
                API_URL,
                json=payload,
                headers={**headers, "Content-Type": "application/json"},
                timeout=API_TIMEOUT,
            )
        )

    async def gql(
        self, query: str, variables: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(self._gql_sync, query, variables)

    async def _field(
        self, query: str, variables: Dict[str, Any], key: str
    ) -> Dict[str, Any]:
        """Run ``query`` and return its ``key`` field as the result."""
        res = await self.gql(query, variables)
        if "error" in res:
            return res
        out: Dict[str, Any] = {"ok": True, "result": (res["result"] or {}).get(key)}
        if res.get("warnings"):
            out["warnings"] = res["warnings"]
        return out

    # ── lookups ──────────────────────────────────────────────────────────

    async def board_columns(self, board_id: str, fresh: bool = False) -> Dict[str, Any]:
        board_id = str(board_id)
        cached = self._columns.get(board_id)
        if cached and not fresh and time.time() - cached[0] < _COLUMNS_TTL:
            return {"ok": True, "result": cached[1]}
        res = await self.gql(
            "query ($b: [ID!]) { boards(ids: $b) { id columns { id title type description settings } } }",
            {"b": [board_id]},
        )
        if "error" in res:
            return res
        boards = res["result"].get("boards") or []
        if not boards:
            return {"error": f"No monday.com board {board_id} (or no access to it)."}
        columns = boards[0].get("columns") or []
        self._columns[board_id] = (time.time(), columns)
        return {"ok": True, "result": columns}

    async def item_board(self, item_id: str) -> Dict[str, Any]:
        item_id = str(item_id)
        if item_id in self._item_boards:
            return {"ok": True, "result": self._item_boards[item_id]}
        res = await self.gql(
            "query ($i: [ID!]) { items(ids: $i) { id board { id } } }", {"i": [item_id]}
        )
        if "error" in res:
            return res
        items = res["result"].get("items") or []
        if not items or not (items[0].get("board") or {}).get("id"):
            return {"error": f"No monday.com item {item_id} (or no access to it)."}
        board_id = str(items[0]["board"]["id"])
        self._item_boards[item_id] = board_id
        return {"ok": True, "result": board_id}

    async def _people_ids(self, values: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
        """``personsAndTeams`` entries for emails, names, ids or "me"."""
        wanted = (
            values
            if isinstance(values, list)
            else [v.strip() for v in str(values).split(",") if v.strip()]
        )
        people: List[Dict[str, Any]] = []
        missing: List[str] = []
        emails = [w for w in wanted if isinstance(w, str) and "@" in w]
        by_email: Dict[str, str] = {}
        if emails:
            res = await self.gql(
                "query ($e: [String!]) { users(emails: $e, limit: 100) { id email } }",
                {"e": emails},
            )
            for u in (res.get("result") or {}).get("users") or []:
                by_email[str(u.get("email") or "").lower()] = str(u.get("id"))
        for w in wanted:
            text = str(w).strip()
            if text.lower() == "me" and self.user_id:
                people.append({"id": int(self.user_id), "kind": "person"})
            elif text.isdigit():
                people.append({"id": int(text), "kind": "person"})
            elif "@" in text:
                found = by_email.get(text.lower())
                if found:
                    people.append({"id": int(found), "kind": "person"})
                else:
                    missing.append(text)
            else:
                res = await self.gql(
                    "query ($n: String) { users(name: $n, limit: 5) { id name } }",
                    {"n": text},
                )
                users = (res.get("result") or {}).get("users") or []
                exact = [
                    u for u in users if str(u.get("name") or "").lower() == text.lower()
                ]
                pick = exact or (users if len(users) == 1 else [])
                if pick:
                    people.append({"id": int(pick[0]["id"]), "kind": "person"})
                else:
                    missing.append(text)
        return people, missing

    async def _tag_ids(self, board_id: str, values: Any) -> List[int]:
        names = (
            values
            if isinstance(values, list)
            else [v.strip() for v in str(values).split(",") if v.strip()]
        )
        ids = []
        for name in names:
            if str(name).isdigit():
                ids.append(int(name))
                continue
            res = await self.gql(
                "mutation ($n: String, $b: ID) { create_or_get_tag(tag_name: $n, board_id: $b) { id } }",
                {"n": str(name), "b": board_id},
            )
            tag = (res.get("result") or {}).get("create_or_get_tag") or {}
            if tag.get("id"):
                ids.append(int(tag["id"]))
        return ids

    async def column_values_json(
        self, board_id: str, values: Dict[str, Any]
    ) -> Dict[str, Any]:
        """``{column title or id: plain value}`` to monday's column_values
        JSON for ``board_id``. Unknown columns are an error naming the
        board's columns."""
        if not values:
            return {"ok": True, "result": {}}
        cols = await self.board_columns(board_id)
        if "error" in cols:
            return cols
        columns = cols["result"]
        out: Dict[str, Any] = {}
        unknown: List[str] = []
        problems: List[str] = []
        for key, value in values.items():
            if key == "name":
                out["name"] = str(value)
                continue
            col = resolve_column(columns, str(key))
            if col is None:
                unknown.append(str(key))
                continue
            col_type = str(col.get("type") or "")
            if (
                col_type in ("people", "person")
                and value is not None
                and not isinstance(value, dict)
            ):
                people, missing = await self._people_ids(value)
                if missing:
                    problems.append(
                        f"{col.get('title')}: no monday.com user {', '.join(missing)}"
                    )
                if col_type == "person":  # legacy single-person column
                    out[col["id"]] = {"id": people[0]["id"]} if people else {}
                else:
                    out[col["id"]] = {"personsAndTeams": people}
            elif (
                col_type == "tags" and value is not None and not isinstance(value, dict)
            ):
                out[col["id"]] = {"tag_ids": await self._tag_ids(board_id, value)}
            elif col_type == "file" and value is None:
                out[col["id"]] = {"clear_all": True}
            else:
                try:
                    out[col["id"]] = plain_column_value(col_type, value)
                except (TypeError, ValueError) as e:
                    problems.append(f"{col.get('title')}: {e}")
        if unknown:
            return {
                "error": f"Unknown column(s) {', '.join(unknown)} on this board.",
                "details": {"columns": [column_summary(c) for c in columns]},
            }
        if problems:
            return {"error": "; ".join(problems)}
        return {"ok": True, "result": out}

    # ── account, people, places ──────────────────────────────────────────

    async def get_account(self) -> Dict[str, Any]:
        return await self._field(
            "query { me { id name email title kind time_zone_identifier "
            "account { id name slug tier plan { tier max_users period } } } }",
            {},
            "me",
        )

    async def list_users(
        self,
        name: Optional[str] = None,
        emails: Optional[List[str]] = None,
        kind: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        return await self._field(
            "query ($n: String, $e: [String!], $k: UserKind, $l: Int) { users(name: $n, "
            "emails: $e, kind: $k, limit: $l) { id name email title kind status } }",
            {
                "n": name,
                "e": emails or None,
                "k": kind,
                "l": min(int(limit or 100), 500),
            },
            "users",
        )

    async def list_teams(self) -> Dict[str, Any]:
        return await self._field(
            "query { teams { id name users { id name email } } }", {}, "teams"
        )

    async def list_workspaces(self, limit: int = 100) -> Dict[str, Any]:
        return await self._field(
            "query ($l: Int) { workspaces(limit: $l, state: active) { id name kind description } }",
            {"l": min(int(limit or 100), 100)},
            "workspaces",
        )

    async def create_workspace(
        self, name: str, kind: str = "open", description: Optional[str] = None
    ) -> Dict[str, Any]:
        return await self._field(
            "mutation ($n: String!, $k: WorkspaceKind!, $d: String) { create_workspace("
            "name: $n, kind: $k, description: $d) { id name kind } }",
            {"n": name, "k": kind, "d": description},
            "create_workspace",
        )

    async def list_folders(self, workspace_id: str) -> Dict[str, Any]:
        return await self._field(
            "query ($w: [ID]) { folders(workspace_ids: $w, limit: 100) { id name color "
            "parent { id name } children { id name } } }",
            {"w": [str(workspace_id)]},
            "folders",
        )

    async def create_folder(
        self, workspace_id: str, name: str, parent_folder_id: Optional[str] = None
    ) -> Dict[str, Any]:
        return await self._field(
            "mutation ($w: ID, $n: String!, $p: ID) { create_folder(workspace_id: $w, "
            "name: $n, parent_folder_id: $p) { id name } }",
            {"w": str(workspace_id), "n": name, "p": parent_folder_id},
            "create_folder",
        )

    async def run_graphql(
        self, query: str, variables: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        return await self.gql(query, variables)

    # ── boards, groups, columns ──────────────────────────────────────────

    async def list_boards(
        self,
        workspace_id: Optional[str] = None,
        limit: int = 50,
        page: int = 1,
        archived: bool = False,
    ) -> Dict[str, Any]:
        res = await self.gql(
            "query ($w: [ID], $l: Int, $p: Int, $s: State) { boards(workspace_ids: $w, "
            "limit: $l, page: $p, state: $s, order_by: used_at) { id name description type "
            "board_kind state items_count url updated_at workspace { id name } board_folder_id } }",
            {
                "w": [str(workspace_id)] if workspace_id else None,
                "l": min(int(limit or 50), 500),
                "p": max(int(page or 1), 1),
                "s": "archived" if archived else "active",
            },
        )
        if "error" in res:
            return res
        boards = [
            b
            for b in res["result"].get("boards") or []
            if b.get("type") not in ("sub_items_board", "document")
        ]
        return {"ok": True, "result": boards}

    async def get_board(self, board_id: str) -> Dict[str, Any]:
        res = await self.gql(
            "query ($b: [ID!]) { boards(ids: $b) { id name description url state board_kind "
            "items_count updated_at workspace { id name } owners { id name } "
            "groups { id title color position archived } "
            "columns { id title type description settings } } }",
            {"b": [str(board_id)]},
        )
        if "error" in res:
            return res
        boards = res["result"].get("boards") or []
        if not boards:
            return {"error": f"No monday.com board {board_id} (or no access to it)."}
        board = dict(boards[0])
        columns = board.pop("columns", None) or []
        self._columns[str(board_id)] = (time.time(), columns)
        board["columns"] = [column_summary(c) for c in columns]
        return {"ok": True, "result": board}

    async def create_board(
        self,
        name: str,
        kind: str = "public",
        workspace_id: Optional[str] = None,
        folder_id: Optional[str] = None,
        template_id: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self._field(
            "mutation ($n: String!, $k: BoardKind!, $w: ID, $f: ID, $t: ID, $d: String) { "
            "create_board(board_name: $n, board_kind: $k, workspace_id: $w, folder_id: $f, "
            "template_id: $t, description: $d) { id name url } }",
            {
                "n": name,
                "k": kind,
                "w": workspace_id,
                "f": folder_id,
                "t": template_id,
                "d": description,
            },
            "create_board",
        )

    async def update_board(
        self,
        board_id: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:
        changes = [
            (a, v)
            for a, v in (("name", name), ("description", description))
            if v is not None
        ]
        if not changes:
            return {"error": "Give name, description, or both."}
        for attribute, value in changes:
            res = await self.gql(
                "mutation ($b: ID!, $a: BoardAttributes!, $v: String!) { update_board("
                "board_id: $b, board_attribute: $a, new_value: $v) }",
                {"b": str(board_id), "a": attribute, "v": value},
            )
            if "error" in res:
                return res
        return {
            "ok": True,
            "result": {"board_id": str(board_id), "updated": [a for a, _ in changes]},
        }

    async def duplicate_board(
        self,
        board_id: str,
        name: Optional[str] = None,
        with_items: bool = True,
        with_updates: bool = False,
        workspace_id: Optional[str] = None,
        folder_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        kind = (
            "duplicate_board_with_pulses_and_updates"
            if with_items and with_updates
            else "duplicate_board_with_pulses"
            if with_items
            else "duplicate_board_with_structure"
        )
        res = await self._field(
            "mutation ($b: ID!, $t: DuplicateBoardType!, $n: String, $w: ID, $f: ID) { "
            "duplicate_board(board_id: $b, duplicate_type: $t, board_name: $n, "
            "workspace_id: $w, folder_id: $f) { board { id name url } } }",
            {
                "b": str(board_id),
                "t": kind,
                "n": name,
                "w": workspace_id,
                "f": folder_id,
            },
            "duplicate_board",
        )
        if "error" in res:
            return res
        return {"ok": True, "result": (res["result"] or {}).get("board")}

    async def archive_board(self, board_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($b: ID!) { archive_board(board_id: $b) { id state } }",
            {"b": str(board_id)},
            "archive_board",
        )

    async def delete_board(self, board_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($b: ID!) { delete_board(board_id: $b) { id } }",
            {"b": str(board_id)},
            "delete_board",
        )

    async def create_group(
        self, board_id: str, name: str, color: Optional[str] = None
    ) -> Dict[str, Any]:
        return await self._field(
            "mutation ($b: ID!, $n: String!, $c: String) { create_group(board_id: $b, "
            "group_name: $n, group_color: $c) { id title } }",
            {"b": str(board_id), "n": name, "c": color},
            "create_group",
        )

    async def update_group(
        self,
        board_id: str,
        group_id: str,
        title: Optional[str] = None,
        color: Optional[str] = None,
    ) -> Dict[str, Any]:
        changes = [
            (a, v) for a, v in (("title", title), ("color", color)) if v is not None
        ]
        if not changes:
            return {"error": "Give title, color, or both."}
        for attribute, value in changes:
            res = await self.gql(
                "mutation ($b: ID!, $g: String!, $a: GroupAttributes!, $v: String!) { "
                "update_group(board_id: $b, group_id: $g, group_attribute: $a, new_value: $v) { id } }",
                {"b": str(board_id), "g": group_id, "a": attribute, "v": value},
            )
            if "error" in res:
                return res
        return {
            "ok": True,
            "result": {"group_id": group_id, "updated": [a for a, _ in changes]},
        }

    async def archive_group(self, board_id: str, group_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($b: ID!, $g: String!) { archive_group(board_id: $b, group_id: $g) { id archived } }",
            {"b": str(board_id), "g": group_id},
            "archive_group",
        )

    async def delete_group(self, board_id: str, group_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($b: ID!, $g: String!) { delete_group(board_id: $b, group_id: $g) { id deleted } }",
            {"b": str(board_id), "g": group_id},
            "delete_group",
        )

    _STATUS_COLORS = (
        "working_orange",
        "done_green",
        "stuck_red",
        "bright_blue",
        "purple",
        "dark_blue",
        "explosive",
    )

    async def create_column(
        self,
        board_id: str,
        title: str,
        column_type: str,
        labels: Optional[List[str]] = None,
        description: Optional[str] = None,
        after_column_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """A column; a status or dropdown column with ``labels`` is created
        with those labels in one step."""
        base = {
            "b": str(board_id),
            "t": title,
            "d": description,
            "a": after_column_id,
        }
        if labels and column_type == "status":
            defaults = {
                "labels": [
                    {
                        "label": str(label)[:30],
                        "color": self._STATUS_COLORS[i % len(self._STATUS_COLORS)],
                        "index": i,
                    }
                    for i, label in enumerate(labels[:40])
                ]
            }
            res = await self._field(
                "mutation ($b: ID!, $t: String!, $d: String, $a: ID, "
                "$defaults: CreateStatusColumnSettingsInput!) { create_status_column("
                "board_id: $b, title: $t, description: $d, after_column_id: $a, "
                "defaults: $defaults) { id title } }",
                {**base, "defaults": defaults},
                "create_status_column",
            )
        elif labels and column_type == "dropdown":
            res = await self._field(
                "mutation ($b: ID!, $t: String!, $d: String, $a: ID, "
                "$defaults: CreateDropdownColumnSettingsInput!) { create_dropdown_column("
                "board_id: $b, title: $t, description: $d, after_column_id: $a, "
                "defaults: $defaults) { id title } }",
                {**base, "defaults": {"labels": [{"label": str(x)} for x in labels]}},
                "create_dropdown_column",
            )
        else:
            res = await self._field(
                "mutation ($b: ID!, $t: String!, $ct: ColumnType!, $d: String, $a: ID) { "
                "create_column(board_id: $b, title: $t, column_type: $ct, description: $d, "
                "after_column_id: $a) { id title type } }",
                {**base, "ct": column_type},
                "create_column",
            )
        self._columns.pop(str(board_id), None)
        return res

    async def rename_column(
        self, board_id: str, column_id: str, title: str
    ) -> Dict[str, Any]:
        self._columns.pop(str(board_id), None)
        return await self._field(
            "mutation ($b: ID!, $c: String!, $t: String!) { change_column_title(board_id: $b, "
            "column_id: $c, title: $t) { id title } }",
            {"b": str(board_id), "c": column_id, "t": title},
            "change_column_title",
        )

    async def delete_column(self, board_id: str, column_id: str) -> Dict[str, Any]:
        self._columns.pop(str(board_id), None)
        return await self._field(
            "mutation ($b: ID!, $c: String!) { delete_column(board_id: $b, column_id: $c) { id } }",
            {"b": str(board_id), "c": column_id},
            "delete_column",
        )

    async def board_activity(
        self, board_id: str, since: Optional[str] = None, limit: int = 50
    ) -> Dict[str, Any]:
        since = since or time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7 * 86400)
        )
        res = await self.gql(
            "query ($b: [ID!], $f: ISO8601DateTime, $l: Int) { boards(ids: $b) { id name "
            "activity_logs(from: $f, limit: $l) { id event entity data user_id created_at } } }",
            {"b": [str(board_id)], "f": since, "l": min(int(limit or 50), 500)},
        )
        if "error" in res:
            return res
        boards = res["result"].get("boards") or []
        if not boards:
            return {"error": f"No monday.com board {board_id} (or no access to it)."}
        logs = boards[0].get("activity_logs") or []
        return {
            "ok": True,
            "result": [
                {
                    "what": activity_line(log),
                    "event": log.get("event"),
                    "user_id": log.get("user_id"),
                    "at": _activity_time(log.get("created_at")),
                }
                for log in logs
            ],
        }

    # ── items ────────────────────────────────────────────────────────────

    async def _people_column_id(self, board_id: str) -> Optional[str]:
        cols = await self.board_columns(board_id)
        for col in cols.get("result") or []:
            if col.get("type") == "people":
                return col.get("id")
        return None

    async def list_items(
        self,
        board_id: str,
        group_id: Optional[str] = None,
        name_contains: Optional[str] = None,
        assigned_to_me: bool = False,
        where: Optional[Dict[str, Any]] = None,
        rules: Optional[List[Dict[str, Any]]] = None,
        limit: int = 50,
        cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Items on a board, narrowed by group, name, assignee, monday
        filter ``rules`` (server side) and ``where`` (column title or id ->
        exact text, checked here)."""
        limit = max(1, min(int(limit or 50), 500))
        query_rules: List[Dict[str, Any]] = list(rules or [])
        if group_id:
            query_rules.append(
                {
                    "column_id": "group",
                    "compare_value": [group_id],
                    "operator": "any_of",
                }
            )
        if name_contains:
            query_rules.append(
                {
                    "column_id": "name",
                    "compare_value": [name_contains],
                    "operator": "contains_text",
                }
            )
        if assigned_to_me:
            people = await self._people_column_id(board_id)
            if not people:
                return {
                    "error": "This board has no people column to filter by assignee."
                }
            query_rules.append(
                {
                    "column_id": people,
                    "compare_value": ["assigned_to_me"],
                    "operator": "any_of",
                }
            )
        checks: List[Tuple[str, List[str]]] = []
        if where:
            cols = await self.board_columns(board_id)
            if "error" in cols:
                return cols
            for key, expected in where.items():
                col = resolve_column(cols["result"], str(key))
                if col is None and str(key) != "name":
                    return {
                        "error": f"Unknown column {key} on this board.",
                        "details": {
                            "columns": [column_summary(c) for c in cols["result"]]
                        },
                    }
                title = "name" if col is None else str(col.get("title"))
                wanted = expected if isinstance(expected, list) else [expected]
                checks.append((title, [str(w).strip().lower() for w in wanted]))

        def matches(item: Dict[str, Any]) -> bool:
            view = item_view(item)
            for title, wanted in checks:
                have = (
                    view["name"] if title == "name" else view["values"].get(title, "")
                )
                if str(have or "").strip().lower() not in wanted:
                    return False
            return True

        found: List[Dict[str, Any]] = []
        next_cursor = cursor
        pages = 0
        page_size = 100 if checks else limit
        while True:
            if next_cursor:
                res = await self.gql(
                    "query ($c: String!, $l: Int) { next_items_page(cursor: $c, limit: $l) { "
                    f"cursor items {{ {ITEM_FIELDS} }} }} }}",
                    {"c": next_cursor, "l": page_size},
                )
                page = (
                    (res.get("result") or {}).get("next_items_page")
                    if "error" not in res
                    else None
                )
            else:
                params = (
                    {"rules": query_rules, "operator": "and"} if query_rules else None
                )
                res = await self.gql(
                    "query ($b: [ID!], $l: Int, $q: ItemsQuery) { boards(ids: $b) { "
                    "items_page(limit: $l, query_params: $q) { "
                    f"cursor items {{ {ITEM_FIELDS} }} }} }} }}",
                    {"b": [str(board_id)], "l": page_size, "q": params},
                )
                boards = (
                    (res.get("result") or {}).get("boards")
                    if "error" not in res
                    else None
                )
                if "error" not in res and not boards:
                    return {
                        "error": f"No monday.com board {board_id} (or no access to it)."
                    }
                page = (boards[0] or {}).get("items_page") if boards else None
            if "error" in res:
                return res
            page = page or {}
            items = page.get("items") or []
            found.extend(item_view(i) for i in items if matches(i))
            next_cursor = page.get("cursor")
            pages += 1
            if not checks or len(found) >= limit or not next_cursor or pages >= 5:
                break
        return {
            "ok": True,
            "result": {
                "items": found[:limit],
                "count": len(found[:limit]),
                "cursor": next_cursor,
            },
        }

    async def search_items(
        self,
        text: str,
        board_ids: Optional[List[str]] = None,
        limit: int = 25,
    ) -> Dict[str, Any]:
        """Items whose name contains ``text``, across the given boards or the
        10 boards the user used most recently, in one request."""
        ids = [str(b) for b in (board_ids or [])]
        if not ids:
            recent = await self.list_boards(limit=10)
            if "error" in recent:
                return recent
            ids = [str(b["id"]) for b in recent["result"]]
        if not ids:
            return {"ok": True, "result": {"items": [], "boards_searched": 0}}
        rules = {
            "rules": [
                {
                    "column_id": "name",
                    "compare_value": [text],
                    "operator": "contains_text",
                }
            ]
        }
        res = await self.gql(
            "query ($b: [ID!], $l: Int, $q: ItemsQuery) { boards(ids: $b) { id name "
            "items_page(limit: $l, query_params: $q) { items { id name url updated_at "
            "group { id title } } } } }",
            {"b": ids, "l": max(1, min(int(limit or 25), 100)), "q": rules},
        )
        if "error" in res:
            return res
        items = []
        for board in res["result"].get("boards") or []:
            for item in (board.get("items_page") or {}).get("items") or []:
                items.append(
                    {
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "board_id": board.get("id"),
                        "board": board.get("name"),
                        "group": (item.get("group") or {}).get("title"),
                        "url": item.get("url"),
                        "updated_at": item.get("updated_at"),
                    }
                )
        return {
            "ok": True,
            "result": {"items": items[: int(limit or 25)], "boards_searched": len(ids)},
        }

    async def get_item(self, item_id: str) -> Dict[str, Any]:
        res = await self.gql(
            f"query ($i: [ID!]) {{ items(ids: $i) {{ {ITEM_FULL_FIELDS} }} }}",
            {"i": [str(item_id)]},
        )
        if "error" in res:
            return res
        items = res["result"].get("items") or []
        if not items:
            return {"error": f"No monday.com item {item_id} (or no access to it)."}
        item = items[0]
        if (item.get("board") or {}).get("id"):
            self._item_boards[str(item_id)] = str(item["board"]["id"])
        return {"ok": True, "result": item_view(item, full=True)}

    async def create_item(
        self,
        board_id: str,
        name: str,
        group_id: Optional[str] = None,
        values: Optional[Dict[str, Any]] = None,
        create_labels: bool = False,
    ) -> Dict[str, Any]:
        converted = await self.column_values_json(board_id, values or {})
        if "error" in converted:
            return converted
        res = await self._field(
            "mutation ($b: ID!, $g: String, $n: String!, $v: JSON, $c: Boolean) { "
            "create_item(board_id: $b, group_id: $g, item_name: $n, column_values: $v, "
            "create_labels_if_missing: $c) { id name url group { id title } } }",
            {
                "b": str(board_id),
                "g": group_id,
                "n": name,
                "v": json.dumps(converted["result"]) if converted["result"] else None,
                "c": bool(create_labels),
            },
            "create_item",
        )
        if "error" not in res and (res.get("result") or {}).get("id"):
            self._item_boards[str(res["result"]["id"])] = str(board_id)
        return res

    async def update_item(
        self,
        item_id: str,
        values: Dict[str, Any],
        board_id: Optional[str] = None,
        create_labels: bool = False,
    ) -> Dict[str, Any]:
        if not values:
            return {"error": "Give the values to set, keyed by column title or id."}
        if not board_id:
            found = await self.item_board(item_id)
            if "error" in found:
                return found
            board_id = found["result"]
        converted = await self.column_values_json(board_id, values)
        if "error" in converted:
            return converted
        return await self._field(
            "mutation ($i: ID!, $b: ID!, $v: JSON!, $c: Boolean) { change_multiple_column_values("
            "item_id: $i, board_id: $b, column_values: $v, create_labels_if_missing: $c) { id name } }",
            {
                "i": str(item_id),
                "b": str(board_id),
                "v": json.dumps(converted["result"]),
                "c": bool(create_labels),
            },
            "change_multiple_column_values",
        )

    async def clear_item_values(
        self, item_id: str, columns: List[str]
    ) -> Dict[str, Any]:
        if not columns:
            return {"error": "Give the columns to clear."}
        return await self.update_item(item_id, {c: None for c in columns})

    async def set_item_description(self, item_id: str, markdown: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($i: ID!, $m: String!) { set_item_description_content(item_id: $i, "
            "markdown: $m) { success error } }",
            {"i": str(item_id), "m": markdown},
            "set_item_description_content",
        )

    async def move_item_to_group(self, item_id: str, group_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($i: ID!, $g: String!) { move_item_to_group(item_id: $i, group_id: $g) "
            "{ id group { id title } } }",
            {"i": str(item_id), "g": group_id},
            "move_item_to_group",
        )

    async def move_item_to_board(
        self, item_id: str, board_id: str, group_id: Optional[str] = None
    ) -> Dict[str, Any]:
        if not group_id:
            res = await self.gql(
                "query ($b: [ID!]) { boards(ids: $b) { top_group { id } } }",
                {"b": [str(board_id)]},
            )
            if "error" in res:
                return res
            boards = res["result"].get("boards") or []
            group_id = ((boards[0] if boards else {}).get("top_group") or {}).get("id")
            if not group_id:
                return {
                    "error": f"No monday.com board {board_id} (or it has no groups)."
                }
        res = await self._field(
            "mutation ($b: ID!, $g: ID!, $i: ID!) { move_item_to_board(board_id: $b, "
            "group_id: $g, item_id: $i) { id board { id name } group { id title } } }",
            {"b": str(board_id), "g": group_id, "i": str(item_id)},
            "move_item_to_board",
        )
        if "error" not in res:
            self._item_boards[str(item_id)] = str(board_id)
        return res

    async def duplicate_item(
        self, item_id: str, with_updates: bool = False
    ) -> Dict[str, Any]:
        found = await self.item_board(item_id)
        if "error" in found:
            return found
        return await self._field(
            "mutation ($b: ID!, $i: ID, $u: Boolean) { duplicate_item(board_id: $b, item_id: $i, "
            "with_updates: $u) { id name } }",
            {"b": found["result"], "i": str(item_id), "u": bool(with_updates)},
            "duplicate_item",
        )

    async def archive_item(self, item_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($i: ID) { archive_item(item_id: $i) { id state } }",
            {"i": str(item_id)},
            "archive_item",
        )

    async def delete_item(self, item_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($i: ID) { delete_item(item_id: $i) { id } }",
            {"i": str(item_id)},
            "delete_item",
        )

    async def _subitem_board(self, parent_item_id: str) -> Optional[str]:
        res = await self.gql(
            "query ($i: [ID!]) { items(ids: $i) { subitems { board { id } } board { "
            "columns(types: [subtasks]) { settings } } } }",
            {"i": [str(parent_item_id)]},
        )
        items = (res.get("result") or {}).get("items") or []
        if not items:
            return None
        for sub in items[0].get("subitems") or []:
            if (sub.get("board") or {}).get("id"):
                return str(sub["board"]["id"])
        for col in (items[0].get("board") or {}).get("columns") or []:
            settings = _json_value(col.get("settings"))
            ids = settings.get("boardIds") if isinstance(settings, dict) else None
            if ids:
                return str(ids[0])
        return None

    async def create_subitem(
        self,
        parent_item_id: str,
        name: str,
        values: Optional[Dict[str, Any]] = None,
        create_labels: bool = False,
    ) -> Dict[str, Any]:
        column_values: Dict[str, Any] = {}
        if values:
            board = await self._subitem_board(parent_item_id)
            if not board:
                return {
                    "error": "This item has no subitems yet, so their columns are unknown. "
                    "Create the subitem without values, then update it."
                }
            converted = await self.column_values_json(board, values)
            if "error" in converted:
                return converted
            column_values = converted["result"]
        return await self._field(
            "mutation ($p: ID!, $n: String!, $v: JSON, $c: Boolean) { create_subitem("
            "parent_item_id: $p, item_name: $n, column_values: $v, create_labels_if_missing: $c) "
            "{ id name board { id } } }",
            {
                "p": str(parent_item_id),
                "n": name,
                "v": json.dumps(column_values) if column_values else None,
                "c": bool(create_labels),
            },
            "create_subitem",
        )

    # ── updates and notifications ────────────────────────────────────────

    async def list_updates(
        self,
        item_id: Optional[str] = None,
        board_id: Optional[str] = None,
        limit: int = 20,
    ) -> Dict[str, Any]:
        if bool(item_id) == bool(board_id):
            return {"error": "Pass item_id or board_id."}
        limit = max(1, min(int(limit or 20), 100))
        if item_id:
            res = await self.gql(
                f"query ($i: [ID!], $l: Int) {{ items(ids: $i) {{ updates(limit: $l) {{ {UPDATE_FIELDS} }} }} }}",
                {"i": [str(item_id)], "l": limit},
            )
            rows = (
                (res.get("result") or {}).get("items") if "error" not in res else None
            )
        else:
            res = await self.gql(
                f"query ($b: [ID!], $l: Int) {{ boards(ids: $b) {{ updates(limit: $l) {{ {UPDATE_FIELDS} }} }} }}",
                {"b": [str(board_id)], "l": limit},
            )
            rows = (
                (res.get("result") or {}).get("boards") if "error" not in res else None
            )
        if "error" in res:
            return res
        updates = (rows[0] or {}).get("updates") if rows else []
        return {"ok": True, "result": updates or []}

    async def post_update(
        self,
        item_id: str,
        text: str,
        reply_to: Optional[str] = None,
        mention_user_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        mentions = [{"id": str(u), "type": "User"} for u in (mention_user_ids or [])]
        return await self._field(
            "mutation ($i: ID, $b: String!, $p: ID, $m: [UpdateMention]) { create_update("
            "item_id: $i, body: $b, parent_id: $p, mentions_list: $m) { id } }",
            {
                "i": str(item_id),
                "b": text_to_html(text),
                "p": reply_to,
                "m": mentions or None,
            },
            "create_update",
        )

    async def edit_update(self, update_id: str, text: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($u: ID!, $b: String!) { edit_update(id: $u, body: $b) { id } }",
            {"u": str(update_id), "b": text_to_html(text)},
            "edit_update",
        )

    async def delete_update(self, update_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($u: ID!) { delete_update(id: $u) { id } }",
            {"u": str(update_id)},
            "delete_update",
        )

    async def like_update(self, update_id: str) -> Dict[str, Any]:
        return await self._field(
            "mutation ($u: ID!) { like_update(update_id: $u) { id } }",
            {"u": str(update_id)},
            "like_update",
        )

    async def send_notification(
        self, user: str, text: str, item_id: str
    ) -> Dict[str, Any]:
        people, missing = await self._people_ids([user])
        if missing or not people:
            return {"error": f"No monday.com user {user}."}
        return await self._field(
            "mutation ($u: ID!, $t: ID!, $x: String!) { create_notification(user_id: $u, "
            "target_id: $t, text: $x, target_type: Project) { text } }",
            {"u": str(people[0]["id"]), "t": str(item_id), "x": text},
            "create_notification",
        )

    # ── files ────────────────────────────────────────────────────────────

    def _upload_sync(self, mutation: str, path: Path) -> Dict[str, Any]:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"

        def send(headers: Dict[str, str]) -> httpx.Response:
            with open(path, "rb") as fh:
                return httpx.post(
                    FILE_URL,
                    data={"query": mutation},
                    files={"variables[file]": (path.name, fh, mime)},
                    headers=headers,
                    timeout=_UPLOAD_TIMEOUT,
                )

        return self._request_sync(send)

    async def _upload(self, mutation: str, key: str, file_path: str) -> Dict[str, Any]:
        path = Path(os.path.expanduser(file_path))
        if not path.is_file():
            return {"error": f"No file at {path}"}
        if path.stat().st_size > 500 * 1024 * 1024:
            return {"error": "monday.com takes files up to 500 MB."}
        res = await asyncio.to_thread(self._upload_sync, mutation, path)
        if "error" in res:
            return res
        return {"ok": True, "result": (res["result"] or {}).get(key)}

    async def upload_file(
        self, item_id: str, file_path: str, column_id: Optional[str] = None
    ) -> Dict[str, Any]:
        if not column_id:
            found = await self.item_board(item_id)
            if "error" in found:
                return found
            cols = await self.board_columns(found["result"])
            if "error" in cols:
                return cols
            file_cols = [c for c in cols["result"] if c.get("type") == "file"]
            if not file_cols:
                return {
                    "error": "This board has no Files column. Add one with create_monday_column "
                    "(column_type file), or attach the file to an update instead."
                }
            column_id = file_cols[0]["id"]
        mutation = (
            "mutation ($file: File!) { add_file_to_column(item_id: "
            f"{json.dumps(str(item_id))}, column_id: {json.dumps(column_id)}, file: $file) "
            "{ id name url } }"
        )
        return await self._upload(mutation, "add_file_to_column", file_path)

    async def attach_file_to_update(
        self, update_id: str, file_path: str
    ) -> Dict[str, Any]:
        mutation = (
            "mutation ($file: File!) { add_file_to_update(update_id: "
            f"{json.dumps(str(update_id))}, file: $file) {{ id name url }} }}"
        )
        return await self._upload(mutation, "add_file_to_update", file_path)

    async def list_item_files(self, item_id: str) -> Dict[str, Any]:
        res = await self.gql(
            "query ($i: [ID!]) { items(ids: $i) { assets { id name file_extension file_size created_at } } }",
            {"i": [str(item_id)]},
        )
        if "error" in res:
            return res
        items = res["result"].get("items") or []
        if not items:
            return {"error": f"No monday.com item {item_id} (or no access to it)."}
        return {"ok": True, "result": items[0].get("assets") or []}

    async def download_file(self, asset_id: str, dest_path: str) -> Dict[str, Any]:
        res = await self.gql(
            "query ($a: [ID!]!) { assets(ids: $a) { id name file_extension public_url } }",
            {"a": [str(asset_id)]},
        )
        if "error" in res:
            return res
        assets = res["result"].get("assets") or []
        if not assets or not assets[0].get("public_url"):
            return {"error": f"No monday.com file {asset_id} (or no access to it)."}
        asset = assets[0]
        target = Path(os.path.expanduser(dest_path))
        if target.is_dir() or dest_path.endswith(("/", "\\")):
            target = _unique_path(
                target / _safe_filename(str(asset.get("name") or asset_id))
            )
        try:
            size = await asyncio.to_thread(_download_sync, asset["public_url"], target)
        except Exception as e:
            return {"error": f"Downloading the file failed: {e}"}
        return {
            "ok": True,
            "result": {"path": str(target), "filename": target.name, "size": size},
        }

    # ── docs ─────────────────────────────────────────────────────────────

    async def list_docs(
        self, workspace_id: Optional[str] = None, limit: int = 25
    ) -> Dict[str, Any]:
        return await self._field(
            "query ($w: [ID], $l: Int) { docs(workspace_ids: $w, limit: $l, order_by: used_at) { "
            "id object_id name url workspace_id created_at } }",
            {
                "w": [str(workspace_id)] if workspace_id else None,
                "l": min(int(limit or 25), 100),
            },
            "docs",
        )

    async def read_doc(self, doc_id: str) -> Dict[str, Any]:
        fields = "id object_id name url workspace_id blocks { id type content }"
        res = await self.gql(
            f"query ($d: [ID!]) {{ docs(ids: $d) {{ {fields} }} }}",
            {"d": [str(doc_id)]},
        )
        if "error" in res:
            return res
        docs = res["result"].get("docs") or []
        if not docs:
            # A doc's URL shows its object id; try that too.
            res = await self.gql(
                f"query ($d: [ID!]) {{ docs(object_ids: $d) {{ {fields} }} }}",
                {"d": [str(doc_id)]},
            )
            if "error" in res:
                return res
            docs = res["result"].get("docs") or []
        if not docs:
            return {"error": f"No monday.com doc {doc_id} (or no access to it)."}
        doc = docs[0]
        lines = [block_text(b) for b in doc.get("blocks") or [] if isinstance(b, dict)]
        return {
            "ok": True,
            "result": {
                "id": doc.get("id"),
                "object_id": doc.get("object_id"),
                "name": doc.get("name"),
                "url": doc.get("url"),
                "text": "\n".join(line for line in lines if line is not None).strip(),
            },
        }

    async def append_to_doc(self, doc_id: str, markdown: str) -> Dict[str, Any]:
        res = await self._field(
            "mutation ($d: ID!, $m: String!) { add_content_to_doc_from_markdown(docId: $d, "
            "markdown: $m) { success block_ids error } }",
            {"d": str(doc_id), "m": markdown},
            "add_content_to_doc_from_markdown",
        )
        if "error" not in res and isinstance(res.get("result"), dict):
            if res["result"].get("success") is False:
                return {
                    "error": res["result"].get("error")
                    or "monday.com did not add the content."
                }
        return res

    async def create_doc(
        self,
        workspace_id: str,
        name: str,
        markdown: Optional[str] = None,
        kind: str = "private",
    ) -> Dict[str, Any]:
        res = await self._field(
            "mutation ($l: CreateDocInput!) { create_doc(location: $l) { id object_id url } }",
            {
                "l": {
                    "workspace": {
                        "workspace_id": str(workspace_id),
                        "name": name,
                        "kind": kind,
                    }
                }
            },
            "create_doc",
        )
        if "error" in res or not markdown:
            return res
        doc = dict(res["result"] or {})
        if doc.get("id"):
            added = await self.append_to_doc(doc["id"], markdown)
            if "error" in added:
                doc["content_error"] = added["error"]
        return {"ok": True, "result": doc}

    # ── listener support ─────────────────────────────────────────────────

    async def resolve_boards(self, entries: List[str]) -> Dict[str, Any]:
        """Board ids for watch entries given as ids, links or names."""
        ids: Dict[str, str] = {}
        names: List[str] = []
        for entry in entries:
            m = re.search(r"/boards/(\d+)", entry)
            if m:
                ids[entry] = m.group(1)
            elif entry.strip().isdigit():
                ids[entry] = entry.strip()
            else:
                names.append(entry)
        missing: List[str] = []
        if names:
            res = await self.gql(
                "query { boards(limit: 500, state: active) { id name type } }"
            )
            if "error" in res:
                return res
            boards = [
                b
                for b in res["result"].get("boards") or []
                if b.get("type") != "sub_items_board"
            ]
            for name in names:
                hits = [
                    b
                    for b in boards
                    if str(b.get("name") or "").lower() == name.strip().lower()
                ]
                if hits:
                    ids[name] = str(hits[0]["id"])
                else:
                    missing.append(name)
        return {"ok": True, "result": {"ids": ids, "missing": missing}}

    async def poll_activity(
        self, since: str, board_ids: List[str], notifications: bool
    ) -> Dict[str, Any]:
        """Notifications and board activity since ``since``, in ONE request
        (monday counts calls per day)."""
        parts = []
        variables: Dict[str, Any] = {"s": since}
        decl = ["$s: ISO8601DateTime"]
        if notifications:
            parts.append(
                "notifications(since: $s, limit: 50) { id title text created_at read "
                "creators { id name } item { id name board { id name } } board { id name } "
                "update { id text_body } }"
            )
        if board_ids:
            decl.append("$b: [ID!]")
            variables["b"] = board_ids
            parts.append(
                "boards(ids: $b) { id name activity_logs(from: $s, limit: 100) "
                "{ id event entity data user_id created_at } }"
            )
        if not parts:
            return {"ok": True, "result": {}}
        return await self.gql(
            f"query ({', '.join(decl)}) {{ {' '.join(parts)} }}", variables
        )


def _activity_time(raw: Any) -> str:
    """Activity log time (17-digit, 1e-7 s units) as UTC ISO."""
    try:
        seconds = int(str(raw)) / 10_000_000
    except (TypeError, ValueError):
        return str(raw or "")
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def _download_sync(url: str, dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".part")
    written = 0
    with httpx.stream(
        "GET", url, timeout=_DOWNLOAD_TIMEOUT, follow_redirects=True
    ) as r:
        if r.status_code != 200:
            raise RuntimeError(f"download failed ({r.status_code})")
        with open(partial, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
                written += len(chunk)
    os.replace(partial, dest)
    return written
