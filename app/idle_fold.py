# -*- coding: utf-8 -*-
"""
The idle fold: the main session's event stream is folded while nobody waits.

Main is the one session that never ends: every scheduled run and every
integration message lands in it, and each of its requests carries its whole
history. A fold used to happen only when the next request would not fit the
model's window, so main grew to the window and stayed there.

Once main has been idle for context.idle_fold_minutes (no turn running,
nothing queued, no model call) and the events a fold would collapse are at
least context.idle_fold_percent of the model's input budget, it is folded:
once per idle stretch, and not again before main's next model call.

The share counts only what a fold removes (the events older than the recent
tail it keeps), so it is near zero right after a fold on any window and the
condition cannot stay met. The summary is the standalone call, sent the
folded events alone: it works the same on every provider and its cost does
not depend on a prompt cache that may be gone after the idle time.
"""

from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, Optional

from app.config import get_idle_fold_minutes, get_idle_fold_percent
from app.logger import logger

#: Seconds between checks.
CHECK_INTERVAL_SECONDS = 60.0


class IdleFold:
    """Folds one session when it is idle and holds enough to fold."""

    def __init__(
        self,
        *,
        is_active: Callable[[], bool],
        last_request_at: Callable[[], Optional[float]],
        foldable_share: Callable[[], float],
        fold: Callable[[], Awaitable[Optional[int]]],
        now: Callable[[], float] = time.time,
    ) -> None:
        self._is_active = is_active
        self._last_request_at = last_request_at
        self._foldable_share = foldable_share
        self._fold = fold
        self._now = now
        # The last request of the idle stretch already decided on: one
        # decision per stretch, whatever it was.
        self._decided_for: Optional[float] = None

    async def check(self) -> bool:
        """Fold if the conditions hold. Returns whether a fold ran."""
        minutes, percent = get_idle_fold_minutes(), get_idle_fold_percent()
        if not minutes or not percent or self._is_active():
            return False
        last = self._last_request_at()
        if last is None or last == self._decided_for:
            return False
        if self._now() - last < minutes * 60:
            return False
        self._decided_for = last
        share = self._foldable_share()
        if share * 100 < percent:
            logger.info(
                f"[IDLE FOLD] Main idle for {minutes}+ min with {share:.0%} of the "
                f"input budget foldable (threshold {percent}%); not folding"
            )
            return False
        logger.info(
            f"[IDLE FOLD] Main idle for {minutes}+ min with {share:.0%} of the "
            f"input budget foldable (threshold {percent}%); folding"
        )
        freed = await self._fold()
        logger.info(f"[IDLE FOLD] Freed {freed or 0} tokens")
        return bool(freed)

    async def run(self) -> None:
        """Check every CHECK_INTERVAL_SECONDS until cancelled."""
        logger.info(
            f"[IDLE FOLD] Watching main: folds after {get_idle_fold_minutes()} min "
            f"idle with {get_idle_fold_percent()}% of the input budget foldable"
        )
        while True:
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # The stream is as it was (a failed summary leaves it
                # untouched); the next stretch tries again.
                logger.warning(f"[IDLE FOLD] Skipped: {e}")
