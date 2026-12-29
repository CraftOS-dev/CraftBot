"""Asana provider: a personal access token, or one click with CraftBot's own app.

**Auth decision (README "three questions").** Calls act as the user, Asana
counts its limits per token, and abuse is that user's. All three are "the
user's", so one-click sign-in is right, but Asana needs a registered app with
a secret: ``ASANA_SHARED_CLIENT_ID`` and ``ASANA_SHARED_CLIENT_SECRET``
(environment or embedded). Until then the user pastes a personal access token.

**Identity.** One account = one Asana user in one workspace. The workspace is
fixed when connecting (the one the user typed, else their first), so two
workspaces can be two accounts, while any action may still name another.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._rest import RestProvider, text
from .client import AsanaClient
from .operations import build_operations


class AsanaProvider(RestProvider):
    id = "asana"
    display_name = "Asana"
    description = "Tasks, projects, portfolios, goals and inbox"
    icon = "CircleCheckBig"
    fields = [
        {
            "key": "access_token",
            "label": "Personal access token",
            "placeholder": "2/120.../...",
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
        "Open app.asana.com/0/my-apps and sign in",
        "Under Personal access tokens click Create new token, name it CraftBot, "
        "accept the terms and copy the token",
        "Paste it here. If you are in several workspaces, type the name of the one "
        "to work in",
    ]
    client_cls = AsanaClient
    token_field = "access_token"
    token_name = "personal access token"
    identity_fields = ("workspace_id", "user_id")
    alias_fields = ("workspace", "email", "name")

    def _from_form(self, form: Dict[str, str]) -> Dict[str, Any]:
        credential = super()._from_form(form)
        # Only until ``_who`` has looked it up.
        return {**credential, "workspace": form.get("workspace", "")}

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        me = client._get("/users/me", "name,email,workspaces.name")
        spaces = me.get("workspaces") or []
        wanted = text(credential.get("workspace")).lower()
        fit = [w for w in spaces if not wanted or w["name"].lower() == wanted]
        if not fit:
            known = ", ".join(w["name"] for w in spaces) or "none"
            raise ValueError(f"There is no workspace '{wanted}'. There are: {known}.")
        credential.update(
            user_id=text(me.get("gid")),
            name=text(me.get("name")),
            email=text(me.get("email")),
            workspace_id=text(fit[0]["gid"]),
            workspace=text(fit[0]["name"]),
        )

    def _connected(self, credential: Dict[str, Any]) -> str:
        who = credential["email"] or credential["name"]
        return f"Asana connected: {who} in {credential['workspace']}"

    def operations(self) -> List[Operation]:
        return build_operations()
