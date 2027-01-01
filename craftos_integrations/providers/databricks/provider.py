"""Databricks provider: the browser sign-in of the user's workspace, or a token.

**Auth decision (README "three questions").** Queries run as the user, cost
money on their Databricks bill, and abuse is theirs. All three are "the
user's". Databricks has a public app for tools on a user's computer, so
nobody registers anything. The sign-in page belongs to the workspace, so the
form asks for its address, and Connect opens that page when no token is given.

**Identity.** One account = one Databricks user in one workspace.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List, Optional, Tuple

from ...contracts import Operation
from .._rest import ApiError, RestProvider, text
from .client import (
    DatabricksClient,
    DatabricksCredential,
    host_of,
    sign_in_for,
    who_is,
)
from .operations import build_operations


class DatabricksProvider(RestProvider):
    id = "databricks"
    display_name = "Databricks"
    description = "SQL, tables, jobs, pipelines, notebooks and Genie"
    icon = "Database"
    fields = [
        {
            "key": "host",
            "label": "Workspace address",
            "placeholder": "https://dbc-a1b2345c-d6e7.cloud.databricks.com",
        },
        {
            "key": "warehouse",
            "label": "SQL warehouse (optional)",
            "placeholder": "The one that runs, when left empty",
            "optional": True,
        },
        {
            "key": "access_token",
            "label": "Access token (optional)",
            "placeholder": "Only when the browser sign-in does not work",
            "password": True,
            "optional": True,
        },
    ]
    connect_help = [
        "Open your Databricks workspace and copy its address from the browser",
        "Paste it here and click Connect. A Databricks page opens: sign in and allow "
        "access",
        "If your company does not allow that: in Databricks open Settings, Developer, "
        "Personal access tokens, make one and paste it as the access token",
    ]
    client_cls = DatabricksClient
    token_field = "access_token"
    token_name = "access token"
    identity_fields = ("host", "user_id")
    alias_fields = ("email", "name")
    # The page needs the address, so Connect opens it, and no button of its own.
    sign_in = None

    def _from_form(self, form: Dict[str, str]) -> Dict[str, Any]:
        token = form.get("access_token", "")
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        return asdict(
            DatabricksCredential(
                access_token=token,
                host=host_of(form.get("host", "")),
                # A name until ``who_is`` has looked it up.
                warehouse_id=form.get("warehouse", ""),
            )
        )

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        if text(credentials.get("access_token")):
            return super().verify_token(credentials)
        try:
            host = host_of(text(credentials.get("host")))
        except ValueError as e:
            return False, str(e), None
        warehouse = text(credentials.get("warehouse"))
        return self._sign_in_now(sign_in_for(host), host=host, warehouse_id=warehouse)

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        try:
            who_is(client, credential)
        except ApiError as e:
            if e.status == 403 and "not accept" in str(e):
                raise ApiError(str(e), 401) from None
            raise

    def _connected(self, credential: Dict[str, Any]) -> str:
        host = credential["host"].removeprefix("https://")
        return f"Databricks connected: {self.default_alias(credential)} on {host}"

    def operations(self) -> List[Operation]:
        return build_operations()
