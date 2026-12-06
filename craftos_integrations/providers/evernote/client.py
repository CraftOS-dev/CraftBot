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
import json
import time
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...logger import get_logger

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
    if result.get("structuredContent") is not None:
        return {"ok": True, "result": result["structuredContent"]}
    blobs = [p for p in parts if isinstance(p, dict) and p.get("type") != "text"]
    decoded: List[Any] = []
    for t in texts:
        try:
            decoded.append(json.loads(t))
        except ValueError:
            decoded.append(t)
    if blobs:
        return {"ok": True, "result": {"text": decoded, "content": blobs}}
    if len(decoded) == 1:
        return {"ok": True, "result": decoded[0]}
    return {"ok": True, "result": decoded}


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


def registration_tuple(
    reg: Optional[EvernoteRegistration], redirect_uri: str
) -> Tuple[bool, str]:
    """(usable, client_id) for a stored registration and the current redirect."""
    if reg is None or not reg.client_id or reg.redirect_uri != redirect_uri:
        return False, ""
    return True, reg.client_id
