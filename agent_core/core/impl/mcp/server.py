# -*- coding: utf-8 -*-
"""
MCP Server Connection Module

Manages connections to individual MCP servers with support for multiple transports:
- stdio: Subprocess-based communication
- sse: HTTP Server-Sent Events
- websocket: WebSocket bidirectional communication
"""

import asyncio
import os
import shutil
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

from agent_core.utils.logger import logger
from agent_core.utils.windows_process import hidden_console_kwargs
from agent_core.core.impl.mcp.config import MCPServerConfig

# Default client info - can be overridden
DEFAULT_CLIENT_NAME = "Agent"
DEFAULT_CLIENT_VERSION = "1.0.0"

# Module-level client info (can be set by runtime)
_client_name: str = DEFAULT_CLIENT_NAME
_client_version: str = DEFAULT_CLIENT_VERSION


def set_client_info(name: str, version: str = "1.0.0") -> None:
    """Set the client info used in MCP protocol initialization."""
    global _client_name, _client_version
    _client_name = name
    _client_version = version


def get_client_info() -> Dict[str, str]:
    """Get the current client info."""
    return {"name": _client_name, "version": _client_version}


# Tool discovery follows at most this many tools/list pages. It runs during
# startup, so a server that hands out a fresh nextCursor forever would
# otherwise hang it. No real server comes close to this many pages.
MAX_TOOLS_LIST_PAGES = 100


# Working directory for stdio server subprocesses whose config has no "cwd".
# Without it they inherit the host process cwd, and servers that write
# cwd-relative artifacts (e.g. playwright's .playwright-mcp/) litter the
# install root with files the agent's own file tools can't find.
_default_stdio_cwd: Optional[str] = None


def set_default_stdio_cwd(path: Optional[str]) -> None:
    """Set the default working directory for stdio MCP server subprocesses."""
    global _default_stdio_cwd
    _default_stdio_cwd = path


def get_default_stdio_cwd() -> Optional[str]:
    """Get the default working directory for stdio MCP server subprocesses."""
    return _default_stdio_cwd


# Windows runs a .cmd/.bat through cmd.exe however it is spawned, and cmd.exe
# re-parses the whole command line — so an argument carrying one of these
# escapes into a second command even when the arguments are passed as a list.
# No quoting closes it (this is the "BatBadBut" class, CVE-2024-24576 in other
# runtimes), so the argument is refused rather than pretended to be escaped.
# `^` and `%` are deliberately absent: `^` only escapes the next character and
# cannot start a command, and rejecting `%` would break percent-encoded URLs,
# which are ordinary MCP arguments. The worst `%` can do is expand an
# environment variable into a value the same config already controls.
_CMD_METACHARACTERS = '"&|<>\r\n'


def _reject_unsafe_batch_args(command: str, args: List[str]) -> None:
    """Refuse arguments cmd.exe would reinterpret when the target is a batch
    wrapper. No-op off Windows and for real executables, where the argument
    list reaches the process untouched."""
    if sys.platform != "win32":
        return
    if os.path.splitext(command)[1].lower() not in (".cmd", ".bat"):
        return
    for arg in args:
        found = sorted({c for c in str(arg) if c in _CMD_METACHARACTERS})
        if found:
            shown = "".join(c if c not in "\r\n" else repr(c).strip("'") for c in found)
            raise ValueError(
                f"MCP server argument {arg!r} contains {shown!r}, which cmd.exe "
                f"would interpret while running the batch wrapper "
                f"{os.path.basename(command)} — it could run a second command. "
                f"Rewrite the argument, or point the server at the real "
                f"executable instead of the .cmd shim."
            )


@dataclass
class MCPTool:
    """Represents an MCP tool discovered from a server."""

    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MCPTool":
        """Create MCPTool from dictionary."""
        return cls(
            name=data.get("name", ""),
            description=data.get("description", ""),
            input_schema=data.get("inputSchema", {}),
        )


