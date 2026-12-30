"""Pending approvals: the gate asks, the user answers on an approval card.

- Each request has an id; the card answers it with ``allow_once``,
  ``allow_session`` or ``deny``. ``allow_session`` covers the same action
  for the rest of the session; for a command it covers that exact command
  in that folder only, so one approval never lets every later command
  through.
- Hidden characters in inputs (invisible, bidi, odd spaces) are shown as
  ``\\u{XXXX}`` on the card, so a command cannot look like another one.
- When the owner is writing from a chat app, the request is also asked in
  that chat and answered there with 1, 2 or 3 (app/security/owner_chat.py);
  whichever answer comes first wins. One request is open in a chat at a
  time, so an answer always means the prompt just above it; the chat is told
  how each one ended, and a late answer is told it already ended.
- No answer within the timeout, or no window to show the card in, counts as
  a denial.
- Consecutive denials in a session are counted, so the agent can be told to
  stop and ask instead of trying again.

Only the waiting action blocks; other sessions and actions keep running.
"""

from __future__ import annotations

import asyncio
import time
import unicodedata
import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple

from agent_core.core.impl.action.context import current_action_run_id
from agent_core.utils.logger import logger


class Decision(str, Enum):
    ALLOW_ONCE = "allow_once"
    ALLOW_SESSION = "allow_session"
    DENY = "deny"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    # Asked in the owner's chat app, but the message could not be sent and
    # no CraftBot window was open either.
    UNDELIVERED = "undelivered"

    @property
    def allowed(self) -> bool:
        return self in (Decision.ALLOW_ONCE, Decision.ALLOW_SESSION)


@dataclass
class ApprovalRequest:
    id: str
    session_id: str
    action_name: str
    action_display_name: str
    effects: List[str]
    reason: str  # "high_risk", "untrusted_content" or "risky_command"
    reason_detail: str
    inputs: Dict[str, Any]
    created_at: float
    expires_at: float
    # The run of the action it is about: the id of its row in the chat.
    run_id: Optional[str] = None
    # What "allow for this session" grants; not shown on the card.
    grant_key: str = ""
    # "command": this exact command only; "files": every file change;
    # "action": this action.
    grant_scope: str = "action"
    # The chat app the owner is writing from (owner_chat.OwnerChat), where
    # the request is asked as well.
    chat: Optional[Any] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data.pop("grant_key", None)
        data.pop("chat", None)
        return data


Notifier = Callable[[Dict[str, Any]], Awaitable[None]]
ChatAsker = Callable[[Any, ApprovalRequest], Awaitable[bool]]
# Tells the owner's chat how a request ended ("allow_once", "timeout", ...,
# or "ended" for an answer that came too late).
ChatTeller = Callable[[Any, str], Awaitable[None]]

# How long after a chat request ends a stray 1, 2 or 3 is still taken as a
# late answer to it rather than a new message.
_LATE_ANSWER_S = 600.0


def _chat_key(chat: Any) -> Tuple[str, str]:
    return (chat.integration, chat.channel_id)

# Inputs larger than this are shortened on the card; the action still gets
# the full value. A command is shown up to 16 KB, so what runs is what the
# user reads.
_PREVIEW_CHARS = 2000
_COMMAND_PREVIEW_CHARS = 16 * 1024

# Characters that can hide or disguise text (Cc, Cf, Cs, Zl, Zp and odd
# spaces); line breaks and tabs stay as they are.
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_ODD_SPACES = frozenset(
    "\u00a0\u1680\u202f\u205f\u3000\u115f\u1160\u3164\uffa0"
    + "".join(chr(c) for c in range(0x2000, 0x200B))
)


def show_hidden(text: str) -> str:
    if text.isascii() and text.isprintable():
        return text
    return "".join(
        f"\\u{{{ord(ch):X}}}"
        if ch not in "\n\t"
        and (ch in _ODD_SPACES or unicodedata.category(ch) in _HIDDEN_CATEGORIES)
        else ch
        for ch in text
    )


def _shown(value: Any, limit: int) -> Any:
    if isinstance(value, str):
        value = show_hidden(value)
        if len(value) > limit:
            value = value[:limit] + f"… ({len(value)} characters)"
        return value
    if isinstance(value, dict):
        return {k: _shown(v, limit) for k, v in value.items()}
    if isinstance(value, list):
        return [_shown(v, limit) for v in value]
    return value


def _preview(inputs: Dict[str, Any], command_keys=()) -> Dict[str, Any]:
    shown: Dict[str, Any] = {}
    for key, value in inputs.items():
        if key.startswith("_"):
            continue  # internal routing keys, not chosen by the agent
        limit = _COMMAND_PREVIEW_CHARS if key in command_keys else _PREVIEW_CHARS
        shown[key] = _shown(value, limit)
    return shown


