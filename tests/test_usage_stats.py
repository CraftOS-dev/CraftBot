"""Settings > Data & Statistics: the `usage_stats_get` reply."""

from datetime import datetime, timedelta

import app.ui_layer.settings.usage_stats as usage_stats
from app.ui_layer.adapters.ws_lanes import GENERAL_LANE, message_lane
from app.usage.storage import UsageEvent, UsageStorage


def _event(at: datetime, input_tokens: int, output: int, cached: int) -> UsageEvent:
    return UsageEvent(
        service_type="llm",
        provider="test",
        model="test-model",
        input_tokens=input_tokens,
        output_tokens=output,
        cached_tokens=cached,
        timestamp=at,
    )


def _stats(tmp_path, monkeypatch, events, uptime=0.0):
    storage = UsageStorage(db_path=str(tmp_path / "usage.db"))
    for event in events:
        storage.insert_event(event)
    monkeypatch.setattr(usage_stats, "get_usage_storage", lambda: storage)
    return usage_stats.get_usage_stats(uptime)


def test_each_period_counts_only_its_window(tmp_path, monkeypatch):
    now = datetime.now()
    ages = [
        timedelta(minutes=10),
        timedelta(hours=5),
        timedelta(days=3),
        timedelta(days=20),
        timedelta(days=90),
    ]
    stats = _stats(
        tmp_path, monkeypatch, [_event(now - age, 100, 10, 40) for age in ages]
    )

    requests = {key: period["requests"] for key, period in stats["periods"].items()}
    assert requests == {"1h": 1, "1d": 2, "1w": 3, "1m": 4, "total": 5}
    assert set(stats["periods"]) == set(usage_stats.PERIODS)


def test_input_is_the_fresh_part_of_the_prompt(tmp_path, monkeypatch):
    now = datetime.now()
    stats = _stats(
        tmp_path,
        monkeypatch,
        [_event(now - timedelta(minutes=5), 1000, 50, 900), _event(now, 200, 30, 0)],
    )

    total = stats["periods"]["total"]
    assert total["inputTokens"] == 300  # 1200 prompt tokens, 900 of them cache reads
    assert total["cachedTokens"] == 900
    assert total["outputTokens"] == 80


def test_hourly_counts_requests_by_local_hour(tmp_path, monkeypatch):
    base = datetime.now().replace(minute=0, second=0, microsecond=0) - timedelta(days=2)
    events = [
        _event(base.replace(hour=9), 1, 1, 0),
        _event(base.replace(hour=9, minute=30), 1, 1, 0),
        _event(base.replace(hour=21), 1, 1, 0),
    ]
    stats = _stats(tmp_path, monkeypatch, events)

    hourly = stats["periods"]["1w"]["hourly"]
    assert len(hourly) == 24
    assert hourly[9] == 2
    assert hourly[21] == 1
    assert sum(hourly) == stats["periods"]["1w"]["requests"]


def test_no_usage_reads_as_zeros(tmp_path, monkeypatch):
    stats = _stats(tmp_path, monkeypatch, [], uptime=3725.0)

    assert stats["uptimeSeconds"] == 3725.0
    for period in stats["periods"].values():
        assert period == {
            "requests": 0,
            "inputTokens": 0,
            "outputTokens": 0,
            "cachedTokens": 0,
            "hourly": [0] * 24,
        }


def test_stats_requests_have_their_own_lane():
    lane = message_lane({"type": "usage_stats_get"})
    assert lane not in (GENERAL_LANE, message_lane({"type": "settings_get"}))
