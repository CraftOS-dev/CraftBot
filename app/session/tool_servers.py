# -*- coding: utf-8 -*-
"""Tool servers (MCP) that another app gives to one chat.

An app that opens a chat (ACP) can bring its own tool servers. They belong to
that chat: only it and its sub-agents can call them, and they stop when the
chat is closed or the app disconnects.

Their tools never enter the Action Set Catalog. It is part of the system
prompt every chat shares, so one app's tools would break the prompt cache of
all chats. The chat gets their schemas as an event, as a loaded action set's
(InternalActionInterface.load_action_sets).

Two chats can have a server with the same name (the same app, two projects).
The action is registered once; the session a call comes from says which
server answers it.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

from agent_core import registry_instance
from agent_core.core.action_framework import ActionMetadata, RegisteredAction
from agent_core.core.event_stream.event import SESSION_ID_INPUT_KEY
from agent_core.core.impl.mcp.adapter import MCPActionAdapter
from agent_core.core.impl.mcp.client import DEFAULT_HANDLER_TIMEOUT, HANDLER_MARGIN
from agent_core.core.impl.mcp.config import MCPConfigError, MCPServerConfig
from agent_core.core.impl.mcp.server import MCPServerConnection
from app.logger import logger

# How long the chat's first message waits for a server to start.
START_TIMEOUT_S = 30.0


def _identifier(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower() or "tools"


def set_name(server: str) -> str:
    """The action set a server's tools are loaded with, in its chat."""
    return f"app_{_identifier(server)}"


def _handler(server: str, tool: str) -> Callable:
    """The tool's action. The action runtime runs an action from its source,
    so the names are in the source as literals."""
    source = f"""def app_tool(input_data):
    from app.session.tool_servers import tool_servers

    return tool_servers.call({server!r}, {tool!r}, input_data)
"""
    namespace: Dict[str, Any] = {}
    exec(source, namespace)
    handler = namespace["app_tool"]
    handler._mcp_source_code = source
    return handler


@dataclass
class _Server:
    connection: MCPServerConnection
    # The app connections that asked for it: it stops with the last one.
    owners: Set[str] = field(default_factory=set)
    actions: Dict[str, ActionMetadata] = field(default_factory=dict)


