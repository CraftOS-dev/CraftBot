"""ClickUp provider: a personal API token, or one click with CraftBot's own app.

**Auth decision (README "three questions").** Calls act as the user, ClickUp
counts its limits per token, and abuse is that user's. All three are "the
user's", so one-click sign-in is right, but ClickUp needs a registered app
with a secret: ``CLICKUP_SHARED_CLIENT_ID`` and ``CLICKUP_SHARED_CLIENT_SECRET``
(environment or embedded). Until then the user pastes a personal token.

**Identity.** One account = one ClickUp user in one Workspace. The Workspace is
fixed when connecting (the one the user typed, else their first), so two
Workspaces can be two accounts, while any action may still name another.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List

from ...contracts import Operation
from .._rest import RestProvider
from .client import ClickUpClient, ClickUpCredential, account_of
from .operations import build_operations


class ClickUpProvider(RestProvider):
    id = "clickup"
    display_name = "ClickUp"
    description = "Tasks, docs, chat, time tracking and goals"
    icon = "ListChecks"
    fields = [
        {
            "key": "api_token",
            "label": "API token",
            "placeholder": "pk_...",
            "password": True,
        },
        {
            "key": "workspace",
            "label": "Workspace (optional)",
            "placeholder": "Acme",
            "optional": True,
        },
    ]
    connect_help = [
        "Open app.clickup.com/settings/apps (or click your avatar, Settings, Apps)",
        "Under API Token click Generate, then Copy",
        "Paste it here. If you are in several Workspaces, type the name of the one "
        "to work in",
    ]
    client_cls = ClickUpClient
    token_field = "api_token"
    token_name = "API token"
    identity_fields = ("workspace_id", "user_id")
    alias_fields = ("workspace", "email", "name")

    def _from_form(self, form: Dict[str, str]) -> Dict[str, Any]:
        credential = super()._from_form(form)
        # Only until ``_who`` has looked it up.
        return {**credential, "workspace": form.get("workspace", "")}

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        account_of(client, credential, credential.get("workspace") or "")

    def _connected(self, credential: Dict[str, Any]) -> str:
        known = asdict(ClickUpCredential(**credential))
        who = known["email"] or known["name"]
        return f"ClickUp connected: {who} in {known['workspace']}"

    def operations(self) -> List[Operation]:
        return build_operations()
