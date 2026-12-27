"""Fork command implementation: continues a chat in a copy of it."""

from __future__ import annotations

from typing import List

from agent_core.core.session import MAIN_SESSION_ID

from app.i18n import tui
from app.ui_layer.commands.base import Command, CommandResult


class ForkCommand(Command):
    """Create a new chat that starts as a copy of the current one, and open
    it. The fork action on a user message copies what came before it."""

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
        source = session_id or MAIN_SESSION_ID
        if source in self._controller.agent.busy_sessions:
            self.emit_message(tui("session_fork_busy"), session_id=session_id)
        elif not await self._controller.active_adapter.fork_session(source):
            self.emit_message(tui("session_fork_empty"), session_id=session_id)
        return CommandResult(success=True)
