"""n8n provider: the address of the user's server and an API key.

**Auth decision (README "three questions").** The key acts as the user on
their own server, the limits are that server's, and abuse is theirs. All three
are "the user's". An n8n server has no sign-in page for other apps, so there
is an API key only.

**Identity.** The server and the user id that n8n writes into its keys. Old
servers write none; then the key itself stands for the account.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from ...contracts import Operation
from .._rest import ApiError, RestProvider, text
from .client import N8nClient, server_of
from .operations import build_operations


class N8nProvider(RestProvider):
    id = "n8n"
    display_name = "n8n"
    description = "Workflows, executions, data tables and AI agents"
    icon = "Workflow"
    fields = [
        {
            "key": "url",
            "label": "Server address",
            "placeholder": "https://acme.app.n8n.cloud or http://localhost:5678",
        },
        {
            "key": "api_key",
            "label": "API key",
            "placeholder": "eyJhbGciOi...",
            "password": True,
        },
    ]
    connect_help = [
        "Open your n8n and copy its address from the browser",
        "In n8n open Settings, n8n API, click Create an API key, choose all scopes and "
        "no expiry if you can, and copy the key",
        "Paste both here. n8n Cloud gives API keys on paid plans only",
    ]
    client_cls = N8nClient
    token_field = "api_key"
    token_name = "API key"
    identity_fields = ("url", "user_id")
    alias_fields = ("email", "name")

    def _from_form(self, form: Dict[str, str]) -> Dict[str, Any]:
        server = server_of(form.get("url", ""))
        return {**super()._from_form(form), "url": server}

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        named = super().default_alias(credential)
        if named or not isinstance(credential, dict):
            return named
        return urlparse(text(credential.get("url"))).hostname

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        try:
            me = client.find_user()
        except ApiError as e:
            if e.status == 404:
                raise ValueError(
                    "There is no n8n API at this address. Check the address, and that "
                    "the API is not switched off on the server."
                ) from None
            if e.status == 403:
                raise ValueError(
                    "The API key has too few scopes. Make one with all of them."
                ) from None
            raise
        key = credential["access_token"].encode("utf-8")
        names = (text(me.get("firstName")), text(me.get("lastName")))
        credential.update(
            user_id=me["id"] or "key-" + hashlib.sha256(key).hexdigest()[:16],
            name=" ".join(n for n in names if n),
            email=text(me.get("email")),
        )

    def _connected(self, credential: Dict[str, Any]) -> str:
        host = urlparse(credential["url"]).netloc
        who = credential.get("email") or credential.get("name")
        return f"n8n connected: {who} on {host}" if who else f"n8n connected: {host}"

    def operations(self) -> List[Operation]:
        return build_operations()
