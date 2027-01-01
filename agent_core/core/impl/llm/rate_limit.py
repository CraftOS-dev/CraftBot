# -*- coding: utf-8 -*-
"""Growing pauses while a provider refuses requests for coming too fast.

Such a limit usually clears within a minute, so the agent waits and asks
again instead of failing its run. The provider's own hint (Retry-After) is
not used: many send none, or one that is wrong.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any, Awaitable, Callable

from agent_core.core.impl.llm.errors import LLMRateLimitedError
from agent_core.utils.logger import logger

#: Seconds before each new try: about ten minutes in all, then the error stands.
PAUSES = (2, 4, 8, 16, 32) + (60,) * 9


async def wait_out_rate_limit(
    call: Callable[..., Awaitable[Any]], *args: Any, **kwargs: Any
) -> Any:
    """``await call(...)``, again after a pause while it is rate-limited.

    A pause holds no thread and ends at once when the turn is stopped.
    """
    for pause in PAUSES:
        try:
            return await call(*args, **kwargs)
        except LLMRateLimitedError as e:
            # Up to a quarter longer, so waiting sessions do not return together.
            pause *= random.uniform(1, 1.25)
            logger.warning(f"[LLM] Rate limited, trying again in {pause:.0f}s: {e}")
            await asyncio.sleep(pause)
    return await call(*args, **kwargs)


def leave_rate_limits_to_caller(client: Any) -> None:
    """Stop an OpenAI or Anthropic SDK client from retrying a 429 itself.

    The SDK would sleep on one of the few AI call threads for as long as the
    provider asks. Its retries of other errors stay.
    """
    client = getattr(client, "_inner", client)  # ChatGPTSubscriptionClient
    should_retry = getattr(client, "_should_retry", None)
    if should_retry is not None:
        client._should_retry = lambda response: (
            response.status_code != 429 and should_retry(response)
        )
