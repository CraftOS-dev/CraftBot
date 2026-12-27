"""Update command implementation."""

from __future__ import annotations

import asyncio
from typing import List

from app.i18n import tui
from app.logger import logger
from app.ui_layer.commands.base import Command, CommandResult


class UpdateCommand(Command):
    """Check for updates and update CraftBot to the latest version."""

    @property
    def name(self) -> str:
        return "/update"

    @property
    def aliases(self) -> List[str]:
        return ["/upgrade"]

    @property
    def description(self) -> str:
        return "Check for updates and update CraftBot to the latest version"

    @property
    def usage(self) -> str:
        return "/update [--check | --now | --cancel]"

    @property
    def help_text(self) -> str:
        return """Check for and install CraftBot updates from GitHub.

Usage:
  /update          Check for updates and install if available
  /update --check  Only check for updates without installing
  /update --now    Do not wait for chats that are at work
  /update --cancel Cancel an update that waits for chats at work

This will pull the latest code from the main branch, install
dependencies, and restart CraftBot automatically. An update that
fails returns to the current version."""

    async def execute(
        self,
        args: List[str],
        adapter_id: str = "",
        session_id: str | None = None,
    ) -> CommandResult:
        """Execute the update command."""
        from app.updater import UPDATE_BRANCH, check_for_update, current_update

        update = current_update()
        if update is not None:
            if "--cancel" in args:
                update.cancel()
            elif "--now" in args:
                update.start_now()
            else:
                self._emit_waiting(update.sessions, session_id)
            return CommandResult(success=True)

        self.emit_message(tui("update_checking"), "system", session_id=session_id)

        try:
            status = await check_for_update()
        except Exception as e:
            self.emit_message(
                tui("update_check_failed", error=str(e)),
                "error",
                session_id=session_id,
            )
            return CommandResult(success=False, message=str(e))

        current, latest = status.current, status.latest

        if not status.available:
            if status.branch:
                self.emit_message(
                    tui(
                        "update_off_branch",
                        branch=status.branch,
                        current=current,
                        update_branch=UPDATE_BRANCH,
                    ),
                    "system",
                    session_id=session_id,
                )
            else:
                self.emit_message(
                    tui("update_up_to_date", current=current),
                    "system",
                    session_id=session_id,
                )
            return CommandResult(success=True)

        # --check flag: report only, don't install
        if "--check" in args:
            self.emit_message(
                tui("update_available", current=current, latest=latest),
                "system",
                session_id=session_id,
            )
            return CommandResult(
                success=True,
                data={"updateAvailable": True, "current": current, "latest": latest},
            )

        # Perform the update in the background so the command returns immediately
        self.emit_message(
            tui("update_available_starting", current=current, latest=latest),
            "system",
            session_id=session_id,
        )
        asyncio.create_task(self._do_update(session_id, now="--now" in args))
        return CommandResult(success=True)

    def _emit_waiting(self, sessions: int, session_id: str | None) -> None:
        self.emit_message(
            tui("update_waiting", sessions=sessions), "system", session_id=session_id
        )

    async def _do_update(self, session_id: str | None, *, now: bool) -> None:
        """Run the actual update via app.updater."""
        from app.updater import UpdateCancelled, perform_update

        async def progress(msg: str) -> None:
            self.emit_message(msg, "system", session_id=session_id)

        hooks = self._controller.update_hooks()
        # The chat that typed the command is no work to wait for.
        if hooks["open_runs"]() and not now:
            self._emit_waiting(hooks["open_runs"](), session_id)
        try:
            await perform_update(progress, now=now, **hooks)
        except UpdateCancelled:
            self.emit_message(tui("update_cancelled"), "system", session_id=session_id)
        except Exception as e:
            logger.error(f"[UPDATE] Not started: {e}", exc_info=True)
            self.emit_message(tui("update_failed"), "system", session_id=session_id)
