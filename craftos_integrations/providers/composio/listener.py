"""Composio listener: events of the triggers CraftBot made, as they happen.

Composio streams a project's trigger events over one WebSocket (the Pusher
protocol), which is how its own command line listens; no public address is
needed. One connection carries every trigger of the account.

- It connects only while triggers are turned on and at least one exists, and
  reacts at once when that changes (``triggers.watch``).
- The stream carries the whole project, colleagues' triggers included. An
  event whose trigger is not one of CraftBot's own is dropped unread.
- A lost connection comes back by itself, after a growing pause. It never
  raises: the manager would pause the listener for good after five failures.
- The stream has no memory: what happens while CraftBot is off is missed.
- A trigger that fires more than ``HOURLY_LIMIT`` times in an hour is held
  back for the next hour, and the agent hears so once. An instruction whose
  own result sets the trigger off again would otherwise never end.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import OrderedDict, deque
from typing import Any, Deque, Dict, Optional, Tuple

from ...logger import get_logger
from .._shared import EmitFn
from . import triggers
from .catalog import catalog
from .text import compact

logger = get_logger(__name__)

IDLE_SECONDS = 100.0  # quiet this long: ask whether the other side is there
ANSWER_SECONDS = 30.0
FIRST_PAUSE = 2.0
LONGEST_PAUSE = 120.0
HOURLY_LIMIT = 60
EVENT_SIZE = 4_000
_SEEN_KEPT = 500
_MAX_PARTS = 1_000


def connect(url: str):
    """The WebSocket (tests replace this)."""
    import websockets

    return websockets.connect(
        url, open_timeout=20, close_timeout=2, ping_interval=None, max_size=2**22
    )


def without_copies(app: str, data: Any) -> Any:
    """Gmail events hold the message three times: as text, as a preview and as
    Google's raw, encoded original. The text is enough when there is one."""
    if app == "gmail" and isinstance(data, dict) and data.get("message_text"):
        return {k: v for k, v in data.items() if k not in ("payload", "preview")}
    return data


def event_text(data: Any, limit: int = EVENT_SIZE) -> Tuple[str, bool]:
    """What happened as ``name: value`` lines → (text, whether it was cut).

    Short values come first and nested ones last, so a cut loses the raw
    copies apps send along, not the sender, the subject and the ids."""
    if not isinstance(data, dict):
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        return text[:limit], len(text) > limit
    short, long, nested = [], [], []
    for key, value in compact(data).items():
        if isinstance(value, (dict, list)):
            nested.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
        else:
            line = f"{key}: {value}".strip()
            (short if len(line) <= 200 else long).append(line)
    text = "\n".join([*short, *long, *nested])
    return text[:limit], len(text) > limit


class PartsJoiner:
    """Puts together events too large for one message."""

    def __init__(self) -> None:
        self._parts: "OrderedDict[str, Dict[int, str]]" = OrderedDict()
        self._total: Dict[str, int] = {}

    def add(self, part: Any) -> Any:
        """The whole event once its last missing part arrived, else None."""
        try:
            key, index, chunk = str(part["id"]), int(part["index"]), str(part["chunk"])
        except (KeyError, TypeError, ValueError):
            return None
        if not 0 <= index < _MAX_PARTS:
            return None
        parts = self._parts.setdefault(key, {})
        parts[index] = chunk
        if part.get("final"):
            self._total[key] = index + 1
        if len(parts) == self._total.get(key):
            self._forget(key)
            try:
                return json.loads("".join(parts[i] for i in sorted(parts)))
            except ValueError:
                return None
        if len(self._parts) > 50:
            self._forget(next(iter(self._parts)))
        return None

    def _forget(self, key: str) -> None:
        self._parts.pop(key, None)
        self._total.pop(key, None)


