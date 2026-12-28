"""Composio client: the user's own Composio account at connect.composio.dev.

Composio Connect is Composio's documented way for an agent to act as a
person's own Composio account: one hosted endpoint,
``https://connect.composio.dev/mcp``, spoken over Streamable HTTP (JSON-RPC
2.0 over HTTPS POST; an answer comes back as JSON or as a short server-sent
event stream). It serves a handful of tools that find, connect and run every
app Composio offers, so nothing here is written per app.

Auth, either of:
- OAuth 2.0 (``login.composio.dev``, from the server's metadata): dynamic
  client registration (RFC 7591), PKCE S256, no client secret, refresh tokens.
- The consumer API key from the Composio dashboard, sent as
  ``x-consumer-api-key``.

App sign-ins never pass through CraftBot: Composio returns a link to its own
page, where the user signs in or types the app's API key.

Composio's connection tool ``COMPOSIO_MANAGE_CONNECTIONS`` takes one action
per app. ``add`` opens a new sign-in every time, even for an app that is
connected, so state is only ever read with ``list``. There is no call that
lists every connected app: ``list`` is asked per app, and the apps seen
connected are remembered (``ComposioApps``) so they can be asked first.

The transport is synchronous and runs on worker threads. The agent and the
settings page share one client from different event loops; a lock covers
sign-in renewal and session setup only, so a long call never holds up others.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import urlparse

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...credentials_store import load_config, save_config
from ...logger import get_logger
from . import triggers
from .catalog import SLUG, App, catalog
from .text import compact, error_text

logger = get_logger(__name__)

MCP_URL = "https://connect.composio.dev/mcp"
# Canonical resource id from /.well-known/oauth-protected-resource (RFC 8707).
RESOURCE = MCP_URL
AUTHORIZE_URL = "https://connect.composio.dev/oauth/authorize"
TOKEN_URL = "https://login.composio.dev/oauth2/token"
REGISTER_URL = "https://login.composio.dev/oauth2/register"
SCOPES = "openid profile email offline_access"

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "CraftBot", "version": "1.0"}
_REFRESH_MARGIN = 120.0
READ_TIMEOUT = 90.0
# Composio stops its own sandbox after 4 minutes.
RUN_TIMEOUT = 300.0
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3

# The dynamic client registration, kept once per install and reused for
# every sign-in (its id also refreshes every account's tokens).
REGISTRATION_FILE = "composio_client.json"
APPS_FILE = "composio_apps.json"

SEARCH = "COMPOSIO_SEARCH_TOOLS"
SCHEMAS = "COMPOSIO_GET_TOOL_SCHEMAS"
EXECUTE = "COMPOSIO_MULTI_EXECUTE_TOOL"
CONNECTIONS = "COMPOSIO_MANAGE_CONNECTIONS"
WORKBENCH = "COMPOSIO_REMOTE_WORKBENCH"
SHELL = "COMPOSIO_REMOTE_BASH_TOOL"

MAX_TOOLS_PER_CALL = 50
APPS_PER_LIST = 32
# How many of the most used apps a full look at the connections covers.
COMMON_APPS = 96
# CraftBot moves an action's output over 16,000 characters to a file, which the
# agent then has to read back in pieces. Tool lookups stay under that.
LOOKUP_SIZE = 14_000
WAIT_LIMIT = 300.0
WAIT_PAUSE = 4.0

SIGNED_OUT = "Composio sign-in expired. Reconnect Composio in Settings > Integrations."
KEY_REFUSED = (
    "Composio refused the API key. Copy the current one from your Composio "
    "dashboard and reconnect Composio in Settings > Integrations."
)

# The first of these words in a tool's name tells whether it changes anything.
READ_WORDS = frozenset(
    "GET LIST FETCH SEARCH FIND QUERY READ RETRIEVE LOOKUP CHECK COUNT DESCRIBE "
    "VIEW SHOW BROWSE SCAN INSPECT WHOAMI".split()
)
WRITE_WORDS = frozenset(
    "ACCEPT ACTIVATE ADD APPEND APPLY APPROVE ARCHIVE ASSIGN ATTACH BATCH BLOCK "
    "BOOK BULK BUY CALL CANCEL CHANGE CLEAR CLONE CLOSE COMMENT COMMIT COMPLETE "
    "CONFIRM COPY CREATE DEACTIVATE DELETE DEPLOY DISABLE DISMISS DRAFT DUPLICATE "
    "EDIT EMAIL ENABLE EXECUTE FORK FORWARD GENERATE IMPORT INSERT INVITE LEAVE "
    "LINK LOCK MANAGE MARK MERGE MODIFY MOVE MUTATE MUTE PATCH PAUSE PAY PIN POST "
    "PUBLISH PUT REFUND REGISTER REMOVE RENAME REOPEN REPLACE REPLY REQUEST RESET "
    "RESTART RESTORE RESUME REVOKE ROTATE RUN SAVE SCHEDULE SEND SET SHARE START "
    "STOP SUBMIT SUBSCRIBE SYNC TRANSFER TRASH TRIGGER UNARCHIVE UNASSIGN UNPIN "
    "UNSUBSCRIBE UPDATE UPLOAD UPSERT WRITE".split()
)


# What the agent uses of a search result. The rest are ids, and instructions
# that name tools and arguments CraftBot does not have.
_RESULT_FIELDS = frozenset(
    "use_case recommended_plan_steps known_pitfalls primary_tool_slugs "
    "related_tool_slugs error".split()
)


@dataclass
class ComposioRegistration:
    client_id: str = ""
    redirect_uri: str = ""
    registered_at: float = 0.0


@dataclass
class ComposioCredential:
    # OAuth sign-in …
    access_token: str = ""
    refresh_token: str = ""
    # Epoch seconds the access token stops working; 0 = unknown.
    token_expiry: float = 0.0
    # The registered client the grant belongs to (refresh must reuse it).
    client_id: str = ""
    user_id: str = ""
    email: str = ""
    name: str = ""
    # … or the consumer API key.
    api_key: str = ""


@dataclass
class ComposioApps:
    """Per Composio account, the apps last seen with a connected account."""

    connected: Dict[str, List[str]] = field(default_factory=dict)


COMPOSIO = IntegrationSpec(
    name="composio",
    cred_class=ComposioCredential,
    cred_file="composio.json",
    platform_id="composio",
)


# ════════════════════════════════════════════════════════════════════════
# Sign-in helpers (connect time)
# ════════════════════════════════════════════════════════════════════════


def register_client_sync(redirect_uri: str) -> str:
    """RFC 7591 dynamic client registration for this install → client id."""
    r = httpx.post(
        REGISTER_URL,
        json={
            "client_name": "CraftBot",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
            "scope": SCOPES,
        },
        timeout=30.0,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"registration failed ({r.status_code}): {r.text[:200]}")
    client_id = r.json().get("client_id")
    if not client_id:
        raise RuntimeError("registration returned no client id")
    return client_id


def jwt_claims(token: str) -> Dict[str, Any]:
    """Claims of a JWT, read without verification (they only name the
    account; Composio checks the token itself on every call)."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        return {}
    try:
        data = json.loads(
            base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        )
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def who_signed_in(tokens: Dict[str, Any]) -> Dict[str, str]:
    """``{user_id, email, name}`` from the OpenID ``id_token``, falling back
    to the access token's own claims."""
    claims = {
        **jwt_claims(str(tokens.get("access_token") or "")),
        **jwt_claims(str(tokens.get("id_token") or "")),
    }

    def pick(key: str) -> str:
        value = claims.get(key)
        return str(value).strip() if isinstance(value, (str, int)) else ""

    given = " ".join(p for p in (pick("given_name"), pick("family_name")) if p)
    return {
        "user_id": pick("sub"),
        "email": pick("email"),
        "name": pick("name") or given,
    }


