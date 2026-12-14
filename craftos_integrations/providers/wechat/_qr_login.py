"""WeChat QR login: bind a WeChat ClawBot to this host.

Flow (protocol.md, "QR-code login"):

1. ``POST ilink/bot/get_bot_qrcode?bot_type=3`` → ``qrcode`` (the poll
   handle) and ``qrcode_img_content`` (what the QR image encodes).
2. Long-poll ``GET ilink/bot/get_qrcode_status?qrcode=…`` until the user
   scans and confirms in WeChat. Along the way the phone may show a number
   the user must type here (``need_verifycode``); it goes back on the next
   poll as ``verify_code``.
3. ``confirmed`` carries the credential: ``bot_token``, ``ilink_bot_id``,
   ``baseurl`` and ``ilink_user_id`` (the WeChat user who scanned).

The public functions follow the same contract as the WhatsApp QR session
(``start`` / ``status`` / ``cancel``), so the host drives both through one
path. A background task runs the long-poll; ``status`` only reads state.
On ``connected`` the status carries ``identity`` + ``credential`` for the
host to store: this package never writes accounts itself.
"""

from __future__ import annotations

import asyncio
import base64
import io
import time
import uuid
from typing import Any, Dict, Optional
from urllib.parse import quote

import httpx

from ...logger import get_logger
from .client import ILINK_BASE_URL, app_headers, post_headers

logger = get_logger(__name__)

BOT_TYPE = "3"
STATUS_HOLD_SECONDS = 35.0
# Overall time a login may take, and how many fresh QR codes it may use.
LOGIN_DEADLINE_SECONDS = 480.0
MAX_QR_CODES = 3
# A flow nobody has polled for this long was abandoned (modal closed).
ABANDON_SECONDS = 90.0
# Finished flows stay readable for late pollers this long.
KEEP_FINISHED_SECONDS = 300.0

# Server statuses (protocol.md, "Poll bind status and the PIN").
_NEEDS_CODE = {"need_verifycode", "confirmed_but_need_verifycode"}

# Host-facing states (the WhatsApp QR contract plus ``code_required``).
QR_READY = "qr_ready"
SCANNED = "scanned"
CODE_REQUIRED = "code_required"
CONNECTED = "connected"
TIMEOUT = "timeout"
CANCELLED = "cancelled"
ERROR = "error"
_TERMINAL = {CONNECTED, TIMEOUT, CANCELLED, ERROR}


def _qr_data_url(content: str) -> str:
    import qrcode

    qr = qrcode.QRCode(border=1)
    qr.add_data(content)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _fetch_qr_sync() -> Dict[str, str]:
    r = httpx.post(
        f"{ILINK_BASE_URL}/ilink/bot/get_bot_qrcode?bot_type={BOT_TYPE}",
        headers=post_headers(),
        json={"local_token_list": []},
        timeout=15.0,
    )
    r.raise_for_status()
    data = r.json()
    qrcode_value = str(data.get("qrcode") or "")
    content = str(data.get("qrcode_img_content") or "")
    if not qrcode_value or not content:
        raise RuntimeError("WeChat returned no QR code")
    return {"qrcode": qrcode_value, "content": content}


def _poll_status_sync(base_url: str, qrcode_value: str, code: str) -> Dict[str, Any]:
    """One status hold. Timeouts and network errors read as ``wait`` (the
    official client does the same and keeps polling)."""
    url = (
        f"{base_url}/ilink/bot/get_qrcode_status?qrcode={quote(qrcode_value, safe='')}"
    )
    if code:
        url += f"&verify_code={quote(code, safe='')}"
    try:
        r = httpx.get(url, headers=app_headers(), timeout=STATUS_HOLD_SECONDS)
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {"status": "wait"}
    except Exception as e:
        logger.debug(f"[WECHAT-QR] status poll: {e}")
        return {"status": "wait"}


