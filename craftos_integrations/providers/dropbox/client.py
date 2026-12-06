"""Dropbox API v2 client: files, sharing, file requests, account.

Three hosts (Dropbox API v2 docs):

- ``api.dropboxapi.com``: RPC endpoints, JSON in and JSON out.
- ``content.dropboxapi.com``: uploads and downloads. Arguments travel as
  JSON in the ``Dropbox-API-Arg`` header (HTTP-header safe: non-ASCII
  characters escaped as ``\\uXXXX``); a download's metadata comes back in
  the ``Dropbox-API-Result`` header.
- ``notify.dropboxapi.com``: ``files/list_folder/longpoll`` for change
  notifications, called without an Authorization header.

Access tokens are short-lived; the credential carries a refresh token and
the app key it was issued to (CraftBot's shared app, or the user's own), and
every call refreshes ahead of expiry. A rotated credential goes back through
``persist`` so the account store never holds a dead token.

Every method returns the standard envelope: ``{ok, result}`` or
``{error, details}``. Dropbox reports failures as ``{"error_summary":
"path/not_found/..", "error": {...}}``; the summary becomes the message.
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...config import ConfigStore
from ...logger import get_logger

logger = get_logger(__name__)

DROPBOX_API = "https://api.dropboxapi.com/2"
DROPBOX_CONTENT = "https://content.dropboxapi.com/2"
DROPBOX_NOTIFY = "https://notify.dropboxapi.com/2"
DROPBOX_AUTHORIZE = "https://www.dropbox.com/oauth2/authorize"
DROPBOX_TOKEN = "https://api.dropboxapi.com/oauth2/token"

# CraftBot's own Dropbox app (PKCE public client: the app key is all the
# OAuth flow needs). Empty until the app is registered; the user's own app
# key is the connect path until then.
DROPBOX_APP_KEY_KEY = "DROPBOX_SHARED_APP_KEY"

# Refresh this long before the access token expires.
_REFRESH_MARGIN = 300.0
API_TIMEOUT = 60.0
TRANSFER_TIMEOUT = 600.0
# files/upload takes up to 150 MB in one request; larger files go through
# an upload session in chunks (multiples of 4 MB are recommended).
SINGLE_UPLOAD_MAX = 148 * 1024 * 1024
UPLOAD_CHUNK = 32 * 1024 * 1024
# read_dropbox_text_file refuses files larger than this.
TEXT_READ_MAX_BYTES = 10 * 1024 * 1024
# How long a call waits on an async job (batch move, share folder, save URL)
# before handing back the job id.
JOB_WAIT_SECONDS = 30.0
_RETRY_STATUSES = (429, 500, 502, 503, 504)
_MAX_ATTEMPTS = 3


@dataclass
class DropboxCredential:
    access_token: str = ""
    refresh_token: str = ""
    # Epoch seconds the access token stops working; 0 = unknown.
    token_expiry: float = 0.0
    # The app key the grant belongs to: refreshing needs the same one.
    app_key: str = ""
    account_id: str = ""
    email: str = ""
    display_name: str = ""
    team_name: str = ""


@dataclass
class DropboxConfig:
    """Runtime knobs, read fresh from ``dropbox_config.json``."""

    # Folders whose changes are reported to the agent (empty = none).
    watch_folders: List[str] = field(default_factory=list)


DROPBOX = IntegrationSpec(
    name="dropbox",
    cred_class=DropboxCredential,
    cred_file="dropbox.json",
    platform_id="dropbox",
)


# ════════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════════


def normalize_path(path: Optional[str]) -> str:
    """Dropbox path form: "" for the root, otherwise a leading "/" and no
    trailing one. ``id:``, ``rev:`` and ``ns:`` references pass through."""
    p = (path or "").strip().replace("\\", "/")
    if p.startswith(("id:", "rev:", "ns:")):
        return p
    p = p.strip("/")
    return f"/{p}" if p else ""


def api_arg(arg: Dict[str, Any]) -> str:
    """JSON for the ``Dropbox-API-Arg`` header. Header values must be
    ASCII, so non-ASCII characters (and DEL) are escaped as ``\\uXXXX``."""
    return json.dumps(arg, ensure_ascii=True).replace("\x7f", "\\u007f")


def human_size(size: Any) -> str:
    try:
        n = float(size)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def lean_entry(m: Dict[str, Any]) -> Dict[str, Any]:
    """The fields an agent needs from a file/folder metadata record."""
    if not isinstance(m, dict):
        return {}
    out: Dict[str, Any] = {
        "type": m.get(".tag", ""),
        "name": m.get("name", ""),
        "path": m.get("path_display") or m.get("path_lower") or "",
    }
    if m.get("id"):
        out["id"] = m["id"]
    if m.get(".tag") == "file":
        out["size"] = m.get("size")
        out["size_human"] = human_size(m.get("size"))
        out["modified"] = m.get("server_modified", "")
        out["rev"] = m.get("rev", "")
        if m.get("content_hash"):
            out["content_hash"] = m["content_hash"]
        if m.get("is_downloadable") is False:
            out["downloadable"] = False
            out["export_as"] = (m.get("export_info") or {}).get("export_as", "")
    sharing = m.get("sharing_info") or {}
    shared_id = m.get("shared_folder_id") or sharing.get("shared_folder_id")
    if shared_id:
        out["shared_folder_id"] = shared_id
    if sharing.get("read_only"):
        out["read_only"] = True
    return out


def _parse_error(r: httpx.Response) -> Dict[str, Any]:
    """Dropbox error body → ``{error, details}``."""
    try:
        body = r.json()
    except ValueError:
        body = None
    if isinstance(body, dict):
        summary = str(body.get("error_summary") or "").rstrip("./")
        if summary:
            return {
                "error": f"Dropbox error: {summary}",
                "details": {"status": r.status_code, "error": body.get("error")},
            }
    text = (r.text or "").strip()[:300]
    return {
        "error": f"Dropbox API error {r.status_code}" + (f": {text}" if text else ""),
        "details": {"status": r.status_code},
    }


def _retry_after(r: httpx.Response) -> float:
    try:
        return min(60.0, max(1.0, float(r.headers.get("Retry-After", "1"))))
    except ValueError:
        return 1.0


# ════════════════════════════════════════════════════════════════════════
# Client
# ════════════════════════════════════════════════════════════════════════


@register_client
class DropboxClient(BasePlatformClient):
    """Dropbox API v2 bound to one account (see ``provider.py``)."""

    spec = DROPBOX
    PLATFORM_ID = DROPBOX.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[DropboxCredential] = None
        self._persist = None
        self._token_lock = asyncio.Lock()

    # ── credential plumbing ──────────────────────────────────────────────

    def bind_credential(self, credential: Dict[str, Any], persist) -> None:
        known = set(DropboxCredential.__dataclass_fields__)
        self._cred = DropboxCredential(
            **{k: v for k, v in (credential or {}).items() if k in known}
        )
        self._persist = persist

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> DropboxCredential:
        if self._cred is None:
            raise RuntimeError("Dropbox client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Dict[str, Any]:
        return {"error": "Dropbox has no messaging; use the file actions."}

    # ── token lifecycle ──────────────────────────────────────────────────

    def _refresh_sync(self) -> bool:
        cred = self._load()
        app_key = cred.app_key or ConfigStore.get_oauth(DROPBOX_APP_KEY_KEY) or ""
        if not (cred.refresh_token and app_key):
            logger.warning(
                "[DROPBOX] Cannot refresh the access token (no refresh token or "
                "app key). Reconnect the account."
            )
            return False
        try:
            r = httpx.post(
                DROPBOX_TOKEN,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": cred.refresh_token,
                    "client_id": app_key,
                },
                timeout=30.0,
            )
        except Exception as e:
            logger.warning(f"[DROPBOX] Token refresh failed: {e}")
            return False
        if r.status_code != 200:
            logger.warning(
                f"[DROPBOX] Token refresh failed ({r.status_code}): {r.text[:200]}"
            )
            return False
        data = r.json()
        token = data.get("access_token")
        if not token:
            return False
        cred.access_token = token
        expires_in = float(data.get("expires_in") or 14400)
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
            async with self._token_lock:
                if force or time.time() > cred.token_expiry - _REFRESH_MARGIN:
                    await asyncio.to_thread(self._refresh_sync)
        return cred.access_token

    # ── transport ────────────────────────────────────────────────────────

    def _send_sync(self, method: str, url: str, **kw) -> httpx.Response:
        """One request with retries on rate limits and server errors."""
        last: Optional[httpx.Response] = None
        for attempt in range(_MAX_ATTEMPTS):
            r = httpx.request(method, url, **kw)
            if r.status_code not in _RETRY_STATUSES:
                return r
            last = r
            if attempt < _MAX_ATTEMPTS - 1:
                time.sleep(_retry_after(r))
        return last  # type: ignore[return-value]

    async def _authorized(self, method: str, url: str, **kw) -> httpx.Response:
        """Send with the bearer token; on 401 refresh once and resend."""
        base = dict(kw.pop("headers", {}) or {})
        token = await self._ensure_token()
        r = await asyncio.to_thread(
            self._send_sync,
            method,
            url,
            headers={**base, "Authorization": f"Bearer {token}"},
            **kw,
        )
        if r.status_code == 401 and self._load().refresh_token:
            token = await self._ensure_token(force=True)
            r = await asyncio.to_thread(
                self._send_sync,
                method,
                url,
                headers={**base, "Authorization": f"Bearer {token}"},
                **kw,
            )
        return r

    async def rpc(
        self, endpoint: str, body: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """POST an RPC endpoint (``api.dropboxapi.com``)."""
        try:
            kw: Dict[str, Any] = {"timeout": API_TIMEOUT}
            if body is None:
                # Endpoints without arguments take a literal JSON null.
                kw["content"] = b"null"
                kw["headers"] = {"Content-Type": "application/json"}
            else:
                kw["json"] = body
            r = await self._authorized("POST", f"{DROPBOX_API}/{endpoint}", **kw)
        except Exception as e:
            return {"error": f"Dropbox request failed: {e}"}
        if r.status_code != 200:
            return _parse_error(r)
        try:
            return {"ok": True, "result": r.json()}
        except ValueError:
            return {"ok": True, "result": {}}

    async def _content_upload(
        self, endpoint: str, arg: Dict[str, Any], data: bytes
    ) -> Dict[str, Any]:
        try:
            r = await self._authorized(
                "POST",
                f"{DROPBOX_CONTENT}/{endpoint}",
                headers={
                    "Dropbox-API-Arg": api_arg(arg),
                    "Content-Type": "application/octet-stream",
                },
                content=data,
                timeout=TRANSFER_TIMEOUT,
            )
        except Exception as e:
            return {"error": f"Dropbox upload failed: {e}"}
        if r.status_code != 200:
            return _parse_error(r)
        try:
            return {"ok": True, "result": r.json()}
        except ValueError:
            return {"ok": True, "result": {}}

    async def _content_download(
        self, endpoint: str, arg: Dict[str, Any], max_bytes: Optional[int] = None
    ) -> Dict[str, Any]:
        """Download into memory. Returns ``{ok, result: {data, metadata}}``."""
        try:
            r = await self._authorized(
                "POST",
                f"{DROPBOX_CONTENT}/{endpoint}",
                headers={"Dropbox-API-Arg": api_arg(arg)},
                timeout=TRANSFER_TIMEOUT,
            )
        except Exception as e:
            return {"error": f"Dropbox download failed: {e}"}
        if r.status_code != 200:
            return _parse_error(r)
        try:
            meta = json.loads(r.headers.get("Dropbox-API-Result") or "{}")
        except ValueError:
            meta = {}
        data = r.content
        if max_bytes is not None and len(data) > max_bytes:
            return {"error": f"File is larger than {human_size(max_bytes)}."}
        return {"ok": True, "result": {"data": data, "metadata": meta}}

    async def _wait_job(self, check_endpoint: str, job_id: str) -> Dict[str, Any]:
        """Poll an async job until it settles or JOB_WAIT_SECONDS pass."""
        deadline = time.time() + JOB_WAIT_SECONDS
        delay = 0.5
        while True:
            res = await self.rpc(check_endpoint, {"async_job_id": job_id})
            if "error" in res:
                return res
            body = res["result"]
            if body.get(".tag") != "in_progress":
                return {"ok": True, "result": body}
            if time.time() > deadline:
                return {
                    "ok": True,
                    "result": {
                        "status": "in_progress",
                        "async_job_id": job_id,
                        "note": (
                            "Still running. Check it later with "
                            "check_dropbox_job_status."
                        ),
                    },
                }
            await asyncio.sleep(delay)
            delay = min(delay * 2, 4.0)

    async def _job_or_result(
        self, launch: Dict[str, Any], check_endpoint: str
    ) -> Dict[str, Any]:
        """Endpoints that return either a finished result or an async job."""
        if "error" in launch:
            return launch
        body = launch["result"]
        if isinstance(body, dict) and body.get(".tag") == "async_job_id":
            return await self._wait_job(check_endpoint, body["async_job_id"])
        return launch

    # ── account ──────────────────────────────────────────────────────────

    async def get_account(self) -> Dict[str, Any]:
        res = await self.rpc("users/get_current_account")
        if "error" in res:
            return res
        a = res["result"]
        name = a.get("name") or {}
        team = a.get("team") or {}
        return {
            "ok": True,
            "result": {
                "account_id": a.get("account_id", ""),
                "name": name.get("display_name", ""),
                "email": a.get("email", ""),
                "email_verified": a.get("email_verified"),
                "country": a.get("country", ""),
                "account_type": (a.get("account_type") or {}).get(".tag", ""),
                "team": team.get("name", ""),
                "root_namespace_id": (a.get("root_info") or {}).get(
                    "root_namespace_id", ""
                ),
            },
        }

    async def get_space_usage(self) -> Dict[str, Any]:
        res = await self.rpc("users/get_space_usage")
        if "error" in res:
            return res
        u = res["result"]
        alloc = u.get("allocation") or {}
        allocated = alloc.get("allocated")
        used = u.get("used", 0)
        out = {
            "used": used,
            "used_human": human_size(used),
            "allocation": alloc.get(".tag", ""),
        }
        if allocated:
            out["allocated"] = allocated
            out["allocated_human"] = human_size(allocated)
            out["free_human"] = human_size(max(0, allocated - used))
            out["percent_used"] = round(100 * used / allocated, 1)
        return {"ok": True, "result": out}

    # ── files: browse ────────────────────────────────────────────────────

    async def list_folder(
        self,
        path: str = "",
        recursive: bool = False,
        limit: int = 100,
        include_deleted: bool = False,
        cursor: str = "",
    ) -> Dict[str, Any]:
        limit = max(1, min(int(limit or 100), 2000))
        if cursor:
            res = await self.rpc("files/list_folder/continue", {"cursor": cursor})
        else:
            res = await self.rpc(
                "files/list_folder",
                {
                    "path": normalize_path(path),
                    "recursive": bool(recursive),
                    "include_deleted": bool(include_deleted),
                    "limit": limit,
                },
            )
        if "error" in res:
            return res
        body = res["result"]
        out: Dict[str, Any] = {
            "entries": [lean_entry(e) for e in body.get("entries", [])],
            "has_more": bool(body.get("has_more")),
        }
        if out["has_more"]:
            out["cursor"] = body.get("cursor", "")
        return {"ok": True, "result": out}

    async def get_metadata(self, path: str) -> Dict[str, Any]:
        res = await self.rpc(
            "files/get_metadata",
            {"path": normalize_path(path), "include_deleted": False},
        )
        if "error" in res:
            return res
        return {"ok": True, "result": lean_entry(res["result"])}

    async def search(
        self,
        query: str = "",
        path: str = "",
        max_results: int = 50,
        file_extensions: Optional[List[str]] = None,
        filename_only: bool = False,
        cursor: str = "",
    ) -> Dict[str, Any]:
        if cursor:
            res = await self.rpc("files/search/continue_v2", {"cursor": cursor})
        else:
            if not (query or "").strip():
                return {"error": "query is required"}
            options: Dict[str, Any] = {
                "max_results": max(1, min(int(max_results or 50), 1000)),
                "filename_only": bool(filename_only),
            }
            if path:
                options["path"] = normalize_path(path)
            if file_extensions:
                options["file_extensions"] = [e.lstrip(".") for e in file_extensions]
            res = await self.rpc(
                "files/search_v2", {"query": query, "options": options}
            )
        if "error" in res:
            return res
        body = res["result"]
        matches = []
        for m in body.get("matches", []):
            meta = ((m.get("metadata") or {}).get("metadata")) or {}
            matches.append(lean_entry(meta))
        out: Dict[str, Any] = {
            "matches": matches,
            "has_more": bool(body.get("has_more")),
        }
        if body.get("has_more") and body.get("cursor"):
            out["cursor"] = body["cursor"]
        return {"ok": True, "result": out}

    # ── files: content ───────────────────────────────────────────────────

    async def download_file(self, path: str, dest_path: str) -> Dict[str, Any]:
        """Download to a local path. A folder (or a path ending in a
        separator) receives the file under its Dropbox name."""
        res = await self._content_download(
            "files/download", {"path": normalize_path(path)}
        )
        if "error" in res:
            return res
        meta = res["result"]["metadata"]
        target = Path(dest_path).expanduser()
        if dest_path.endswith(("/", "\\")) or target.is_dir():
            target = target / (meta.get("name") or Path(normalize_path(path)).name)
        try:
            await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(target.write_bytes, res["result"]["data"])
        except OSError as e:
            return {"error": f"Could not save the file: {e}"}
        return {
            "ok": True,
            "result": {
                "saved_to": str(target),
                "size": len(res["result"]["data"]),
                "dropbox_path": meta.get("path_display", ""),
                "rev": meta.get("rev", ""),
            },
        }

    async def read_text_file(
        self, path: str, max_chars: int = 100000
    ) -> Dict[str, Any]:
        res = await self._content_download(
            "files/download",
            {"path": normalize_path(path)},
            max_bytes=TEXT_READ_MAX_BYTES,
        )
        if "error" in res:
            return res
        data: bytes = res["result"]["data"]
        if b"\x00" in data[:4096]:
            return {
                "error": (
                    "This file is binary, not text. Use download_dropbox_file "
                    "to save it locally instead."
                )
            }
        text = data.decode("utf-8", errors="replace")
        max_chars = max(1000, int(max_chars or 100000))
        meta = res["result"]["metadata"]
        return {
            "ok": True,
            "result": {
                "path": meta.get("path_display", ""),
                "rev": meta.get("rev", ""),
                "content": text[:max_chars],
                "truncated": len(text) > max_chars,
                "total_chars": len(text),
            },
        }

    async def _upload_bytes(
        self, data: bytes, path: str, mode: str, autorename: bool
    ) -> Dict[str, Any]:
        if mode not in ("add", "overwrite"):
            return {"error": "mode must be 'add' or 'overwrite'"}
        commit = {
            "path": normalize_path(path),
            "mode": mode,
            "autorename": bool(autorename),
            "mute": False,
        }
        if len(data) <= SINGLE_UPLOAD_MAX:
            res = await self._content_upload("files/upload", commit, data)
        else:
            start = await self._content_upload(
                "files/upload_session/start", {"close": False}, data[:UPLOAD_CHUNK]
            )
            if "error" in start:
                return start
            session_id = start["result"].get("session_id", "")
            offset = UPLOAD_CHUNK
            while len(data) - offset > UPLOAD_CHUNK:
                step = await self._content_upload(
                    "files/upload_session/append_v2",
                    {
                        "cursor": {"session_id": session_id, "offset": offset},
                        "close": False,
                    },
                    data[offset : offset + UPLOAD_CHUNK],
                )
                if "error" in step:
                    return step
                offset += UPLOAD_CHUNK
            res = await self._content_upload(
                "files/upload_session/finish",
                {
                    "cursor": {"session_id": session_id, "offset": offset},
                    "commit": commit,
                },
                data[offset:],
            )
        if "error" in res:
            return res
        return {"ok": True, "result": lean_entry({".tag": "file", **res["result"]})}

    async def upload_file(
        self,
        local_path: str,
        dropbox_path: str,
        mode: str = "add",
        autorename: bool = True,
    ) -> Dict[str, Any]:
        """Upload a local file. ``dropbox_path`` may name a folder (ending in
        "/"), in which case the local file name is kept."""
        src = Path(local_path).expanduser()
        if not src.is_file():
            return {"error": f"Local file not found: {local_path}"}
        target = dropbox_path or "/"
        if target.endswith("/"):
            target = f"{target}{src.name}"
        data = await asyncio.to_thread(src.read_bytes)
        return await self._upload_bytes(data, target, mode, autorename)

    async def write_text_file(
        self,
        path: str,
        content: str,
        mode: str = "add",
        autorename: bool = True,
    ) -> Dict[str, Any]:
        return await self._upload_bytes(
            (content or "").encode("utf-8"), path, mode, autorename
        )

    async def download_folder_zip(self, path: str, dest_path: str) -> Dict[str, Any]:
        res = await self._content_download(
            "files/download_zip", {"path": normalize_path(path)}
        )
        if "error" in res:
            return res
        name = ((res["result"]["metadata"] or {}).get("metadata") or {}).get(
            "name"
        ) or "folder"
        target = Path(dest_path).expanduser()
        if dest_path.endswith(("/", "\\")) or target.is_dir():
            target = target / f"{name}.zip"
        try:
            await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(target.write_bytes, res["result"]["data"])
        except OSError as e:
            return {"error": f"Could not save the zip: {e}"}
        return {
            "ok": True,
            "result": {"saved_to": str(target), "size": len(res["result"]["data"])},
        }

    async def export_file(
        self, path: str, dest_path: str, export_format: str = ""
    ) -> Dict[str, Any]:
        """Export a file Dropbox cannot download directly (Paper docs,
        Google Docs/Sheets/Slides stored in Dropbox)."""
        arg: Dict[str, Any] = {"path": normalize_path(path)}
        if export_format:
            arg["export_format"] = export_format
        res = await self._content_download("files/export", arg)
        if "error" in res:
            return res
        meta = res["result"]["metadata"] or {}
        info = meta.get("export_metadata") or {}
        name = info.get("name") or Path(normalize_path(path)).name
        target = Path(dest_path).expanduser()
        if dest_path.endswith(("/", "\\")) or target.is_dir():
            target = target / name
        try:
            await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(target.write_bytes, res["result"]["data"])
        except OSError as e:
            return {"error": f"Could not save the export: {e}"}
        return {
            "ok": True,
            "result": {"saved_to": str(target), "size": len(res["result"]["data"])},
        }

    async def get_temporary_link(self, path: str) -> Dict[str, Any]:
        res = await self.rpc("files/get_temporary_link", {"path": normalize_path(path)})
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "link": res["result"].get("link", ""),
                "expires_in": "4 hours",
                "file": lean_entry(res["result"].get("metadata") or {}),
            },
        }

    async def get_thumbnail(
        self,
        path: str,
        dest_path: str,
        size: str = "w256h256",
        image_format: str = "jpeg",
    ) -> Dict[str, Any]:
        res = await self._content_download(
            "files/get_thumbnail_v2",
            {
                "resource": {".tag": "path", "path": normalize_path(path)},
                "format": image_format,
                "size": size,
                "mode": "strict",
            },
        )
        if "error" in res:
            return res
        target = Path(dest_path).expanduser()
        if dest_path.endswith(("/", "\\")) or target.is_dir():
            target = (
                target
                / f"{Path(normalize_path(path)).stem}-thumb.{'png' if image_format == 'png' else 'jpg'}"
            )
        try:
            await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(target.write_bytes, res["result"]["data"])
        except OSError as e:
            return {"error": f"Could not save the thumbnail: {e}"}
        return {"ok": True, "result": {"saved_to": str(target)}}

    async def save_url(self, path: str, url: str) -> Dict[str, Any]:
        launch = await self.rpc(
            "files/save_url", {"path": normalize_path(path), "url": url}
        )
        if "error" in launch:
            return launch
        job = launch["result"]
        if job.get(".tag") == "complete":
            return {"ok": True, "result": lean_entry({".tag": "file", **job})}
        res = await self._wait_job(
            "files/save_url/check_job_status", job.get("async_job_id", "")
        )
        if "error" in res:
            return res
        body = res["result"]
        if body.get(".tag") == "complete":
            return {"ok": True, "result": lean_entry({".tag": "file", **body})}
        if body.get(".tag") == "failed":
            return {"error": f"Dropbox could not save the URL: {body.get('failed')}"}
        return res

    # ── files: organize ──────────────────────────────────────────────────

    async def create_folder(
        self, path: str, autorename: bool = False
    ) -> Dict[str, Any]:
        res = await self.rpc(
            "files/create_folder_v2",
            {"path": normalize_path(path), "autorename": bool(autorename)},
        )
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": lean_entry(
                {".tag": "folder", **(res["result"].get("metadata") or {})}
            ),
        }

    async def move(
        self, from_path: str, to_path: str, autorename: bool = False
    ) -> Dict[str, Any]:
        res = await self.rpc(
            "files/move_v2",
            {
                "from_path": normalize_path(from_path),
                "to_path": normalize_path(to_path),
                "autorename": bool(autorename),
                "allow_ownership_transfer": False,
            },
        )
        if "error" in res:
            return res
        return {"ok": True, "result": lean_entry(res["result"].get("metadata") or {})}

    async def copy(
        self, from_path: str, to_path: str, autorename: bool = False
    ) -> Dict[str, Any]:
        res = await self.rpc(
            "files/copy_v2",
            {
                "from_path": normalize_path(from_path),
                "to_path": normalize_path(to_path),
                "autorename": bool(autorename),
            },
        )
        if "error" in res:
            return res
        return {"ok": True, "result": lean_entry(res["result"].get("metadata") or {})}

    async def delete(self, path: str) -> Dict[str, Any]:
        res = await self.rpc("files/delete_v2", {"path": normalize_path(path)})
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "deleted": lean_entry(res["result"].get("metadata") or {}),
                "note": "Recoverable from Dropbox's deleted files for the plan's retention period.",
            },
        }

    async def _batch(
        self, endpoint: str, check: str, body: Dict[str, Any]
    ) -> Dict[str, Any]:
        res = await self._job_or_result(await self.rpc(endpoint, body), check)
        if "error" in res:
            return res
        body = res["result"]
        if body.get("status") == "in_progress":
            return res
        if body.get(".tag") == "failed":
            return {"error": f"Dropbox batch failed: {body.get('failed')}"}
        entries = body.get("entries") or []
        results = []
        for e in entries:
            tag = e.get(".tag")
            if tag == "success":
                results.append(
                    {
                        "ok": True,
                        **lean_entry(e.get("metadata") or e.get("success") or {}),
                    }
                )
            else:
                results.append({"ok": False, "error": e.get("failure") or e})
        return {
            "ok": True,
            "result": {
                "done": sum(1 for r in results if r.get("ok")),
                "failed": sum(1 for r in results if not r.get("ok")),
                "entries": results,
            },
        }

    async def delete_many(self, paths: List[str]) -> Dict[str, Any]:
        if not paths:
            return {"error": "paths is empty"}
        return await self._batch(
            "files/delete_batch",
            "files/delete_batch/check",
            {"entries": [{"path": normalize_path(p)} for p in paths]},
        )

    def _relocations(self, entries: Iterable[Dict[str, Any]]) -> List[Dict[str, str]]:
        out = []
        for e in entries or []:
            if (
                not isinstance(e, dict)
                or not e.get("from_path")
                or not e.get("to_path")
            ):
                raise ValueError("each entry needs from_path and to_path")
            out.append(
                {
                    "from_path": normalize_path(e["from_path"]),
                    "to_path": normalize_path(e["to_path"]),
                }
            )
        if not out:
            raise ValueError("entries is empty")
        return out

    async def move_many(
        self, entries: List[Dict[str, Any]], autorename: bool = False
    ) -> Dict[str, Any]:
        return await self._batch(
            "files/move_batch_v2",
            "files/move_batch/check_v2",
            {"entries": self._relocations(entries), "autorename": bool(autorename)},
        )

    async def copy_many(
        self, entries: List[Dict[str, Any]], autorename: bool = False
    ) -> Dict[str, Any]:
        return await self._batch(
            "files/copy_batch_v2",
            "files/copy_batch/check_v2",
            {"entries": self._relocations(entries), "autorename": bool(autorename)},
        )

    _JOB_CHECKS = {
        "delete_batch": "files/delete_batch/check",
        "move_batch": "files/move_batch/check_v2",
        "copy_batch": "files/copy_batch/check_v2",
        "save_url": "files/save_url/check_job_status",
        "share_folder": "sharing/check_share_job_status",
        "sharing": "sharing/check_job_status",
    }

    async def check_job_status(
        self, async_job_id: str, job_type: str
    ) -> Dict[str, Any]:
        endpoint = self._JOB_CHECKS.get(job_type)
        if endpoint is None:
            return {"error": f"job_type must be one of: {', '.join(self._JOB_CHECKS)}"}
        return await self.rpc(endpoint, {"async_job_id": async_job_id})

    # ── files: history and tags ──────────────────────────────────────────

    async def list_revisions(self, path: str, limit: int = 10) -> Dict[str, Any]:
        res = await self.rpc(
            "files/list_revisions",
            {
                "path": normalize_path(path),
                "mode": "path",
                "limit": max(1, min(int(limit or 10), 100)),
            },
        )
        if "error" in res:
            return res
        body = res["result"]
        return {
            "ok": True,
            "result": {
                "is_deleted": bool(body.get("is_deleted")),
                "revisions": [
                    {
                        "rev": e.get("rev", ""),
                        "modified": e.get("server_modified", ""),
                        "size_human": human_size(e.get("size")),
                    }
                    for e in body.get("entries", [])
                ],
            },
        }

    async def restore(self, path: str, rev: str) -> Dict[str, Any]:
        res = await self.rpc(
            "files/restore", {"path": normalize_path(path), "rev": rev}
        )
        if "error" in res:
            return res
        return {"ok": True, "result": lean_entry({".tag": "file", **res["result"]})}

    async def add_tag(self, path: str, tag: str) -> Dict[str, Any]:
        res = await self.rpc(
            "files/tags/add", {"path": normalize_path(path), "tag_text": tag}
        )
        if "error" in res:
            return res
        return {"ok": True, "result": {"path": normalize_path(path), "added": tag}}

    async def get_tags(self, paths: List[str]) -> Dict[str, Any]:
        res = await self.rpc(
            "files/tags/get", {"paths": [normalize_path(p) for p in paths or []]}
        )
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "paths": [
                    {
                        "path": p.get("path", ""),
                        "tags": [t.get("tag_text") for t in p.get("tags", [])],
                    }
                    for p in res["result"].get("paths_to_tags", [])
                ]
            },
        }

    async def remove_tag(self, path: str, tag: str) -> Dict[str, Any]:
        res = await self.rpc(
            "files/tags/remove", {"path": normalize_path(path), "tag_text": tag}
        )
        if "error" in res:
            return res
        return {"ok": True, "result": {"path": normalize_path(path), "removed": tag}}

    # ── sharing: links ───────────────────────────────────────────────────

    @staticmethod
    def _lean_link(link: Dict[str, Any]) -> Dict[str, Any]:
        settings = link.get("link_permissions") or {}
        out = {
            "url": link.get("url", ""),
            "name": link.get("name", ""),
            "path": link.get("path_lower", ""),
            "type": link.get(".tag", ""),
            "audience": ((settings.get("resolved_visibility") or {}).get(".tag")) or "",
        }
        if link.get("expires"):
            out["expires"] = link["expires"]
        return out

    async def create_shared_link(
        self,
        path: str,
        audience: str = "",
        access: str = "",
        expires: str = "",
        password: str = "",
        allow_download: Optional[bool] = None,
    ) -> Dict[str, Any]:
        settings: Dict[str, Any] = {}
        if audience:
            settings["audience"] = audience
        if access:
            settings["access"] = access
        if expires:
            settings["expires"] = expires
        if password:
            settings["requested_visibility"] = "password"
            settings["link_password"] = password
        if allow_download is not None:
            settings["allow_download"] = bool(allow_download)
        body: Dict[str, Any] = {"path": normalize_path(path)}
        if settings:
            body["settings"] = settings
        res = await self.rpc("sharing/create_shared_link_with_settings", body)
        if "error" in res:
            # A link already exists: hand back that one.
            err = (
                (res.get("details") or {}).get("error")
                if isinstance(res.get("details"), dict)
                else None
            )
            if (
                isinstance(err, dict)
                and err.get(".tag") == "shared_link_already_exists"
            ):
                existing = (
                    (err.get("shared_link_already_exists") or {}).get("metadata")
                ) or {}
                if existing:
                    return {
                        "ok": True,
                        "result": {
                            **self._lean_link(existing),
                            "note": "A shared link already existed; returned it.",
                        },
                    }
                listed = await self.list_shared_links(path=path, direct_only=True)
                if "error" not in listed and listed["result"]["links"]:
                    return {
                        "ok": True,
                        "result": {
                            **listed["result"]["links"][0],
                            "note": "A shared link already existed; returned it.",
                        },
                    }
            return res
        return {"ok": True, "result": self._lean_link(res["result"])}

    async def list_shared_links(
        self, path: str = "", direct_only: bool = False, cursor: str = ""
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if path:
            body["path"] = normalize_path(path)
            body["direct_only"] = bool(direct_only)
        if cursor:
            body["cursor"] = cursor
        res = await self.rpc("sharing/list_shared_links", body)
        if "error" in res:
            return res
        out: Dict[str, Any] = {
            "links": [self._lean_link(x) for x in res["result"].get("links", [])]
        }
        if res["result"].get("has_more"):
            out["cursor"] = res["result"].get("cursor", "")
        return {"ok": True, "result": out}

    async def update_shared_link(
        self,
        url: str,
        audience: str = "",
        access: str = "",
        expires: str = "",
        password: str = "",
        allow_download: Optional[bool] = None,
        remove_expiration: bool = False,
    ) -> Dict[str, Any]:
        settings: Dict[str, Any] = {}
        if audience:
            settings["audience"] = audience
        if access:
            settings["access"] = access
        if expires:
            settings["expires"] = expires
        if password:
            settings["requested_visibility"] = "password"
            settings["link_password"] = password
        if allow_download is not None:
            settings["allow_download"] = bool(allow_download)
        res = await self.rpc(
            "sharing/modify_shared_link_settings",
            {
                "url": url,
                "settings": settings,
                "remove_expiration": bool(remove_expiration),
            },
        )
        if "error" in res:
            return res
        return {"ok": True, "result": self._lean_link(res["result"])}

    async def revoke_shared_link(self, url: str) -> Dict[str, Any]:
        res = await self.rpc("sharing/revoke_shared_link", {"url": url})
        if "error" in res:
            return res
        return {"ok": True, "result": {"revoked": url}}

    # ── sharing: folders and members ─────────────────────────────────────

    async def _shared_folder_id(self, path_or_id: str) -> str:
        """A shared folder id from an id or a path inside/at the folder."""
        value = (path_or_id or "").strip()
        if value.isdigit():
            return value
        meta = await self.rpc("files/get_metadata", {"path": normalize_path(value)})
        if "error" in meta:
            raise ValueError(meta["error"])
        m = meta["result"]
        sid = m.get("shared_folder_id") or (m.get("sharing_info") or {}).get(
            "shared_folder_id"
        )
        if not sid:
            raise ValueError(
                f"{value} is not a shared folder. Share it first with share_dropbox_folder."
            )
        return sid

    @staticmethod
    def _members(emails: Iterable[str], access_level: str) -> List[Dict[str, Any]]:
        out = []
        for email in emails or []:
            email = str(email).strip()
            if email:
                out.append(
                    {
                        "member": {".tag": "email", "email": email},
                        "access_level": access_level,
                    }
                )
        if not out:
            raise ValueError("emails is empty")
        return out

    async def share_folder(
        self,
        path: str,
        member_policy: str = "anyone",
        acl_update_policy: str = "editors",
        shared_link_policy: str = "anyone",
    ) -> Dict[str, Any]:
        launch = await self.rpc(
            "sharing/share_folder",
            {
                "path": normalize_path(path),
                "member_policy": member_policy,
                "acl_update_policy": acl_update_policy,
                "shared_link_policy": shared_link_policy,
                "force_async": False,
            },
        )
        res = await self._job_or_result(launch, "sharing/check_share_job_status")
        if "error" in res:
            return res
        body = res["result"]
        if body.get("status") == "in_progress":
            return res
        if body.get(".tag") == "failed":
            return {
                "error": f"Dropbox could not share the folder: {body.get('failed')}"
            }
        return {
            "ok": True,
            "result": {
                "shared_folder_id": body.get("shared_folder_id", ""),
                "name": body.get("name", ""),
                "path": body.get("path_lower", ""),
                "preview_url": body.get("preview_url", ""),
            },
        }

    async def list_shared_folders(
        self, limit: int = 100, cursor: str = ""
    ) -> Dict[str, Any]:
        if cursor:
            res = await self.rpc("sharing/list_folders/continue", {"cursor": cursor})
        else:
            res = await self.rpc(
                "sharing/list_folders", {"limit": max(1, min(int(limit or 100), 1000))}
            )
        if "error" in res:
            return res
        body = res["result"]
        out: Dict[str, Any] = {
            "folders": [
                {
                    "shared_folder_id": f.get("shared_folder_id", ""),
                    "name": f.get("name", ""),
                    "path": f.get("path_lower", ""),
                    "access": (f.get("access_type") or {}).get(".tag", ""),
                    "is_inside_team_folder": f.get("is_inside_team_folder", False),
                }
                for f in body.get("entries", [])
            ]
        }
        if body.get("cursor"):
            out["cursor"] = body["cursor"]
        return {"ok": True, "result": out}

    async def list_folder_members(self, folder: str) -> Dict[str, Any]:
        try:
            sid = await self._shared_folder_id(folder)
        except ValueError as e:
            return {"error": str(e)}
        res = await self.rpc(
            "sharing/list_folder_members", {"shared_folder_id": sid, "limit": 1000}
        )
        if "error" in res:
            return res
        body = res["result"]
        users = [
            {
                "email": (u.get("user") or {}).get("email", ""),
                "name": (u.get("user") or {}).get("display_name", ""),
                "access": (u.get("access_type") or {}).get(".tag", ""),
            }
            for u in body.get("users", [])
        ]
        invitees = [
            {
                "email": (i.get("invitee") or {}).get("email", ""),
                "access": (i.get("access_type") or {}).get(".tag", ""),
                "pending": True,
            }
            for i in body.get("invitees", [])
        ]
        return {
            "ok": True,
            "result": {"shared_folder_id": sid, "members": users + invitees},
        }

    async def add_folder_member(
        self,
        folder: str,
        emails: List[str],
        access_level: str = "editor",
        message: str = "",
        quiet: bool = False,
    ) -> Dict[str, Any]:
        try:
            sid = await self._shared_folder_id(folder)
            members = self._members(emails, access_level)
        except ValueError as e:
            return {"error": str(e)}
        body: Dict[str, Any] = {
            "shared_folder_id": sid,
            "members": members,
            "quiet": bool(quiet),
        }
        if message:
            body["custom_message"] = message
        res = await self.rpc("sharing/add_folder_member", body)
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "shared_folder_id": sid,
                "added": [m["member"]["email"] for m in members],
                "access_level": access_level,
            },
        }

    async def update_folder_member(
        self, folder: str, email: str, access_level: str
    ) -> Dict[str, Any]:
        try:
            sid = await self._shared_folder_id(folder)
        except ValueError as e:
            return {"error": str(e)}
        res = await self.rpc(
            "sharing/update_folder_member",
            {
                "shared_folder_id": sid,
                "member": {".tag": "email", "email": email},
                "access_level": access_level,
            },
        )
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "shared_folder_id": sid,
                "email": email,
                "access_level": access_level,
            },
        }

    async def remove_folder_member(
        self, folder: str, email: str, leave_a_copy: bool = False
    ) -> Dict[str, Any]:
        try:
            sid = await self._shared_folder_id(folder)
        except ValueError as e:
            return {"error": str(e)}
        launch = await self.rpc(
            "sharing/remove_folder_member",
            {
                "shared_folder_id": sid,
                "member": {".tag": "email", "email": email},
                "leave_a_copy": bool(leave_a_copy),
            },
        )
        res = await self._job_or_result(
            launch, "sharing/check_remove_member_job_status"
        )
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "shared_folder_id": sid,
                "removed": email,
                "status": res["result"].get(".tag") or res["result"].get("status"),
            },
        }

    async def unshare_folder(
        self, folder: str, leave_a_copy: bool = False
    ) -> Dict[str, Any]:
        try:
            sid = await self._shared_folder_id(folder)
        except ValueError as e:
            return {"error": str(e)}
        launch = await self.rpc(
            "sharing/unshare_folder",
            {"shared_folder_id": sid, "leave_a_copy": bool(leave_a_copy)},
        )
        res = await self._job_or_result(launch, "sharing/check_job_status")
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "unshared": sid,
                "status": res["result"].get(".tag")
                or res["result"].get("status")
                or "complete",
            },
        }

    async def add_file_member(
        self,
        path: str,
        emails: List[str],
        access_level: str = "viewer",
        message: str = "",
        quiet: bool = False,
    ) -> Dict[str, Any]:
        recipients = [
            {".tag": "email", "email": e.strip()}
            for e in emails or []
            if str(e).strip()
        ]
        if not recipients:
            return {"error": "emails is empty"}
        body: Dict[str, Any] = {
            "file": normalize_path(path),
            "members": recipients,
            "access_level": access_level,
            "quiet": bool(quiet),
        }
        if message:
            body["custom_message"] = message
        res = await self.rpc("sharing/add_file_member", body)
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "file": normalize_path(path),
                "added": [r["email"] for r in recipients],
                "access_level": access_level,
            },
        }

    async def list_file_members(self, path: str) -> Dict[str, Any]:
        res = await self.rpc(
            "sharing/list_file_members", {"file": normalize_path(path), "limit": 300}
        )
        if "error" in res:
            return res
        body = res["result"]
        members = [
            {
                "email": (u.get("user") or {}).get("email", ""),
                "name": (u.get("user") or {}).get("display_name", ""),
                "access": (u.get("access_type") or {}).get(".tag", ""),
            }
            for u in body.get("users", [])
        ] + [
            {
                "email": (i.get("invitee") or {}).get("email", ""),
                "access": (i.get("access_type") or {}).get(".tag", ""),
                "pending": True,
            }
            for i in body.get("invitees", [])
        ]
        return {
            "ok": True,
            "result": {"file": normalize_path(path), "members": members},
        }

    async def remove_file_member(self, path: str, email: str) -> Dict[str, Any]:
        res = await self.rpc(
            "sharing/remove_file_member_2",
            {"file": normalize_path(path), "member": {".tag": "email", "email": email}},
        )
        if "error" in res:
            return res
        return {"ok": True, "result": {"file": normalize_path(path), "removed": email}}

    # ── file requests ────────────────────────────────────────────────────

    @staticmethod
    def _lean_request(r: Dict[str, Any]) -> Dict[str, Any]:
        out = {
            "id": r.get("id", ""),
            "title": r.get("title", ""),
            "url": r.get("url", ""),
            "destination": r.get("destination", ""),
            "is_open": r.get("is_open", False),
            "file_count": r.get("file_count", 0),
            "created": r.get("created", ""),
        }
        if r.get("deadline"):
            out["deadline"] = (r["deadline"] or {}).get("deadline", "")
        if r.get("description"):
            out["description"] = r["description"]
        return out

    async def create_file_request(
        self,
        title: str,
        destination: str,
        deadline: str = "",
        description: str = "",
        open: bool = True,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "title": title,
            "destination": normalize_path(destination),
            "open": bool(open),
        }
        if deadline:
            body["deadline"] = {"deadline": deadline}
        if description:
            body["description"] = description
        res = await self.rpc("file_requests/create", body)
        if "error" in res:
            return res
        return {"ok": True, "result": self._lean_request(res["result"])}

    async def list_file_requests(
        self, limit: int = 100, cursor: str = ""
    ) -> Dict[str, Any]:
        if cursor:
            res = await self.rpc("file_requests/list/continue", {"cursor": cursor})
        else:
            res = await self.rpc(
                "file_requests/list_v2", {"limit": max(1, min(int(limit or 100), 1000))}
            )
        if "error" in res:
            return res
        body = res["result"]
        out: Dict[str, Any] = {
            "file_requests": [
                self._lean_request(r) for r in body.get("file_requests", [])
            ]
        }
        if body.get("has_more"):
            out["cursor"] = body.get("cursor", "")
        return {"ok": True, "result": out}

    async def get_file_request(self, id: str) -> Dict[str, Any]:
        res = await self.rpc("file_requests/get", {"id": id})
        if "error" in res:
            return res
        return {"ok": True, "result": self._lean_request(res["result"])}

    async def update_file_request(
        self,
        id: str,
        title: str = "",
        destination: str = "",
        deadline: str = "",
        remove_deadline: bool = False,
        description: str = "",
        open: Optional[bool] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"id": id}
        if title:
            body["title"] = title
        if destination:
            body["destination"] = normalize_path(destination)
        if remove_deadline:
            body["deadline"] = {".tag": "update"}
        elif deadline:
            body["deadline"] = {".tag": "update", "deadline": deadline}
        if description:
            body["description"] = description
        if open is not None:
            body["open"] = bool(open)
        res = await self.rpc("file_requests/update", body)
        if "error" in res:
            return res
        return {"ok": True, "result": self._lean_request(res["result"])}

    async def delete_file_requests(self, ids: List[str]) -> Dict[str, Any]:
        if not ids:
            return {"error": "ids is empty"}
        res = await self.rpc("file_requests/delete", {"ids": list(ids)})
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "deleted": [r.get("id") for r in res["result"].get("file_requests", [])]
            },
        }

    async def delete_closed_file_requests(self) -> Dict[str, Any]:
        res = await self.rpc("file_requests/delete_all_closed", None)
        if "error" in res:
            return res
        return {
            "ok": True,
            "result": {
                "deleted": [r.get("id") for r in res["result"].get("file_requests", [])]
            },
        }

    # ── change notifications (listener) ──────────────────────────────────

    async def get_latest_cursor(
        self, path: str = "", recursive: bool = True
    ) -> Dict[str, Any]:
        return await self.rpc(
            "files/list_folder/get_latest_cursor",
            {
                "path": normalize_path(path),
                "recursive": bool(recursive),
                "include_deleted": True,
            },
        )

    @staticmethod
    def _longpoll_sync(cursor: str, timeout: int) -> Dict[str, Any]:
        """``list_folder/longpoll``: no Authorization header by design."""
        try:
            r = httpx.post(
                f"{DROPBOX_NOTIFY}/files/list_folder/longpoll",
                json={"cursor": cursor, "timeout": timeout},
                timeout=timeout + 90,
            )
        except httpx.TimeoutException:
            return {"ok": True, "result": {"changes": False}}
        except Exception as e:
            return {"error": f"Dropbox longpoll failed: {e}"}
        if r.status_code != 200:
            return _parse_error(r)
        return {"ok": True, "result": r.json()}

    async def longpoll(self, cursor: str, timeout: int = 120) -> Dict[str, Any]:
        return await asyncio.to_thread(
            self._longpoll_sync, cursor, max(30, min(int(timeout), 480))
        )

    async def changes_since(self, cursor: str) -> Dict[str, Any]:
        """Every entry changed since ``cursor``, and the cursor after them."""
        entries: List[Dict[str, Any]] = []
        while True:
            res = await self.rpc("files/list_folder/continue", {"cursor": cursor})
            if "error" in res:
                return res
            body = res["result"]
            entries.extend(body.get("entries", []))
            cursor = body.get("cursor", cursor)
            if not body.get("has_more"):
                break
        return {"ok": True, "result": {"entries": entries, "cursor": cursor}}


def guess_mime(name: str) -> str:
    return mimetypes.guess_type(name)[0] or ""


def fetch_account_sync(token: str) -> Dict[str, Any]:
    """``users/get_current_account`` for a fresh token (connect time)."""
    try:
        r = httpx.post(
            f"{DROPBOX_API}/users/get_current_account",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            content=b"null",
            timeout=30.0,
        )
    except Exception:
        return {}
    if r.status_code != 200:
        return {}
    try:
        data = r.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
