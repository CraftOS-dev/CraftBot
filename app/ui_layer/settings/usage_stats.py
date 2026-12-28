"""Settings > Data & Statistics: uptime and LLM usage per period.

Requests and tokens come from the usage store (app/usage/storage.py), which
records every LLM call, so each period covers all history, not only the
current run.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from app.usage.storage import get_usage_storage

# The periods the tab offers; None is all time.
PERIODS: Dict[str, Optional[timedelta]] = {
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "1w": timedelta(weeks=1),
    "1m": timedelta(days=30),
    "total": None,
}


def get_usage_stats(uptime_seconds: float) -> Dict[str, Any]:
    """The `usage_stats_get` reply. Blocking (SQLite): run it in a thread.

    A call's input tokens count its whole prompt, cache reads included, so
    `inputTokens` is the part sent fresh (input minus cached) and the three
    token figures add up to everything the model read and wrote.
    """
    storage = get_usage_storage()
    now = datetime.now()
    periods: Dict[str, Any] = {}
    for key, span in PERIODS.items():
        start = now - span if span else None
        end = now if span else None
        summary = storage.get_usage_summary(start, end)
        cached = summary["total_cached_tokens"]
        periods[key] = {
            "requests": summary["total_calls"],
            "inputTokens": max(0, summary["total_input_tokens"] - cached),
            "outputTokens": summary["total_output_tokens"],
            "cachedTokens": cached,
            "hourly": storage.get_hourly_distribution(start, end),
        }
    return {"uptimeSeconds": uptime_seconds, "periods": periods}
