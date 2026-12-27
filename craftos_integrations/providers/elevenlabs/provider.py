"""ElevenLabs provider: the user's own API key.

**Auth decision (README "three questions").** Generation bills the
connecting account's credits, so the key must be the user's. ElevenLabs also
runs an OAuth server, but it takes no open client registration (a client id
is a metadata document hosted on our own domain) and its scopes leave out
music, sound effects, dubbing and transcription. The API key covers all of
them, never expires and connects in one paste.

**Identity.** One account = one ElevenLabs user in one workspace, read from
``/v1/user``. A key without the user permission still works for everything
it allows, so it connects under a fingerprint of the key instead.
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...contracts import OAuthSpec, Operation
from .._shared import read_guidance
from .client import ElevenLabsClient, ElevenLabsConfig, ElevenLabsCredential
from .operations import build_operations


def _text(value: Any) -> str:
    return (
        "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    )


class ElevenLabsProvider:
    id = "elevenlabs"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "ElevenLabs"
    description = "Speech, voices, music, transcripts, dubbing and voice agents"
    auth_type = "token"
    icon = "AudioLines"
    supports_listening = False
    fields = [
        {
            "key": "api_key",
            "label": "API key",
            "placeholder": "sk_...",
            "password": True,
        }
    ]
    connect_help = [
        "Open elevenlabs.io/app/developers/api-keys and sign in",
        "Click Create API key, name it CraftBot, and give it access to all "
        "endpoints (or only the ones CraftBot may use)",
        "Copy the key and paste it here",
    ]

    config_class = ElevenLabsConfig
    config_fields = [
        {
            "key": "default_voice",
            "label": "Default voice ID",
            "type": "text",
            "placeholder": "JBFqnCBsd6RMkjVDRZzb",
            "help": "Used when a request names no voice. Leave empty to use the "
            "first voice in your account.",
        },
        {
            "key": "speech_model",
            "label": "Speech model ID",
            "type": "text",
            "help": "Leave empty to use the ElevenLabs default.",
        },
        {
            "key": "transcription_model",
            "label": "Transcription model ID",
            "type": "text",
            "help": "Leave empty to use the latest Scribe model.",
        },
    ]

    client_cls = ElevenLabsClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        """``<user_id>:<workspace_id>``, or the key's fingerprint."""
        if not isinstance(credential, dict):
            return None
        user = _text(credential.get("user_id"))
        workspace = _text(credential.get("workspace_id"))
        if user:
            return (f"{user}:{workspace}" if workspace else user).lower()
        fingerprint = _text(credential.get("fingerprint"))
        return f"key:{fingerprint}".lower() if fingerprint else None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        for key in ("email", "name"):
            value = _text(credential.get(key))
            if value:
                return value[:60]
        return None

    def oauth_spec(self) -> OAuthSpec:
        raise NotImplementedError("ElevenLabs connects with an API key")

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return None  # API keys do not expire

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        key = (credentials.get("api_key") or "").strip()
        if not key:
            return False, "Paste your ElevenLabs API key.", None
        credential = asdict(
            ElevenLabsCredential(
                api_key=key,
                fingerprint=hashlib.sha256(key.encode("utf-8")).hexdigest()[:16],
            )
        )
        probe = self.build_client(credential, lambda _c: None)
        result = probe._call("GET", "/v1/user")
        if "error" in result:
            body = result.get("details")
            detail = body.get("detail") if isinstance(body, dict) else None
            if (
                isinstance(detail, dict)
                and detail.get("status") == "missing_permissions"
            ):
                return (
                    True,
                    "ElevenLabs connected. This key cannot read the account, so "
                    "the plan and remaining credits will not show.",
                    credential,
                )
            if isinstance(detail, dict) and detail.get("status") == "invalid_api_key":
                return False, "Invalid API key. Check that you copied all of it.", None
            return False, f"ElevenLabs sign-in failed: {result['error']}", None
        user = result["result"]
        credential.update(
            user_id=_text(user.get("user_id")),
            workspace_id=_text(user.get("workspace_id")),
            email=_text(user.get("email")),
            name=_text(user.get("first_name")),
        )
        who = credential["email"] or credential["name"] or "your account"
        plan = _text((user.get("subscription") or {}).get("tier"))
        return (
            True,
            f"ElevenLabs connected: {who}" + (f" ({plan} plan)" if plan else ""),
            credential,
        )

    # ----- agent surface -----

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)

    def make_listener(
        self,
        client: Any,
        cursor: Optional[Dict[str, Any]],
        emit: Callable[[Dict[str, Any]], Awaitable[None]],
    ) -> None:
        return None  # ElevenLabs sends events to public webhooks only
