"""Shared reads, serialization and atomic writes for settings.json.

A settings.json that exists but cannot be read is never written: it holds the
user's API keys, and what a writer has in hand then is defaults. The app runs
on defaults until the file is readable again.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import threading
import time
from functools import wraps
from pathlib import Path
from typing import Any, Dict, Optional


settings_write_lock = threading.RLock()

# path -> why its last read failed. A path leaves this map on its next
# successful read.
_unreadable: Dict[Path, str] = {}


class SettingsUnreadableError(Exception):
    """The settings file exists but cannot be read, so it is not written."""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(
            f"{path.name} cannot be read ({reason}). CraftBot did not change "
            "the file. Correct the file, then try again."
        )


def settings_transaction(function):
    """Serialize a settings read-modify-write, including nested mutations."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        with settings_write_lock:
            return function(*args, **kwargs)

    return wrapped


def _read_text(path: Path) -> str:
    for attempt in range(10):
        try:
            # utf-8-sig: an editor may have saved the file with a BOM.
            return path.read_text(encoding="utf-8-sig")
        except PermissionError:
            # A Windows writer can briefly deny a read.
            if os.name != "nt" or attempt == 9:
                raise
            time.sleep(0.005 * (attempt + 1))
    raise AssertionError("unreachable")


@settings_transaction
def read_settings(path: Path) -> Optional[Dict[str, Any]]:
    """The settings in ``path``, or None when there are none to lose: no file,
    or one with nothing in it. Raises SettingsUnreadableError otherwise."""
    reason = None
    settings = None
    try:
        text = _read_text(path)
        # A power cut can leave a file of NUL bytes.
        if text.strip("\0 \t\r\n"):
            settings = json.loads(text)
            if not isinstance(settings, dict):
                reason = "it is not a JSON object"
    except FileNotFoundError:
        pass
    except json.JSONDecodeError as exc:
        reason = f"line {exc.lineno}, column {exc.colno}: {exc.msg}"
    except (OSError, ValueError) as exc:
        reason = str(exc) or type(exc).__name__
    if reason is None:
        _unreadable.pop(path, None)
        return settings
    if _unreadable.get(path) != reason:
        _unreadable[path] = reason
        from loguru import logger

        logger.error(
            f"[SETTINGS] {path} cannot be read ({reason}). Default settings are "
            "in use and the file is not changed."
        )
    raise SettingsUnreadableError(path, reason)


def load_settings(path: Path, defaults: Dict[str, Any]) -> Dict[str, Any]:
    """The settings in ``path``, or ``defaults`` when it has none or cannot be
    read."""
    try:
        settings = read_settings(path)
    except SettingsUnreadableError:
        return defaults
    return defaults if settings is None else settings


def unreadable_reason(path: Path) -> Optional[str]:
    """Why the last read of ``path`` failed; None when it succeeded."""
    return _unreadable.get(path)


def write_settings(path: Path, settings: dict) -> None:
    """Publish a complete JSON snapshot without exposing a partial write.

    Raises SettingsUnreadableError when the last read of ``path`` failed (the
    snapshot was then built on defaults) or when it cannot be read now.

    Mutators must hold settings_write_lock from their read through this write.
    The reentrant lock also protects callers that only publish a snapshot.
    """
    with settings_write_lock:
        if path in _unreadable:
            raise SettingsUnreadableError(path, _unreadable[path])
        read_settings(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{path.name}.", dir=path.parent
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(settings, stream, indent=2, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            if path.exists():
                # Keep the owner's bits only: settings.json holds API keys,
                # so an older world-readable file becomes private on its
                # next write (mkstemp already creates a new one 0600).
                os.chmod(temporary, stat.S_IMODE(path.stat().st_mode) & 0o700)
            for attempt in range(10):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    # A Windows reader can briefly deny replacement.
                    if os.name != "nt" or attempt == 9:
                        raise
                    time.sleep(0.005 * (attempt + 1))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
