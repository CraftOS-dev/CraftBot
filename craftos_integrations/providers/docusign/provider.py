"""Docusign provider: browser sign-in with CraftBot's app, or the user's own.

**Auth decision (README "three questions").** Envelopes go out in the user's
name and count on their plan, the hourly limit is per account, and abuse is
theirs. All three are "the user's", so one-click sign-in is right. Docusign
knows apps without a secret (PKCE), but every app must be registered, and
there are no tokens to paste. So:

- ``DOCUSIGN_SHARED_CLIENT_ID`` is set: one click.
- Otherwise: the form asks for the integration key of the user's own app, and
  Connect opens the same page with it.

**Identity.** One account = one Docusign user in one Docusign account.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from ...contracts import Operation
from .._rest import RestProvider, SignIn, text
from .client import SERVERS, DocusignClient, sign_in_for
from .operations import build_operations


class DocusignProvider(RestProvider):
    id = "docusign"
    display_name = "Docusign"
    description = "Send documents for signature, templates and signed copies"
    icon = "PenLine"
    fields = [
        {
            "key": "integration_key",
            "label": "Integration key",
            "placeholder": "7c2b8d7e-83c3-4940-af5e-cda8a50dd73f",
        },
        {
            "key": "environment",
            "label": "Environment (optional)",
            "placeholder": "production, or demo for a developer account",
            "optional": True,
        },
        {
            "key": "docusign_account",
            "label": "Docusign account (optional)",
            "placeholder": "Only when you are in several",
            "optional": True,
        },
    ]
    connect_help = [
        "Open apps-d.docusign.com/admin/apps-and-keys (or Settings, Apps and Keys) and "
        "click Add App and Integration Key. Copy the integration key",
        "In the app choose No for a client secret, Authorization Code Grant with PKCE, "
        "and add the redirect URI http://localhost:8765. Save",
        "Paste the key here, type demo as the environment for a developer account, and "
        "click Connect. Sign in on the page that opens",
    ]
    client_cls = DocusignClient
    token_field = "integration_key"
    token_name = "integration key"
    identity_fields = ("account_id", "user_id")
    alias_fields = ("email", "name")

    @property
    def sign_in(self) -> Optional[SignIn]:
        return sign_in_for("production")

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        key = text(credentials.get("integration_key"))
        environment = text(credentials.get("environment")).lower() or "production"
        if not key:
            return False, "Paste the integration key of your Docusign app.", None
        if environment not in SERVERS:
            return False, "The environment is production or demo.", None
        return self._sign_in_now(
            sign_in_for(environment, key),
            environment=environment,
            # A name until ``_who`` has looked it up.
            account_name=text(credentials.get("docusign_account")),
        )

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        me = client.userinfo()
        accounts = me.get("accounts") or []
        wanted = text(credential.get("account_name")).lower()
        if wanted:
            hits = [
                a
                for a in accounts
                if wanted in (str(a["account_id"]), str(a["account_name"]).lower())
            ]
            if not hits:
                seen = ", ".join(str(a.get("account_name")) for a in accounts)
                raise ValueError(
                    f"The user is in no account '{credential['account_name']}'. There "
                    f"are: {seen}."
                )
        else:
            hits = [a for a in accounts if a.get("is_default")] or accounts
        if not hits:
            raise ValueError("The user has no Docusign account.")
        credential.update(
            user_id=text(me.get("sub")),
            name=text(me.get("name")),
            email=text(me.get("email")),
            account_id=text(hits[0].get("account_id")),
            account_name=text(hits[0].get("account_name")),
            base_uri=text(hits[0].get("base_uri")).rstrip("/"),
        )

    def _connected(self, credential: Dict[str, Any]) -> str:
        where = credential["account_name"]
        demo = " (demo)" if credential["environment"] == "demo" else ""
        return f"Docusign connected: {self.default_alias(credential)}, {where}{demo}"

    def operations(self) -> List[Operation]:
        return build_operations()
