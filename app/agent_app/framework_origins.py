"""Where a request an Agent App sends to CraftBot began.

A request says which app made it and when, and nothing about why. Only two
things in CraftBot can be the reason for one: what the person does in the
app's page (which passes through its relay, framework_view_relay.py) and the
commands the agent runs on the app (framework_commands.py). Each is noted here
with its session for as long as it lasts. A request the app made during the
acts of one session began in that session. Any other is the app's own: a
routine, or work asked for outside CraftBot.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field

# Acts remembered of each app. A request reaches CraftBot seconds after the
# act that caused it.
_KEPT = 500
# Apps write the time of a request in whole milliseconds.
_WRITTEN = 0.002


@dataclass(eq=False)
class Act:
    """Something done in an app that may make the app send a request."""

    # The session it was done in; None in the app's own page, with no session
    # beside it.
    session_id: str | None
    # The browser window the person did it in; None for the agent.
    window: str | None = None
    # How many requests in a row led to it without the person.
    chain: int = 0
    start: float = field(default_factory=time.time)
    end: float = float("inf")


class RequestOrigins:
    """The acts of each app, by the app's key. The relays note theirs from
    their own threads."""

    def __init__(self):
        self._lock = threading.Lock()
        self._acts: dict[str, deque[Act]] = {}

    @contextmanager
    def during(self, key: str, session_id: str | None, **about):
        """Note an act on an app while it lasts."""
        act = Act(session_id, **about)
        with self._lock:
            self._acts.setdefault(key, deque(maxlen=_KEPT)).append(act)
        try:
            yield act
        finally:
            act.end = time.time()

    def find(self, key: str, at: float, tolerance: float) -> Act | None:
        """The act during which an app made a request; None when there was
        none, or when acts of different sessions leave it open. An act that
        only comes within the tolerance (clocks differ) counts when no other
        does better."""
        with self._lock:
            known = list(self._acts.get(key, ()))
        for apart in (_WRITTEN, tolerance):
            acts = [act for act in known if act.start - apart <= at <= act.end + apart]
            if acts:
                break
        if len({act.session_id for act in acts}) != 1:
            return None
        return acts[-1]  # the one that began last is the nearest cause
