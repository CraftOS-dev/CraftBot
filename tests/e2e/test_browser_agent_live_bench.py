"""Browser-agent benchmark, tier 2: the real agent and model on the bench site.

Tier 1 (tests/bench) scripts the model, so it measures context size and
engine time for a fixed number of calls. This tier lets the configured model
decide. It measures how many calls a web task really takes, with its tokens,
cache use, time and success, in two ways:

- ``direct``: the chat agent drives the Mini Browser itself;
- ``delegate``: the chat agent is told to hand the task to ``browser_agent``
  (plan Phase 4.4: is delegating cheaper end to end?).

Opt-in and paid (real LLM calls). Run under an isolated home so the usage
databases hold only this run:

    CRAFTBOT_HOME=/tmp/bench-home python -m pytest --live-state -m live \\
        tests/e2e/test_browser_agent_live_bench.py -s

Environment: ``BENCH_LIVE_REPEATS`` (default 1), ``BENCH_LIVE_TASKS`` (a
comma-separated subset), ``BENCH_LIVE_MODES`` (direct, delegate or both),
``BENCH_LABEL`` (results file name, default "live"). Results go to tests/bench/results/<label>.json; per call they come
from llm_calls.db through ``scripts/prompt_profile.task_report``.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import statistics
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List

import pytest

from tests.bench.site import build_site
from tests.bench.tasks import TASKS
from tests.e2e._harness.helpers import build_agent, run_scenario
from tests.e2e._harness.trace import format_agent_trace

pytestmark = pytest.mark.live

RESULTS_DIR = Path(__file__).resolve().parents[1] / "bench" / "results"
LABEL = os.environ.get("BENCH_LIVE_LABEL") or os.environ.get("BENCH_LABEL") or "live"
REPEATS = max(1, int(os.environ.get("BENCH_LIVE_REPEATS", "1")))
_ONLY = {
    n.strip() for n in os.environ.get("BENCH_LIVE_TASKS", "").split(",") if n.strip()
}
SELECTED = [t for t in TASKS if not _ONLY or t.name in _ONLY]
MODES = tuple(
    m.strip()
    for m in os.environ.get("BENCH_LIVE_MODES", "direct,delegate").split(",")
    if m.strip() in ("direct", "delegate")
) or ("direct", "delegate")


def _message(task, url: str, mode: str) -> str:
    where = f"The site is the Bench Shop at {url} (a local test site)."
    if mode == "delegate":
        return (
            f"{where} Use spawn_subagent with agent_type 'browser_agent' for this "
            f"web task, then tell me the answer: {task.query}"
        )
    return f"{where} Use the Mini Browser yourself for this task: {task.query}"


def _usage_since(start: datetime) -> Dict[str, Any]:
    """Every call captured since ``start``: totals, and per task id."""
    profile = importlib.import_module("scripts.prompt_profile")
    db = profile._default_db_path()
    report = profile.task_report(db, start - timedelta(seconds=1))
    totals = {
        key: sum(r[key] for r in report)
        for key in (
            "calls",
            "input_tokens",
            "cached_tokens",
            "uncached_input_tokens",
            "output_tokens",
            "llm_ms",
        )
    }
    totals["tasks"] = [
        {
            k: r[k]
            for k in ("task_id", "prompt_name", "calls", "input_tokens", "reasoning")
        }
        for r in report
    ]
    return totals


@pytest.fixture(scope="module")
def site():
    server = build_site()
    yield server
    server.close()


@pytest.fixture(scope="module")
def results():
    collected: Dict[str, Dict[str, Any]] = {}
    yield collected
    if collected:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        path = RESULTS_DIR / f"{LABEL}.json"
        path.write_text(json.dumps(collected, indent=2), encoding="utf-8")
        print(f"\n[live bench] wrote {path}")


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("task", SELECTED, ids=[t.name for t in SELECTED])
def test_live_bench(task, mode, site, results):
    runs: List[Dict[str, Any]] = []
    for _ in range(REPEATS):
        agent = build_agent()
        start = datetime.now()
        began = time.perf_counter()
        asyncio.run(
            run_scenario(
                agent,
                _message(task, site.url("/shop"), mode),
                max_iterations=80,
                per_iter_timeout=180.0,
            )
        )
        wall = time.perf_counter() - began
        trace = format_agent_trace(agent)
        usage = _usage_since(start)
        runs.append(
            {
                "success": task.expected in trace,
                "wall_s": round(wall, 1),
                **usage,
            }
        )

    def median(key: str) -> float:
        return statistics.median(r[key] for r in runs)

    summary = {
        "runs": runs,
        "succeeded": sum(1 for r in runs if r["success"]),
        "median_calls": median("calls"),
        "median_input_tokens": median("input_tokens"),
        "median_uncached_input_tokens": median("uncached_input_tokens"),
        "median_output_tokens": median("output_tokens"),
        "median_wall_s": median("wall_s"),
    }
    results[f"{task.name}:{mode}"] = summary
    print(
        f"\n[live bench] {task.name} ({mode}): {json.dumps({k: v for k, v in summary.items() if k != 'runs'})}"
    )
    assert summary["succeeded"] == REPEATS, (
        f"{task.name} ({mode}) failed: see the trace log"
    )