class SessionToolServers:
    """Every chat's own tool servers."""

    def __init__(self, connect: Callable[..., Any] = MCPServerConnection) -> None:
        self._connect = connect
        self._servers: Dict[str, Dict[str, _Server]] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._locks: Dict[str, asyncio.Lock] = {}

    # ── start and stop ──

    async def open(
        self,
        session_id: str,
        servers: Iterable[Dict[str, Any]],
        *,
        owner: str,
        cwd: Optional[str] = None,
    ) -> List[str]:
        """Start the servers ``owner`` (an app's connection) gives this chat.
        A server it gave before and does not give now stops. Returns, for each
        server that did not start, why (for the user)."""
        self._loop = asyncio.get_running_loop()
        async with self._locks.setdefault(session_id, asyncio.Lock()):
            configs: Dict[str, MCPServerConfig] = {}
            problems: List[str] = []
            for data in servers:
                name = str((data or {}).get("name") or "").strip()
                try:
                    config = MCPServerConfig(
                        name=name,
                        transport=data.get("transport") or "stdio",
                        command=data.get("command"),
                        args=data.get("args") or [],
                        env=data.get("env") or {},
                        url=data.get("url"),
                        headers=data.get("headers") or {},
                        cwd=cwd,
                    )
                except (MCPConfigError, TypeError, AttributeError) as exc:
                    problems.append(f"The tool server '{name}' was not started: {exc}")
                    continue
                configs[name] = config
            running = self._servers.setdefault(session_id, {})
            for name in [n for n, s in running.items() if owner in s.owners]:
                if name not in configs:
                    await self._leave(session_id, name, owner)
            started = await asyncio.gather(
                *(self._start(session_id, c, owner) for c in configs.values())
            )
            problems.extend(problem for problem in started if problem)
            if not running:
                self._servers.pop(session_id, None)
        return problems

    async def _start(
        self, session_id: str, config: MCPServerConfig, owner: str
    ) -> Optional[str]:
        from app.security.mcp_trust import refusal
        from app.security.policy import get_policy

        if get_policy().verify_mcp_servers:
            # Only a saved server may start, and it starts as it is saved.
            config = replace(config, cwd=None)
        running = self._servers[session_id]
        known = running.get(config.name)
        if known is not None:
            same = (
                known.connection.config.connection_fingerprint()
                == config.connection_fingerprint()
            )
            if same and known.connection.is_connected:
                known.owners.add(owner)
                return None
            await self._stop(session_id, config.name)

        if refusal(config):
            return (
                f"The tool server '{config.name}' was not started: the security "
                "settings of CraftBot allow only servers that are saved in "
                "Settings > MCP."
            )
        connection = self._connect(config)
        try:
            connected = await asyncio.wait_for(connection.connect(), START_TIMEOUT_S)
        except asyncio.TimeoutError:
            await connection.disconnect()
            connected, why = False, f"no answer in {START_TIMEOUT_S:g} seconds"
        else:
            why = connection.last_error or "it could not be started"
        if not connected:
            return f"The tool server '{config.name}' was not started: {why}"
        server = _Server(connection, {owner})
        running[config.name] = server
        self._register(session_id, config.name, server)
        return None

    async def release(self, owner: str) -> None:
        """An app disconnected: stop the servers only it asked for."""
        for session_id in list(self._servers):
            async with self._locks.setdefault(session_id, asyncio.Lock()):
                for name in list(self._servers.get(session_id, {})):
                    await self._leave(session_id, name, owner)

    async def close(self, session_id: str, *, owner: Optional[str] = None) -> None:
        """The chat was closed in an app (``owner``) or deleted (None)."""
        async with self._locks.setdefault(session_id, asyncio.Lock()):
            for name in list(self._servers.get(session_id, {})):
                if owner is None:
                    await self._stop(session_id, name)
                else:
                    await self._leave(session_id, name, owner)
        if session_id not in self._servers:
            self._locks.pop(session_id, None)

    async def close_all(self) -> None:
        for session_id in list(self._servers):
            await self.close(session_id)

    async def _leave(self, session_id: str, name: str, owner: str) -> None:
        server = self._servers[session_id][name]
        server.owners.discard(owner)
        if not server.owners:
            await self._stop(session_id, name)

    async def _stop(self, session_id: str, name: str) -> None:
        servers = self._servers[session_id]
        server = servers.pop(name)
        if not servers:
            self._servers.pop(session_id, None)
        still_used = {
            action
            for others in self._servers.values()
            for other in others.values()
            for action in other.actions
        }
        MCPActionAdapter.unregister_actions(set(server.actions) - still_used)
        try:
            await server.connection.disconnect()
        except Exception as exc:
            logger.warning(f"[APP TOOLS] '{name}' did not stop cleanly: {exc}")

    # ── their tools ──

    def _register(self, session_id: str, name: str, server: _Server) -> None:
        for tool in server.connection.tools:
            base = MCPActionAdapter.mcp_tool_to_registered_action(name, tool, "")
            metadata = replace(
                base.metadata,
                name=f"{set_name(name)}_{_identifier(tool.name)}",
                description=(
                    f"[Tool of the app this chat is open in: {name}] "
                    f"{tool.description or tool.name}"
                ),
                # No set: listed in no catalog, compiled into no action list.
                action_sets=[],
            )
            registry_instance.register(
                RegisteredAction(handler=_handler(name, tool.name), metadata=metadata)
            )
            server.actions[metadata.name] = metadata
        logger.info(
            f"[APP TOOLS] '{name}' gives {len(server.actions)} tool(s) to {session_id}"
        )

    def sets_of(self, session_id: str) -> Dict[str, List[ActionMetadata]]:
        """The chat's own action sets: one for each server."""
        return {
            set_name(name): list(server.actions.values())
            for name, server in self._servers.get(session_id, {}).items()
            if server.actions
        }

    def action_names(self, session_id: Optional[str]) -> List[str]:
        """The names of all tools apps give to this chat."""
        return [
            meta.name
            for metadata in self.sets_of(session_id or "").values()
            for meta in metadata
        ]

    def call(
        self, server: str, tool: str, input_data: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Run a tool for the chat whose action asks (in a worker thread)."""
        from app.internal_action_interface import InternalActionInterface

        session_id = str(input_data.get(SESSION_ID_INPUT_KEY) or "")
        manager = InternalActionInterface.subagent_manager
        chat = manager.chat_of(session_id) if manager is not None else session_id
        found = self._servers.get(chat, {}).get(server)
        if found is None or not found.connection.is_connected or self._loop is None:
            return {
                "status": "error",
                "message": (
                    f"The tool server '{server}' is not running: the app that gives "
                    "it is not connected to this chat. Work without it."
                ),
            }
        config = found.connection.config
        wait = DEFAULT_HANDLER_TIMEOUT
        if config.transport == "http":
            wait = max(wait, config.effective_timeout + HANDLER_MARGIN)
        arguments = {k: v for k, v in input_data.items() if not k.startswith("_")}
        future = asyncio.run_coroutine_threadsafe(
            found.connection.call_tool(tool, arguments), self._loop
        )
        try:
            return future.result(timeout=wait)
        except concurrent.futures.TimeoutError:
            future.cancel()  # do not leave the call running unseen
            return {
                "status": "error",
                "message": f"{server}/{tool} did not finish within {wait:g}s",
            }
        except Exception as exc:
            return {"status": "error", "message": str(exc) or type(exc).__name__}


tool_servers = SessionToolServers()

__all__ = ["SessionToolServers", "set_name", "tool_servers"]
