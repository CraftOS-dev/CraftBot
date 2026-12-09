"""Dropbox listener: report changes in the folders the user chose to watch.

The ``watch_folders`` setting names the folders. With none set, the
listener idles. Otherwise it holds one cursor over the whole Dropbox
(``list_folder/get_latest_cursor``, recursive, deletions included) and waits
on ``list_folder/longpoll`` (``notify.dropboxapi.com``, no public URL, no
auth header). When Dropbox signals changes, ``list_folder/continue`` returns
them, and each watched folder that changed gets one event for the agent:
what was added or changed, and what was deleted.

Each ``start()`` is one cycle (one long-poll); the ListenerManager re-runs it
and persists ``cursor()`` between cycles, so a restart resumes from the last
cursor and nothing in between is missed. A cursor Dropbox no longer accepts
(error tag ``reset``) is replaced by a fresh one.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ...base import PlatformMessage
from ...credentials_store import load_config
from ...logger import get_logger
from .._shared import EmitFn, platform_message_payload
from .client import DropboxConfig, guess_mime, human_size, normalize_path

logger = get_logger(__name__)

LONGPOLL_SECONDS = 120
IDLE_SECONDS = 60.0
# Lines listed per event before "and N more".
MAX_LINES = 30


def watched_folders() -> List[str]:
    """The configured folders, normalized and lowercased ("" = everything)."""
    cfg = load_config("dropbox_config.json", DropboxConfig) or DropboxConfig()
    out: List[str] = []
    for raw in cfg.watch_folders or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        path = normalize_path(raw).lower()
        if path not in out:
            out.append(path)
    return out


def _error_tag(result: Dict[str, Any]) -> str:
    details = result.get("details")
    err = details.get("error") if isinstance(details, dict) else None
    return str(err.get(".tag") or "") if isinstance(err, dict) else ""


def _inside(path_lower: str, folder: str) -> bool:
    return folder == "" or path_lower == folder or path_lower.startswith(folder + "/")


class DropboxListener:
    """Long-poll loop over one account's Dropbox for the watched folders."""

    def __init__(
        self, client: Any, cursor: Optional[Dict[str, Any]], emit: EmitFn
    ) -> None:
        # Touch nothing on the client here: the conformance suite builds
        # listeners over a bare object.
        self._client = client
        self._initial = dict(cursor) if cursor else None
        self._cursor = str((cursor or {}).get("cursor") or "")
        self._watch: Tuple[str, ...] = tuple((cursor or {}).get("watch") or ())
        self._emit = emit
        self._backoff_until = 0.0
        self._started = False
        self.poll_interval: float = 5.0

    async def start(self) -> None:
        self._started = True
        watch = tuple(await asyncio.to_thread(watched_folders))
        if not watch:
            await asyncio.sleep(IDLE_SECONDS)
            return
        if not self._cursor or watch != self._watch:
            # First run, or the watch list changed: start from "now".
            res = await self._client.get_latest_cursor("", recursive=True)
            if "error" in res:
                raise RuntimeError(res["error"])
            self._cursor = res["result"].get("cursor", "")
            self._watch = watch
            return

        wait = self._backoff_until - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        poll = await self._client.longpoll(self._cursor, LONGPOLL_SECONDS)
        if "error" in poll:
            if _error_tag(poll) == "reset":
                self._cursor = ""
                return
            raise RuntimeError(poll["error"])
        body = poll["result"]
        if body.get("backoff"):
            self._backoff_until = time.time() + float(body["backoff"])
        if not body.get("changes"):
            return

        changes = await self._client.changes_since(self._cursor)
        if "error" in changes:
            if _error_tag(changes) == "reset":
                self._cursor = ""
                return
            raise RuntimeError(changes["error"])
        start_cursor = self._cursor
        self._cursor = changes["result"]["cursor"]
        for folder in watch:
            entries = [
                e
                for e in changes["result"]["entries"]
                if _inside(str(e.get("path_lower") or ""), folder)
            ]
            if entries:
                await self._emit(
                    platform_message_payload(self._event(folder, entries, start_cursor))
                )

    def _event(
        self, folder: str, entries: List[Dict[str, Any]], cursor: str
    ) -> PlatformMessage:
        shown_folder = folder if folder else "/"
        lines: List[str] = []
        attachments: List[Dict[str, Any]] = []
        for e in entries:
            tag = e.get(".tag")
            path = e.get("path_display") or e.get("path_lower") or ""
            if tag == "deleted":
                lines.append(f"- Deleted: {path}")
            elif tag == "folder":
                lines.append(f"- Folder added: {path}")
            else:
                size = human_size(e.get("size"))
                lines.append(
                    f"- Added or changed: {path}" + (f" ({size})" if size else "")
                )
                attachments.append(
                    {
                        "kind": "document",
                        "id": path,
                        "name": e.get("name", ""),
                        "size": e.get("size"),
                        "mime": guess_mime(e.get("name", "")),
                    }
                )
        more = len(lines) - MAX_LINES
        lines = lines[:MAX_LINES] + ([f"- and {more} more"] if more > 0 else [])
        digest = hashlib.sha1(f"{cursor}|{folder}".encode("utf-8")).hexdigest()[:16]
        return PlatformMessage(
            platform="dropbox",
            sender_id="dropbox",
            sender_name="Dropbox",
            text=f"Dropbox changes in {shown_folder}:\n" + "\n".join(lines),
            channel_id=shown_folder,
            channel_name=shown_folder,
            message_id=digest,
            timestamp=datetime.now(timezone.utc),
            raw={
                "trigger": "watch_folder",
                "folder": shown_folder,
                "count": len(entries),
            },
            attachments=attachments[:MAX_LINES],
        )

    async def stop(self) -> None:
        return None

    def cursor(self) -> Optional[Dict[str, Any]]:
        if not self._started:
            # Never ran: hand back what we were given so a persisted cursor
            # is never destroyed.
            return self._initial
        return {"cursor": self._cursor, "watch": list(self._watch)}
