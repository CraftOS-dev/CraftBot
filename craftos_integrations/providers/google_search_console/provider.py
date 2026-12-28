"""Google Search Console provider: Google sign-in, one account per Google user.

Same sign-in as the other Google integrations (CraftBot's Google app with
PKCE; the user picks the account on Google's page). Two permissions:

- ``webmasters``: reports, page inspection, sitemaps and the list of sites.
- ``siteverification``: prove that the user owns a site, and manage owners.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._google import GoogleClientBinding, GoogleProviderBase
from .._shared import read_guidance
from .client import GoogleSearchConsoleClient
from .operations import build_operations

SCOPES = (
    "https://www.googleapis.com/auth/webmasters "
    "https://www.googleapis.com/auth/siteverification"
)


class BoundGoogleSearchConsoleClient(GoogleClientBinding, GoogleSearchConsoleClient):
    """GoogleSearchConsoleClient with per-account credential binding."""


class GoogleSearchConsoleProvider(GoogleProviderBase):
    id = "google_search_console"
    display_name = "Google Search Console"
    # ----- UI metadata -----
    description = "Google Search traffic, indexing problems and sitemaps"
    auth_type = "oauth"
    icon = "Search"
    supports_listening = False
    connect_help = [
        "Click Sign in with Google Search Console and choose the Google account that "
        "can open your sites there",
        "On Google's page, tick every permission, then click Continue",
    ]

    scopes = SCOPES
    client_cls = BoundGoogleSearchConsoleClient

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)
