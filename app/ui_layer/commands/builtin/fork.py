"""Fork command implementation: continues a chat in a copy of it."""

from __future__ import annotations

from typing import List

from agent_core.core.session import MAIN_SESSION_ID

from app.ui_layer.commands.base import Command, CommandResult


class ForkCommand(Command):
    """Create a new chat that starts as a copy of the current one, and open
    it. The fork action on an agent message does the same up to there."""

    @property
    def name(self) -> str:
        return "/fork"

    @property
    def description(self) -> str:
        return "Continue this chat in a copy of it"

    async def execute(
        self,
        args: List[str],
        adapter_id: str = "",
        session_id: str | None = None,
    ) -> CommandResult:
        """Fork the session it was typed in, with everything said so far."""
        adapter = self._controller.active_adapter
        if not await adapter.fork_session(session_id or MAIN_SESSION_ID):
            return CommandResult(success=False, message="This chat cannot be forked.")
        return CommandResult(success=True)
