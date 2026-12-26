"""Google Slides provider: Google sign-in, one account per Google user.

Same sign-in as the other Google integrations (CraftBot's Google app with
PKCE; the user picks the account on Google's page). The Drive permission is
the one CraftBot's Google Drive and Docs already ask for. The Slides API
accepts it, and finding, copying, exporting and sharing files needs it.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._google import GoogleClientBinding, GoogleProviderBase
from .._google_common import DRIVE_SCOPES
from .._shared import read_guidance
from .client import GoogleSlidesClient
from .operations import build_operations


class BoundGoogleSlidesClient(GoogleClientBinding, GoogleSlidesClient):
    """GoogleSlidesClient with per-account credential binding."""


class GoogleSlidesProvider(GoogleProviderBase):
    id = "google_slides"
    display_name = "Google Slides"
    # ----- UI metadata -----
    description = "Presentations: slides, texts, pictures, tables and charts"
    auth_type = "oauth"
    icon = "Presentation"
    supports_listening = False
    connect_help = [
        "Click Sign in with Google Slides and choose your Google account",
        "On Google's page, allow access to your Drive files, then click Continue",
    ]

    scopes = DRIVE_SCOPES
    client_cls = BoundGoogleSlidesClient

    def operations(self) -> List[Operation]:
        return build_operations()

    def guidance(self) -> str:
        return read_guidance(__file__)
