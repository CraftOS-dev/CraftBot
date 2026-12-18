"""Canva provider: one-click sign-in to Canva's hosted MCP server.

**Why this API.** Canva's hosted server at mcp.canva.com (see ``client.py``)
is Canva's supported way for an AI app to act as a person's own Canva
account: their designs, folders, uploads, comments, Brand Kits and
templates, within their own plan and AI allowance. It covers what the
Connect REST API does plus design generation and in-place editing, and
needs no Canva developer app per install.

**Auth decision (README "three questions").** Every install registers its
own OAuth client with Canva (dynamic client registration), and the grant
acts as the user's own account, so nothing is pooled: no shared key ships
and the button always works.

**Connect.** ``run_login``: reuse this install's registered client (or
register one), browser sign-in with PKCE and every Canva scope, then ask
Canva which account signed in (``get-logged-in-account-details``). A failed
code exchange drops the stored registration so the next attempt registers
afresh.

**Identity.** One account = one Canva user, keyed by Canva's user id,
lowercased. Canva's consent page signs in whoever is signed in to canva.com
in the browser, so there is no account chooser: to add a second account the
user signs out of canva.com first (see GUIDANCE.md).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...contracts import OAuthSpec, Operation
from ...credentials_store import load_credential, remove_credential, save_credential
from ...oauth_flow import REDIRECT_URI, OAuthFlow
from .._shared import read_guidance
from .client import (
    AUTHORIZE_URL,
    REGISTRATION_FILE,
    RESOURCE,
    SCOPES,
    TOKEN_URL,
    CanvaClient,
    CanvaCredential,
    CanvaRegistration,
    identity_from_account,
    register_client_sync,
    registration_tuple,
)
from .operations import build_operations


def _text(value: Any) -> str:
    return (
        "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    )


def _client_id() -> str:
    """This install's registered client id, registering one if needed."""
    reg = load_credential(REGISTRATION_FILE, CanvaRegistration)
    usable, client_id = registration_tuple(reg, REDIRECT_URI)
    if usable:
        return client_id
    data = register_client_sync(REDIRECT_URI)
    save_credential(
        REGISTRATION_FILE,
        CanvaRegistration(
            client_id=data["client_id"],
            redirect_uri=REDIRECT_URI,
            registered_at=time.time(),
        ),
    )
    return data["client_id"]


class CanvaProvider:
    id = "canva"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Canva"
    description = "Create, edit and export designs in your Canva account"
    auth_type = "oauth"
    icon = "canva"
    fields: List[Dict[str, Any]] = []
    connect_help = [
        "Click Sign in with Canva and approve access in your browser",
        "Works with Canva Free; resizing, Brand Kits, brand templates and autofill "
        "need Canva Pro or above",
        "To add another Canva account, sign out of canva.com in your browser "
        "first, then connect again",
    ]
    supports_listening = False

    client_cls = CanvaClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        user_id = _text(credential.get("user_id"))
        return user_id.lower() if user_id else None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        name = _text(credential.get("name"))
        return name[:60] if name else None

    def oauth_spec(self) -> OAuthSpec:
        return OAuthSpec(
            authorize_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            scopes=tuple(SCOPES.split()),
            extra_authorize_params={"resource": RESOURCE},
            has_chooser=False,  # signs in the browser's canva.com session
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
        holder: Dict[str, Any] = {}
        client = self.build_client(credential, holder.update)
        ok = await asyncio.to_thread(client._refresh_sync)
        return holder or None if ok else None

    # ----- connect -----

    async def run_login(self) -> Tuple[Optional[str], Optional[Dict[str, Any]], str]:
        try:
            client_id = await asyncio.to_thread(_client_id)
        except Exception as e:
            return None, None, f"Couldn't register CraftBot with Canva: {e}"
        flow = OAuthFlow(
            client_id_literal=client_id,
            auth_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            scopes=SCOPES,
            use_pkce=True,
            extra_auth_params={"resource": RESOURCE},
            token_extra_params={"resource": RESOURCE},
        )
        result = await flow.run()
        token = result.get("access_token") or ""
        if not token:
            # A registration Canva no longer knows fails here; drop it so
            # the next attempt registers afresh.
            await asyncio.to_thread(remove_credential, REGISTRATION_FILE)
            return (
                None,
                None,
                f"Canva sign-in failed: {result.get('error') or 'no token returned'}",
            )
        expires_in = float(result.get("expires_in") or 0)
        credential = asdict(
            CanvaCredential(
                access_token=token,
                refresh_token=result.get("refresh_token") or "",
                token_expiry=time.time() + expires_in if expires_in else 0.0,
                client_id=client_id,
            )
        )
        # Ask Canva which account signed in.
        holder: Dict[str, Any] = {}
        client = self.build_client(credential, holder.update)
        account = await client.get_account()
        credential.update(holder)
        who = identity_from_account(
            account.get("result") if "ok" in account else None,
            credential["access_token"],
        )
        credential.update(who)
        identity = self.identity_of(credential)
        label = credential["name"] or "your account"
        message = f"Canva connected: {label}"
        if not identity:
            message += " (Canva did not name the account; stored without an identity)"
        return identity, credential, message

    # ----- agent surface -----

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)

    def make_listener(
        self,
        client: Any,
        cursor: Optional[Dict[str, Any]],
        emit: Callable[[Dict[str, Any]], Awaitable[None]],
    ):
        # Canva's hosted server has no change feed, and Canva's usage policy
        # forbids reading a user's designs without an explicit request.
        return None
