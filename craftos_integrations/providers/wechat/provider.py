"""WeChat provider: personal WeChat through Tencent's iLink bot API.

One account = one WeChat ClawBot binding: the bot identity the QR scan
created (``<id>@im.bot``), owned by the WeChat user who scanned. Identity is
that bot id, lowercased. The credential (bot token, bot id, owner user id,
API host) comes from the QR login in ``_qr_login.py``, which the host drives
through the QR login methods below and stores itself (this package never
writes accounts).

Bot tokens do not rotate; an expired one (code -14) needs a new scan, so
``refresh()`` returns None and the listener pauses the account until the
credential changes.
"""

from __future__ import annotations

from dataclasses import fields
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ...contracts import OAuthSpec, Operation
from .._shared import read_guidance
from . import _qr_login
from .client import WeChatClient, WeChatCredential, forget_account
from .listener import WeChatListener
from .operations import build_operations

_CRED_FIELDS = {f.name for f in fields(WeChatCredential)}


class WeChatClientBinding:
    """Injects one account's credential. MRO puts this before the client:

    class BoundWeChatClient(WeChatClientBinding, WeChatClient): pass
    """

    _cred: Optional[WeChatCredential]
    _identity: str
    _persist: Callable[[Dict[str, Any]], None]

    def bind_credential(
        self, credential: Dict[str, Any], persist: Callable[[Dict[str, Any]], None]
    ) -> None:
        self._cred = WeChatCredential(
            **{k: v for k, v in credential.items() if k in _CRED_FIELDS}
        )
        self._identity = (self._cred.bot_id or "").strip().lower()
        self._persist = persist


class BoundWeChatClient(WeChatClientBinding, WeChatClient):
    """WeChatClient bound to one account's credential."""


class WeChatProvider:
    id = "wechat"
    family = None  # standalone: no cross-provider alias sharing
    display_name = "WeChat"
    # ----- UI metadata -----
    description = "Chat with your agent from WeChat (QR code)"
    auth_type = "interactive"
    icon = "wechat"
    fields: List[Dict[str, Any]] = []
    connect_help = [
        "Use a WeChat account registered with a mainland China (+86) phone "
        'number. WeChat refuses other accounts after the scan with "This '
        'account does not support using this feature"',
        "Update WeChat on your phone to version 8.0.70 or later",
        "Click Connect to show a QR code",
        "In WeChat, tap + and then Scan, and scan the code",
        "Confirm on your phone; if WeChat shows a number, type it here",
        "Your agent appears as a chat in WeChat: send it a message to start",
    ]
    supports_listening = True

    client_cls = BoundWeChatClient

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        """The bot id (``…@im.bot``), lowercased. None for junk shapes."""
        try:
            bot_id = credential.get("bot_id")
        except AttributeError:
            return None
        if isinstance(bot_id, str) and bot_id.strip():
            return bot_id.strip().lower()
        return None

    def oauth_spec(self) -> OAuthSpec:
        raise NotImplementedError("wechat uses QR login")

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return None  # bot tokens do not rotate; an expired one needs a new scan

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)

    def make_listener(
        self,
        client: Any,
        cursor: Optional[Dict[str, Any]],
        emit: Callable[[Dict[str, Any]], Awaitable[None]],
    ) -> WeChatListener:
        return WeChatListener(client, cursor, emit)

    # ----- QR login (see contracts.py, "QR login") -----

    async def start_qr_login(self, force: bool = False) -> Dict[str, Any]:
        return await _qr_login.start_qr_session(force=force)

    async def qr_login_status(self, session_id: str) -> Dict[str, Any]:
        return await _qr_login.check_qr_session_status(session_id)

    async def cancel_qr_login(self, session_id: str) -> Dict[str, Any]:
        return await _qr_login.cancel_qr_session(session_id)

    async def submit_qr_login_code(self, session_id: str, code: str) -> Dict[str, Any]:
        return await _qr_login.submit_qr_verify_code(session_id, code)

    async def teardown_account(self, identity: str) -> None:
        """Drop the account's in-memory state (reply tokens, media refs,
        message log) when it is disconnected."""
        forget_account((identity or "").strip().lower())
