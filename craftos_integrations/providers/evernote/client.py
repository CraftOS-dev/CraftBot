"""Evernote client: Evernote's official hosted API at mcp.evernote.com.

Evernote's legacy Thrift API (EDAM) is deprecated and no longer issues keys
to new apps (dev.evernote.com/legacy). The supported way for an app to reach
a user's notes is Evernote's hosted endpoint ``https://mcp.evernote.com/mcp``,
spoken over Streamable HTTP (JSON-RPC 2.0 over HTTPS POST; a response comes
back as JSON or as a short server-sent-event stream).

Auth (``accounts.evernote.com``, discovered from the server's metadata):
OAuth 2.0 with dynamic client registration (RFC 7591; registering is the only
way to get a client id), PKCE S256, a public client (no secret), scopes
``read create write delete``, refresh tokens, and a userinfo endpoint for
the account identity. Loopback ``http://localhost`` redirects are allowed.

Each call: ``initialize`` once per session (``Mcp-Session-Id`` header), then
``tools/call``. A 401 refreshes the token and reopens the session; a 404 on a
session id reopens it; 429 and 5xx retry after ``Retry-After``.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import mimetypes
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...logger import get_logger
from .enml import enml_to_text, text_to_enml

logger = get_logger(__name__)

MCP_URL = "https://mcp.evernote.com/mcp"
# Canonical resource id from /.well-known/oauth-protected-resource (RFC 8707).
RESOURCE = "https://mcp.evernote.com"
AUTH_BASE = "https://accounts.evernote.com"
AUTHORIZE_URL = f"{AUTH_BASE}/auth/authorize"
TOKEN_URL = f"{AUTH_BASE}/auth/token"
REGISTER_URL = f"{AUTH_BASE}/auth/register"
USERINFO_URL = f"{AUTH_BASE}/auth/userinfo"
REVOKE_URL = f"{AUTH_BASE}/auth/revoke"
SCOPES = "read create write delete"

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "CraftOS", "version": "1.0"}
_REFRESH_MARGIN = 120.0
API_TIMEOUT = 60.0
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3

# The dynamic client registration, kept once per install and reused for
# every sign-in (its id also refreshes every account's tokens).
REGISTRATION_FILE = "evernote_client.json"

# Evernote's ENML formatting guide, served as a resource by the same server.
ENML_GUIDE_URI = "evernote://enml-guide"
_UPLOAD_TIMEOUT = httpx.Timeout(60.0, write=900.0)
_DOWNLOAD_TIMEOUT = httpx.Timeout(60.0, read=300.0)


@dataclass
class EvernoteRegistration:
    client_id: str = ""
    redirect_uri: str = ""
    registered_at: float = 0.0


@dataclass
class EvernoteCredential:
    access_token: str = ""
    refresh_token: str = ""
    # Epoch seconds the access token stops working; 0 = unknown.
    token_expiry: float = 0.0
    # The registered client the grant belongs to (refresh must reuse it).
    client_id: str = ""
    user_id: str = ""
    email: str = ""
    name: str = ""


EVERNOTE = IntegrationSpec(
    name="evernote",
    cred_class=EvernoteCredential,
    cred_file="evernote.json",
    platform_id="evernote",
)


# ════════════════════════════════════════════════════════════════════════
# Auth helpers (connect time)
# ════════════════════════════════════════════════════════════════════════


def register_client_sync(redirect_uri: str) -> Dict[str, Any]:
    """RFC 7591 dynamic client registration for this install."""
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
        raise RuntimeError(
            f"Evernote client registration failed ({r.status_code}): {r.text[:200]}"
        )
    data = r.json()
    if not data.get("client_id"):
        raise RuntimeError("Evernote client registration returned no client_id")
    return data


def _jwt_claims(token: str) -> Dict[str, Any]:
    """Claims of a JWT, read without verification (identity hint only)."""
    parts = token.split(".")
    if len(parts) != 3:
        return {}
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def fetch_identity_sync(access_token: str) -> Dict[str, str]:
    """``{user_id, email, name}`` from the userinfo endpoint, falling back
    to the access token's own claims."""
    info: Dict[str, Any] = {}
    try:
        r = httpx.get(
            USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=30.0,
        )
        if r.status_code == 200:
            data = r.json()
            info = data if isinstance(data, dict) else {}
    except Exception as e:
        logger.info(f"[EVERNOTE] userinfo failed: {e}")
    claims = _jwt_claims(access_token)

    def pick(*keys: str) -> str:
        for source in (info, claims):
            for key in keys:
                value = source.get(key)
                if isinstance(value, (str, int)) and str(value).strip():
                    return str(value).strip()
        return ""

    return {
        "user_id": pick("sub", "user_id", "userId", "id"),
        "email": pick("email"),
        "name": pick("name", "preferred_username", "username"),
    }


# ════════════════════════════════════════════════════════════════════════
# Streamable HTTP framing
# ════════════════════════════════════════════════════════════════════════


