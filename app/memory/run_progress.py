# -*- coding: utf-8 -*-
"""
app.memory.run_progress

Progress of a memory-processing run, as Settings > Memory shows it.

A run has three steps, named by this code (the agent's own to-do text never
reaches the user):

1. review: the memory-processor saves the staged messages into MEMORY.md,
   batch by batch, deleting each batch from the staging file once saved.
2. cleanup: when MEMORY.md is full, it removes outdated items down to the
   prune target. Needed only when the run started with pruning due.
3. link: the entity judge links the new memories to people and topics.

Progress counts real work: messages left in the staging file, MEMORY.md's
item count, links judged. Time left comes from how long each step took per
unit in earlier completed runs (rates.json). Between real updates a step
advances on that estimate, but never more than one batch past the work
actually done, and never to finished.

Wiring: app/agent_base.py :: start_memory_run (new_progress), the run's
watcher (observe), _finish_memory_run (end_agent_steps), the link step
(link_progress / end_link), memory_run_status (status).
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from app.config import MEMORY_STAGING_DIR
from app.logger import logger

STEP_IDS = ("review", "cleanup", "link")
# The memory-processor reads and saves 50 staging lines per batch.
REVIEW_BATCH_LINES = 50
# An estimate never shows a step as finished: only the real count does.
STEP_CAP = 0.95
# A step this far past its estimate is "taking longer than usual".
SLOW_FACTOR = 1.5
# Per-unit times learned from completed runs (moving average).
RATES_FILE = MEMORY_STAGING_DIR / "rates.json"
RATE_WEIGHT = 0.5


# ─────────────────────────── the steps ───────────────────────────


def new_progress(
    event_count: int,
    staged_lines: int,
    pruning: bool,
    items_before: int,
    prune_target: int,
    now: float,
) -> Dict[str, Any]:
    """A fresh run's steps. Review starts at once when there are messages;
    a pruning-only run starts with the cleanup."""
    review_needed = event_count > 0
    return {
        "lines": max(staged_lines, 1),
        "pruneTarget": prune_target,
        "steps": {
            "review": {
                "needed": review_needed,
                "total": event_count,
                "done": 0,
                "result": None,
                "startedAt": now if review_needed else None,
                "endedAt": None,
            },
            "cleanup": {
                "needed": pruning,
                "total": max(items_before - prune_target, 1) if pruning else 0,
                "done": 0,
                "peak": items_before,
                "startedAt": now if pruning and not review_needed else None,
                "endedAt": None,
            },
            "link": {
                "needed": True,
                "total": None,
                "done": 0,
                "startedAt": None,
                "endedAt": None,
            },
        },
    }


def _open(step: Dict[str, Any]) -> bool:
    return step["startedAt"] is not None and step["endedAt"] is None


def observe(
    progress: Dict[str, Any],
    left: Optional[int],
    items: Optional[int],
    added: int,
    now: float,
) -> None:
    """Update the steps from a sample of the real work: ``left`` staged
    messages not yet saved (None: staging file gone), MEMORY.md's ``items``
    count, and how many items the run has ``added`` so far."""
    review = progress["steps"]["review"]
    cleanup = progress["steps"]["cleanup"]
    if _open(review):
        if left is not None:
            review["done"] = max(0, min(review["total"], review["total"] - left))
        # The processor prunes after the last batch: the cleanup begins.
        if review["done"] >= review["total"] and cleanup["needed"]:
            review["endedAt"] = now
            review["result"] = added
            cleanup["startedAt"] = now
            if items is not None:
                cleanup["peak"] = items
    if _open(cleanup) and items is not None:
        cleanup["peak"] = max(cleanup["peak"], items)
        cleanup["total"] = max(cleanup["peak"] - progress["pruneTarget"], 1)
        cleanup["done"] = max(0, min(cleanup["total"], cleanup["peak"] - items))


def end_agent_steps(
    progress: Dict[str, Any], added: int, removed: int, now: float
) -> None:
    """The agent's part of the run ended: review and cleanup close."""
    review = progress["steps"]["review"]
    cleanup = progress["steps"]["cleanup"]
    if _open(review):
        review["endedAt"] = now
        review["result"] = added
    if _open(cleanup):
        cleanup["endedAt"] = now
        cleanup["done"] = removed
        cleanup["total"] = max(removed, 1)


def start_link(progress: Dict[str, Any], now: float) -> None:
    progress["steps"]["link"]["startedAt"] = now


def link_progress(progress: Dict[str, Any], done: int, total: int) -> None:
    link = progress["steps"]["link"]
    link["done"] = done
    link["total"] = total


def end_link(progress: Dict[str, Any], now: float) -> None:
    link = progress["steps"]["link"]
    link["endedAt"] = now
    if link["total"] is None:
        link["total"] = 0
    link["done"] = link["total"]


# ─────────────────────────── estimates ───────────────────────────


def _elapsed(step: Dict[str, Any], now: float) -> float:
    end = step["endedAt"] if step["endedAt"] is not None else now
    return max(end - step["startedAt"], 0.0) if step["startedAt"] else 0.0