class _QrFlow:
    def __init__(self) -> None:
        self.session_id = uuid.uuid4().hex
        self.state = "starting"
        self.message = ""
        self.qr_code = ""  # data URL
        self.qrcode_value = ""
        self.base_url = ILINK_BASE_URL
        self.codes_used = 0
        self.pending_code = ""
        self.code_rejected = False
        self.code_event = asyncio.Event()
        self.result: Optional[Dict[str, Any]] = None
        self.started = time.time()
        self.last_poll = time.time()
        self.finished_at = 0.0
        self.task: Optional[asyncio.Task] = None

    # ── host-facing snapshot ─────────────────────────────────────────────

    def snapshot(self) -> Dict[str, Any]:
        if self.state == CONNECTED and self.result:
            return dict(self.result)
        if self.state in _TERMINAL:
            return {
                "success": False,
                "status": self.state,
                "connected": False,
                "message": self.message,
            }
        out: Dict[str, Any] = {
            "success": True,
            "session_id": self.session_id,
            "status": self.state,
            "connected": False,
            "message": self.message,
        }
        if self.state == QR_READY:
            out["qr_code"] = self.qr_code
        if self.state == CODE_REQUIRED:
            out["code_rejected"] = self.code_rejected
        return out

    def _finish(self, state: str, message: str) -> None:
        self.state = state
        self.message = message
        self.finished_at = time.time()

    # ── the poll loop ────────────────────────────────────────────────────

    async def _new_qr(self) -> None:
        fetched = await asyncio.to_thread(_fetch_qr_sync)
        self.qrcode_value = fetched["qrcode"]
        self.qr_code = await asyncio.to_thread(_qr_data_url, fetched["content"])
        self.codes_used += 1
        self.base_url = ILINK_BASE_URL
        self.pending_code = ""
        self.code_rejected = False
        self.state = QR_READY
        self.message = (
            "Scan the QR code with WeChat on your phone. This needs a WeChat "
            "account registered with a mainland China (+86) phone number."
        )

    async def begin(self) -> Dict[str, Any]:
        try:
            await self._new_qr()
        except Exception as e:
            self._finish(ERROR, f"Could not get a WeChat QR code: {e}")
            return self.snapshot()
        self.task = asyncio.create_task(
            self._run(), name=f"wechat-qr:{self.session_id}"
        )
        return {**self.snapshot(), "success": True}

    async def _refresh_or_stop(self, reason: str) -> bool:
        if self.codes_used >= MAX_QR_CODES:
            self._finish(TIMEOUT, f"{reason} Start a new connection attempt.")
            return False
        try:
            await self._new_qr()
        except Exception as e:
            self._finish(ERROR, f"Could not refresh the WeChat QR code: {e}")
            return False
        return True

    async def _run(self) -> None:
        deadline = self.started + LOGIN_DEADLINE_SECONDS
        try:
            while self.state not in _TERMINAL:
                now = time.time()
                if now > deadline:
                    self._finish(
                        TIMEOUT,
                        "The WeChat login timed out. Start a new connection attempt.",
                    )
                    return
                if now - self.last_poll > ABANDON_SECONDS:
                    self._finish(CANCELLED, "Session cancelled.")
                    return
                if self.state == CODE_REQUIRED and not self.pending_code:
                    # Wait for the user to type the number from the phone.
                    self.code_event.clear()
                    try:
                        await asyncio.wait_for(self.code_event.wait(), timeout=5.0)
                    except asyncio.TimeoutError:
                        pass
                    continue

                code = self.pending_code
                data = await asyncio.to_thread(
                    _poll_status_sync, self.base_url, self.qrcode_value, code
                )
                if self.state in _TERMINAL:
                    return  # cancelled while the hold was open
                status = str(data.get("status") or "wait")
                if status in _NEEDS_CODE:
                    mismatch = bool(code)
                    self.pending_code = ""
                    self.code_rejected = mismatch
                    self.state = CODE_REQUIRED
                    self.message = (
                        "That number did not match. Enter the number shown in WeChat again."
                        if mismatch
                        else "Enter the number shown in WeChat on your phone."
                    )
                    continue
                if status == "wait":
                    continue
                if status == "scaned":
                    self.pending_code = ""
                    self.state = SCANNED
                    self.message = (
                        "QR scanned. Confirm the connection in WeChat on your phone."
                    )
                    continue
                if status == "scaned_but_redirect":
                    host = str(data.get("redirect_host") or "").strip()
                    if host:
                        self.base_url = f"https://{host}"
                    self.state = SCANNED
                    self.message = (
                        "QR scanned. Confirm the connection in WeChat on your phone."
                    )
                    continue
                if status == "expired":
                    if not await self._refresh_or_stop(
                        "The QR code expired several times."
                    ):
                        return
                    continue
                if status == "verify_code_blocked":
                    if not await self._refresh_or_stop(
                        "Too many wrong numbers were entered."
                    ):
                        return
                    self.message = (
                        "Too many wrong numbers. Scan the new QR code to try again."
                    )
                    continue
                if status == "binded_redirect":
                    self._finish(ERROR, "This WeChat bot is already connected.")
                    return
                if status == "confirmed":
                    self._confirm(data)
                    return
                logger.info(f"[WECHAT-QR] unhandled status {status!r}; polling on")
        except asyncio.CancelledError:
            if self.state not in _TERMINAL:
                self._finish(CANCELLED, "Session cancelled.")
            raise
        except Exception as e:
            logger.error(f"[WECHAT-QR] login flow failed: {e}")
            self._finish(ERROR, f"WeChat login failed: {e}")

    def _confirm(self, data: Dict[str, Any]) -> None:
        bot_id = str(data.get("ilink_bot_id") or "").strip()
        token = str(data.get("bot_token") or "").strip()
        if not bot_id or not token:
            self._finish(
                ERROR, "WeChat confirmed the login but sent no bot credentials."
            )
            return
        base_url = str(data.get("baseurl") or "").strip().rstrip("/") or self.base_url
        credential = {
            "bot_token": token,
            "bot_id": bot_id,
            "owner_user_id": str(data.get("ilink_user_id") or "").strip(),
            "base_url": base_url,
        }
        self.state = CONNECTED
        self.finished_at = time.time()
        self.message = "WeChat connected."
        self.result = {
            "success": True,
            "status": CONNECTED,
            "connected": True,
            "identity": bot_id.lower(),
            "credential": credential,
            "message": "WeChat connected.",
        }

    async def cancel(self) -> None:
        if self.state not in _TERMINAL:
            self._finish(CANCELLED, "Session cancelled.")
        task = self.task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass


