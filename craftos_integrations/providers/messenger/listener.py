"""Messenger listener: incoming messages for one signed-in account.

Each ``start()`` is one cycle: make sure the account's connection runs,
wait up to ``WAIT_SECONDS`` for messages, hand them to the host, return.
The ListenerManager re-invokes ``start()`` after every clean cycle and
persists ``cursor()``; a signed-out account raises, so the manager pauses
it instead of retrying a dead session.

What reaches the agent (same model as WhatsApp Web):
- what you send to yourself, in your own chat, is you talking to the agent
  (``is_self_message``), except messages the agent itself sent there;
- messages from other people are notifications, unless the
  ``self_messages_only`` setting is on;
- your own messages to other people (sent from your phone) are only logged.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from ...base import PlatformMessage
from ...contracts import SignedOut
from ...helpers import clip
from ...logger import get_logger
from .._shared import EmitFn, platform_message_payload
from ._session import SessionProblem
from .client import MessengerConfig, config_file

logger = get_logger(__name__)

WAIT_SECONDS = 30.0
INBOUND_BODY_CHARS = 8000
SEEN_LIMIT = 500

_KIND = {
    "image": "photo",
    "gif": "photo",
    "video": "video",
    "audio": "audio",
    "voice": "voice",
    "file": "document",
    "sticker": "sticker",
    "location": "location",
    "link": "embed",
}


def load_settings() -> MessengerConfig:
    from ...credentials_store import load_config

    try:
        return load_config(config_file(), MessengerConfig) or MessengerConfig()
    except Exception:  # noqa: BLE001 - a broken settings file means defaults
        return MessengerConfig()


def normalize_attachments(message: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for index, att in enumerate(message.get("attachments") or []):
        kind = _KIND.get(str(att.get("type") or ""), "document")
        entry: Dict[str, Any] = {"kind": kind, "id": message["id"]}
        if att.get("file_name"):
            entry["name"] = att["file_name"]
        if att.get("mime_type"):
            entry["mime"] = att["mime_type"]
        if att.get("file_size"):
            entry["size"] = att["file_size"]
        extra: Dict[str, Any] = {"index": index}
        if kind == "location":
            extra.update(latitude=att.get("latitude"), longitude=att.get("longitude"))
        if kind == "embed":
            if att.get("url"):
                entry["url"] = att["url"]
            if att.get("description"):
                extra["title"] = att["description"]
        entry["extra"] = extra
        out.append(entry)
    return out


class MessengerListener:
    """One receive cycle per ``start()`` for one signed-in account."""

    def __init__(
        self, client: Any, cursor: Optional[Dict[str, Any]], emit: EmitFn
    ) -> None:
        # Touch nothing on the client here: the conformance suite builds
        # listeners over a bare object.
        self._client = client
        self._initial_cursor = dict(cursor) if cursor else None
        self._emit = emit
        self._seen: "OrderedDict[str, None]" = OrderedDict(
            (str(m), None) for m in (cursor or {}).get("seen") or []
        )
        self._started = False
        self.poll_interval: float = 2.0

    async def start(self) -> None:
        session = self._client.session()
        try:
            await asyncio.to_thread(session.ensure_started)
        except SessionProblem as e:
            raise (SignedOut if session.signed_out else RuntimeError)(str(e)) from None
        self._started = True
        batch = await asyncio.to_thread(session.next_events, WAIT_SECONDS)
        if session.signed_out:
            raise SignedOut(session.problem)
        if not batch:
            return
        settings = load_settings()
        for item in batch:
            message = item.get("message") or {}
            if not message.get("id") or message["id"] in self._seen:
                continue
            self._remember(message["id"])
            payload = await self._payload(session, message, settings)
            if payload is not None:
                await self._emit(payload)

    def _remember(self, message_id: str) -> None:
        self._seen[message_id] = None
        while len(self._seen) > SEEN_LIMIT:
            self._seen.popitem(last=False)

    async def _payload(
        self, session: Any, message: Dict[str, Any], settings: MessengerConfig
    ) -> Optional[Dict[str, Any]]:
        me = session.user_id
        own_chat = message.get("chat") == me
        if message.get("own"):
            if not own_chat or session.sent_by_agent(message["id"]):
                return None  # your messages to others, or the agent's own echo
            is_self = True
        else:
            if settings.self_messages_only:
                return None
            is_self = False
        sender = str(message.get("sender_id") or "")
        sender_name = "You" if is_self else await self._name(session, sender)
        group = bool(message.get("is_group"))
        chat_name = ""
        if group:
            chat = session.store.chat(message.get("chat") or "") or {}
            chat_name = message.get("thread_name") or chat.get("name") or "Group chat"
        body, truncated = clip(str(message.get("text") or ""), INBOUND_BODY_CHARS)
        reply_to = None
        if message.get("reply_to_id"):
            original = session.store.get(message["reply_to_id"]) or {}
            reply_to = {
                "message_id": message["reply_to_id"],
                "channel_id": message.get("chat") or "",
                "sender_id": str(original.get("sender_id") or ""),
                "sender_name": (
                    "You"
                    if original.get("own")
                    else session.store.names.get(
                        str(original.get("sender_id") or ""), ""
                    )
                ),
                "text": original.get("text") or message.get("reply_to_text") or "",
                "is_own": bool(original.get("own")),
            }
            if not original and not message.get("reply_to_text"):
                reply_to["unavailable"] = True
        stamp = message.get("timestamp_ms")
        return platform_message_payload(
            PlatformMessage(
                platform="messenger",
                sender_id=sender,
                sender_name=sender_name,
                text=body,
                channel_id=str(message.get("chat") or ""),
                channel_name=chat_name or ("Messenger" if not group else ""),
                message_id=str(message["id"]),
                timestamp=(
                    datetime.fromtimestamp(stamp / 1000, tz=timezone.utc)
                    if isinstance(stamp, (int, float)) and stamp
                    else None
                ),
                raw={
                    "message_id": message["id"],
                    "chat": message.get("chat"),
                    "sender_id": sender,
                    "encrypted": bool(message.get("e2ee")),
                    "is_group": group,
                    "is_self_message": is_self,
                },
                attachments=normalize_attachments(message),
                truncated=truncated,
                reply_to=reply_to,
            )
        )

    async def _name(self, session: Any, person_id: str) -> str:
        if not person_id:
            return ""
        try:
            return await asyncio.to_thread(session.person_name, person_id) or person_id
        except Exception as e:  # noqa: BLE001 - the id is enough to go on
            logger.info(f"[MESSENGER] name lookup failed: {e}")
            return person_id

    async def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        session = self._client.session()
        await asyncio.to_thread(session.stop)

    def cursor(self) -> Optional[Dict[str, Any]]:
        if not self._started and self._initial_cursor is not None:
            return self._initial_cursor
        return {"seen": list(self._seen)}
