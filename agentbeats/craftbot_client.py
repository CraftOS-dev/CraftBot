"""Headless client for a running CraftBot backend (browser edition).

Talks to the same /ws endpoint the browser UI uses:
  1. GET /api/session-token (loopback Host, no Origin)
  2. Connect /ws with a loopback Origin and the subprotocols
     ["craftbot", "craftbot-auth.<token>"]
  3. Send {"type": "message", "content": ..., "sessionId": "new" | <id>}
  4. Collect "chat_message" frames from the agent until the session's
     "session_busy" frame goes idle again.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Awaitable, Callable, Optional, Tuple

import aiohttp

FOLLOW_UP = (
    "No user is available to answer questions. Make reasonable assumptions, "
    "finish the task completely and send the final answer as your last message."
)


class CraftBotClient:
    def __init__(self, port: int = 7926, host: str = "127.0.0.1") -> None:
        self.port = port
        self.host = host
        self._http: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._reader: Optional[asyncio.Task] = None
        self._queue: Optional[asyncio.Queue] = None
        self._lock = asyncio.Lock()

    @property
    def base(self) -> str:
        return f"{self.host}:{self.port}"

    async def connect(self) -> None:
        self._http = aiohttp.ClientSession()
        async with self._http.get(f"http://{self.base}/api/session-token") as resp:
            resp.raise_for_status()
            token = (await resp.json())["token"]
        self._ws = await self._http.ws_connect(
            f"ws://{self.base}/ws",
            protocols=("craftbot", f"craftbot-auth.{token}"),
            origin=f"http://{self.base}",
            max_msg_size=100 * 1024 * 1024,
            heartbeat=30,
        )
        self._reader = asyncio.create_task(self._read_loop())

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
        if self._ws:
            await self._ws.close()
        if self._http:
            await self._http.close()

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def _read_loop(self) -> None:
        assert self._ws is not None
        async for msg in self._ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                continue
            try:
                data = json.loads(msg.data)
            except ValueError:
                continue
            if self._queue is not None:
                self._queue.put_nowait(data)

    async def ask(
        self,
        text: str,
        session_id: Optional[str] = None,
        timeout: float = 1800,
        on_progress: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> Tuple[str, str]:
        """Send one task and wait for the run to finish.

        Returns (session_id, final_answer). Calls on_progress with the text of
        mid-run agent messages.
        """
        async with self._lock:
            deadline = time.monotonic() + timeout
            sid = session_id
            answer = ""
            message = text
            for _ in range(4):  # first send + up to 3 "no user" follow-ups
                sid, replies = await self._one_round(
                    message, sid, deadline, on_progress
                )
                final = [r for r in replies if not _is_progress(r)]
                last = (final or replies or [None])[-1]
                if last is not None:
                    answer = last.get("content") or answer
                asked = bool(last and (last.get("questions") or last.get("options")))
                if not asked or time.monotonic() >= deadline:
                    break
                message = FOLLOW_UP
            return sid or "", answer

    async def _one_round(
        self,
        text: str,
        session_id: Optional[str],
        deadline: float,
        on_progress: Optional[Callable[[str], Awaitable[None]]],
    ):
        assert self._ws is not None
        queue: asyncio.Queue = asyncio.Queue()
        self._queue = queue
        client_id = uuid.uuid4().hex
        sid = session_id
        replies: list = []
        seen_busy = False
        started = time.monotonic()
        await self._ws.send_json(
            {
                "type": "message",
                "content": text,
                "sessionId": session_id or "new",
                "clientId": client_id,
            }
        )
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), min(remaining, 20))
                except asyncio.TimeoutError:
                    if not seen_busy and time.monotonic() - started > 120:
                        break  # the run never started
                    continue
                kind = data.get("type")
                body = data.get("data") or {}
                if kind == "session_created" and body.get("clientId") == client_id:
                    sid = (body.get("session") or {}).get("id") or sid
                elif kind == "session_busy" and body.get("sessionId") == sid:
                    if body.get("busy"):
                        seen_busy = True
                    elif seen_busy:
                        break
                elif (
                    kind == "chat_message"
                    and body.get("sessionId") == sid
                    and body.get("sender") == "agent"
                ):
                    replies.append(body)
                    if _is_progress(body) and on_progress and body.get("content"):
                        await on_progress(str(body["content"]))
            # Late frames that were queued right behind the idle signal.
            await asyncio.sleep(1.0)
            while not queue.empty():
                data = queue.get_nowait()
                body = data.get("data") or {}
                if (
                    data.get("type") == "chat_message"
                    and body.get("sessionId") == sid
                    and body.get("sender") == "agent"
                ):
                    replies.append(body)
        finally:
            self._queue = None
        return sid, replies


def _is_progress(msg: dict) -> bool:
    return bool(msg.get("continueWork") or msg.get("continue_work"))