def key_identity(api_key: str) -> str:
    """A stable account id for an API key that does not reveal the key."""
    return "key-" + hashlib.sha256(api_key.encode()).hexdigest()[:12]


def key_problem(api_key: str) -> str:
    """Why this is not a Composio consumer key, or ""."""
    if not api_key:
        return "Paste your Composio consumer API key."
    if api_key.startswith(("ak_", "uak_")):
        return (
            "This is a Composio developer key. CraftBot needs the consumer key "
            "(it starts with ck_) from the AI Clients page of your Composio dashboard."
        )
    return ""


# ════════════════════════════════════════════════════════════════════════
# Reading answers
# ════════════════════════════════════════════════════════════════════════


def parse_rpc_body(
    content_type: str, text: str, request_id: int
) -> Optional[Dict[str, Any]]:
    """The JSON-RPC message answering ``request_id`` from a JSON body or an
    SSE stream (``data:`` lines; events separated by blank lines)."""
    chunks: List[str] = []
    if "text/event-stream" in (content_type or ""):
        data: List[str] = []
        for line in (text or "").splitlines() + [""]:
            if line.startswith("data:"):
                data.append(line[5:].lstrip())
            elif not line.strip() and data:
                chunks.append("\n".join(data))
                data = []
    elif text:
        chunks.append(text)
    for chunk in chunks:
        try:
            body = json.loads(chunk)
        except ValueError:
            continue
        for msg in body if isinstance(body, list) else [body]:
            if (
                isinstance(msg, dict)
                and msg.get("id") == request_id
                and ("result" in msg or "error" in msg)
            ):
                return msg
    return None


def read_answer(result: Dict[str, Any]) -> Dict[str, Any]:
    """A ``tools/call`` result → ``{ok, result}`` or ``{error, details}``.

    Composio answers with one JSON text ``{successful, data, error}``."""
    payload = result.get("structuredContent")
    if payload is None:
        texts = [
            p.get("text", "")
            for p in result.get("content") or []
            if isinstance(p, dict) and p.get("type") == "text"
        ]
        text = "\n".join(t for t in texts if t).strip()
        try:
            payload = json.loads(text)
        except ValueError:
            if result.get("isError"):
                return {"error": text or "Composio reported an error"}
            return {"ok": True, "result": text}
    if not isinstance(payload, dict):
        return {"ok": True, "result": payload}
    data = payload.get("data", payload if "successful" not in payload else None)
    if payload.get("successful") is False or result.get("isError"):
        out: Dict[str, Any] = {
            "error": error_text(payload.get("error"))
            or error_text(data)
            or "Composio reported an error"
        }
        if data:
            out["details"] = data
        return out
    return {"ok": True, "result": data}


def sign_in_link(url: Any) -> str:
    """The link, if it is one of Composio's own https pages; else ""."""
    parsed = urlparse(url if isinstance(url, str) else "")
    host = (parsed.hostname or "").lower()
    trusted = host == "composio.dev" or host.endswith(".composio.dev")
    return url if parsed.scheme == "https" and trusted else ""


def only_reads(tool: str) -> bool:
    """Whether a tool's name says it only reads (GMAIL_FETCH_EMAILS). A name
    that does not say counts as one that changes something."""
    words = (tool or "").upper().split("_")
    # Skip the app's own name: GOOGLE_SEARCH_CONSOLE_SUBMIT_SITEMAP.
    skip = next(
        (n for n in range(len(words) - 1, 0, -1) if catalog.get("_".join(words[:n]))),
        1,
    )
    words = words[skip:]
    first = next((w for w in words if w in READ_WORDS or w in WRITE_WORDS), "")
    if first not in READ_WORDS:
        return False
    # LIST_DELETE and GET_OR_CREATE_CONTACT change something; GET_PROJECT_UPDATE
    # does not.
    asks = words[0] in ("GET", "FETCH", "RETRIEVE")
    either = "OR" in words and any(w in WRITE_WORDS for w in words)
    return not either and (asks or words[-1] not in WRITE_WORDS)


def sign_in_kind(app: App) -> str:
    """``none``, ``browser``, ``own_app`` (the user's own OAuth app must be
    added in Composio first) or ``key``."""
    if not app.needs_sign_in:
        return "none"
    if app.managed or "DCR_OAUTH" in app.auth:
        return "browser"
    return "own_app" if app.needs_own_app else "key"


# "No connected accounts found for gmail" is an answer, not a failure.
_NO_ACCOUNT = re.compile(r"\bno\b.{0,40}\b(accounts?|connections?)\b", re.IGNORECASE)


def _account(entry: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict) or not entry.get("id"):
        return None
    who = entry.get("current_user_info") or entry.get("user_info")
    label = ""
    if isinstance(who, dict):
        for key in ("email", "emailAddress", "login", "username", "name"):
            if isinstance(who.get(key), str) and who[key].strip():
                label = who[key].strip()
                break
    return {
        "id": str(entry["id"]),
        "name": str(entry.get("alias") or "").strip(),
        "user": label,
        "status": str(entry.get("status") or "").strip().lower(),
        "is_default": bool(entry.get("is_default")),
    }


