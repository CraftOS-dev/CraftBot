"""Zapier provider: one-click sign-in, or the connection token of a server.

**Auth decision (README "three questions").** Actions run with the app
connections of the user's own Zapier account and count on their plan. All
three are "the user's". Zapier lets every install register its own app, so one
click works without a shared one. A connection token opens one Zapier server
that the user made at mcp.zapier.com, for example one with a fixed set of
actions.

**Identity.** Signed in: the Zapier user. With a token: the token itself,
since it says nothing about its owner.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from ...contracts import Operation
from .._rest import RestProvider, text
from .client import ZapierClient
from .operations import build_operations


class ZapierProvider(RestProvider):
    id = "zapier"
    display_name = "Zapier"
    description = "Actions in 10,000+ apps, and Zaps that run on their own"
    icon = "Workflow"
    fields = [
        {
            "key": "token",
            "label": "Connection token",
            "placeholder": "Only needed for a server of your own",
            "password": True,
        },
    ]
    connect_help = [
        "Easiest: click Use OAuth Instead, sign in to Zapier and allow access. The "
        "apps you connected at Zapier work at once",
        "To connect another Zapier account, log out of zapier.com in your browser "
        "first",
        "For a server with a fixed set of actions: open mcp.zapier.com, make a server, "
        "click Connect, generate a token and paste it here",
    ]
    client_cls = ZapierClient
    token_field = "token"
    token_name = "connection token"

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        user = text(credential.get("user_id")) or text(credential.get("email"))
        if user:
            return user.lower()
        token = text(credential.get("access_token"))
        if token and credential.get("kind") != "oauth":
            return "server:" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
        return None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        named = super().default_alias(credential)
        if named or not isinstance(credential, dict):
            return named
        return "Zapier server" if credential.get("access_token") else None

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        if credential.get("kind") != "oauth":
            client.check()
            return
        me = client.userinfo()
        credential.update(
            user_id=text(me.get("sub")) or text(me.get("email")),
            name=text(me.get("name")),
            email=text(me.get("email")),
        )
        if not credential["user_id"]:
            raise ValueError("Zapier did not say who signed in. Try again.")

    def operations(self) -> List[Operation]:
        return build_operations()
