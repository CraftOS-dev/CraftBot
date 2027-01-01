# -*- coding: utf-8 -*-
"""How each user message ended: the one signal an app outside CraftBot needs.

CraftBot's windows follow a session's run state (busy, idle). That does not
say what became of one message: a slash command never makes the session busy,
and a message can join work that is already going on. An app that sends a
message and waits for its end (ACP) names it with an id, and gets exactly one
outcome for it:

- ``finished``: the run that read it ended;
- ``stopped``: the user stopped that run;
- ``failed``: that run ended on an error (its text is for the user);
- ``command``: it was a slash command, and it ran.

A message is open from the moment the agent accepts it. The run whose turn
takes it from the queue settles it. Nothing here is saved: the ids travel with
the message in its trigger, then with its run from turn to turn (RUN_IDS_KEY),
so a run that goes on after a restart still settles them.
"""

from __future__ import annotations

from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Container, Dict, Iterable, List, Optional

from app.logger import logger

# The id the sender gave the message being submitted in this context; None for
# a message nobody waits for. The agent keeps it with the queued message.
current_message_id: ContextVar[Optional[str]] = ContextVar(
    "current_message_id", default=None
)

# Where a run's triggers carry the ids of the messages it took in.
RUN_IDS_KEY = "app_message_ids"

# How many past outcomes are kept, for an app that was disconnected when its
# message ended and asks again.
_KEPT_OUTCOMES = 500


class Outcome(str, Enum):
    FINISHED = "finished"
    STOPPED = "stopped"
    FAILED = "failed"
    COMMAND = "command"


@dataclass(frozen=True)
class Settled:
    session_id: str
    message_id: str
    outcome: Outcome
    # For a failed one: {"category", "message"} of the error the user sees.
    error: Optional[Dict[str, str]] = None


Listener = Callable[[Settled], None]


class MessageOutcomes:
    def __init__(self) -> None:
        # Open messages: id -> [session id, run key once a run read it].
        self._open: Dict[str, List[Optional[str]]] = {}
        self._settled: "OrderedDict[str, Settled]" = OrderedDict()
        self._listener: Optional[Listener] = None

    def set_listener(self, listener: Optional[Listener]) -> None:
        """Called once for every message that ends, on the event loop."""
        self._listener = listener

    # ── a message's life ──

    def accepted(self, session_id: str, message_id: str) -> None:
        self._open[message_id] = [session_id, None]

    def read(self, session_id: str, run_key: Optional[str], ids: Iterable[str]) -> None:
        """A run took these messages in."""
        for message_id in ids:
            if message_id not in self._settled:
                self._open[message_id] = [session_id, run_key]

    def run_ended(
        self,
        session_id: str,
        outcome: Outcome,
        *,
        waiting: Container[Optional[str]] = (),
        error: Optional[Dict[str, str]] = None,
    ) -> None:
        """The run at work in the session ended: settle the messages read so
        far. Those of the runs in ``waiting`` (keys of runs that wait for
        their background tasks) stay open, and so do messages still in the
        queue: they start the next run. The run's own key does not name its
        messages: it changes when a new message joins the run."""
        for message_id, (session, key) in list(self._open.items()):
            if session == session_id and key is not None and key not in waiting:
                self.settle(session_id, message_id, outcome, error)

    def session_gone(self, session_id: str) -> None:
        """The chat was deleted, or started over: nothing will read them."""
        for message_id, (session, _) in list(self._open.items()):
            if session == session_id:
                self.settle(session_id, message_id, Outcome.STOPPED)

    def settle(
        self,
        session_id: str,
        message_id: str,
        outcome: Outcome,
        error: Optional[Dict[str, str]] = None,
    ) -> None:
        self._open.pop(message_id, None)
        settled = Settled(session_id, message_id, outcome, error)
        self._settled[message_id] = settled
        while len(self._settled) > _KEPT_OUTCOMES:
            self._settled.popitem(last=False)
        if self._listener is None:
            return
        try:
            self._listener(settled)
        except Exception as exc:
            logger.warning(f"[MESSAGE] Could not report how {message_id} ended: {exc}")

    # ── asking ──

    def is_open(self, message_id: str) -> bool:
        return message_id in self._open

    def is_read(self, message_id: str) -> bool:
        """Open, and a run took it in."""
        return self._open.get(message_id, (None, None))[1] is not None

    def outcome_of(self, message_id: str) -> Optional[Settled]:
        return self._settled.get(message_id)


def ids_of(payload: Optional[Dict[str, Any]]) -> List[str]:
    """The ids of the user messages a trigger's payload carries."""
    return [
        entry["message_id"]
        for entry in (payload or {}).get("queued_user_messages") or []
        if isinstance(entry, dict) and entry.get("message_id")
    ]


def run_ids_of(payload: Optional[Dict[str, Any]]) -> List[str]:
    """The ids of every message the run of this trigger took in: those of its
    turns so far, and those that come with the trigger."""
    carried = (payload or {}).get(RUN_IDS_KEY) or []
    return list(dict.fromkeys([*carried, *ids_of(payload)]))


__all__ = [
    "MessageOutcomes",
    "Outcome",
    "RUN_IDS_KEY",
    "Settled",
    "current_message_id",
    "ids_of",
    "run_ids_of",
]