def _expected(
    step_id: str, step: Dict[str, Any], rates: Dict[str, float], now: float
) -> Optional[float]:
    """Expected seconds for the whole step, or None when unknown."""
    if not step["needed"]:
        return 0.0
    total, done = step["total"], step["done"]
    if step_id == "link":
        if total == 0:
            return 0.0
        if total and rates.get("link"):
            return rates["link"] * total
        if rates.get("link_seconds"):
            return rates["link_seconds"]
    elif rates.get(step_id) and total:
        return rates[step_id] * total
    # No history: extrapolate from this run once real work was counted.
    if _open(step) and done > 0 and total:
        return _elapsed(step, now) / done * total
    return None


def _fraction(
    step_id: str,
    step: Dict[str, Any],
    expected: Optional[float],
    progress: Dict[str, Any],
    now: float,
) -> float:
    if step["endedAt"] is not None:
        return 1.0
    if not _open(step):
        return 0.0
    measured = step["done"] / step["total"] if step["total"] else 0.0
    if not expected:
        return min(measured, 1.0)
    cap = STEP_CAP
    if step_id == "review":
        cap = min(cap, measured + REVIEW_BATCH_LINES / progress["lines"])
    return min(max(measured, min(_elapsed(step, now) / expected, cap)), 1.0)


def status(
    progress: Dict[str, Any], rates: Dict[str, float], now: float
) -> Dict[str, Any]:
    """The run's progress for Settings > Memory: overall fraction, seconds
    left (None while there is nothing to estimate from), whether the current
    step runs well past its estimate, and each step's state and counts."""
    rows = []
    for step_id in STEP_IDS:
        step = progress["steps"][step_id]
        if not step["needed"]:
            state = "skipped"
        elif step["endedAt"] is not None:
            state = "done"
        elif step["startedAt"] is not None:
            state = "active"
        else:
            state = "pending"
        expected = _expected(step_id, step, rates, now)
        rows.append(
            {
                "id": step_id,
                "state": state,
                "step": step,
                "expected": expected,
                "fraction": _fraction(step_id, step, expected, progress, now),
            }
        )

    counted = [r for r in rows if r["state"] != "skipped"]
    open_rows = [r for r in counted if r["state"] in ("active", "pending")]
    # A pending link with no history is brief: it does not hold up the
    # estimate (once running it reports its own counts).
    known = all(
        r["expected"] is not None
        for r in open_rows
        if not (r["id"] == "link" and r["state"] == "pending")
    )

    def weight(row: Dict[str, Any]) -> float:
        if row["state"] == "done":
            return _elapsed(row["step"], now)
        return row["expected"] or 0.0

    total_weight = sum(weight(r) for r in counted) if known else 0.0
    if total_weight > 0:
        overall = sum(weight(r) * r["fraction"] for r in counted) / total_weight
    else:
        overall = sum(r["fraction"] for r in counted) / max(len(counted), 1)

    remaining = None
    if known:
        remaining = sum((r["expected"] or 0.0) * (1 - r["fraction"]) for r in open_rows)

    active = next((r for r in counted if r["state"] == "active"), None)
    slow = bool(
        active
        and active["expected"]
        and _elapsed(active["step"], now) > SLOW_FACTOR * active["expected"]
    )
    current = active or next(
        (r for r in reversed(counted) if r["state"] == "done"), counted[0]
    )

    return {
        "progress": round(min(max(overall, 0.0), 1.0), 4),
        "remainingSeconds": None if remaining is None else round(remaining),
        "slow": slow,
        "step": STEP_IDS.index(current["id"]) + 1,
        "stepCount": len(STEP_IDS),
        "steps": [
            {
                "id": r["id"],
                "state": r["state"],
                "done": r["step"]["done"],
                "total": r["step"]["total"],
                "result": r["step"].get("result"),
            }
            for r in rows
        ],
    }


# ─────────────────────────── learned rates ───────────────────────────


def read_rates() -> Dict[str, float]:
    try:
        data = json.loads(RATES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {
        k: float(v) for k, v in data.items() if isinstance(v, (int, float)) and v > 0
    }


def learn_rates(progress: Dict[str, Any]) -> None:
    """Fold a completed run's step times into rates.json."""
    rates = read_rates()
    samples: Dict[str, float] = {}
    for step_id in STEP_IDS:
        step = progress["steps"][step_id]
        if not step["needed"] or step["endedAt"] is None or not step["startedAt"]:
            continue
        seconds = step["endedAt"] - step["startedAt"]
        if step_id == "link":
            samples["link_seconds"] = seconds
            if step["total"]:
                samples["link"] = seconds / step["total"]
        elif step["done"] > 0:
            samples[step_id] = seconds / step["done"]
    for key, value in samples.items():
        if value <= 0:
            continue
        old = rates.get(key)
        rates[key] = value if old is None else old + RATE_WEIGHT * (value - old)
    try:
        MEMORY_STAGING_DIR.mkdir(parents=True, exist_ok=True)
        RATES_FILE.write_text(json.dumps(rates, indent=2), encoding="utf-8")
    except OSError as e:
        logger.warning(f"[MEMORY] Failed to save memory run rates: {e}")