_FLOWS: Dict[str, _QrFlow] = {}


def _purge() -> None:
    now = time.time()
    for sid, flow in list(_FLOWS.items()):
        if flow.state in _TERMINAL and now - flow.finished_at > KEEP_FINISHED_SECONDS:
            _FLOWS.pop(sid, None)


def _active() -> Optional[_QrFlow]:
    for flow in _FLOWS.values():
        if flow.state not in _TERMINAL:
            return flow
    return None


async def start_qr_session(force: bool = False) -> Dict[str, Any]:
    """Start a QR login. Without ``force`` an in-progress login is reused
    (a second tab sees the same QR); ``force`` replaces it."""
    _purge()
    current = _active()
    if current is not None:
        if not force:
            current.last_poll = time.time()
            return {**current.snapshot(), "session_id": current.session_id}
        await current.cancel()
    flow = _QrFlow()
    _FLOWS[flow.session_id] = flow
    return await flow.begin()


async def check_qr_session_status(session_id: str) -> Dict[str, Any]:
    flow = _FLOWS.get(session_id)
    if flow is None:
        return {
            "success": False,
            "status": TIMEOUT,
            "connected": False,
            "message": "This WeChat login is no longer active. Start a new connection attempt.",
        }
    flow.last_poll = time.time()
    return flow.snapshot()


async def cancel_qr_session(session_id: str) -> Dict[str, Any]:
    flow = _FLOWS.get(session_id)
    if flow is not None:
        await flow.cancel()
    return {"success": True, "message": "Session cancelled."}


async def submit_qr_verify_code(session_id: str, code: str) -> Dict[str, Any]:
    """Pass the number WeChat shows on the phone to the waiting login."""
    flow = _FLOWS.get(session_id)
    if flow is None or flow.state in _TERMINAL:
        return await check_qr_session_status(session_id)
    digits = (code or "").strip()
    if not digits.isdigit():
        return {**flow.snapshot(), "message": "Enter the digits shown in WeChat."}
    flow.last_poll = time.time()
    flow.pending_code = digits
    flow.state = SCANNED
    flow.message = "Checking the number…"
    flow.code_event.set()
    return flow.snapshot()
