"""WeChat listener: the ``getupdates`` long-poll for one bound account.

Each ``start()`` is one long-poll cycle: hold up to the server's suggested
time (about 35 s), hand every new message to the host, return. The
ListenerManager re-invokes ``start()`` after each clean cycle and persists
``cursor()`` between them, so failures go through its backoff and a crash
loop pauses the account instead of hammering the API.

The cursor carries the protocol's own sync buffer (``get_updates_buf``) and
the per-conversation ``context_token`` values, so after a restart the poll
resumes where it stopped and replies keep echoing the right token.

Who counts as the owner is structural: the ``owner_user_id`` the QR login
returned (the WeChat user who scanned). Messages from that user are the
owner talking to the agent; anyone else is a third party.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from ...base import PlatformMessage
from ...helpers import clip
from ...logger import get_logger
from .._shared import EmitFn, platform_message_payload
from .client import (
    LONG_POLL_SECONDS,
    STALE_SESSION_CODE,
    business_code,
    parse_inbound,
)

logger = get_logger(__name__)

# Generous cap: owner messages are instructions and may be long pastes.
# The full text stays readable through get_wechat_message.
INBOUND_BODY_CHARS = 8000

SESSION_EXPIRED_MESSAGE = (
    "WeChat session expired. Reconnect WeChat in Settings by scanning a new QR code."
)


class WeChatListener:
    """One ``getupdates`` long-poll loop for one bound account."""

    def __init__(
        self, client: Any, cursor: Optional[Dict[str, Any]], emit: EmitFn
    ) -> None:
        # Touch nothing on the client here: the conformance suite builds
        # listeners over a bare object.
        self._client = client
        self._initial_cursor = dict(cursor) if cursor else None
        self._emit = emit
        self._buf = str((cursor or {}).get("get_updates_buf") or "")
        self._hold = LONG_POLL_SECONDS
        self._seeded = False
        self._announced = False
        # Stagger hint for the manager (seconds between same-provider starts).
        self.poll_interval: float = 2.0

    async def start(self) -> None:
        client = self._client
        if not self._seeded:
            client.state.import_peers((self._initial_cursor or {}).get("peers"))
            self._seeded = True
        if client.session_expired:
            raise RuntimeError(SESSION_EXPIRED_MESSAGE)
        if not self._announced:
            self._announced = True
            await client.notify_start()

        body = await client.get_updates(self._buf, self._hold)
        if "error" in body:
            raise RuntimeError(str(body["error"]))
        code = business_code(body)
        if code == STALE_SESSION_CODE:
            client.mark_session_expired()
            logger.warning(f"[WECHAT] {client.identity}: {SESSION_EXPIRED_MESSAGE}")
            raise RuntimeError(SESSION_EXPIRED_MESSAGE)
        if code is not None:
            raise RuntimeError(
                f"WeChat getupdates failed (code {code}): {body.get('errmsg') or ''}".rstrip(
                    ": "
                )
            )

        hold_ms = body.get("longpolling_timeout_ms")
        if isinstance(hold_ms, (int, float)) and hold_ms > 0:
            self._hold = float(hold_ms) / 1000.0
        next_buf = body.get("get_updates_buf")
        if isinstance(next_buf, str) and next_buf:
            self._buf = next_buf

        owner = client._load().owner_user_id
        for message in body.get("msgs") or []:
            if not isinstance(message, dict):
                continue
            parsed = parse_inbound(client.state, message)
            if parsed is None:
                continue
            sender, text, attachments, record = parsed
            await self._emit(
                platform_message_payload(
                    self._to_platform_message(
                        message, sender, text, attachments, record, owner
                    )
                )
            )

    def _to_platform_message(
        self,
        message: Dict[str, Any],
        sender: str,
        text: str,
        attachments: Any,
        record: Dict[str, Any],
        owner: str,
    ) -> PlatformMessage:
        body, truncated = clip(text, INBOUND_BODY_CHARS)
        created_ms = message.get("create_time_ms")
        timestamp = (
            datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc)
            if isinstance(created_ms, (int, float)) and created_ms
            else None
        )
        is_owner = bool(owner) and sender == owner
        return PlatformMessage(
            platform="wechat",
            sender_id=sender,
            sender_name="",
            text=body,
            channel_id=sender,
            channel_name="WeChat",
            message_id=record["message_id"],
            timestamp=timestamp,
            # Trimmed raw: the full message carries CDN keys for any media,
            # which never need to leave the client.
            raw={
                "message_id": record["message_id"],
                "from_user_id": sender,
                "create_time_ms": created_ms,
                "item_types": [
                    i.get("type")
                    for i in message.get("item_list") or []
                    if isinstance(i, dict)
                ],
                "is_self_message": is_owner,
            },
            attachments=list(attachments),
            truncated=truncated,
        )

    async def stop(self) -> None:
        if not self._announced:
            return
        self._announced = False
        try:
            if not self._client.session_expired:
                await self._client.notify_stop()
        except Exception as e:
            logger.info(f"[WECHAT] notifystop: {e}")

    def cursor(self) -> Optional[Dict[str, Any]]:
        if not self._seeded:
            # Never started: hand back what we were given, so a persisted
            # cursor is never destroyed.
            return self._initial_cursor
        return {
            "get_updates_buf": self._buf,
            "peers": self._client.state.export_peers(),
        }
