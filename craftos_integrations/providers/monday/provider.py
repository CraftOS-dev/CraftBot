"""monday.com provider: personal API token, or one-click OAuth with
CraftBot's own monday app once its credentials are configured.

**Auth decision (README "three questions").** Calls act as the user (their
own monday permissions), monday's per-account limits are counted on the
user's account, and abuse limits that account. All three are "the user's".

monday's OAuth 2.1 needs a registered app with a client secret (token
endpoint auth is ``client_secret_post``/``client_secret_basic`` only, PKCE
S256 mandatory, rotating refresh tokens). Until that app's id and secret
are in ``MONDAY_SHARED_CLIENT_ID`` / ``MONDAY_SHARED_CLIENT_SECRET`` (env or
embedded), ``auth_type`` reports ``"token"``: the user pastes their personal
API token (profile picture > Developers > API token > Show). Once they are
set it reports ``"both"`` and Settings adds a "Sign in with monday.com"
button. The token path stays available either way.

**Identity.** One account = one monday user in one monday account, keyed
``<account id>:<user id>`` (a person in two monday accounts is two
accounts). The email is the default nickname.

**Listening.** Notifications and watched boards, polled; see
``listener.py``.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...config import ConfigStore
from ...contracts import OAuthSpec, Operation
from ...oauth_flow import OAuthFlow
from .._shared import read_guidance
from .client import (
    AUTHORIZE_URL,
    MONDAY_CLIENT_ID_KEY,
    MONDAY_CLIENT_SECRET_KEY,
    TOKEN_URL,
    MondayClient,
    MondayConfig,
    credential_from_me,
    fetch_me_sync,
)
from .listener import MondayListener
from .operations import build_operations


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value).strip()


def _connected_message(credential: Dict[str, Any], how: str = "") -> str:
    who = credential.get("email") or credential.get("name") or "your user"
    account = credential.get("account_name") or credential.get("account_slug")
    return f"monday.com connected{how}: {who}" + (f" ({account})" if account else "")


class MondayProvider:
    id = "monday"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "monday.com"
    description = "Boards, items, updates, files, docs and notifications"
    icon = "monday"
    fields = [
        {
            "key": "api_token",
            "label": "API token",
            "placeholder": "eyJhbGciOiJIUzI1NiJ9…",
            "password": True,
        },
    ]
    connect_help = [
        "In monday.com, click your profile picture (top right) and choose "
        "Developers. The Developer Center opens in a new tab",
        "Click API token, then Show, and copy the token",
        "Paste it here. The agent can then do anything your monday.com user "
        "can do, on every board you can see",
        "Account admins can also copy it from Administration > Connections > "
        "Personal API token",
    ]
    supports_listening = True

    config_class = MondayConfig
    config_fields = [
        {
            "key": "notifications",
            "label": "Notifications",
            "type": "checkbox",
            "help": (
                "Tell the agent about your monday.com notifications: mentions, "
                "assignments, replies and due dates."
            ),
        },
        {
            "key": "watch_boards",
            "label": "Watch boards",
            "type": "list",
            "placeholder": "Sales pipeline, https://acme.monday.com/boards/1234567890",
            "help": (
                "Board names, ids or links. The agent is told what changes on "
                "them: items added, moved or renamed and values changed."
            ),
        },
        {
            "key": "include_my_changes",
            "label": "Include my own changes",
            "type": "checkbox",
            "help": "Also report board changes you (or the agent) made.",
        },
        {
            "key": "check_minutes",
            "label": "Check every (minutes)",
            "type": "number",
            "placeholder": "Automatic",
            "help": (
                "Each check uses one monday.com API call, and plans cap calls per "
                "day (Free 200, Standard 1,000). Automatic: Free every 30 "
                "minutes, Basic and Standard every 10, Pro and Enterprise every 5."
            ),
        },
    ]

    client_cls = MondayClient

    # ----- auth type follows configuration -----

    @property
    def auth_type(self) -> str:
        """``both`` once CraftBot's monday app is configured, ``token``
        until then: never advertise a flow that cannot run."""
        if ConfigStore.get_oauth(MONDAY_CLIENT_ID_KEY) and ConfigStore.get_oauth(
            MONDAY_CLIENT_SECRET_KEY
        ):
            return "both"
        return "token"

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        user = _text(credential.get("user_id"))
        if not user:
            return None
        account = _text(credential.get("account_id"))
        return (f"{account}:{user}" if account else user).lower()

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
            scopes=(),
            # monday signs in whoever is logged in to monday.com in the
            # browser; to add another user, sign out there first.
            has_chooser=False,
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
        """OAuth grants only; personal tokens never expire."""
        if _text(credential.get("auth_kind")) != "oauth":
            return None
        holder: Dict[str, Any] = {}
        client = self.build_client(credential, holder.update)
        ok = await asyncio.to_thread(client._refresh_sync)
        return holder or None if ok else None

    # ----- token path -----

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        token = (
            credentials.get("api_token")
            or credentials.get("access_token")
            or credentials.get("token")
            or ""
        ).strip()
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            return False, "Paste your monday.com API token.", None
        me = fetch_me_sync(token, "token")
        if "error" in me:
            if (me.get("details") or {}).get("status") == 401:
                return (
                    False,
                    "monday.com rejected the token. Copy it again from your profile "
                    "picture > Developers > API token > Show, and paste it whole.",
                    None,
                )
            return False, f"monday.com did not accept the token: {me['error']}", None
        credential = credential_from_me(token, "token", me["result"])
        return True, _connected_message(credential), credential

    # ----- OAuth path -----

    async def run_login(self) -> Tuple[Optional[str], Optional[Dict[str, Any]], str]:
        if self.auth_type != "both":
            return (
                None,
                None,
                "monday.com sign-in isn't configured in this build. Connect with "
                "your API token instead.",
            )
        flow = OAuthFlow(
            client_id_key=MONDAY_CLIENT_ID_KEY,
            client_secret_key=MONDAY_CLIENT_SECRET_KEY,
            auth_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            # Scopes are those configured on CraftBot's monday app.
            scopes="",
            use_pkce=True,
            # Sends users whose account lacks the app to its install page.
            extra_auth_params={"force_install_if_needed": "true"},
        )
        result = await flow.run()
        token = result.get("access_token") or ""
        if not token:
            return (
                None,
                None,
                f"monday.com sign-in failed: {result.get('error') or 'no token'}",
            )
        me = await asyncio.to_thread(fetch_me_sync, token, "oauth")
        if "error" in me:
            return None, None, f"monday.com sign-in failed: {me['error']}"
        expires_in = float(result.get("expires_in") or 0)
        credential = credential_from_me(
            token,
            "oauth",
            me["result"],
            refresh_token=result.get("refresh_token") or "",
            token_expiry=time.time() + expires_in if expires_in else 0.0,
        )
        return self.identity_of(credential), credential, _connected_message(credential)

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
    ) -> MondayListener:
        return MondayListener(client, cursor, emit)
