"""Typeform provider: a personal token, or one click with CraftBot's own app.

**Auth decision (README "three questions").** Calls act as the user, Typeform
counts its limits per account, and abuse is that user's. All three are "the
user's", so one-click sign-in is right. Typeform takes an app without a secret
when its description is a JSON file on a public https address, and that address
is the app's id: ``TYPEFORM_SHARED_CLIENT_ID``. Until then the user pastes a
personal token.

**Identity.** One account = one Typeform user, known by their email.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._rest import RestProvider, text
from .client import TypeformClient
from .operations import build_operations


class TypeformProvider(RestProvider):
    id = "typeform"
    display_name = "Typeform"
    description = "Forms and surveys, responses, translations and themes"
    icon = "ClipboardList"
    fields = [
        {
            "key": "access_token",
            "label": "Personal token",
            "placeholder": "tfp_...",
            "password": True,
        },
    ]
    connect_help = [
        "Open admin.typeform.com/user/tokens (or Account, Personal tokens)",
        "Click Generate a new token, type CraftBot as the name, choose all scopes and "
        "click Generate token",
        "Copy the token and paste it here",
    ]
    client_cls = TypeformClient
    token_field = "access_token"
    token_name = "personal token"
    identity_fields = ("user_id",)
    alias_fields = ("email", "name")

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        me = client.find_server()
        email = text(me.get("email"))
        credential.update(
            server=client._load().server,
            user_id=text(me.get("user_id")) or email or text(me.get("alias")),
            name=text(me.get("alias")),
            email=email,
        )

    def operations(self) -> List[Operation]:
        return build_operations()
