"""Housekeeping of the files CraftBot writes for itself.

Logs, recorded LLM calls, file search indexes and the databases under
``app/data/.usage`` only ever grow while CraftBot works. One background
thread keeps them in bounds: shortly after the start, then every few hours.

- Log folders of earlier runs go after ``LOG_MAX_AGE_DAYS`` days, and sooner
  when all logs together are larger than ``LOG_MAX_BYTES``.
- LLM calls of a session that no longer exists go after the same period.
  (Deleting a chat removes its own at once: ``forget_chat``.)
- The oldest LLM calls go when all together are larger than
  ``LLM_CALLS_MAX_BYTES``.
- File search indexes nobody searched for ``INDEX_MAX_IDLE_DAYS`` days go.
- A database that is mostly empty space is rewritten without it, only while
  no session works.
- The retention period of Settings > Security is applied (app.security.retention).

Chats, memory, workspace files and the security audit log are never touched.
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from app.logger import (
    delete_session_logs,
    logger,
    logs_root,
    prune_run_logs,
)

LOG_MAX_AGE_DAYS = 14
LOG_MAX_BYTES = 200 * 1024 * 1024
LLM_CALLS_MAX_BYTES = 1024 * 1024 * 1024
INDEX_MAX_IDLE_DAYS = 14

# A database is rewritten when this much of it is empty space.
DB_MIN_FREE_BYTES = 32 * 1024 * 1024
DB_MIN_FREE_SHARE = 0.25

_START_DELAY_S = 120
_INTERVAL_S = 6 * 3600
# No session may have worked for this long before a database is rewritten.
_QUIET_S = 60
_QUIET_POLL_S = 5

_started = False
_deletions = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chat-cleanup")


def forget_chat(session_id: str) -> None:
    """Delete what a deleted chat left outside the session stores: its
    recorded LLM calls (full prompts) and its log folders. Returns at once."""
    _deletions.submit(_forget_chat, session_id)


def _forget_chat(session_id: str) -> None:
    from app.usage.llm_call_storage import get_llm_call_storage

    try:
        get_llm_call_storage().delete_session(session_id)
    except Exception as exc:
        logger.warning(f"[HOUSEKEEPING] LLM calls of {session_id} not deleted: {exc}")
    try:
        delete_session_logs(session_id)
    except Exception as exc:
        logger.warning(f"[HOUSEKEEPING] Logs of {session_id} not deleted: {exc}")


def prune_orphan_llm_calls(now: Optional[datetime] = None) -> int:
    """Delete old LLM calls whose session no longer exists."""
    from app.usage.llm_call_storage import get_llm_call_storage
    from app.usage.session_storage import get_session_storage

    live = {row["session_id"] for row in get_session_storage().get_all_sessions()}
    if "main" not in live:
        # Main always exists: without it the list is not to be trusted.
        return 0
    cutoff = (now or datetime.now()) - timedelta(days=LOG_MAX_AGE_DAYS)
    return get_llm_call_storage().delete_orphans(live, cutoff)


def compact_database(path: Path, is_idle: Callable[[], bool]) -> int:
    """Give a database's empty space back to the disk. Returns bytes freed.

    Stops, with the database unchanged, as soon as ``is_idle`` is False.
    """
    with closing(sqlite3.connect(path, timeout=1, isolation_level=None)) as conn:
        page = conn.execute("PRAGMA page_size").fetchone()[0]
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        free = conn.execute("PRAGMA freelist_count").fetchone()[0]
        if free * page < DB_MIN_FREE_BYTES or free < pages * DB_MIN_FREE_SHARE:
            return 0
        # SQLite writes the new copy, and a rollback copy, before it frees
        # anything.
        if shutil.disk_usage(path.parent).free < 2 * pages * page:
            logger.info(f"[HOUSEKEEPING] {path.name} not compacted: low disk space")
            return 0
        conn.set_progress_handler(lambda: 0 if is_idle() else 1, 20_000)
        try:
            conn.execute("VACUUM")
        except sqlite3.OperationalError as exc:
            logger.info(f"[HOUSEKEEPING] {path.name} not compacted now: {exc}")
            return 0
        finally:
            conn.set_progress_handler(None, 0)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        left = conn.execute("PRAGMA page_count").fetchone()[0]
    return max(0, (pages - left) * page)


def _wait_until_quiet(is_idle: Callable[[], bool], limit_s: float) -> bool:
    """Wait until no session has worked for ``_QUIET_S``; False at the limit."""
    deadline = time.monotonic() + limit_s
    quiet_since = None
    while time.monotonic() < deadline:
        now = time.monotonic()
        if not is_idle():
            quiet_since = None
        elif quiet_since is None:
            quiet_since = now
        elif now - quiet_since >= _QUIET_S:
            return True
        time.sleep(_QUIET_POLL_S)
    return False


def _step(name: str, work: Callable[[], int], unit: str) -> None:
    try:
        done = work()
    except Exception as exc:
        logger.warning(f"[HOUSEKEEPING] {name} failed: {exc}")
        return
    if done:
        amount = f"{done / 1024**2:.0f} MB" if unit == "bytes" else f"{done} {unit}"
        logger.info(f"[HOUSEKEEPING] {name}: {amount} removed")


def run_once(is_idle: Callable[[], bool], usage_dir: Path) -> None:
    from app.security import retention
    from app.usage.llm_call_storage import get_llm_call_storage
    from app.utils import file_index

    _step(
        "Old logs",
        lambda: prune_run_logs(logs_root(), LOG_MAX_AGE_DAYS, LOG_MAX_BYTES),
        "bytes",
    )
    _step("Security retention", retention.run, "records")
    _step("LLM calls of deleted sessions", prune_orphan_llm_calls, "records")
    _step(
        "Oldest LLM calls",
        lambda: get_llm_call_storage().delete_over_size(LLM_CALLS_MAX_BYTES),
        "records",
    )
    _step(
        "Unused file indexes",
        lambda: file_index.remove_unused(INDEX_MAX_IDLE_DAYS),
        "bytes",
    )
    for path in sorted(usage_dir.glob("*.db")):
        if not _wait_until_quiet(is_idle, _INTERVAL_S):
            return
        _step(
            f"Empty space in {path.name}",
            lambda path=path: compact_database(path, is_idle),
            "bytes",
        )


def start(is_idle: Callable[[], bool]) -> None:
    """Start the housekeeping thread (once per process)."""
    global _started
    if _started:
        return
    _started = True
    from app.config import APP_DATA_PATH

    usage_dir = Path(APP_DATA_PATH) / ".usage"

    def loop() -> None:
        time.sleep(_START_DELAY_S)
        while True:
            run_once(is_idle, usage_dir)
            time.sleep(_INTERVAL_S)

    threading.Thread(target=loop, name="housekeeping", daemon=True).start()