def app_connection(slug: str, entry: Any) -> Dict[str, Any]:
    """One app's part of a connections answer.

    ``status``: ``connected`` (an account works), ``expired`` (accounts, none
    of which works any more), ``not_connected``, or ``unknown`` with
    ``error``. A sign-in that was opened and not finished is no account."""
    if not isinstance(entry, dict):
        return {
            "app": slug,
            "status": "unknown",
            "accounts": [],
            "error": "Composio did not answer for this app.",
        }
    accounts = [a for a in map(_account, entry.get("accounts") or []) if a]
    if len(accounts) == 1 and not accounts[0]["user"]:
        accounts[0]["user"] = (_account({**entry, "id": "-"}) or {}).get("user", "")
    active = [a for a in accounts if a["status"] == "active"]
    lost = [a for a in accounts if a["status"] in ("expired", "inactive", "revoked")]
    status = str(entry.get("status") or "").lower()
    problem = error_text(entry.get("error_message") or entry.get("error"))
    out: Dict[str, Any] = {"app": slug, "accounts": active + lost}
    if active or entry.get("has_active_connection") is True:
        out["status"] = "connected"
    elif lost:
        out["status"] = "expired"
    elif status == "active" and "accounts" not in entry:
        out["status"] = "connected"
    elif (status == "failed" or problem) and not _NO_ACCOUNT.search(problem):
        out["status"] = "unknown"
        out["error"] = problem or "Composio could not check this app."
    else:
        out["status"] = "not_connected"
    return out


# ════════════════════════════════════════════════════════════════════════
# Client
# ════════════════════════════════════════════════════════════════════════

_apps_lock = threading.Lock()


