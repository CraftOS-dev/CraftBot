"""Wispr Flow provider: one-click sign-in, or an API key for speech to text.

**Auth decision (README "three questions").** Wispr Flow has two services.
The user's own meetings, notes, calendar and tasks open with a sign-in; every
install registers its own app, so one click works without a shared one. The
dictation API takes an API key from the developer platform, which bills its
owner, so the user brings their own.

**Identity.** Signed in: the Wispr Flow user. With a key: the key itself,
since the dictation API says nothing about its owner. Both can be connected
at the same time, as two accounts.
"""

from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from ...contracts import Operation
from .._rest import RestProvider, text
from .client import WisprFlowClient, claims_of
from .operations import build_operations


class WisprFlowProvider(RestProvider):
    id = "wispr_flow"
    display_name = "Wispr Flow"
    description = "Meeting notes, transcripts, notes, tasks and speech to text"
    icon = "AudioWaveform"
    fields = [
        {
            "key": "api_key",
            "label": "API key",
            "placeholder": "Only to turn audio files into text",
            "password": True,
        },
    ]
    connect_help = [
        "For your meetings, notes, calendar and tasks: click Use OAuth Instead and "
        "sign in to Wispr Flow. Notetaker must be on in Wispr Flow's settings",
        "To turn audio files into text: open platform.wisprflow.ai, go to API Keys, "
        "click Create new key, and paste it here. It bills your own credits",
        "You can connect both, one after the other",
    ]
    client_cls = WisprFlowClient

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        user = text(credential.get("user_id")) or text(credential.get("email"))
        if user:
            return user.lower()
        key = text(credential.get("access_token"))
        if key and credential.get("kind") != "oauth":
            return "key:" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        return None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        named = super().default_alias(credential)
        if named or not isinstance(credential, dict):
            return named
        return "Speech to text" if credential.get("access_token") else None

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        if credential.get("kind") != "oauth":
            client.check_key()
            return
        about = client._tool("get_account_info")
        about = about if isinstance(about, dict) else {"name": about}
        claims = claims_of(credential["access_token"])
        name = about.get("name") or about.get("display_name") or claims.get("name")
        email = about.get("email") or claims.get("email")
        user = about.get("user_id") or about.get("id") or claims.get("sub")
        credential.update(
            user_id=text(user) or text(email) or text(name),
            name=text(name),
            email=text(email),
        )

    def operations(self) -> List[Operation]:
        return build_operations()