def parse_rpc_body(
    content_type: str, text: str, request_id: int
) -> Optional[Dict[str, Any]]:
    """The JSON-RPC message answering ``request_id`` from a JSON body or an
    SSE stream (``data:`` lines; events separated by blank lines)."""
    if "text/event-stream" in (content_type or ""):
        messages: List[Dict[str, Any]] = []
        data_lines: List[str] = []
        for line in (text or "").splitlines() + [""]:
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line.strip() == "" and data_lines:
                try:
                    msg = json.loads("\n".join(data_lines))
                    if isinstance(msg, dict):
                        messages.append(msg)
                except ValueError:
                    pass
                data_lines = []
    else:
        try:
            body = json.loads(text) if text else None
        except ValueError:
            return None
        messages = (
            body if isinstance(body, list) else [body] if isinstance(body, dict) else []
        )
    for msg in messages:
        if msg.get("id") == request_id and ("result" in msg or "error" in msg):
            return msg
    return None


def shape_tool_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """``tools/call`` result → the standard envelope.

    Structured content wins; otherwise text parts are JSON-decoded when they
    parse, and binary parts (images, embedded resources) are kept as-is for
    the operation that asked for them."""
    if not isinstance(result, dict):
        return {"error": "Evernote returned an unexpected result"}
    parts = result.get("content") or []
    texts = [
        p.get("text", "")
        for p in parts
        if isinstance(p, dict) and p.get("type") == "text"
    ]
    if result.get("isError"):
        return {
            "error": " ".join(t for t in texts if t).strip()
            or "Evernote reported an error"
        }
    blobs = [p for p in parts if isinstance(p, dict) and p.get("type") != "text"]
    decoded: List[Any] = []
    for t in texts:
        try:
            decoded.append(json.loads(t))
        except ValueError:
            decoded.append(t)
    structured = result.get("structuredContent")
    if structured is not None:
        # Text parts that only repeat the structured content add nothing;
        # anything else (get_note's ENML body, for one) is kept beside it.
        extra = [d for d in decoded if d != structured]
        if not extra and not blobs:
            return {"ok": True, "result": structured}
        merged = (
            dict(structured) if isinstance(structured, dict) else {"data": structured}
        )
        if extra:
            key = "text" if "text" not in merged else "text_content"
            merged[key] = extra[0] if len(extra) == 1 else extra
        if blobs:
            key = "content" if "content" not in merged else "content_parts"
            merged[key] = blobs
        return {"ok": True, "result": merged}
    if blobs:
        return {"ok": True, "result": {"text": decoded, "content": blobs}}
    if len(decoded) == 1:
        return {"ok": True, "result": decoded[0]}
    return {"ok": True, "result": decoded}


# ════════════════════════════════════════════════════════════════════════
# Argument fitting and result reading
# ════════════════════════════════════════════════════════════════════════


