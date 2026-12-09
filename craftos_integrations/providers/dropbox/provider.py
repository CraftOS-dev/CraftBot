"""Dropbox provider: one-click OAuth, or the user's own Dropbox app.

**Auth decision (README "three questions").** A Dropbox OAuth grant acts as
the user's own account (Q1), Dropbox counts rate limits per user (Q2), and
misuse is handled against the user's account (Q3), so CraftBot's own app key
with PKCE is the one-click path, like Google. Dropbox desktop apps are PKCE
public clients: the app key is all the flow needs, no secret ships.

**Connect paths.**

- CraftBot's app key configured (``DROPBOX_SHARED_APP_KEY``, embedded or
  env): ``auth_type`` is ``oauth`` and Settings shows one "Sign in with
  Dropbox" button (``run_login``).
- Not configured: ``auth_type`` is ``token`` and the field asks for the App
  key of the user's own Dropbox app; Connect opens the same browser sign-in
  with that key (``verify_token``). Dropbox no longer issues long-lived
  tokens, so a pasted access token would stop working within hours; the app
  key plus a refresh token is the durable equivalent.

Both paths ask for ``token_access_type=offline`` (a refresh token) and store
the app key with the credential, since a refresh must use the key that
issued the grant.

**Identity.** One account = one Dropbox user, keyed by ``account_id``
(``dbid:…``), lowercased. Its email becomes the default nickname.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...config import ConfigStore
from ...contracts import OAuthSpec, Operation
from ...oauth_flow import REDIRECT_URI, OAuthFlow
from .._shared import read_guidance
from .client import (
    DROPBOX_APP_KEY_KEY,
    DROPBOX_AUTHORIZE,
    DROPBOX_TOKEN,
    DropboxClient,
    DropboxConfig,
    DropboxCredential,
    fetch_account_sync,
)
from .listener import DropboxListener
from .operations import build_operations

# Asks Dropbox for a refresh token, and to show the sign-in page even when a
# Dropbox session exists in the browser, so a second account can be added.
AUTHORIZE_PARAMS = {"token_access_type": "offline", "force_reauthentication": "true"}


def _text(value: Any) -> str:
    return (
        "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    )


def _shared_app_key() -> str:
    return (ConfigStore.get_oauth(DROPBOX_APP_KEY_KEY) or "").strip()


async def _sign_in(app_key: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Browser sign-in with ``app_key``; returns (credential, message)."""
    flow = OAuthFlow(
        client_id_literal=app_key,
        auth_url=DROPBOX_AUTHORIZE,
        token_url=DROPBOX_TOKEN,
        # No scope parameter: the grant gets the permissions configured on
        # the Dropbox app, so a user's own app works however it is set up.
        scopes="",
        use_pkce=True,
        extra_auth_params=dict(AUTHORIZE_PARAMS),
    )
    result = await flow.run()
    token = result.get("access_token") or ""
    if not token:
        return (
            None,
            f"Dropbox sign-in failed: {result.get('error') or 'no token returned'}",
        )
    me = await asyncio.to_thread(fetch_account_sync, token)
    raw = result.get("raw") or {}
    expires_in = float(result.get("expires_in") or 0)
    credential = asdict(
        DropboxCredential(
            access_token=token,
            refresh_token=result.get("refresh_token") or "",
            token_expiry=time.time() + expires_in if expires_in else 0.0,
            app_key=app_key,
            account_id=_text(me.get("account_id")) or _text(raw.get("account_id")),
            email=_text(me.get("email")),
            display_name=_text((me.get("name") or {}).get("display_name")),
            team_name=_text((me.get("team") or {}).get("name")),
        )
    )
    who = credential["email"] or credential["display_name"] or credential["account_id"]
    if not credential["refresh_token"]:
        return None, (
            "Dropbox returned no refresh token, so the connection would stop "
            "working within hours. Try connecting again."
        )
    return credential, f"Dropbox connected: {who}"


