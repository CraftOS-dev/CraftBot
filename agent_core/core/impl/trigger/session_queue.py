# -*- coding: utf-8 -*-
"""
core.impl.trigger.session_queue

SessionTriggerQueue — the per-session ordering primitive for triggers.

Every session owns one queue and one serial consumer loop. Unlike the old
global queue there is NO same-session supersede rule: within a session all
triggers share the session_id, and each one (a user message, a scheduled
fire, a run continuation) is distinct work that must be delivered.

Ordering: a trigger becomes eligible when its ``fire_at`` arrives; among
eligible triggers ORDER IS THE ONLY RULE — earliest ``fire_at`` first, ties
broken by insertion order. There is no priority: at claim time the consumer
drains the due triggers (pop_due_batch) and aggregates them into one turn,
so preemption between kinds is meaningless. The consumer may name sources
that must not be folded into another turn (``exclude_sources``); those stay
queued in the same order and are claimed on their own next time round. That
is still not priority — it buys a trigger its own turn, never an earlier
one.
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import time
from typing import List, Optional, TYPE_CHECKING

from agent_core.core.trigger import Trigger

if TYPE_CHECKING:
    from agent_core.core.impl.trigger.listener import TriggerLifecycleListener

from agent_core.utils.logger import logger


class QueueClosed(Exception):
    """Raised by get() when the queue has been closed (session deleted)."""


class SessionTriggerQueue:
    """Priority queue of triggers for a single session."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        # Heap entries: (fire_at, seq, trigger) — seq keeps ordering stable.
        self._heap: List[tuple] = []
        self._seq = itertools.count()
        self._cv = asyncio.Condition()
        self._closed = False
        self._lifecycle_listener: Optional["TriggerLifecycleListener"] = None

    def set_lifecycle_listener(
        self, listener: Optional["TriggerLifecycleListener"]
    ) -> None:
        """Register a listener notified when triggers are discarded unconsumed."""
        self._lifecycle_listener = listener

    def pending_count(self) -> int:
        """Triggers queued (due or future). Read-only, no locking: an
        approximate answer is fine for the liveness checks that call this."""
        return len(self._heap)

    def pending_triggers(self) -> List[Trigger]:
        """A snapshot of the triggers queued (due or future), from any
        thread. Read-only, no locking, like pending_count."""
        return [trig for _fire_at, _seq, trig in list(self._heap)]

    def _notify_evicted(self, evicted: List[Trigger]) -> None:
        if not self._lifecycle_listener or not evicted:
            return
        try:
            self._lifecycle_listener.on_evicted(evicted, None)
        except Exception as e:
            logger.warning(f"[SessionQueue:{self.session_id}] Listener failed: {e}")

    async def put(self, trig: Trigger) -> None:
        """Insert a trigger. Raises QueueClosed if the session was deleted."""
        async with self._cv:
            if self._closed:
                raise QueueClosed(self.session_id)
            heapq.heappush(self._heap, (trig.fire_at, next(self._seq), trig))
            self._cv.notify()

    async def get(self) -> Trigger:
        """Wait for and return the next due trigger.

        Pure arrival order: earliest ``fire_at`` first, ties broken by
        insertion order. No priority — the consumer aggregates everything
        that is due into one turn anyway (see pop_due_batch).
        """
        async with self._cv:
            while True:
                if self._closed:
                    raise QueueClosed(self.session_id)
                now = time.time()

                if self._heap and self._heap[0][0] <= now:
                    _fire_at, _seq, trig = heapq.heappop(self._heap)
                    logger.info(
                        f"[TRIGGER FIRED] session={trig.session_id} | "
                        f"source={trig.source} | desc={trig.next_action_description[:120]}"
                    )
                    return trig

                if self._heap:
                    delay = self._heap[0][0] - now
                    if delay <= 0:
                        continue
                    try:
                        await asyncio.wait_for(self._cv.wait(), timeout=delay)
                    except asyncio.TimeoutError:
                        continue
                else:
                    await self._cv.wait()

    async def pop_due_batch(
        self, exclude_sources=None, predicate=None
    ) -> List[Trigger]:
        """Pop currently-due triggers for aggregation into one turn.

        Non-blocking companion to get(): after the consumer claims one
        trigger, it drains everything else that is already due (piled up
        while the previous turn was running) so the whole batch is
        aggregated into a single turn instead of firing turn-after-turn.
        Not-yet-due triggers stay queued untouched.

        ``exclude_sources`` names sources that must NOT be folded into
        someone else's turn. They stay queued, in order, and are claimed on
        their own next time round. The queue still has no priority — this is
        the consumer saying "not into this turn", not "sooner".

        Returns the drained triggers in (fire_at, insertion) order; empty
        when nothing else is due.
        """
        excluded = set(exclude_sources or ())
        async with self._cv:
            if self._closed or not self._heap:
                return []
            now = time.time()
            batch: List[tuple] = []
            held: List[tuple] = []
            while self._heap and self._heap[0][0] <= now:
                entry = heapq.heappop(self._heap)
                hold = entry[2].source in excluded or (
                    predicate is not None and not predicate(entry[2])
                )
                (held if hold else batch).append(entry)
            for entry in held:
                heapq.heappush(self._heap, entry)
            return [entry[2] for entry in batch]

    async def purge(self, predicate) -> int:
        """Remove queued triggers matching ``predicate`` (a Trigger -> bool).

        Used by user force-stop to drop a run's pending continuation rows
        without touching unrelated triggers (user messages, schedules).
        Removed triggers are reported to the lifecycle listener so their
        durable rows settle instead of rehydrating next boot. Returns the
        number of triggers removed.
        """
        async with self._cv:
            if self._closed or not self._heap:
                return 0
            kept = [entry for entry in self._heap if not predicate(entry[2])]
            removed = [entry[2] for entry in self._heap if predicate(entry[2])]
            if not removed:
                return 0
            self._heap = kept
            heapq.heapify(self._heap)
            self._notify_evicted(removed)
            return len(removed)

    async def close(self) -> List[Trigger]:
        """Close the queue (session deletion) and return discarded triggers.

        Discarded triggers are also reported to the lifecycle listener so
        their durable rows settle instead of rehydrating next boot.
        """
        async with self._cv:
            self._closed = True
            discarded = [entry[2] for entry in self._heap]
            self._heap.clear()
            self._notify_evicted(discarded)
            self._cv.notify_all()
            return discarded

    async def size(self) -> int:
        """Count queued triggers."""
        async with self._cv:
            return len(self._heap)

    async def list_triggers(self) -> List[Trigger]:
        """Snapshot of queued triggers (unordered)."""
        async with self._cv:
            return [entry[2] for entry in self._heap]

    def has_pending(self) -> bool:
        """Non-blocking check whether any trigger is queued."""
        return bool(self._heap)
