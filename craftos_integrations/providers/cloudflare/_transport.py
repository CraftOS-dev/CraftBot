"""How a Cloudflare API request travels, by the way the account connected.

- **API token**: straight to ``api.cloudflare.com``.
- **Cloudflare sign-in**: Cloudflare has no open OAuth for its REST API, but
  its hosted server (``mcp.cloudflare.com``) does: any client may register,
  and the server sends one API request for us with the permissions the user
  granted. Its ``execute`` tool takes a small program; ours is always the
  same single ``cloudflare.request()`` with the method, path and body as
  literals, and it hands back the API's own response.

Both ways return the same ``Reply``, and a refused request raises
``CloudflareError`` with the API's status and body.
"""

from __future__ import annotations

import base64
import json as jsonlib
import re
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlencode

import httpx

from ...logger import get_logger

logger = get_logger(__name__)

API = "https://api.cloudflare.com/client/v4"
HOSTED = "https://mcp.cloudflare.com/mcp"
AUTH_BASE = "https://mcp.cloudflare.com"
AUTHORIZE_URL = f"{AUTH_BASE}/authorize"
TOKEN_URL = f"{AUTH_BASE}/token"
REGISTER_URL = f"{AUTH_BASE}/register"
METADATA_URL = f"{AUTH_BASE}/.well-known/oauth-authorization-server"
PROTOCOL_VERSION = "2025-06-18"

TIMEOUT = 60.0
UPLOAD_TIMEOUT = 300.0
_ATTEMPTS = 4
_REFRESH_MARGIN = 120.0
# A hosted request carries its body inside a program, base64 encoded.
MAX_HOSTED_BODY = 15 * 1024 * 1024


@dataclass
class CloudflareCredential:
    # "token" or "oauth"
    kind: str = "token"
    access_token: str = ""
    refresh_token: str = ""
    token_expiry: float = 0.0
    client_id: str = ""
    user_id: str = ""
    email: str = ""
    # The account every request works in unless an action names another.
    account_id: str = ""
    account_name: str = ""


@dataclass
class Part:
    """One field of a multipart form; a ``filename`` makes it a file."""

    name: str
    content: bytes
    filename: str = ""
    content_type: str = ""


@dataclass
class Reply:
    status: int
    body: Any  # parsed JSON, or text, or bytes


