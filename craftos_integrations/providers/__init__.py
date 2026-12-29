"""Integrations providers — one folder per integration.

Each provider implements the ``Provider`` protocol from
``craftos_integrations.contracts`` and is host-blind: no imports from the
host application, no direct credential-file access (credentials are
injected by the core, refreshed tokens go back through ``persist``).

``default_providers()`` returns instances of every shipped provider —
what a host passes to ``IntegrationSystem(providers=...)``.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..contracts import Provider


def default_providers() -> List[Provider]:
    """Every shipped provider, in the order users see them: the most used
    first, with related tools together. A group sits where its most used tool
    belongs."""
    from .composio import ComposioProvider
    from .clickup import ClickUpProvider
    from .discord import DiscordProvider
    from .asana import AsanaProvider
    from .apollo import ApolloProvider
    from .calendly import CalendlyProvider
    from .dropbox import DropboxProvider
    from .databricks import DatabricksProvider
    from .elevenlabs import ElevenLabsProvider
    from .docusign import DocusignProvider
    from .evernote import EvernoteProvider
    from .figma import FigmaProvider
    from .cloudflare import CloudflareProvider
    from .github import GitHubProvider
    from .gmail import GmailProvider
    from .google_analytics import GoogleAnalyticsProvider
    from .google_calendar import GoogleCalendarProvider
    from .google_ads import GoogleAdsProvider
    from .google_docs import GoogleDocsProvider
    from .google_search_console import GoogleSearchConsoleProvider
    from .google_drive import GoogleDriveProvider
    from .google_sheets import GoogleSheetsProvider
    from .google_youtube import GoogleYoutubeProvider
    from .google_slides import GoogleSlidesProvider
    from .higgsfield import HiggsfieldProvider
    from .hubspot import HubSpotProvider
    from .jira import JiraProvider
    from .lark import LarkProvider
    from .lark_calendar import LarkCalendarProvider
    from .lark_drive import LarkDriveProvider
    from .line import LineProvider
    from .linear import LinearProvider
    from .linkedin import LinkedInProvider
    from .make import MakeProvider
    from .messenger import MessengerProvider
    from .zapier import ZapierProvider
    from .monday import MondayProvider
    from .n8n import N8nProvider
    from .notion import NotionProvider
    from .obsidian import ObsidianProvider
    from .outlook import OutlookProvider
    from .posthog import PostHogProvider
    from .slack import SlackProvider
    from .stripe import StripeProvider
    from .supabase import SupabaseProvider
    from .telegram_bot import TelegramBotProvider
    from .telegram_user import TelegramUserProvider
    from .twitter import TwitterProvider
    from .typeform import TypeformProvider
    from .vercel import VercelProvider
    from .wechat import WeChatProvider
    from .whatsapp_business import WhatsAppBusinessProvider
    from .whatsapp_web import WhatsAppWebProvider
    from .wispr_flow import WisprFlowProvider

    return [
        # Google
        GmailProvider(),
        GoogleCalendarProvider(),
        GoogleDriveProvider(),
        GoogleDocsProvider(),
        GoogleSheetsProvider(),
        GoogleSlidesProvider(),
        GoogleYoutubeProvider(),
        GoogleAnalyticsProvider(),
        GoogleSearchConsoleProvider(),
        GoogleAdsProvider(),
        # Chat
        WhatsAppWebProvider(),
        WhatsAppBusinessProvider(),
        WeChatProvider(),
        MessengerProvider(),
        TelegramBotProvider(),
        TelegramUserProvider(),
        DiscordProvider(),
        SlackProvider(),
        LineProvider(),
        # Social networks
        TwitterProvider(),
        LinkedInProvider(),
        # Mail and files
        OutlookProvider(),
        CalendlyProvider(),
        DropboxProvider(),
        # Code and hosting
        GitHubProvider(),
        CloudflareProvider(),
        DatabricksProvider(),
        SupabaseProvider(),
        N8nProvider(),
        VercelProvider(),
        PostHogProvider(),
        # Notes
        NotionProvider(),
        ObsidianProvider(),
        EvernoteProvider(),
        WisprFlowProvider(),
        # Work and projects
        AsanaProvider(),
        JiraProvider(),
        ClickUpProvider(),
        MondayProvider(),
        LinearProvider(),
        LarkProvider(),
        LarkCalendarProvider(),
        LarkDriveProvider(),
        # Design and media
        FigmaProvider(),
        HiggsfieldProvider(),
        ElevenLabsProvider(),
        # Payments and sales
        StripeProvider(),
        DocusignProvider(),
        HubSpotProvider(),
        TypeformProvider(),
        ApolloProvider(),
        ZapierProvider(),
        # Everything else
        MakeProvider(),
        ComposioProvider(),
    ]


# ════════════════════════════════════════════════════════════════════════
# Metadata registry
# ════════════════════════════════════════════════════════════════════════
#
# Providers are the enumeration and metadata source for everything
# user-facing. This is a cache of ``default_providers()`` for callers that
# want static metadata without a configured IntegrationSystem.
#
# Safe to cache: the instances hold no credential state (the core injects
# credentials per call), and the shipped provider set is fixed at import time.

_INSTANCES: Optional[Dict[str, Provider]] = None


def _instances() -> Dict[str, "Provider"]:
    global _INSTANCES
    if _INSTANCES is None:
        _INSTANCES = {p.id: p for p in default_providers()}
    return _INSTANCES


def provider_ids() -> List[str]:
    """Every shipped provider id, in ``default_providers()`` order."""
    return list(_instances().keys())


def get_provider(provider_id: str) -> Optional["Provider"]:
    """One shipped provider by id, or None. For static metadata only —
    use ``IntegrationSystem.registry`` for anything credential-bound."""
    return _instances().get(provider_id)
