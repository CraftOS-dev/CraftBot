# -*- coding: utf-8 -*-
"""The project folder of a chat: the user's folder its work happens in.

A chat gets it when it is created and keeps it for its life
(Session.project_folder). Its sub-agents work in the same folder, or in the
same place of their own git worktree. The tools follow it through one rule
(agent_core/core/action/project_folder.py); the file guard lets the chat
write there (app/security/paths.py).
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from string import ascii_uppercase
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Tuple

from app.i18n import tui

if TYPE_CHECKING:
    from app.subagent.worktree import Worktree

# The most folders the folder dialog lists at once.
_MAX_LISTED = 2000


class ProjectFolderError(ValueError):
    """The folder cannot be a chat's project folder. Its text is for the
    user."""


@dataclass(frozen=True)
class Project:
    """The folders a session works in."""

    folder: str
    extra: Tuple[str, ...] = ()

    @property
    def folders(self) -> Tuple[str, ...]:
        return (self.folder, *self.extra)

    def in_worktree(self, worktree: "Worktree") -> "Project":
        """The same place in a git worktree of the project's repository (the
        worktree itself for a folder that is not in the repository)."""
        try:
            place = (
                Path(self.folder)
                .resolve()
                .relative_to(Path(worktree.repository).resolve())
            )
        except ValueError:
            place = Path()
        folder = Path(worktree.path) / place
        return replace(self, folder=str(folder if folder.is_dir() else worktree.path))


def _checked(path: Any) -> str:
    text = path.strip() if isinstance(path, str) else ""
    if not text:
        raise ProjectFolderError(tui("project_folder_none"))
    text = os.path.expanduser(text)
    if not os.path.isabs(text):
        raise ProjectFolderError(tui("project_folder_not_full", folder=text))
    text = os.path.normpath(text)
    if not os.path.isdir(text):
        raise ProjectFolderError(tui("project_folder_not_there", folder=text))
    return text


def checked_project(folder: Any, extra: Iterable[Any] = ()) -> Project:
    """The folders as a chat keeps them. Raises ProjectFolderError for one
    that is not an existing folder. Reads the disk: call it off the event
    loop."""
    first = _checked(folder)
    others = []
    for path in extra:
        other = _checked(path)
        if not any(same_folder(other, known) for known in (first, *others)):
            others.append(other)
    return Project(first, tuple(others))


def _drives() -> List[str]:
    if os.name != "nt":
        return ["/"]
    # Windows knows them. To ask each drive instead can take many seconds: a
    # network drive that is not connected answers only after a timeout.
    import ctypes

    known = ctypes.windll.kernel32.GetLogicalDrives()
    return [f"{x}:\\" for place, x in enumerate(ascii_uppercase) if known >> place & 1]


def _is_hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith((".", "$")):
        return True
    attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    return bool(attributes & stat.FILE_ATTRIBUTE_HIDDEN)


def browse(path: Any = None) -> Dict[str, Any]:
    """The folders inside ``path`` (the user's home folder when it is empty),
    for the window's folder dialog: a browser never learns the path of a
    folder the user picks in its own dialog. Raises ProjectFolderError.
    Reads the disk: call it off the event loop."""
    folder = _checked(path) if path else os.path.expanduser("~")
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if entry.is_dir() and not _is_hidden(entry):
                        found.append({"name": entry.name, "path": entry.path})
                except OSError:
                    continue  # a folder this user may not read
    except OSError as exc:
        raise ProjectFolderError(
            tui("project_folder_not_opened", folder=folder, reason=str(exc.strerror))
        ) from exc
    found.sort(key=lambda item: item["name"].casefold())
    parent = os.path.dirname(folder)
    return {
        "path": folder,
        "parent": parent if parent != folder else None,
        "folders": found[:_MAX_LISTED],
        "more": max(0, len(found) - _MAX_LISTED),
        "home": os.path.expanduser("~"),
        "drives": _drives(),
    }


def same_folder(one: str, other: str) -> bool:
    """Whether two paths name the same folder (links followed)."""
    return os.path.normcase(os.path.realpath(one)) == os.path.normcase(
        os.path.realpath(other)
    )


def project_of(session_id: Optional[str]) -> Optional[Project]:
    """The project a session works in: a chat's own, a sub-agent's that of
    the chat it works for. None for a session without one."""
    if not session_id:
        return None
    from agent_core.core.state.session import StateSession

    state = StateSession.get_or_none(session_id)
    session = state.current_session if state else None
    if session is not None:
        folder = getattr(session, "project_folder", None)
        return Project(folder, tuple(session.extra_folders)) if folder else None

    from app.internal_action_interface import InternalActionInterface

    manager = InternalActionInterface.subagent_manager
    sub = manager.get(session_id) if manager is not None else None
    return sub.project if sub is not None else None


def folder_of(session_id: Optional[str]) -> Optional[str]:
    """The folder a session's tools work in, or None."""
    project = project_of(session_id)
    return project.folder if project else None


def missing_folder(session_id: Optional[str]) -> Optional[str]:
    """The session's project folder when it is not there any more, or None.
    Reads the disk: call it off the event loop."""
    folder = folder_of(session_id)
    return folder if folder and not os.path.isdir(folder) else None


__all__ = [
    "Project",
    "ProjectFolderError",
    "browse",
    "checked_project",
    "folder_of",
    "missing_folder",
    "project_of",
    "same_folder",
]
