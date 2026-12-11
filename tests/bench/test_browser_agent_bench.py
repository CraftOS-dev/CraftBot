"""Browser-agent benchmark, tier 1: deterministic and offline.

The real ``browser_agent`` sub-agent drives the real Mini Browser on the
benchmark site (``tests/bench/site.py``), with real actions, router, event
stream and sub-agent runner. Only the model is scripted (``driver.Policy``).

Measured per task:
- every request's size as the provider would receive it (system prompt +
  history + new turn, in characters and tiktoken tokens);
- the number of requests;
- the browser's time per operation, split into act / settle / nav / data /
  observe (``app.mini_browser.timing``);
- page-view sizes;
- wall time and the task's outcome.

The scripted model fixes how many requests a task takes in a given mode, so
this tier measures context size and engine time. Real call counts and
success come from the live tier (``tests/e2e/test_browser_agent_live_bench.py``).

Run (opt-in, needs Chromium):

    python -m pytest -m bench tests/bench -q -s

Variants, through the environment:
- ``BENCH_LABEL``: the results file name (default "current");
- ``BENCH_HUMANLIKE``: on | off (default: the shipped setting);
- ``BENCH_CHAINS``: 1 sends each turn as one chain of actions;
- ``BENCH_TASKS``: a comma-separated subset of task names.

Results go to ``tests/bench/results/<label>.json``. When
``tests/bench/baselines/baseline.json`` exists, a comparison table is written
next to the results and printed.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import Mock

import pytest

from agent_core import load_actions_from_directories, registry_instance
from agent_core.core.action import Action
from agent_core.core.impl.action import router as router_module
from agent_core.core.impl.action.manager import ActionManager
from app.event_stream import EventStreamManager
from app.internal_action_interface import InternalActionInterface
from app.mini_browser import config as mb_config
from app.mini_browser import host as host_module
from app.mini_browser import timing
from app.mini_browser.config import MiniBrowserSettings
from app.mini_browser.fleet import BrowserFleet
from app.mini_browser.host import MiniBrowserHost
from app.subagent import SubAgentManager
from tests.bench.driver import BenchLLM, Policy
from tests.bench.site import build_site
from tests.bench.tasks import TASKS, BenchTask
from tests.mini_browser_fixtures import import_playwright_or_skip

pytestmark = pytest.mark.bench

REPO_ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
RESULTS_DIR = HERE / "results"
BASELINE = HERE / "baselines" / "baseline.json"
PARENT = "bench-chat"


def _variant() -> SimpleNamespace:
    humanlike_env = os.environ.get("BENCH_HUMANLIKE", "").strip().lower()
    humanlike = (
        MiniBrowserSettings().humanlike
        if humanlike_env not in ("on", "off")
        else humanlike_env == "on"
    )
    return SimpleNamespace(
        label=os.environ.get("BENCH_LABEL", "current").strip() or "current",
        humanlike=humanlike,
        chains=os.environ.get("BENCH_CHAINS", "").strip() == "1",
    )


VARIANT = _variant()
_ONLY = {n.strip() for n in os.environ.get("BENCH_TASKS", "").split(",") if n.strip()}
SELECTED = [t for t in TASKS if not _ONLY or t.name in _ONLY]


def _run(coro, timeout: float = 300.0):
    async def bounded():
        return await asyncio.wait_for(coro, timeout)

    return asyncio.run(bounded())


@pytest.fixture(scope="module")
def registry():
    load_actions_from_directories(
        base_dir=str(REPO_ROOT), paths_to_scan=["app/data/action"]
    )
    return registry_instance


@pytest.fixture(scope="module")
def site():
    server = build_site()
    yield server
    server.close()


@pytest.fixture(scope="module")
def browser(tmp_path_factory):
    import_playwright_or_skip()
    patch = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("bench_browser")
    patch.setattr(mb_config, "profile_dir", lambda key: root / "profiles" / key)
    patch.setattr(
        mb_config,
        "workspace_dir",
        lambda owner: root / "workspace" / (owner or "_user"),
    )
    patch.setattr(mb_config, "save_setting", lambda key, value: None)
    settings = MiniBrowserSettings(
        idle_shutdown_minutes=0, humanlike=VARIANT.humanlike
    )
    host = MiniBrowserHost(lambda: BrowserFleet(settings=settings))
    patch.setattr(host_module, "_host", host)
    _run(host.call(PARENT, lambda core: core.start()), timeout=120)
    yield host
    asyncio.run(host.shutdown(timeout=20))
    patch.undo()


@pytest.fixture(scope="module")
def results():
    collected: Dict[str, Dict[str, Any]] = {}
    yield collected
    if collected:
        _write_results(collected)


def _runtime(registry, monkeypatch, tmp_path) -> SimpleNamespace:
    llm = BenchLLM()
    events = EventStreamManager(llm=llm)
    monkeypatch.setattr(router_module, "get_event_stream_manager", lambda: events)

    def retrieve(name):
        found = registry.find_action_by_name(name)
        return Action.from_dict(found) if found else None

    library = SimpleNamespace(retrieve_action=retrieve)
    actions = ActionManager(
        action_library=library,
        llm_interface=llm,
        db_interface=Mock(),
        event_stream_manager=events,
        context_engine=Mock(),
        state_manager=Mock(),
    )
    parent = SimpleNamespace(id=PARENT, workspace_dir=str(tmp_path / "parent"))
    main = SimpleNamespace(id="main", workspace_dir=str(tmp_path / "main"))
    sessions = SimpleNamespace(
        get=lambda sid: parent if sid == PARENT else None, main=main
    )
    manager = SubAgentManager(events, llm, library, actions, sessions)
    monkeypatch.setattr(InternalActionInterface, "subagent_manager", manager)
    return SimpleNamespace(llm=llm, manager=manager)


def _measure(task: BenchTask, sub, llm: BenchLLM, policy: Policy, ops, wall_s):
    requests = llm.requests[sub.id]
    tokens = [r["input_tokens"] for r in requests]
    phases = ("act", "settle", "nav", "data", "observe")
    return {
        "success": bool(sub.result) and task.expected in (sub.result or ""),
        "status": sub.status,
        "result": sub.result,
        "policy_error": policy.error,
        "requests": len(requests),
        "input_tokens_total": sum(tokens),
        "input_tokens_max": max(tokens, default=0),
        "input_tokens_per_request": tokens,
        "input_chars_total": sum(r["input_chars"] for r in requests),
        "new_prompt_tokens_total": sum(r["prompt_tokens"] for r in requests),
        "system_tokens": (requests[0]["input_tokens"] - requests[0]["prompt_tokens"])
        if requests
        else 0,
        "redacted_messages": llm.redactions.get(sub.id, 0),
        "browser_ops": len(ops),
        "browser_ms_total": round(sum(o["total_ms"] for o in ops)),
        "browser_ms_by_phase": {
            p: round(sum(o[f"{p}_ms"] for o in ops)) for p in phases
        },
        "page_chars_total": sum(o["page_chars"] for o in ops),
        "page_chars_avg": round(
            sum(o["page_chars"] for o in ops) / max(1, sum(1 for o in ops if o["page_chars"]))
        ),
        "wall_s": round(wall_s, 2),
    }


@pytest.mark.parametrize("task", SELECTED, ids=[t.name for t in SELECTED])
def test_bench_task(task, registry, site, browser, results, monkeypatch, tmp_path):
    runtime = _runtime(registry, monkeypatch, tmp_path)
    sub = runtime.manager.spawn("browser_agent", task.query, parent_session_id=PARENT)
    policy = Policy(task.script(site.url), chains=VARIANT.chains)
    runtime.llm.policies[sub.id] = policy
    ops: List[Dict[str, Any]] = []
    timing.LISTENERS.append(ops.append)
    start = time.perf_counter()
    try:
        _run(runtime.manager.run(sub), timeout=600)
    finally:
        timing.LISTENERS.remove(ops.append)
    wall = time.perf_counter() - start
    measured = _measure(task, sub, runtime.llm, policy, ops, wall)
    results[task.name] = measured
    assert measured["success"], (
        f"{task.name}: expected {task.expected!r}, got {sub.result!r} "
        f"(status {sub.status}, policy error {policy.error})"
    )


# ── report ──────────────────────────────────────────────────────────────────

TOTAL_KEYS = (
    "requests",
    "input_tokens_total",
    "new_prompt_tokens_total",
    "browser_ops",
    "browser_ms_total",
    "page_chars_total",
    "wall_s",
)


def _totals(tasks: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    totals: Dict[str, Any] = {k: 0 for k in TOTAL_KEYS}
    for t in tasks.values():
        for k in TOTAL_KEYS:
            totals[k] += t[k]
    totals["wall_s"] = round(totals["wall_s"], 2)
    totals["succeeded"] = sum(1 for t in tasks.values() if t["success"])
    totals["tasks"] = len(tasks)
    return totals


def _write_results(tasks: Dict[str, Dict[str, Any]]) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "label": VARIANT.label,
        "variant": {"humanlike": VARIANT.humanlike, "chains": VARIANT.chains},
        "tasks": tasks,
        "totals": _totals(tasks),
    }
    out = RESULTS_DIR / f"{VARIANT.label}.json"
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"\n[bench] wrote {out}")
    if BASELINE.exists():
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        table = compare(baseline, data)
        (RESULTS_DIR / f"{VARIANT.label}.md").write_text(table, encoding="utf-8")
        print(table)


def _pct(before: float, after: float) -> str:
    if not before:
        return "–"
    return f"{(after - before) / before * 100:+.0f}%"


def compare(baseline: Dict[str, Any], current: Dict[str, Any]) -> str:
    """Markdown table: per task and in total, baseline → current."""
    keys = ("requests", "input_tokens_total", "browser_ms_total", "wall_s")
    lines = [
        f"### Bench: {current['label']} vs {baseline['label']}",
        "",
        "| task | ok | requests | input tokens | browser ms | wall s |",
        "|---|---|---|---|---|---|",
    ]
    names = [n for n in current["tasks"] if n in baseline["tasks"]]
    for name in names + ["TOTAL"]:
        if name == "TOTAL":
            b, c = baseline["totals"], current["totals"]
            ok = f"{c['succeeded']}/{c['tasks']}"
        else:
            b, c = baseline["tasks"][name], current["tasks"][name]
            ok = "✓" if c["success"] else "✗"
        cells = [
            f"{b[k]:,} → {c[k]:,} ({_pct(b[k], c[k])})"
            if isinstance(b[k], int)
            else f"{b[k]} → {c[k]} ({_pct(b[k], c[k])})"
            for k in keys
        ]
        lines.append(f"| {name} | {ok} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"
