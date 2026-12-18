# -*- coding: utf-8 -*-
"""
Tests for the prompt profiler (issue #322, P2).

Covers the token-volume profiler's aggregation over
the captured llm_calls table.
"""

import importlib
import os

from app.usage.llm_call_storage import LLMCallStorage, LLMCallRow

profiler = importlib.import_module("scripts.prompt_profile")


# ── percentile ───────────────────────────────────────────────────────────────


def test_percentile():
    assert profiler._percentile([], 0.5) == 0.0
    assert profiler._percentile([42], 0.95) == 42
    assert profiler._percentile([1, 2, 3, 4], 0.5) == 2.5
    assert profiler._percentile([10, 20, 30], 0.0) == 10
    assert profiler._percentile([10, 20, 30], 1.0) == 30


# ── aggregation ──────────────────────────────────────────────────────────────


def _seed(tmp_path):
    db = os.path.join(tmp_path, "llm_calls.db")
    s = LLMCallStorage(db_path=db)
    seed = [
        ("SELECT_ACTION_IN_TASK", 2500, 1800, 40, 1200),
        ("SELECT_ACTION_IN_TASK", 3100, 2000, 55, 1500),
        ("EVENT_STREAM_SUMMARIZATION", 5000, 4000, 400, 0),
    ]
    for name, lat, inp, out, cached in seed:
        s.insert(
            LLMCallRow(
                provider="gemini",
                model="gemini-2.5-pro",
                system_prompt="s",
                user_prompt="u",
                response="r",
                status="success",
                input_tokens=inp,
                output_tokens=out,
                cached_tokens=cached,
                latency_ms=lat,
                prompt_name=name,
            )
        )
    return db


def test_aggregate_groups_and_metrics(tmp_path):
    db = _seed(tmp_path)
    rows = profiler.load_rows(db, since=None)
    agg = profiler.aggregate(rows)

    by_name = {r["prompt_name"]: r for r in agg}
    assert set(by_name) == {"SELECT_ACTION_IN_TASK", "EVENT_STREAM_SUMMARIZATION"}

    task = by_name["SELECT_ACTION_IN_TASK"]
    assert task["calls"] == 2
    assert task["avg_input_tokens"] == 1900  # (1800+2000)/2
    # cache hit ratio = (1200+1500)/(1800+2000) = 2700/3800
    assert round(task["cache_hit_ratio"], 4) == round(2700 / 3800, 4)
    assert task["total_input_tokens"] == 3800
    assert task["total_output_tokens"] == 95
    assert task["errors"] == 0

    # Ranked by total input volume: summarization has 4000 input tokens.
    assert agg[0]["prompt_name"] == "EVENT_STREAM_SUMMARIZATION"


def test_load_rows_missing_db_is_empty():
    assert profiler.load_rows("/no/such/file.db", since=None) == []


def test_parse_since():
    from datetime import datetime

    assert profiler._parse_since(None) is None
    dt = profiler._parse_since("24h")
    assert isinstance(dt, datetime)


# ── prompt-audit views ───────────────────────────────────────────────────────


def test_split_sections():
    text = "<a>\none\n</a>\n\n---\n\n<b>\ntwo\n</b>\ntail"
    assert profiler.split_sections(text) == [
        ("a", "<a>\none\n</a>"),
        ("(other)", "\n\n---\n\n"),
        ("b", "<b>\ntwo\n</b>"),
        ("(other)", "\ntail"),
    ]
    # An inline mention is not a block; an unclosed block runs to the end.
    assert profiler.split_sections("see <a> here\n<c>\nopen") == [
        ("(other)", "see <a> here\n"),
        ("c", "<c>\nopen"),
    ]


def _decision(
    storage, *, user, inp, cached, task="s1", response="{}", model="m", metadata=None
):
    storage.insert(
        LLMCallRow(
            provider="p",
            model=model,
            system_prompt="<rules>\nr\n</rules>",
            user_prompt=user,
            response=response,
            status="success",
            input_tokens=inp,
            output_tokens=1,
            cached_tokens=cached,
            prompt_name="SELECT_ACTION",
            task_id=task,
            metadata=metadata or {},
        )
    )


def test_cache_report_splits_full_prompts_from_deltas(tmp_path):
    db = os.path.join(tmp_path, "llm_calls.db")
    s = LLMCallStorage(db_path=db)
    _decision(s, user="<event_stream>\ne\n</event_stream>", inp=1000, cached=100)
    _decision(s, user="10:00:00 [action_end]: ok", inp=2000, cached=1900)
    _decision(s, user="10:00:01 [action_end]: ok", inp=2000, cached=0)

    by_kind = {r["kind"]: r for r in profiler.cache_report(db, since=None)}
    assert by_kind["full"]["calls"] == 1 and by_kind["full"]["uncached_tokens"] == 900
    delta = by_kind["delta"]
    assert delta["calls"] == 2 and delta["uncached_tokens"] == 2100
    assert delta["misses"] == 1 and delta["miss_uncached_tokens"] == 2000


def test_section_report_measures_blocks_per_layout(tmp_path):
    db = os.path.join(tmp_path, "llm_calls.db")
    s = LLMCallStorage(db_path=db)
    _decision(
        s,
        user="<session>\nx\n</session>\n<event_stream>\ne\n</event_stream>",
        inp=9,
        cached=0,
    )
    _decision(s, user="10:00:00 [action_end]: ok", inp=9, cached=0)  # a delta: skipped

    (layout,) = profiler.section_report(db, since=None)
    assert layout["layout"] == "rules in system" and layout["rows"] == 1
    blocks = {(b["part"], b["block"]) for b in layout["blocks"]}
    assert blocks == {
        ("system", "rules"),
        ("user", "session"),
        ("user", "event_stream"),
    }


