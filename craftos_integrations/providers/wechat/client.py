"""WeChat (personal WeChat) through Tencent's iLink Bot API.

This is the channel Tencent ships as the "WeChat ClawBot" plugin. The user
scans a QR code with WeChat, which binds a bot identity (``<id>@im.bot``) to
their WeChat account. The bot appears as a chat in the user's WeChat: what the
user sends there arrives here through an HTTP long-poll (``getupdates``), and
the agent answers through ``sendmessage``. No public URL and no webhook.

Protocol reference: Tencent's MIT-licensed ``@tencent-weixin/openclaw-weixin``
package (``docs/protocol.md``). Every call is a JSON POST under the account's
API base URL, except the QR status poll (a GET, see ``_qr_login.py``). Media
travels through Tencent's CDN, encrypted with AES-128-ECB (PKCS#7) under a
random per-file key that rides along in the message.

State the protocol needs between calls lives in ``AccountState`` (one per bot
identity, process-wide): the latest ``context_token`` per conversation (every
reply echoes it), the CDN references of received media (so a download action
can fetch them by a short id), and a bounded log of recent messages (so the
agent can read a truncated message in full). It is keyed by identity rather
than held on the client because the core rebuilds clients on credential or
alias changes while the listener keeps running.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import mimetypes
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import arequest
from ...logger import get_logger

logger = get_logger(__name__)

ILINK_BASE_URL = "https://ilinkai.weixin.qq.com"
CDN_BASE_URL = "https://novac2c.cdn.weixin.qq.com/c2c"

# The iLink backend identifies its client by the official plugin's version:
# major.minor.patch first, the host's own name as a suffix after it
# (protocol.md, "Plugin version"). 2.4.10 is the latest stable release.
PLUGIN_VERSION = "2.4.10"
CHANNEL_VERSION = f"{PLUGIN_VERSION}/craftos"
BOT_AGENT = "CraftOS/1.0"
ILINK_APP_ID = "bot"

# Long-poll hold the server suggests when it sends none (protocol.md).
LONG_POLL_SECONDS = 35.0
API_TIMEOUT_SECONDS = 15.0
CDN_TIMEOUT_SECONDS = 120.0

# ret / errcode the bot API returns for a stale bot token. Recovery is a new
# QR scan; the official client stops calling for that account.
STALE_SESSION_CODE = -14

# The official client cuts outbound text at 4000 characters (textChunkLimit).
TEXT_CHUNK_LIMIT = 4000
# Same per-file ceiling the official client applies to inbound media.
MEDIA_MAX_BYTES = 100 * 1024 * 1024
# Upload attempts for server-side CDN failures (4xx aborts at once).
CDN_UPLOAD_ATTEMPTS = 3

# Item types inside ``item_list`` and ``getuploadurl`` media types.
ITEM_TEXT, ITEM_IMAGE, ITEM_VOICE, ITEM_FILE, ITEM_VIDEO = 1, 2, 3, 4, 5
UPLOAD_IMAGE, UPLOAD_VIDEO, UPLOAD_FILE = 1, 2, 3
MESSAGE_TYPE_USER, MESSAGE_TYPE_BOT = 1, 2
MESSAGE_STATE_FINISH = 2
TYPING_ON, TYPING_OFF = 1, 2

# Attachment kind (PlatformMessage.attachments) per inbound item type.
ATTACHMENT_KIND = {
    ITEM_IMAGE: "photo",
    ITEM_VOICE: "voice",
    ITEM_FILE: "document",
    ITEM_VIDEO: "video",
}
_DEFAULT_MIME = {
    ITEM_IMAGE: "image/jpeg",
    ITEM_VOICE: "audio/silk",
    ITEM_VIDEO: "video/mp4",
}
_DEFAULT_SUFFIX = {"image/jpeg": ".jpg", "audio/silk": ".silk", "video/mp4": ".mp4"}

# Bounds of the per-account in-memory state.
MESSAGE_LOG_SIZE = 200
MEDIA_REF_SIZE = 200
SEEN_IDS_SIZE = 500


# ════════════════════════════════════════════════════════════════════════
# Credential + spec
# ════════════════════════════════════════════════════════════════════════


@dataclass
class WeChatCredential:
    """What a confirmed QR login returns (``get_qrcode_status``)."""

    bot_token: str = ""
    # The bot identity the scan created, e.g. ``a5ace6fd482e@im.bot``.
    bot_id: str = ""
    # The WeChat user who scanned: the owner the bot talks to.
    owner_user_id: str = ""
    # API host for this account (login may move it to another data center).
    base_url: str = ILINK_BASE_URL


WECHAT = IntegrationSpec(
    name="wechat",
    cred_class=WeChatCredential,
    cred_file="wechat.json",
    platform_id="wechat",
)


# ════════════════════════════════════════════════════════════════════════
# Wire helpers
# ════════════════════════════════════════════════════════════════════════


def _client_version_number(version: str) -> int:
    """``iLink-App-ClientVersion``: 0x00MMNNPP as a decimal number."""
    parts = [int(p) for p in version.split(".")[:3]]
    major, minor, patch = (parts + [0, 0, 0])[:3]
    return ((major & 0xFF) << 16) | ((minor & 0xFF) << 8) | (patch & 0xFF)


def app_headers() -> Dict[str, str]:
    """Headers every iLink request carries, the QR status GET included."""
    return {
        "iLink-App-Id": ILINK_APP_ID,
        "iLink-App-ClientVersion": str(_client_version_number(PLUGIN_VERSION)),
    }


def post_headers(token: Optional[str] = None) -> Dict[str, str]:
    """Headers for a JSON POST. ``X-WECHAT-UIN`` is base64 of a random
    uint32 written in decimal, fresh per request."""
    uin = base64.b64encode(str(secrets.randbits(32)).encode("ascii")).decode("ascii")
    headers = {
        "Content-Type": "application/json",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN": uin,
        **app_headers(),
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def base_info() -> Dict[str, str]:
    return {"channel_version": CHANNEL_VERSION, "bot_agent": BOT_AGENT}


def api_url(base_url: str, endpoint: str) -> str:
    return f"{(base_url or ILINK_BASE_URL).rstrip('/')}/{endpoint.lstrip('/')}"


def business_code(body: Any) -> Optional[int]:
    """The first non-zero of ``ret`` / ``errcode``, or None on success.
    Absent fields count as success (not every endpoint sends them)."""
    if not isinstance(body, dict):
        return None
    for key in ("ret", "errcode"):
        value = body.get(key)
        if isinstance(value, int) and value != 0:
            return value
    return None


def shape_business(result: Dict[str, Any], action: str) -> Dict[str, Any]:
    """HTTP envelope → business envelope. A non-zero ``ret``/``errcode``
    becomes ``{error, details}``; the code stays readable in ``details``."""
    if "error" in result:
        return result
    body = result.get("result")
    code = business_code(body)
    if code is None:
        return {"ok": True, "result": body if isinstance(body, dict) else {}}
    errmsg = body.get("errmsg") if isinstance(body, dict) else ""
    if code == STALE_SESSION_CODE:
        message = (
            "WeChat session expired. Reconnect WeChat in Settings by scanning "
            "a new QR code."
        )
    else:
        message = (
            f"WeChat {action} failed (code {code}){': ' + errmsg if errmsg else ''}"
        )
    return {"error": message, "details": {"code": code, "body": body}}


def error_code(result: Dict[str, Any]) -> Optional[int]:
    """The business code of a ``shape_business`` error, else None."""
    if "error" not in result:
        return None
    details = result.get("details")
    code = details.get("code") if isinstance(details, dict) else None
    return code if isinstance(code, int) else None


def _js_encode(value: str) -> str:
    """``encodeURIComponent``: the encoding the official client applies."""
    return quote(value, safe="-_.!~*'()")


# ── AES-128-ECB (PKCS#7), the CDN's media encryption ────────────────────


def aes_ecb_encrypt(plaintext: bytes, key: bytes) -> bytes:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    padder = padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def aes_ecb_decrypt(ciphertext: bytes, key: bytes) -> bytes:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def padded_size(size: int) -> int:
    """Ciphertext length after PKCS#7 padding to the 16-byte block."""
    return (size // 16 + 1) * 16


def parse_aes_key(aes_key_b64: str) -> bytes:
    """``CDNMedia.aes_key`` → the raw 16-byte key. Two encodings occur:
    base64 of the 16 raw bytes, or base64 of the 32-character hex form."""
    decoded = base64.b64decode(aes_key_b64)
    if len(decoded) == 16:
        return decoded
    if len(decoded) == 32:
        try:
            return bytes.fromhex(decoded.decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            pass
    raise ValueError(
        f"aes_key must decode to 16 raw bytes or 32 hex characters, got {len(decoded)} bytes"
    )


def _long_poll_sync(
    url: str, headers: Dict[str, str], body: Dict[str, Any], timeout: float
) -> Dict[str, Any]:
    """One ``getupdates`` hold. A client-side timeout returns None in
    ``result`` (an empty batch); HTTP and network failures return the
    ``{error, details}`` envelope."""
    try:
        r = httpx.post(url, headers=headers, json=body, timeout=timeout)
    except httpx.TimeoutException:
        return {"ok": True, "result": None}
    except Exception as e:
        return {"error": f"WeChat getupdates failed: {e}"}
    if r.status_code != 200:
        return {
            "error": f"WeChat getupdates failed: HTTP {r.status_code}",
            "details": r.text,
        }
    try:
        data = r.json()
    except ValueError:
        return {
            "error": "WeChat getupdates returned a non-JSON body",
            "details": r.text,
        }
    return {"ok": True, "result": data if isinstance(data, dict) else {}}


def _cdn_upload_sync(url: str, ciphertext: bytes) -> str:
    """POST ciphertext to the CDN; returns the ``x-encrypted-param`` download
    parameter. Client errors abort; server errors retry."""
    last_error = "CDN upload failed"
    for _attempt in range(CDN_UPLOAD_ATTEMPTS):
        try:
            r = httpx.post(
                url,
                content=ciphertext,
                headers={"Content-Type": "application/octet-stream"},
                timeout=CDN_TIMEOUT_SECONDS,
            )
        except Exception as e:
            last_error = f"CDN upload failed: {e}"
            continue
        if 400 <= r.status_code < 500:
            detail = r.headers.get("x-error-message") or r.text
            raise RuntimeError(f"CDN upload rejected ({r.status_code}): {detail}")
        param = r.headers.get("x-encrypted-param") if r.status_code == 200 else None
        if param:
            return param
        last_error = (
            f"CDN upload failed ({r.status_code}): "
            f"{r.headers.get('x-error-message') or 'no x-encrypted-param header'}"
        )
    raise RuntimeError(last_error)


def _cdn_download_sync(url: str) -> bytes:
    with httpx.stream("GET", url, timeout=CDN_TIMEOUT_SECONDS) as r:
        if r.status_code != 200:
            raise RuntimeError(f"CDN download failed ({r.status_code})")
        chunks: List[bytes] = []
        total = 0
        for chunk in r.iter_bytes():
            total += len(chunk)
            if total > MEDIA_MAX_BYTES:
                raise RuntimeError(
                    f"media is larger than {MEDIA_MAX_BYTES // (1024 * 1024)} MB"
                )
            chunks.append(chunk)
        return b"".join(chunks)


# ════════════════════════════════════════════════════════════════════════
# Per-account state (process-wide, keyed by bot identity)
# ════════════════════════════════════════════════════════════════════════


def _now() -> float:
    return time.time()


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else ""


@dataclass
class Peer:
    """One WeChat user the bot has talked with."""

    context_token: str = ""
    last_inbound_at: float = 0.0
    typing_ticket: str = ""


@dataclass
class AccountState:
    peers: Dict[str, Peer] = field(default_factory=dict)
    # media id → {"item": <MessageItem>, "kind", "name", "mime", "size", ...}
    media: "OrderedDict[str, Dict[str, Any]]" = field(default_factory=OrderedDict)
    # message id → log record (both directions)
    messages: "OrderedDict[str, Dict[str, Any]]" = field(default_factory=OrderedDict)
    seen: "OrderedDict[str, None]" = field(default_factory=OrderedDict)
    # The bot token that drew STALE_SESSION_CODE from getupdates. A new
    # QR login issues a new token, which clears the condition by itself.
    stale_token: str = ""

    def peer(self, user_id: str) -> Peer:
        return self.peers.setdefault(user_id, Peer())

    def remember_seen(self, message_id: str) -> bool:
        """True when ``message_id`` is new (and records it)."""
        if message_id in self.seen:
            return False
        self.seen[message_id] = None
        while len(self.seen) > SEEN_IDS_SIZE:
            self.seen.popitem(last=False)
        return True

    def log_message(self, record: Dict[str, Any]) -> None:
        self.messages[record["message_id"]] = record
        self.messages.move_to_end(record["message_id"])
        while len(self.messages) > MESSAGE_LOG_SIZE:
            self.messages.popitem(last=False)

    def store_media(self, media_id: str, ref: Dict[str, Any]) -> None:
        self.media[media_id] = ref
        while len(self.media) > MEDIA_REF_SIZE:
            self.media.popitem(last=False)

    # Restart-safe part, carried in the listener cursor.
    def export_peers(self) -> Dict[str, Dict[str, Any]]:
        return {
            uid: {
                "context_token": p.context_token,
                "last_inbound_at": p.last_inbound_at,
            }
            for uid, p in self.peers.items()
            if p.context_token
        }

    def import_peers(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        for uid, entry in data.items():
            if not isinstance(uid, str) or not isinstance(entry, dict):
                continue
            token = entry.get("context_token")
            if not isinstance(token, str) or not token:
                continue
            peer = self.peer(uid)
            if peer.context_token:
                continue  # live state beats the persisted copy
            peer.context_token = token
            at = entry.get("last_inbound_at")
            peer.last_inbound_at = float(at) if isinstance(at, (int, float)) else 0.0


_STATES: Dict[str, AccountState] = {}


def account_state(identity: str) -> AccountState:
    return _STATES.setdefault(identity, AccountState())


def forget_account(identity: str) -> None:
    """Drop an account's state (on disconnect)."""
    _STATES.pop(identity, None)


# ════════════════════════════════════════════════════════════════════════
# Inbound message parsing (used by the listener)
# ════════════════════════════════════════════════════════════════════════


def item_text(item: Dict[str, Any]) -> str:
    """Readable text of one item: text, or a voice transcript."""
    item_type = item.get("type")
    if item_type == ITEM_TEXT:
        return str((item.get("text_item") or {}).get("text") or "")
    if item_type == ITEM_VOICE:
        return str((item.get("voice_item") or {}).get("text") or "")
    return ""


def quoted_text(item: Dict[str, Any]) -> str:
    """Summary of the message an item quotes (WeChat's reply-with-quote)."""
    ref = item.get("ref_msg")
    if not isinstance(ref, dict):
        return ""
    parts = []
    title = str(ref.get("title") or "").strip()
    if title:
        parts.append(title)
    inner = ref.get("message_item")
    if isinstance(inner, dict):
        body = item_text(inner)
        if body:
            parts.append(body)
    return " | ".join(parts)


def media_attachment(item: Dict[str, Any], media_id: str) -> Optional[Dict[str, Any]]:
    """Normalized attachment for one media item, or None for non-media."""
    item_type = item.get("type")
    kind = ATTACHMENT_KIND.get(item_type)
    if kind is None:
        return None
    attachment: Dict[str, Any] = {"kind": kind, "id": media_id}
    if item_type == ITEM_FILE:
        file_item = item.get("file_item") or {}
        name = str(file_item.get("file_name") or "")
        if name:
            attachment["name"] = name
            mime, _ = mimetypes.guess_type(name)
            if mime:
                attachment["mime"] = mime
        size = str(file_item.get("len") or "")
        if size.isdigit():
            attachment["size"] = int(size)
    else:
        attachment["mime"] = _DEFAULT_MIME[item_type]
    if item_type == ITEM_VOICE:
        voice = item.get("voice_item") or {}
        playtime = voice.get("playtime")
        if isinstance(playtime, int) and playtime > 0:
            attachment["extra"] = {"seconds": round(playtime / 1000)}
    return attachment


# ════════════════════════════════════════════════════════════════════════
# Client
# ════════════════════════════════════════════════════════════════════════


@register_client
class WeChatClient(BasePlatformClient):
    """The iLink bot API bound to one account (see ``provider.py``)."""

    spec = WECHAT
    PLATFORM_ID = WECHAT.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[WeChatCredential] = None
        self._identity: str = ""

    # ── credential plumbing ──────────────────────────────────────────────

    def has_credentials(self) -> bool:
        return self._cred is not None

    def _load(self) -> WeChatCredential:
        if self._cred is None:
            raise RuntimeError("WeChat client used before bind_credential()")
        return self._cred

    @property
    def identity(self) -> str:
        return self._identity

    @property
    def state(self) -> AccountState:
        return account_state(self._identity)

    @property
    def session_expired(self) -> bool:
        cred = self._load()
        return bool(cred.bot_token) and self.state.stale_token == cred.bot_token

    def mark_session_expired(self) -> None:
        self.state.stale_token = self._load().bot_token

    async def connect(self) -> None:
        self._load()
        self._connected = True

    # ── transport ────────────────────────────────────────────────────────

    async def _post(
        self,
        endpoint: str,
        payload: Dict[str, Any],
        action: str,
        timeout: float = API_TIMEOUT_SECONDS,
    ) -> Dict[str, Any]:
        cred = self._load()
        result = await arequest(
            "POST",
            api_url(cred.base_url, endpoint),
            headers=post_headers(cred.bot_token),
            json={**payload, "base_info": base_info()},
            expected=(200,),
            timeout=timeout,
        )
        return shape_business(result, action)

    def _resolve_peer(self, to_user_id: Optional[str]) -> str:
        target = (to_user_id or "").strip() or self._load().owner_user_id
        if not target:
            raise ValueError(
                "No WeChat recipient: pass to_user_id (this account has no owner on record)."
            )
        return target

    def _expired_error(self) -> Dict[str, Any]:
        return {
            "error": (
                "WeChat session expired. Reconnect WeChat in Settings by "
                "scanning a new QR code."
            ),
            "details": {"code": STALE_SESSION_CODE},
        }

    # ── inbound (listener) ───────────────────────────────────────────────

    async def get_updates(self, cursor: str, hold_seconds: float) -> Dict[str, Any]:
        """One long-poll. Returns the raw body; a client-side timeout is an
        empty batch with the cursor unchanged (normal long-poll control
        flow). HTTP failures come back as ``{error, details}``."""
        cred = self._load()
        result = await asyncio.to_thread(
            _long_poll_sync,
            api_url(cred.base_url, "ilink/bot/getupdates"),
            post_headers(cred.bot_token),
            {"get_updates_buf": cursor or "", "base_info": base_info()},
            # Leave the server room to answer at the end of its hold.
            hold_seconds + 10.0,
        )
        if "error" in result:
            return result
        body = result.get("result")
        if body is None:
            return {"ret": 0, "msgs": [], "get_updates_buf": cursor}
        return body

    async def notify_start(self) -> None:
        """Tell the backend this client is online (best-effort)."""
        res = await self._post("ilink/bot/msg/notifystart", {}, "notifystart", 10.0)
        if "error" in res:
            logger.info(f"[WECHAT] notifystart: {res['error']}")

    async def notify_stop(self) -> None:
        res = await self._post("ilink/bot/msg/notifystop", {}, "notifystop", 10.0)
        if "error" in res:
            logger.info(f"[WECHAT] notifystop: {res['error']}")

    # ── sending ──────────────────────────────────────────────────────────

    def _message_body(
        self, to_user_id: str, item: Dict[str, Any], token: str
    ) -> Dict[str, Any]:
        msg: Dict[str, Any] = {
            "from_user_id": "",
            "to_user_id": to_user_id,
            "client_id": f"craftos-wechat:{int(_now() * 1000)}-{secrets.token_hex(4)}",
            "message_type": MESSAGE_TYPE_BOT,
            "message_state": MESSAGE_STATE_FINISH,
            "item_list": [item],
        }
        if token:
            msg["context_token"] = token
        return {"msg": msg}

    async def _send_item(self, to_user_id: str, item: Dict[str, Any]) -> Dict[str, Any]:
        """Send one item, echoing the conversation's context token. A stale
        token (STALE_SESSION_CODE) is retried once without it, as the
        official clients do; the server accepts tokenless sends as a
        degraded mode."""
        peer = self.state.peer(to_user_id)
        token = peer.context_token
        res = await self._post(
            "ilink/bot/sendmessage", self._message_body(to_user_id, item, token), "send"
        )
        if token and error_code(res) == STALE_SESSION_CODE:
            peer.context_token = ""
            res = await self._post(
                "ilink/bot/sendmessage",
                self._message_body(to_user_id, item, ""),
                "send",
            )
        return res

    def _log_outbound(
        self, to_user_id: str, message_id: str, text: str, kind: str = ""
    ) -> None:
        self.state.log_message(
            {
                "message_id": message_id,
                "direction": "out",
                "user_id": to_user_id,
                "text": text,
                "attachments": [{"kind": kind}] if kind else [],
                "at": _iso(_now()),
            }
        )

    @staticmethod
    def _split_text(text: str, limit: int = TEXT_CHUNK_LIMIT) -> List[str]:
        """Cut long text at paragraph, then line, then word boundaries."""
        chunks: List[str] = []
        rest = text
        while len(rest) > limit:
            head = rest[:limit]
            cut = max(head.rfind("\n\n"), head.rfind("\n"))
            if cut < limit // 2:
                cut = head.rfind(" ")
            if cut < limit // 2:
                cut = limit
            chunks.append(rest[:cut].rstrip())
            rest = rest[cut:].lstrip("\n ")
        if rest.strip():
            chunks.append(rest)
        return chunks

    async def send_text(
        self, text: str, to_user_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Send text (split into several messages past the chunk limit)."""
        if self.session_expired:
            return self._expired_error()
        if not (text or "").strip():
            return {"error": "text is empty"}
        target = self._resolve_peer(to_user_id)
        sent: List[str] = []
        for chunk in self._split_text(text):
            res = await self._send_item(
                target, {"type": ITEM_TEXT, "text_item": {"text": chunk}}
            )
            if "error" in res:
                if sent:
                    res = {
                        **res,
                        "error": f"{res['error']} (after {len(sent)} of the message parts were sent)",
                    }
                return res
            message_id = str((res.get("result") or {}).get("message_id") or "")
            sent.append(message_id)
            self._log_outbound(
                target, message_id or f"out-{secrets.token_hex(4)}", chunk
            )
        return {
            "ok": True,
            "result": {"to_user_id": target, "message_ids": sent, "parts": len(sent)},
        }

    async def send_message(self, recipient: str, text: str, **kwargs) -> Dict[str, Any]:
        return await self.send_text(text, to_user_id=recipient or None)

    async def _upload(
        self, data: bytes, media_type: int, to_user_id: str
    ) -> Dict[str, Any]:
        """Encrypt + upload one file; returns the CDN media reference."""
        aes_key = secrets.token_bytes(16)
        filekey = secrets.token_hex(16)
        res = await self._post(
            "ilink/bot/getuploadurl",
            {
                "filekey": filekey,
                "media_type": media_type,
                "to_user_id": to_user_id,
                "rawsize": len(data),
                "rawfilemd5": hashlib.md5(data).hexdigest(),
                "filesize": padded_size(len(data)),
                "no_need_thumb": True,
                "aeskey": aes_key.hex(),
            },
            "upload",
        )
        if "error" in res:
            raise RuntimeError(res["error"])
        body = res["result"]
        full_url = str(body.get("upload_full_url") or "").strip()
        upload_param = str(body.get("upload_param") or "")
        if full_url:
            url = full_url
        elif upload_param:
            url = (
                f"{CDN_BASE_URL}/upload?encrypted_query_param={_js_encode(upload_param)}"
                f"&filekey={_js_encode(filekey)}"
            )
        else:
            raise RuntimeError("WeChat returned no upload URL")
        ciphertext = aes_ecb_encrypt(data, aes_key)
        download_param = await asyncio.to_thread(_cdn_upload_sync, url, ciphertext)
        return {
            "media": {
                "encrypt_query_param": download_param,
                # The official senders base64 the hex form of the key.
                "aes_key": base64.b64encode(aes_key.hex().encode("ascii")).decode(
                    "ascii"
                ),
                "encrypt_type": 1,
            },
            "cipher_size": len(ciphertext),
            "size": len(data),
        }

    async def send_file(
        self,
        file_path: str,
        caption: str = "",
        to_user_id: Optional[str] = None,
        send_as: str = "auto",
    ) -> Dict[str, Any]:
        """Send a local file. ``auto`` sends images and videos as native
        photos/videos and everything else as a file attachment; ``file``
        always sends an attachment."""
        if self.session_expired:
            return self._expired_error()
        if send_as not in ("auto", "file"):
            return {"error": "send_as must be 'auto' or 'file'"}
        path = Path(file_path).expanduser()
        if not path.is_file():
            return {"error": f"File not found: {file_path}"}
        size = path.stat().st_size
        if size == 0:
            return {"error": f"File is empty: {file_path}"}
        if size > MEDIA_MAX_BYTES:
            return {
                "error": f"File is larger than {MEDIA_MAX_BYTES // (1024 * 1024)} MB: {file_path}"
            }
        target = self._resolve_peer(to_user_id)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if send_as == "auto" and mime.startswith("image/"):
            media_type, kind = UPLOAD_IMAGE, "photo"
        elif send_as == "auto" and mime.startswith("video/"):
            media_type, kind = UPLOAD_VIDEO, "video"
        else:
            media_type, kind = UPLOAD_FILE, "document"

        data = await asyncio.to_thread(path.read_bytes)
        try:
            uploaded = await self._upload(data, media_type, target)
        except Exception as e:
            return {"error": f"WeChat upload failed: {e}"}

        if caption.strip():
            res = await self.send_text(caption, to_user_id=target)
            if "error" in res:
                return res
        if media_type == UPLOAD_IMAGE:
            item = {
                "type": ITEM_IMAGE,
                "image_item": {
                    "media": uploaded["media"],
                    "mid_size": uploaded["cipher_size"],
                },
            }
        elif media_type == UPLOAD_VIDEO:
            item = {
                "type": ITEM_VIDEO,
                "video_item": {
                    "media": uploaded["media"],
                    "video_size": uploaded["cipher_size"],
                },
            }
        else:
            item = {
                "type": ITEM_FILE,
                "file_item": {
                    "media": uploaded["media"],
                    "file_name": path.name,
                    "len": str(uploaded["size"]),
                },
            }
        res = await self._send_item(target, item)
        if "error" in res:
            return res
        message_id = str((res.get("result") or {}).get("message_id") or "")
        self._log_outbound(
            target, message_id or f"out-{secrets.token_hex(4)}", path.name, kind
        )
        return {
            "ok": True,
            "result": {
                "to_user_id": target,
                "message_id": message_id,
                "sent_as": kind,
                "file_name": path.name,
                "size": size,
            },
        }

    async def set_typing(
        self, typing: bool = True, to_user_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Show (or clear) "typing…" in the user's WeChat chat."""
        if self.session_expired:
            return self._expired_error()
        target = self._resolve_peer(to_user_id)
        peer = self.state.peer(target)
        if not peer.typing_ticket:
            payload: Dict[str, Any] = {"ilink_user_id": target}
            if peer.context_token:
                payload["context_token"] = peer.context_token
            res = await self._post("ilink/bot/getconfig", payload, "getconfig", 10.0)
            if "error" in res:
                return res
            peer.typing_ticket = str(res["result"].get("typing_ticket") or "")
            if not peer.typing_ticket:
                return {"error": "WeChat returned no typing ticket for this chat"}
        res = await self._post(
            "ilink/bot/sendtyping",
            {
                "ilink_user_id": target,
                "typing_ticket": peer.typing_ticket,
                "status": TYPING_ON if typing else TYPING_OFF,
            },
            "sendtyping",
            10.0,
        )
        if "error" in res:
            peer.typing_ticket = ""  # fetch a fresh ticket next time
            return res
        return {"ok": True, "result": {"to_user_id": target, "typing": bool(typing)}}

    # ── media download ───────────────────────────────────────────────────

    async def download_media(self, media_id: str, save_dir: str) -> Dict[str, Any]:
        """Fetch + decrypt a received photo, voice note, video, or file."""
        ref = self.state.media.get(media_id)
        if ref is None:
            return {
                "error": (
                    f"Unknown WeChat media id {media_id!r}. Media references "
                    "are kept for recent messages received since CraftBot "
                    "started; ask the user to send the file again."
                )
            }
        item = ref["item"]
        item_type = item.get("type")
        body = (
            item.get(
                {
                    ITEM_IMAGE: "image_item",
                    ITEM_VOICE: "voice_item",
                    ITEM_FILE: "file_item",
                    ITEM_VIDEO: "video_item",
                }[item_type]
            )
            or {}
        )
        media = body.get("media") or {}
        full_url = str(media.get("full_url") or "").strip()
        query = str(media.get("encrypt_query_param") or "")
        if not full_url and not query:
            return {"error": "This WeChat message carries no downloadable media."}
        url = (
            full_url
            or f"{CDN_BASE_URL}/download?encrypted_query_param={_js_encode(query)}"
        )

        # Images may carry the key as hex on the item itself (preferred);
        # unencrypted images carry no key at all.
        key: Optional[bytes] = None
        try:
            if item_type == ITEM_IMAGE and body.get("aeskey"):
                key = bytes.fromhex(str(body["aeskey"]))
            elif media.get("aes_key"):
                key = parse_aes_key(str(media["aes_key"]))
        except ValueError as e:
            return {"error": f"Bad WeChat media key: {e}"}
        if key is None and item_type != ITEM_IMAGE:
            return {"error": "This WeChat media has no decryption key."}

        try:
            raw = await asyncio.to_thread(_cdn_download_sync, url)
            data = aes_ecb_decrypt(raw, key) if key else raw
        except Exception as e:
            return {"error": f"WeChat media download failed: {e}"}

        mime = ref.get("mime") or "application/octet-stream"
        name = ref.get("name") or (
            f"wechat-{media_id.replace(':', '-')}"
            f"{_DEFAULT_SUFFIX.get(mime) or mimetypes.guess_extension(mime) or ''}"
        )
        if not (save_dir or "").strip():
            return {"error": "save_dir is required"}
        folder = Path(save_dir).expanduser()
        target = folder / Path(name).name
        try:
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
            if target.exists():
                target = folder / f"{target.stem}-{secrets.token_hex(3)}{target.suffix}"
            await asyncio.to_thread(target.write_bytes, data)
        except OSError as e:
            return {"error": f"Could not save WeChat media: {e}"}
        result: Dict[str, Any] = {
            "path": str(target),
            "name": target.name,
            "mime": mime,
            "size": len(data),
        }
        if item_type == ITEM_VOICE:
            result["note"] = (
                "WeChat voice notes are SILK audio. If the user's words are "
                "needed, use the transcript in the message text when present."
            )
        return {"ok": True, "result": result}

    # ── local reads (message log, contacts, account) ────────────────────

    def list_messages(
        self, limit: int = 20, user_id: Optional[str] = None
    ) -> Dict[str, Any]:
        limit = max(1, min(int(limit or 20), MESSAGE_LOG_SIZE))
        rows = [
            r
            for r in self.state.messages.values()
            if not user_id or r.get("user_id") == user_id
        ]
        rows = rows[-limit:]
        return {
            "ok": True,
            "result": {
                "messages": [
                    {**r, "text": (r.get("text") or "")[:500]} for r in reversed(rows)
                ],
                "count": len(rows),
                "note": (
                    "Messages received or sent since CraftBot started; WeChat "
                    "offers no history API. Texts are shortened to 500 "
                    "characters here; get_wechat_message returns one in full."
                ),
            },
        }

    def get_message(self, message_id: str) -> Dict[str, Any]:
        record = self.state.messages.get(str(message_id))
        if record is None:
            return {
                "error": (
                    f"No WeChat message {message_id!r} in this session's log "
                    "(it keeps the latest messages since CraftBot started)."
                )
            }
        return {"ok": True, "result": dict(record)}

    def _reply_window(self, peer: Peer) -> Dict[str, Any]:
        if not peer.last_inbound_at:
            return {"last_message_at": "", "hours_since_last_message": None}
        hours = round((_now() - peer.last_inbound_at) / 3600, 1)
        return {
            "last_message_at": _iso(peer.last_inbound_at),
            "hours_since_last_message": hours,
        }

    def list_contacts(self) -> Dict[str, Any]:
        owner = self._load().owner_user_id
        contacts = []
        for user_id, peer in self.state.peers.items():
            contacts.append(
                {
                    "user_id": user_id,
                    "is_owner": user_id == owner,
                    "has_reply_context": bool(peer.context_token),
                    **self._reply_window(peer),
                }
            )
        if owner and owner not in self.state.peers:
            contacts.append(
                {
                    "user_id": owner,
                    "is_owner": True,
                    "has_reply_context": False,
                    "last_message_at": "",
                    "hours_since_last_message": None,
                }
            )
        contacts.sort(key=lambda c: c["last_message_at"], reverse=True)
        return {"ok": True, "result": {"contacts": contacts, "count": len(contacts)}}

    def get_account_info(self) -> Dict[str, Any]:
        cred = self._load()
        owner_peer = self.state.peers.get(cred.owner_user_id, Peer())
        return {
            "ok": True,
            "result": {
                "bot_id": cred.bot_id,
                "owner_user_id": cred.owner_user_id,
                "api_base_url": cred.base_url,
                "session": "expired" if self.session_expired else "active",
                "owner_has_reply_context": bool(owner_peer.context_token),
                **{f"owner_{k}": v for k, v in self._reply_window(owner_peer).items()},
            },
        }


def parse_inbound(
    state: AccountState, message: Dict[str, Any]
) -> Optional[Tuple[str, str, List[Dict[str, Any]], Dict[str, Any]]]:
    """Record one ``getupdates`` message into ``state``.

    Returns ``(sender_id, text, attachments, record)`` for a new user
    message, or None for bot echoes, duplicates, and empty messages. The
    sender's context token is updated even for messages that carry no
    content (it is what keeps the reply path open).
    """
    if message.get("message_type") == MESSAGE_TYPE_BOT:
        return None
    sender = str(message.get("from_user_id") or "").strip()
    if not sender:
        return None
    items = [i for i in (message.get("item_list") or []) if isinstance(i, dict)]
    message_id = str(message.get("message_id") or "").strip()
    if not message_id:
        message_id = next((str(i.get("msg_id")) for i in items if i.get("msg_id")), "")
    if not message_id:
        message_id = f"{sender}:{message.get('seq') or int(_now() * 1000)}"

    peer = state.peer(sender)
    token = str(message.get("context_token") or "")
    if token:
        peer.context_token = token
    peer.last_inbound_at = _now()

    if not state.remember_seen(message_id):
        return None

    texts: List[str] = []
    attachments: List[Dict[str, Any]] = []
    quote = ""
    for index, item in enumerate(items):
        quote = quote or quoted_text(item)
        text = item_text(item)
        if text:
            texts.append(text)
        media_id = f"{message_id}:{index}"
        attachment = media_attachment(item, media_id)
        if attachment is not None:
            attachments.append(attachment)
            state.store_media(
                media_id,
                {
                    "item": item,
                    "name": attachment.get("name", ""),
                    "mime": attachment.get("mime", ""),
                    "message_id": message_id,
                    "from_user_id": sender,
                },
            )
    text = "\n".join(texts)
    if quote:
        text = f"[Quoting: {quote}]\n{text}" if text else f"[Quoting: {quote}]"
    if not text and not attachments:
        return None

    created_ms = message.get("create_time_ms")
    at = (
        created_ms / 1000
        if isinstance(created_ms, (int, float)) and created_ms
        else _now()
    )
    record = {
        "message_id": message_id,
        "direction": "in",
        "user_id": sender,
        "text": text,
        "attachments": attachments,
        "at": _iso(at),
    }
    state.log_message(record)
    return sender, text, attachments, record
