"""monday.com listener: the user's notifications and changes on watched boards.

Two sources, both chosen in Settings (``monday_config.json``):

- **Notifications** (on by default): what lands under the user's bell in
  monday.com, such as mentions, assignments, replies and due dates. Each one
  becomes one event for the agent.
- **Watch boards**: board names, ids or links. Each check reports what
  changed on each board (items created, moved, renamed, column values
  changed), one event per board. Changes made by the connected user are
  left out unless ``include_my_changes`` is set, so the agent's own edits
  do not come back to it.

monday.com counts API calls per day by plan (Free 200, Basic and Standard
1,000, Pro 10,000), so each check is ONE request carrying both sources, and
the interval follows the plan unless ``check_minutes`` sets it: Free every
30 minutes, Basic and Standard every 10, Pro and Enterprise every 5.

Each ``start()`` is one step: it waits (at most a minute) until the next
check is due, then checks. The first run starts from "now", so nothing
from before is replayed. The cursor keeps the time of the last check and
the ids already reported; each check re-reads two minutes back and skips
those ids, so nothing on the edge is lost or repeated.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ...base import PlatformMessage
from ...credentials_store import load_config
from ...helpers import failure
from ...logger import get_logger
from .._shared import EmitFn, platform_message_payload
from .client import MondayConfig, activity_line

logger = get_logger(__name__)

CONFIG_FILE = "monday_config.json"
IDLE_SECONDS = 60.0
MAX_LINES = 30
OVERLAP_SECONDS = 120
_TIER_MINUTES = {"free": 30, "basic": 10, "standard": 10, "pro": 5, "enterprise": 5}
_DEFAULT_MINUTES = 10
_MIN_MINUTES = 2
_SEEN_KEEP = 500


def load_settings() -> MondayConfig:
    return load_config(CONFIG_FILE, MondayConfig) or MondayConfig()


def interval_minutes(cfg: MondayConfig, tier: str) -> int:
    """Minutes between checks: the setting, else by plan."""
    try:
        chosen = int(cfg.check_minutes or 0)
    except (TypeError, ValueError):
        chosen = 0
    if chosen > 0:
        return max(_MIN_MINUTES, chosen)
    return _TIER_MINUTES.get((tier or "").lower(), _DEFAULT_MINUTES)


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _watch_entries(cfg: MondayConfig) -> Tuple[str, ...]:
    out: List[str] = []
    for raw in cfg.watch_boards or []:
        if isinstance(raw, str) and raw.strip() and raw.strip() not in out:
            out.append(raw.strip())
    return tuple(out)


class MondayListener:
    """Polls one account's monday.com notifications and watched boards."""

    def __init__(
        self, client: Any, cursor: Optional[Dict[str, Any]], emit: EmitFn
    ) -> None:
        # Touch nothing on the client here: the conformance suite builds
        # listeners over a bare object.
        self._client = client
        self._initial = dict(cursor) if cursor else None
        state = cursor or {}
        self._since = float(state.get("since") or 0)
        self._seen: List[str] = list(state.get("seen") or [])
        self._boards: Dict[str, str] = dict(state.get("boards") or {})
        self._watch: Tuple[str, ...] = tuple(state.get("watch") or ())
        self._emit = emit
        self._started = False
        self.poll_interval: float = 60.0

    async def start(self) -> None:
        self._started = True
        cfg = await asyncio.to_thread(load_settings)
        watch = _watch_entries(cfg)
        if not cfg.notifications and not watch:
            await asyncio.sleep(IDLE_SECONDS)
            return
        if watch != self._watch:
            await self._resolve(watch)
        now = time.time()
        if not self._since:
            self._since = now  # first run: report from now on
            return
        due = (
            self._since + interval_minutes(cfg, getattr(self._client, "tier", "")) * 60
        )
        if now < due:
            await asyncio.sleep(min(due - now, IDLE_SECONDS))
            return
        board_ids = sorted({self._boards[w] for w in watch if w in self._boards})
        res = await self._client.poll_activity(
            _iso(self._since - OVERLAP_SECONDS), board_ids, bool(cfg.notifications)
        )
        if "error" in res:
            raise failure(res)
        await self._report(res.get("result") or {}, cfg)
        self._since = now

    async def _resolve(self, watch: Tuple[str, ...]) -> None:
        if not watch:
            self._boards, self._watch = {}, watch
            return
        res = await self._client.resolve_boards(list(watch))
        if "error" in res:
            raise failure(res)
        self._boards = dict(res["result"].get("ids") or {})
        self._watch = watch
        missing = res["result"].get("missing") or []
        if missing:
            logger.warning(f"[MONDAY] Watch boards not found: {', '.join(missing)}")

    async def _report(self, data: Dict[str, Any], cfg: MondayConfig) -> None:
        seen = set(self._seen)
        fresh: List[str] = []
        notifications = [
            n for n in data.get("notifications") or [] if isinstance(n, dict)
        ]
        for note in sorted(notifications, key=lambda n: str(n.get("created_at") or "")):
            key = f"n:{note.get('id')}"
            if key in seen:
                continue
            fresh.append(key)
            await self._emit(platform_message_payload(self._notification_event(note)))
        me = str(getattr(self._client, "user_id", "") or "")
        for board in data.get("boards") or []:
            if not isinstance(board, dict):
                continue
            lines: List[str] = []
            # Logs arrive newest first; report them in the order they happened.
            for log in reversed(board.get("activity_logs") or []):
                key = f"a:{log.get('id')}"
                if key in seen:
                    continue
                fresh.append(key)
                if not cfg.include_my_changes and me and str(log.get("user_id")) == me:
                    continue
                lines.append(activity_line(log))
            if lines:
                await self._emit(
                    platform_message_payload(self._board_event(board, lines))
                )
        self._seen = (self._seen + fresh)[-_SEEN_KEEP:]

    def _notification_event(self, note: Dict[str, Any]) -> PlatformMessage:
        creators = [c for c in note.get("creators") or [] if isinstance(c, dict)]
        who = ", ".join(str(c.get("name")) for c in creators if c.get("name"))
        item = note.get("item") or {}
        board = item.get("board") or note.get("board") or {}
        title = str(note.get("title") or "").strip()
        body = str(note.get("text") or "").strip()
        if title and title not in body:
            body = f"{title}: {body}" if body else title
        lines = [f"monday.com notification{f' from {who}' if who else ''}:", body]
        if item:
            where = (
                f" on board {board.get('name')} (id {board.get('id')})" if board else ""
            )
            lines.append(f"Item: {item.get('name')} (id {item.get('id')}){where}")
        elif board:
            lines.append(f"Board: {board.get('name')} (id {board.get('id')})")
        update = note.get("update") or {}
        update_text = str(update.get("text_body") or "").strip()
        if update_text and update_text not in body:
            lines.append(f"Update {update.get('id')}: {update_text[:500]}")
        return PlatformMessage(
            platform="monday",
            sender_id=str(creators[0].get("id")) if creators else "monday",
            sender_name=who or "monday.com",
            text="\n".join(line for line in lines if line),
            channel_id=str(board.get("id") or "notifications"),
            channel_name=str(board.get("name") or "Notifications"),
            message_id=f"n{note.get('id')}",
            timestamp=datetime.now(timezone.utc),
            raw={
                "trigger": "notification",
                "notification_id": note.get("id"),
                "item_id": item.get("id"),
                "board_id": board.get("id"),
                "update_id": update.get("id"),
            },
            attachments=[],
        )

    def _board_event(self, board: Dict[str, Any], lines: List[str]) -> PlatformMessage:
        name = str(board.get("name") or board.get("id"))
        more = len(lines) - MAX_LINES
        shown = [f"- {line}" for line in lines[:MAX_LINES]]
        if more > 0:
            shown.append(f"- and {more} more")
        digest = hashlib.sha1(
            f"{board.get('id')}|{self._since}|{len(lines)}".encode("utf-8")
        ).hexdigest()[:16]
        return PlatformMessage(
            platform="monday",
            sender_id="monday",
            sender_name="monday.com",
            text=f"monday.com changes on board {name} (id {board.get('id')}):\n"
            + "\n".join(shown),
            channel_id=str(board.get("id")),
            channel_name=name,
            message_id=digest,
            timestamp=datetime.now(timezone.utc),
            raw={
                "trigger": "watch_board",
                "board_id": board.get("id"),
                "count": len(lines),
            },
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
            "seen": list(self._seen),
            "boards": dict(self._boards),
            "watch": list(self._watch),
        }