def test_duplication_report_finds_inputs_sent_again(tmp_path):
    import json

    db = os.path.join(tmp_path, "llm_calls.db")
    s = LLMCallStorage(db_path=db)
    content = "line of content " * 20
    reply = json.dumps(
        {"actions": [{"action_name": "write_file", "parameters": {"content": content}}]}
    )
    _decision(
        s, user="<event_stream>\ne\n</event_stream>", inp=9, cached=0, response=reply
    )
    _decision(
        s,
        user=f"10:00:00 [action_start]: {json.dumps(content)}",
        inp=9,
        cached=0,
        response=reply,
    )
    _decision(s, user="10:00:01 [action_end]: ok", inp=9, cached=0)
    _decision(
        s, user="10:00:02 [action_end]: other session", inp=9, cached=0, task="s2"
    )

    report = profiler.duplication_report(db, since=None)
    assert report["long_values_checked"] == 2
    assert report["resent_in_next_delta"] == 1


def test_reset_report_groups_requests_by_kind_and_reason(tmp_path):
    db = os.path.join(tmp_path, "llm_calls.db")
    s = LLMCallStorage(db_path=db)
    full = "<event_stream>\ne\n</event_stream>"
    _decision(
        s, user=full, inp=900, cached=0, metadata={"request": "full", "reason": "first"}
    )
    _decision(
        s,
        user=full,
        inp=800,
        cached=100,
        metadata={"request": "full", "reason": "skill"},
    )
    _decision(
        s, user=full, inp=700, cached=0, metadata={"request": "full", "reason": "skill"}
    )
    _decision(
        s,
        user=full,
        inp=500,
        cached=0,
        metadata={"request": "full", "reason": "first", "feedback": True},
    )
    _decision(s, user="delta", inp=50, cached=40, metadata={"request": "correction"})
    _decision(s, user=full, inp=10, cached=0)  # captured before the labels

    rows = {
        (r["request"], r["reason"]): r for r in profiler.reset_report(db, since=None)
    }
    assert rows[("full", "skill")]["calls"] == 2
    assert rows[("full", "skill")]["uncached_tokens"] == 1400
    assert rows[("full", "first")]["calls"] == 1
    assert rows[("full", "first (with feedback)")]["calls"] == 1
    assert rows[("correction", "")]["uncached_tokens"] == 10
    assert rows[("(unlabeled)", "")]["calls"] == 1


# ── per-task report (--tasks) ────────────────────────────────────────────────


def test_task_report_sums_each_run_and_joins_action_durations(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta

    db = os.path.join(tmp_path, "llm_calls.db")
    s = LLMCallStorage(db_path=db)
    t0 = datetime(2026, 12, 1, 10, 0, 0)

    def call(task, at_s, inp, cached, out, latency, metadata=None, session="chat-1"):
        s.insert(
            LLMCallRow(
                provider="anthropic",
                model="claude-sonnet-5-5",
                system_prompt="s",
                user_prompt="u",
                response="r",
                status="success",
                input_tokens=inp,
                output_tokens=out,
                cached_tokens=cached,
                cache_creation_tokens=10,
                latency_ms=latency,
                prompt_name="SUBAGENT_BROWSER_AGENT",
                task_id=task,
                session_id=session,
                metadata=metadata or {},
                timestamp=t0 + timedelta(seconds=at_s),
            )
        )

    call("sub_aaa", 2, 1000, 0, 50, 2000, {"request": "full", "reasoning": "low"})
    call("sub_aaa", 6, 1500, 900, 40, 1000, {"request": "delta", "reasoning": "low"})
    call("sub_aaa", 9, 1600, 1400, 30, 1000, {"request": "correction"})
    call("sub_bbb", 20, 500, 0, 20, 500)

    actions_db = os.path.join(tmp_path, "actions.db")
    with sqlite3.connect(actions_db) as conn:
        conn.execute(
            "CREATE TABLE action_items (id TEXT, name TEXT, status TEXT, "
            "item_type TEXT, session_id TEXT, created_at REAL, completed_at REAL)"
        )
        conn.executemany(
            "INSERT INTO action_items VALUES (?, ?, 'completed', ?, ?, ?, ?)",
            [
                ("1", "Mini browser click", "action", "sub_aaa", 100.0, 101.2),
                ("2", "Mini browser click", "action", "sub_aaa", 102.0, 102.8),
                ("3", "Reasoning", "reasoning", "sub_aaa", 103.0, 104.0),
            ],
        )

    report = {r["task_id"]: r for r in profiler.task_report(db, None, actions_db)}
    a = report["sub_aaa"]
    assert a["calls"] == 3
    assert a["corrections"] == 1 and a["full_requests"] == 1
    assert a["input_tokens"] == 4100
    assert a["uncached_input_tokens"] == 4100 - 2300
    assert a["cache_write_tokens"] == 30
    assert a["output_tokens"] == 120
    assert a["max_input_tokens"] == 1600
    assert a["llm_ms"] == 4000
    # From the first call's start (2 s - 2 s) to the last call's end (9 s).
    assert a["wall_ms"] == 9000
    assert a["non_llm_ms"] == 5000
    assert a["session_id"] == "chat-1"
    assert a["reasoning"] == {"low": 2}
    assert a["actions"] == {"Mini browser click": {"count": 2, "avg_ms": 1000}}
    assert report["sub_bbb"]["calls"] == 1
    assert report["sub_bbb"]["actions"] == {}