class DropboxProvider:
    id = "dropbox"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Dropbox"
    description = "Files, folders, sharing and file requests"
    icon = "dropbox"
    supports_listening = True

    config_class = DropboxConfig
    config_fields = [
        {
            "key": "watch_folders",
            "label": "Watch folders",
            "type": "list",
            "placeholder": "/Inbox, /Invoices",
            "help": (
                "The agent is told when files are added, changed or deleted in "
                "these folders. Use / for your whole Dropbox; leave empty to "
                "turn it off."
            ),
        },
    ]

    client_cls = DropboxClient

    # ----- connect UI follows configuration -----

    @property
    def auth_type(self) -> str:
        """``oauth`` (one button) with CraftBot's app key configured;
        ``token`` (the user's own app key) until then."""
        return "oauth" if _shared_app_key() else "token"

    @property
    def fields(self) -> List[Dict[str, Any]]:
        if _shared_app_key():
            return []
        return [
            {
                "key": "app_key",
                "label": "App key of your Dropbox app",
                "placeholder": "e.g. a1b2c3d4e5f6g7h",
                "password": False,
            }
        ]

    @property
    def connect_help(self) -> List[str]:
        if _shared_app_key():
            return [
                "Click Sign in with Dropbox and approve access in your browser",
                "To add another Dropbox account, connect again and sign in to "
                "that account when Dropbox asks",
            ]
        return [
            "Open dropbox.com/developers/apps and click Create app",
            "Choose Scoped access and Full Dropbox, and give it any name",
            "In Permissions, tick account_info.read and the read and write "
            "boxes for files.metadata, files.content, sharing and "
            "file_requests, then click Submit",
            f"In Settings, add the redirect URI {REDIRECT_URI}, then copy the App key",
            "Paste the App key here and click Connect: Dropbox opens in your "
            "browser to approve",
        ]

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        """The Dropbox ``account_id`` (``dbid:…``), lowercased."""
        if not isinstance(credential, dict):
            return None
        account_id = _text(credential.get("account_id"))
        return account_id.lower() if account_id else None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        for key in ("email", "display_name"):
            value = _text(credential.get(key))
            if value:
                return value[:60]
        return None

    def oauth_spec(self) -> OAuthSpec:
        return OAuthSpec(
            authorize_url=DROPBOX_AUTHORIZE,
            token_url=DROPBOX_TOKEN,
            scopes=(),
            extra_authorize_params=dict(AUTHORIZE_PARAMS),
            has_chooser=True,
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
        """Out-of-band refresh; calls also refresh inline before expiry."""
        holder: Dict[str, Any] = {}
        client = self.build_client(credential, holder.update)
        ok = await asyncio.to_thread(client._refresh_sync)
        return holder or None if ok else None

    # ----- connect paths -----

    async def run_login(self) -> Tuple[Optional[str], Optional[Dict[str, Any]], str]:
        """One-click sign-in with CraftBot's Dropbox app."""
        app_key = _shared_app_key()
        if not app_key:
            return (
                None,
                None,
                (
                    "Dropbox one-click sign-in isn't configured in this build. "
                    "Connect with your own Dropbox app's App key instead."
                ),
            )
        credential, message = await _sign_in(app_key)
        if credential is None:
            return None, None, message
        return self.identity_of(credential), credential, message

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Connect with the user's own Dropbox app: the field holds its App
        key, and this opens the browser sign-in with it. The host runs
        token connects on a worker thread, so the sign-in gets its own
        event loop here."""
        app_key = (credentials.get("app_key") or "").strip()
        if not app_key:
            return False, "Paste the App key of your Dropbox app.", None
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            return False, "Dropbox sign-in must run off the event loop.", None
        credential, message = asyncio.run(_sign_in(app_key))
        if credential is None:
            return False, message, None
        return True, message, credential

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
    ) -> DropboxListener:
        return DropboxListener(client, cursor, emit)
