"""Higgsfield client: Higgsfield's official hosted API at mcp.higgsfield.ai.

Higgsfield's supported way for an app to act as a person's own Higgsfield
account is its hosted endpoint ``https://mcp.higgsfield.ai/mcp``, spoken over
Streamable HTTP (JSON-RPC 2.0 over HTTPS POST; a response comes back as JSON
or as a short server-sent-event stream). Generations bill the account's own
plan credits. (Higgsfield's separate developer API bills a prepaid dollar
balance instead and cannot use plan credits, so it is not used here.)

Auth (``mcp.higgsfield.ai/oauth2``, discovered from the server's metadata):
OAuth 2.0 with dynamic client registration (RFC 7591), PKCE S256, a public
client (no secret), scopes ``openid email offline_access``, refresh tokens.
The account identity comes from the ``id_token`` the code exchange returns.
Loopback ``http://localhost`` redirects are accepted.

Each call: ``initialize`` once per session (``Mcp-Session-Id`` header), then
``tools/call``. A 401 refreshes the token and reopens the session; a 404 on a
session id reopens it. Reads retry 429 and 5xx; generation calls never retry,
because Higgsfield may already have accepted (and billed) a submission whose
response was lost.

Generation tools take one ``params`` object whose fields depend on the model
(``models_explore`` lists each model's fields and media roles); their schema
in the tool list is empty, so those fields go out as given.
"""

from __future__ import annotations

import asyncio
import base64
import json
import mimetypes
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...logger import get_logger

logger = get_logger(__name__)

MCP_URL = "https://mcp.higgsfield.ai/mcp"
# Canonical resource id from /.well-known/oauth-protected-resource (RFC 8707).
RESOURCE = "https://mcp.higgsfield.ai/mcp"
AUTH_BASE = "https://mcp.higgsfield.ai/oauth2"
AUTHORIZE_URL = f"{AUTH_BASE}/authorize"
TOKEN_URL = f"{AUTH_BASE}/token"
REGISTER_URL = f"{AUTH_BASE}/register"
SCOPES = "openid email offline_access"

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "CraftBot", "version": "1.0"}
_REFRESH_MARGIN = 120.0
API_TIMEOUT = 90.0
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3

# The dynamic client registration, kept once per install and reused for
# every sign-in (its id also refreshes every account's tokens).
REGISTRATION_FILE = "higgsfield_client.json"

# How long a generation call waits for its result when asked to.
WAIT_LIMIT = 240.0
# Job states that are still running; anything else is final.
RUNNING_STATES = frozenset(
    {
        "queued",
        "pending",
        "in_progress",
        "in_queue",
        "processing",
        "running",
        "waiting",
        "starting",
        "submitted",
        "created",
        "training",
    }
)
_UPLOAD_TIMEOUT = httpx.Timeout(60.0, write=900.0)
_DOWNLOAD_TIMEOUT = httpx.Timeout(60.0, read=300.0)
# URL path parts that mark a preview rather than the result itself.
_PREVIEW_MARKS = ("thumb", "preview", "poster", "cover", "min", "blur", "small")


@dataclass
class HiggsfieldRegistration:
    client_id: str = ""
    redirect_uri: str = ""
    registered_at: float = 0.0


@dataclass
class HiggsfieldCredential:
    access_token: str = ""
    refresh_token: str = ""
    # Epoch seconds the access token stops working; 0 = unknown.
    token_expiry: float = 0.0
    # The registered client the grant belongs to (refresh must reuse it).
    client_id: str = ""
    user_id: str = ""
    email: str = ""
    name: str = ""


HIGGSFIELD = IntegrationSpec(
    name="higgsfield",
    cred_class=HiggsfieldCredential,
    cred_file="higgsfield.json",
    platform_id="higgsfield",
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
            f"Higgsfield client registration failed ({r.status_code}): {r.text[:200]}"
        )
    data = r.json()
    if not data.get("client_id"):
        raise RuntimeError("Higgsfield client registration returned no client_id")
    return data


def registration_tuple(
    reg: Optional[HiggsfieldRegistration], redirect_uri: str
) -> Tuple[bool, str]:
    """(usable, client_id) for a stored registration and this redirect."""
    if reg is None or not reg.client_id:
        return False, ""
    return reg.redirect_uri == redirect_uri, reg.client_id


