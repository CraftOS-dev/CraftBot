"""Make provider: the user's own API token.

**Auth decision (README "three questions").** Scenarios run with the user's
connections and use up the credits of their plan, and abuse is theirs. All
three are "the user's". Make registers OAuth apps by hand and gives apps
without a secret no refresh token, so users would have to sign in again and
again. An API token does not expire.

**Identity.** One account = one Make user in one zone. The zone is found by
asking each one with the token. The usual team is fixed when connecting, and
any action may name another.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._rest import RestProvider, text
from .client import ZONES, MakeClient, zone_of
from .operations import build_operations


class MakeProvider(RestProvider):
    id = "make"
    display_name = "Make"
    description = "Scenarios, runs, data stores, webhooks and AI agents"
    icon = "Workflow"
    fields = [
        {
            "key": "api_token",
            "label": "API token",
            "placeholder": "12345678-12ef-abcd-1234-1234567890ab",
            "password": True,
        },
        {
            "key": "team",
            "label": "Team (optional)",
            "placeholder": "My team",
            "optional": True,
        },
        {
            "key": "zone",
            "label": "Zone (optional)",
            "placeholder": "Only for a private Make server",
            "optional": True,
        },
    ]
    connect_help = [
        "Sign in to make.com, click your avatar at the bottom left, then Profile, API",
        "Click Add token, type CraftBot as the label, select all scopes and click Save",
        "Copy the token and paste it here. If you are in several teams, type the name "
        "of the one to work in",
    ]
    client_cls = MakeClient
    token_field = "api_token"
    token_name = "API token"
    identity_fields = ("zone", "user_id")
    alias_fields = ("email", "name")

    def _from_form(self, form: Dict[str, str]) -> Dict[str, Any]:
        token = form.get("api_token", "")
        if token.lower().startswith("token "):
            form = {**form, "api_token": token[6:].strip()}
        zone = form.get("zone", "")
        # The team is a name until ``_who`` has looked it up.
        return {
            **super()._from_form(form),
            "zone": zone_of(zone) if zone else "",
            "team": form.get("team", ""),
        }

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        zone = credential.get("zone")
        me = client.find_zone([zone] if zone else ZONES)
        team = client._team_row(credential.get("team"))
        credential.update(
            zone=client._load().zone,
            user_id=text(me.get("id")),
            name=text(me.get("name")),
            email=text(me.get("email")),
            team_id=team["id"],
            team=team["name"],
        )

    def _connected(self, credential: Dict[str, Any]) -> str:
        who = self.default_alias(credential) or "your account"
        return f"Make connected: {who}, team {credential['team']}"

    def operations(self) -> List[Operation]:
        return build_operations()
