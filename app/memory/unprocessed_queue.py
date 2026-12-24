# -*- coding: utf-8 -*-
"""
app.memory.unprocessed_queue

Per-session unprocessed-event queue helpers.

Each session owns an ``EVENT_UNPROCESSED.md`` inside its workspace directory
(``agent_file_system/workspace/sessions/<id>/``), written by the
EventStreamManager. Memory processing aggregates every session's queue into a
single, strictly time-ordered staging file that the ``memory-processor`` skill
consumes; after the run succeeds the processed events are cleared from the
source queues. The distilled memory itself stays global (one MEMORY.md).

Wiring: app/agent_base.py :: start_memory_run (build_staging) and
_finish_memory_run (reconcile_sources / discard_staging).

Sessions keep writing their queues while a memory run works, so both ends
hold the event logger's file lock (EventStreamManager.file_lock) and the
run-end rewrite removes only the events it staged and the processor consumed.

Notes
-----
- Enumeration is NON-recursive: ``sessions/*/EVENT_UNPROCESSED.md`` only, so a
  subagent's queue under ``sessions/<parent>/sub_<id>/`` is excluded — subagent
  event streams are ephemeral (deleted on release) and never feed memory,
  matching their DB-unpersisted treatment.
- An "event" is a line beginning with ``[`` plus any following continuation
  lines (a message can span several lines) up to the next ``[`` line. The
  10-line header (``UNPROCESSED_HEADER``) is never treated as an event.
- Timestamps use the fixed ``YYYY-MM-DD HH:MM:SS`` format, so lexicographic
  ordering of the leading stamp IS chronological ordering.
"""

from __future__ import annotations

import re
from collections import Counter
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from agent_core.core.impl.event_stream.manager import UNPROCESSED_HEADER
from app.config import AGENT_SESSIONS_ROOT, MEMORY_STAGING_DIR
from app.logger import logger

# The single file the memory-processor skill reads each run. Rebuilt fresh
# every run and removed on run-end, so a leftover from a crashed run is
# harmless: sources are only cleared on success, and the next run overwrites
# this file before reuse.
STAGING_FILE = MEMORY_STAGING_DIR / "EVENT_UNPROCESSED.md"

# Leading timestamp of an event line, e.g. "[2026-09-07 14:23:01] ...".
_STAMP_LEN = len("YYYY-MM-DD HH:MM:SS")
# An event STARTS only on a canonically-stamped line. A line that merely starts
# with "[" is NOT enough: multi-line event messages can contain their own
# bracketed lines (e.g. "[Offered suggested responses: ...]") which must stay
# attached to their parent event, not be treated as separate events — otherwise
# they get a bogus sort key and are torn away from their event during merge.
_EVENT_START = re.compile(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\]")


def _is_event_start(line: str) -> bool:
    """True for a line that begins a new event ("[YYYY-MM-DD HH:MM:SS] [kind]: ...")."""
    return _EVENT_START.match(line) is not None


def iter_session_queue_files() -> List[Path]:
    """Every session's EVENT_UNPROCESSED.md (non-recursive; excludes subagents)."""
    if not AGENT_SESSIONS_ROOT.exists():
        return []
    return sorted(AGENT_SESSIONS_ROOT.glob("*/EVENT_UNPROCESSED.md"))


def _split_events(text: str) -> List[str]:
    """Split a queue file's body into event blocks (header lines dropped).

    Each returned block keeps its own trailing newline(s) so blocks can be
    concatenated back verbatim.
    """
    events: List[str] = []
    current: List[str] = []
    for line in text.splitlines(keepends=True):
        if _is_event_start(line):
            if current:
                events.append("".join(current))
            current = [line]
        elif current:
            # Continuation line of the in-progress event (multi-line message).
            current.append(line)
        # else: header / blank lines before the first event — ignore.
    if current:
        events.append("".join(current))
    return events


def _sort_key(block: str) -> str:
    """Chronological sort key: the leading ``YYYY-MM-DD HH:MM:SS`` stamp.

    The stamp starts at index 1 (past the ``[``). Malformed blocks sort by
    their full text, which keeps them grouped rather than crashing the run.
    """
    return block[1 : 1 + _STAMP_LEN]


def count_unprocessed_events() -> int:
    """Total unprocessed events across every session queue.

    Counts canonically-stamped event lines only, so continuation lines of a
    multi-line event (which may themselves start with "[") are not miscounted
    as separate events. This matches the event grouping used by build_staging.
    """
    total = 0
    for path in iter_session_queue_files():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        total += sum(1 for line in text.splitlines() if _is_event_start(line))
    return total