class CloudflareError(Exception):
    def __init__(self, message: str, status: int = 0, body: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def _decode(content: bytes, content_type: str) -> Any:
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind.endswith("json"):
        try:
            return jsonlib.loads(content or b"null")
        except ValueError:
            pass
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return content


def parse_rpc(content_type: str, text: str, request_id: int) -> Optional[Dict]:
    """The JSON-RPC message answering ``request_id``, from a JSON body or an
    event stream."""
    messages: List[Any] = []
    if "text/event-stream" in (content_type or ""):
        for event in re.split(r"\r?\n\r?\n", text or ""):
            data = [
                line[5:].lstrip()
                for line in event.splitlines()
                if line.startswith("data:")
            ]
            if data:
                try:
                    messages.append(jsonlib.loads("\n".join(data)))
                except ValueError:
                    continue
    else:
        try:
            body = jsonlib.loads(text) if text else None
        except ValueError:
            return None
        messages = body if isinstance(body, list) else [body]
    for message in messages:
        if isinstance(message, dict) and message.get("id") == request_id:
            if "result" in message or "error" in message:
                return message
    return None


def program(
    method: str,
    path: str,
    *,
    json: Any = None,
    content: Optional[bytes] = None,
    parts: Optional[List[Part]] = None,
    headers: Optional[Dict[str, str]] = None,
) -> str:
    """The one-request program. Values are JSON literals (ASCII only), so no
    value can become code."""

    def lit(value: Any) -> str:
        return jsonlib.dumps(value)

    def raw(value: bytes) -> str:
        return f"bytes({lit(base64.b64encode(value).decode('ascii'))})"

    lines = ["async () => {"]
    if content is not None or any(p.filename for p in parts or []):
        lines.append(
            "  const bytes = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));"
        )
    options = [f"method: {lit(method)}", f"path: {lit(path)}"]
    if headers:
        options.append(f"headers: {lit(headers)}")
    if parts:
        lines.append("  const form = new FormData();")
        for part in parts:
            if part.filename:
                kind = lit({"type": part.content_type})
                blob = f"new Blob([{raw(part.content)}], {kind})"
                lines.append(
                    f"  form.append({lit(part.name)}, {blob}, {lit(part.filename)});"
                )
            else:
                text = lit(part.content.decode("utf-8"))
                lines.append(f"  form.append({lit(part.name)}, {text});")
        options.append("body: form")
    elif content is not None:
        options.append(f"body: {raw(content)}")
    elif json is not None:
        options.append(f"body: {lit(json)}")
    lines.append(
        f"  return {{ r: await cloudflare.request({{ {', '.join(options)} }}) }};"
    )
    lines.append("}")
    return "\n".join(lines)


def raw_program(method: str, path: str, headers: Optional[Dict[str, str]]) -> str:
    """Like ``program`` for a file: ``cloudflare.request`` parses JSON, which
    would change the bytes of a JSON file, so this one fetches."""
    url = jsonlib.dumps(f"{API}{path}")
    options = jsonlib.dumps({"method": method, "headers": headers or {}})
    label = jsonlib.dumps(f"Cloudflare API error: {method} returned HTTP ")
    return "\n".join(
        [
            "async () => {",
            f"  const res = await fetch({url}, {options});",
            "  if (!res.ok) {",
            "    const text = (await res.text()).slice(0, 2000);",
            f"    throw new Error({label} + res.status + '.\\n\\n' + text);",
            "  }",
            "  return { r: new Uint8Array(await res.arrayBuffer()) };",
            "}",
        ]
    )


def hosted_failure(text: str) -> CloudflareError:
    """The hosted server's error text back into status and body.

    ``Error: Cloudflare API error: GET /zones/x returned HTTP 403 (Ray ID
    ...).``, then the API's body, then a hint."""
    message = re.sub(r"^Error:\s*", "", (text or "").strip())
    found = re.search(r"returned HTTP (\d{3})", message)
    status = int(found.group(1)) if found else 0
    body: Any = None
    start = message.find("\n\n{")
    if start >= 0:
        try:
            body, _end = jsonlib.JSONDecoder().raw_decode(message[start + 2 :])
        except ValueError:
            body = None
    return CloudflareError(message, status, body)


class Transport:
    """Sends requests for one connected account. Thread safe."""

    def __init__(
        self,
        credential: CloudflareCredential,
        persist: Callable[[Dict[str, Any]], None],
    ) -> None:
        self.cred = credential
        self._persist = persist
        self._lock = threading.RLock()
        self._session = ""
        self._protocol = PROTOCOL_VERSION
        self._opened = False
        self._ids = 0

    # ── one entry point ──────────────────────────────────────────────

    def send(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
        content: Optional[bytes] = None,
        parts: Optional[List[Part]] = None,
        headers: Optional[Dict[str, str]] = None,
        raw: bool = False,
        timeout: float = TIMEOUT,
    ) -> Reply:
        """One API request. ``raw`` returns the body as bytes, untouched."""
        query = {
            k: ("true" if v is True else "false" if v is False else v)
            for k, v in (params or {}).items()
            if v is not None and v != ""
        }
        if query:
            path = f"{path}?{urlencode(query, doseq=True)}"
        if self.cred.kind == "oauth":
            return self._hosted(
                method, path, json, content, parts, headers, raw, timeout
            )
        return self._direct(method, path, json, content, parts, headers, raw, timeout)

    # ── API token ────────────────────────────────────────────────────

    def _direct(
        self, method, path, json, content, parts, headers, raw, timeout
    ) -> Reply:
        sent = {"Authorization": f"Bearer {self.cred.access_token}", **(headers or {})}
        kwargs: Dict[str, Any] = {"headers": sent, "timeout": timeout}
        if parts:
            kwargs["files"] = [
                (p.name, (p.filename, p.content, p.content_type))
                if p.filename
                else (p.name, (None, p.content))
                for p in parts
            ]
        elif content is not None:
            kwargs["content"] = content
            sent.setdefault("Content-Type", "application/octet-stream")
        elif json is not None:
            kwargs["json"] = json
        for attempt in range(_ATTEMPTS):
            try:
                response = httpx.request(method, f"{API}{path}", **kwargs)
            except httpx.TimeoutException:
                raise CloudflareError("Cloudflare did not answer in time.")
            except httpx.HTTPError as e:
                raise CloudflareError(f"Could not reach Cloudflare: {e}")
            status = response.status_code
            again = status == 429 or (status >= 500 and method == "GET")
            if again and attempt < _ATTEMPTS - 1:
                time.sleep(self._pause(response, attempt))
                continue
            if raw and status < 400:
                return Reply(status, response.content)
            body = _decode(response.content, response.headers.get("content-type", ""))
            refused = isinstance(body, dict) and body.get("success") is False
            if status >= 400 or refused:
                raise CloudflareError(
                    f"Cloudflare returned HTTP {status}", status, body
                )
            return Reply(status, body)
        raise CloudflareError("Cloudflare is busy. Try again in a minute.", 429)

    @staticmethod
    def _pause(response: httpx.Response, attempt: int) -> float:
        try:
            wanted = float(response.headers.get("retry-after") or 0)
        except ValueError:
            wanted = 0.0
        return min(max(wanted, 1.0 * 2**attempt), 30.0)

    # ── Cloudflare sign-in ───────────────────────────────────────────

    def refresh(self) -> bool:
        cred = self.cred
        if cred.kind != "oauth" or not (cred.refresh_token and cred.client_id):
            return False
        try:
            response = httpx.request(
                "POST",
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": cred.refresh_token,
                    "client_id": cred.client_id,
                    "resource": HOSTED,
                },
                timeout=30.0,
            )
            data = response.json() if response.status_code == 200 else {}
        except (httpx.HTTPError, ValueError) as e:
            logger.warning(f"[CLOUDFLARE] token refresh failed: {e}")
            return False
        if not data.get("access_token"):
            logger.warning(
                f"[CLOUDFLARE] token refresh failed ({response.status_code})"
            )
            return False
        cred.access_token = data["access_token"]
        cred.refresh_token = data.get("refresh_token") or cred.refresh_token
        cred.token_expiry = time.time() + float(data.get("expires_in") or 3600)
        self._persist(asdict(cred))
        return True

    def _post(self, body: Dict[str, Any], timeout: float) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {self.cred.access_token}",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self._protocol,
        }
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        return httpx.request(
            "POST", HOSTED, json=body, headers=headers, timeout=timeout
        )

    def _open(self) -> httpx.Response:
        self._session, self._protocol = "", PROTOCOL_VERSION
        self._ids += 1
        number = self._ids
        response = self._post(
            {
                "jsonrpc": "2.0",
                "id": number,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "CraftBot", "version": "1.0"},
                },
            },
            TIMEOUT,
        )
        if response.status_code == 200:
            answer = parse_rpc(
                response.headers.get("content-type", ""), response.text, number
            )
            result = (answer or {}).get("result") or {}
            self._session = response.headers.get("mcp-session-id", "")
            self._protocol = result.get("protocolVersion") or PROTOCOL_VERSION
            self._post(
                {"jsonrpc": "2.0", "method": "notifications/initialized"}, TIMEOUT
            )
            self._opened = True
        return response

    def tool(
        self, name: str, arguments: Dict[str, Any], timeout: float = TIMEOUT
    ) -> str:
        """Call one tool of the hosted server; returns its text."""
        with self._lock:
            refreshed = False
            due = self.cred.token_expiry - _REFRESH_MARGIN
            if self.cred.token_expiry and time.time() > due:
                refreshed = self.refresh()
                self._opened = False
            for attempt in range(_ATTEMPTS):
                try:
                    if not self._opened:
                        response = self._open()
                        if response.status_code == 200:
                            response = None
                    else:
                        response = None
                    if response is None:
                        self._ids += 1
                        number = self._ids
                        response = self._post(
                            {
                                "jsonrpc": "2.0",
                                "id": number,
                                "method": "tools/call",
                                "params": {"name": name, "arguments": arguments},
                            },
                            timeout,
                        )
                        if response.status_code == 200:
                            return self._answer(response, number)
                except httpx.TimeoutException:
                    raise CloudflareError(
                        "Cloudflare did not answer in time. A change may still have "
                        "been made: check before repeating it."
                    )
                except httpx.HTTPError as e:
                    raise CloudflareError(f"Could not reach Cloudflare: {e}")
                status = response.status_code
                if status == 401 and not refreshed and self.refresh():
                    refreshed, self._opened = True, False
                    continue
                if status == 401:
                    raise CloudflareError(
                        "The Cloudflare sign-in has expired. Reconnect Cloudflare in "
                        "Settings.",
                        401,
                    )
                if status == 404 and self._opened:
                    self._opened = False  # the session ended: open a new one
                    continue
                if status == 429 and attempt < _ATTEMPTS - 1:
                    time.sleep(self._pause(response, attempt))
                    continue
                body = _decode(
                    response.content, response.headers.get("content-type", "")
                )
                raise CloudflareError(
                    f"Cloudflare returned HTTP {status}", status, body
                )
            raise CloudflareError("Cloudflare is busy. Try again in a minute.", 429)

    @staticmethod
    def _answer(response: httpx.Response, number: int) -> str:
        message = parse_rpc(
            response.headers.get("content-type", ""), response.text, number
        )
        if message is None:
            raise CloudflareError("Cloudflare returned no answer.")
        if "error" in message:
            error = message["error"] or {}
            raise CloudflareError(str(error.get("message") or error))
        result = message.get("result") or {}
        text = "\n".join(
            str(c.get("text") or "")
            for c in result.get("content") or []
            if isinstance(c, dict) and c.get("type") == "text"
        )
        if result.get("isError"):
            raise hosted_failure(text)
        return text

    def _hosted(
        self, method, path, json, content, parts, headers, raw, timeout
    ) -> Reply:
        size = len(content or b"") + sum(len(p.content) for p in parts or [])
        if size > MAX_HOSTED_BODY:
            raise CloudflareError(
                f"This upload is {size / 1048576:.0f} MB. Connections made with "
                "Cloudflare sign-in carry up to 15 MB per file; connect with an API "
                "token for larger ones."
            )
        if raw:
            code = raw_program(method, path, headers)
        else:
            code = program(
                method, path, json=json, content=content, parts=parts, headers=headers
            )
        text = self.tool("execute", {"code": code, "truncate": False}, timeout)
        try:
            value = jsonlib.loads(text)["r"]
        except (ValueError, KeyError, TypeError):
            raise CloudflareError("Cloudflare returned an answer that cannot be read.")
        if isinstance(value, dict) and set(value) == {"base64", "byteLength"}:
            value = base64.b64decode(value["base64"])
        return Reply(200, value)
