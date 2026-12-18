"""Canva client: Canva's official hosted MCP server at mcp.canva.com.

Canva's supported way for an AI app to act as a person's own Canva account
is its hosted server ``https://mcp.canva.com/mcp``, spoken over Streamable
HTTP (JSON-RPC 2.0 over HTTPS POST; a reply comes back as JSON or as a short
server-sent-event stream). Everything runs as the signed-in user, inside
their own permissions, plan and Canva AI allowance.

Auth (discovered from ``/.well-known/oauth-authorization-server``): OAuth 2.0
with dynamic client registration (RFC 7591), a public client (no secret),
PKCE S256, Canva's own scopes, ``resource=https://mcp.canva.com/mcp`` and
refresh tokens. Authorize forwards to Canva's own consent page on
canva.com. Loopback ``http://localhost`` redirects are accepted.

Tool generations: Canva serves different tool sets to different clients
and plans, and asks clients to read the live list instead of assuming one.
Newer servers offer ``create-design``, ``read-design`` and ``edit-design``;
others offer ``generate-design`` with ``create-design-from-candidate``,
``get-design`` / ``get-design-content`` and the start / perform / commit /
cancel editing-transaction tools. Each operation uses the first tool of its
step that the live list offers, and sends only the arguments that tool's
schema declares.

Each call: ``initialize`` once per session (``Mcp-Session-Id`` header), then
``tools/call``. A 401 refreshes the token and reopens the session; a 404 on
a session id reopens it. Reads retry 429 and 5xx; writes go out once, so a
lost response never creates a second design or a second comment.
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

MCP_URL = "https://mcp.canva.com/mcp"
# Canonical resource id from /.well-known/oauth-protected-resource/mcp (RFC 8707).
RESOURCE = "https://mcp.canva.com/mcp"
AUTH_BASE = "https://mcp.canva.com"
AUTHORIZE_URL = f"{AUTH_BASE}/authorize"
TOKEN_URL = f"{AUTH_BASE}/token"
REGISTER_URL = f"{AUTH_BASE}/register"
# Every scope the server lists, so each Canva tool works without a reconnect.
SCOPES = (
    "profile:read design:meta:read design:content:read design:content:write "
    "folder:read folder:write asset:read asset:write comment:read comment:write "
    "brandtemplate:meta:read brandtemplate:content:read "
    "brandtemplate:content:write brandkit:read help:answers:read "
    "help:answers:write"
)

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "CraftBot", "version": "1.0"}
_REFRESH_MARGIN = 120.0
# Design generation can take a minute on Canva's side (its docs ask for 60 s+).
API_TIMEOUT = 120.0
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3

# The dynamic client registration, kept once per install and reused for
# every sign-in (its id also refreshes every account's tokens).
REGISTRATION_FILE = "canva_client.json"

# How long a call waits for its job when asked to.
DESIGN_WAIT = 180.0
IMAGE_WAIT = 120.0
# Job states that are still running; anything else is final.
RUNNING_STATES = frozenset(
    {"pending", "in_progress", "polled_too_early", "queued", "running", "processing"}
)
# Job poll tools by job kind.
JOB_POLLERS = {
    "design": "get-create-design-async-job",
    "layers": "get-separate-image-layers-job",
    "image": "get-generate-image-job",
}
_DEFAULT_PAUSE = {"design": 10.0, "layers": 10.0, "image": 4.0}

_UPLOAD_TIMEOUT = httpx.Timeout(60.0, write=900.0)
_DOWNLOAD_TIMEOUT = httpx.Timeout(60.0, read=300.0)
# Canva pages (editor, viewer, "open generated image") rather than files.
_PAGE_HOSTS = ("www.canva.com", "canva.com", "canva.link")
_DESIGN_URL = re.compile(r"canva\.com/design/([A-Za-z0-9_-]+)")
# Names a tool may give its page-number list.
_PAGE_KEYS = ("pages", "page_numbers", "page_indexes", "page_indices")
_SHORTLINK = re.compile(r"^(?:https?://)?(?:www\.)?canva\.link/([A-Za-z0-9_-]+)")


@dataclass
class CanvaRegistration:
    client_id: str = ""
    redirect_uri: str = ""
    registered_at: float = 0.0


@dataclass
class CanvaCredential:
    access_token: str = ""
    refresh_token: str = ""
    # Epoch seconds the access token stops working; 0 = unknown.
    token_expiry: float = 0.0
    # The registered client the grant belongs to (refresh must reuse it).
    client_id: str = ""
    user_id: str = ""
    name: str = ""
    team_id: str = ""


CANVA = IntegrationSpec(
    name="canva",
    cred_class=CanvaCredential,
    cred_file="canva.json",
    platform_id="canva",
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
            f"Canva client registration failed ({r.status_code}): {r.text[:200]}"
        )
    data = r.json()
    if not data.get("client_id"):
        raise RuntimeError("Canva client registration returned no client_id")
    return data


def registration_tuple(
    reg: Optional[CanvaRegistration], redirect_uri: str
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


def identity_from_account(account: Any, access_token: str = "") -> Dict[str, str]:
    """``{user_id, name, team_id}`` from get-logged-in-account-details,
    falling back to the access token's own claims."""
    data = account if isinstance(account, dict) else {}
    claims = jwt_claims(access_token)

    def pick(*keys: str) -> str:
        for source in (data, claims):
            for key in keys:
                value = source.get(key)
                if isinstance(value, (str, int)) and str(value).strip():
                    return str(value).strip()
        return ""

    return {
        "user_id": pick("id", "user_id", "sub"),
        "name": pick("name", "display_name"),
        "team_id": pick("team_id"),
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


def shape_tool_result(
    result: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[Tuple[str, bytes]]]:
    """``tools/call`` result → (the standard envelope, inline media).

    Structured content wins; otherwise text parts are JSON-decoded when they
    parse. Inline images and audio come back separately as (MIME type,
    bytes) so their base64 never reaches the agent. A tool error keeps its
    text whole: Canva puts the reason and the next step there."""
    if not isinstance(result, dict):
        return {"error": "Canva returned an unexpected result"}, []
    parts = [p for p in result.get("content") or [] if isinstance(p, dict)]
    texts = [p.get("text", "") for p in parts if p.get("type") == "text"]
    media: List[Tuple[str, bytes]] = []
    links: List[Dict[str, Any]] = []
    for p in parts:
        kind = p.get("type")
        if kind in ("image", "audio") and p.get("data"):
            try:
                media.append(
                    (str(p.get("mimeType") or ""), base64.b64decode(p["data"]))
                )
            except (ValueError, TypeError):
                pass
        elif kind == "resource" and isinstance(p.get("resource"), dict):
            res = p["resource"]
            if res.get("blob"):
                try:
                    media.append(
                        (str(res.get("mimeType") or ""), base64.b64decode(res["blob"]))
                    )
                except (ValueError, TypeError):
                    pass
            elif res.get("text"):
                texts.append(str(res["text"]))
        elif kind == "resource_link" and p.get("uri"):
            links.append({k: p[k] for k in ("uri", "name", "mimeType") if k in p})
    if result.get("isError"):
        return {
            "error": " ".join(t for t in texts if t).strip()
            or "Canva reported an error"
        }, media
    decoded: List[Any] = []
    for t in texts:
        try:
            decoded.append(json.loads(t))
        except ValueError:
            decoded.append(t)
    structured = result.get("structuredContent")
    if structured is not None:
        extra = [d for d in decoded if d != structured]
        if not extra and not links:
            return {"ok": True, "result": structured}, media
        merged = (
            dict(structured) if isinstance(structured, dict) else {"data": structured}
        )
        if extra:
            key = "text" if "text" not in merged else "text_content"
            merged[key] = extra[0] if len(extra) == 1 else extra
        if links:
            merged["links"] = links
        return {"ok": True, "result": merged}, media
    if links:
        decoded.append({"links": links})
    if len(decoded) == 1:
        return {"ok": True, "result": decoded[0]}, media
    return {"ok": True, "result": decoded}, media


# ════════════════════════════════════════════════════════════════════════
# Argument and result helpers
# ════════════════════════════════════════════════════════════════════════


def fit_arguments(
    schema: Optional[Dict[str, Any]], args: Dict[str, Any]
) -> Tuple[Dict[str, Any], List[str]]:
    """Keep the arguments a tool's live schema declares.

    Returns (arguments, ignored names). A schema with no declared
    properties, or no schema at all, passes everything through."""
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


def _first_value(obj: Any, keys: Tuple[str, ...]) -> Any:
    """First non-empty value under any of ``keys`` anywhere in ``obj``."""
    for _, value in _walk(obj):
        if isinstance(value, dict):
            for key in keys:
                found = value.get(key)
                if found not in (None, "", [], {}):
                    return found
    return None


def edit_link(design_id: str) -> str:
    """Canva's documented editor link for a design id."""
    return f"https://www.canva.com/design/{design_id}/edit"


def _has_edit_url(entry: Dict[str, Any]) -> bool:
    if entry.get("edit_url") or entry.get("edit_design_url"):
        return True
    urls = entry.get("urls")
    return isinstance(urls, dict) and bool(urls.get("edit_url"))


def with_edit_links(obj: Any) -> Any:
    """Give every design in a result an ``edit_url`` (Canva's "design edit
    handoff": the user always gets a way to open the design in Canva).
    Designs are dicts carrying a ``design_id``, or an ``id`` starting with
    "D" beside design fields."""
    for _, value in _walk(obj):
        if not isinstance(value, dict) or _has_edit_url(value):
            continue
        design_id = value.get("design_id")
        if not (isinstance(design_id, str) and design_id.startswith("D")):
            design_id = value.get("id")
            looks_like_design = any(
                k in value for k in ("title", "urls", "page_count", "thumbnail")
            )
            if not (
                isinstance(design_id, str)
                and design_id.startswith("D")
                and looks_like_design
            ):
                continue
        value["edit_url"] = edit_link(design_id)
    return obj


def job_status(data: Any) -> str:
    """Lowercased status of a job response (top level or under ``job``)."""
    if not isinstance(data, dict):
        return ""
    value = data.get("status")
    if value in (None, "") and isinstance(data.get("job"), dict):
        value = data["job"].get("status")
    if isinstance(value, dict):
        value = value.get("status") or value.get("state")
    return str(value or "").strip().lower()


def poll_pause(data: Any, default: float) -> float:
    """``polling_policy.wait_seconds`` of a job response, bounded."""
    policy = data.get("polling_policy") if isinstance(data, dict) else None
    try:
        value = float((policy or {}).get("wait_seconds"))
    except (TypeError, ValueError):
        value = default
    return min(60.0, max(1.0, value))


def file_urls(obj: Any) -> List[str]:
    """Downloadable file URLs in a result: https links not on Canva's own
    page hosts (editor, viewer and "open generated image" pages)."""
    found: List[str] = []
    for path, value in _walk(obj):
        if not (isinstance(value, str) and value.startswith("https://")):
            continue
        if path and path[-1].lower() in ("upload_url", "uploadurl", "print_url"):
            continue
        host = (urlparse(value).hostname or "").lower()
        if host in _PAGE_HOSTS:
            continue
        if value not in found:
            found.append(value)
    return found


def export_format(
    file_type: str,
    pages: Optional[List[int]] = None,
    quality: Any = None,
    export_quality: str = "",
    size: str = "",
    width: Optional[int] = None,
    height: Optional[int] = None,
    lossless: Optional[bool] = None,
    transparent_background: Optional[bool] = None,
    as_single_image: Optional[bool] = None,
) -> Dict[str, Any]:
    """Canva export settings (``format``) for one file type."""
    kind = str(file_type or "").strip().lower().lstrip(".")
    kind = {"jpeg": "jpg", "powerpoint": "pptx", "ppt": "pptx", "video": "mp4"}.get(
        kind, kind
    )
    return clean(
        {
            "type": kind,
            "pages": [int(p) for p in pages or []],
            "quality": quality,
            "export_quality": export_quality,
            "size": size,
            "width": int(width) if width else None,
            "height": int(height) if height else None,
            "lossless": lossless,
            "transparent_background": transparent_background,
            "as_single_image": as_single_image,
        }
    )


def design_id_from(value: str) -> str:
    """A design id from an id or a canva.com/design/<id>/... link."""
    text = str(value or "").strip()
    match = _DESIGN_URL.search(text)
    return match.group(1) if match else text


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
    the URL, else ``stem`` plus the extension of the content type. A web
    page is refused: it is a link to open, not a file."""
    folder.mkdir(parents=True, exist_ok=True)
    with httpx.stream(
        "GET", url, timeout=_DOWNLOAD_TIMEOUT, follow_redirects=True
    ) as r:
        if r.status_code != 200:
            raise RuntimeError(f"download failed ({r.status_code})")
        ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype == "text/html":
            raise RuntimeError("the link opens a web page, not a file")
        name = unquote(Path(urlparse(url).path).name)
        if not Path(name).suffix:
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


def save_bytes_sync(data: bytes, mime_type: str, folder: Path, stem: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    ext = mimetypes.guess_extension((mime_type or "").split(";")[0].strip()) or ".bin"
    dest = unique_path(folder / safe_filename(stem + ext, stem))
    dest.write_bytes(data)
    return dest


def post_file_sync(upload_url: str, path: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    """POST a file's raw bytes to a Canva upload URL. Returns (the JSON
    reply, error)."""
    try:
        with open(path, "rb") as f:
            r = httpx.post(
                upload_url,
                content=f,
                headers={"Content-Type": "application/octet-stream"},
                timeout=_UPLOAD_TIMEOUT,
            )
    except Exception as e:
        return None, f"File upload failed: {e}"
    if r.status_code not in (200, 201):
        return None, f"File upload failed ({r.status_code}): {r.text[:200]}"
    try:
        data = r.json()
    except ValueError:
        return None, "Canva's upload reply was not JSON"
    return (data if isinstance(data, dict) else {"result": data}), ""


# ════════════════════════════════════════════════════════════════════════
# Client
# ════════════════════════════════════════════════════════════════════════


@register_client
class CanvaClient(BasePlatformClient):
    """Canva for one account (see ``provider.py``)."""

    spec = CANVA
    PLATFORM_ID = CANVA.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[CanvaCredential] = None
        self._persist = None
        self._session_id: str = ""
        self._protocol: str = PROTOCOL_VERSION
        self._next_id = 0
        self._lock = asyncio.Lock()
        # name -> tool entry (description, inputSchema) from the live list.
        self._tools: Optional[Dict[str, Dict[str, Any]]] = None
        # Why the last attempt to read the list failed.
        self._list_error: Optional[Dict[str, Any]] = None
        # Jobs this client started: id -> kind, and the latest continuation token.
        self._job_kinds: Dict[str, str] = {}
        self._job_tokens: Dict[str, str] = {}
        # Editing transaction -> design id (for previews).
        self._transactions: Dict[str, str] = {}

    # ── credential plumbing ──────────────────────────────────────────────

    def bind_credential(self, credential: Dict[str, Any], persist) -> None:
        known = set(CanvaCredential.__dataclass_fields__)
        self._cred = CanvaCredential(
            **{k: v for k, v in (credential or {}).items() if k in known}
        )
        self._persist = persist
        self._session_id = ""

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> CanvaCredential:
        if self._cred is None:
            raise RuntimeError("Canva client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Dict[str, Any]:
        return {"error": "Canva has no messaging; use comment_on_canva_design."}

    # ── token lifecycle ──────────────────────────────────────────────────

    def _refresh_sync(self) -> bool:
        cred = self._load()
        if not (cred.refresh_token and cred.client_id):
            logger.warning(
                "[CANVA] Cannot refresh (no refresh token or client id). Reconnect the account."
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
            logger.warning(f"[CANVA] Token refresh failed: {e}")
            return False
        if r.status_code != 200:
            logger.warning(
                f"[CANVA] Token refresh failed ({r.status_code}): {r.text[:200]}"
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
                    wait = float(r.headers.get("Retry-After", ""))
                except ValueError:
                    wait = 2.0 * (2**attempt)  # bounded exponential backoff
                time.sleep(min(30.0, max(1.0, wait)))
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
                "error": "Canva refused the sign-in token",
                "details": {"status": 401},
            }
        if r.status_code != 200:
            return {
                "error": f"Canva did not open a session ({r.status_code})",
                "details": {"status": r.status_code, "body": r.text[:300]},
            }
        msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
        if not msg or "error" in msg:
            return {
                "error": "Canva rejected the session",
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
        session is answered before Canva acts, so those still resend).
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
                                "error": "Canva sign-in expired. Reconnect Canva in Settings.",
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
                        return {"error": "Canva did not answer in time; try again."}
                    return {
                        "error": (
                            "Canva did not answer in time. The request may still have "
                            "gone through: check the user's designs "
                            "(search_canva_designs, newest first) before sending it again."
                        )
                    }
                except Exception as e:
                    return {"error": f"Canva request failed: {e}"}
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
                        "error": "Canva rate limit reached; try again in a minute.",
                        "details": {"status": 429},
                    }
                if r.status_code not in (200, 202):
                    return {
                        "error": f"Canva API error {r.status_code}",
                        "details": {"status": r.status_code, "body": r.text[:300]},
                    }
                msg = parse_rpc_body(r.headers.get("content-type", ""), r.text, rid)
                if msg is None:
                    return {"error": "Canva returned no response"}
                if "error" in msg:
                    err = msg["error"] or {}
                    return {
                        "error": f"Canva error: {err.get('message') or err}",
                        "details": err,
                    }
                return {"ok": True, "result": msg.get("result") or {}}
            return {"error": "Canva request failed after retries"}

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

    def _props(self, name: str) -> Dict[str, Any]:
        props = (self._schema(name) or {}).get("properties")
        return props if isinstance(props, dict) else {}

    async def _choose(self, *names: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        """The first of ``names`` the live list offers, or the error."""
        tools = await self.tools()
        if tools is None:
            return "", self._signed_out() or self._list_error or {
                "error": "Could not read Canva's tool list."
            }
        for name in names:
            if name in tools:
                return name, None
        return "", {
            "error": f"Canva does not offer {' or '.join(names)} for this account.",
            "details": {"hint": "list_canva_tools shows what it offers."},
        }

    async def tool(
        self,
        name: str,
        args: Dict[str, Any],
        write: bool = False,
        intent: str = "",
        media_dir: str = "",
    ) -> Dict[str, Any]:
        """Call one Canva tool with arguments fitted to its live schema.

        ``write=True`` sends it at most once. ``intent`` fills Canva's
        ``user_intent``. Inline images are saved to ``media_dir`` when given,
        else summarized; a failed call carries the arguments the tool accepts."""
        tools = await self.tools()
        if tools is None and self._signed_out():
            return self._signed_out()
        if tools is not None and name not in tools:
            return {
                "error": f"Canva does not offer '{name}' for this account.",
                "details": {"hint": "list_canva_tools shows what it offers."},
            }
        payload = dict(args)
        if intent:
            payload.setdefault("user_intent", intent[:255])
        schema = self._schema(name)
        fitted, ignored = fit_arguments(schema, payload)
        ignored = [k for k in ignored if k != "user_intent"]
        res = await self.rpc(
            "tools/call", {"name": name, "arguments": fitted}, retry=not write
        )
        media: List[Tuple[str, bytes]] = []
        if "error" not in res:
            res, media = shape_tool_result(res["result"])
        if "error" in res:
            props = (schema or {}).get("properties") or {}
            if props:
                res["details"] = {
                    "canva": res.get("details"),
                    "accepted_arguments": sorted(
                        p for p in props if p != "user_intent"
                    ),
                    "required_arguments": (schema or {}).get("required") or [],
                }
            return res
        if media:
            res["media"] = await self._keep_media(media, media_dir, name)
        if ignored:
            res["ignored_arguments"] = ignored
        return res

    async def _keep_media(
        self, media: List[Tuple[str, bytes]], media_dir: str, stem: str
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for n, (mime, data) in enumerate(media):
            entry: Dict[str, Any] = {"mime_type": mime, "bytes": len(data)}
            if str(media_dir or "").strip():
                try:
                    path = await asyncio.to_thread(
                        save_bytes_sync,
                        data,
                        mime,
                        Path(media_dir).expanduser(),
                        f"canva_{stem}_{n + 1}",
                    )
                    entry["path"] = str(path)
                except OSError as e:
                    entry["error"] = f"Could not save: {e}"
            out.append(entry)
        return out

    async def _save_files(
        self, urls: List[str], save_dir: str, stem: str
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Download ``urls`` into ``save_dir``: (saved, failed)."""
        folder = Path(save_dir).expanduser()
        saved: List[Dict[str, Any]] = []
        failed: List[Dict[str, Any]] = []
        for n, url in enumerate(urls):
            try:
                path, size = await asyncio.to_thread(
                    download_to_sync, url, folder, f"{stem}_{n + 1}"
                )
                saved.append({"path": str(path), "bytes": size})
            except Exception as e:
                failed.append({"url": url, "error": str(e)})
        return saved, failed

    async def _design_ref(self, value: str, keep_url: bool = False) -> Tuple[str, str]:
        """(design id or link to send, error). A canva.link shortlink is
        resolved first; a canva.com/design link becomes its id unless the
        tool takes links (``keep_url``: a share link carries its access)."""
        text = str(value or "").strip()
        if not text:
            return "", "Give the design_id (or a Canva design link)."
        short = _SHORTLINK.match(text)
        if short:
            res = await self.resolve_shortlink(short.group(1))
            if "error" in res:
                return "", res["error"]
            resolved = next(
                (
                    v
                    for _, v in _walk(res["result"])
                    if isinstance(v, str) and _DESIGN_URL.search(v)
                ),
                "",
            )
            if not resolved:
                return "", "Canva did not resolve the shortlink to a design."
            text = resolved
        if keep_url and text.startswith("http"):
            return text, ""
        return design_id_from(text), ""

    # ── jobs ─────────────────────────────────────────────────────────────

    def _remember_job(self, kind: str, data: Any) -> str:
        """The job id of a job-starting reply, recorded with its kind and
        continuation token so check_canva_job needs only the id."""
        if not isinstance(data, dict):
            return ""
        job = data.get("job") if isinstance(data.get("job"), dict) else {}
        job_id = str(data.get("job_id") or data.get("jobId") or job.get("id") or "")
        if job_id:
            self._job_kinds[job_id] = kind
            token = data.get("continuation_token")
            if token:
                self._job_tokens[job_id] = str(token)
        return job_id

    def _job_view(self, kind: str, job_id: str, data: Any) -> Dict[str, Any]:
        status = job_status(data)
        out: Dict[str, Any] = {"job_id": job_id, "kind": kind, "status": status}
        if isinstance(data, dict):
            for key in (
                "design",
                "result",
                "failure",
                "failureType",
                "failureMessage",
                "error",
                "job",
            ):
                if data.get(key) not in (None, "", [], {}):
                    out[key] = data[key]
            if status in RUNNING_STATES:
                out["next_check_seconds"] = poll_pause(data, _DEFAULT_PAUSE[kind])
                token = self._job_tokens.get(job_id)
                if token:
                    out["continuation_token"] = token
                instructions = (data.get("polling_policy") or {}).get("instructions")
                if instructions:
                    out["note"] = instructions
        return with_edit_links(out)

    async def _poll_once(
        self, kind: str, job_id: str, media_dir: str = ""
    ) -> Dict[str, Any]:
        if kind == "image":
            args: Dict[str, Any] = {"jobId": job_id}
        else:
            args = {
                "job_id": job_id,
                "continuation_token": self._job_tokens.get(job_id, ""),
            }
        res = await self.tool(
            JOB_POLLERS[kind],
            args,
            intent="Check the progress of a Canva job",
            media_dir=media_dir,
        )
        if "ok" in res and isinstance(res["result"], dict):
            token = res["result"].get("continuation_token")
            if token:
                self._job_tokens[job_id] = str(token)
        return res

    async def _follow(
        self,
        kind: str,
        job_id: str,
        first: Any,
        timeout: float,
        media_dir: str = "",
    ) -> Dict[str, Any]:
        """Poll a job until it is final or ``timeout`` runs out, never
        sooner than Canva's ``polling_policy`` asks."""
        data = first
        media: List[Dict[str, Any]] = []
        deadline = time.monotonic() + max(0.0, float(timeout or 0))
        while job_status(data) in RUNNING_STATES or not job_status(data):
            pause = poll_pause(data, _DEFAULT_PAUSE[kind])
            remaining = deadline - time.monotonic()
            if remaining <= 0 or pause > remaining:
                break
            await asyncio.sleep(pause)
            res = await self._poll_once(kind, job_id, media_dir)
            if "error" in res:
                res.setdefault("details", {})
                if isinstance(res["details"], dict):
                    res["details"]["job_id"] = job_id
                return res
            data = res["result"]
            media = res.get("media") or media
        view = self._job_view(kind, job_id, data)
        if media:
            view["media"] = media
        return {"ok": True, "result": view}

    async def check_job(
        self,
        job_id: str,
        continuation_token: str = "",
        kind: str = "",
        wait_seconds: int = 0,
    ) -> Dict[str, Any]:
        """Status (and result) of a design, image or layer-separation job."""
        job_id = str(job_id or "").strip()
        if not job_id:
            return {"error": "Give the job_id."}
        kind = str(kind or "").strip().lower() or self._job_kinds.get(job_id, "")
        if kind not in JOB_POLLERS:
            return {
                "error": "Say which kind of job this is: design, image or layers.",
                "details": {"kinds": sorted(JOB_POLLERS)},
            }
        if continuation_token:
            self._job_tokens[job_id] = str(continuation_token)
        if kind != "image" and not self._job_tokens.get(job_id):
            return {
                "error": "Give the continuation_token from the job's last response."
            }
        self._job_kinds[job_id] = kind
        res = await self._poll_once(kind, job_id)
        if "error" in res:
            return res
        out = await self._follow(kind, job_id, res["result"], float(wait_seconds or 0))
        if res.get("media") and "ok" in out:
            out["result"].setdefault("media", res["media"])
        return out

    # ── designs ──────────────────────────────────────────────────────────

    async def search_designs(
        self,
        query: str = "",
        ownership: str = "",
        sort_by: str = "",
        design_types: Optional[List[str]] = None,
        limit: Optional[int] = None,
        continuation: str = "",
    ) -> Dict[str, Any]:
        if str(query or "").strip():
            sort_by = "relevance"  # Canva requires it for keyword searches
        res = await self.tool(
            "search-designs",
            clean(
                {
                    "query": query,
                    "ownership": ownership,
                    "sort_by": sort_by,
                    "design_types": design_types,
                    "limit": limit,
                    "continuation": continuation,
                }
            ),
            intent=f"Find the user's Canva designs{f' about {query}' if query else ''}",
        )
        return with_edit_links(res)

    async def get_design(self, design_id: str) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id, keep_url=True)
        if err:
            return {"error": err}
        name, err_env = await self._choose("get-design", "read-design")
        if err_env:
            return err_env
        res = await self.tool(
            name,
            {"design_id": ref},
            intent="Look up a Canva design's details and links",
        )
        return with_edit_links(res)

    async def read_design(
        self,
        design_id: str,
        pages: Optional[List[int]] = None,
        filter: Optional[Dict[str, Any]] = None,
        transaction_id: str = "",
    ) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id, keep_url=True)
        if err:
            return {"error": err}
        name, err_env = await self._choose("read-design", "get-design-content")
        if err_env:
            return err_env
        args: Dict[str, Any] = {"design_id": ref}
        page_list = [int(p) for p in pages or []]
        if name == "read-design":
            args.update(clean({"filter": filter, "transaction_id": transaction_id}))
            key = self._nested_key(name, "filter", _PAGE_KEYS)
            if page_list and not filter and key:
                args["filter"] = {key: page_list}
        elif page_list:
            key = next((k for k in _PAGE_KEYS if k in self._props(name)), "pages")
            args[key] = page_list
        res = await self.tool(
            name, args, intent="Read the text and content of a Canva design"
        )
        if page_list and name == "read-design" and not filter and "filter" not in args:
            res.setdefault("ignored_arguments", []).append("pages")
        return with_edit_links(res)

    def _nested_key(self, name: str, prop: str, candidates: Tuple[str, ...]) -> str:
        """The first of ``candidates`` the live schema declares inside the
        object argument ``prop`` of tool ``name``."""
        inner = (self._props(name).get(prop) or {}).get("properties")
        if not isinstance(inner, dict):
            return ""
        return next((k for k in candidates if k in inner), "")

    async def list_design_pages(
        self, design_id: str, offset: Optional[int] = None, limit: Optional[int] = None
    ) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id, keep_url=True)
        if err:
            return {"error": err}
        return await self.tool(
            "get-design-pages",
            clean({"design_id": ref, "offset": offset, "limit": limit}),
            intent="List a Canva design's pages with thumbnails",
        )

    async def resolve_shortlink(self, shortlink: str) -> Dict[str, Any]:
        text = str(shortlink or "").strip()
        match = _SHORTLINK.match(text)
        short_id = match.group(1) if match else text.strip("/")
        if not short_id:
            return {"error": "Give the canva.link shortlink."}
        return await self.tool(
            "resolve-shortlink",
            {"shortlink_id": short_id},
            intent="Open a design shared as a Canva shortlink",
        )

    async def copy_design(
        self, design_id: str, page_numbers: Optional[List[int]] = None
    ) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        res = await self.tool(
            "copy-design",
            clean(
                {"design_id": ref, "page_numbers": [int(p) for p in page_numbers or []]}
            ),
            write=True,
            intent="Make a copy of a Canva design",
        )
        return with_edit_links(res)

    async def resize_design(
        self,
        design_id: str,
        preset: str = "",
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        preset = str(preset or "").strip()
        if not (preset or (width and height)):
            return {
                "error": "Give a preset (presentation, whiteboard) or width and height in pixels."
            }
        if width and height:
            target: Dict[str, Any] = {
                "type": "custom",
                "width": int(width),
                "height": int(height),
            }
        else:
            target = {"type": "preset", "name": preset}
        await self.tools()
        declared = self._props("resize-design").get("design_type") or {}
        value: Any = target
        if declared.get("type") == "string":
            value = preset if not (width and height) else f"{int(width)}x{int(height)}"
        res = await self.tool(
            "resize-design",
            {"design_id": ref, "design_type": value},
            write=True,
            intent="Make a resized copy of a Canva design",
        )
        return with_edit_links(res)

    async def merge_designs(
        self,
        type: str,
        operations: List[Dict[str, Any]],
        title: str = "",
        design_id: str = "",
    ) -> Dict[str, Any]:
        if type not in ("create_new_design", "modify_existing_design"):
            return {"error": "type is create_new_design or modify_existing_design."}
        if not operations:
            return {"error": "Give the page operations."}
        if type == "create_new_design" and not str(title or "").strip():
            return {"error": "A new design needs a title."}
        ref = ""
        if type == "modify_existing_design":
            ref, err = await self._design_ref(design_id)
            if err:
                return {"error": err}
        res = await self.tool(
            "merge-designs",
            clean(
                {
                    "type": type,
                    "operations": operations,
                    "title": title,
                    "design_id": ref,
                }
            ),
            write=True,
            intent="Combine, reorder, insert or delete pages of Canva designs",
        )
        return with_edit_links(res)

    async def import_design(
        self, url: str, name: str, design_type: str = ""
    ) -> Dict[str, Any]:
        if not str(url or "").startswith("https://"):
            return {"error": "Give a public https:// URL."}
        if not str(name or "").strip():
            return {"error": "Give the new design a name."}
        res = await self.tool(
            "import-design-from-url",
            clean({"url": url, "name": name, "intended_design_type": design_type}),
            write=True,
            intent="Turn a file at a public URL into a Canva design",
        )
        return with_edit_links(res)

    async def create_design(
        self,
        brief: str,
        format: str = "",
        design_type: str = "",
        outline: Optional[Dict[str, Any]] = None,
        references: Optional[List[Any]] = None,
        brand_kit_id: str = "",
        wait: bool = True,
    ) -> Dict[str, Any]:
        """A new design from a brief. Canva's newer servers build one design
        as a job (waited on by default); older ones return candidates for
        the user to choose from."""
        if not str(brief or "").strip():
            return {
                "error": "Give the brief: what to create, for whom, wording and style."
            }
        name, err_env = await self._choose("create-design", "generate-design")
        if err_env:
            return err_env
        intent = "Create a new Canva design from the user's brief"
        if name == "create-design":
            res = await self.tool(
                name,
                clean(
                    {
                        "brief": brief,
                        "format": format,
                        "outline": outline,
                        "references": references,
                        "brand_kit_id": brand_kit_id,
                    }
                ),
                write=True,
                intent=intent,
            )
            if "error" in res:
                return res
            data = res["result"]
            if job_status(data) == "failed":
                return {
                    "error": "Canva could not start the design.",
                    "details": data.get("failure") if isinstance(data, dict) else data,
                }
            job_id = self._remember_job("design", data)
            if not job_id:
                return with_edit_links(res)
            return await self._follow(
                "design", job_id, data, DESIGN_WAIT if wait else 0
            )
        if not str(design_type or "").strip():
            return {
                "error": (
                    "This Canva account generates by design type: give design_type "
                    "(for example presentation, doc, instagram_post, poster, flyer)."
                )
            }
        res = await self.tool(
            name,
            clean(
                {
                    "query": brief,
                    "design_type": design_type,
                    "asset_ids": [r for r in references or [] if isinstance(r, str)],
                    "brand_kit_id": brand_kit_id,
                }
            ),
            write=True,
            intent=intent,
        )
        if "error" in res:
            return res
        result = res["result"]
        job = result.get("job") if isinstance(result, dict) else None
        job = (
            job
            if isinstance(job, dict)
            else (result if isinstance(result, dict) else {})
        )
        candidates = _first_value(job, ("generated_designs", "candidates")) or []
        return {
            "ok": True,
            "result": {
                "job_id": str(job.get("id") or job.get("job_id") or ""),
                "candidates": candidates,
                "next_step": (
                    "Show the candidates to the user and let them pick one; then "
                    "create_canva_design_from_candidate with this job_id and the "
                    "chosen candidate_id. Never pick for them."
                ),
            },
        }

    async def create_design_from_candidate(
        self, job_id: str, candidate_id: str
    ) -> Dict[str, Any]:
        if not (str(job_id or "").strip() and str(candidate_id or "").strip()):
            return {"error": "Give the job_id and the candidate_id the user chose."}
        res = await self.tool(
            "create-design-from-candidate",
            {"job_id": str(job_id).strip(), "candidate_id": str(candidate_id).strip()},
            write=True,
            intent="Turn the design option the user chose into an editable design",
        )
        return with_edit_links(res)

    # ── images and uploads ───────────────────────────────────────────────

    async def upload_file(self, file_path: str) -> Dict[str, Any]:
        """Upload a local file (image, video, audio, PDF or document):
        single-use upload URL, then the raw bytes. Returns its ids."""
        path = Path(str(file_path or "")).expanduser()
        if not path.is_file():
            return {"error": f"No file at {file_path}."}
        res = await self.tool(
            "create-upload-url",
            {},
            write=True,
            intent="Upload the user's file to Canva",
        )
        if "error" in res:
            return res
        upload_url = _first_value(res["result"], ("uploadUrl", "upload_url"))
        if not (isinstance(upload_url, str) and upload_url.startswith("https://")):
            return {"error": "Canva returned no upload URL.", "details": res["result"]}
        reply, err = await asyncio.to_thread(post_file_sync, upload_url, path)
        if err:
            return {"error": err}
        ids = {
            key: str(reply[src])
            for key, src in (
                ("media_id", "mediaId"),
                ("video_id", "videoId"),
                ("file_id", "fileId"),
                ("media_id", "media_id"),
                ("asset_id", "assetId"),
            )
            if reply.get(src)
        }
        if not ids:
            return {"error": "Canva's upload reply named no file id.", "details": reply}
        return {
            "ok": True,
            "result": {
                **ids,
                "id": next(iter(ids.values())),
                "file": str(path),
                "bytes": path.stat().st_size,
            },
        }

    async def upload_from_url(self, url: str, name: str = "") -> Dict[str, Any]:
        if not str(url or "").startswith("https://"):
            return {"error": "Give a public https:// URL."}
        name = (
            str(name or "").strip()
            or unquote(Path(urlparse(url).path).name)
            or "upload"
        )
        return await self.tool(
            "upload-asset-from-url",
            {"url": url, "name": name},
            write=True,
            intent="Add an image or video from a public URL to the user's Canva uploads",
        )

    async def get_assets(self, asset_ids: List[str]) -> Dict[str, Any]:
        ids = [str(a).strip() for a in asset_ids or [] if str(a or "").strip()]
        if not ids:
            return {"error": "Give at least one asset id."}
        return await self.tool(
            "get-assets",
            {"asset_ids": ids},
            intent="Look up images and videos in Canva",
        )

    async def _references(
        self, media_ids: Optional[List[str]], files: Optional[List[str]]
    ) -> Tuple[List[Dict[str, Any]], str]:
        refs = [
            {"type": "MEDIA", "id": str(m).strip()}
            for m in media_ids or []
            if str(m or "").strip()
        ]
        for file_path in files or []:
            up = await self.upload_file(file_path)
            if "error" in up:
                return [], f"Could not upload {file_path}: {up['error']}"
            media_id = up["result"].get("media_id")
            if not media_id:
                return [], f"{file_path} is not an image Canva can use as a reference."
            refs.append({"type": "MEDIA", "id": media_id})
        return refs, ""

    async def generate_image(
        self,
        prompt: str,
        aspect_ratio: str = "",
        reference_media_ids: Optional[List[str]] = None,
        reference_files: Optional[List[str]] = None,
        wait: bool = True,
        save_dir: str = "",
    ) -> Dict[str, Any]:
        if not str(prompt or "").strip():
            return {"error": "Give the prompt, in the user's own words."}
        refs, err = await self._references(reference_media_ids, reference_files)
        if err:
            return {"error": err}
        res = await self.tool(
            "generate-image",
            clean(
                {
                    "prompt": prompt,
                    "aspectRatio": str(aspect_ratio or "").strip().upper(),
                    "imageReferences": refs,
                }
            ),
            write=True,
            intent="Generate an image the user asked for",
        )
        if "error" in res:
            return res
        job_id = self._remember_job("image", res["result"])
        if not job_id:
            return res
        out = await self._follow(
            "image",
            job_id,
            {"status": "pending"},
            IMAGE_WAIT if wait else 0,
            media_dir=save_dir,
        )
        if "error" in out or not save_dir:
            return out
        return await self._attach_files(out, save_dir, f"canva_image_{job_id}")

    async def _attach_files(
        self, res: Dict[str, Any], save_dir: str, stem: str
    ) -> Dict[str, Any]:
        """Save a finished result's files (URLs and inline media) to
        ``save_dir`` and list them under ``saved_files``."""
        result = res.get("result")
        if job_status(result) in RUNNING_STATES:
            return res
        saved, failed = await self._save_files(file_urls(result), save_dir, stem)
        if isinstance(result, dict):
            result["saved_files"] = saved
            if failed:
                result["files_not_saved"] = failed
        return res

    async def cut_out_background(
        self, media_id: str, save_dir: str = ""
    ) -> Dict[str, Any]:
        if not str(media_id or "").strip():
            return {"error": "Give the image's media_id (upload the image first)."}
        res = await self.tool(
            "remove-background",
            {"sourceMedia": str(media_id).strip()},
            write=True,
            intent="Remove an image's background, keeping the subject",
            media_dir=save_dir,
        )
        if "error" in res or not save_dir:
            return res
        return await self._attach_files(res, save_dir, f"canva_cutout_{media_id}")

    async def separate_image_layers(
        self, asset_id: str, title: str = "", wait: bool = True
    ) -> Dict[str, Any]:
        if not str(asset_id or "").strip():
            return {"error": "Give the image's asset id (upload the image first)."}
        res = await self.tool(
            "separate-image-layers",
            clean({"asset_id": str(asset_id).strip(), "title": title}),
            write=True,
            intent="Turn a flat image into an editable Canva design",
        )
        if "error" in res:
            return res
        data = res["result"]
        if job_status(data) == "failed":
            return {
                "error": "Canva could not start the conversion.",
                "details": data.get("failure") if isinstance(data, dict) else data,
            }
        job_id = self._remember_job("layers", data)
        if not job_id:
            return res
        return await self._follow("layers", job_id, data, DESIGN_WAIT if wait else 0)

    # ── export ───────────────────────────────────────────────────────────

    async def get_export_formats(self, design_id: str) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        return await self.tool(
            "get-export-formats",
            {"design_id": ref},
            intent="Check which file types a Canva design exports to",
        )

    async def export_design(
        self,
        design_id: str,
        file_type: str,
        pages: Optional[List[int]] = None,
        quality: Any = None,
        export_quality: str = "",
        size: str = "",
        width: Optional[int] = None,
        height: Optional[int] = None,
        lossless: Optional[bool] = None,
        transparent_background: Optional[bool] = None,
        as_single_image: Optional[bool] = None,
        save_dir: str = "",
    ) -> Dict[str, Any]:
        """Export a design and (with ``save_dir``) save the files at once:
        Canva's download links expire within minutes."""
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        fmt = export_format(
            file_type,
            pages,
            quality,
            export_quality,
            size,
            width,
            height,
            lossless,
            transparent_background,
            as_single_image,
        )
        if not fmt.get("type"):
            return {"error": "Give the file_type: pdf, png, jpg, gif, pptx or mp4."}
        await self.tools()
        props = self._props("export-design")
        args: Dict[str, Any] = {"design_id": ref}
        top = {
            k: v for k, v in fmt.items() if k != "type" and k in props and k != "format"
        }
        args["format"] = {k: v for k, v in fmt.items() if k not in top}
        args.update(top)
        res = await self.tool(
            "export-design",
            args,
            intent=f"Export a Canva design as {fmt['type'].upper()}",
        )
        if "error" in res:
            return res
        result = res["result"]
        urls = [
            u for u in (_first_value(result, ("urls",)) or []) if isinstance(u, str)
        ]
        urls = urls or file_urls(result)
        out: Dict[str, Any] = {
            "design_id": ref,
            "status": job_status(result) or "success",
            "edit_url": edit_link(ref),
        }
        if save_dir and urls:
            saved, failed = await self._save_files(urls, save_dir, f"canva_{ref}")
            out["saved_files"] = saved
            if failed:
                out["files_not_saved"] = failed
        else:
            out["download_urls"] = urls
            if urls:
                out["note"] = "These links expire within minutes: download them now."
        if not urls:
            out["export"] = result
        return {"ok": True, "result": out}

    async def download_file(
        self, url: str, save_dir: str, name: str = ""
    ) -> Dict[str, Any]:
        if not str(url or "").startswith("https://"):
            return {"error": "Give the https:// file link."}
        if not str(save_dir or "").strip():
            return {"error": "save_dir is required."}
        stem = Path(str(name or "")).stem or "canva_file"
        try:
            path, size = await asyncio.to_thread(
                download_to_sync, url, Path(save_dir).expanduser(), stem
            )
        except Exception as e:
            return {"error": f"Could not save the file: {e}"}
        if name:
            wanted = safe_filename(name, path.name)
            if not Path(wanted).suffix:
                wanted += path.suffix
            if wanted != path.name:
                target = unique_path(path.with_name(wanted))
                os.replace(path, target)
                path = target
        return {"ok": True, "result": {"path": str(path), "bytes": size}}

    # ── editing ──────────────────────────────────────────────────────────

    async def start_edit(self, design_id: str) -> Dict[str, Any]:
        """Open an editing transaction; returns its id and the design's
        editable elements (the only valid element ids for edits)."""
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        name, err_env = await self._choose("start-editing-transaction", "read-design")
        if err_env:
            return err_env
        args: Dict[str, Any] = {"design_id": ref}
        if name == "read-design":
            args["open_transaction"] = True
        res = await self.tool(
            name, args, write=True, intent="Open a Canva design for editing"
        )
        if "error" in res:
            return res
        result = res["result"]
        txn = _first_value(result, ("transaction_id",))
        if txn:
            self._transactions[str(txn)] = ref
            if isinstance(result, dict):
                result.setdefault("transaction_id", str(txn))
        if isinstance(result, dict) and not _has_edit_url(result):
            result["edit_url"] = edit_link(ref)
        return res

    async def edit_design(
        self,
        transaction_id: str,
        page_index: int,
        operations: List[Dict[str, Any]],
        is_responsive: Optional[bool] = None,
        is_editable: Optional[bool] = None,
        is_empty: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Apply edits inside an open transaction. They stay a draft until
        save_canva_edit."""
        if not str(transaction_id or "").strip():
            return {"error": "Give the transaction_id from start_canva_edit."}
        if not operations:
            return {"error": "Give at least one operation."}
        name, err_env = await self._choose("perform-editing-operations", "edit-design")
        if err_env:
            return err_env
        args = clean(
            {
                "transaction_id": str(transaction_id).strip(),
                "page_index": int(page_index) if page_index else None,
                "operations": operations,
                "is_responsive": is_responsive,
                "is_editable": is_editable,
                "is_empty": is_empty,
            }
        )
        if name == "edit-design":
            args["finalize"] = "keep_open"
        res = await self.tool(
            name, args, write=True, intent="Change the content of a Canva design"
        )
        if "error" in res:
            return res
        results = _first_value(res["result"], ("edit_operation_results",)) or []
        failed = [
            r
            for r in results
            if isinstance(r, dict) and str(r.get("status") or "").lower() != "success"
        ]
        if failed:
            res["failed_operations"] = failed
        res["note"] = (
            "Draft only: show the user the change, then save_canva_edit once they approve."
        )
        return res

    async def replace_text(
        self, transaction_id: str, page_index: int, element_id: str, text: str
    ) -> Dict[str, Any]:
        if not str(element_id or "").strip():
            return {"error": "Give the element_id from start_canva_edit."}
        return await self.edit_design(
            transaction_id,
            page_index,
            [
                {
                    "type": "replace_text",
                    "element_id": str(element_id).strip(),
                    "text": str(text),
                }
            ],
        )

    async def _finish(self, transaction_id: str, finalize: str) -> Dict[str, Any]:
        if not str(transaction_id or "").strip():
            return {"error": "Give the transaction_id."}
        legacy = (
            "commit-editing-transaction"
            if finalize == "commit"
            else "cancel-editing-transaction"
        )
        name, err_env = await self._choose(legacy, "edit-design")
        if err_env:
            return err_env
        args: Dict[str, Any] = {"transaction_id": str(transaction_id).strip()}
        if name == "edit-design":
            args["finalize"] = finalize
        res = await self.tool(
            name,
            args,
            write=True,
            intent="Save the approved edits"
            if finalize == "commit"
            else "Discard draft edits",
        )
        if "error" not in res:
            design = self._transactions.pop(str(transaction_id).strip(), "")
            if design and isinstance(res.get("result"), dict):
                res["result"].setdefault("edit_url", edit_link(design))
        return res

    async def save_edit(self, transaction_id: str) -> Dict[str, Any]:
        return await self._finish(transaction_id, "commit")

    async def discard_edit(self, transaction_id: str) -> Dict[str, Any]:
        return await self._finish(transaction_id, "cancel")

    async def preview_edit(
        self, transaction_id: str, design_id: str = "", page_index: Optional[int] = None
    ) -> Dict[str, Any]:
        """Thumbnail of the draft (unsaved) state."""
        txn = str(transaction_id or "").strip()
        if not txn:
            return {"error": "Give the transaction_id."}
        name, err_env = await self._choose("get-design-thumbnail", "read-design")
        if err_env:
            return err_env
        if name == "get-design-thumbnail":
            args = clean(
                {
                    "transaction_id": txn,
                    "page_index": int(page_index) if page_index else None,
                }
            )
        else:
            ref = design_id_from(design_id) or self._transactions.get(txn, "")
            if not ref:
                return {"error": "Give the design_id of the design being edited."}
            # Canva documents "thumbnails" in filter.fields for this.
            fields: Dict[str, Any] = {"fields": ["thumbnails"]}
            key = self._nested_key(name, "filter", _PAGE_KEYS)
            if page_index and key:
                fields[key] = [int(page_index)]
            args = {"design_id": ref, "transaction_id": txn, "filter": fields}
        return await self.tool(
            name, args, intent="Preview draft edits to a Canva design"
        )

    # ── folders ──────────────────────────────────────────────────────────

    async def search_folders(
        self,
        query: str = "",
        ownership: str = "",
        limit: Optional[int] = None,
        continuation: str = "",
    ) -> Dict[str, Any]:
        return await self.tool(
            "search-folders",
            clean(
                {
                    "query": query,
                    "ownership": ownership,
                    "limit": limit,
                    "continuation": continuation,
                }
            ),
            intent="Find the user's Canva folders",
        )

    async def list_folder_items(
        self,
        folder_id: str = "root",
        item_types: Optional[List[str]] = None,
        sort_by: str = "",
        continuation: str = "",
    ) -> Dict[str, Any]:
        res = await self.tool(
            "list-folder-items",
            clean(
                {
                    "folder_id": str(folder_id or "").strip() or "root",
                    "item_types": item_types,
                    "sort_by": sort_by,
                    "continuation": continuation,
                }
            ),
            intent="Browse a Canva folder",
        )
        return with_edit_links(res)

    async def create_folder(
        self, name: str, parent_folder_id: str = "root"
    ) -> Dict[str, Any]:
        if not str(name or "").strip():
            return {"error": "Give the folder name."}
        return await self.tool(
            "create-folder",
            {
                "name": name,
                "parent_folder_id": str(parent_folder_id or "").strip() or "root",
            },
            write=True,
            intent="Create a Canva folder",
        )

    async def move_item(self, item_id: str, to_folder_id: str) -> Dict[str, Any]:
        if not (str(item_id or "").strip() and str(to_folder_id or "").strip()):
            return {
                "error": "Give the item_id and the to_folder_id ('root' for the top level)."
            }
        return await self.tool(
            "move-item-to-folder",
            {
                "item_id": design_id_from(item_id),
                "to_folder_id": str(to_folder_id).strip(),
            },
            write=True,
            intent="Move a Canva design, folder or image into a folder",
        )

    # ── comments ─────────────────────────────────────────────────────────

    async def list_comments(
        self, design_id: str, limit: Optional[int] = None, continuation: str = ""
    ) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        return await self.tool(
            "list-comments",
            clean({"design_id": ref, "limit": limit, "continuation": continuation}),
            intent="Read the comments on a Canva design",
        )

    async def list_replies(
        self,
        design_id: str,
        comment_id: str,
        limit: Optional[int] = None,
        continuation: str = "",
    ) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        if not str(comment_id or "").strip():
            return {"error": "Give the comment_id."}
        return await self.tool(
            "list-replies",
            clean(
                {
                    "design_id": ref,
                    "comment_id": str(comment_id).strip(),
                    "limit": limit,
                    "continuation": continuation,
                }
            ),
            intent="Read the replies in a Canva comment thread",
        )

    async def comment_on_design(self, design_id: str, message: str) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        if not str(message or "").strip():
            return {"error": "Give the comment text."}
        return await self.tool(
            "comment-on-design",
            {"design_id": ref, "message_plaintext": message},
            write=True,
            intent="Leave a comment on a Canva design",
        )

    async def reply_to_comment(
        self, design_id: str, comment_id: str, message: str
    ) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        if not (str(comment_id or "").strip() and str(message or "").strip()):
            return {"error": "Give the comment_id and the reply text."}
        return await self.tool(
            "reply-to-comment",
            {
                "design_id": ref,
                "comment_id": str(comment_id).strip(),
                "message_plaintext": message,
            },
            write=True,
            intent="Reply to a comment on a Canva design",
        )

    # ── brand ────────────────────────────────────────────────────────────

    async def list_brand_kits(
        self, limit: Optional[int] = None, continuation: str = ""
    ) -> Dict[str, Any]:
        return await self.tool(
            "list-brand-kits",
            clean({"limit": limit, "continuation": continuation}),
            intent="Find the user's Canva Brand Kits",
        )

    async def search_brand_templates(
        self,
        query: str = "",
        dataset: str = "",
        design_types: Optional[List[str]] = None,
        brand_kit_id: str = "",
        limit: Optional[int] = None,
        continuation: str = "",
    ) -> Dict[str, Any]:
        return await self.tool(
            "search-brand-templates",
            clean(
                {
                    "query": query,
                    "dataset": dataset,
                    "design_types": design_types,
                    "brand_kit_id": brand_kit_id,
                    "limit": limit,
                    "continuation": continuation,
                }
            ),
            intent="Find the user's Canva Brand Templates",
        )

    async def get_template_fields(
        self, brand_template_id: str = "", design_id: str = ""
    ) -> Dict[str, Any]:
        if bool(str(brand_template_id or "").strip()) == bool(
            str(design_id or "").strip()
        ):
            return {"error": "Give either brand_template_id or design_id."}
        if brand_template_id:
            return await self.tool(
                "get-brand-template-dataset",
                {"template_id": str(brand_template_id).strip()},
                intent="List a Brand Template's fillable fields",
            )
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        return await self.tool(
            "get-design-dataset",
            {"design_id": ref},
            intent="List a design's fillable fields",
        )

    async def create_design_from_template(
        self, brand_template_id: str, page_numbers: Optional[List[int]] = None
    ) -> Dict[str, Any]:
        if not str(brand_template_id or "").strip():
            return {"error": "Give the brand_template_id."}
        res = await self.tool(
            "create-design-from-brand-template",
            clean(
                {
                    "brand_template_id": str(brand_template_id).strip(),
                    "page_numbers": [int(p) for p in page_numbers or []],
                }
            ),
            write=True,
            intent="Start a new design from a Brand Template",
        )
        return with_edit_links(res)

    async def autofill_design(
        self,
        data: Dict[str, Any],
        brand_template_id: str = "",
        design_id: str = "",
        title: str = "",
        update_in_place: bool = False,
    ) -> Dict[str, Any]:
        if bool(str(brand_template_id or "").strip()) == bool(
            str(design_id or "").strip()
        ):
            return {"error": "Give either brand_template_id or design_id."}
        if not isinstance(data, dict) or not data:
            return {
                "error": "Give data: field name -> value (get_canva_template_fields lists the fields)."
            }
        ref = ""
        if design_id:
            ref, err = await self._design_ref(design_id)
            if err:
                return {"error": err}
        res = await self.tool(
            "autofill-design",
            clean(
                {
                    "brand_template_id": str(brand_template_id or "").strip(),
                    "design_id": ref,
                    "data": data,
                    "title": title,
                    "update_in_place": True if update_in_place else None,
                }
            ),
            write=True,
            intent="Fill a design's data fields with the user's content",
        )
        return with_edit_links(res)

    async def create_template_draft(self, brand_template_id: str) -> Dict[str, Any]:
        if not str(brand_template_id or "").strip():
            return {"error": "Give the brand_template_id."}
        res = await self.tool(
            "create-brand-template-draft",
            {"brand_template_id": str(brand_template_id).strip()},
            write=True,
            intent="Open an editable draft of a Brand Template",
        )
        return with_edit_links(res)

    async def publish_brand_template(self, design_id: str) -> Dict[str, Any]:
        ref, err = await self._design_ref(design_id)
        if err:
            return {"error": err}
        return await self.tool(
            "publish-brand-template",
            {"design_id": ref},
            write=True,
            intent="Publish a design as a Brand Template for the team",
        )

    # ── account and help ─────────────────────────────────────────────────

    async def get_account(self) -> Dict[str, Any]:
        return await self.tool(
            "get-logged-in-account-details",
            {},
            intent="Confirm which Canva account is connected",
        )

    async def ask_help(self, question: str) -> Dict[str, Any]:
        if not str(question or "").strip():
            return {"error": "Give the question."}
        return await self.tool(
            "help", {"prompt": question}, intent="Answer a question about using Canva"
        )

    # ── every other Canva tool ───────────────────────────────────────────

    async def list_tools(self, query: str = "") -> Dict[str, Any]:
        tools = await self.tools()
        if tools is None:
            return self._list_error or {"error": "Could not read Canva's tool list."}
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
            return self._list_error or {"error": "Could not read Canva's tool list."}
        entry = tools.get(str(name or "").strip())
        if entry is None:
            return {"error": f"Canva has no tool named '{name}'."}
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
        res = await self.tool(str(name).strip(), arguments or {}, write=True)
        return with_edit_links(res)