def build_staging(
    file_lock: AbstractContextManager,
) -> Tuple[int, Dict[str, List[str]]]:
    """Merge every session queue into the staging file, oldest event first.

    ``file_lock`` is the event logger's file lock: the queues are read while
    no event is half-written.

    Returns ``(event_count, snapshot)`` where ``snapshot`` maps each source
    queue path (str) to the event blocks staged from it, which tells
    :func:`reconcile_sources` exactly which events this run may remove.
    Returns ``(0, {})`` and writes nothing when there is nothing to process.
    """
    per_file: List[Tuple[Path, List[str]]] = []
    with file_lock:
        for path in iter_session_queue_files():
            try:
                events = _split_events(path.read_text(encoding="utf-8"))
            except OSError as e:
                logger.warning(f"[MEMORY] Failed to read {path}: {e}")
                continue
            if events:
                per_file.append((path, events))

    if not per_file:
        return 0, {}

    merged: List[str] = [block for _, blocks in per_file for block in blocks]
    # Stable sort keeps same-timestamp events in their original per-file order.
    merged.sort(key=_sort_key)

    MEMORY_STAGING_DIR.mkdir(parents=True, exist_ok=True)
    STAGING_FILE.write_text(UNPROCESSED_HEADER + "".join(merged), encoding="utf-8")

    snapshot = {str(path): blocks for path, blocks in per_file}
    return len(merged), snapshot


def staged_events_left() -> Optional[int]:
    """How many events are still in the staging file: the ones the processor
    has not consumed. None when the file is gone (reconcile_sources then keeps
    every event, so none count as processed)."""
    try:
        return len(_split_events(STAGING_FILE.read_text(encoding="utf-8")))
    except OSError:
        return None


def reconcile_sources(
    snapshot: Dict[str, List[str]], file_lock: AbstractContextManager
) -> None:
    """Remove from each source queue ONLY the events the run actually processed.

    Invariant: an event leaves its EVENT_UNPROCESSED.md **only after** it has
    been processed. The memory-processor distills events into MEMORY.md and
    *then* deletes them from the staging file, batch by batch, so whatever
    REMAINS in the staging file is exactly the set of staged events that were
    NOT processed. A staged event the staging file no longer holds was
    consumed, and only those leave their source queue.

    Consequences:
    - Full run → staging ends empty → every staged event removed.
    - Partial / interrupted run → the un-consumed remainder stays in staging →
      those events are kept in their source queues and reprocessed next time.
    - Run that touched nothing → staging still holds everything → no source
      event is removed. Nothing is ever removed before it is processed.
    - Events a session appended while the run worked were never staged, so
      they always stay for the next run.

    The rewrite holds ``file_lock`` (the event logger's file lock), so an
    event being appended cannot be lost between the read and the write.
    """
    # A completed run leaves the staging file PRESENT with just its header
    # (the processor deletes event lines, not the file). A MISSING staging file
    # therefore means we cannot tell what was processed — keep every source
    # queue intact rather than risk removing an unprocessed event.
    if not STAGING_FILE.exists():
        logger.warning(
            "[MEMORY] Staging file missing at reconcile; keeping all source "
            "queues intact (events will be reprocessed next run)."
        )
        return
    try:
        remaining: "Counter[str]" = Counter(
            _split_events(STAGING_FILE.read_text(encoding="utf-8"))
        )
    except OSError as e:
        logger.warning(f"[MEMORY] Failed to read staging for reconcile: {e}")
        return

    # Which staged events each queue lost to the processor.
    consumed: Dict[str, "Counter[str]"] = {}
    for path_str, staged in snapshot.items():
        gone: "Counter[str]" = Counter()
        for block in staged:
            if remaining[block] > 0:
                remaining[block] -= 1  # still in staging → unprocessed
            else:
                gone[block] += 1
        if gone:
            consumed[path_str] = gone

    with file_lock:
        for path_str, gone in consumed.items():
            path = Path(path_str)
            try:
                if not path.exists():
                    continue
                kept: List[str] = []
                # Staged events sit before anything appended since, so the
                # first matching blocks are the consumed ones.
                for block in _split_events(path.read_text(encoding="utf-8")):
                    if gone[block] > 0:
                        gone[block] -= 1
                    else:
                        kept.append(block)
                path.write_text(UNPROCESSED_HEADER + "".join(kept), encoding="utf-8")
            except OSError as e:
                logger.warning(f"[MEMORY] Failed to reconcile source queue {path}: {e}")


def discard_staging() -> None:
    """Delete the staging file (run-end cleanup; safe if it does not exist)."""
    try:
        STAGING_FILE.unlink(missing_ok=True)
    except OSError as e:
        logger.warning(f"[MEMORY] Failed to remove staging file {STAGING_FILE}: {e}")


def reset_all_queues() -> None:
    """Reset every session queue to just the header (UI "clear buffer")."""
    for path in iter_session_queue_files():
        try:
            path.write_text(UNPROCESSED_HEADER, encoding="utf-8")
        except OSError as e:
            logger.warning(f"[MEMORY] Failed to reset queue {path}: {e}")
    discard_staging()
