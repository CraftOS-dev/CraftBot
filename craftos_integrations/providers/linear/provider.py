"""Linear provider: a personal API key, or one click with CraftBot's own app.

**Auth decision (README "three questions").** Calls act as the user, Linear
counts its limits per user, and abuse is that user's. All three are "the
user's", so one-click sign-in is right, but Linear needs a registered app.
Its id goes into ``LINEAR_SHARED_CLIENT_ID`` (environment or embedded; a
public client, so there is no secret). Until then the user pastes an API key.
Linear's hosted agent server lets any app register, but its sign-in opens
that server only and not the API used here.

**Identity.** One account = one Linear user. A person has another user id in
every workspace, so two workspaces are two accounts.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._rest import RestProvider, text
from .client import LinearClient
from .operations import build_operations


class LinearProvider(RestProvider):
    id = "linear"
    display_name = "Linear"
    description = "Issues, projects, cycles, documents and inbox"
    icon = "SquareKanban"
    fields = [
        {
            "key": "api_key",
            "label": "API key",
            "placeholder": "lin_api_...",
            "password": True,
        },
    ]
    connect_help = [
        "Open linear.app/settings/account/security in the workspace to connect",
        "Under Personal API keys click New API key, name it CraftBot, choose Full "
        "access, and create it",
        "Copy the key and paste it here. If you cannot create keys, a workspace "
        "admin has to allow them in Settings, API",
        "To add another workspace, connect again with a key from that one",
    ]
    client_cls = LinearClient
    alias_fields = ("workspace", "email", "name")

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        me = client.get_account()["result"]
        workspace = me["workspace"]
        credential.update(
            user_id=text(me.get("id")),
            name=text(me.get("name")),
            email=text(me.get("email")),
            workspace_id=text(workspace.get("id")),
            workspace=text(workspace.get("name")),
        )

    def _connected(self, credential: Dict[str, Any]) -> str:
        who = credential["email"] or credential["name"]
        return f"Linear connected: {who} in {credential['workspace']}"

    def operations(self) -> List[Operation]:
        return build_operations()
