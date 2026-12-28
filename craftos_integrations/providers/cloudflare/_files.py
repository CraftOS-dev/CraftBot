"""The files of a built site to publish.

The folder is what visitors get, so it is taken as it is, except for version
control, dependencies, and ``.env`` files: those hold secrets and would be
public. ``_headers`` and ``_redirects`` are settings for Cloudflare and go to
it separately.
"""

from __future__ import annotations

import base64
import hashlib
import mimetypes
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

from ._blake3 import blake3

MAX_FILES = 20000
MAX_FILE_SIZE = 25 * 1024 * 1024
_SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", ".wrangler", "__pycache__"}
_SKIP_FILES = {".DS_Store", "Thumbs.db", ".assetsignore", ".gitignore"}
SETTINGS = ("_headers", "_redirects")

# mimetypes reads the registry on Windows, which may be missing or wrong.
_TYPES = {
    ".html": "text/html",
    ".htm": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".json": "application/json",
    ".map": "application/json",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".xml": "application/xml",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".pdf": "application/pdf",
    ".wasm": "application/wasm",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mp3": "audio/mpeg",
    ".webmanifest": "application/manifest+json",
}


def content_type(name: str) -> str:
    suffix = Path(name).suffix.lower()
    return (
        _TYPES.get(suffix)
        or mimetypes.guess_type(name)[0]
        or "application/octet-stream"
    )


@dataclass
class SiteFile:
    path: Path
    name: str  # "/index.html"
    size: int

    def read(self) -> bytes:
        return self.path.read_bytes()

    def encoded(self) -> bytes:
        return base64.b64encode(self.read())

    def sha(self) -> str:
        """Key of a Worker asset: 32 hex characters of the file's SHA-256."""
        return hashlib.sha256(self.read()).hexdigest()[:32]

    def pages_key(self) -> str:
        """Key of a Pages asset, as Cloudflare defines it."""
        extension = self.path.suffix.lstrip(".").encode("utf-8")
        return blake3(self.encoded() + extension).hex()[:32]


@dataclass
class Site:
    files: List[SiteFile] = field(default_factory=list)
    settings: Dict[str, str] = field(default_factory=dict)
    env_files: List[str] = field(default_factory=list)


def collect(folder: str) -> Site:
    root = Path(str(folder or "")).expanduser()
    if not root.is_dir():
        raise ValueError(f"Folder not found: {folder}")
    site = Site()
    for current, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS)
        base = Path(current).relative_to(root).as_posix()
        prefix = "/" if base == "." else f"/{base}/"
        for name in sorted(names):
            path = Path(current) / name
            if name in _SKIP_FILES or not path.is_file():
                continue
            if name == ".env" or name.startswith(".env."):
                site.env_files.append(f"{prefix}{name}".lstrip("/"))
                continue
            if prefix == "/" and name in SETTINGS:
                site.settings[name] = path.read_text(encoding="utf-8")
                continue
            size = path.stat().st_size
            if size > MAX_FILE_SIZE:
                raise ValueError(
                    f"{prefix}{name} is {size / 1048576:.0f} MB. Cloudflare serves "
                    "site files up to 25 MB; put it in an R2 bucket instead."
                )
            site.files.append(SiteFile(path, f"{prefix}{name}", size))
            if len(site.files) > MAX_FILES:
                raise ValueError(f"The folder has more than {MAX_FILES} files.")
    if not site.files:
        raise ValueError(f"There is nothing to publish in {folder}")
    return site
