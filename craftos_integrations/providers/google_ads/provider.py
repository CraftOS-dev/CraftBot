"""Google Ads provider: Google sign-in, one account per Google user.

Same sign-in as the other Google integrations (CraftBot's Google app with
PKCE; the user picks the account on Google's page), with the one permission
of Google Ads: ``adwords``.

Google ended developer tokens on 9 September 2026. What an app may do now
belongs to the Google Cloud project behind the sign-in, so users enter
nothing but their Google account.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._google import GoogleClientBinding, GoogleProviderBase
from .._shared import read_guidance
from .client import GoogleAdsClient
from .operations import build_operations

SCOPES = "https://www.googleapis.com/auth/adwords"


class BoundGoogleAdsClient(GoogleClientBinding, GoogleAdsClient):
    """GoogleAdsClient with per-account credential binding."""


class GoogleAdsProvider(GoogleProviderBase):
    id = "google_ads"
    display_name = "Google Ads"
    # ----- UI metadata -----
    description = "Campaigns, keywords, ads, budgets and ad reports"
    auth_type = "oauth"
    icon = "Megaphone"
    supports_listening = False
    connect_help = [
        "Click Sign in with Google Ads and choose the Google account that opens your "
        "Google Ads",
        "On Google's page, tick the Google Ads permission, then click Continue",
    ]

    scopes = SCOPES
    client_cls = BoundGoogleAdsClient

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)
