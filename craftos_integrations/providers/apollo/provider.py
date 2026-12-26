"""Apollo.io provider: the user's own API key.

**Auth decision (README "three questions").** Apollo's OAuth is for approved
partner apps with a registered client and secret. Its hosted agent server
does register clients by itself, but Apollo documents those tokens for that
server only, and the server offers a part of the API. An API key covers all
of it. A master key is asked for: a scoped key must have every endpoint
ticked one by one, and logging calls works with a master key only.

**Identity.** An API key belongs to a workspace, and acts as its longest
standing admin. One account = that user in that workspace.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...contracts import OAuthSpec, Operation
from .._shared import read_guidance
from .client import ApolloClient, ApolloCredential
from .operations import build_operations


def _text(value: Any) -> str:
    return (
        "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    )


class ApolloProvider:
    id = "apollo"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Apollo.io"
    description = "Find prospects, get their emails, run outreach and deals"
    auth_type = "token"
    icon = "Users"
    supports_listening = False
    fields = [
        {
            "key": "api_key",
            "label": "API key",
            "placeholder": "Your Apollo API key",
            "password": True,
        }
    ]
    connect_help = [
        "Open developer.apollo.io/#/keys, sign in and click Create new key",
        "Name it CraftBot, turn on Set as master key, pick Private and create it",
        "Copy the key and paste it here",
    ]

    client_cls = ApolloClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        """``<team id>:<user id>``, lowercased."""
        if not isinstance(credential, dict):
            return None
        parts = [_text(credential.get(k)) for k in ("team_id", "user_id")]
        return ":".join(p for p in parts if p).lower() or None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        for key in ("email", "name"):
            value = _text(credential.get(key))
            if value:
                return value[:60]
        return None

    def oauth_spec(self) -> OAuthSpec:
        raise NotImplementedError("Apollo.io connects with an API key")

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return None  # API keys do not rotate

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        key = (credentials.get("api_key") or "").strip()
        if not key:
            return False, "Paste your Apollo API key.", None
        credential = asdict(ApolloCredential(api_key=key))
        client = self.build_client(credential, lambda _c: None)
        me = client._call("GET", "/users/api_profile")
        if "error" in me:
            details = me.get("details")
            status = details.get("status") if isinstance(details, dict) else None
            if status == 401:
                return (
                    False,
                    "Apollo did not accept the key. Check that you copied all of it.",
                    None,
                )
            if status == 403:
                return (
                    False,
                    "This key may not do enough. Create a key with Set as master key "
                    "turned on. Apollo plans without API access cannot connect.",
                    None,
                )
            return False, f"Apollo sign-in failed: {me['error']}", None
        user = me["result"] if isinstance(me["result"], dict) else {}
        if not _text(user.get("id")):
            return False, "Apollo did not say whose key this is. Try again.", None
        name = f"{_text(user.get('first_name'))} {_text(user.get('last_name'))}"
        credential.update(
            user_id=_text(user.get("id")),
            team_id=_text(user.get("team_id")),
            name=name.strip(),
            email=_text(user.get("email")),
        )
        who = credential["email"] or credential["name"] or "your workspace"
        return True, f"Apollo.io connected: {who}", credential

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
    ) -> None:
        return None  # Apollo has no event feed for customers
