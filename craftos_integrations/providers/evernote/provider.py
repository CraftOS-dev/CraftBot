"""Evernote provider: one-click sign-in to Evernote's hosted API.

**Why this API.** Evernote's legacy EDAM API is deprecated and no longer
issues keys or developer tokens to new apps; Evernote's supported route is
its hosted endpoint at mcp.evernote.com (see ``client.py``). It works on
paid Evernote plans; Free (Basic) accounts are refused by Evernote.

**Auth decision (README "three questions").** Every install registers its
own OAuth client with Evernote (dynamic client registration is the only way
to get a client id), and the grant acts as the user's own account, so
nothing is pooled: no shared key ships and the button always works.

**Connect.** ``run_login``: reuse this install's registered client (or
register one), browser sign-in with PKCE, scopes ``read create write
delete``, then read the account from Evernote's userinfo endpoint. A failed
code exchange drops the stored registration so the next attempt registers
afresh.

**Identity.** One account = one Evernote user, keyed by the userinfo
``sub``, lowercased. Evernote's authorize endpoint takes no ``prompt``
parameter (every value is refused), so there is no account chooser: to add
a second account the user signs out of Evernote in the browser first (see
GUIDANCE.md).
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
    EvernoteClient,
    EvernoteCredential,
    EvernoteRegistration,
    fetch_identity_sync,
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
    reg = load_credential(REGISTRATION_FILE, EvernoteRegistration)
    usable, client_id = registration_tuple(reg, REDIRECT_URI)
    if usable:
        return client_id
    data = register_client_sync(REDIRECT_URI)
    save_credential(
        REGISTRATION_FILE,
        EvernoteRegistration(
            client_id=data["client_id"],
            redirect_uri=REDIRECT_URI,
            registered_at=time.time(),
        ),
    )
    return data["client_id"]


class EvernoteProvider:
    id = "evernote"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Evernote"
    description = "Notes, notebooks, tags, tasks and attachments"
    auth_type = "oauth"
    icon = "evernote"
    fields: List[Dict[str, Any]] = []
    connect_help = [
        "Needs a paid Evernote plan (Personal, Professional, Teams or "
        "Business). Evernote does not allow this connection for Free accounts",
        "Click Sign in with Evernote and approve access in your browser",
        "To add another Evernote account, sign out of Evernote in your "
        "browser first, then connect again",
    ]
    supports_listening = False

    client_cls = EvernoteClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        user_id = _text(credential.get("user_id"))
        return user_id.lower() if user_id else None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        for key in ("email", "name"):
            value = _text(credential.get(key))
            if value:
                return value[:60]
        return None

    def oauth_spec(self) -> OAuthSpec:
        return OAuthSpec(
            authorize_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            scopes=tuple(SCOPES.split()),
            extra_authorize_params={"resource": RESOURCE},
            has_chooser=False,  # no prompt parameter; see GUIDANCE.md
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
            return None, None, f"Couldn't register CraftBot with Evernote: {e}"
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
            # A registration Evernote no longer knows fails here; drop it so
            # the next attempt registers afresh.
            await asyncio.to_thread(remove_credential, REGISTRATION_FILE)
            return (
                None,
                None,
                f"Evernote sign-in failed: {result.get('error') or 'no token returned'}",
            )
        who = await asyncio.to_thread(fetch_identity_sync, token)
        expires_in = float(result.get("expires_in") or 0)
        credential = asdict(
            EvernoteCredential(
                access_token=token,
                refresh_token=result.get("refresh_token") or "",
                token_expiry=time.time() + expires_in if expires_in else 0.0,
                client_id=client_id,
                user_id=who["user_id"],
                email=who["email"],
                name=who["name"],
            )
        )
        identity = self.identity_of(credential)
        label = credential["email"] or credential["name"] or "your account"
        message = f"Evernote connected: {label}"
        if not identity:
            message += (
                " (Evernote did not name the account; stored without an identity)"
            )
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
        return None  # Evernote's hosted API has no change feed