class MCPTransport(ABC):
    """Abstract base class for MCP transports."""

    @abstractmethod
    async def connect(self) -> bool:
        """Establish connection. Returns True if successful."""
        pass

    @abstractmethod
    async def disconnect(self) -> None:
        """Close the connection."""
        pass

    @abstractmethod
    async def send_request(
        self, method: str, params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Send a JSON-RPC request and return the response."""
        pass

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        """Check if the transport is connected."""
        pass


class StdioTransport(MCPTransport):
    """Stdio transport using subprocess communication."""

    def __init__(
        self,
        command: str,
        args: List[str],
        env: Dict[str, str],
        cwd: Optional[str] = None,
    ):
        self.command = command
        self.args = args
        self.env = env
        self.cwd = cwd
        self._process: Optional[asyncio.subprocess.Process] = None
        self._request_id = 0
        self._lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._process is not None and self._process.returncode is None

    def _resolve_command(self, command: str) -> str:
        """
        Resolve the command path, handling Windows-specific issues.

        On Windows, commands like 'npx' are actually 'npx.cmd' batch files.
        This method attempts to find the actual executable path.
        """
        if sys.platform != "win32":
            return command

        # On Windows, try to find the actual path
        # First check if it's already an absolute path
        if os.path.isabs(command) and os.path.exists(command):
            return command

        # Try to find the command using shutil.which
        # This handles .cmd, .bat, .exe extensions automatically on Windows
        resolved = shutil.which(command)
        if resolved:
            logger.debug(f"[StdioTransport] Resolved '{command}' to '{resolved}'")
            return resolved

        # Try common extensions on Windows
        for ext in [".cmd", ".bat", ".exe", ""]:
            resolved = shutil.which(command + ext)
            if resolved:
                logger.debug(f"[StdioTransport] Resolved '{command}' to '{resolved}'")
                return resolved

        # Return original command if not found (will likely fail later)
        logger.warning(
            f"[StdioTransport] Could not resolve command '{command}' in PATH"
        )
        return command

    async def connect(self) -> bool:
        """Start the subprocess and establish connection."""
        try:
            # Merge environment
            full_env = os.environ.copy()
            full_env.update(self.env)

            # Resolve command path, especially for Windows
            command = self._resolve_command(self.command)

            cwd = self.cwd or _default_stdio_cwd

            logger.info(
                f"[StdioTransport] Starting subprocess: {command} {' '.join(self.args)}"
                f" (cwd={cwd or os.getcwd()})"
            )

            # Start the subprocess. One exec path for both platforms: the
            # arguments reach the OS as a list, so an argument can never be
            # read back as part of the command line. _resolve_command has
            # already turned `command` into a concrete path (npx.cmd, uvx.exe,
            # ...), so there is nothing left for a shell to look up.
            _reject_unsafe_batch_args(command, self.args)
            try:
                self._process = await asyncio.create_subprocess_exec(
                    command,
                    *self.args,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=full_env,
                    cwd=cwd,
                    **hidden_console_kwargs(),
                    limit=10
                    * 1024
                    * 1024,  # 10MB limit for large MCP responses (e.g., screenshots)
                )
            except FileNotFoundError as e:
                logger.error(
                    f"[StdioTransport] Command not found: '{command}'. Make sure it is installed and in PATH. Error: {e}"
                )
                return False
            except Exception as e:
                logger.error(
                    f"[StdioTransport] Failed to start subprocess: {type(e).__name__}: {e}"
                )
                return False

            logger.debug(
                f"[StdioTransport] Subprocess started with PID {self._process.pid}"
            )

            # Send initialize request
            client_info = get_client_info()
            init_response = await self.send_request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": client_info,
                },
            )

            if "error" in init_response:
                error_msg = init_response.get("error", {})
                if isinstance(error_msg, dict):
                    error_msg = error_msg.get("message", str(error_msg))
                logger.error(f"[StdioTransport] MCP initialize failed: {error_msg}")

                # Try to read stderr for more info
                if self._process and self._process.stderr:
                    try:
                        stderr_data = await asyncio.wait_for(
                            self._process.stderr.read(1024), timeout=1.0
                        )
                        if stderr_data:
                            logger.error(
                                f"[StdioTransport] Subprocess stderr: {stderr_data.decode()}"
                            )
                    except Exception:
                        pass

                await self.disconnect()
                return False

            # Send initialized notification
            await self._send_notification("notifications/initialized", {})

            logger.info("[StdioTransport] Connected successfully")
            return True

        except Exception as e:
            logger.error(f"[StdioTransport] Failed to connect: {type(e).__name__}: {e}")

            # Try to capture stderr if process exists
            if self._process and self._process.stderr:
                try:
                    stderr_data = await asyncio.wait_for(
                        self._process.stderr.read(1024), timeout=1.0
                    )
                    if stderr_data:
                        logger.error(
                            f"[StdioTransport] Subprocess stderr: {stderr_data.decode()}"
                        )
                except Exception:
                    pass

            await self.disconnect()
            return False

    async def disconnect(self) -> None:
        """Terminate the subprocess."""
        if self._process:
            try:
                self._process.terminate()
                await asyncio.wait_for(self._process.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self._process.kill()
            except Exception as e:
                logger.warning(f"Error during disconnect: {e}")
            finally:
                self._process = None

    async def send_request(
        self, method: str, params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Send a JSON-RPC request and wait for response."""
        import json

        if not self.is_connected:
            return {"error": {"code": -1, "message": "Not connected"}}

        async with self._lock:
            self._request_id += 1
            request_id = self._request_id

            request = {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
            }
            if params is not None:
                request["params"] = params

            try:
                # Send request
                request_line = json.dumps(request) + "\n"
                logger.debug(f"[StdioTransport] Sending: {request_line.strip()}")
                self._process.stdin.write(request_line.encode())
                await self._process.stdin.drain()

                # Read response - keep reading until we get a response with matching id
                # (skip notifications which don't have an id)
                while True:
                    response_line = await asyncio.wait_for(
                        self._process.stdout.readline(), timeout=30.0
                    )

                    if not response_line:
                        # Check if process has died
                        if self._process.returncode is not None:
                            # Try to read stderr
                            stderr = ""
                            try:
                                stderr_data = await asyncio.wait_for(
                                    self._process.stderr.read(), timeout=1.0
                                )
                                stderr = stderr_data.decode() if stderr_data else ""
                            except Exception:
                                pass
                            return {
                                "error": {
                                    "code": -1,
                                    "message": f"Process exited with code {self._process.returncode}. Stderr: {stderr}",
                                }
                            }
                        return {
                            "error": {
                                "code": -1,
                                "message": "No response from server (empty line)",
                            }
                        }

                    response_str = response_line.decode().strip()
                    if not response_str:
                        continue  # Skip empty lines

                    logger.debug(f"[StdioTransport] Received: {response_str[:200]}...")

                    try:
                        response = json.loads(response_str)
                    except json.JSONDecodeError:
                        logger.warning(
                            f"[StdioTransport] Invalid JSON, skipping: {response_str[:100]}"
                        )
                        continue

                    # Check if this is a response to our request
                    if "id" in response and response["id"] == request_id:
                        return response
                    elif "id" not in response:
                        # This is a notification, skip it
                        logger.debug(
                            f"[StdioTransport] Received notification: {response.get('method', 'unknown')}"
                        )
                        continue
                    else:
                        # Response for a different request (shouldn't happen with sequential requests)
                        logger.warning(
                            f"[StdioTransport] Received response for different request id: {response.get('id')}"
                        )
                        continue

            except asyncio.TimeoutError:
                logger.error(f"[StdioTransport] Request timeout for method '{method}'")
                return {
                    "error": {
                        "code": -1,
                        "message": f"Request timeout waiting for response to '{method}'",
                    }
                }
            except json.JSONDecodeError as e:
                logger.error(f"[StdioTransport] Invalid JSON response: {e}")
                return {"error": {"code": -1, "message": f"Invalid JSON response: {e}"}}
            except Exception as e:
                logger.error(
                    f"[StdioTransport] Error sending request: {type(e).__name__}: {e}"
                )
                return {"error": {"code": -1, "message": str(e)}}

    async def _send_notification(
        self, method: str, params: Optional[Dict] = None
    ) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        import json

        if not self.is_connected:
            return

        notification = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            notification["params"] = params

        try:
            notification_line = json.dumps(notification) + "\n"
            self._process.stdin.write(notification_line.encode())
            await self._process.stdin.drain()
        except Exception as e:
            logger.warning(f"Failed to send notification: {e}")


class SSETransport(MCPTransport):
    """SSE (Server-Sent Events) transport for HTTP-based MCP servers.

    Per the MCP SSE spec, the server's first event is ``endpoint`` and carries
    the URL that JSON-RPC requests must be POSTed to. That URL is not derivable
    from the SSE URL (the official Python SDK serves ``/sse`` and
    ``/messages/?session_id=...``), so it is read from the stream.
    """

    # How long connect() waits for the server's ``endpoint`` event.
    ENDPOINT_TIMEOUT = 10.0

    def __init__(self, url: str, env: Dict[str, str]):
        self.url = url
        self.env = env
        self._connected = False
        self._endpoint: Optional[str] = None
        self._endpoint_ready = asyncio.Event()
        self._client = None
        self._request_id = 0
        self._pending_requests: Dict[int, asyncio.Future] = {}
        self._sse_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._connected

    async def connect(self) -> bool:
        """Connect to SSE endpoint."""
        try:
            import httpx

            # Create HTTP client
            self._client = httpx.AsyncClient(timeout=30.0)

            # Start SSE listener task
            self._sse_task = asyncio.create_task(self._listen_sse())

            # The server announces where to POST in its first event.
            try:
                await asyncio.wait_for(
                    self._endpoint_ready.wait(), timeout=self.ENDPOINT_TIMEOUT
                )
            except asyncio.TimeoutError:
                logger.warning(
                    f"SSE server at {self.url} sent no endpoint event; "
                    f"falling back to {self._post_url()}"
                )

            # Send initialize request
            client_info = get_client_info()
            init_response = await self.send_request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": client_info,
                },
            )

            if "error" in init_response:
                logger.error(f"SSE initialize failed: {init_response['error']}")
                await self.disconnect()
                return False

            self._connected = True
            await self._send_notification("notifications/initialized", {})
            logger.info(f"SSE transport connected to {self.url}")
            return True

        except ImportError:
            logger.error("httpx not installed. Install with: pip install httpx")
            return False
        except Exception as e:
            logger.error(f"Failed to connect SSE transport: {e}")
            await self.disconnect()
            return False

    async def disconnect(self) -> None:
        """Close SSE connection."""
        self._connected = False

        if self._sse_task:
            self._sse_task.cancel()
            try:
                await self._sse_task
            except asyncio.CancelledError:
                pass
            self._sse_task = None

        if self._client:
            await self._client.aclose()
            self._client = None

        # Cancel pending requests
        for future in self._pending_requests.values():
            if not future.done():
                future.set_exception(Exception("Connection closed"))
        self._pending_requests.clear()

    def _post_url(self) -> str:
        """URL requests are POSTed to: the announced endpoint, else a guess."""
        return self._endpoint or self.url.replace("/sse", "/message")

    @staticmethod
    def _origin(url: str) -> tuple:
        """(scheme, hostname, effective port), so `:443` equals the default."""
        parts = urlparse(url)
        port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
        return (parts.scheme, parts.hostname, port)

    def _accept_endpoint(self, data: str) -> None:
        """Record the endpoint the server announced, if it is same-origin."""
        endpoint = urljoin(self.url, data)
        if self._origin(self.url) != self._origin(endpoint):
            logger.warning(
                f"Ignoring SSE endpoint {endpoint}: origin differs from {self.url}"
            )
            return
        self._endpoint = endpoint
        self._endpoint_ready.set()

    async def _listen_sse(self) -> None:
        """Listen for SSE events."""
        import json

        # SSE fields arrive in any order; an event is complete at the blank line.
        event_name = ""
        data_lines: List[str] = []
        try:
            async with self._client.stream("GET", self.url) as response:
                async for line in response.aiter_lines():
                    if line:
                        field_name, _, value = line.partition(":")
                        value = value[1:] if value.startswith(" ") else value
                        if field_name == "event":
                            event_name = value
                        elif field_name == "data":
                            data_lines.append(value)
                        continue
                    data = "\n".join(data_lines)
                    name, event_name, data_lines = event_name, "", []
                    if not data:
                        continue
                    if name == "endpoint":
                        self._accept_endpoint(data.strip())
                        continue
                    try:
                        message = json.loads(data)
                        if "id" in message and message["id"] in self._pending_requests:
                            future = self._pending_requests.pop(message["id"])
                            if not future.done():
                                future.set_result(message)
                    except json.JSONDecodeError:
                        continue
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"SSE listener error: {e}")
            self._connected = False

    async def send_request(
        self, method: str, params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Send a JSON-RPC request via POST and wait for SSE response."""

        if not self._client:
            return {"error": {"code": -1, "message": "Not connected"}}

        async with self._lock:
            self._request_id += 1
            request_id = self._request_id

        request = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            request["params"] = params

        # Create future for response
        future = asyncio.get_event_loop().create_future()
        self._pending_requests[request_id] = future

        try:
            # Send POST request
            await self._client.post(self._post_url(), json=request)

            # Wait for response via SSE
            response = await asyncio.wait_for(future, timeout=30.0)
            return response

        except asyncio.TimeoutError:
            self._pending_requests.pop(request_id, None)
            return {"error": {"code": -1, "message": "Request timeout"}}
        except Exception as e:
            self._pending_requests.pop(request_id, None)
            return {"error": {"code": -1, "message": str(e)}}

    async def _send_notification(
        self, method: str, params: Optional[Dict] = None
    ) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        if not self._client:
            return

        notification: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            notification["params"] = params

        try:
            await self._client.post(self._post_url(), json=notification)
        except Exception as e:
            logger.warning(f"Failed to send notification: {e}")


class WebSocketTransport(MCPTransport):
    """WebSocket transport for bidirectional MCP communication."""

    def __init__(self, url: str, env: Dict[str, str]):
        self.url = url
        self.env = env
        self._ws = None
        self._connected = False
        self._request_id = 0
        self._pending_requests: Dict[int, asyncio.Future] = {}
        self._listener_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        return self._connected and self._ws is not None

    async def connect(self) -> bool:
        """Connect to WebSocket endpoint."""
        try:
            import websockets

            self._ws = await websockets.connect(self.url)

            # Start listener task
            self._listener_task = asyncio.create_task(self._listen_messages())

            # Send initialize request
            client_info = get_client_info()
            init_response = await self.send_request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": client_info,
                },
            )

            if "error" in init_response:
                logger.error(f"WebSocket initialize failed: {init_response['error']}")
                await self.disconnect()
                return False

            # Send initialized notification
            await self._send_notification("notifications/initialized", {})

            self._connected = True
            logger.info(f"WebSocket transport connected to {self.url}")
            return True

        except ImportError:
            logger.error(
                "websockets not installed. Install with: pip install websockets"
            )
            return False
        except Exception as e:
            logger.error(f"Failed to connect WebSocket transport: {e}")
            await self.disconnect()
            return False

    async def disconnect(self) -> None:
        """Close WebSocket connection."""
        self._connected = False

        if self._listener_task:
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
            self._listener_task = None

        if self._ws:
            await self._ws.close()
            self._ws = None

        # Cancel pending requests
        for future in self._pending_requests.values():
            if not future.done():
                future.set_exception(Exception("Connection closed"))
        self._pending_requests.clear()

    async def _listen_messages(self) -> None:
        """Listen for WebSocket messages."""
        import json

        try:
            async for message in self._ws:
                try:
                    data = json.loads(message)
                    if "id" in data and data["id"] in self._pending_requests:
                        future = self._pending_requests.pop(data["id"])
                        if not future.done():
                            future.set_result(data)
                except json.JSONDecodeError:
                    continue
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"WebSocket listener error: {e}")
            self._connected = False

    async def send_request(
        self, method: str, params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Send a JSON-RPC request and wait for response."""
        import json

        if not self.is_connected:
            return {"error": {"code": -1, "message": "Not connected"}}

        async with self._lock:
            self._request_id += 1
            request_id = self._request_id

        request = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            request["params"] = params

        # Create future for response
        future = asyncio.get_event_loop().create_future()
        self._pending_requests[request_id] = future

        try:
            await self._ws.send(json.dumps(request))
            response = await asyncio.wait_for(future, timeout=30.0)
            return response

        except asyncio.TimeoutError:
            self._pending_requests.pop(request_id, None)
            return {"error": {"code": -1, "message": "Request timeout"}}
        except Exception as e:
            self._pending_requests.pop(request_id, None)
            return {"error": {"code": -1, "message": str(e)}}

    async def _send_notification(
        self, method: str, params: Optional[Dict] = None
    ) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        import json

        if not self.is_connected:
            return

        notification = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if params is not None:
            notification["params"] = params

        try:
            await self._ws.send(json.dumps(notification))
        except Exception as e:
            logger.warning(f"Failed to send WebSocket notification: {e}")


class MCPServerConnection:
    """
    Manages connection to a single MCP server.

    Handles transport selection, connection lifecycle, tool discovery, and tool execution.
    """

    def __init__(self, config: MCPServerConfig):
        self.config = config
        self._transport: Optional[MCPTransport] = None
        self._tools: List[MCPTool] = []

    @property
    def is_connected(self) -> bool:
        """Check if the server is connected."""
        return self._transport is not None and self._transport.is_connected

    @property
    def tools(self) -> List[MCPTool]:
        """Get the list of discovered tools."""
        return self._tools

    def _create_transport(self) -> MCPTransport:
        """Create the appropriate transport based on config."""
        if self.config.transport == "stdio":
            return StdioTransport(
                command=self.config.command,
                args=self.config.args,
                env=self.config.env,
                cwd=self.config.cwd,
            )
        elif self.config.transport == "sse":
            return SSETransport(
                url=self.config.url,
                env=self.config.env,
            )
        elif self.config.transport == "websocket":
            return WebSocketTransport(
                url=self.config.url,
                env=self.config.env,
            )
        else:
            raise ValueError(f"Unknown transport: {self.config.transport}")

    async def connect(self) -> bool:
        """
        Connect to the MCP server and discover tools.

        Returns:
            True if connection and tool discovery succeeded
        """
        if self.is_connected:
            logger.warning(f"Server '{self.config.name}' is already connected")
            return True

        try:
            # Create and connect transport
            logger.debug(
                f"[MCPServer:{self.config.name}] Creating {self.config.transport} transport..."
            )
            self._transport = self._create_transport()

            logger.debug(f"[MCPServer:{self.config.name}] Connecting transport...")
            if not await self._transport.connect():
                logger.error(
                    f"[MCPServer:{self.config.name}] Transport connection failed"
                )
                self._transport = None
                return False

            # Discover tools
            logger.debug(f"[MCPServer:{self.config.name}] Discovering tools...")
            await self._discover_tools()

            if self._tools:
                logger.info(
                    f"[MCPServer:{self.config.name}] Connected via {self.config.transport}, "
                    f"discovered {len(self._tools)} tools: {[t.name for t in self._tools]}"
                )
            else:
                logger.warning(
                    f"[MCPServer:{self.config.name}] Connected but no tools discovered. "
                    "Server may not have exposed any tools."
                )

            return True

        except Exception as e:
            logger.error(
                f"[MCPServer:{self.config.name}] Failed to connect: {type(e).__name__}: {e}"
            )
            await self.disconnect()
            return False

    async def disconnect(self) -> None:
        """Disconnect from the MCP server."""
        if self._transport:
            await self._transport.disconnect()
            self._transport = None
        self._tools = []
        logger.info(f"Disconnected from MCP server '{self.config.name}'")

    async def reconnect(self) -> bool:
        """Attempt to reconnect to the server."""
        await self.disconnect()
        return await self.connect()

    async def _discover_tools(self) -> None:
        """Discover available tools from the server."""
        if not self.is_connected:
            logger.warning(
                f"[MCPServer:{self.config.name}] Cannot discover tools - not connected"
            )
            return

        tools_data: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        seen_cursors = set()

        # tools/list is paginated: keep following nextCursor until the server
        # stops returning one, otherwise every tool past the first page is lost.
        for page in range(1, MAX_TOOLS_LIST_PAGES + 1):
            params: Dict[str, Any] = {"cursor": cursor} if cursor else {}
            response = await self._transport.send_request("tools/list", params)

            if "error" in response:
                error_info = response.get("error", {})
                if isinstance(error_info, dict):
                    error_msg = error_info.get("message", str(error_info))
                else:
                    error_msg = str(error_info)
                if not tools_data or self._tools:
                    # Nothing fetched yet, or a refresh: keep the current list.
                    logger.warning(
                        f"[MCPServer:{self.config.name}] Failed to list tools: {error_msg}"
                    )
                    return
                # First discovery: the pages already fetched beat no tools.
                logger.warning(
                    f"[MCPServer:{self.config.name}] Failed to list tools on page "
                    f"{page}: {error_msg}. Using the {len(tools_data)} tools "
                    f"from the pages before it."
                )
                break

            result = response.get("result", {})
            tools_data.extend(result.get("tools", []))

            cursor = result.get("nextCursor")
            if not cursor:
                break
            if not isinstance(cursor, str) or cursor in seen_cursors:
                # Cursors are opaque strings, and a repeated one would loop.
                logger.warning(
                    f"[MCPServer:{self.config.name}] Stopped listing tools at an "
                    f"invalid or repeated nextCursor: {cursor!r:.80}"
                )
                break
            seen_cursors.add(cursor)
        else:
            logger.warning(
                f"[MCPServer:{self.config.name}] tools/list was still paging after "
                f"{MAX_TOOLS_LIST_PAGES} pages; using the {len(tools_data)} tools "
                f"fetched so far"
            )

        if not tools_data:
            logger.debug(
                f"[MCPServer:{self.config.name}] Server returned an empty tools list"
            )

        # A list that changes between pages can repeat a tool: keep the first.
        unique: Dict[str, MCPTool] = {}
        for data in tools_data:
            tool = MCPTool.from_dict(data)
            unique.setdefault(tool.name, tool)
        self._tools = list(unique.values())

        logger.debug(
            f"[MCPServer:{self.config.name}] Discovered {len(self._tools)} tools: {[t.name for t in self._tools]}"
        )

    async def list_tools(self) -> List[MCPTool]:
        """
        Get list of available tools, refreshing from server if needed.

        Returns:
            List of MCPTool objects
        """
        if not self.is_connected:
            return []

        await self._discover_tools()
        return self._tools

    async def call_tool(
        self, tool_name: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Call a tool on the MCP server.

        Args:
            tool_name: Name of the tool to call
            arguments: Tool arguments

        Returns:
            Tool execution result
        """
        if not self.is_connected:
            return {
                "status": "error",
                "message": f"MCP server '{self.config.name}' is not connected",
            }

        try:
            response = await self._transport.send_request(
                "tools/call",
                {
                    "name": tool_name,
                    "arguments": arguments,
                },
            )

            if "error" in response:
                return {
                    "status": "error",
                    "message": response["error"].get("message", "Unknown error"),
                    "code": response["error"].get("code"),
                }

            result = response.get("result", {})
            status = "error" if result.get("isError") is True else "success"
            # Presence matters: null, false, zero and empty structured values
            # are still evidence. Keep the existing result/raw_content shape.
            metadata = {
                key: result[key]
                for key in ("isError", "structuredContent", "_meta")
                if key in result
            }

            # Extract content from MCP result format
            content = result.get("content", [])
            if content:
                # Combine all text content
                text_parts = []
                for item in content:
                    if item.get("type") == "text":
                        text_parts.append(item.get("text", ""))

                return {
                    "status": status,
                    "result": "\n".join(text_parts) if text_parts else result,
                    "raw_content": content,
                    **metadata,
                }

            return {
                "status": status,
                "result": result,
                **metadata,
            }

        except Exception as e:
            logger.error(f"Error calling tool '{tool_name}': {e}")
            return {
                "status": "error",
                "message": str(e),
            }
