# -*- coding: utf-8 -*-
"""
Image generation interface for CraftBot.

Re-exports ImageGenInterface from agent_core with CraftBot's usage reporting.
"""

from typing import Optional

from agent_core.core.impl.image_gen import ImageGenInterface as _ImageGenInterface
from agent_core.core.hooks.types import UsageEventData


async def _report_usage(event: UsageEventData) -> None:
    from app.usage import get_usage_reporter

    await get_usage_reporter().report(event)


class ImageGenInterface(_ImageGenInterface):
    """ImageGenInterface configured with CraftBot's usage reporting."""

    def __init__(
        self,
        *,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        deferred: bool = False,
    ) -> None:
        super().__init__(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
            deferred=deferred,
            report_usage=_report_usage,
        )
