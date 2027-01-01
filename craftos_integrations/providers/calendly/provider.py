"""Calendly provider: one-click sign-in, or a personal access token.

**Auth decision (README "three questions").** Calls act as the user, Calendly
counts its limits per user, and abuse is that user's. All three are "the
user's". Calendly lets every install register its own app, so one click works
without a shared one; that sign-in reaches the API through Calendly's hosted
server (see ``_hosted.py``) and covers most of it. A personal access token
goes to the API directly and covers all of it.

**Identity.** One account = one Calendly user.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._rest import RestProvider, text
from .client import CalendlyClient, tail
from .operations import build_operations


class CalendlyProvider(RestProvider):
    id = "calendly"
    display_name = "Calendly"
    description = "Meetings, booking links, availability, contacts and recaps"
    icon = "CalendarClock"
    fields = [
        {
            "key": "access_token",
            "label": "Personal access token",
            "placeholder": "Only needed without Calendly sign-in",
            "password": True,
        },
    ]
    connect_help = [
        "Easiest: click Use OAuth Instead, sign in to Calendly and click Connect",
        "To connect a second Calendly user, log out of calendly.com in your browser "
        "first",
        "With a token instead (it also opens custom links, holidays, limits and "
        "schedules): open calendly.com/integrations/api_webhooks, click Generate New "
        "Token, name it CraftBot, and paste it here",
    ]
    client_cls = CalendlyClient
    token_field = "access_token"
    token_name = "personal access token"

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        me = client._one("/users/me")
        credential.update(
            user_id=text(tail(me.get("uri"))),
            user_uri=text(me.get("uri")),
            name=text(me.get("name")),
            email=text(me.get("email")),
            organization=text(me.get("current_organization")),
            timezone=text(me.get("timezone")),
            booking_page=text(me.get("scheduling_url")),
        )
        if not credential["user_id"]:
            raise ValueError("Calendly did not say who signed in. Try again.")

    def operations(self) -> List[Operation]:
        return build_operations()
