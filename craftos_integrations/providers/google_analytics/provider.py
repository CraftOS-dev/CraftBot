"""Google Analytics provider: Google sign-in, one account per Google user.

Same sign-in as the other Google integrations (CraftBot's Google app with
PKCE; the user picks the account on Google's page). Two permissions:

- ``analytics.readonly``: reports, realtime, and reading the setup.
- ``analytics.edit``: changing properties, streams, key events and
  definitions. It does not cover reports, so both are needed.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._google import GoogleClientBinding, GoogleProviderBase
from .._shared import read_guidance
from .client import GoogleAnalyticsClient
from .operations import build_operations

SCOPES = (
    "https://www.googleapis.com/auth/analytics.readonly "
    "https://www.googleapis.com/auth/analytics.edit"
)


class BoundGoogleAnalyticsClient(GoogleClientBinding, GoogleAnalyticsClient):
    """GoogleAnalyticsClient with per-account credential binding."""


class GoogleAnalyticsProvider(GoogleProviderBase):
    id = "google_analytics"
    display_name = "Google Analytics"
    # ----- UI metadata -----
    description = "Traffic reports, realtime, funnels and property setup"
    auth_type = "oauth"
    icon = "BarChart3"
    supports_listening = False
    connect_help = [
        "Click Sign in with Google Analytics and choose the Google account that "
        "can open your Analytics",
        "On Google's page, tick every permission, then click Continue",
    ]

    scopes = SCOPES
    client_cls = BoundGoogleAnalyticsClient

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)
