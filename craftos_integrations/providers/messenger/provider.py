"""Facebook Messenger provider: your personal Messenger account.

One account = one Facebook account, identified by its numeric Facebook id.
Connect opens a Facebook sign-in window (``_signin.py``), driven through the
generic interactive-login methods below (the host stores the account when
the sign-in completes; this package never writes accounts). The credential
is the session cookies; there is no token to refresh, so ``refresh()``
returns None and a signed-out session pauses the listener until the person
connects again.

Messenger has no public API for personal accounts: this runs on the
unofficial ``fbchat-v2`` library. Facebook's terms do not allow automating
personal accounts, so an account can be restricted; INTEGRATION.md says
how to keep the risk low.
"""

from __future__ import annotations

import asyncio
from dataclasses import fields
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ...contracts import OAuthSpec, Operation
from .._shared import read_guidance
from . import _session, _signin
from .client import MessengerClient, MessengerConfig, MessengerCredential
from .listener import MessengerListener
from .operations import build_operations

_CRED_FIELDS = {f.name for f in fields(MessengerCredential)}


class MessengerClientBinding:
    """Injects one account's credential. MRO puts this before the client."""

    _cred: Optional[MessengerCredential]
    _persist: Callable[[Dict[str, Any]], None]

    def bind_credential(
        self, credential: Dict[str, Any], persist: Callable[[Dict[str, Any]], None]
    ) -> None:
        self._cred = MessengerCredential(
            **{k: v for k, v in credential.items() if k in _CRED_FIELDS}
        )
        self._persist = persist


class BoundMessengerClient(MessengerClientBinding, MessengerClient):
    """MessengerClient bound to one account's credential."""


class MessengerProvider:
    id = "messenger"
    family = None
    display_name = "Facebook Messenger"
    # ----- UI metadata -----
    description = "Read and send Messenger messages from your Facebook account"
    auth_type = "interactive"
    icon = "messenger"
    fields: List[Dict[str, Any]] = []
    connect_help = [
        "Click Connect: a Facebook sign-in window opens on this computer",
        "Sign in as usual, including any code Facebook asks for",
        "The window closes by itself and Messenger connects",
        "To talk to your agent from Messenger, message yourself: search your "
        "own name in Messenger and send a message",
        "Messenger has no official API for personal accounts. CraftBot signs "
        "in like a browser, which Facebook's terms do not allow, so use it "
        "for your own messaging at a personal pace",
    ]
    supports_listening = True
    # Hosts that cannot show the sign-in panel (the terminal UI) point here.
    settings_connect_hint = (
        "Facebook Messenger connects through a Facebook sign-in window. Open "
        "Settings → Integrations → Facebook Messenger and click Connect."
    )

    config_class = MessengerConfig
    config_fields = [
        {
            "key": "self_messages_only",
            "label": "Self-messages only",
            "type": "checkbox",
            "help": (
                "Only forward the messages you send to yourself. Messages from "
                "other people never reach the agent."
            ),
        },
    ]

    client_cls = BoundMessengerClient

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        """The Facebook id (digits). None for junk shapes."""
        try:
            user_id = str(credential.get("user_id") or "").strip()
        except AttributeError:
            return None
        return user_id if user_id.isdigit() else None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        try:
            name = str(credential.get("name") or "").strip()
        except AttributeError:
            return None
        return name or None

    def oauth_spec(self) -> OAuthSpec:
        raise NotImplementedError(
            "messenger connects through a Facebook sign-in window"
        )

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return None  # cookies do not rotate; a signed-out session needs a new sign-in

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)

    def make_listener(
        self,
        client: Any,
        cursor: Optional[Dict[str, Any]],
        emit: Callable[[Dict[str, Any]], Awaitable[None]],
    ) -> MessengerListener:
        return MessengerListener(client, cursor, emit)

    # ----- interactive login (contracts.py, "QR login"): a sign-in window -----

    async def start_qr_login(self, force: bool = False) -> Dict[str, Any]:
        return await asyncio.to_thread(_signin.start)

    async def qr_login_status(self, session_id: str) -> Dict[str, Any]:
        return _signin.status(session_id)

    async def cancel_qr_login(self, session_id: str) -> Dict[str, Any]:
        return _signin.cancel(session_id)

    async def teardown_account(self, identity: str) -> None:
        """Stop the account's connection and delete its device keys and log."""
        await asyncio.to_thread(_session.forget, (identity or "").strip())
