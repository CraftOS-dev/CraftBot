# -*- coding: utf-8 -*-
"""
Worktree isolation of a sub-agent (spawn_subagent isolation="worktree").

As in Claude Code, a sub-agent spawned with worktree isolation works in a
git worktree of its own: an isolated checkout of the repository on a new
branch, so sub-agents writing code in parallel never overwrite each other's
files or the spawning agent's. The worktree starts from the repository's
HEAD (Claude Code's ``worktree.baseRef: "head"``); uncommitted changes of the
main checkout are not in it. Untracked files git ignores (``.env``, local
config) are copied in when the repository's ``.worktreeinclude`` (gitignore
syntax) lists them. A folder the repository ignores is refused: a worktree
would neither hold its files nor carry the work back.

When the sub-agent's run is over, a worktree with no changed or untracked
files and no new commits is removed with its branch. Any other is kept, and
the sub-agent's result names its path and branch for the spawning agent to
merge.

The worktree lives in the sub-agent's folder of the spawning session's
workspace, so nothing is added inside the repository's own tree.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.logger import logger

# Git calls are bounded; a worktree checkout of a large repository is the
# slowest of them.
_GIT_TIMEOUT_S = 300


class WorktreeError(Exception):
    """The worktree could not be created (not a git repository, a folder the
    repository ignores, no commits, or git failed)."""


@dataclass(frozen=True)
class Worktree:
    """A sub-agent's git worktree."""

    repository: str  # the main checkout's root
    path: str
    branch: str
    base: str  # the commit it starts from


def _git(cwd, *args: str, stdin: Optional[str] = None, check: bool = True):
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=_GIT_TIMEOUT_S,
        check=check,
        **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}),
    )


def _failure(e: Exception) -> str:
    if isinstance(e, subprocess.CalledProcessError):
        return (e.stderr or e.stdout or str(e)).strip()
    return str(e)


def create(repository: str, name: str, folder: Path) -> Worktree:
    """Create the worktree ``folder``/worktree of the git repository that
    contains ``repository``, on the new branch ``worktree-<name>`` from its
    HEAD. Blocking: call it off the event loop."""
    inside = Path(repository).absolute()
    if inside.is_file():
        inside = inside.parent
    # A folder the sub-agents are to create: git runs in its nearest parent.
    existing = inside
    while not existing.is_dir() and existing.parent != existing:
        existing = existing.parent
    try:
        root = _git(existing, "rev-parse", "--show-toplevel").stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        raise WorktreeError(
            f"Worktree isolation needs a git repository: {repository} is not "
            f"inside one ({_failure(e)})."
        ) from e
    # A worktree holds only the files git tracks, and only they come back in
    # the merge: work in a folder the repository ignores would be lost. The
    # trailing slash lets git match a directory pattern on a folder that does
    # not exist yet. check-ignore exits 0 when the path is ignored.
    try:
        check = _git(root, "check-ignore", "-q", "--", f"{inside}/", check=False)
    except (OSError, subprocess.SubprocessError) as e:
        raise WorktreeError(
            f"Could not check whether {root} ignores {repository}: {_failure(e)}"
        ) from e
    if check.returncode == 0:
        raise WorktreeError(
            f"Worktree isolation cannot protect {repository}: the repository "
            f"{root} ignores it, and a worktree holds and merges back only the "
            "files git tracks. Spawn the sub-agents without isolation and give "
            "each its own files in its query, or run them one after another if "
            "they must change the same files."
        )
    try:
        base = _git(root, "rev-parse", "HEAD").stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        raise WorktreeError(
            f"Worktree isolation needs a commit to start from: the repository "
            f"{root} has none yet."
        ) from e
    path = Path(folder) / "worktree"
    branch = f"worktree-{name}"
    try:
        _git(root, "worktree", "add", "-b", branch, str(path), base)
    except (OSError, subprocess.SubprocessError) as e:
        raise WorktreeError(
            f"Could not create a worktree of {root}: {_failure(e)}"
        ) from e
    worktree = Worktree(repository=root, path=str(path), branch=branch, base=base)
    _copy_included(worktree)
    logger.info(f"[Worktree] Created {path} on {branch} from {base[:12]} of {root}")
    return worktree


def _copy_included(worktree: Worktree) -> None:
    """Copy the untracked files that match .worktreeinclude and are
    gitignored into the worktree."""
    root = Path(worktree.repository)
    include = root / ".worktreeinclude"
    if not include.is_file():
        return
    try:
        matched = _git(
            root, "ls-files", "--others", "--ignored", f"--exclude-from={include}"
        ).stdout.splitlines()
        if not matched:
            return
        # check-ignore exits 1 when none of them is ignored.
        ignored = _git(
            root, "check-ignore", "--stdin", stdin="\n".join(matched), check=False
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning(f"[Worktree] .worktreeinclude of {root} not applied: {e}")
        return
    for relative in ignored:
        target = Path(worktree.path) / relative
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / relative, target)
        except OSError as e:
            logger.warning(f"[Worktree] Could not copy {relative}: {e}")


def finish(worktree: Worktree) -> Optional[str]:
    """At the end of the sub-agent's run: remove an unchanged worktree with
    its branch (None), or keep it and return the note its result carries.
    Blocking: call it off the event loop."""
    try:
        changes = _git(worktree.path, "status", "--porcelain").stdout.strip()
        commits = int(
            _git(
                worktree.path, "rev-list", "--count", f"{worktree.base}..HEAD"
            ).stdout.strip()
            or 0
        )
        state = f"{commits} new commit(s)" + (
            " and uncommitted changes" if changes else ""
        )
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        # Kept: what it holds could not be read.
        logger.warning(f"[Worktree] Could not inspect {worktree.path}: {e}")
        changes, commits, state = None, None, "its changes could not be read"
    if changes == "" and commits == 0:
        try:
            _git(worktree.repository, "worktree", "remove", "--force", worktree.path)
            _git(worktree.repository, "branch", "-D", worktree.branch)
            logger.info(f"[Worktree] Removed unchanged {worktree.path}")
            return None
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning(f"[Worktree] Could not remove {worktree.path}: {e}")
    return (
        f"Worktree: {worktree.path}\nBranch: {worktree.branch} (from "
        f"{worktree.base[:12]} of {worktree.repository}; {state}).\nMerge the "
        f"branch into {worktree.repository} (commit any uncommitted changes "
        "in the worktree first), then remove the worktree (git worktree "
        "remove) and the branch."
    )


__all__ = ["Worktree", "WorktreeError", "create", "finish"]