def fit_arguments(
    schema: Optional[Dict[str, Any]],
    args: Dict[str, Any],
    aliases: Optional[Dict[str, Tuple[str, ...]]] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """Map our argument names onto a tool's live input schema.

    Evernote rejects arguments a tool does not declare. Each argument goes
    out under its own name when the tool declares it, else under the first
    declared alias; arguments the tool does not take are returned as
    ignored. With no schema (the tool list could not be read) the arguments
    pass through unchanged."""
    if not isinstance(schema, dict):
        return dict(args), []
    properties = schema.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    open_schema = schema.get("additionalProperties") is True
    aliases = aliases or {}
    fitted: Dict[str, Any] = {}
    ignored: List[str] = []
    for key, value in args.items():
        target = next(
            (
                name
                for name in (key, *aliases.get(key, ()))
                if name in properties and name not in fitted
            ),
            None,
        )
        if target is None and open_schema:
            target = key
        if target is None:
            ignored.append(key)
        else:
            fitted[target] = value
    return fitted, ignored


def _args(**values: Any) -> Dict[str, Any]:
    """Keyword arguments without the unset (None) ones."""
    return {k: v for k, v in values.items() if v is not None}


def _first(obj: Any, keys: Tuple[str, ...], depth: int = 2) -> Any:
    """First non-empty value under any of ``keys``, looking into nested
    objects ``depth`` levels deep (results wrap records differently)."""
    if not isinstance(obj, dict):
        return None
    for key in keys:
        value = obj.get(key)
        if value not in (None, "", [], {}):
            return value
    if depth > 1:
        for value in obj.values():
            if isinstance(value, dict):
                found = _first(value, keys, depth - 1)
                if found is not None:
                    return found
    return None


def _find_enml(obj: Any, depth: int = 4) -> str:
    """The ENML document inside a get_note result (the string holding the
    ``<en-note`` root element), wherever the server put it."""
    if isinstance(obj, str):
        return obj if "<en-note" in obj else ""
    if depth <= 0:
        return ""
    values = (
        obj.values() if isinstance(obj, dict) else obj if isinstance(obj, list) else ()
    )
    for value in values:
        found = _find_enml(value, depth - 1)
        if found:
            return found
    return ""


def _https_url(obj: Any) -> str:
    """The download URL in a get_attachment result."""
    named = _first(obj, ("url", "downloadUrl", "signedUrl", "presignedUrl"))
    if isinstance(named, str) and named.startswith("https://"):
        return named
    if isinstance(obj, dict):
        for value in obj.values():
            if isinstance(value, str) and value.startswith("https://"):
                return value
    return ""


def _local_time_zone() -> Optional[str]:
    """This machine's IANA time zone, for date-relative search operators."""
    try:
        from tzlocal import get_localzone_name

        return get_localzone_name() or None
    except Exception:
        return None


_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_filename(name: str) -> str:
    cleaned = _UNSAFE_NAME.sub("_", Path(name).name).strip(" .")
    return cleaned or "attachment"


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path


def upload_bytes_sync(upload_url: str, data: bytes) -> Optional[str]:
    """Evernote's two-call upload to its storage: open a resumable session
    on ``upload_url`` (the session URL comes back in ``Location``), then PUT
    the bytes there as ``application/octet-stream``. Returns an error
    message, or None on success."""
    try:
        r = httpx.post(
            upload_url,
            headers={
                "x-goog-resumable": "start",
                "x-upload-content-length": str(len(data)),
            },
            content=b"",
            timeout=60.0,
        )
    except Exception as e:
        return f"Could not start the upload: {e}"
    session_url = r.headers.get("location", "")
    if r.status_code not in (200, 201) or not session_url:
        return f"Upload session was refused ({r.status_code}): {r.text[:200]}"
    try:
        r = httpx.put(
            session_url,
            content=data,
            headers={"Content-Type": "application/octet-stream"},
            timeout=_UPLOAD_TIMEOUT,
        )
    except Exception as e:
        return f"File upload failed: {e}"
    if r.status_code not in (200, 201):
        return f"File upload failed ({r.status_code}): {r.text[:200]}"
    return None


def download_to_sync(url: str, dest: Path) -> int:
    """Stream ``url`` into ``dest`` (via a .part file). Returns bytes written."""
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


# Second names Evernote may use for an argument a tool's schema does not
# declare under ours (tools whose parameters Evernote does not document).
_ID_ALIASES = ("id", "guid")
_NAME_ALIASES = ("label", "title")


# ════════════════════════════════════════════════════════════════════════
# Client
# ════════════════════════════════════════════════════════════════════════


@register_client
class EvernoteClient(BasePlatformClient):
    """Evernote for one account (see ``provider.py``)."""

    spec = EVERNOTE
    PLATFORM_ID = EVERNOTE.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[EvernoteCredential] = None
        self._persist = None
        self._session_id: str = ""
        self._protocol: str = PROTOCOL_VERSION
        self._next_id = 0
        self._lock = asyncio.Lock()
        # name -> inputSchema from the live tools/list, read once per client.
        self._schemas: Optional[Dict[str, Dict[str, Any]]] = None

    # ── credential plumbing ──────────────────────────────────────────────

    def bind_credential(self, credential: Dict[str, Any], persist) -> None:
        known = set(EvernoteCredential.__dataclass_fields__)
        self._cred = EvernoteCredential(
            **{k: v for k, v in (credential or {}).items() if k in known}
        )
        self._persist = persist
        self._session_id = ""

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> EvernoteCredential:
        if self._cred is None:
            raise RuntimeError("Evernote client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Dict[str, Any]:
        return {"error": "Evernote has no messaging; use the note actions."}

    # ── token lifecycle ──────────────────────────────────────────────────

    def _refresh_sync(self) -> bool:
        cred = self._load()
        if not (cred.refresh_token and cred.client_id):
            logger.warning(
                "[EVERNOTE] Cannot refresh (no refresh token or client id). Reconnect the account."
            )
            return False
        try:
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
        except Exception as e:
            logger.warning(f"[EVERNOTE] Token refresh failed: {e}")
            return False
        if r.status_code != 200:
            logger.warning(
                f"[EVERNOTE] Token refresh failed ({r.status_code}): {r.text[:200]}"
            )
            return False
        data = r.json()
        if not data.get("access_token"):
            return False
        cred.access_token = data["access_token"]
        # Refresh tokens may rotate.
        cred.refresh_token = data.get("refresh_token") or cred.refresh_token
        expires_in = float(data.get("expires_in") or 3600)
        cred.token_expiry = time.time() + expires_in
        if self._persist:
            self._persist(asdict(cred))
        return True

    async def _ensure_token(self, force: bool = False) -> str:
        cred = self._load()
        due = force or (
            cred.token_expiry and time.time() > cred.token_expiry - _REFRESH_MARGIN
        )
        if due and cred.refresh_token:
            ok = await asyncio.to_thread(self._refresh_sync)
            if ok:
                self._session_id = ""  # a new token opens a new session
        return cred.access_token

    # ── transport ────────────────────────────────────────────────────────

    def _post_sync(self, body: Dict[str, Any], token: str) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self._protocol,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        last: Optional[httpx.Response] = None
        for attempt in range(_MAX_ATTEMPTS):
            r = httpx.post(MCP_URL, json=body, headers=headers, timeout=API_TIMEOUT)
            if r.status_code not in _RETRY_STATUSES:
                return r
            last = r
            if attempt < _MAX_ATTEMPTS - 1:
                try:
                    wait = min(30.0, max(1.0, float(r.headers.get("Retry-After", "2"))))
                except ValueError:
                    wait = 2.0
                time.sleep(wait)
        return last  # type: ignore[return-value]

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    async def _open_session(self, token: str) -> Optional[Dict[str, Any]]:
        """``initialize`` + ``notifications/initialized``. Returns an error
        envelope on failure, None on success."""
        self._session_id = ""
        self._protocol = PROTOCOL_VERSION
        rid = self._new_id()
        r = await asyncio.to_thread(
            self._post_sync,
            {
                "jsonrpc": "2.0",
                "id": rid,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": CLIENT_INFO,
                },
            },
            token,
        )
        if r.status_code == 401:
            return {
                "error": "Evernote refused the sign-in token",
                "details": {"status": 401},
            }
        if r.status_code != 200:
            return {
                "error": f"Evernote did not open a session ({r.status_code})",
                "details": {"status": r.status_code, "body": r.text[:300]},
            }
        msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
        if not msg or "error" in msg:
            return {
                "error": "Evernote rejected the session",
                "details": (msg or {}).get("error"),
            }
        self._session_id = r.headers.get("mcp-session-id", "")
        self._protocol = (msg.get("result") or {}).get(
            "protocolVersion"
        ) or PROTOCOL_VERSION
        await asyncio.to_thread(
            self._post_sync,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            token,
        )
        return None

    async def rpc(self, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """One JSON-RPC request with session setup, token refresh and one
        retry. Returns ``{ok, result}`` or ``{error, details}``."""
        async with self._lock:
            refreshed = False
            for _ in range(3):
                token = await self._ensure_token()
                if not self._session_id:
                    err = await self._open_session(token)
                    if err is not None:
                        unauthorized = (err.get("details") or {}).get("status") == 401
                        if unauthorized and not refreshed:
                            refreshed = True
                            await self._ensure_token(force=True)
                            continue
                        if unauthorized:
                            return {
                                "error": "Evernote sign-in expired. Reconnect Evernote in Settings.",
                                "details": {"status": 401},
                            }
                        return err
                rid = self._new_id()
                try:
                    r = await asyncio.to_thread(
                        self._post_sync,
                        {
                            "jsonrpc": "2.0",
                            "id": rid,
                            "method": method,
                            "params": params,
                        },
                        token,
                    )
                except Exception as e:
                    return {"error": f"Evernote request failed: {e}"}
                if r.status_code == 401 and not refreshed:
                    refreshed = True
                    await self._ensure_token(force=True)
                    self._session_id = ""
                    continue
                if r.status_code == 404 and self._session_id:
                    self._session_id = ""  # session expired: reopen
                    continue
                if r.status_code == 429:
                    return {
                        "error": "Evernote rate limit reached; try again in a minute.",
                        "details": {"status": 429},
                    }
                if r.status_code not in (200, 202):
                    return {
                        "error": f"Evernote API error {r.status_code}",
                        "details": {"status": r.status_code, "body": r.text[:300]},
                    }
                msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
                if msg is None:
                    return {"error": "Evernote returned no response"}
                if "error" in msg:
                    err = msg["error"] or {}
                    return {
                        "error": f"Evernote error: {err.get('message') or err}",
                        "details": err,
                    }
                return {"ok": True, "result": msg.get("result") or {}}
            return {"error": "Evernote request failed after retries"}

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        res = await self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if "error" in res:
            return res
        return shape_tool_result(res["result"])

    async def list_tools(self) -> Dict[str, Any]:
        tools: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        while True:
            res = await self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            if "error" in res:
                return res
            tools.extend(res["result"].get("tools") or [])
            cursor = res["result"].get("nextCursor")
            if not cursor:
                return {"ok": True, "result": tools}

    async def tool_schemas(self) -> Optional[Dict[str, Dict[str, Any]]]:
        """Each tool's input schema from Evernote's live tool list, read once
        per client. None while the list cannot be read."""
        if self._schemas is None:
            res = await self.list_tools()
            if "error" in res:
                return None
            self._schemas = {
                t["name"]: (t.get("inputSchema") or {})
                for t in res["result"]
                if isinstance(t, dict) and t.get("name")
            }
        return self._schemas

    async def tool(
        self,
        name: str,
        args: Dict[str, Any],
        aliases: Optional[Dict[str, Tuple[str, ...]]] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Call one Evernote tool with arguments fitted to its live schema.

        ``extra`` goes out verbatim (exact Evernote field names). A failed
        call carries the arguments the tool accepts, so the next attempt
        can be corrected."""
        schemas = await self.tool_schemas()
        if schemas is not None and name not in schemas:
            return {
                "error": f"Evernote does not offer '{name}' for this account.",
                "details": {"available_tools": sorted(schemas)},
            }
        schema = schemas.get(name) if schemas is not None else None
        fitted, ignored = fit_arguments(schema, args, aliases)
        if extra:
            fitted.update(extra)
        res = await self.call_tool(name, fitted)
        if "error" in res:
            if isinstance(schema, dict):
                res["details"] = {
                    "evernote": res.get("details"),
                    "accepted_arguments": sorted(schema.get("properties") or {}),
                    "required_arguments": schema.get("required") or [],
                }
            return res
        if ignored:
            res["ignored_arguments"] = ignored
        return res

    async def _batched(
        self, name: str, ids: List[str], size: int, build: Any
    ) -> Dict[str, Any]:
        """Run ``name`` over ``ids`` in batches of ``size`` (Evernote's per
        call limit); ``build(batch)`` gives each call's arguments."""
        ids = [i for i in (ids or []) if i]
        if not ids:
            return {"error": "Give at least one note id."}
        batches: List[Any] = []
        for start in range(0, len(ids), size):
            batch = ids[start : start + size]
            res = await self.tool(name, build(batch))
            if "error" in res and not batches and start + size >= len(ids):
                return res
            batches.append(
                {"noteIds": batch, "error": res["error"]}
                if "error" in res
                else res["result"]
            )
        return {"ok": True, "result": batches[0] if len(batches) == 1 else batches}

    # ── notes ────────────────────────────────────────────────────────────

    async def create_note(
        self,
        title: str,
        text: Optional[str] = None,
        enml: Optional[str] = None,
        notebook_id: Optional[str] = None,
        space_id: Optional[str] = None,
        tag_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """create_note (always empty) plus edit_note to add the body."""
        if notebook_id and space_id:
            return {"error": "Pass notebook_id or space_id, not both."}
        res = await self.tool(
            "create_note",
            _args(
                title=title,
                notebookId=notebook_id,
                workspaceId=space_id,
                tagIds=tag_ids or None,
            ),
        )
        if "error" in res:
            return res
        created = res["result"]
        out = dict(created) if isinstance(created, dict) else {"result": created}
        note_id = _first(created, ("noteId", "guid", "noteGuid", "id"))
        out.setdefault("noteId", note_id)
        body = enml or (text_to_enml(text) if text else "")
        if body:
            if not note_id:
                out["content_error"] = (
                    "Evernote did not return the new note's id, so the body was not added."
                )
            else:
                edit = await self.tool(
                    "edit_note", {"noteId": note_id, "mode": "append", "content": body}
                )
                if "error" in edit:
                    out["content_error"] = edit["error"]
                    out["content_error_details"] = edit.get("details")
        return {"ok": True, "result": out}

    async def get_note(self, note_id: str) -> Dict[str, Any]:
        return await self.tool("get_note", {"noteId": note_id})

    async def read_note_text(self, note_id: str) -> Dict[str, Any]:
        """get_note with the ENML body turned into plain text."""
        res = await self.get_note(note_id)
        if "error" in res:
            return res
        note = res["result"]
        enml = _find_enml(note)
        out: Dict[str, Any] = {
            "noteId": _first(note, ("noteId", "guid", "id")) or note_id,
            "title": _first(note, ("title",)),
            "text": enml_to_text(enml) if enml else "",
        }
        for key in (
            "notebookId",
            "tags",
            "tagIds",
            "tasks",
            "resources",
            "state",
            "created",
            "updated",
            "createdAt",
            "updatedAt",
        ):
            value = _first(note, (key,))
            if value is not None:
                out[key] = value
        if not enml:
            out["note"] = note
        return {"ok": True, "result": out}

    async def append_to_note(
        self,
        note_id: str,
        text: Optional[str] = None,
        enml: Optional[str] = None,
        at_start: bool = False,
    ) -> Dict[str, Any]:
        body = enml or (text_to_enml(text) if text else "")
        if not body:
            return {"error": "Give the text (or enml) to add."}
        return await self.tool(
            "edit_note",
            {
                "noteId": note_id,
                "mode": "prepend" if at_start else "append",
                "content": body,
            },
        )

    async def edit_note(
        self,
        note_id: str,
        mode: Optional[str] = None,
        content: Optional[str] = None,
        find: Optional[str] = None,
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        if mode is None and title is None:
            return {"error": "Give a mode with content, a title, or both."}
        if mode is not None and mode not in ("append", "prepend", "replace"):
            return {"error": "mode must be append, prepend or replace."}
        if mode == "replace" and not find:
            return {"error": "replace needs find: the exact ENML to replace."}
        args = _args(noteId=note_id, mode=mode, find=find, title=title)
        if mode is not None:
            args["content"] = content or ""  # "" with replace removes `find`
        return await self.tool("edit_note", args)

    async def rename_note(self, note_id: str, title: str) -> Dict[str, Any]:
        return await self.tool("edit_note", {"noteId": note_id, "title": title})

    async def delete_note(self, note_id: str) -> Dict[str, Any]:
        return await self.tool("delete_note", {"noteId": note_id})

    async def restore_note(self, note_id: str) -> Dict[str, Any]:
        return await self.tool("restore_note", {"noteId": note_id})

    async def move_notes(
        self,
        note_ids: List[str],
        notebook_id: Optional[str] = None,
        space_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if bool(notebook_id) == bool(space_id):
            return {"error": "Pass exactly one of notebook_id or space_id."}
        return await self._batched(
            "move_notes",
            note_ids,
            5,
            lambda batch: _args(
                noteIds=batch,
                destinationNotebookId=notebook_id,
                destinationWorkspaceId=space_id,
            ),
        )

    async def update_note_tags(
        self,
        note_ids: List[str],
        add_tag_ids: Optional[List[str]] = None,
        remove_tag_ids: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        if not (add_tag_ids or remove_tag_ids):
            return {"error": "Give add_tag_ids, remove_tag_ids, or both."}
        return await self._batched(
            "update_note_tags",
            note_ids,
            50,
            lambda batch: _args(
                noteIds=batch,
                tagIdsToAdd=add_tag_ids or None,
                tagIdsToRemove=remove_tag_ids or None,
            ),
        )

    async def formatting_guide(self) -> Dict[str, Any]:
        res = await self.rpc("resources/read", {"uri": ENML_GUIDE_URI})
        if "error" in res:
            return res
        contents = res["result"].get("contents") or []
        text = "\n".join(
            c.get("text", "") for c in contents if isinstance(c, dict)
        ).strip()
        return {"ok": True, "result": text or contents}

    # ── search ───────────────────────────────────────────────────────────

    async def search_notes(
        self,
        query: str = "",
        limit: Optional[int] = None,
        offset: Optional[int] = None,
        any_term: Optional[bool] = None,
        extra_fields: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return await self.tool(
            "search_notes",
            _args(
                query=query or "",
                maxResults=limit,
                offset=offset,
                fullBooleanSearch=any_term,
                clientTimeZone=_local_time_zone(),
            ),
            aliases={
                "maxResults": ("limit", "maxNotes", "pageSize"),
                "offset": ("start",),
                "clientTimeZone": ("timeZone", "timezone"),
            },
            extra=extra_fields,
        )

    async def semantic_search(
        self,
        query: str,
        limit: Optional[int] = None,
        extra_fields: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return await self.tool(
            "semantic_search",
            _args(query=query, maxResults=limit),
            aliases={
                "query": ("text", "q", "searchQuery"),
                "maxResults": ("limit", "topK", "maxNotes", "pageSize"),
            },
            extra=extra_fields,
        )

    async def list_trash(
        self, query: str = "", limit: Optional[int] = None
    ) -> Dict[str, Any]:
        return await self.search_notes(f"intrash:true {query or ''}".strip(), limit)

    async def recent_notes(
        self, days: int = 7, limit: Optional[int] = None
    ) -> Dict[str, Any]:
        return await self.search_notes(f"updated:day-{max(1, int(days))}", limit)

    # ── notebooks ────────────────────────────────────────────────────────

    async def list_notebooks(
        self, query: str = "", limit: Optional[int] = None
    ) -> Dict[str, Any]:
        return await self.tool(
            "search_notebooks",
            _args(query=query or "", maxResults=limit),
            aliases={"maxResults": ("limit",)},
        )

    async def default_notebook(self) -> Dict[str, Any]:
        return await self.tool("search_notebooks", {"defaultOnly": True})

    async def create_notebook(
        self,
        name: str,
        space_id: Optional[str] = None,
        extra_fields: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return await self.tool(
            "create_notebook",
            _args(name=name, workspaceId=space_id),
            aliases={
                "name": _NAME_ALIASES + ("notebookName",),
                "workspaceId": ("spaceId",),
            },
            extra=extra_fields,
        )

    async def rename_notebook(self, notebook_id: str, name: str) -> Dict[str, Any]:
        return await self.tool(
            "rename_notebook",
            {"notebookId": notebook_id, "name": name},
            aliases={
                "notebookId": ("notebookGuid",) + _ID_ALIASES,
                "name": ("newName", "newLabel") + _NAME_ALIASES,
            },
        )

    async def move_notebook(
        self,
        notebook_id: str,
        space_id: Optional[str] = None,
        out_of_space: bool = False,
    ) -> Dict[str, Any]:
        if bool(space_id) == bool(out_of_space):
            return {
                "error": "Pass space_id to move the notebook into a Space, or "
                "out_of_space true to take it out of its Space."
            }
        return await self.tool(
            "move_notebook",
            {"notebookId": notebook_id, "destinationSpaceId": space_id or None},
            aliases={
                "notebookId": ("notebookGuid",) + _ID_ALIASES,
                "destinationSpaceId": ("destinationWorkspaceId",),
            },
        )

    # ── spaces ───────────────────────────────────────────────────────────

    async def list_spaces(self, query: str = "") -> Dict[str, Any]:
        return await self.tool("search_spaces", {"query": query or ""})

    async def get_space(self, space_id: str) -> Dict[str, Any]:
        return await self.tool(
            "get_space",
            {"workspaceId": space_id},
            aliases={
                "workspaceId": ("spaceId", "workspaceGuid", "spaceGuid") + _ID_ALIASES
            },
        )

    async def create_space(
        self,
        name: str,
        description: Optional[str] = None,
        space_type: Optional[str] = None,
        default_privilege: Optional[str] = None,
    ) -> Dict[str, Any]:
        return await self.tool(
            "create_space",
            _args(
                name=name,
                description=description,
                type=space_type.upper() if space_type else None,
                defaultPrivilege=default_privilege.upper()
                if default_privilege
                else None,
            ),
            aliases={"name": _NAME_ALIASES + ("spaceName",)},
        )

    # ── tags ─────────────────────────────────────────────────────────────

    async def list_tags(self, query: str = "") -> Dict[str, Any]:
        return await self.tool("search_tags", {"query": query or ""})

    async def create_tag(
        self, name: str, parent_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """create_tag (always top level) plus edit_tag to nest it."""
        res = await self.tool(
            "create_tag",
            {"name": name},
            aliases={"name": _NAME_ALIASES + ("tagName",)},
        )
        if "error" in res or not parent_id:
            return res
        created = res["result"]
        out = dict(created) if isinstance(created, dict) else {"result": created}
        tag_id = _first(created, ("tagId", "guid", "tagGuid", "id"))
        if not tag_id:
            out["parent_error"] = "Evernote did not return the new tag's id."
            return {"ok": True, "result": out}
        nest = await self.edit_tag(tag_id, parent_id=parent_id)
        if "error" in nest:
            out["parent_error"] = nest["error"]
        else:
            out["parentId"] = parent_id
        return {"ok": True, "result": out}

    async def edit_tag(
        self,
        tag_id: str,
        name: Optional[str] = None,
        parent_id: Optional[str] = None,
        move_to_top: bool = False,
    ) -> Dict[str, Any]:
        args = _args(tagId=tag_id, name=name, parentId=parent_id)
        if move_to_top:
            args["parentId"] = None
        if len(args) == 1:
            return {"error": "Give name, parent_id or move_to_top."}
        return await self.tool(
            "edit_tag",
            args,
            aliases={
                "tagId": ("tagGuid",) + _ID_ALIASES,
                "name": ("newName",) + _NAME_ALIASES,
                "parentId": ("parentTagId", "parentGuid"),
            },
        )

    # ── tasks ────────────────────────────────────────────────────────────

    async def search_tasks(
        self,
        status: Optional[str] = None,
        assignee: Optional[str] = None,
        due_from: Optional[str] = None,
        due_to: Optional[str] = None,
        priority: Optional[str] = None,
        flagged: Optional[bool] = None,
        recurring: Optional[bool] = None,
        text: Optional[str] = None,
        note_id: Optional[str] = None,
        cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        due = _args(**{"from": due_from, "to": due_to})
        return await self.tool(
            "search_tasks",
            _args(
                status=status,
                assigneeScope=assignee,
                dueDate=due or None,
                priority=priority,
                flagged=flagged,
                recurring=recurring,
                searchString=text,
                noteId=note_id,
                cursor=cursor,
            ),
        )

    async def search_assigned_tasks(
        self,
        status: Optional[str] = None,
        due_from: Optional[str] = None,
        due_to: Optional[str] = None,
        priority: Optional[str] = None,
        flagged: Optional[bool] = None,
        text: Optional[str] = None,
        note_id: Optional[str] = None,
        cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        due = _args(**{"from": due_from, "to": due_to})
        return await self.tool(
            "search_assigned_tasks",
            _args(
                status=status,
                dueDate=due or None,
                priority=priority,
                flagged=flagged,
                searchString=text,
                noteId=note_id,
                cursor=cursor,
            ),
        )

    async def create_task(
        self,
        label: str,
        note_id: Optional[str] = None,
        group_id: Optional[str] = None,
        position: Optional[str] = None,
        anchor: Optional[str] = None,
        due_date: Optional[str] = None,
        priority: Optional[str] = None,
        flagged: Optional[bool] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:
        """create_task (label and placement only) plus update_task for the
        due date, priority, flag and description."""
        if not note_id and (group_id or position or anchor):
            return {"error": "group_id, position and anchor need note_id."}
        if position in ("after", "before") and not anchor:
            return {
                "error": f"position '{position}' needs anchor: exact ENML from the note."
            }
        res = await self.tool(
            "create_task",
            _args(
                label=label,
                noteId=note_id,
                taskGroupNoteLevelId=group_id,
                mode=position,
                find=anchor,
            ),
        )
        if "error" in res:
            return res
        created = res["result"]
        out = dict(created) if isinstance(created, dict) else {"result": created}
        details = _args(
            dueDate=due_date,
            priority=priority,
            flag=flagged,
            description=description,
            timeZone=_local_time_zone() if due_date else None,
        )
        if details:
            task_id = _first(created, ("taskId", "id", "guid"))
            if not task_id:
                out["details_error"] = "Evernote did not return the new task's id."
            else:
                upd = await self.tool("update_task", {"taskId": task_id, **details})
                if "error" in upd:
                    out["details_error"] = upd["error"]
                else:
                    out["details_set"] = sorted(details)
        return {"ok": True, "result": out}

    async def get_task(self, task_id: str) -> Dict[str, Any]:
        return await self.tool(
            "get_task",
            {"taskId": task_id},
            aliases={"taskId": ("taskGuid",) + _ID_ALIASES},
        )

    async def update_task(
        self,
        task_id: str,
        label: Optional[str] = None,
        due_date: Optional[str] = None,
        clear_due_date: bool = False,
        priority: Optional[str] = None,
        flagged: Optional[bool] = None,
        description: Optional[str] = None,
        extra_fields: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        args = _args(
            taskId=task_id,
            label=label,
            dueDate=due_date,
            priority=priority,
            flag=flagged,
            description=description,
            timeZone=_local_time_zone() if due_date else None,
        )
        if clear_due_date:
            args["dueDate"] = None
        if len(args) == 1 and not extra_fields:
            return {
                "error": "Give at least one field to change (use "
                "complete_evernote_task to mark it done)."
            }
        return await self.tool(
            "update_task",
            args,
            aliases={"taskId": ("taskGuid",) + _ID_ALIASES},
            extra=extra_fields,
        )

    async def complete_task(self, task_id: str, reopen: bool = False) -> Dict[str, Any]:
        return await self.tool(
            "update_task",
            {"taskId": task_id, "status": "open" if reopen else "completed"},
            aliases={"taskId": ("taskGuid",) + _ID_ALIASES},
        )

    async def delete_task(self, task_id: str) -> Dict[str, Any]:
        return await self.tool(
            "delete_task",
            {"taskId": task_id},
            aliases={"taskId": ("taskGuid",) + _ID_ALIASES},
        )

    # ── attachments ──────────────────────────────────────────────────────

    async def list_attachments(self, note_id: str) -> Dict[str, Any]:
        res = await self.get_note(note_id)
        if "error" in res:
            return res
        found = _first(res["result"], ("resources", "attachments"))
        return {
            "ok": True,
            "result": {"noteId": note_id, "attachments": found or []},
        }

    async def attachment_link(self, note_id: str, hash: str) -> Dict[str, Any]:
        return await self.tool(
            "get_attachment",
            {"noteId": note_id, "hash": (hash or "").strip().lower()},
            aliases={
                "noteId": ("noteGuid",),
                "hash": ("resourceHash", "bodyHash", "md5"),
            },
        )

    async def download_attachment(
        self, note_id: str, hash: str, dest_path: str
    ) -> Dict[str, Any]:
        res = await self.attachment_link(note_id, hash)
        if "error" in res:
            return res
        info = res["result"]
        url = _https_url(info)
        if not url:
            return {
                "error": "Evernote returned no download link for this attachment.",
                "details": info,
            }
        name = _first(info, ("filename", "fileName"))
        mime = _first(info, ("mimeType", "mime"))
        wanted = (hash or "").strip().lower()
        target = Path(os.path.expanduser(dest_path))
        if target.is_dir() or dest_path.endswith(("/", "\\")):
            if not name:
                # The note's resource list names the file with this hash.
                listing = await self.list_attachments(note_id)
                for item in (listing.get("result") or {}).get("attachments") or []:
                    values = item.values() if isinstance(item, dict) else ()
                    if wanted in {str(v).lower() for v in values if isinstance(v, str)}:
                        name = _first(item, ("filename", "fileName", "name"))
                        mime = mime or _first(item, ("mimeType", "mime"))
                        break
            if not name:
                extension = mimetypes.guess_extension(str(mime or "")) or ""
                name = f"{wanted[:12] or 'attachment'}{extension}"
            target = _unique_path(target / _safe_filename(str(name)))
        try:
            size = await asyncio.to_thread(download_to_sync, url, target)
        except Exception as e:
            return {"error": f"Downloading the attachment failed: {e}"}
        return {
            "ok": True,
            "result": {
                "path": str(target),
                "filename": target.name,
                "size": size,
                "mimeType": mime,
            },
        }

    async def attach_file(
        self,
        note_id: str,
        file_path: str,
        mime_type: Optional[str] = None,
        filename: Optional[str] = None,
        position: str = "append",
    ) -> Dict[str, Any]:
        """Evernote's attachment flow end to end: start the upload, send the
        bytes to storage, register the file on the note, then place it in
        the note body (``position`` append, prepend, or none)."""
        path = Path(os.path.expanduser(file_path))
        if not path.is_file():
            return {"error": f"No file at {path}"}
        if position not in ("append", "prepend", "none"):
            return {"error": "position must be append, prepend or none."}
        data = await asyncio.to_thread(path.read_bytes)
        digest = hashlib.md5(data).hexdigest()
        size = len(data)
        mime = (
            mime_type
            or mimetypes.guess_type(path.name)[0]
            or "application/octet-stream"
        )
        name = filename or path.name
        start = await self.tool(
            "start_attachment_upload",
            {"noteId": note_id, "hash": digest, "sizeBytes": size},
        )
        if "error" in start:
            return start
        info = start["result"]
        if not _first(info, ("alreadyUploaded",)):
            upload_url = _first(info, ("uploadUrl",)) or _https_url(info)
            if not upload_url:
                return {"error": "Evernote returned no upload URL.", "details": info}
            err = await asyncio.to_thread(upload_bytes_sync, upload_url, data)
            if err:
                return {"error": err}
        fin = await self.tool(
            "finalize_attachment",
            _args(
                noteId=note_id,
                hash=digest,
                sizeBytes=size,
                mimeType=mime,
                filename=name,
            ),
        )
        if "error" in fin:
            return fin
        done = fin["result"]
        out: Dict[str, Any] = {
            "noteId": note_id,
            "filename": name,
            "mimeType": mime,
            "sizeBytes": size,
            "hash": digest,
            "attachment": done,
            "shown_in_note": False,
        }
        tag = _first(done, ("enMediaTag",))
        if position != "none" and tag:
            edit = await self.tool(
                "edit_note", {"noteId": note_id, "mode": position, "content": tag}
            )
            if "error" in edit:
                out["insert_error"] = edit["error"]
            else:
                out["shown_in_note"] = True
        return {"ok": True, "result": out}

    # ── account ──────────────────────────────────────────────────────────

    async def account_info(self) -> Dict[str, Any]:
        cred = self._load()
        token = await self._ensure_token()
        who = await asyncio.to_thread(fetch_identity_sync, token)
        return {
            "ok": True,
            "result": {
                "user_id": who["user_id"] or cred.user_id,
                "email": who["email"] or cred.email,
                "name": who["name"] or cred.name,
            },
        }


def registration_tuple(
    reg: Optional[EvernoteRegistration], redirect_uri: str
) -> Tuple[bool, str]:
    """(usable, client_id) for a stored registration and the current redirect."""
    if reg is None or not reg.client_id or reg.redirect_uri != redirect_uri:
        return False, ""
    return True, reg.client_id
