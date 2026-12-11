"""Where an agent operation's time goes: one log line per operation.

``BrowserCore.agent_op`` gives every operation a fresh dict in
``OP_TIMINGS``; the waits and the page observation add their milliseconds to
it with ``timed(phase)``, and ``report`` logs the total split into phases:

- ``settle``  waiting for the DOM to stop changing;
- ``nav``     waiting for a navigation the action started;
- ``data``    waiting for the XHR / fetch requests the action started;
- ``observe`` building the page observation;
- ``act``     everything else (finding the element, mouse and keyboard,
              the browser driver itself).

Timings are never part of a result: everything in a result is sent to the
model. Benchmarks read them through ``LISTENERS``.
"""

from __future__ import annotations

import contextlib
import contextvars
import json
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from app.logger import logger

PHASES = ("settle", "nav", "data", "observe")

#: Milliseconds per phase of the operation in flight (None outside one).
OP_TIMINGS: "contextvars.ContextVar[Optional[Dict[str, float]]]" = (
    contextvars.ContextVar("mini_browser_op_timings", default=None)
)

#: Called with every operation's record (benchmarks); must not raise or block.
LISTENERS: List[Callable[[Dict[str, Any]], None]] = []


@contextlib.contextmanager
def timed(phase: str) -> Iterator[None]:
    """Add the time spent in the block to ``phase`` of the operation in flight."""
    timings = OP_TIMINGS.get()
    start = time.perf_counter()
    try:
        yield
    finally:
        if timings is not None:
            elapsed = (time.perf_counter() - start) * 1000.0
            timings[phase] = timings.get(phase, 0.0) + elapsed


def _page_chars(result: Any) -> int:
    if not isinstance(result, dict):
        return 0
    page = result.get("page")
    if not isinstance(page, dict) and "elements" in result:
        page = result  # read: the observation is the result itself
    if not isinstance(page, dict):
        return 0
    try:
        return len(json.dumps(page, ensure_ascii=False, separators=(",", ":")))
    except (TypeError, ValueError):
        return 0


def report(
    op: str, owner: str, total_ms: float, timings: Dict[str, float], result: Any
) -> Dict[str, Any]:
    """Log one operation's timing record and hand it to the listeners."""
    phases = {phase: round(timings.get(phase, 0.0), 1) for phase in PHASES}
    act = max(0.0, total_ms - sum(phases.values()))
    record: Dict[str, Any] = {
        "op": op,
        "owner": owner,
        "total_ms": round(total_ms, 1),
        "act_ms": round(act, 1),
        **{f"{phase}_ms": value for phase, value in phases.items()},
        "page_chars": _page_chars(result),
        "status": result.get("status") if isinstance(result, dict) else None,
    }
    logger.info(
        f"[MiniBrowser] {op} {record['total_ms']:.0f} ms (act {act:.0f}, "
        + ", ".join(f"{p} {phases[p]:.0f}" for p in PHASES)
        + f"); page {record['page_chars']} chars"
    )
    for listener in list(LISTENERS):
        try:
            listener(record)
        except Exception as exc:  # a listener never breaks an operation
            logger.debug(f"[MiniBrowser] timing listener failed: {type(exc).__name__}")
    return record