def jwt_claims(token: str) -> Dict[str, Any]:
    """Claims of a JWT, read without verification (identity hint only)."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        return {}
    try:
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def identity_from_tokens(tokens: Dict[str, Any]) -> Dict[str, str]:
    """``{user_id, email, name}`` from the token response: the OpenID
    ``id_token`` first, then the access token's own claims."""
    sources = [
        jwt_claims(str(tokens.get("id_token") or "")),
        jwt_claims(str(tokens.get("access_token") or "")),
    ]

    def pick(*keys: str) -> str:
        for source in sources:
            for key in keys:
                value = source.get(key)
                if isinstance(value, (str, int)) and str(value).strip():
                    return str(value).strip()
        return ""

    given = pick("given_name")
    family = pick("family_name")
    return {
        "user_id": pick("sub", "user_id", "uid"),
        "email": pick("email"),
        "name": pick("name", "preferred_username")
        or " ".join(p for p in (given, family) if p),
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
    parse. A tool error keeps its text whole: Higgsfield puts the next step
    there (a ``Recovery:`` line, the valid values of a rejected field)."""
    if not isinstance(result, dict):
        return {"error": "Higgsfield returned an unexpected result"}
    parts = result.get("content") or []
    texts = [
        p.get("text", "")
        for p in parts
        if isinstance(p, dict) and p.get("type") == "text"
    ]
    if result.get("isError"):
        return {
            "error": " ".join(t for t in texts if t).strip()
            or "Higgsfield reported an error"
        }
    decoded: List[Any] = []
    for t in texts:
        try:
            decoded.append(json.loads(t))
        except ValueError:
            decoded.append(t)
    structured = result.get("structuredContent")
    if structured is not None:
        extra = [d for d in decoded if d != structured]
        if not extra:
            return {"ok": True, "result": structured}
        merged = (
            dict(structured) if isinstance(structured, dict) else {"data": structured}
        )
        key = "text" if "text" not in merged else "text_content"
        merged[key] = extra[0] if len(extra) == 1 else extra
        return {"ok": True, "result": merged}
    if len(decoded) == 1:
        return {"ok": True, "result": decoded[0]}
    return {"ok": True, "result": decoded}


# ════════════════════════════════════════════════════════════════════════
# Argument and result helpers
# ════════════════════════════════════════════════════════════════════════


def fit_arguments(
    schema: Optional[Dict[str, Any]], args: Dict[str, Any]
) -> Tuple[Dict[str, Any], List[str]]:
    """Keep the arguments a tool's live schema declares.

    Returns (arguments, ignored names). A schema with no declared
    properties (Higgsfield's generation tools) or no schema at all passes
    everything through."""
    if not isinstance(schema, dict):
        return dict(args), []
    properties = schema.get("properties")
    if not isinstance(properties, dict) or not properties:
        return dict(args), []
    if schema.get("additionalProperties") is True:
        return dict(args), []
    fitted = {k: v for k, v in args.items() if k in properties}
    return fitted, [k for k in args if k not in properties]


def clean(values: Dict[str, Any]) -> Dict[str, Any]:
    """Arguments without the unset ones (None, empty string, empty list)."""
    return {k: v for k, v in values.items() if v not in (None, "", [], {})}


def medias(items: Any, default_role: str = "image") -> List[Dict[str, Any]]:
    """Media references for a generation's ``medias`` list.

    A plain id (an uploaded media_id or a finished job_id) becomes
    ``{"value": id, "role": default_role}``; an object passes through with
    ``id``/``media_id``/``job_id`` read as its ``value``."""
    if isinstance(items, (str, dict)):
        items = [items]
    out: List[Dict[str, Any]] = []
    for item in items or []:
        if isinstance(item, dict):
            value = (
                item.get("value")
                or item.get("id")
                or item.get("media_id")
                or item.get("job_id")
            )
            if not value:
                continue
            entry = {
                k: v for k, v in item.items() if k not in ("id", "media_id", "job_id")
            }
            entry["value"] = str(value)
            entry.setdefault("role", default_role)
            out.append(entry)
        elif str(item or "").strip():
            out.append({"value": str(item).strip(), "role": default_role})
    return out


def _walk(
    obj: Any, path: Tuple[str, ...] = ()
) -> Iterable[Tuple[Tuple[str, ...], Any]]:
    yield path, obj
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _walk(value, path + (str(key),))
    elif isinstance(obj, list):
        for n, value in enumerate(obj):
            yield from _walk(value, path + (str(n),))


def job_ids_in(result: Any) -> List[str]:
    """Job ids in a submission result: ``jobs[].job_id|id`` or a top-level
    ``job_id``/``jobId``/``id`` beside a status."""
    if not isinstance(result, dict):
        return []
    ids: List[str] = []
    jobs = result.get("jobs")
    if isinstance(jobs, list):
        for job in jobs:
            if isinstance(job, dict):
                value = job.get("job_id") or job.get("jobId") or job.get("id")
                if value:
                    ids.append(str(value))
            elif isinstance(job, str) and job:
                ids.append(job)
    for key in ("job_id", "jobId", "job_set_id"):
        value = result.get(key)
        if value and str(value) not in ids and key != "job_set_id":
            ids.append(str(value))
    if not ids and result.get("id") and result.get("status"):
        ids.append(str(result["id"]))
    if not ids and isinstance(result.get("job"), dict):
        return job_ids_in(result["job"])
    return ids


def job_state(job: Any) -> str:
    if not isinstance(job, dict):
        return ""
    value = job.get("status") or job.get("state")
    if isinstance(value, dict):
        value = value.get("status") or value.get("state")
    return str(value or "").strip().lower()


def result_urls(job: Any) -> List[str]:
    """The result file URLs of a job, previews and thumbnails dropped when a
    full result is also present."""
    scope = job
    if isinstance(job, dict):
        for key in ("results", "result", "outputs", "output", "result_urls"):
            if job.get(key):
                scope = job[key]
                break
    found: List[Tuple[Tuple[str, ...], str]] = []
    for path, value in _walk(scope):
        if isinstance(value, str) and value.startswith("https://"):
            if path and path[-1].lower() in ("upload_url", "authorize_url", "link"):
                continue
            found.append((path, value))

    def preview(path: Tuple[str, ...]) -> bool:
        return any(mark in part.lower() for part in path for mark in _PREVIEW_MARKS)

    full = [url for path, url in found if not preview(path)]
    urls = full or [url for _, url in found]
    seen: List[str] = []
    for url in urls:
        if url not in seen:
            seen.append(url)
    return seen


def compact_job(job_id: str, job: Any) -> Dict[str, Any]:
    """A job as the agent needs it: id, state, model, result URLs."""
    if not isinstance(job, dict):
        return {"job_id": job_id, "status": "", "detail": job}
    out: Dict[str, Any] = {
        "job_id": str(job.get("id") or job.get("job_id") or job_id),
        "status": job_state(job),
    }
    for key in ("type", "model", "job_set_type", "created_at", "error", "fail_reason"):
        if job.get(key) not in (None, "", [], {}):
            out[key] = job[key]
    urls = result_urls(job)
    if urls:
        out["urls"] = urls
    if job.get("poll_after_seconds") is not None:
        out["poll_after_seconds"] = job["poll_after_seconds"]
    return out


_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str, fallback: str) -> str:
    cleaned = _UNSAFE_NAME.sub("_", Path(name).name).strip(" .")
    return cleaned or fallback


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for n in range(1, 1000):
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
    return path


def download_to_sync(url: str, folder: Path, stem: str) -> Tuple[Path, int]:
    """Stream ``url`` into ``folder`` (via a .part file); the name comes from
    the URL, else ``stem`` plus the extension of the content type."""
    folder.mkdir(parents=True, exist_ok=True)
    with httpx.stream(
        "GET", url, timeout=_DOWNLOAD_TIMEOUT, follow_redirects=True
    ) as r:
        if r.status_code != 200:
            raise RuntimeError(f"download failed ({r.status_code})")
        name = unquote(Path(urlparse(url).path).name)
        if not Path(name).suffix:
            ctype = (r.headers.get("content-type") or "").split(";")[0].strip()
            name = stem + (mimetypes.guess_extension(ctype) or "")
        dest = unique_path(folder / safe_filename(name, stem))
        partial = dest.with_name(dest.name + ".part")
        written = 0
        with open(partial, "wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
                written += len(chunk)
    os.replace(partial, dest)
    return dest, written


def put_bytes_sync(
    upload_url: str, data: bytes, headers: Dict[str, str]
) -> Optional[str]:
    """PUT a file to a presigned upload URL. Returns an error or None."""
    try:
        r = httpx.put(
            upload_url, content=data, headers=headers, timeout=_UPLOAD_TIMEOUT
        )
    except Exception as e:
        return f"File upload failed: {e}"
    if r.status_code not in (200, 201, 204):
        return f"File upload failed ({r.status_code}): {r.text[:200]}"
    return None


def media_kind(path_or_type: str) -> str:
    """image, video or audio for a filename or MIME type; else file."""
    ctype = path_or_type
    if "/" not in ctype or "." in Path(ctype).name:
        ctype = mimetypes.guess_type(path_or_type)[0] or ""
    head = ctype.split("/")[0]
    return head if head in ("image", "video", "audio") else "file"


def _first_value(obj: Any, keys: Tuple[str, ...]) -> Any:
    """First non-empty value under any of ``keys`` anywhere in ``obj``."""
    for _, value in _walk(obj):
        if isinstance(value, dict):
            for key in keys:
                found = value.get(key)
                if found not in (None, "", [], {}):
                    return found
    return None


# ════════════════════════════════════════════════════════════════════════
# Client
# ════════════════════════════════════════════════════════════════════════


@register_client
class HiggsfieldClient(BasePlatformClient):
    """Higgsfield for one account (see ``provider.py``)."""

    spec = HIGGSFIELD
    PLATFORM_ID = HIGGSFIELD.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[HiggsfieldCredential] = None
        self._persist = None
        self._session_id: str = ""
        self._protocol: str = PROTOCOL_VERSION
        self._next_id = 0
        self._lock = asyncio.Lock()
        # name -> tool entry (description, inputSchema) from the live list.
        self._tools: Optional[Dict[str, Dict[str, Any]]] = None
        # Why the last attempt to read the list failed.
        self._list_error: Optional[Dict[str, Any]] = None
        # TikTok publish tokens from prepare, by publish session id.
        self._publish_tokens: Dict[str, str] = {}

    # ── credential plumbing ──────────────────────────────────────────────

    def bind_credential(self, credential: Dict[str, Any], persist) -> None:
        known = set(HiggsfieldCredential.__dataclass_fields__)
        self._cred = HiggsfieldCredential(
            **{k: v for k, v in (credential or {}).items() if k in known}
        )
        self._persist = persist
        self._session_id = ""

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> HiggsfieldCredential:
        if self._cred is None:
            raise RuntimeError("Higgsfield client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Dict[str, Any]:
        return {"error": "Higgsfield has no messaging; use the generation actions."}

    # ── token lifecycle ──────────────────────────────────────────────────

    def _refresh_sync(self) -> bool:
        cred = self._load()
        if not (cred.refresh_token and cred.client_id):
            logger.warning(
                "[HIGGSFIELD] Cannot refresh (no refresh token or client id). Reconnect the account."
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
            logger.warning(f"[HIGGSFIELD] Token refresh failed: {e}")
            return False
        if r.status_code != 200:
            logger.warning(
                f"[HIGGSFIELD] Token refresh failed ({r.status_code}): {r.text[:200]}"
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

    def _post_sync(
        self, body: Dict[str, Any], token: str, retry: bool = True
    ) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self._protocol,
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        attempts = _MAX_ATTEMPTS if retry else 1
        last: Optional[httpx.Response] = None
        for attempt in range(attempts):
            r = httpx.post(MCP_URL, json=body, headers=headers, timeout=API_TIMEOUT)
            if r.status_code not in _RETRY_STATUSES:
                return r
            last = r
            if attempt < attempts - 1:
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
                "error": "Higgsfield refused the sign-in token",
                "details": {"status": 401},
            }
        if r.status_code != 200:
            return {
                "error": f"Higgsfield did not open a session ({r.status_code})",
                "details": {"status": r.status_code, "body": r.text[:300]},
            }
        msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
        if not msg or "error" in msg:
            return {
                "error": "Higgsfield rejected the session",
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

    async def rpc(
        self, method: str, params: Dict[str, Any], retry: bool = True
    ) -> Dict[str, Any]:
        """One JSON-RPC request with session setup and token refresh.
        ``retry=False`` sends the request at most once (a 401 or an expired
        session is answered before Higgsfield acts, so those still resend).
        Returns ``{ok, result}`` or ``{error, details}``."""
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
                                "error": "Higgsfield sign-in expired. Reconnect Higgsfield in Settings.",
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
                        retry,
                    )
                except httpx.TimeoutException:
                    if retry:
                        return {
                            "error": "Higgsfield did not answer in time; try again."
                        }
                    return {
                        "error": (
                            "Higgsfield did not answer in time. The request may still "
                            "have been accepted: check list_higgsfield_generations "
                            "before sending it again."
                        )
                    }
                except Exception as e:
                    return {"error": f"Higgsfield request failed: {e}"}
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
                        "error": "Higgsfield rate limit reached; try again in a minute.",
                        "details": {"status": 429},
                    }
                if r.status_code not in (200, 202):
                    return {
                        "error": f"Higgsfield API error {r.status_code}",
                        "details": {"status": r.status_code, "body": r.text[:300]},
                    }
                msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
                if msg is None:
                    return {"error": "Higgsfield returned no response"}
                if "error" in msg:
                    err = msg["error"] or {}
                    return {
                        "error": f"Higgsfield error: {err.get('message') or err}",
                        "details": err,
                    }
                return {"ok": True, "result": msg.get("result") or {}}
            return {"error": "Higgsfield request failed after retries"}

    async def list_tools_raw(self) -> Dict[str, Any]:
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

    async def tools(self) -> Optional[Dict[str, Dict[str, Any]]]:
        """The live tool list by name, read once per client. None while the
        list cannot be read."""
        if self._tools is None:
            res = await self.list_tools_raw()
            if "error" in res:
                self._list_error = res
                return None
            self._list_error = None
            self._tools = {
                t["name"]: t
                for t in res["result"]
                if isinstance(t, dict) and t.get("name")
            }
        return self._tools

    def _signed_out(self) -> Optional[Dict[str, Any]]:
        """The sign-in error when the last tool-list read was refused."""
        err = self._list_error or {}
        return dict(err) if (err.get("details") or {}).get("status") == 401 else None

    def _schema(self, name: str) -> Optional[Dict[str, Any]]:
        """A tool's input schema from the list already read."""
        schema = ((self._tools or {}).get(name) or {}).get("inputSchema")
        return schema if isinstance(schema, dict) else None

    async def tool(
        self, name: str, args: Dict[str, Any], write: bool = False
    ) -> Dict[str, Any]:
        """Call one Higgsfield tool with arguments fitted to its live schema.

        ``write=True`` sends it at most once (generations bill credits). A
        failed call carries the arguments the tool accepts."""
        tools = await self.tools()
        if tools is None and self._signed_out():
            return self._signed_out()
        if tools is not None and name not in tools:
            return {
                "error": f"Higgsfield does not offer '{name}' for this account.",
                "details": {"hint": "list_higgsfield_tools shows what it offers."},
            }
        schema = self._schema(name)
        fitted, ignored = fit_arguments(schema, args)
        res = await self.rpc(
            "tools/call", {"name": name, "arguments": fitted}, retry=not write
        )
        res = res if "error" in res else shape_tool_result(res["result"])
        if "error" in res:
            props = (schema or {}).get("properties") or {}
            if props:
                res["details"] = {
                    "higgsfield": res.get("details"),
                    "accepted_arguments": sorted(props),
                    "required_arguments": (schema or {}).get("required") or [],
                }
            return res
        if ignored:
            res["ignored_arguments"] = ignored
        return res

    async def _params_tool(
        self, name: str, fields: Dict[str, Any], write: bool = True
    ) -> Dict[str, Any]:
        """Call a tool that takes one ``params`` object (Higgsfield's
        generation and editing tools). A tool that instead declares the
        fields at its top level gets them there."""
        if await self.tools() is None and self._signed_out():
            return self._signed_out()
        props = (self._schema(name) or {}).get("properties") or {}
        if props and "params" not in props and any(k in props for k in fields):
            return await self.tool(name, fields, write=write)
        return await self.tool(name, {"params": fields}, write=write)

    # ── jobs ─────────────────────────────────────────────────────────────

    async def get_job(self, job_id: str) -> Dict[str, Any]:
        if not str(job_id or "").strip():
            return {"error": "Give a job_id."}
        res = await self.tool("job_status", {"jobId": str(job_id).strip()})
        if "error" in res:
            return res
        return {"ok": True, "result": compact_job(job_id, res["result"])}

    async def wait_for_jobs(
        self, job_ids: List[str], timeout_seconds: float = 300
    ) -> Dict[str, Any]:
        """Poll jobs until every one is final or the time runs out."""
        if isinstance(job_ids, str):
            job_ids = [job_ids]
        pending = [str(j).strip() for j in job_ids or [] if str(j or "").strip()]
        if not pending:
            return {"error": "Give at least one job id."}
        deadline = time.monotonic() + max(0.0, float(timeout_seconds or 0))
        done: Dict[str, Dict[str, Any]] = {}
        last: Dict[str, Dict[str, Any]] = {}
        while pending:
            pause = 5.0
            for job_id in list(pending):
                res = await self.tool(
                    "job_status", {"jobId": job_id, "sync": len(pending) == 1}
                )
                if "error" in res:
                    done[job_id] = {"job_id": job_id, "error": res["error"]}
                    pending.remove(job_id)
                    continue
                job = compact_job(job_id, res["result"])
                if job["status"] in RUNNING_STATES:
                    last[job_id] = job
                    try:
                        pause = min(pause, float(job.get("poll_after_seconds") or 5))
                    except (TypeError, ValueError):
                        pass
                else:
                    done[job_id] = job
                    pending.remove(job_id)
            remaining = deadline - time.monotonic()
            if not pending or remaining <= 0:
                break
            await asyncio.sleep(max(1.0, min(pause, remaining)))
        ordered = [
            done.get(j) or last.get(j) or {"job_id": j, "status": "unknown"}
            for j in [str(x).strip() for x in job_ids]
            if j
        ]
        return {
            "ok": True,
            "result": {
                "all_done": not pending,
                "still_running": pending,
                "jobs": ordered,
            },
        }

    async def _submitted(
        self, res: Dict[str, Any], wait: bool, limit: float = WAIT_LIMIT
    ) -> Dict[str, Any]:
        """A submission's result, with its jobs waited on when asked."""
        if "error" in res:
            return res
        result = res["result"]
        ids = job_ids_in(result)
        out: Dict[str, Any] = {"job_ids": ids, "submission": result}
        if wait and ids:
            waited = await self.wait_for_jobs(ids, limit)
            if "error" not in waited:
                out["jobs"] = waited["result"]["jobs"]
                out["all_done"] = waited["result"]["all_done"]
        return {"ok": True, "result": out}

    async def list_generations(
        self,
        type: str = "",
        cursor: str = "",
        size: int = 20,
        only_completed: bool = True,
    ) -> Dict[str, Any]:
        return await self.tool(
            "show_generations",
            clean(
                {
                    "type": type,
                    "cursor": cursor,
                    "size": str(size) if size else None,
                    "only_completed": only_completed,
                }
            ),
        )

    async def download_results(
        self, job_id: str, save_dir: str, index: Optional[int] = None
    ) -> Dict[str, Any]:
        if not str(save_dir or "").strip():
            return {"error": "save_dir is required."}
        res = await self.get_job(job_id)
        if "error" in res:
            return res
        job = res["result"]
        if job.get("status") in RUNNING_STATES:
            return {
                "error": f"Job {job_id} is still {job['status']}; wait for it first.",
                "details": job,
            }
        urls = job.get("urls") or []
        if not urls:
            return {"error": f"Job {job_id} has no result files.", "details": job}
        if index is not None:
            if not 0 <= int(index) < len(urls):
                return {"error": f"index must be 0-{len(urls) - 1}."}
            urls = [urls[int(index)]]
        folder = Path(save_dir).expanduser()
        saved = []
        for n, url in enumerate(urls):
            try:
                path, size = await asyncio.to_thread(
                    download_to_sync, url, folder, f"higgsfield_{job_id}_{n + 1}"
                )
            except Exception as e:
                return {
                    "error": f"Could not save {url}: {e}",
                    "details": {"saved": saved},
                }
            saved.append({"path": str(path), "bytes": size, "url": url})
        return {"ok": True, "result": {"job_id": job_id, "files": saved}}

    # ── generation ───────────────────────────────────────────────────────

    @staticmethod
    def _gen_fields(
        quote_ref: str = "",
        options: Optional[Dict[str, Any]] = None,
        **fields: Any,
    ) -> Dict[str, Any]:
        if quote_ref:
            return {"ref": quote_ref}
        out = clean(fields)
        if isinstance(options, dict):
            out.update(options)
        return out

    async def generate_image(
        self,
        prompt: str = "",
        model: str = "auto",
        aspect_ratio: str = "",
        resolution: str = "",
        count: Optional[int] = None,
        references: Any = None,
        options: Optional[Dict[str, Any]] = None,
        use_unlimited: Optional[bool] = None,
        quote_ref: str = "",
        wait: bool = True,
    ) -> Dict[str, Any]:
        fields = self._gen_fields(
            quote_ref,
            options,
            model=model or "auto",
            prompt=prompt,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            count=count,
            medias=medias(references),
            use_unlim=use_unlimited,
        )
        return await self._submitted(
            await self._params_tool("generate_image", fields), wait
        )

    async def generate_video(
        self,
        prompt: str = "",
        model: str = "auto",
        duration: Optional[int] = None,
        aspect_ratio: str = "",
        resolution: str = "",
        start_image: str = "",
        end_image: str = "",
        references: Any = None,
        options: Optional[Dict[str, Any]] = None,
        use_unlimited: Optional[bool] = None,
        quote_ref: str = "",
        wait: bool = False,
    ) -> Dict[str, Any]:
        refs = medias(references)
        if start_image:
            refs.insert(0, {"value": start_image, "role": "start_image"})
        if end_image:
            refs.append({"value": end_image, "role": "end_image"})
        fields = self._gen_fields(
            quote_ref,
            options,
            model=model or "auto",
            prompt=prompt,
            duration=duration,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            medias=refs,
            use_unlim=use_unlimited,
        )
        return await self._submitted(
            await self._params_tool("generate_video", fields), wait
        )

    async def generate_audio(
        self,
        prompt: str = "",
        model: str = "seed_audio",
        voice_id: str = "",
        voice_type: str = "",
        variant: str = "",
        duration: Optional[float] = None,
        references: Any = None,
        options: Optional[Dict[str, Any]] = None,
        use_unlimited: Optional[bool] = None,
        quote_ref: str = "",
        wait: bool = True,
    ) -> Dict[str, Any]:
        fields = self._gen_fields(
            quote_ref,
            options,
            model=model or "seed_audio",
            prompt=prompt,
            voice_id=voice_id,
            voice_type=voice_type or ("preset" if voice_id else None),
            variant=variant,
            duration=duration,
            medias=medias(references, "audio"),
            use_unlim=use_unlimited,
        )
        return await self._submitted(
            await self._params_tool("generate_audio", fields), wait
        )

    async def generate_3d(
        self,
        model: str = "image_to_3d",
        references: Any = None,
        prompt: str = "",
        options: Optional[Dict[str, Any]] = None,
        quote_ref: str = "",
        wait: bool = False,
    ) -> Dict[str, Any]:
        fields = self._gen_fields(
            quote_ref,
            options,
            model=model or "image_to_3d",
            prompt=prompt,
            medias=medias(references),
        )
        return await self._submitted(
            await self._params_tool("generate_3d", fields), wait
        )

    async def generate_batch(
        self, kind: str, requests: List[Dict[str, Any]], wait: bool = False
    ) -> Dict[str, Any]:
        kind = str(kind or "").strip().lower()
        if kind not in ("image", "video", "audio"):
            return {"error": "kind must be image, video or audio."}
        if not isinstance(requests, list) or not 1 <= len(requests) <= 12:
            return {"error": "requests must list 1-12 generation params objects."}
        items = []
        for n, item in enumerate(requests):
            if not isinstance(item, dict):
                return {"error": f"requests[{n}] must be an object."}
            params = dict(item.get("params") or item)
            params.pop("index", None)
            if "medias" in params:
                params["medias"] = medias(params["medias"])
            if kind == "image":
                params.setdefault("model", "auto")
            items.append({"index": item.get("index", n), "params": params})
        res = await self.tool(f"generate_{kind}_batch", {"requests": items}, write=True)
        return await self._submitted(res, wait)

    async def estimate_cost(self, kind: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Credits a request would cost, without submitting it."""
        kind = str(kind or "").strip().lower()
        if not isinstance(params, dict) or not params:
            return {"error": "params must hold the request to price."}
        params = dict(params)
        if "medias" in params:
            params["medias"] = medias(params["medias"])
        if kind in ("image", "video", "audio"):
            tool = f"estimate_{kind}_cost"
            tools = await self.tools()
            if tools is None or tool in tools:
                if kind == "image":
                    params.setdefault("model", "auto")
                return await self.tool(tool, {"params": params}, write=True)
            if kind != "image":
                return {"error": f"Higgsfield does not price {kind} here."}
        by_kind = {
            "image": "generate_image",
            "3d": "generate_3d",
            "upscale_image": "upscale_image",
            "outpaint": "outpaint_image",
            "reframe": "reframe",
        }
        tool = by_kind.get(kind)
        if not tool:
            return {
                "error": "kind must be image, video, audio, 3d, upscale_image, outpaint or reframe."
            }
        params["get_cost"] = True
        return await self._params_tool(tool, params)

    # ── editing ──────────────────────────────────────────────────────────

    async def upscale_image(
        self,
        image_id: str,
        width: int,
        height: int,
        provider: str = "",
        options: Optional[Dict[str, Any]] = None,
        wait: bool = True,
    ) -> Dict[str, Any]:
        fields = self._gen_fields(
            "",
            options,
            image_id=image_id,
            width=width,
            height=height,
            provider=provider,
        )
        return await self._submitted(
            await self._params_tool("upscale_image", fields), wait
        )

    async def upscale_video(
        self,
        video_id: str,
        provider: str = "topaz",
        resolution: str = "",
        width: Optional[int] = None,
        height: Optional[int] = None,
        fps: Optional[int] = None,
        options: Optional[Dict[str, Any]] = None,
        wait: bool = False,
    ) -> Dict[str, Any]:
        fields = self._gen_fields(
            "",
            options,
            video_id=video_id,
            provider=provider or "topaz",
            resolution=resolution,
            width=width,
            height=height,
            fps=fps,
        )
        return await self._submitted(
            await self._params_tool("upscale_video", fields), wait
        )

    async def cut_out_background(
        self, media_id: str, media_type: str = "image", wait: bool = True
    ) -> Dict[str, Any]:
        fields = clean({"media_id": media_id, "media_type": media_type or "image"})
        return await self._submitted(
            await self._params_tool("remove_background", fields), wait
        )

    async def outpaint_image(
        self,
        image_id: str,
        aspect_ratio: str,
        width: Optional[int] = None,
        height: Optional[int] = None,
        options: Optional[Dict[str, Any]] = None,
        wait: bool = True,
    ) -> Dict[str, Any]:
        fields = self._gen_fields(
            "",
            options,
            image_id=image_id,
            aspect_ratio=aspect_ratio,
            width=width,
            height=height,
        )
        return await self._submitted(
            await self._params_tool("outpaint_image", fields), wait
        )

    async def reframe_video(
        self,
        video_id: str,
        aspect_ratio: str,
        resolution: str = "",
        duration_seconds: Optional[float] = None,
        references: Any = None,
        options: Optional[Dict[str, Any]] = None,
        wait: bool = False,
    ) -> Dict[str, Any]:
        refs = [{"value": video_id, "role": "video"}] + medias(references)
        fields = self._gen_fields(
            "",
            options,
            medias=refs,
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            duration_seconds=duration_seconds,
        )
        return await self._submitted(await self._params_tool("reframe", fields), wait)

    async def animate_character(
        self,
        image_id: str,
        motion_video_id: str,
        resolution: str = "",
        scene_control: str = "",
        wait: bool = False,
    ) -> Dict[str, Any]:
        fields = clean(
            {
                "image_id": image_id,
                "motion_video_id": motion_video_id,
                "resolution": resolution,
                "scene_control": scene_control,
            }
        )
        return await self._submitted(
            await self._params_tool("motion_control", fields), wait
        )

    async def change_voice(
        self,
        video_id: str,
        voice_id: str,
        voice_type: str = "preset",
        wait: bool = False,
    ) -> Dict[str, Any]:
        fields = clean(
            {
                "video_id": video_id,
                "voice_id": voice_id,
                "voice_type": voice_type or "preset",
            }
        )
        return await self._submitted(
            await self._params_tool("voice_change", fields), wait
        )

    async def dub_video(
        self, video_id: str, target_language: str, wait: bool = False
    ) -> Dict[str, Any]:
        fields = clean({"video_id": video_id, "target_language": target_language})
        return await self._submitted(await self._params_tool("dubbing", fields), wait)

    # ── media ────────────────────────────────────────────────────────────

    async def upload_file(self, file_path: str) -> Dict[str, Any]:
        """Upload a local file: presigned URL, PUT, confirm. Returns its
        media_id for use as a generation input."""
        path = Path(str(file_path or "")).expanduser()
        if not path.is_file():
            return {"error": f"No file at {file_path}."}
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        kind = media_kind(ctype)
        res = await self.tool(
            "media_upload", {"filename": path.name, "content_type": ctype}, write=True
        )
        if "error" in res:
            return res
        info = res["result"]
        upload_url = _first_value(info, ("upload_url", "uploadUrl", "presigned_url"))
        media_id = _first_value(info, ("media_id", "mediaId", "id"))
        if not (isinstance(upload_url, str) and upload_url.startswith("https://")):
            return {"error": "Higgsfield returned no upload URL.", "details": info}
        headers = _first_value(info, ("headers", "upload_headers"))
        headers = (
            {str(k): str(v) for k, v in headers.items()}
            if isinstance(headers, dict)
            else {"Content-Type": ctype}
        )
        data = await asyncio.to_thread(path.read_bytes)
        err = await asyncio.to_thread(put_bytes_sync, upload_url, data, headers)
        if err:
            return {"error": err}
        confirm = await self.tool(
            "media_confirm",
            clean({"type": kind, "media_id": str(media_id or "")}),
            write=True,
        )
        if "error" in confirm:
            return confirm
        confirmed = confirm["result"]
        return {
            "ok": True,
            "result": {
                "media_id": str(
                    _first_value(confirmed, ("media_id", "id")) or media_id or ""
                ),
                "type": kind,
                "url": _first_value(confirmed, ("url",))
                or _first_value(info, ("url", "public_url")),
                "file": str(path),
                "bytes": len(data),
            },
        }

    async def import_url(self, url: str, type: str = "auto") -> Dict[str, Any]:
        return await self.tool(
            "media_import_url", clean({"url": url, "type": type or "auto"}), write=True
        )

    async def list_media(
        self, type: str = "image", cursor: Optional[float] = None, size: int = 24
    ) -> Dict[str, Any]:
        return await self.tool(
            "show_medias",
            clean({"type": type or "image", "cursor": cursor, "size": size}),
        )

    # ── models, voices, presets ──────────────────────────────────────────

    async def explore_models(
        self,
        action: str = "list",
        type: str = "",
        query: str = "",
        model_id: str = "",
        input: str = "",
        limit: int = 20,
        after: str = "",
    ) -> Dict[str, Any]:
        return await self.tool(
            "models_explore",
            clean(
                {
                    "action": action or "list",
                    "type": type,
                    "query": query,
                    "model_id": model_id,
                    "input": input,
                    "limit": limit,
                    "after": after,
                }
            ),
        )

    async def list_voices(self, cursor: str = "", size: int = 20) -> Dict[str, Any]:
        return await self.tool("list_voices", clean({"cursor": cursor, "size": size}))

    async def list_presets(self) -> Dict[str, Any]:
        return await self.tool("presets_show", {})

    async def search_animations(
        self,
        query: str = "",
        group: str = "",
        category: str = "",
        limit: int = 20,
        after: str = "",
    ) -> Dict[str, Any]:
        return await self.tool(
            "animation_actions",
            clean(
                {
                    "query": query,
                    "group": group,
                    "category": category,
                    "limit": limit,
                    "after": after,
                }
            ),
        )

    # ── characters, elements, voices ─────────────────────────────────────

    async def list_characters(
        self, status: str = "", cursor: Optional[float] = None, size: int = 20
    ) -> Dict[str, Any]:
        return await self.tool(
            "show_characters",
            clean({"action": "list", "status": status, "cursor": cursor, "size": size}),
        )

    async def train_character(
        self, name: str, image_ids: List[str], type: str = "soul_2"
    ) -> Dict[str, Any]:
        images = [str(i).strip() for i in image_ids or [] if str(i or "").strip()]
        if not 5 <= len(images) <= 20:
            return {"error": "Soul training needs 5-20 photos of the same person."}
        return await self.tool(
            "show_characters",
            clean({"action": "train", "name": name, "images": images, "type": type}),
            write=True,
        )

    async def get_character(self, soul_id: str) -> Dict[str, Any]:
        return await self.tool(
            "show_characters", {"action": "status", "soul_id": soul_id}
        )

    async def list_elements(
        self, cursor: Optional[float] = None, size: int = 27
    ) -> Dict[str, Any]:
        return await self.tool(
            "show_reference_elements",
            clean({"action": "list", "cursor": cursor, "size": size}),
        )

    async def get_element(self, element_id: str) -> Dict[str, Any]:
        return await self.tool(
            "show_reference_elements", {"action": "get", "element_id": element_id}
        )

    async def create_element(
        self,
        images: Any,
        name: str = "",
        category: str = "auto",
        description: str = "",
    ) -> Dict[str, Any]:
        refs = []
        for item in images if isinstance(images, list) else [images]:
            if isinstance(item, dict):
                refs.append(item)
            elif str(item or "").strip():
                value = str(item).strip()
                refs.append(
                    {"url": value, "type": "media_input"}
                    if value.startswith("https://")
                    else {"id": value, "type": "media_input"}
                )
        if not refs:
            return {"error": "Give at least one image."}
        return await self.tool(
            "show_reference_elements",
            clean(
                {
                    "action": "create",
                    "medias": refs,
                    "name": name,
                    "category": category or "auto",
                    "description": description,
                }
            ),
            write=True,
        )

    async def delete_element(self, element_id: str) -> Dict[str, Any]:
        """Delete an element everywhere. Higgsfield previews a deletion and
        executes it with the preview's fingerprint; the host has already
        confirmed the deletion with the person (destructive operation)."""
        base = {
            "operation": "elements",
            "everywhere": True,
            "element_ids": [element_id],
        }
        preview = await self.tool("elements_delete", base, write=True)
        if "error" in preview:
            return preview
        fingerprint = _first_value(
            preview["result"], ("expected_fingerprint", "fingerprint")
        )
        if not fingerprint:
            return {
                "error": "Higgsfield did not return a deletion preview to confirm.",
                "details": preview["result"],
            }
        return await self.tool(
            "elements_delete",
            {**base, "expected_fingerprint": str(fingerprint)},
            write=True,
        )

    async def clone_voice(
        self,
        name: str,
        file_path: str = "",
        audio_media_id: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        if file_path:
            up = await self.upload_file(file_path)
            if "error" in up:
                return up
            if up["result"]["type"] != "audio":
                return {
                    "error": "Voice cloning needs an audio file (10 s to 3 min of speech)."
                }
            audio_media_id = up["result"]["media_id"]
        if not audio_media_id:
            return {"error": "Give file_path or audio_media_id."}
        return await self.tool(
            "create_voice_from_confirmed_audio",
            clean(
                {
                    "audio_media_id": audio_media_id,
                    "name": name,
                    "description": description,
                }
            ),
            write=True,
        )

    # ── account ──────────────────────────────────────────────────────────

    async def get_balance(self) -> Dict[str, Any]:
        return await self.tool("balance", {})

    async def list_transactions(
        self, cursor: Optional[int] = None, size: int = 20
    ) -> Dict[str, Any]:
        return await self.tool("transactions", clean({"cursor": cursor, "size": size}))

    async def list_workspaces(self) -> Dict[str, Any]:
        return await self.tool("list_workspaces", {})

    async def select_workspace(
        self, workspace_id: str = "", clear: bool = False
    ) -> Dict[str, Any]:
        if not clear and not workspace_id:
            return {
                "error": "Give workspace_id, or clear=true for the private workspace."
            }
        args = {"clear": True} if clear else {"workspace_id": workspace_id}
        return await self.tool("select_workspace", args, write=True)

    async def get_plans(self, intent: str = "") -> Dict[str, Any]:
        return await self.tool("show_plans_and_credits", clean({"intent": intent}))

    # ── analysis and clips ───────────────────────────────────────────────

    async def analyze_video(
        self, video_id: str = "", youtube_url: str = ""
    ) -> Dict[str, Any]:
        if bool(video_id) == bool(youtube_url):
            return {"error": "Give exactly one of video_id or youtube_url."}
        return await self.tool(
            "video_analysis_create",
            clean({"video_input_id": video_id, "youtube_url": youtube_url}),
            write=True,
        )

    async def get_video_analysis(self, analysis_id: str) -> Dict[str, Any]:
        return await self.tool(
            "video_analysis_status", {"video_analyze_id": analysis_id}
        )

    async def list_video_analyses(
        self, cursor: Optional[float] = None, size: int = 20
    ) -> Dict[str, Any]:
        return await self.tool(
            "video_analysis_jobs", clean({"cursor": cursor, "size": size})
        )

    async def predict_virality(self, video_id: str) -> Dict[str, Any]:
        return await self.tool(
            "virality_predictor",
            {
                "action": "create",
                "params": {"medias": [{"value": video_id, "role": "video"}]},
            },
            write=True,
        )

    async def create_clips(
        self,
        youtube_urls: List[str],
        clips_num: Optional[int] = None,
        clip_aspect: str = "",
        subtitle_font: str = "",
    ) -> Dict[str, Any]:
        urls = [youtube_urls] if isinstance(youtube_urls, str) else youtube_urls
        return await self.tool(
            "personal_clipper_create",
            clean(
                {
                    "urls": [u for u in urls or [] if u],
                    "clips_num": clips_num,
                    "clip_aspect": clip_aspect,
                    "subtitle_font": subtitle_font,
                }
            ),
            write=True,
        )

    async def get_clips(self, job_id: str) -> Dict[str, Any]:
        return await self.tool("personal_clipper_status", {"row_id": job_id})

    async def list_clip_jobs(self, cursor: str = "", limit: int = 20) -> Dict[str, Any]:
        return await self.tool(
            "personal_clipper_jobs", clean({"cursor": cursor, "limit": limit})
        )

    # ── TikTok publishing (through Higgsfield) ───────────────────────────

    async def list_tiktok_accounts(self) -> Dict[str, Any]:
        return await self.tool("tiktok_accounts", {})

    async def connect_tiktok(self, name: str = "") -> Dict[str, Any]:
        return await self.tool("tiktok_connect", clean({"name": name}), write=True)

    async def prepare_tiktok_post(
        self,
        connector_id: str,
        media_type: str,
        mode: str = "UPLOAD_TO_DRAFT",
        video_url: str = "",
        photo_images: Optional[List[str]] = None,
        title: str = "",
        description: str = "",
        privacy_level: str = "",
        is_aigc: Optional[bool] = None,
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        args = clean(
            {
                "connector_id": connector_id,
                "media_type": str(media_type or "").upper(),
                "mode": str(mode or "UPLOAD_TO_DRAFT").upper(),
                "video_url": video_url,
                "photo_images": photo_images,
                "title": title,
                "description": description,
                "privacy_level": privacy_level,
                "is_aigc": is_aigc,
            }
        )
        if isinstance(options, dict):
            args.update(options)
        res = await self.tool("tiktok_prepare_publish", args, write=True)
        if "ok" in res:
            session = _first_value(res["result"], ("publish_session_id",))
            token = _first_value(res["result"], ("publish_token",))
            if session and token:
                self._publish_tokens[str(session)] = str(token)
        return res

    async def publish_tiktok_post(
        self,
        connector_id: str,
        publish_session_id: str,
        media_type: str,
        mode: str = "UPLOAD_TO_DRAFT",
        privacy_level: str = "",
        title: str = "",
        description: str = "",
        is_aigc: Optional[bool] = None,
        publish_token: str = "",
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        token = publish_token or self._publish_tokens.get(str(publish_session_id), "")
        if not token:
            return {
                "error": "No publish token for this session; run prepare_higgsfield_tiktok_post again."
            }
        args = clean(
            {
                "connector_id": connector_id,
                "publish_session_id": publish_session_id,
                "publish_token": token,
                "media_type": str(media_type or "").upper(),
                "mode": str(mode or "UPLOAD_TO_DRAFT").upper(),
                "privacy_level": privacy_level,
                "title": title,
                "description": description,
                "is_aigc": is_aigc,
            }
        )
        if isinstance(options, dict):
            args.update(options)
        return await self.tool("tiktok_publish", args, write=True)

    async def get_tiktok_post_status(
        self, connector_id: str, publish_id: str
    ) -> Dict[str, Any]:
        return await self.tool(
            "tiktok_publish_status",
            {"connector_id": connector_id, "publish_id": publish_id},
        )

    # ── every other Higgsfield tool ──────────────────────────────────────

    async def list_tools(self, query: str = "") -> Dict[str, Any]:
        tools = await self.tools()
        if tools is None:
            return self._list_error or {
                "error": "Could not read Higgsfield's tool list."
            }
        words = [w for w in str(query or "").lower().split() if w]
        rows = []
        for name, entry in sorted(tools.items()):
            text = f"{name} {entry.get('title') or ''} {entry.get('description') or ''}".lower()
            if words and not all(w in text for w in words):
                continue
            description = " ".join(str(entry.get("description") or "").split())
            rows.append(
                {
                    "name": name,
                    "description": description[:240]
                    + ("..." if len(description) > 240 else ""),
                }
            )
        return {"ok": True, "result": {"count": len(rows), "tools": rows}}

    async def describe_tool(self, name: str) -> Dict[str, Any]:
        tools = await self.tools()
        if tools is None:
            return self._list_error or {
                "error": "Could not read Higgsfield's tool list."
            }
        entry = tools.get(str(name or "").strip())
        if entry is None:
            return {"error": f"Higgsfield has no tool named '{name}'."}
        return {
            "ok": True,
            "result": {
                "name": entry.get("name"),
                "description": entry.get("description") or "",
                "input_schema": entry.get("inputSchema") or {},
                "annotations": entry.get("annotations") or {},
            },
        }

    async def call_any_tool(
        self, name: str, arguments: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        if not str(name or "").strip():
            return {"error": "Give the tool name."}
        return await self.tool(str(name).strip(), arguments or {}, write=True)