class ComposioListener:
    """The trigger events of one Composio account."""

    def __init__(self, client: Any, emit: EmitFn) -> None:
        # Touch nothing on the client here: the conformance suite builds
        # listeners over a bare object.
        self._client = client
        self._emit = emit
        self._seen: "OrderedDict[str, None]" = OrderedDict()
        self._fired: Dict[str, Deque[float]] = {}
        self._held_until: Dict[str, float] = {}
        self._changed = asyncio.Event()

    def cursor(self) -> Optional[Dict[str, Any]]:
        return None  # nothing to resume: the stream has no memory

    async def stop(self) -> None:
        pass  # the manager cancels ``start``, which closes the connection

    def _wanted(self) -> bool:
        record = triggers.remembered(self._client.account_key)
        return bool(record.get("key") and record.get("triggers"))

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        unwatch = triggers.watch(lambda: loop.call_soon_threadsafe(self._changed.set))
        pause = FIRST_PAUSE
        try:
            while True:
                self._changed.clear()
                if not await asyncio.to_thread(self._wanted):
                    await self._changed.wait()
                    continue
                began = time.monotonic()
                try:
                    await self._listen()
                    continue
                except Exception as e:
                    logger.info(
                        f"[COMPOSIO] Event stream closed ({type(e).__name__}: {e}); "
                        f"connecting again in {pause:.0f}s"
                    )
                if time.monotonic() - began > 60:
                    pause = FIRST_PAUSE  # it was up for a while
                try:
                    await asyncio.wait_for(self._changed.wait(), pause)
                except asyncio.TimeoutError:
                    pass
                pause = min(pause * 2, LONGEST_PAUSE)
        finally:
            unwatch()

    async def _listen(self) -> None:
        """One connection. Returns when it is no longer wanted; anything that
        goes wrong raises."""
        account = self._client.account_key
        stream = await asyncio.to_thread(triggers.stream_details, account)
        joiner = PartsJoiner()
        async with connect(stream["url"]) as ws:
            changed = asyncio.ensure_future(self._changed.wait())
            incoming = asyncio.ensure_future(ws.recv())
            asked = False
            try:
                while True:
                    done, _ = await asyncio.wait(
                        {changed, incoming},
                        timeout=ANSWER_SECONDS if asked else IDLE_SECONDS,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if changed in done:
                        self._changed.clear()
                        if not await asyncio.to_thread(self._wanted):
                            return
                        changed = asyncio.ensure_future(self._changed.wait())
                    if incoming in done:
                        message = json.loads(incoming.result())
                        incoming = asyncio.ensure_future(ws.recv())
                        asked = False
                        await self._handle(
                            ws, account, stream["channel"], message, joiner
                        )
                    elif not done:
                        if asked:
                            raise ConnectionError("no answer")
                        await ws.send(json.dumps({"event": "pusher:ping", "data": {}}))
                        asked = True
            finally:
                changed.cancel()
                incoming.cancel()
                await asyncio.gather(changed, incoming, return_exceptions=True)

    async def _handle(
        self, ws: Any, account: str, channel: str, message: Any, joiner: PartsJoiner
    ) -> None:
        if not isinstance(message, dict):
            return
        kind, data = message.get("event"), message.get("data")
        if isinstance(data, str) and data:
            try:
                data = json.loads(data)
            except ValueError:
                pass
        if kind == "pusher:connection_established":
            auth = await asyncio.to_thread(
                triggers.stream_auth, account, channel, str(data["socket_id"])
            )
            await ws.send(
                json.dumps(
                    {
                        "event": "pusher:subscribe",
                        "data": {"channel": channel, "auth": auth},
                    }
                )
            )
        elif kind == "pusher_internal:subscription_succeeded":
            logger.info("[COMPOSIO] Listening for trigger events")
        elif kind == "pusher:ping":
            await ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
        elif kind in ("pusher:error", "pusher:subscription_error"):
            raise ConnectionError(f"refused: {str(data)[:200]}")
        elif message.get("channel") != channel:
            return
        elif kind == "chunked-trigger_to_client":
            whole = joiner.add(data)
            if whole is not None:
                await self._report(account, whole)
        elif kind == "trigger_to_client":
            await self._report(account, data)

    async def _report(self, account: str, event: Any) -> None:
        """Hand one event to the agent, if it is ours and new."""
        about = event.get("metadata") if isinstance(event, dict) else None
        trigger_id = str((about or {}).get("trigger_id") or "")
        own = await asyncio.to_thread(triggers.own_triggers, account)
        trigger = own.get(trigger_id)
        if trigger is None:
            return
        event_id = str(event.get("id") or about.get("log_id") or "")
        if event_id:
            if event_id in self._seen:
                return
            self._seen[event_id] = None
            if len(self._seen) > _SEEN_KEPT:
                self._seen.popitem(last=False)
        held = self._over_limit(trigger_id)
        if held is None:
            return
        app = catalog.get(trigger["app"])
        text, cut = event_text(without_copies(trigger["app"], event.get("data")))
        notice = ""
        if held:
            notice = (
                f"This trigger fired more than {HOURLY_LIMIT} times within an hour, so "
                "CraftBot holds its events back for the next hour."
            )
        try:
            await self._emit(
                {
                    "source": "Composio",
                    "integrationType": "composio",
                    "contactId": trigger["app"],
                    "contactName": app.name if app else trigger["app"],
                    "messageBody": notice or text or "(no details)",
                    "channelId": "",
                    "channelName": "",
                    "messageId": event_id,
                    "is_self_message": False,
                    "raw": {},
                    "attachments": [],
                    "truncated": cut and not notice,
                    "app_event": {
                        "name": trigger["name"],
                        "trigger_id": trigger_id,
                        "app_account": trigger.get("app_account") or "",
                        "instructions": ""
                        if notice
                        else trigger.get("instructions") or "",
                        "notice": bool(notice),
                    },
                }
            )
        except Exception as e:
            logger.error(f"[COMPOSIO] An event was not delivered: {e}")

    def _over_limit(self, trigger_id: str) -> Optional[bool]:
        """False: report the event. True: it is the one over the limit. None:
        the trigger is being held back."""
        now = time.monotonic()
        if now < self._held_until.get(trigger_id, 0.0):
            return None
        fired = self._fired.setdefault(trigger_id, deque())
        while fired and now - fired[0] > 3600:
            fired.popleft()
        fired.append(now)
        if len(fired) <= HOURLY_LIMIT:
            return False
        fired.clear()
        self._held_until[trigger_id] = now + 3600
        return True
