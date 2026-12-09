"""Obsidian listener: watched folders and a hand-off tag.

Two sources, both chosen in Settings (``obsidian_config.json``), both off
until the user sets them:

- **Watch folders** (for example ``Inbox`` or ``Clippings``, where the
  Obsidian Web Clipper saves pages): each new note there becomes one event
  carrying the note's text. Edits to notes already there are not reported,
  so working in the folder does not keep waking the agent.
- **Watch tag** (for example ``agent``): each check reports the lines where
  the tag was added since the last check (a task like ``- [ ] book flights
  #agent``, or a paragraph), one event per note.

The vault is checked every 30 seconds by file modification times, which
works with any sync tool and whether Obsidian is open or not. A note
changed in the last minute waits, so half-typed text is not reported. The
agent's own edits are never reported. The first run starts from "now".

Cursor: ``since`` (modification-time watermark), ``known`` (files already
seen in the watched folders) and ``tagged`` (hashes of tagged lines
already reported, per note).
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from ...base import PlatformMessage
from ...credentials_store import load_config
from ...helpers.text import clip
from ...logger import get_logger
from .._shared import EmitFn, platform_message_payload
from .client import ObsidianConfig
from .markdown import scan_inline_tags, split_frontmatter, tag_matches
from .vault import clean_folder, walk_files

logger = get_logger(__name__)

CONFIG_FILE = "obsidian_config.json"
CHECK_SECONDS = 30.0
IDLE_SECONDS = 60.0
SETTLE_SECONDS = 60.0
MAX_EVENTS = 10
MAX_CHARS = 6000
KNOWN_KEEP = 20000
TAGGED_KEEP = 200


def load_settings() -> ObsidianConfig:
    return load_config(CONFIG_FILE, ObsidianConfig) or ObsidianConfig()


def _folders(cfg: ObsidianConfig) -> List[str]:
    out: List[str] = []
    for raw in cfg.watch_folders or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        folder = clean_folder(raw)
        if folder not in out:
            out.append(folder)
    return out


def _in(rel: str, folder: str) -> bool:
    return not folder or rel.lower().startswith(folder.lower() + "/")


def _hash(line: str) -> str:
    return hashlib.sha1(" ".join(line.split()).encode("utf-8")).hexdigest()[:12]


class ObsidianListener:
    """Polls one vault for notes in watched folders and tagged lines."""

    def __init__(
        self, client: Any, cursor: Optional[Dict[str, Any]], emit: EmitFn
    ) -> None:
        # Touch nothing on the client here: the conformance suite builds
        # listeners over a bare object.
        self._client = client
        self._initial = dict(cursor) if cursor else None
        state = cursor or {}
        self._since = float(state.get("since") or 0)
        self._known: Set[str] = set(state.get("known") or [])
        self._tagged: Dict[str, List[str]] = {
            k: list(v) for k, v in (state.get("tagged") or {}).items()
        }
        self._emit = emit
        self._started = False
        self._last_check = 0.0
        self.poll_interval: float = CHECK_SECONDS

    async def start(self) -> None:
        self._started = True
        cfg = await asyncio.to_thread(load_settings)
        folders = _folders(cfg)
        tag = str(cfg.watch_tag or "").strip().lstrip("#")
        if not folders and not tag:
            await asyncio.sleep(IDLE_SECONDS)
            return
        wait = self._last_check + CHECK_SECONDS - time.time()
        if wait > 0:
            await asyncio.sleep(min(wait, CHECK_SECONDS))
            return
        self._last_check = time.time()
        events = await asyncio.to_thread(self._check, folders, tag)
        for event in events[:MAX_EVENTS]:
            await self._emit(platform_message_payload(event))
        if len(events) > MAX_EVENTS:
            rest = [e.raw.get("path") for e in events[MAX_EVENTS:]]
            await self._emit(platform_message_payload(self._overflow(rest)))

    # ----- one check -----

    def _check(self, folders: List[str], tag: str) -> List[PlatformMessage]:
        root = self._client.root
        if not root.is_dir():
            raise RuntimeError(f"The vault folder {root} no longer exists.")
        now = time.time()
        horizon = now - SETTLE_SECONDS
        entries = [e for e in walk_files(root) if e.is_note]
        first_run = not self._since
        if first_run:
            self._since = horizon
            self._known = {
                e.rel for e in entries if any(_in(e.rel, f) for f in folders)
            }
            if tag:
                for e in entries:
                    if e.mtime <= horizon:
                        self._remember_tagged(e.rel, tag)
            return []
        own = getattr(self._client, "own_writes", {}) or {}
        events: List[PlatformMessage] = []
        present: Set[str] = set()
        for e in entries:
            watched = any(_in(e.rel, f) for f in folders)
            if watched:
                present.add(e.rel)
            if e.mtime > horizon:
                continue  # still being edited: next check
            is_new = watched and e.rel not in self._known
            changed = e.mtime > self._since
            if not is_new and not changed:
                continue
            mine = own.get(e.rel.lower()) == e.mtime_ns
            if is_new:
                self._known.add(e.rel)
                if not mine:
                    event = self._note_event(e)
                    if event:
                        events.append(event)
            if tag and changed:
                lines = self._new_tagged_lines(e.rel, tag)
                if lines and not mine:
                    events.append(self._tag_event(e.rel, tag, lines))
        if folders:
            self._known = {
                k
                for k in self._known
                if k in present or not any(_in(k, f) for f in folders)
            }
            if len(self._known) > KNOWN_KEEP:
                self._known = set(sorted(self._known)[-KNOWN_KEEP:])
        self._since = horizon
        return events

    def _read(self, rel: str) -> Optional[str]:
        try:
            return self._client.read_text(rel)
        except OSError:
            return None

    def _tagged_lines(self, rel: str, tag: str) -> List[Tuple[str, str]]:
        text = self._read(rel)
        if text is None:
            return []
        lines = text.split("\n")
        seen: Dict[int, str] = {}
        for hit in scan_inline_tags(text):
            if tag_matches(hit.tag, tag):
                seen[hit.line] = lines[hit.line].strip()
        return [(_hash(line), line) for _, line in sorted(seen.items())]

    def _remember_tagged(self, rel: str, tag: str) -> None:
        hashes = [h for h, _ in self._tagged_lines(rel, tag)]
        if hashes:
            self._tagged[rel] = hashes[-TAGGED_KEEP:]

    def _new_tagged_lines(self, rel: str, tag: str) -> List[str]:
        current = self._tagged_lines(rel, tag)
        before = set(self._tagged.get(rel, []))
        fresh = [line for h, line in current if h not in before]
        if current:
            self._tagged[rel] = [h for h, _ in current][-TAGGED_KEEP:]
        else:
            self._tagged.pop(rel, None)
        return fresh

    # ----- events -----

    def _vault(self) -> str:
        return str(getattr(self._client, "vault_name", "") or "Obsidian")

    def _note_event(self, entry: Any) -> Optional[PlatformMessage]:
        text = self._read(entry.rel)
        if text is None:
            return None
        _, body, _ = split_frontmatter(text)
        body, truncated = clip(body.strip(), MAX_CHARS)
        return PlatformMessage(
            platform="obsidian",
            sender_id="obsidian",
            sender_name="Obsidian",
            text=f"New note in the Obsidian vault {self._vault()}: {entry.rel}\n\n{body}",
            channel_id=entry.folder or "/",
            channel_name=entry.folder or self._vault(),
            message_id=hashlib.sha1(
                f"{entry.rel}|{entry.mtime_ns}".encode("utf-8")
            ).hexdigest()[:16],
            timestamp=datetime.now(timezone.utc),
            raw={"trigger": "watch_folder", "event": "new", "path": entry.rel},
            attachments=[],
            truncated=truncated,
        )

    def _tag_event(self, rel: str, tag: str, lines: List[str]) -> PlatformMessage:
        shown = "\n".join(lines[:30])
        if len(lines) > 30:
            shown += f"\n(and {len(lines) - 30} more lines)"
        return PlatformMessage(
            platform="obsidian",
            sender_id="obsidian",
            sender_name="Obsidian",
            text=(
                f"New lines tagged #{tag} in the Obsidian vault {self._vault()}, "
                f"note {rel}:\n{shown}"
            ),
            channel_id=rel,
            channel_name=rel,
            message_id=hashlib.sha1(
                f"{rel}|{'|'.join(lines)}".encode("utf-8")
            ).hexdigest()[:16],
            timestamp=datetime.now(timezone.utc),
            raw={"trigger": "watch_tag", "tag": tag, "path": rel, "lines": lines[:30]},
            attachments=[],
        )

    def _overflow(self, paths: List[Any]) -> PlatformMessage:
        listed = ", ".join(str(p) for p in paths[:20] if p)
        return PlatformMessage(
            platform="obsidian",
            sender_id="obsidian",
            sender_name="Obsidian",
            text=(
                f"{len(paths)} more new or tagged notes in the Obsidian vault "
                f"{self._vault()}: {listed}"
            ),
            channel_id="/",
            channel_name=self._vault(),
            message_id=hashlib.sha1(
                "|".join(map(str, paths)).encode("utf-8")
            ).hexdigest()[:16],
            timestamp=datetime.now(timezone.utc),
            raw={"trigger": "watch_folder", "event": "more", "paths": paths[:50]},
            attachments=[],
        )

    async def stop(self) -> None:
        return None

    def cursor(self) -> Optional[Dict[str, Any]]:
        if not self._started:
            # Never ran: hand back what we were given so a persisted cursor
            # is never destroyed.
            return self._initial
        return {
            "since": self._since,
            "known": sorted(self._known),
            "tagged": {k: v for k, v in self._tagged.items()},
        }
