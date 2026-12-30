"""MCP (Model Context Protocol) command implementation."""

from __future__ import annotations

import asyncio
from typing import List, Optional

from app.ui_layer.commands.base import Command, CommandResult
from app.ui_layer.settings import (
    list_mcp_servers,
    add_mcp_server,
    add_mcp_server_from_json,
    remove_mcp_server,
    enable_mcp_server,
    disable_mcp_server,
    update_mcp_server_env,
    set_mcp_server_header,
)

HTTP_TRANSPORTS = ("http", "streamable_http", "streamable-http")


class MCPCommand(Command):
    """Manage MCP servers."""

    @property
    def name(self) -> str:
        return "/mcp"

    @property
    def description(self) -> str:
        return "Manage MCP servers"

    @property
    def usage(self) -> str:
        return "/mcp <subcommand> [args]"

    @property
    def help_text(self) -> str:
        return """Manage Model Context Protocol (MCP) servers.

Subcommands:
  list [--all]                   - List configured servers
  add <name> --transport stdio -- <cmd> [args]   - Add stdio server
  add <name> --transport http <url> [--timeout N] - Add Streamable HTTP server
  add-json <name> '<json>'       - Add from JSON config
  remove <name>                  - Remove server
  enable <name>                  - Enable server
  disable <name>                 - Disable server
  login <name>                   - Sign in to a server in the browser
  logout <name>                  - Sign out of a server
  env <name> <key> <value>       - Set environment variable
  header <name> <Header> <value> - Set an HTTP header (http servers)
  header <name> <Header> --remove - Remove an HTTP header

Header values can reference the server's env as ${NAME}, so the secret
itself lives in env and is never sent anywhere but that server:

  /mcp add stitch --transport http https://example.com/mcp
  /mcp header stitch X-Api-Key ${STITCH_API_KEY}
  /mcp env stitch STITCH_API_KEY <your key>

Examples:
  /mcp list
  /mcp add myserver --transport stdio -- python server.py
  /mcp remove myserver
  /mcp enable myserver
  /mcp env myserver API_KEY my-secret-key"""

    async def execute(
        self,
        args: List[str],
        adapter_id: str = "",
        session_id: str | None = None,
    ) -> CommandResult:
        """Execute the mcp command."""
        if not args:
            return CommandResult(success=True, message=self.help_text)

        subcommand = args[0].lower()
        sub_args = args[1:]

        handlers = {
            "list": lambda: self._list_servers(sub_args),
            "add": lambda: self._add_server(sub_args),
            "add-json": lambda: self._add_server_json(sub_args),
            "remove": lambda: self._remove_server(sub_args),
            "enable": lambda: self._enable_server(sub_args),
            "disable": lambda: self._disable_server(sub_args),
            "login": lambda: self._sign_in(sub_args, session_id),
            "logout": lambda: self._sign_out(sub_args),
            "env": lambda: self._set_env(sub_args),
            "header": lambda: self._set_header(sub_args),
        }

        handler = handlers.get(subcommand)
        if handler:
            return await handler()

        return CommandResult(
            success=False,
            message=f"Unknown subcommand: {subcommand}\nUse /mcp for usage.",
        )

    async def _list_servers(self, args: List[str] = None) -> CommandResult:
        """List MCP servers. Shows only enabled servers unless --all is passed."""
        show_all = args and "--all" in args
        servers = list_mcp_servers()
        if not servers:
            return CommandResult(
                success=True,
                message="No MCP servers configured. Use /mcp add to add a server.",
            )

        if not show_all:
            servers = [s for s in servers if s.get("enabled", True)]

        if not servers:
            return CommandResult(
                success=True,
                message="No enabled MCP servers. Use /mcp list --all to see all servers.",
            )

        label = "All MCP servers:" if show_all else "Enabled MCP servers:"
        lines = [label, ""]
        for server in servers:
            name = server.get("name", "unknown")
            if show_all:
                status = "enabled" if server.get("enabled", True) else "disabled"
                line = f"  {name} [{status}]"
            else:
                line = f"  {name}"
            if server.get("transport") and server["transport"] != "stdio":
                line += f" ({server['transport']})"
            if server.get("invalid"):
                line += f" - invalid: {server.get('error')}"
            else:
                needs = []
                if server.get("missing_env"):
                    needs.append(f"env: {', '.join(server['missing_env'])}")
                if server.get("blank_headers"):
                    needs.append(f"header: {', '.join(server['blank_headers'])}")
                if needs:
                    line += f" - needs {'; '.join(needs)}"
            lines.append(line)

        if not show_all:
            lines.append("")
            lines.append("Use /mcp list --all to include disabled servers.")

        return CommandResult(success=True, message="\n".join(lines))

    async def _add_server(self, args: List[str]) -> CommandResult:
        """Add an MCP server."""
        if not args:
            return CommandResult(
                success=False,
                message="Usage: /mcp add <name> --transport <type> ...",
            )

        if "--transport" not in args:
            return CommandResult(
                success=False,
                message="Server requires --transport. Use /help mcp for syntax.",
            )

        name = args[0]
        transport_idx = args.index("--transport")
        transport = args[transport_idx + 1] if len(args) > transport_idx + 1 else ""
        transport = transport.lower()

        if transport == "stdio":
            # Find command after --
            if "--" in args:
                cmd_idx = args.index("--")
                cmd = args[cmd_idx + 1 :]
                if cmd:
                    success, message = add_mcp_server(
                        name=name,
                        transport="stdio",
                        command=cmd[0],
                        args=cmd[1:],
                    )
                    return CommandResult(success=success, message=message)

        elif transport in HTTP_TRANSPORTS:
            rest = args[transport_idx + 2 :]
            timeout: Optional[float] = None
            if "--timeout" in rest:
                t_idx = rest.index("--timeout")
                try:
                    timeout = float(rest[t_idx + 1])
                except (IndexError, ValueError):
                    return CommandResult(
                        success=False, message="--timeout needs a number of seconds"
                    )
                rest = rest[:t_idx] + rest[t_idx + 2 :]
            if len(rest) == 1:
                success, message = add_mcp_server(
                    name=name,
                    transport="http",
                    url=rest[0],
                    timeout=timeout,
                )
                if success:
                    message += (
                        "\nAdd headers with /mcp header "
                        f"{name} <Header> <value>; reference secrets as ${{NAME}} "
                        f"and set them with /mcp env {name} NAME <value>."
                    )
                return CommandResult(success=success, message=message)

        return CommandResult(
            success=False,
            message="Invalid arguments. Use /help mcp for syntax.",
        )

    async def _add_server_json(self, args: List[str]) -> CommandResult:
        """Add MCP server from JSON config."""
        if len(args) < 2:
            return CommandResult(
                success=False,
                message="Usage: /mcp add-json <name> '<json_config>'",
            )

        name = args[0]
        json_str = " ".join(args[1:])

        success, message = add_mcp_server_from_json(name, json_str)
        return CommandResult(success=success, message=message)

    async def _remove_server(self, args: List[str]) -> CommandResult:
        """Remove an MCP server."""
        if not args:
            return CommandResult(
                success=False,
                message="Usage: /mcp remove <name>",
            )

        name = args[0]
        success, message = remove_mcp_server(name)
        return CommandResult(success=success, message=message)

    async def _enable_server(self, args: List[str]) -> CommandResult:
        """Enable an MCP server."""
        if not args:
            return CommandResult(
                success=False,
                message="Usage: /mcp enable <name>",
            )

        name = args[0]
        success, message = enable_mcp_server(name)
        return CommandResult(success=success, message=message)

    async def _disable_server(self, args: List[str]) -> CommandResult:
        """Disable an MCP server."""
        if not args:
            return CommandResult(
                success=False,
                message="Usage: /mcp disable <name>",
            )

        name = args[0]
        success, message = disable_mcp_server(name)
        return CommandResult(success=success, message=message)

    async def _sign_in(self, args: List[str], session_id: str | None) -> CommandResult:
        """Sign in to a server in the browser; the result follows as a message."""
        if not args:
            return CommandResult(success=False, message="Usage: /mcp login <name>")
        name = args[0]
        adapter = self._controller.active_adapter

        async def finish() -> None:
            signed_in, to_do = await adapter.mcp_sign_in(name)
            if signed_in:
                self.emit_message(f"Signed in to {name}.", session_id=session_id)
            elif signed_in is False:
                self.emit_message(
                    to_do or f"The sign-in to {name} did not work. Try again.",
                    session_id=session_id,
                )

        self._sign_in_task = asyncio.create_task(finish())
        return CommandResult(
            success=True, message=f"Finish signing in to {name} in your browser."
        )

    async def _sign_out(self, args: List[str]) -> CommandResult:
        """Forget the sign-in of a server."""
        if not args:
            return CommandResult(success=False, message="Usage: /mcp logout <name>")
        await self._controller.active_adapter._handle_mcp_sign_out(args[0])
        return CommandResult(success=True, message=f"Signed out of {args[0]}.")

    async def _set_env(self, args: List[str]) -> CommandResult:
        """Set environment variable for an MCP server."""
        if len(args) < 3:
            return CommandResult(
                success=False,
                message="Usage: /mcp env <server_name> <key> <value>",
            )

        name, key, value = args[0], args[1], " ".join(args[2:])
        success, message = update_mcp_server_env(name, key, value)
        return CommandResult(success=success, message=message)

    async def _set_header(self, args: List[str]) -> CommandResult:
        """Set or remove one HTTP header of an http server."""
        if len(args) < 3:
            return CommandResult(
                success=False,
                message=(
                    "Usage: /mcp header <server_name> <Header-Name> <value>\n"
                    "       /mcp header <server_name> <Header-Name> --remove"
                ),
            )
        name, header = args[0], args[1]
        if args[2:] == ["--remove"]:
            success, message = set_mcp_server_header(name, header, None)
        else:
            success, message = set_mcp_server_header(name, header, " ".join(args[2:]))
        return CommandResult(success=success, message=message)
