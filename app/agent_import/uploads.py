"""What the user drops into the import window: a folder, an archive, or the
file an agent wrote.

A browser hands over the files of a folder, not its place on the disk. So the
ones an import reads are kept here until the import is over. The browser first
says which files there are and is told which to send: a folder can be large, and
files with keys and logins are never asked for.
"""

from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Iterable, List, Optional

from app.agent_import import exports, harnesses

_MAX_FILES = 5000
_MAX_BYTES = 500 * 1024 * 1024


class TooLarge(ValueError):
    """More than an agent's folder has."""


def _clean(path: str) -> Optional[str]:
    """A relative path that stays in its folder, or None."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if not parts or any(
        part in ("..", "/", ".") or re.search(r'[<>:"|?*\x00-\x1f]', part)
        for part in parts
    ):
        return None
    return "/".join(parts)


class Uploads:
    def __init__(self, root: Path) -> None:
        self._root = root

    def clear(self) -> None:
        shutil.rmtree(self._root, ignore_errors=True)

    def holds(self, path: str) -> bool:
        return Path(path).is_relative_to(self._root)

    def folder(self, name: str) -> Path:
        """An empty folder called like the one that was dropped: an import
        knows an agent it brought before by its place."""
        self.clear()
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")[:80] or "agent"
        folder = self._root / name
        folder.mkdir(parents=True)
        return folder

    @staticmethod
    def wanted(paths: Iterable[str]) -> List[str]:
        """Those of ``paths`` that an import reads."""
        found = [p for p in paths if _clean(p) and harnesses.is_read(_clean(p) or "")]
        if len(found) > _MAX_FILES:
            raise TooLarge
        return found

    @staticmethod
    def place(folder: Path, path: str) -> Path:
        """Where to write a file the browser sends."""
        clean = _clean(path)
        if clean is None or not harnesses.is_read(clean):
            raise ValueError("not a file of an import")
        target = folder / clean
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def unzip(self, archive: Path, folder: Path) -> None:
        total = 0
        with zipfile.ZipFile(archive) as content:
            names = {i.filename: i for i in content.infolist() if not i.is_dir()}
            for name in self.wanted(names):
                total += names[name].file_size
                if total > _MAX_BYTES:
                    raise TooLarge
                with content.open(names[name]) as source:
                    with open(self.place(folder, name), "wb") as target:
                        shutil.copyfileobj(source, target)

    def document(self, text: str, folder: Path) -> bool:
        """Unpack the file an agent wrote about itself."""
        return exports.unpack(text, folder)
