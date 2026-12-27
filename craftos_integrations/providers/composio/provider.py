"""Composio provider: one sign-in that opens every app Composio offers.

**Why this API.** Composio Connect (see ``client.py``) acts as the user's own
Composio account. Composio's developer API is for companies that build a
product on Composio: its keys belong to a project whose app connections are
shared by everyone using the key, so it is not used for running tools.

**Triggers.** Composio Connect has none, so events come through a second,
separate approval (see ``triggers.py`` and ``listener.py``). It is optional
and off until the user asks for a trigger.

**Auth decision (README "three questions").** Every install registers its own
OAuth client with Composio (dynamic client registration), and the grant acts
as the user's own account, so nothing is pooled: no shared key ships and the
button always works. The consumer API key is the second way in, for machines
whose browser cannot reach CraftBot's local sign-in callback.

**Connect.** ``run_login``: reuse this install's registered client (or
register one), browser sign-in with PKCE, then read the account from the
returned ``id_token``. ``verify_token``: open a session with the key and look
for Composio's tools.

**Identity.** The Composio user id (``sub``), lowercased; for an API key a
fingerprint of the key, because Composio does not say whose key it is. The
sign-in page uses the browser's Composio session, so there is no account
chooser (see GUIDANCE.md).

**Apps.** The apps the user connects live in Composio, not here. CraftBot
only remembers which ones were connected, to know what to ask about first.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

from ...contracts import OAuthSpec, Operation
from ...credentials_store import load_credential, remove_credential, save_credential
from ...oauth_flow import REDIRECT_URI, OAuthFlow
from .._shared import read_guidance
from .client import (
    AUTHORIZE_URL,
    REGISTRATION_FILE,
    RESOURCE,
    SCOPES,
    SEARCH,
    TOKEN_URL,
    ComposioClient,
    ComposioCredential,
    ComposioRegistration,
    key_identity,
    key_problem,
    register_client_sync,
    who_signed_in,
)
from .listener import ComposioListener
from .operations import build_operations
from .triggers import forget


def _text(credential: Any, key: str) -> str:
    value = credential.get(key) if isinstance(credential, dict) else None
    return str(value).strip() if isinstance(value, (str, int)) else ""


def _client_id() -> str:
    """This install's registered client id, registering one if needed."""
    reg = load_credential(REGISTRATION_FILE, ComposioRegistration)
    if reg is not None and reg.client_id and reg.redirect_uri == REDIRECT_URI:
        return reg.client_id
    client_id = register_client_sync(REDIRECT_URI)
    save_credential(
        REGISTRATION_FILE,
        ComposioRegistration(
            client_id=client_id,
            redirect_uri=REDIRECT_URI,
            registered_at=time.time(),
        ),
    )
    return client_id


class ComposioProvider:
    id = "composio"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Composio"
    description = "Connect 2,500+ more apps with one Composio account"
    auth_type = "both"
    icon = "composio"
    fields: List[Dict[str, Any]] = [
        {
            "key": "api_key",
            "label": "Consumer API key",
            "placeholder": "ck_...",
            "password": True,
        },
    ]
    connect_help = [
        "Sign in with your browser, or paste a key instead",
        "For the key: open dashboard.composio.dev and go to AI Clients",
        "Copy the consumer API key (it starts with ck_)",
        "Then pick the apps to connect: each one signs in on Composio's page",
    ]
    supports_listening = True

    client_cls = ComposioClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        api_key = _text(credential, "api_key")
        if api_key:
            return key_identity(api_key)
        return _text(credential, "user_id").lower() or None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        api_key = _text(credential, "api_key")
        if api_key:
            return f"API key …{api_key[-4:]}"
        return (_text(credential, "email") or _text(credential, "name"))[:60] or None

    def oauth_spec(self) -> OAuthSpec:
        return OAuthSpec(
            authorize_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            scopes=tuple(SCOPES.split()),
            extra_authorize_params={"resource": RESOURCE},
            has_chooser=False,  # signs in the browser's Composio session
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
        if _text(credential, "api_key"):
            return None
        holder: Dict[str, Any] = {}
        client = self.build_client(credential, holder.update)
        try:
            await asyncio.to_thread(client._refresh_sync)
        except httpx.HTTPError:
            return None
        return holder or None

    # ----- connect -----

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        api_key = _text(credentials, "api_key")
        problem = key_problem(api_key)
        if problem:
            return False, problem, None
        credential = asdict(ComposioCredential(api_key=api_key))
        tools = self.build_client(credential, lambda _: None).list_tools_sync()
        if "error" in tools:
            return False, tools["error"], None
        if SEARCH not in tools["result"]:
            return False, "Composio accepted the key but offers no app tools.", None
        return True, "Composio connected", credential

    async def run_login(self) -> Tuple[Optional[str], Optional[Dict[str, Any]], str]:
        try:
            client_id = await asyncio.to_thread(_client_id)
        except Exception as e:
            return None, None, f"Couldn't register CraftBot with Composio: {e}"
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
            # A registration Composio no longer knows fails here; drop it so
            # the next attempt registers afresh.
            await asyncio.to_thread(remove_credential, REGISTRATION_FILE)
            reason = result.get("error") or "no token returned"
            return None, None, f"Composio sign-in failed: {reason}"
        raw = result.get("raw") if isinstance(result.get("raw"), dict) else {}
        expires_in = float(result.get("expires_in") or 0)
        credential = asdict(
            ComposioCredential(
                access_token=token,
                refresh_token=result.get("refresh_token") or "",
                token_expiry=time.time() + expires_in if expires_in else 0.0,
                client_id=client_id,
                **who_signed_in({**raw, "access_token": token}),
            )
        )
        label = credential["email"] or credential["name"] or "your account"
        return self.identity_of(credential), credential, f"Composio connected: {label}"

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
        return ComposioListener(client, emit)

    async def teardown_account(self, identity: str) -> None:
        """Take back the trigger approval of a disconnected account."""
        await asyncio.to_thread(forget, (identity or "").strip().lower())
