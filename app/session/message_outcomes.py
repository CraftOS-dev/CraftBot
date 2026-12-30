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

A message is open from the moment the agent accepts it. The run that reads it
settles it. Nothing here is saved: after a restart, the messages of queued
triggers are read again and settle as usual.
"""

from __future__ import annotations

from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, Dict, Iterable, List, Optional

from app.logger import logger

# The id the sender gave the message being submitted in this context; None for
# a message nobody waits for. The agent keeps it with the queued message.
current_message_id: ContextVar[Optional[str]] = ContextVar(
    "current_message_id", default=None
)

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
            self._open[message_id] = [session_id, run_key]

    def run_ended(
        self,
        session_id: str,
        outcome: Outcome,
        *,
        run_key: Optional[str] = None,
        error: Optional[Dict[str, str]] = None,
    ) -> None:
        """A run of the session ended: settle the messages it read (with no
        ``run_key``, those of every run). Messages still in the queue stay
        open: they start the next run."""
        for message_id, (session, key) in list(self._open.items()):
            if session == session_id and key is not None and run_key in (None, key):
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

    def outcome_of(self, message_id: str) -> Optional[Settled]:
        return self._settled.get(message_id)


def ids_of(payload: Optional[Dict[str, Any]]) -> List[str]:
    """The ids of the user messages a trigger's payload carries."""
    return [
        entry["message_id"]
        for entry in (payload or {}).get("queued_user_messages") or []
        if isinstance(entry, dict) and entry.get("message_id")
    ]


__all__ = [
    "MessageOutcomes",
    "Outcome",
    "Settled",
    "current_message_id",
    "ids_of",
]