def lean_schema(schema: Any) -> Any:
    """A JSON schema without titles and examples; descriptions stay."""
    if isinstance(schema, list):
        return [lean_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for key, value in schema.items():
        if key in ("title", "examples", "example"):
            continue
        if key in ("properties", "$defs", "definitions") and isinstance(value, dict):
            # These keys are names, and an argument may well be called "title".
            value = {name: lean_schema(s) for name, s in value.items()}
        elif key in ("items", "anyOf", "oneOf", "allOf", "additionalProperties"):
            value = lean_schema(value)
        out[key] = value
    return out


def _tool(entry: Any, lean: bool = False) -> Any:
    if not isinstance(entry, dict):
        return entry
    schema = entry.get("input_schema")
    kept = {
        k: v
        for k, v in entry.items()
        # The slug is the key it is listed under.
        if k not in ("toolkit", "tool_slug", "hasFullSchema", "schemaRef")
    }
    if lean and schema:
        kept["input_schema"] = lean_schema(schema)
    return compact(kept)


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def fit_schemas(found: Dict[str, Any], schemas: Dict[str, Any]) -> Dict[str, Any]:
    """``found`` with the tools it names: input schemas for as many as fit in
    ``LOOKUP_SIZE``, the best tool of each task first, and one line for the
    others."""
    results = found.get("results") or []
    order: List[str] = []
    for key in ("primary_tool_slugs", "related_tool_slugs"):
        lists = [r.get(key) or [] for r in results]
        for n in range(max(map(len, lists), default=0)):
            order += [slugs[n] for slugs in lists if n < len(slugs)]
    order = list(dict.fromkeys([*order, *schemas]))

    def line(slug: str) -> str:
        text = str((schemas.get(slug) or {}).get("description") or "")
        return text if len(text) <= 120 else text[:119].rstrip() + "…"

    complete = [
        s for s in order if isinstance((schemas.get(s) or {}).get("input_schema"), dict)
    ]
    for lean in (False, True):
        tools: Dict[str, Any] = {}
        others = {s: line(s) for s in order}
        room = LOOKUP_SIZE - _size(found) - _size(others) - 200
        for slug in complete:
            tool = _tool(schemas[slug], lean)
            cost = _size(tool) - len(others[slug])
            if cost <= room:
                tools[slug] = tool
                others.pop(slug)
                room -= cost
        if len(tools) == len(complete):
            break
    out = {**found, "tools": tools}
    if others:
        out["other_tools"] = others
        out["note"] = (
            "Before running a tool from other_tools, get its schema with "
            "get_composio_tool_schemas."
        )
    return compact(out)


def _told(work):
    """A trigger method's answer or ``TriggerError`` as ``{ok, result}`` or
    ``{error}``, like every other answer of the client."""

    @functools.wraps(work)
    def run(self, *args, **kwargs) -> Dict[str, Any]:
        try:
            return {"ok": True, "result": work(self, *args, **kwargs)}
        except triggers.TriggerError as e:
            return {"error": str(e)}

    return run


@register_client
class ComposioClient(BasePlatformClient):
    """Composio for one Composio account (see ``provider.py``)."""

    spec = COMPOSIO
    PLATFORM_ID = COMPOSIO.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[ComposioCredential] = None
        self._persist = None
        self._lock = threading.RLock()
        self._session_id: Optional[str] = None  # None = no session open
        self._protocol = PROTOCOL_VERSION
        self._next_id = 0
        # name -> input schema, from the live tool list.
        self._tools: Optional[Dict[str, Dict[str, Any]]] = None
        # app -> the accounts it had when its last sign-in link was made.
        self._before: Dict[str, Set[str]] = {}

    # ── credential plumbing ──────────────────────────────────────────────

    def bind_credential(self, credential: Dict[str, Any], persist) -> None:
        known = set(ComposioCredential.__dataclass_fields__)
        self._cred = ComposioCredential(
            **{k: v for k, v in (credential or {}).items() if k in known}
        )
        self._persist = persist
        self._session_id = None

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(
            self._cred.access_token or self._cred.api_key
        )

    def _load(self) -> ComposioCredential:
        if self._cred is None:
            raise RuntimeError("Composio client used before bind_credential()")
        return self._cred

    @property
    def account_key(self) -> str:
        cred = self._load()
        return key_identity(cred.api_key) if cred.api_key else cred.user_id.lower()

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Dict[str, Any]:
        return {"error": "Composio has no messaging of its own; run an app's tool."}

    # ── token lifecycle ──────────────────────────────────────────────────

    def _refresh_sync(self) -> bool:
        """Renew the sign-in. False: Composio refused it. A network failure
        raises, so it is never mistaken for a sign-out."""
        cred = self._load()
        if not (cred.refresh_token and cred.client_id):
            return False
        r = httpx.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": cred.refresh_token,
                "client_id": cred.client_id,
                "resource": RESOURCE,
            },
            timeout=30.0,
        )
        if r.status_code >= 500 or r.status_code == 429:
            r.raise_for_status()
        data = r.json() if r.status_code == 200 else {}
        if not data.get("access_token"):
            logger.warning(f"[COMPOSIO] Sign-in renewal refused ({r.status_code})")
            return False
        cred.access_token = data["access_token"]
        # Refresh tokens may rotate.
        cred.refresh_token = data.get("refresh_token") or cred.refresh_token
        cred.token_expiry = time.time() + float(data.get("expires_in") or 3600)
        self._session_id = None  # a new token opens a new session
        if self._persist:
            self._persist(asdict(cred))
        return True

    def _auth_header(self) -> Dict[str, str]:
        cred = self._load()
        if cred.api_key:
            return {"x-consumer-api-key": cred.api_key}
        return {"Authorization": f"Bearer {cred.access_token}"}

    def _renew(self, used: Dict[str, str]) -> bool:
        """Renew after a 401, unless another call renewed it meanwhile."""
        with self._lock:
            if self._auth_header() != used:
                return True
            return not self._load().api_key and self._refresh_sync()

    # ── transport ────────────────────────────────────────────────────────

    def _post_sync(
        self, body: Dict[str, Any], headers: Dict[str, str], timeout: float
    ) -> httpx.Response:
        return httpx.post(MCP_URL, json=body, headers=headers, timeout=timeout)

    def _send(
        self, message: Dict[str, Any], *, retry: bool = True, timeout: float
    ) -> Tuple[Optional[httpx.Response], Dict[str, str], int]:
        """One POST with the current sign-in and session. Returns the answer,
        the auth header it used and the request id."""
        with self._lock:
            self._next_id += 1
            rid = self._next_id
            auth = self._auth_header()
            headers = {
                **auth,
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": self._protocol,
            }
            if self._session_id:
                headers["Mcp-Session-Id"] = self._session_id
        body = {"jsonrpc": "2.0", **message}
        if not message["method"].startswith("notifications/"):
            body["id"] = rid
        for attempt in range(_MAX_ATTEMPTS):
            r = self._post_sync(body, headers, timeout)
            last_try = attempt == _MAX_ATTEMPTS - 1
            if r.status_code not in _RETRY_STATUSES or not retry or last_try:
                break
            try:
                wait = float(r.headers.get("Retry-After", ""))
            except ValueError:
                wait = 2.0 * (attempt + 1)
            time.sleep(min(20.0, max(0.0, wait)))
        return r, auth, rid

    def _prepare(self) -> Optional[Dict[str, Any]]:
        """Renew a sign-in about to run out and open a session if none is.
        Returns an error, or None when ready."""
        with self._lock:
            cred = self._load()
            due = (
                cred.token_expiry and time.time() > cred.token_expiry - _REFRESH_MARGIN
            )
            if due and cred.refresh_token and not self._refresh_sync():
                return {"error": SIGNED_OUT, "details": {"status": 401}}
            if self._session_id is not None:
                return None
            self._protocol = PROTOCOL_VERSION
            for renewed in (False, True):
                r, auth, rid = self._send(
                    {
                        "method": "initialize",
                        "params": {
                            "protocolVersion": PROTOCOL_VERSION,
                            "capabilities": {},
                            "clientInfo": CLIENT_INFO,
                        },
                    },
                    timeout=READ_TIMEOUT,
                )
                if r.status_code == 401 and not renewed and self._renew(auth):
                    continue
                break
            if r.status_code != 200:
                return self._http_error(r)
            msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
            if not msg or "error" in msg:
                return {
                    "error": "Composio did not open a session: "
                    + (error_text((msg or {}).get("error")) or "no answer")
                }
            opened = msg.get("result") or {}
            # A server may hand out no session id; "" then means "open".
            self._session_id = r.headers.get("mcp-session-id", "")
            self._protocol = opened.get("protocolVersion") or PROTOCOL_VERSION
            self._send({"method": "notifications/initialized"}, timeout=READ_TIMEOUT)
            return None

    def _http_error(self, r: httpx.Response) -> Dict[str, Any]:
        details = {"status": r.status_code}
        if r.status_code in (401, 403):
            message = KEY_REFUSED if self._load().api_key else SIGNED_OUT
        elif r.status_code == 429:
            message = "Composio's rate limit is reached; try again in a minute."
        else:
            message = f"Composio answered with an error ({r.status_code})"
            details["body"] = r.text[:300]
        return {"error": message, "details": details}

    def rpc_sync(
        self,
        method: str,
        params: Dict[str, Any],
        *,
        retry: bool = True,
        timeout: float = READ_TIMEOUT,
    ) -> Dict[str, Any]:
        """One request → ``{ok, result}`` or ``{error, details}``.

        ``retry=False`` sends it at most once: only an answer that shows
        Composio never acted (a refused sign-in, a closed session) resends."""
        renewed = sent = False
        try:
            for _ in range(4):
                sent = False
                problem = self._prepare()
                if problem is not None:
                    return problem
                sent = True
                session = self._session_id
                r, auth, rid = self._send(
                    {"method": method, "params": params}, retry=retry, timeout=timeout
                )
                if r.status_code == 401 and not renewed:
                    renewed = True
                    if self._renew(auth):
                        continue
                if r.status_code == 404 and session:
                    with self._lock:
                        if self._session_id == session:
                            self._session_id = None  # it expired: open another
                    continue
                if r.status_code != 200:
                    return self._http_error(r)
                msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
                if msg is None:
                    return {"error": "Composio sent no answer"}
                if "error" in msg:
                    return {
                        "error": f"Composio error: {error_text(msg['error']) or msg['error']}"
                    }
                return {"ok": True, "result": msg.get("result") or {}}
            return {"error": "Composio kept closing the session; try again."}
        except httpx.TimeoutException:
            if retry or not sent:
                return {"error": "Composio did not answer in time; try again."}
            return {
                "error": (
                    "Composio did not answer in time. The request may still have "
                    "gone through: check the app before sending it again."
                )
            }
        except httpx.HTTPError as e:
            return {"error": f"Couldn't reach Composio: {e or type(e).__name__}"}

    # ── tools ────────────────────────────────────────────────────────────

    def list_tools_sync(self) -> Dict[str, Any]:
        """``{ok, result: {name: input schema}}``, read once per client."""
        if self._tools is None:
            found: Dict[str, Dict[str, Any]] = {}
            cursor = None
            while True:
                res = self.rpc_sync("tools/list", {"cursor": cursor} if cursor else {})
                if "error" in res:
                    return res
                for tool in res["result"].get("tools") or []:
                    if isinstance(tool, dict) and tool.get("name"):
                        found[tool["name"]] = tool.get("inputSchema") or {}
                cursor = res["result"].get("nextCursor")
                if not cursor:
                    break
            self._tools = found
        return {"ok": True, "result": self._tools}

    def _call(
        self,
        name: str,
        args: Dict[str, Any],
        *,
        writes: bool = False,
        timeout: float = READ_TIMEOUT,
    ) -> Dict[str, Any]:
        """Call one of Composio's tools with the arguments its live schema
        knows. ``writes=True`` sends it at most once."""
        tools = self.list_tools_sync()
        if "error" in tools:
            return tools
        if name not in tools["result"]:
            return {"error": f"Composio does not offer {name} to this account."}
        known = tools["result"][name].get("properties")
        if isinstance(known, dict) and known:
            args = {k: v for k, v in args.items() if k in known}
        args = {k: v for k, v in args.items() if v is not None}
        res = self.rpc_sync(
            "tools/call",
            {"name": name, "arguments": args},
            retry=not writes,
            timeout=timeout,
        )
        return res if "error" in res else read_answer(res["result"])

    def search_tools(
        self,
        tasks: List[str],
        known_fields: str = "",
        session_id: str = "",
        fresh: bool = False,
    ) -> Dict[str, Any]:
        """Find the tools for one or more tasks, with their input schemas and
        whether their apps are connected."""
        tasks = [tasks] if isinstance(tasks, str) else list(tasks or [])
        queries = [
            {"use_case": str(t).strip(), "known_fields": known_fields or None}
            for t in tasks
            if str(t or "").strip()
        ]
        if not queries:
            return {"error": "Say what the tools should do."}
        res = self._call(
            SEARCH,
            {
                "queries": [compact(q) for q in queries],
                "session": {"id": session_id} if session_id else {"generate_id": True},
                "search_strategy": "tool_search" if fresh else None,
            },
        )
        data = res.get("result")
        if "error" in res or not isinstance(data, dict):
            return res
        states = {}
        for entry in data.pop("toolkit_connection_statuses", None) or []:
            slug = str((entry or {}).get("toolkit") or "").lower()
            if slug:
                states[slug] = app_connection(slug, entry)
        self._remember(states)
        found = {
            "session_id": (data.get("session") or {}).get("id"),
            "connections": [brief(s) for s in states.values()],
            "results": [
                {k: v for k, v in r.items() if k in _RESULT_FIELDS}
                for r in data.get("results") or []
                if isinstance(r, dict)
            ],
        }
        return {
            "ok": True,
            "result": fit_schemas(compact(found), data.get("tool_schemas") or {}),
        }

    def get_tool_schemas(
        self, tools: List[str], session_id: str = ""
    ) -> Dict[str, Any]:
        tools = [tools] if isinstance(tools, str) else list(tools or [])
        slugs = [str(t).strip().upper() for t in tools if str(t or "").strip()]
        if not slugs:
            return {"error": "Name at least one tool."}
        res = self._call(
            SCHEMAS, {"tool_slugs": slugs, "session_id": session_id or None}
        )
        # One unknown name makes the whole answer an error, though it holds the
        # schemas of the others and the closest names.
        data = res.get("details") if "error" in res else res["result"]
        schemas = data.get("tool_schemas") if isinstance(data, dict) else None
        if not isinstance(schemas, dict):
            return res
        close = data.get("suggestions") or {}
        unknown = {
            str(slug): close.get(slug) or [] for slug in data.get("not_found") or []
        }
        if schemas:
            found = {slug: _tool(s) for slug, s in schemas.items()}
            if unknown:
                found["not_found"] = unknown
            return {"ok": True, "result": found}
        if not unknown:
            return res
        return {
            "error": "; ".join(
                f"No tool {slug}" + (f", closest: {', '.join(names)}" if names else "")
                for slug, names in unknown.items()
            )
        }

    def read_with_tools(self, tools: List[Any], **kwargs) -> Dict[str, Any]:
        """``run_tools`` for tools that only read."""
        return self.run_tools(tools, reads=True, **kwargs)

    def run_tools(
        self,
        tools: List[Any],
        session_id: str = "",
        save_to_workbench: bool = False,
        reads: bool = False,
    ) -> Dict[str, Any]:
        calls: List[Dict[str, Any]] = []
        for item in [tools] if isinstance(tools, dict) else tools or []:
            if not isinstance(item, dict) or not str(item.get("tool") or "").strip():
                return {"error": "Each entry needs `tool` and its `arguments`."}
            arguments = item.get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = None
            if not isinstance(arguments, dict):
                return {"error": f"`arguments` of {item['tool']} must be an object."}
            call = {
                "tool_slug": str(item["tool"]).strip().upper(),
                "arguments": arguments,
            }
            if item.get("app_account"):
                call["account"] = str(item["app_account"])
            calls.append(call)
        if not calls:
            return {"error": "Name at least one tool to run."}
        if len(calls) > MAX_TOOLS_PER_CALL:
            return {"error": f"Run at most {MAX_TOOLS_PER_CALL} tools at once."}
        if reads:
            others = [c["tool_slug"] for c in calls if not only_reads(c["tool_slug"])]
            if others:
                return {
                    "error": (
                        f"{', '.join(others)}: not clearly a read, so nothing ran. "
                        "Use run_composio_tools."
                    )
                }
        res = self._call(
            EXECUTE,
            {
                "tools": calls,
                "sync_response_to_workbench": bool(save_to_workbench),
                "session_id": session_id or None,
            },
            writes=not reads,
            timeout=RUN_TIMEOUT,
        )
        data = res.get("result") if "error" not in res else res.get("details")
        rows = data.get("results") if isinstance(data, dict) else None
        if not isinstance(rows, list) or not rows:
            return res
        results = [self._run_result(row, calls) for row in rows]
        failed = [r for r in results if "error" in r]
        extra = compact({k: data.get(k) for k in ("remote_file_info", "next_steps")})
        if len(failed) == len(results):
            return {
                "ok": False,
                "error": "\n".join(f"{r['tool']}: {r['error']}" for r in failed),
            }
        return {
            "ok": True,
            "result": {"results": results, "failed": len(failed), **extra},
        }

    @staticmethod
    def _run_result(row: Any, calls: List[Dict[str, Any]]) -> Dict[str, Any]:
        row = row if isinstance(row, dict) else {"error": str(row)}
        index = row.get("index")
        named = isinstance(index, int) and 0 <= index < len(calls)
        out: Dict[str, Any] = {
            "tool": row.get("tool_slug")
            or (calls[index]["tool_slug"] if named else "tool")
        }
        response = row.get("response")
        problem = error_text(row.get("error"))
        if isinstance(response, dict) and "successful" in response:
            if response["successful"] is False:
                problem = (
                    problem
                    or error_text(response.get("error"))
                    or error_text(response.get("data"))
                    or "failed"
                )
            else:
                response = {
                    k: v
                    for k, v in response.items()
                    if k not in ("successful", "error") and v not in (None, "")
                }
                if set(response) == {"data"}:
                    response = response["data"]
        if problem:
            out["error"] = problem
        else:
            out["data"] = response
        return out

    # ── app connections ──────────────────────────────────────────────────

    def _remember(self, states: Dict[str, Dict[str, Any]]) -> None:
        """Keep the list of connected apps in step with what Composio said."""
        with _apps_lock:
            saved = load_config(APPS_FILE, ComposioApps) or ComposioApps()
            before = saved.connected.get(self.account_key, [])
            after = list(before)
            for slug, state in states.items():
                has = state["status"] in ("connected", "expired")
                if has and slug not in after:
                    after.append(slug)
                elif state["status"] == "not_connected" and slug in after:
                    after.remove(slug)
            if after != before:
                saved.connected[self.account_key] = after
                save_config(APPS_FILE, saved)

    def remembered_apps(self) -> List[str]:
        saved = load_config(APPS_FILE, ComposioApps) or ComposioApps()
        return list(saved.connected.get(self.account_key, []))

    def _manage(self, items: List[Dict[str, Any]], writes: bool) -> Dict[str, Any]:
        """One connections call → ``{ok, result: {app: raw entry}}``."""
        res = self._call(CONNECTIONS, {"toolkits": items}, writes=writes)
        data = res.get("result") if "error" not in res else res.get("details")
        entries = data.get("results") if isinstance(data, dict) else None
        if isinstance(entries, list):
            entries = {
                str(e.get("toolkit") or ""): e for e in entries if isinstance(e, dict)
            }
        if not isinstance(entries, dict) or not entries:
            return (
                res
                if "error" in res
                else {"error": "Composio sent no connection details"}
            )
        return {"ok": True, "result": {k.lower(): v for k, v in entries.items()}}

    def connections(self, apps: Iterable[str]) -> Dict[str, Any]:
        """``{ok, result: {app: connection}}`` for the given app ids. Fails
        only when no part of it could be read."""
        slugs = list(dict.fromkeys(a.strip().lower() for a in apps if a))
        slugs = [s for s in slugs if SLUG.match(s)]
        if not slugs:
            return {"ok": True, "result": {}}
        parts = [
            slugs[i : i + APPS_PER_LIST] for i in range(0, len(slugs), APPS_PER_LIST)
        ]

        def ask(part: List[str]) -> Dict[str, Any]:
            return self._manage(
                [{"name": s, "action": "list"} for s in part], writes=False
            )

        first = ask(parts[0])
        if "error" in first and (first.get("details") or {}).get("status") in (
            401,
            403,
        ):
            return first
        with ThreadPoolExecutor(max_workers=3) as pool:
            answers = [first, *pool.map(ask, parts[1:])]
        if all("error" in a for a in answers):
            return first
        states: Dict[str, Dict[str, Any]] = {}
        for part, answer in zip(parts, answers):
            for slug in part:
                state = app_connection(slug, (answer.get("result") or {}).get(slug))
                if "error" in answer:
                    state["error"] = answer["error"]
                states[slug] = state
        self._remember(states)
        return {"ok": True, "result": states}

    def connection(self, slug: str) -> Dict[str, Any]:
        res = self.connections([slug])
        if "error" in res:
            return res
        state = res["result"].get(slug)
        if state is None:
            return {"error": f"'{slug}' is not a Composio app id."}
        if state["status"] == "unknown":
            return {"error": state.get("error") or "Composio could not check this app."}
        return {"ok": True, "result": state}

    def resolve_app(self, text: str) -> Tuple[Optional[App], str]:
        """(app, "") for an id or name, else (None, why)."""
        app = catalog.find(text)
        if app is not None:
            return app, ""
        slug = (text or "").strip().lower()
        near = catalog.similar(text) if slug else []
        if near:
            options = ", ".join(f"{a.slug} ({a.name})" for a in near)
            return None, f"Composio has no app '{text}'. Closest: {options}."
        if SLUG.match(slug):
            return App(slug=slug, name=text.strip()), ""  # newer than the catalog
        return None, "Name one Composio app."

    def search_apps(self, query: str = "", limit: int = 20) -> Dict[str, Any]:
        apps = catalog.search(query, max(1, min(50, int(limit or 20))))
        return {
            "ok": True,
            "result": [
                compact(
                    {
                        "app": a.slug,
                        "name": a.name,
                        "category": a.category,
                        "sign_in": sign_in_kind(a),
                        "tools": a.tools,
                    }
                )
                for a in apps
            ],
        }

    def connect_app(
        self, app: str, nickname: str = "", another_account: bool = False
    ) -> Dict[str, Any]:
        """Open a sign-in for an app → its link for the user."""
        found, problem = self.resolve_app(app)
        if found is None:
            return {"error": problem}
        if not found.needs_sign_in:
            return {
                "ok": True,
                "result": {
                    "app": found.slug,
                    "status": "connected",
                    "message": f"{found.name} needs no sign-in; its tools are ready.",
                },
            }
        now = self.connection(found.slug)
        if "error" in now:
            return now
        state = now["result"]
        if state["status"] == "connected" and not another_account:
            return {
                "ok": True,
                "result": {
                    **brief(state),
                    "message": (
                        f"{found.name} is already connected. To add one more "
                        "account, set another_account."
                    ),
                },
            }
        res = self._manage(
            [compact({"name": found.slug, "action": "add", "alias": nickname.strip()})],
            writes=True,
        )
        if "error" in res:
            return res
        entry = res["result"].get(found.slug)
        entry = entry if isinstance(entry, dict) else {}
        link = sign_in_link(entry.get("redirect_url"))
        if not link:
            problem = error_text(entry.get("error_message") or entry.get("error"))
            if found.needs_own_app:
                problem = (
                    f"{problem or 'Composio returned no sign-in link'}. Composio has no "
                    f"sign-in of its own for {found.name}: add your OAuth app for it "
                    "in the Composio dashboard first."
                )
            return {"error": problem or "Composio returned no sign-in link."}
        self._before[found.slug] = {a["id"] for a in _active(state)}
        return {
            "ok": True,
            "result": {
                "app": found.slug,
                "status": "waiting",
                "link": link,
                "message": (
                    f"The user opens the link and signs in to {found.name}. "
                    "It works for a few minutes only."
                ),
            },
        }

    def sign_in_state(self, slug: str) -> Dict[str, Any]:
        """The app's connection, ``waiting`` until the account its last link
        was for has arrived."""
        now = self.connection(slug)
        if "error" in now:
            return now
        state = now["result"]
        before = self._before.get(slug)
        if before is not None:
            if {a["id"] for a in _active(state)} - before:
                self._before.pop(slug, None)
            else:
                state = {**state, "status": "waiting"}
        return {"ok": True, "result": state}

    async def wait_for_app(
        self, app: str, timeout_seconds: float = 120
    ) -> Dict[str, Any]:
        """Wait until the user has finished an app's sign-in."""
        found, problem = self.resolve_app(app)
        if found is None:
            return {"error": problem}
        try:
            limit = min(WAIT_LIMIT, max(0.0, float(timeout_seconds)))
        except (TypeError, ValueError):
            limit = 120.0
        deadline = time.monotonic() + limit
        while True:
            res = await asyncio.to_thread(self.sign_in_state, found.slug)
            if "error" in res:
                return res
            state = res["result"]
            if state["status"] == "connected":
                return {"ok": True, "result": brief(state)}
            if time.monotonic() + WAIT_PAUSE > deadline:
                return {
                    "ok": True,
                    "result": {
                        "app": found.slug,
                        "status": "waiting",
                        "message": (
                            f"{found.name} is not connected yet. Ask the user whether "
                            "they finished; a link that ran out needs a new one."
                        ),
                    },
                }
            await asyncio.sleep(WAIT_PAUSE)

    def list_connections(self, apps: Optional[List[str]] = None) -> Dict[str, Any]:
        """Connected apps: the given ones, or those seen connected before plus
        the most used ones."""
        if apps:
            slugs = []
            for text in [apps] if isinstance(apps, str) else apps:
                found, problem = self.resolve_app(str(text))
                if found is None:
                    return {"error": problem}
                slugs.append(found.slug)
            res = self.connections(slugs)
            if "error" in res:
                return res
            return {"ok": True, "result": [brief(s) for s in res["result"].values()]}
        common = [a.slug for a in catalog.apps()[:COMMON_APPS] if a.needs_sign_in]
        res = self.connections([*self.remembered_apps(), *common])
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "apps": [
                    brief(s)
                    for s in res["result"].values()
                    if s["status"] in ("connected", "expired")
                ],
                "note": (
                    "Covers the most used apps and those connected before. Name an "
                    "app in `apps` to check it."
                ),
            },
        }

    def _pick_account(
        self, slug: str, wanted: str, now: Optional[Dict[str, Any]] = None
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """One account of an app by id, nickname or user name; with a single
        account it may stay unnamed. ``now``: the app's connection when it was
        just read."""
        now = now or self.connection(slug)
        if "error" in now:
            return None, now["error"]
        accounts = now["result"]["accounts"]
        if not accounts:
            return None, f"{slug} has no connected account."
        wanted = (wanted or "").strip().lower()
        if not wanted and len(accounts) == 1:
            return accounts[0], ""
        matches = [
            a
            for a in accounts
            if wanted
            and wanted in (a["id"].lower(), a["name"].lower(), a["user"].lower())
        ]
        if len(matches) == 1:
            return matches[0], ""
        options = ", ".join(
            a["id"] + (f" ({a['name'] or a['user']})" if a["name"] or a["user"] else "")
            for a in accounts
        )
        return None, f"Say which {slug} account: {options}."

    def _change_account(
        self, app: str, app_account: str, change: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Send one change for one account → the app's connection after it."""
        found, problem = self.resolve_app(app)
        if found is None:
            return {"error": problem}
        account, problem = self._pick_account(found.slug, app_account)
        if account is None:
            return {"error": problem}
        res = self._manage(
            [{"name": found.slug, "account_id": account["id"], **change}], writes=True
        )
        if "error" in res:
            return res
        entry = res["result"].get(found.slug)
        problem = error_text(
            entry.get("error_message") or entry.get("error")
            if isinstance(entry, dict)
            else ""
        )
        if problem:
            return {"error": problem}
        now = self.connection(found.slug)
        return (
            now if "error" in now else {"ok": True, "result": (account, now["result"])}
        )

    def rename_app_account(
        self, app: str, nickname: str, app_account: str = ""
    ) -> Dict[str, Any]:
        nickname = (nickname or "").strip()
        if not nickname:
            return {"error": "Give a nickname."}
        res = self._change_account(
            app, app_account, {"action": "rename", "alias": nickname}
        )
        if "error" in res:
            return res
        return {"ok": True, "result": brief(res["result"][1])}

    def disconnect_app(self, app: str, app_account: str = "") -> Dict[str, Any]:
        res = self._change_account(app, app_account, {"action": "remove"})
        if "error" in res:
            return res
        account, state = res["result"]
        if account["id"] in {a["id"] for a in state["accounts"]}:
            return {"error": f"Composio still lists the account {account['id']}."}
        triggers.delete_for(self.account_key, state["app"], [account["id"]])
        return {"ok": True, "result": {**brief(state), "removed": account["id"]}}

    # ── triggers (see triggers.py) ───────────────────────────────────────

    def _seen_accounts(self) -> Set[str]:
        """Ids of the app accounts this sign-in sees."""
        states = self.connections(self.remembered_apps()).get("result") or {}
        return {a["id"] for state in states.values() for a in state["accounts"]}

    @_told
    def trigger_access(self) -> Dict[str, Any]:
        """``status``: ``on``, ``off``, ``waiting`` for the user's approval, or
        ``ran_out`` when that approval was not given in time."""
        state = triggers.approval_state(
            self.account_key, self._load().email, self._seen_accounts
        )
        out: Dict[str, Any] = {"status": state}
        if state == "waiting":
            out.update(triggers.open_approval(self.account_key))
        elif state != "on" and triggers.remembered(self.account_key).get("lost"):
            out["lost"] = True
        return out

    @_told
    def turn_on_triggers(self) -> Dict[str, Any]:
        """``on``, or the page where the user approves."""
        state = triggers.approval_state(
            self.account_key, self._load().email, self._seen_accounts
        )
        if state == "on":
            return {"status": "on"}
        return {"status": "waiting", **triggers.ask_approval(self.account_key)}

    @_told
    def stop_waiting_for_triggers(self) -> Dict[str, Any]:
        triggers.cancel_approval(self.account_key)
        return {"status": "on" if triggers.is_on(self.account_key) else "off"}

    @_told
    def turn_off_triggers(self) -> Dict[str, Any]:
        triggers.turn_off(self.account_key)
        return {"status": "off"}

    @_told
    def own_triggers(self) -> List[Dict[str, Any]]:
        if not triggers.is_on(self.account_key):
            return []
        return triggers.list_own(self.account_key)

    @_told
    def trigger_events(self, app: str) -> List[Dict[str, Any]]:
        return triggers.app_events(self.account_key, app)

    @_told
    def set_trigger_instructions(self, trigger_id: str, instructions: str) -> None:
        triggers.set_instructions(self.account_key, trigger_id, instructions)

    @_told
    def restart_trigger(self, trigger_id: str) -> str:
        return triggers.restart(self.account_key, trigger_id)

    @_told
    def list_triggers(self, app: str = "", event: str = "") -> Dict[str, Any]:
        """The triggers that are on and, for an app, the events it offers."""
        if not triggers.is_on(self.account_key):
            return {
                "status": "off",
                "note": (
                    "Triggers are not turned on yet. create_composio_trigger gives "
                    "the link where the user allows them."
                ),
            }
        own = triggers.list_own(self.account_key)
        if not app:
            return {"status": "on", "triggers": own}
        found, problem = self.resolve_app(app)
        if found is None:
            raise triggers.TriggerError(problem)
        out: Dict[str, Any] = {
            "status": "on",
            "triggers": [t for t in own if t["app"] == found.slug],
        }
        if event:
            out["events"] = [triggers.find_event(self.account_key, found.slug, event)]
            return out
        events = triggers.app_events(self.account_key, found.slug)
        if not events:
            out["note"] = f"Composio has no triggers for {found.name}."
        elif _size(events) + _size(out) <= LOOKUP_SIZE:
            out["events"] = events
        else:
            out["events"] = {
                e["event"]: [r["key"] for r in e["settings"] if r["required"]]
                for e in events
            }
            out["note"] = (
                "Event ids with the settings each one needs. Name one in `event` "
                "for its details."
            )
        return out

    @_told
    def create_trigger(
        self,
        app: str,
        event: str,
        settings: Optional[Dict[str, Any]] = None,
        app_account: str = "",
        instructions: str = "",
    ) -> Dict[str, Any]:
        """Turn one event of an app on, or say where the user allows triggers."""
        found, problem = self.resolve_app(app)
        if found is None:
            raise triggers.TriggerError(problem)
        access = self.turn_on_triggers()
        if "error" in access:
            raise triggers.TriggerError(access["error"])
        if access["result"]["status"] != "on":
            return {
                **access["result"],
                "message": (
                    "Triggers need the user's approval once. Give them the link and "
                    "the code: they approve if Composio's page shows the same code. "
                    "When they say it is done, call this again."
                ),
            }
        row = triggers.find_event(self.account_key, found.slug, event)
        now = self.connection(found.slug)
        account, problem = self._pick_account(found.slug, app_account, now)
        if account is None:
            raise triggers.TriggerError(problem)
        trigger_id = triggers.create(
            self.account_key,
            found.slug,
            row,
            settings,
            app_account=account["id"],
            only_one=len(now["result"]["accounts"]) == 1,
            instructions=str(instructions or ""),
        )
        return {
            "status": "on",
            "trigger_id": trigger_id,
            "app": found.slug,
            "event": row["event"],
            "app_account": account["id"],
        }

    @_told
    def delete_trigger(self, trigger_id: str) -> Dict[str, Any]:
        gone = triggers.delete(self.account_key, (trigger_id or "").strip())
        return {"deleted": trigger_id, "app": gone["app"], "event": gone["event"]}

    # ── Composio's sandbox ───────────────────────────────────────────────

    def _run_in_sandbox(
        self, tool: str, names: Tuple[str, ...], text: str, session_id: str
    ) -> Dict[str, Any]:
        if not (text or "").strip():
            return {"error": "Nothing to run."}
        tools = self.list_tools_sync()
        if "error" in tools:
            return tools
        known = (tools["result"].get(tool) or {}).get("properties") or {}
        name = next((n for n in names if n in known), names[0])
        return self._call(
            tool,
            {name: text, "session_id": session_id or None},
            writes=True,
            timeout=RUN_TIMEOUT,
        )

    def run_python(self, code: str, session_id: str = "") -> Dict[str, Any]:
        return self._run_in_sandbox(
            WORKBENCH, ("code_to_execute", "code"), code, session_id
        )

    def run_shell(self, command: str, session_id: str = "") -> Dict[str, Any]:
        return self._run_in_sandbox(SHELL, ("command", "cmd"), command, session_id)


def _active(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [a for a in state["accounts"] if a["status"] == "active"]


def brief(state: Dict[str, Any]) -> Dict[str, Any]:
    """A connection as the agent needs it."""
    return compact(
        {
            "app": state["app"],
            "status": state["status"],
            "accounts": [
                {
                    "id": a["id"],
                    "name": a["name"],
                    "user": a["user"],
                    "default": a["is_default"] or None,
                    "status": None if a["status"] == "active" else a["status"],
                }
                for a in state["accounts"]
            ],
            "error": state.get("error"),
        }
    )
