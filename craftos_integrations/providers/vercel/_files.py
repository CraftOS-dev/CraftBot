"""Choose the files of a local folder to deploy.

Follows the Vercel CLI: version control, dependencies, build output and
caches stay out, then ``.vercelignore`` applies, or ``.gitignore`` when there
is none. One difference: ``.env`` files never leave the machine. A project
without a build serves its files as they are, so an uploaded ``.env`` would
be public; the caller is told which ones were left out.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

MAX_FILES = 15000

_SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "CVS",
    "node_modules",
    ".vercel",
    ".now",
    ".next",
    ".cache",
    ".venv",
    "venv",
    "__pycache__",
}
_SKIP_FILES = {
    ".gitmodules",
    ".gitignore",
    ".npmignore",
    ".dockerignore",
    ".vercelignore",
    ".DS_Store",
    "npm-debug.log",
}
_ENV_TEMPLATES = (".example", ".sample", ".template")


@dataclass
class DeployFile:
    path: Path
    name: str  # relative to the folder, forward slashes
    sha: str
    size: int


@dataclass
class DeploySet:
    files: List[DeployFile] = field(default_factory=list)
    env_files: List[str] = field(default_factory=list)


def _pattern_regex(pattern: str) -> str:
    """One gitignore pattern (without ``!`` and slashes at the ends) as a
    regular expression."""
    out = []
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif char == "*":
            out.append("[^/]*")
            i += 1
        elif char == "?":
            out.append("[^/]")
            i += 1
        elif char == "[" and "]" in pattern[i + 1 :]:
            end = pattern.index("]", i + 1)
            body = pattern[i + 1 : end]
            out.append("[" + ("^" + body[1:] if body.startswith("!") else body) + "]")
            i = end + 1
        else:
            out.append(re.escape(char))
            i += 1
    return "".join(out)


class IgnoreRules:
    """The subset of gitignore that projects use: comments, negation, folder
    patterns, anchored patterns, ``*``, ``**``, ``?`` and ``[...]``."""

    def __init__(self, text: str) -> None:
        self.rules: List[Tuple[re.Pattern, bool, bool]] = []
        for raw in text.splitlines():
            line = raw.rstrip()
            if not line or line.startswith("#"):
                continue
            keep = line.startswith("!")
            line = line[1:] if keep else line.lstrip("\\")
            folder_only = line.endswith("/")
            line = line.strip("/")
            if not line:
                continue
            anchored = raw.lstrip("!").startswith("/") or "/" in line
            prefix = "" if anchored else "(?:.*/)?"
            regex = re.compile(f"^{prefix}{_pattern_regex(line)}$")
            self.rules.append((regex, keep, folder_only))

    def ignores(self, name: str, is_dir: bool) -> bool:
        ignored = False
        for regex, keep, folder_only in self.rules:
            if folder_only and not is_dir:
                continue
            if regex.match(name):
                ignored = not keep
        return ignored


def _is_env_file(name: str) -> bool:
    base = name.rsplit("/", 1)[-1]
    if base != ".env" and not base.startswith(".env."):
        return False
    return not base.endswith(_ENV_TEMPLATES)


def collect(folder: str) -> DeploySet:
    root = Path(str(folder or "")).expanduser()
    if not root.is_dir():
        raise ValueError(f"Folder not found: {folder}")
    rules = IgnoreRules("")
    for ignore_file in (".vercelignore", ".gitignore"):
        candidate = root / ignore_file
        if candidate.is_file():
            rules = IgnoreRules(candidate.read_text(encoding="utf-8", errors="replace"))
            break
    found = DeploySet()
    for current, dirs, names in os.walk(root):
        base = Path(current).relative_to(root).as_posix()
        prefix = "" if base == "." else f"{base}/"
        dirs[:] = sorted(
            d
            for d in dirs
            if d not in _SKIP_DIRS and not rules.ignores(f"{prefix}{d}", True)
        )
        for name in sorted(names):
            relative = f"{prefix}{name}"
            if _is_env_file(relative):
                found.env_files.append(relative)
                continue
            if name in _SKIP_FILES or rules.ignores(relative, False):
                continue
            path = Path(current) / name
            if not path.is_file():
                continue  # a broken link
            digest = hashlib.sha1()  # Vercel identifies uploads by SHA-1
            size = 0
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    digest.update(chunk)
                    size += len(chunk)
            found.files.append(DeployFile(path, relative, digest.hexdigest(), size))
            if len(found.files) > MAX_FILES:
                raise ValueError(
                    f"The folder has more than {MAX_FILES} files. Add a "
                    ".vercelignore for what should not be deployed."
                )
    if not found.files:
        raise ValueError(f"There is nothing to deploy in {folder}")
    return found
