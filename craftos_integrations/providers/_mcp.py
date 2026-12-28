"""Tools of a hosted MCP server, called with an account's own sign-in.

Underscore prefix: the autoloader skips this module. For services that open
their API to a one-click sign-in only through such a server::

    self._tools = McpTools(self, "https://mcp.acme.com/mcp")
    self._tools.call("list_things", {"limit": 5})

Requests go through ``RestClient._call``, which renews the sign-in, waits for
rate limits and words the errors.
"""

from __future__ import annotations

import itertools
import json as jsonlib
import re
import threading
from typing import Any, Dict, List, Optional

import httpx

from ._rest import TIMEOUT, ApiError, RestClient

PROTOCOL_VERSION = "2025-06-18"


def parse_rpc(content_type: str, body: str, number: int) -> Optional[Dict[str, Any]]:
    """The answer to request ``number``, from JSON or an event stream."""
    texts = [body]
    if "text/event-stream" in (content_type or ""):
        texts = [
            "\n".join(
                line[5:].lstrip()
                for line in event.splitlines()
                if line.startswith("data:")
            )
            for event in re.split(r"\r?\n\r?\n", body or "")
        ]
    for text in texts:
        try:
            found = jsonlib.loads(text)
        except ValueError:
            continue
        for message in found if isinstance(found, list) else [found]:
            if (
                isinstance(message, dict)
                and message.get("id") == number
                and ("result" in message or "error" in message)
            ):
                return message
    return None


def said(result: Dict[str, Any]) -> str:
    """The text parts of a tool's answer."""
    return "\n".join(
        str(part.get("text") or "")
        for part in result.get("content") or []
        if isinstance(part, dict) and part.get("type") == "text"
    ).strip()


class McpTools:
    """One session with one server. Thread safe."""

    def __init__(self, client: RestClient, url: str) -> None:
        self._client = client
        self._url = url
        self._ids = itertools.count(1)
        self._opening = threading.Lock()
        self._opened = False
        self._session = ""
        self._protocol = PROTOCOL_VERSION
        self._known: Optional[Dict[str, Dict[str, Any]]] = None

    # ── requests ─────────────────────────────────────────────────────

    def _post(self, body: Dict[str, Any], timeout: float, safe: bool) -> httpx.Response:
        headers = {
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": self._protocol,
        }
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        return self._client._call(
            "POST",
            self._url,
            json=body,
            headers=headers,
            timeout=timeout,
            safe=safe,
            raw=True,
        )

    def _ask(
        self, method: str, params: Dict[str, Any], timeout: float, safe: bool
    ) -> Dict[str, Any]:
        number = next(self._ids)
        body = {"jsonrpc": "2.0", "id": number, "method": method, "params": params}
        response = self._post(body, timeout, safe)
        if method == "initialize":
            self._session = response.headers.get("mcp-session-id", "")
        kind = response.headers.get("content-type", "")
        message = parse_rpc(kind, response.text, number)
        if message is None:
            raise ApiError(f"{self._client.SERVICE} gave no answer.")
        if "error" in message:
            error = message["error"] or {}
            raise ApiError(str(error.get("message") or error), body=error)
        return message.get("result") or {}

    def _open(self) -> None:
        with self._opening:
            if self._opened:
                return
            self._session, self._protocol = "", PROTOCOL_VERSION
            result = self._ask(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "CraftBot", "version": "1.0"},
                },
                TIMEOUT,
                True,
            )
            self._protocol = result.get("protocolVersion") or PROTOCOL_VERSION
            self._post(
                {"jsonrpc": "2.0", "method": "notifications/initialized"}, TIMEOUT, True
            )
            self._opened = True

    def _run(
        self, method: str, params: Dict[str, Any], timeout: float, safe: bool
    ) -> Dict[str, Any]:
        self._open()
        session = self._session
        try:
            return self._ask(method, params, timeout, safe)
        except ApiError as e:
            if e.status != 404 or not session:
                raise
        with self._opening:  # the server ended the session: open a new one
            if self._session == session:
                self._opened = False
        self._open()
        return self._ask(method, params, timeout, safe)

    # ── tools ────────────────────────────────────────────────────────

    def known(self, fresh: bool = False) -> Dict[str, Dict[str, Any]]:
        """Every tool this account may use, by name."""
        if self._known is None or fresh:
            rows: List[Dict[str, Any]] = []
            params: Dict[str, Any] = {}
            for _page in range(50):
                result = self._run("tools/list", params, TIMEOUT, True)
                rows += result.get("tools") or []
                if not result.get("nextCursor"):
                    break
                params = {"cursor": result["nextCursor"]}
            self._known = {t["name"]: t for t in rows if t.get("name")}
        return self._known

    def call(
        self,
        name: str,
        arguments: Dict[str, Any],
        timeout: float = TIMEOUT,
        safe: bool = False,
    ) -> Any:
        """What the tool answers: its data when it is structured or JSON, else
        its text. A failed tool raises ``ApiError`` with its words."""
        result = self._run(
            "tools/call", {"name": name, "arguments": arguments}, timeout, safe
        )
        words = said(result)
        if result.get("isError"):
            raise ApiError(words or f"{self._client.SERVICE} refused {name}.")
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        try:
            return jsonlib.loads(words)
        except ValueError:
            return words