@dataclass
class ApprovalBroker:
    _pending: Dict[str, Tuple[ApprovalRequest, asyncio.Future]] = field(
        default_factory=dict
    )
    _grants: Dict[str, Set[str]] = field(default_factory=dict)
    _denials: Dict[str, int] = field(default_factory=dict)
    _notify: Optional[Notifier] = None
    # Whether someone can answer in this chat now: a CraftBot window, or an
    # app that shows the chat.
    _ui_connected: Callable[[str], bool] = lambda session_id: False
    _ask_chat: Optional[ChatAsker] = None
    _tell_chat: Optional[ChatTeller] = None
    # Per chat: the request asked there now, the ones waiting their turn,
    # and when the last asked one ended.
    _asked: Dict[Tuple[str, str], str] = field(default_factory=dict)
    _queued: Dict[Tuple[str, str], List[str]] = field(default_factory=dict)
    _ended: Dict[Tuple[str, str], Tuple[Any, float]] = field(default_factory=dict)

    # ── wiring ──

    def attach_ui(self, notify: Notifier, is_connected: Callable[[str], bool]) -> None:
        self._notify = notify
        self._ui_connected = is_connected

    def ui_available(self, session_id: str) -> bool:
        try:
            return self._notify is not None and bool(self._ui_connected(session_id))
        except Exception:
            return False

    def attach_chat(self, ask: ChatAsker, tell: Optional[ChatTeller] = None) -> None:
        """How to ask the owner in the chat app they are writing from, and
        how to tell them the outcome."""
        self._ask_chat = ask
        self._tell_chat = tell

    def chat_available(self) -> bool:
        return self._ask_chat is not None

    # ── grants and denials ──

    def is_granted(self, session_id: str, grant_key: str) -> bool:
        return grant_key in self._grants.get(session_id, ())

    def consecutive_denials(self, session_id: str) -> int:
        return self._denials.get(session_id, 0)

    def clear_session(self, session_id: str) -> None:
        self._grants.pop(session_id, None)
        self._denials.pop(session_id, None)
        for request_id, (request, _) in list(self._pending.items()):
            if request.session_id == session_id:
                self.resolve(request_id, Decision.CANCELLED)

    # ── asking ──

    async def request(
        self,
        *,
        session_id: str,
        action_name: str,
        action_display_name: str,
        effects: List[str],
        reason: str,
        reason_detail: str,
        inputs: Dict[str, Any],
        timeout_s: float,
        grant_key: str = "",
        grant_scope: str = "action",
        command_keys: Tuple[str, ...] = (),
        chat: Optional[Any] = None,
    ) -> Decision:
        now = time.time()
        request = ApprovalRequest(
            id=uuid.uuid4().hex,
            session_id=session_id,
            action_name=action_name,
            action_display_name=action_display_name,
            effects=effects,
            reason=reason,
            reason_detail=reason_detail,
            inputs=_preview(inputs, command_keys),
            created_at=now,
            expires_at=now + timeout_s,
            run_id=current_action_run_id.get(),
            grant_key=grant_key or action_name,
            grant_scope=grant_scope,
            chat=chat,
        )
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[request.id] = (request, future)
        await self._send({"type": "security_approval_request", "data": request.to_dict()})
        if chat is not None:
            key = _chat_key(chat)
            if key in self._asked:
                # Another request is open in that chat: this one is asked
                # when it ends.
                self._queued.setdefault(key, []).append(request.id)
            else:
                # The chat is claimed before any await, so a request opened
                # meanwhile in it waits its turn instead of being asked too
                # (the owner's answer would then reach the wrong request).
                self._asked[key] = request.id
                if not await self._ask_in_chat(chat, request):
                    if self._asked.get(key) == request.id:
                        del self._asked[key]
                    if key not in self._asked:
                        await self._ask_claimed(key, self._claim_next(key))
                    if not self.ui_available(session_id):
                        self._finish(request, Decision.UNDELIVERED)
                        await self._send_resolved(request.id, Decision.UNDELIVERED)
                        return Decision.UNDELIVERED
        try:
            decision = await asyncio.wait_for(asyncio.shield(future), timeout_s)
        except asyncio.TimeoutError:
            decision = Decision.TIMEOUT
        except asyncio.CancelledError:
            # The turn was stopped while waiting; the card must not linger.
            self._finish(request, Decision.CANCELLED)
            await self._send_resolved(request.id, Decision.CANCELLED)
            await self._chat_ended(request, Decision.CANCELLED)
            raise
        self._finish(request, decision)
        await self._send_resolved(request.id, decision)
        await self._chat_ended(request, decision)
        return decision

    def resolve(self, request_id: str, decision: Decision) -> bool:
        """Answer a pending request (from the card). False if unknown."""
        entry = self._pending.get(request_id)
        if entry is None:
            return False
        _, future = entry

        def settle() -> None:
            if not future.done():
                future.set_result(decision)

        # Safe from any thread: the answer may arrive outside the loop the
        # waiting action runs on.
        future.get_loop().call_soon_threadsafe(settle)
        return True

    async def answer_from_chat(
        self, integration: str, account: str, channel_id: str, text: str
    ) -> bool:
        """Take the owner's 1, 2 or 3 in this chat as the answer to the
        request asked there, or tell them a late one already ended. False
        when it is not an answer, so the message reaches the agent as usual.
        The caller has checked the message is the owner's."""
        from app.security.owner_chat import parse_answer

        answer = parse_answer(text)
        if answer is None:
            return False
        request_id = self._asked.get((integration, channel_id))
        entry = self._pending.get(request_id) if request_id else None
        if entry is not None and entry[0].chat.is_chat(integration, account, channel_id):
            return self.resolve(request_id, Decision(answer))
        ended = self._ended.get((integration, channel_id))
        if ended is not None:
            chat, at = ended
            if chat.is_chat(integration, account, channel_id) and (
                time.monotonic() - at < _LATE_ANSWER_S
            ):
                await self._tell(chat, "ended")
                return True
        return False

    def pending(self) -> List[Dict[str, Any]]:
        return [request.to_dict() for request, _ in self._pending.values()]

    # ── internals ──

    def _finish(self, request: ApprovalRequest, decision: Decision) -> None:
        self._pending.pop(request.id, None)
        if decision == Decision.ALLOW_SESSION:
            self._grants.setdefault(request.session_id, set()).add(request.grant_key)
        if decision.allowed:
            self._denials.pop(request.session_id, None)
        elif decision in (Decision.DENY, Decision.TIMEOUT):
            self._denials[request.session_id] = self._denials.get(request.session_id, 0) + 1

    async def _chat_ended(self, request: ApprovalRequest, decision: Decision) -> None:
        """A request asked in a chat ended: say how, and ask the next one
        waiting for that chat."""
        chat = request.chat
        if chat is None:
            return
        key = _chat_key(chat)
        queue = self._queued.get(key, [])
        if request.id in queue:
            queue.remove(request.id)  # answered in the window before its turn
            return
        if self._asked.get(key) != request.id:
            return
        del self._asked[key]
        self._ended[key] = (chat, time.monotonic())
        # The next request takes the chat before the outcome is sent (an
        # await), so one opened meanwhile queues behind it.
        waiting = self._claim_next(key)
        if decision != Decision.UNDELIVERED:
            await self._tell(chat, decision.value)
        await self._ask_claimed(key, waiting)

    def _claim_next(self, key: Tuple[str, str]) -> Optional[ApprovalRequest]:
        """The next request still waiting for this chat, now holding it."""
        queue = self._queued.get(key, [])
        while queue:
            entry = self._pending.get(queue.pop(0))
            if entry is not None:
                self._asked[key] = entry[0].id
                return entry[0]
        return None

    async def _ask_claimed(
        self, key: Tuple[str, str], request: Optional[ApprovalRequest]
    ) -> None:
        """Ask a request that holds its chat; when the prompt cannot be sent,
        free the chat and ask the next one waiting."""
        while request is not None:
            if await self._ask_in_chat(request.chat, request):
                return
            if self._asked.get(key) == request.id:
                del self._asked[key]
            if not self.ui_available(request.session_id):
                self.resolve(request.id, Decision.UNDELIVERED)
            if key in self._asked:
                return  # another request took the chat meanwhile
            request = self._claim_next(key)

    async def _tell(self, chat: Any, outcome: str) -> None:
        if self._tell_chat is None:
            return
        try:
            await self._tell_chat(chat, outcome)
        except Exception as exc:
            logger.warning(f"[SECURITY] Could not tell the owner's chat: {exc}")

    async def _ask_in_chat(self, chat: Any, request: ApprovalRequest) -> bool:
        if self._ask_chat is None:
            return False
        try:
            return bool(await self._ask_chat(chat, request))
        except Exception as exc:
            logger.warning(f"[SECURITY] Could not ask in the owner's chat: {exc}")
            return False

    async def _send_resolved(self, request_id: str, decision: Decision) -> None:
        await self._send(
            {
                "type": "security_approval_resolved",
                "data": {"id": request_id, "decision": decision.value},
            }
        )

    async def _send(self, message: Dict[str, Any]) -> None:
        if self._notify is None:
            return
        try:
            await self._notify(message)
        except Exception as exc:
            logger.warning(f"[SECURITY] Could not reach the UI: {exc}")


broker = ApprovalBroker()
