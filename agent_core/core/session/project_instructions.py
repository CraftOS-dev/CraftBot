# -*- coding: utf-8 -*-
"""The instructions file of a project folder, as the agent reads it.

Projects keep their rules for coding agents in ``AGENTS.md``; one without it
may have a ``CLAUDE.md``. The text enters the chat's event stream once
(SessionManager.log_project_instructions).
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from agent_core.utils.logger import logger

INSTRUCTION_FILES = ("AGENTS.md", "CLAUDE.md")
MAX_INSTRUCTION_BYTES = 32 * 1024


def read_project_instructions(folder: str) -> Optional[str]:
    """What the agent reads of the project's instructions file, or None when
    the project has none (or an empty one)."""
    for name in INSTRUCTION_FILES:
        path = Path(folder) / name
        try:
            if not path.is_file():
                continue
            with open(path, "rb") as file:
                raw = file.read(MAX_INSTRUCTION_BYTES + 1)
        except OSError as exc:
            logger.warning(f"[PROJECT] Could not read {path}: {exc}")
            continue
        text = raw[:MAX_INSTRUCTION_BYTES].decode("utf-8-sig", errors="ignore").strip()
        if not text:
            continue
        message = (
            f"Project instructions from {name} in the project folder. Follow them "
            "for work in this project. The user's messages and your own rules come "
            f"first.\n\n{text}"
        )
        if len(raw) > MAX_INSTRUCTION_BYTES:
            message += (
                f"\n\n[Only the first {MAX_INSTRUCTION_BYTES // 1024} KB are shown. "
                f"Read the rest in {path} before you work on the project.]"
            )
        return message
    return None


__all__ = ["INSTRUCTION_FILES", "MAX_INSTRUCTION_BYTES", "read_project_instructions"]
