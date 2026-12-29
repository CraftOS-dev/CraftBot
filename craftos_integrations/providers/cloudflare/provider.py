"""Cloudflare provider: one-click sign-in, or the user's own API token.

**Auth decision (README "three questions").** Requests act as the user, count
against the user's own rate limit, and misuse is held against the user's
account, so a sign-in with CraftBot as the client is the right default.
Cloudflare offers no open OAuth for its REST API, but its hosted server does:
each install registers its own client there (PKCE, no secret) and the user
picks the permissions on Cloudflare's page. ``_transport.py`` explains how
requests travel through it.

An API token is the second path: for people who want to limit CraftBot to
some domains, and for uploads over 15 MB.

**Identity.** Sign-in: Cloudflare's user id. Token: the user id when the token
may read it, else the account it works in, else a fingerprint of the token.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import asdict, dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

from ...contracts import OAuthSpec, Operation
from ...credentials_store import load_credential, remove_credential, save_credential
from ...oauth_flow import REDIRECT_URI, OAuthFlow
from .._shared import read_guidance
from ._transport import (
    AUTHORIZE_URL,
    HOSTED,
    METADATA_URL,
    REGISTER_URL,
    TOKEN_URL,
    CloudflareCredential,
    CloudflareError,
    Transport,
)
from .client import CloudflareClient, clean
from .operations import build_operations

REGISTRATION_FILE = "cloudflare_client.json"

# Reads CraftBot's actions use. Cloudflare's page preselects read permissions
# at most, so this makes the page start useful; the user adds the rest with
# Full access. Names Cloudflare no longer has are left out at sign-in.
READS = (
    "user:read",
    "account:read",
    "offline_access",
    "zone.read",
    "dns.read",
    "zone-settings.read",
    "zone-waf.read",
    "dynamic-redirect.read",
    "firewall-services.read",
    "analytics.read",
    "account-analytics.read",
    "workers-scripts.read",
    "workers-observability.read",
    "page.read",
    "workers-r2.read",
    "workers-r2-bucket-item.read",
    "workers-kv-storage.read",
    "d1.read",
    "argotunnel.read",
    "teams-connector-cloudflared.read",
    "email-routing-rule.read",
    "email-routing-address.read",
    "access-audit-log.read",
)


@dataclass
class CloudflareRegistration:
    client_id: str = ""
    redirect_uri: str = ""
    registered_at: float = 0.0


def _text(value: Any) -> str:
    return (
        "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    )


def _client_id() -> str:
    """This install's client id at Cloudflare, registering one if needed."""
    saved = load_credential(REGISTRATION_FILE, CloudflareRegistration)
    if saved and saved.client_id and saved.redirect_uri == REDIRECT_URI:
        return saved.client_id
    response = httpx.request(
        "POST",
        REGISTER_URL,
        json={
            "client_name": "CraftBot",
            "redirect_uris": [REDIRECT_URI],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        timeout=30.0,
    )
    data = response.json() if response.status_code in (200, 201) else {}
    if not data.get("client_id"):
        raise RuntimeError(f"registration failed ({response.status_code})")
    save_credential(
        REGISTRATION_FILE,
        CloudflareRegistration(data["client_id"], REDIRECT_URI, time.time()),
    )
    return data["client_id"]


def _scopes() -> str:
    """READS that Cloudflare still offers: an unknown one ends the sign-in."""
    try:
        response = httpx.request("GET", METADATA_URL, timeout=30.0)
        offered = set(response.json().get("scopes_supported") or [])
    except (httpx.HTTPError, ValueError, AttributeError):
        offered = set()
    return " ".join(s for s in READS if s in offered)


class CloudflareProvider:
    id = "cloudflare"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Cloudflare"
    description = "Domains, DNS, security, Workers, sites, storage and tunnels"
    auth_type = "both"
    icon = "Cloud"
    supports_listening = False
    fields = [
        {
            "key": "api_token",
            "label": "API token",
            "placeholder": "Only needed without Cloudflare sign-in",
            "password": True,
        },
        {
            "key": "account_id",
            "label": "Account ID (optional)",
            "placeholder": "023e105f4ecef8ad9ca31a8372d0c353",
            "optional": True,
        },
    ]
    connect_help = [
        "Easiest: click Use OAuth Instead. On Cloudflare's page set Base scopes to Full "
        "access (or Read only), then Continue and approve",
        "To connect a second Cloudflare user, log out of dash.cloudflare.com in "
        "your browser first",
        "With a token instead: open dash.cloudflare.com/profile/api-tokens, create "
        "a token with the permissions CraftBot may use, and paste it here",
    ]

    client_cls = CloudflareClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        """The user id; else the account; else the token's fingerprint."""
        if not isinstance(credential, dict):
            return None
        user = _text(credential.get("user_id"))
        if user:
            return user.lower()
        account = _text(credential.get("account_id"))
        if account:
            return f"account:{account}".lower()
        token = _text(credential.get("access_token"))
        if token and credential.get("kind") != "oauth":
            return "token:" + hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
        return None

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        for key in ("email", "account_name"):
            value = _text(credential.get(key))
            if value:
                return value[:60]
        return None

    def oauth_spec(self) -> OAuthSpec:
        return OAuthSpec(
            authorize_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            scopes=READS,
            extra_authorize_params={"resource": HOSTED},
            has_chooser=False,  # signs in the browser's Cloudflare session
        )

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        holder: Dict[str, Any] = {}
        client = self.build_client(credential, holder.update)
        done = await asyncio.to_thread(client._transport.refresh)
        return holder or None if done else None

    # ----- connect -----

    @staticmethod
    def _pick_account(
        client: CloudflareClient, credential: Dict[str, Any], wanted: str = ""
    ) -> None:
        """Fill in the account to work in: the named one, else the first."""
        found = client._call("GET", "/accounts", params={"per_page": 50})
        rows = [] if "error" in found else found["result"] or []
        match = next((a for a in rows if a.get("id") == wanted), None)
        if not wanted and rows:
            match = rows[0]
        credential["account_id"] = wanted or _text((match or {}).get("id"))
        credential["account_name"] = _text((match or {}).get("name"))

    async def run_login(self) -> Tuple[Optional[str], Optional[Dict[str, Any]], str]:
        try:
            client_id = await asyncio.to_thread(_client_id)
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            return None, None, f"Could not reach Cloudflare sign-in: {e}"
        flow = OAuthFlow(
            client_id_literal=client_id,
            auth_url=AUTHORIZE_URL,
            token_url=TOKEN_URL,
            scopes=await asyncio.to_thread(_scopes),
            use_pkce=True,
            extra_auth_params={"resource": HOSTED},
            token_extra_params={"resource": HOSTED},
        )
        result = await flow.run()
        token = result.get("access_token") or ""
        if not token:
            # Cloudflare may have forgotten this registration: make a new one
            # on the next try.
            await asyncio.to_thread(remove_credential, REGISTRATION_FILE)
            reason = result.get("error") or "no token returned"
            return None, None, f"Cloudflare sign-in failed: {reason}"
        lifetime = float(result.get("expires_in") or 0)
        credential = asdict(
            CloudflareCredential(
                kind="oauth",
                access_token=token,
                refresh_token=result.get("refresh_token") or "",
                token_expiry=time.time() + lifetime if lifetime else 0.0,
                client_id=client_id,
            )
        )
        try:
            message = await asyncio.to_thread(self._describe_sign_in, credential)
        except CloudflareError as e:
            return None, None, f"Cloudflare sign-in failed: {e}"
        return self.identity_of(credential), credential, message

    def _describe_sign_in(self, credential: Dict[str, Any]) -> str:
        """Who signed in, and the account to start in."""
        client = self.build_client(credential, credential.update)
        who = json.loads(client._transport.tool("whoami", {}) or "{}")
        credential["user_id"] = _text(who.get("id"))
        credential["email"] = _text(who.get("email")) or _text(who.get("name"))
        self._pick_account(client, credential)
        return f"Cloudflare connected: {credential['email'] or 'your account'}"

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        token = (credentials.get("api_token") or "").strip()
        account = (credentials.get("account_id") or "").strip()
        if not token:
            return (
                False,
                "Paste an API token, or click Use OAuth Instead to sign in.",
                None,
            )
        credential = asdict(CloudflareCredential(kind="token", access_token=token))
        client = self.build_client(credential, lambda _c: None)
        # User tokens and account tokens are checked at different addresses.
        checks = ["/user/tokens/verify"]
        if account:
            checks.append(f"/accounts/{account}/tokens/verify")
        for path in checks:
            try:
                reply = Transport(client._cred, lambda _c: None).send("GET", path)
                break
            except CloudflareError as e:
                if not e.status:
                    return False, str(e), None  # never reached Cloudflare
        else:
            message = (
                "Cloudflare did not accept the token. Check that you copied it all."
            )
            if not account:
                message += " For an account token, fill in the Account ID too."
            return False, message, None
        state = (reply.body or {}).get("result") or {}
        if state.get("status") not in (None, "active"):
            return False, f"This API token is {state['status']}.", None
        me = client._call("GET", "/user")
        if "error" not in me:
            credential["user_id"] = _text(me["result"].get("id"))
            credential["email"] = _text(me["result"].get("email"))
        self._pick_account(client, credential, account)
        who = credential["email"] or credential["account_name"] or "API token"
        return True, f"Cloudflare connected: {who}", clean(credential)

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
        return None  # Cloudflare sends events to public webhooks only
