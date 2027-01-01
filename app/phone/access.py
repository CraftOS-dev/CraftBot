"""Phone access: opens CraftBot to the user's phones and notifies them.

While it is on, a relay (relay.py) listens on this computer and an https
address leads to it: a cloudflared tunnel, whose address is new after every
start, or an address the user set up. The interface a phone gets is
CraftBot's own.

A notification goes out for what waits for the user: an answer, a question,
an error, a request for approval. It is held back while someone uses
CraftBot, because they see it there, and sent when they stop without having
seen it. Who minimises CraftBot has stopped.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, Optional, Set
from urllib.parse import urlsplit

from app.agent_app.sharing import TunnelChannel
from app.i18n import tui
from app.logger import logger
from app.phone import push
from app.phone.apps import PhoneApps
from app.phone.devices import DeviceStore
from app.phone.relay import PhoneRelay

#: Tried in order for the relay, then any free port. One that worked is kept,
#: so an address the user set up keeps leading here.
_PORTS = range(7931, 7941)

_WATCH_S = 20
#: A tunnel that has no connection at this many looks in a row gets replaced:
#: Cloudflare may forget it while the computer sleeps.
_LOST_LOOKS = 9
_RETRY_S = (5, 300)

#: Someone uses CraftBot when their last input is not older than this.
_ACTIVE_S = 60
_FIRST_LOOK_S = 4
_LOOK_S = 2
_CHAT_TTL_S = 24 * 3600
_PREVIEW_CHARS = 180

OFF, STARTING, ON, FAILED = "off", "starting", "on", "error"


class PhoneError(ValueError):
    """What the user asked for is not possible; the message is for them."""


def preview(text: str) -> str:
    """A message as one plain line: without its code and tables, unless it
    has nothing else."""

    def plain(part: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[`*_#>~|\[\]]", " ", part)).strip()

    prose = re.sub(r"```[\s\S]*?(?:```|$)", " ", text)
    prose = re.sub(r"^\s*\|.*$", " ", prose, flags=re.MULTILINE)
    text = plain(prose) or plain(text)
    return text if len(text) <= _PREVIEW_CHARS else text[: _PREVIEW_CHARS - 1] + "…"


def own_address(text: str) -> str:
    """An https address the user typed, as its origin. "" stays empty."""
    text = text.strip()
    if not text:
        return ""
    parts = urlsplit(text if "://" in text else f"https://{text}")
    try:
        valid = parts.scheme == "https" and parts.hostname and parts.port != 0
    except ValueError:
        valid = False
    if not valid or parts.username or parts.path not in ("", "/") or parts.query:
        raise PhoneError(tui("phone_address_invalid"))
    return f"https://{parts.netloc.lower()}"


@dataclass
class _Note:
    """Something that waits for the user."""

    session_id: str
    title: str
    body: str
    tag: str
    ttl_s: float
    approval_id: str = ""
    at: float = field(default_factory=lambda: time.monotonic())


class PhoneAccess:
    def __init__(
        self,
        backend_port: int,
        *,
        changed: Callable[[], None],
        chat_title: Callable[[str], str],
        store: Optional[DeviceStore] = None,
        tunnel: Optional[TunnelChannel] = None,
    ) -> None:
        from app.config import PROJECT_ROOT

        self.store = store or DeviceStore(
            Path(PROJECT_ROOT) / ".credentials" / "phone_access.json"
        )
        self._upstream = f"http://127.0.0.1:{backend_port}"
        self._changed = changed
        self._chat_title = chat_title
        self._tunnel = tunnel or TunnelChannel(_end_process)
        #: The Agent Apps that phones have open.
        self.apps = PhoneApps(self._tunnel)
        # What the tunnel class needs to know of its owner: a name, and where
        # its log goes.
        self._project = SimpleNamespace(id="phone-access", path=str(PROJECT_ROOT))
        self._relay: Optional[PhoneRelay] = None
        self._run: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self.status = OFF

        self._active_at = float("-inf")
        #: What is in use (a window, a phone, an app) -> its last input.
        self._in_use: Dict[Any, float] = {}
        self._seen_at: Dict[str, float] = {}
        self._open_approvals: Set[str] = set()
        # A message can come twice (a draft, then the final text).
        self._notified: deque = deque(maxlen=200)
        self._tasks: Set[asyncio.Task] = set()

    # ── State ───────────────────────────────────────────────────────────

    @property
    def origin(self) -> str:
        return self._relay.origin if self._relay else ""

    def state(self) -> Dict[str, Any]:
        return {
            "enabled": self.store.enabled,
            "status": self.status,
            "url": self.origin,
            "ownAddress": self.store.address,
            "port": self.store.port,
            "devices": [
                {
                    "id": d.id,
                    "name": d.name,
                    "createdAt": d.created_at,
                    "seenAt": d.seen_at,
                    "notifications": d.subscription is not None,
                }
                for d in sorted(self.store.devices(), key=lambda d: d.created_at)
            ],
        }

    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self._changed()

    # ── On and off ──────────────────────────────────────────────────────

    def start(self) -> None:
        """Called once CraftBot's interface answers."""
        self._loop = asyncio.get_running_loop()
        if self.store.enabled:
            self._open()

    async def set_enabled(self, enabled: bool) -> None:
        if enabled == self.store.enabled:
            return
        self.store.configure(enabled=enabled)
        _audit("phone_access_on" if enabled else "phone_access_off")
        if enabled:
            self._open()
        else:
            await self._close()
        self._changed()

    async def set_address(self, text: str) -> None:
        """Use the user's own https address, or the automatic one (empty)."""
        address = own_address(text)
        if address == self.store.address:
            return
        self.store.configure(address=address)
        if self.store.enabled:
            await self._close()
            self._open()
        self._changed()

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await self._close()

    def _open(self) -> None:
        self._set_status(STARTING)
        self._run = asyncio.create_task(self._keep_open(), name="phone-access")

    async def _close(self) -> None:
        run, self._run = self._run, None
        if run is not None:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        await self.apps.close()
        await self._tunnel._disconnect(self._project)
        relay, self._relay = self._relay, None
        if relay is not None:
            relay.origin = ""
            await relay.stop()
        self.store.drop_code()
        self._set_status(OFF)

    async def _keep_open(self) -> None:
        """Hold the address open; open a new one when it is lost."""
        delay, longest = _RETRY_S
        while True:
            try:
                await self._connect()
                delay = _RETRY_S[0]
                self._set_status(ON)
                await self._until_lost()
                logger.warning("[PHONE] The tunnel was lost; opening a new one")
                self._set_status(STARTING)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"[PHONE] Phone access did not start: {exc!r}")
                self._set_status(FAILED)
            if self._relay is not None:
                self._relay.origin = ""
            await self._tunnel._disconnect(self._project)
            await asyncio.sleep(delay)
            delay = min(delay * 2, longest)

    async def _connect(self) -> None:
        if self._relay is None:
            ports = [self.store.port] if self.store.port else []
            relay = PhoneRelay(self, [*ports, *_PORTS, 0], self._upstream)
            try:
                port = await relay.start()
            except BaseException:
                await relay.stop()
                raise
            self._relay = relay
            if port != self.store.port:
                self.store.configure(port=port)
        relay = self._relay
        origin = self.store.address
        if not origin:
            origin = await self._tunnel._connect(self._project, relay.bound)
            if not await self._tunnel.answers(f"{origin}/phone/pair"):
                logger.warning("[PHONE] The new address does not answer yet")
        relay.origin = origin
        if origin != self.store.origin:
            await self._announce()
            self.store.configure(origin=origin)

    async def _until_lost(self) -> None:
        if self.store.address:
            await asyncio.Event().wait()  # until this is cancelled
        # Looks, not seconds: the time the computer slept does not count.
        misses = 0
        while misses < _LOST_LOOKS:
            await asyncio.sleep(_WATCH_S)
            if not self._tunnel.runs(self._project):
                return
            connected = await self._tunnel.connected(self._project)
            misses = 0 if connected else misses + 1

    async def _announce(self) -> None:
        """Tell every phone the new address. The phone keeps its page and its
        icon at the address it started with, and asks at the new one from
        there (sw.js)."""
        await asyncio.gather(
            *(
                self._send(
                    device_id,
                    {
                        "title": tui("phone_push_address_title"),
                        "body": tui("phone_push_address_body"),
                        "tag": "address",
                        "silent": True,
                    },
                    "/",
                    _CHAT_TTL_S,
                )
                for device_id in self.store.subscriptions()
            )
        )

    # ── Phones ──────────────────────────────────────────────────────────

    def new_code(self) -> Dict[str, Any]:
        """A code to connect a phone with, and the address that carries it."""
        import qrcode

        if self.status != ON:
            raise PhoneError(tui("phone_not_ready"))
        code = self.store.new_code()
        url = f"{self.origin}/phone/pair#{code.code}"
        qr = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
        qr.add_data(url)
        qr.make(fit=True)
        return {
            "code": f"{code.code[:4]}-{code.code[4:]}",
            "url": f"{self.origin}/phone/pair",
            "expiresAt": code.expires_at,
            # Rows of "0" and "1": each interface draws it its own way.
            "qr": ["".join("1" if dark else "0" for dark in row) for row in qr.modules],
        }

    def remove(self, device_id: str) -> None:
        """A phone may no longer open CraftBot; what it has open ends now."""
        device = self.store.remove(device_id)
        if device is None:
            return
        if self._relay is not None:
            self._relay.disconnect(device_id)
        self.apps.forget(device_id)
        _audit("phone_removed", name=device.name)
        self._changed()

    # Called from the relay's thread.

    def _on_loop(self, work: Callable[[], None]) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(work)

    def paired(self) -> None:
        _audit("phone_connected")
        self._on_loop(self._changed)

    def subscribed(self, device_id: str, subscription: push.Subscription) -> None:
        self.store.set_subscription(device_id, subscription)
        self._on_loop(self._changed)

    def send_test(self, device_id: str) -> None:
        note = {
            "title": tui("phone_push_test_title"),
            "body": tui("phone_notify_text"),
            "tag": "test",
        }
        self._on_loop(lambda: self._spawn(self._send(device_id, note, "/", 60)))

    # ── Notifications ───────────────────────────────────────────────────

    def can_ask(self) -> bool:
        """Whether a request for approval reaches a phone."""
        return self.status == ON and bool(self.store.subscriptions())

    def user_active(self, where: Any) -> None:
        """Someone just used CraftBot in ``where``: the connection of a
        window on this computer, of a phone or of another app."""
        self._active_at = self._in_use[where] = time.monotonic()

    def user_left(self, where: Any, idle_s: Optional[float] = None) -> None:
        """Nobody sees this window any more: it is minimised, covered or
        closed. Its last input was ``idle_s`` ago (None: as last reported)."""
        self._in_use.pop(where, None)
        if idle_s is not None:
            self._active_at = max(self._active_at, time.monotonic() - idle_s)

    def _is_active(self) -> bool:
        since = time.monotonic() - _ACTIVE_S
        return any(at > since for at in self._in_use.values())

    def observe(self, message: Dict[str, Any]) -> None:
        """See a message that goes to CraftBot's interfaces, and notify the
        phones when it waits for the user."""
        kind = message.get("type")
        data = message.get("data")
        if not isinstance(data, dict):
            return
        if kind == "session_seen":
            self._seen_at[str(data.get("sessionId"))] = time.monotonic()
        elif kind == "security_approval_resolved":
            self._open_approvals.discard(str(data.get("id")))
        elif kind in ("chat_message", "security_approval_request"):
            if not self.can_ask():
                return
            note = (
                self._chat_note(data)
                if kind == "chat_message"
                else self._approval_note(data)
            )
            if note is not None:
                self._spawn(self._deliver(note))

    def _chat_note(self, data: Dict[str, Any]) -> Optional[_Note]:
        message_id = data.get("messageId")
        body = preview(str(data.get("content") or ""))
        if (
            data.get("style") not in ("agent", "error")
            # Still being written, or a progress note while the run goes on.
            or data.get("streaming")
            or (data.get("continueWork") and not data.get("questions"))
            or not message_id
            or not body
            or message_id in self._notified
        ):
            return None
        self._notified.append(message_id)
        session_id = str(data.get("sessionId") or "main")
        return _Note(
            session_id, self._chat_title(session_id), body, session_id, _CHAT_TTL_S
        )

    def _approval_note(self, data: Dict[str, Any]) -> _Note:
        session_id = str(data.get("session_id") or "main")
        approval_id = str(data.get("id"))
        self._open_approvals.add(approval_id)
        action = data.get("action_display_name") or data.get("action_name") or ""
        return _Note(
            session_id,
            tui("phone_push_approval_title"),
            preview(f"{action} · {self._chat_title(session_id)}"),
            approval_id,
            max(0.0, float(data.get("expires_at") or 0) - time.time()),
            approval_id=approval_id,
        )

    def _is_settled(self, note: _Note) -> bool:
        """The user dealt with it, or saw it: a chat that is open in a window
        nobody is at counts as seen there, but not here."""
        if note.approval_id:
            return note.approval_id not in self._open_approvals
        return (
            self._seen_at.get(note.session_id, float("-inf")) >= note.at
            and self._active_at >= note.at
        )

    async def _deliver(self, note: _Note) -> None:
        await asyncio.sleep(_FIRST_LOOK_S)
        while self._is_active() and not self._is_settled(note):
            await asyncio.sleep(_LOOK_S)
        ttl_s = note.ttl_s - (time.monotonic() - note.at)
        if ttl_s <= 0 or self._is_settled(note):
            return
        path = "/" if note.session_id == "main" else f"/session/{note.session_id}"
        message = {"title": note.title, "body": note.body, "tag": note.tag}
        await asyncio.gather(
            *(
                self._send(device_id, message, path, ttl_s)
                for device_id in self.store.subscriptions()
            )
        )

    async def _send(
        self, device_id: str, message: Dict[str, Any], path: str, ttl_s: float
    ) -> None:
        subscription = self.store.subscriptions().get(device_id)
        if subscription is None or not self.origin:
            return
        message = {**message, "url": f"{self.origin}{path}", "home": self.origin}
        try:
            await push.send(
                subscription,
                message,
                self.store.sender_key,
                ttl_s=int(ttl_s),
            )
        except push.SubscriptionGone:
            logger.info("[PHONE] A phone turned its notifications off")
            self.store.set_subscription(device_id, None)
            self._changed()
        except push.PushError as exc:
            logger.warning(f"[PHONE] Notification not sent: {exc}")

    def _spawn(self, work) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


def _end_process(process) -> None:
    from app.process_ledger import kill_tree

    kill_tree(process.pid, grace=0)


def _audit(event: str, **fields: Any) -> None:
    from app.security import audit

    audit.record(event, **fields)
