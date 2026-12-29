"""Vercel provider: the user's own access token.

**Auth decision (README "three questions").** Vercel's OAuth ("Sign in with
Vercel") only proves who the user is: its scopes are ``openid``, ``email``
and ``profile``, and none of them reach projects or deployments. Vercel's
hosted agent server accepts approved clients only. An access token covers the
whole API, acts as the user, and can be limited to one team and an end date.

**Identity.** One account = one Vercel user in one team. The team is fixed
when connecting (the one the user typed, else their default team), so two
teams can be two accounts, while any action may still name another team.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from ...contracts import OAuthSpec, Operation
from .._shared import read_guidance
from .client import VercelClient, VercelCredential
from .operations import build_operations


def _text(value: Any) -> str:
    return (
        "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    )


class VercelProvider:
    id = "vercel"
    family = None  # standalone: no cross-provider alias sharing

    # ----- UI metadata -----
    display_name = "Vercel"
    description = "Projects, deployments, domains, variables, logs and traffic"
    auth_type = "token"
    icon = "Triangle"
    supports_listening = False
    fields = [
        {
            "key": "access_token",
            "label": "Access token",
            "placeholder": "vcp_...",
            "password": True,
        },
        {
            "key": "team",
            "label": "Team (optional)",
            "placeholder": "my-team",
            "optional": True,
        },
    ]
    connect_help = [
        "Open vercel.com/account/settings/tokens and sign in",
        "Create a token named CraftBot, with the scope set to your team or to "
        "your full account, and copy it",
        "Paste it here. To work in a team other than your default one, type "
        "the team name from its address: vercel.com/my-team",
    ]

    client_cls = VercelClient

    # ----- accounts -----

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        """``<user id>:<team id>``, lowercased."""
        if not isinstance(credential, dict):
            return None
        user = _text(credential.get("user_id"))
        team = _text(credential.get("team_id"))
        if not user:
            return team.lower() or None
        return (f"{user}:{team}" if team else user).lower()

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        for key in ("team_name", "username", "email"):
            value = _text(credential.get(key))
            if value:
                return value[:60]
        return None

    def oauth_spec(self) -> OAuthSpec:
        raise NotImplementedError("Vercel connects with an access token")

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return None  # access tokens do not rotate

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        token = (credentials.get("access_token") or "").strip()
        wanted = (credentials.get("team") or "").strip().strip("/")
        if not token:
            return False, "Paste your Vercel access token.", None
        # A dashboard address works too: vercel.com/my-team.
        wanted = wanted.rsplit("/", 1)[-1]
        credential = asdict(VercelCredential(access_token=token))
        client = self.build_client(credential, lambda _c: None)
        me = client._call("GET", "/v2/user", scoped=False)
        if "error" in me:
            body = me.get("details")
            error = body.get("error") if isinstance(body, dict) else None
            if isinstance(error, dict) and error.get("invalidToken"):
                return (
                    False,
                    "Vercel did not accept the token. Check that you copied all of it.",
                    None,
                )
            return False, f"Vercel sign-in failed: {me['error']}", None
        user = me["result"].get("user") or {}
        listed = client._call("GET", "/v2/teams", scoped=False, params={"limit": 100})
        teams = [] if "error" in listed else listed["result"].get("teams") or []
        team: Dict[str, Any] = {}
        if wanted:
            names = [
                t
                for t in teams
                if wanted.lower()
                in [_text(t.get(k)).lower() for k in ("id", "slug", "name")]
            ]
            if not names:
                known = ", ".join(_text(t.get("slug")) for t in teams) or "none"
                return (
                    False,
                    f"This token has no team named {wanted}. It can use: {known}.",
                    None,
                )
            team = names[0]
        else:
            default = _text(user.get("defaultTeamId"))
            team = next((t for t in teams if t.get("id") == default), {})
            if not team and len(teams) == 1:
                team = teams[0]
        credential.update(
            user_id=_text(user.get("id")),
            username=_text(user.get("username")),
            email=_text(user.get("email")),
            team_id=_text(team.get("id")),
            team_name=_text(team.get("name")) or _text(team.get("slug")),
        )
        who = credential["username"] or credential["email"] or "your account"
        where = f" in {credential['team_name']}" if credential["team_name"] else ""
        return True, f"Vercel connected: {who}{where}", credential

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
        return None  # Vercel sends events to public webhooks only
