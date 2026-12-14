# -*- coding: utf-8 -*-
"""
Video generation interface for CraftBot.

Re-exports VideoGenInterface from agent_core with CraftBot's usage reporting.
"""

from typing import Optional

from agent_core.core.impl.video_gen import VideoGenInterface as _VideoGenInterface
from agent_core.core.hooks.types import UsageEventData


async def _report_usage(event: UsageEventData) -> None:
    from app.usage import get_usage_reporter

    await get_usage_reporter().report(event)


class VideoGenInterface(_VideoGenInterface):
    """VideoGenInterface configured with CraftBot's usage reporting."""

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
