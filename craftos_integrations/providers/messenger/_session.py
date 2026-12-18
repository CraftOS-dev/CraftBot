"""One live Messenger connection per account, plus its local message log.

The account is a personal Facebook account, signed in with its browser
cookies (see ``_signin.py``). ``fbchat-v2`` does the protocol work: its Go
helper (mautrix-meta + whatsmeow, downloaded once and checked against the
SHA-256 sums shipped in the package) keeps one socket for regular chats and
one for end-to-end encrypted chats, and reports every event to us.

The connection runs in a thread of its own, so it never depends on which
asyncio loop asked for it: the listener drains events from a thread-safe
queue, and actions call the helper's blocking RPCs from worker threads.

Encrypted chats keep no readable history on Facebook's servers, so every
message seen while connected (received, sent from the phone, or sent by the
agent) is written to a local log under ``.credentials/messenger/<id>/``.
Regular chats can also be read back from Facebook (``fetch_history``).

The E2EE device keys are saved next to the log (``e2ee_device.json``), so a
restart reuses the same device instead of pairing a new one each time.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import shutil
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from ...config import ConfigStore
from ...logger import get_logger

logger = get_logger(__name__)

MAX_CHATS = 500
MAX_MESSAGES_PER_CHAT = 200
EVENT_QUEUE_SIZE = 1000
# First start downloads the helper (~30 MB) and pairs the encrypted device.
READY_TIMEOUT = 120.0
SAVE_INTERVAL = 2.0
CHAT_LIST_TTL = 60.0
# A thread that died for a reason other than a signed-out account is
# restarted on the next use, but not more often than this.
RESTART_DELAY = 15.0

SELF_WORDS = frozenset({"me", "self", "myself", "user", "owner"})

SIGNED_OUT_MESSAGE = (
    "Facebook signed this Messenger session out. Reconnect Facebook Messenger "
    "in Settings and sign in again."
)
NOT_INSTALLED_MESSAGE = (
    "Facebook Messenger support is not installed yet. Restart CraftBot to "
    "install it, then try again."
)


def state_dir(identity: str) -> Path:
    return Path(ConfigStore.project_root) / ".credentials" / "messenger" / identity


def run_coro(coro: Any) -> Any:
    """Run a coroutine to completion from a plain thread.

    A fresh loop per call: ``asyncio.run`` cannot be used here because
    nest_asyncio (applied by another provider at import) patches it to look
    up the current thread's loop, which worker threads do not have.
    """
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def jid_user(jid: str) -> str:
    return jid.partition("@")[0].partition(":")[0]


def chat_key(target: Any) -> str:
    """One key per chat, whichever channel the message came through.

    A one-to-one encrypted chat is ``<person id>@msgr`` and its regular
    counterpart is thread ``<person id>``: both are the person's id here.
    """
    if isinstance(target, str) and "@" in target:
        return jid_user(target) if target.endswith("@msgr") else target
    return str(target)


class SessionProblem(RuntimeError):
    """A connection problem worded for the person using CraftBot."""


# ════════════════════════════════════════════════════════════════════════
# Local log: chats, messages, names
# ════════════════════════════════════════════════════════════════════════


class Store:
    """Chats, recent messages and known names for one account, on disk.

    Thread-safe; written at most every ``SAVE_INTERVAL`` seconds (and on
    ``flush``), atomically.
    """

    def __init__(self, path: Optional[Path]) -> None:
        self._path = path
        self._lock = threading.RLock()
        self.chats: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
        self.messages: Dict[str, List[Dict[str, Any]]] = {}
        self.names: Dict[str, str] = {}
        self._where: Dict[str, str] = {}
        self._dirty = False
        self._saved_at = 0.0
        self.chats_fetched_at = 0.0
        self._load()

    # ── persistence ──────────────────────────────────────────────────────

    def _load(self) -> None:
        if self._path is None:
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for chat in data.get("chats") or []:
            if isinstance(chat, dict) and chat.get("key"):
                self.chats[str(chat["key"])] = chat
        for key, items in (data.get("messages") or {}).items():
            if isinstance(items, list):
                kept = [m for m in items if isinstance(m, dict) and m.get("id")]
                self.messages[str(key)] = kept
                for m in kept:
                    self._where[str(m["id"])] = str(key)
        names = data.get("names")
        if isinstance(names, dict):
            self.names = {str(k): str(v) for k, v in names.items() if v}

    def _maybe_save(self) -> None:
        self._dirty = True
        if time.monotonic() - self._saved_at >= SAVE_INTERVAL:
            self.flush()

    def flush(self) -> None:
        if self._path is None:
            return
        with self._lock:
            if not self._dirty:
                return
            data = {
                "chats": list(self.chats.values()),
                "messages": self.messages,
                "names": self.names,
            }
            self._dirty = False
            self._saved_at = time.monotonic()
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self._path.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self._path)
            except OSError as e:
                logger.warning(f"[MESSENGER] could not save the message log: {e}")

    # ── chats ────────────────────────────────────────────────────────────

    def note_chat(self, key: str, **fields: Any) -> Dict[str, Any]:
        with self._lock:
            chat = self.chats.get(key) or {"key": key}
            for k, v in fields.items():
                if v in (None, "") and k in chat:
                    continue
                chat[k] = v
            self.chats[key] = chat
            self.chats.move_to_end(key)
            while len(self.chats) > MAX_CHATS:
                old, _ = self.chats.popitem(last=False)
                for m in self.messages.pop(old, []):
                    self._where.pop(str(m["id"]), None)
            self._maybe_save()
            return chat

    def chat(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            chat = self.chats.get(key)
            return dict(chat) if chat else None

    def all_chats(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(c) for c in self.chats.values()]

    # ── messages ─────────────────────────────────────────────────────────

    def record(self, message: Dict[str, Any]) -> bool:
        """Add a message; False when it was already there."""
        mid = str(message["id"])
        key = str(message["chat"])
        with self._lock:
            if mid in self._where:
                return False
            items = self.messages.setdefault(key, [])
            items.append(message)
            items.sort(key=lambda m: m.get("timestamp_ms") or 0)
            while len(items) > MAX_MESSAGES_PER_CHAT:
                gone = items.pop(0)
                self._where.pop(str(gone["id"]), None)
            self._where[mid] = key
            self._maybe_save()
            return True

    def get(self, message_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            key = self._where.get(str(message_id))
            if key is None:
                return None
            for m in self.messages.get(key, []):
                if str(m["id"]) == str(message_id):
                    return dict(m)
            return None

    def update(self, message_id: str, **fields: Any) -> bool:
        with self._lock:
            key = self._where.get(str(message_id))
            if key is None:
                return False
            for m in self.messages.get(key, []):
                if str(m["id"]) == str(message_id):
                    m.update(fields)
                    self._maybe_save()
                    return True
            return False

    def react(self, message_id: str, person: str, emoji: str) -> None:
        with self._lock:
            message = None
            key = self._where.get(str(message_id))
            for m in self.messages.get(key or "", []):
                if str(m["id"]) == str(message_id):
                    message = m
            if message is None:
                return
            reactions = dict(message.get("reactions") or {})
            if emoji:
                reactions[person] = emoji
            else:
                reactions.pop(person, None)
            message["reactions"] = reactions
            self._maybe_save()

    def recent(self, key: str, limit: int) -> List[Dict[str, Any]]:
        with self._lock:
            items = self.messages.get(key, [])
            return [dict(m) for m in items[-limit:]]

    def search(self, text: str, key: Optional[str], limit: int) -> List[Dict[str, Any]]:
        needle = text.casefold()
        with self._lock:
            keys = [key] if key else list(self.messages)
            found = [
                dict(m)
                for k in keys
                for m in self.messages.get(k, [])
                if needle in str(m.get("text") or "").casefold()
            ]
        found.sort(key=lambda m: m.get("timestamp_ms") or 0, reverse=True)
        return found[:limit]

    def forget_messages(self) -> None:
        with self._lock:
            self.messages.clear()
            self._where.clear()
            self._maybe_save()


# ════════════════════════════════════════════════════════════════════════
# The live connection
# ════════════════════════════════════════════════════════════════════════


def _attachments(raw: Iterable[Any]) -> List[Dict[str, Any]]:
    """Attachment metadata as the helper reported it (download keys kept)."""
    out = []
    for item in raw or ():
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "type": str(item.get("type") or "file").lower(),
                "url": str(item.get("url") or ""),
                "file_name": str(item.get("fileName") or ""),
                "mime_type": str(item.get("mimeType") or ""),
                "file_size": int(item.get("fileSize") or 0),
                "preview_url": str(item.get("previewUrl") or ""),
                "duration": int(item.get("duration") or 0),
                "latitude": item.get("latitude"),
                "longitude": item.get("longitude"),
                "description": str(item.get("description") or ""),
                "direct_path": str(item.get("directPath") or ""),
                "media_key": str(item.get("mediaKey") or ""),
                "media_sha256": str(item.get("mediaSha256") or ""),
                "media_enc_sha256": str(item.get("mediaEncSha256") or ""),
            }
        )
    return out


class MessengerSession:
    """The helper process, its events and its RPCs for one account."""

    def __init__(
        self,
        identity: str,
        cookies: str,
        *,
        root: Optional[Path] = None,
        listener_factory: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.identity = identity
        self.user_id = identity
        self.cookies = cookies
        self._root = root if root is not None else state_dir(identity)
        self.store = Store(self._root / "messages.json")
        self._factory = listener_factory
        self._lock = threading.RLock()
        self._thread: Optional[threading.Thread] = None
        self._listener: Any = None
        self._data_fb: Optional[Dict[str, Any]] = None
        self._ready = threading.Event()
        self._have_data = threading.Event()
        self._stopping = threading.Event()
        self._events: "queue.Queue[Dict[str, Any]]" = queue.Queue(EVENT_QUEUE_SIZE)
        self._agent_sent: "OrderedDict[str, float]" = OrderedDict()
        self.signed_out = False
        self.problem = ""
        self.last_event_at = 0.0
        self.connected_at = 0.0
        self._died_at = 0.0

    # ── lifecycle ────────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    def ensure_started(self) -> None:
        if self.signed_out:
            raise SessionProblem(self.problem or SIGNED_OUT_MESSAGE)
        with self._lock:
            if self.running:
                return
            if self._died_at and time.monotonic() - self._died_at < RESTART_DELAY:
                raise SessionProblem(
                    self.problem or "Messenger is reconnecting. Try again shortly."
                )
            self._stopping.clear()
            self._ready.clear()
            self._thread = threading.Thread(
                target=self._run, name=f"messenger-{self.identity}", daemon=True
            )
            self._thread.start()

    def wait_ready(self, timeout: float = READY_TIMEOUT) -> None:
        self.ensure_started()
        deadline = time.monotonic() + timeout
        while not self._ready.wait(0.25):
            if self.signed_out:
                raise SessionProblem(self.problem or SIGNED_OUT_MESSAGE)
            if not self.running and self.problem:
                raise SessionProblem(self.problem)
            if time.monotonic() >= deadline:
                raise SessionProblem(
                    self.problem
                    or "Messenger is still connecting. Try again in a minute."
                )

    def data_fb(self, timeout: float = 60.0) -> Dict[str, Any]:
        """The signed-in web session (tokens for Facebook's web endpoints)."""
        self.ensure_started()
        if not self._have_data.wait(timeout):
            raise SessionProblem(self.problem or "Messenger is still connecting.")
        if self.signed_out:
            raise SessionProblem(self.problem or SIGNED_OUT_MESSAGE)
        data = self._data_fb
        if data is None:
            raise SessionProblem(self.problem or "Messenger is not connected.")
        return data

    def _make_listener(self, data_fb: Dict[str, Any]) -> Any:
        if self._factory is not None:
            return self._factory(data_fb, self)
        from fbchat_v2._messaging._listening_e2ee import listeningE2EEEvent

        self._root.mkdir(parents=True, exist_ok=True)
        return listeningE2EEEvent(
            data_fb,
            log_level="none",
            device_path=str(self._root / "e2ee_device.json"),
            e2ee_memory_only=False,
            enable_e2ee=True,
        )

    def _load_data_fb(self) -> Optional[Dict[str, Any]]:
        from fbchat_v2._core._session import dataGetHome

        return run_coro(dataGetHome(self.cookies))

    def _run(self) -> None:
        listener = None
        try:
            data = self._load_data_fb()
            if not data:
                self.signed_out = True
                self.problem = SIGNED_OUT_MESSAGE
                return
            if str(data.get("FacebookID") or "") != self.user_id:
                self.signed_out = True
                self.problem = (
                    "These sign-in cookies belong to a different Facebook account. "
                    "Reconnect Facebook Messenger in Settings."
                )
                return
            self._data_fb = data
            self._have_data.set()
            if self._stopping.is_set():
                return
            listener = self._make_listener(data)
            listener.on_message(self._on_raw)
            if hasattr(listener, "set_connection_state_callback"):
                listener.set_connection_state_callback(self._on_state)
            with self._lock:
                self._listener = listener
            if self._stopping.is_set():
                return
            listener.connect_mqtt_blocking()
        except ImportError:
            self.problem = NOT_INSTALLED_MESSAGE
            logger.warning(f"[MESSENGER] {self.identity}: {self.problem}")
        except Exception as e:  # noqa: BLE001 - every failure is reported
            if not self._stopping.is_set():
                self._note_failure(e)
        finally:
            with self._lock:
                if self._listener is listener:
                    self._listener = None
            self._ready.clear()
            self._have_data.set()  # wake waiters; they re-check the state
            if not self._stopping.is_set():
                self._died_at = time.monotonic()
            self.store.flush()

    def _note_failure(self, error: BaseException) -> None:
        # The library's own classifier: a revoked or checkpointed session
        # is "auth_required" (its state callback reports the same).
        try:
            from fbchat_v2._messaging._bridge_errors import (
                _classify_bridge_connection_error,
            )

            reason = _classify_bridge_connection_error(error)
        except Exception:  # noqa: BLE001
            reason = ""
        if reason == "auth_required" or self.signed_out:
            self.signed_out = True
            self.problem = SIGNED_OUT_MESSAGE
        else:
            text = str(error) or type(error).__name__
            self.problem = f"Messenger disconnected: {text}"
        logger.warning(f"[MESSENGER] {self.identity}: {self.problem}")

    def _on_state(self, status: Dict[str, Any]) -> None:
        state = str((status or {}).get("state") or "")
        if state == "connected":
            self.problem = ""
            self.connected_at = time.time()
            self._ready.set()
        elif state == "auth_required":
            self.signed_out = True
            self.problem = SIGNED_OUT_MESSAGE
            self._ready.clear()
        elif state in ("reconnecting", "fatal", "stopped"):
            self._ready.clear()
            if state == "reconnecting":
                self.problem = "Messenger lost its connection and is reconnecting."

    def stop(self) -> None:
        self._stopping.set()
        with self._lock:
            listener = self._listener
            thread = self._thread
        if listener is not None:
            try:
                listener.stop()
            except Exception as e:  # noqa: BLE001
                logger.info(f"[MESSENGER] stopping the helper: {e}")
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=15)
        self._ready.clear()
        self.store.flush()

    # ── events ───────────────────────────────────────────────────────────

    def _on_raw(self, event: Dict[str, Any]) -> None:
        """Runs on the helper's reader thread: record, then queue."""
        try:
            self._handle(event)
        except Exception as e:  # noqa: BLE001 - never kill the reader thread
            logger.warning(f"[MESSENGER] event skipped: {type(e).__name__}: {e}")

    def _handle(self, event: Dict[str, Any]) -> None:
        from fbchat_v2._messaging._router import parse_bridge_event

        kind = event.get("type")
        if kind in ("ready", "e2eeConnected", "reconnected"):
            self.problem = ""
            self.connected_at = self.connected_at or time.time()
            self._ready.set()
            return
        parsed = parse_bridge_event(
            "messenger", event, actor=self.user_id, include_self=True
        )
        if parsed is None:
            return
        self.last_event_at = time.time()
        if parsed.kind == "message":
            if self.store.get(parsed.message_id) is not None:
                return  # a redelivery: the chat's state must not move back
            data = event.get("data") or {}
            message = self._message_record(parsed, data)
            if self.store.record(message):
                self._enqueue({"kind": "message", "message": message})
        elif parsed.kind == "edit":
            self.store.update(parsed.message_id, text=parsed.text, edited=True)
        elif parsed.kind == "unsend":
            self.store.update(parsed.message_id, text="", unsent=True)
        elif parsed.kind == "reaction":
            person = parsed.sender_id or jid_user(parsed.sender_jid)
            self.store.react(parsed.message_id, person, parsed.emoji)

    def _message_record(self, parsed: Any, data: Dict[str, Any]) -> Dict[str, Any]:
        sender = parsed.sender_id or jid_user(parsed.sender_jid)
        key = chat_key(parsed.target)
        is_group = parsed.thread_type in (2, 8) or (
            isinstance(parsed.target, str) and not parsed.target.endswith("@msgr")
        )
        self.store.note_chat(
            key,
            target=parsed.target,
            e2ee=bool(parsed.e2ee),
            is_group=is_group,
            name=parsed.thread_name or None,
            last_message_ms=parsed.timestamp_ms,
            snippet=(parsed.text or "")[:120],
        )
        return {
            "id": parsed.message_id,
            "chat": key,
            "target": parsed.target,
            "e2ee": bool(parsed.e2ee),
            "sender_id": sender,
            "sender_jid": parsed.sender_jid,
            "own": sender == self.user_id,
            "text": parsed.text,
            "timestamp_ms": parsed.timestamp_ms,
            "reply_to_id": parsed.reply_to_id,
            "reply_to_text": parsed.reply_to_text,
            "attachments": _attachments(data.get("attachments")),
            "is_group": is_group,
            "thread_name": parsed.thread_name,
        }

    def _enqueue(self, item: Dict[str, Any]) -> None:
        try:
            self._events.put_nowait(item)
        except queue.Full:
            try:
                self._events.get_nowait()
            except queue.Empty:
                pass
            self._events.put_nowait(item)

    def next_events(self, timeout: float) -> List[Dict[str, Any]]:
        """Block up to ``timeout`` for events; return everything queued."""
        try:
            first = self._events.get(timeout=timeout)
        except queue.Empty:
            return []
        batch = [first]
        while True:
            try:
                batch.append(self._events.get_nowait())
            except queue.Empty:
                return batch

    def sent_by_agent(self, message_id: str) -> bool:
        return str(message_id) in self._agent_sent

    def _remember_sent(self, message_id: str) -> None:
        if not message_id:
            return
        self._agent_sent[str(message_id)] = time.time()
        while len(self._agent_sent) > 500:
            self._agent_sent.popitem(last=False)

    # ── helper RPCs ──────────────────────────────────────────────────────

    def _connected_listener(self) -> Any:
        self.wait_ready()
        with self._lock:
            listener = self._listener
        if listener is None:
            raise SessionProblem(self.problem or "Messenger is not connected.")
        return listener

    def actions(self) -> Any:
        return self._connected_listener().actions

    def send_text(
        self,
        target: Any,
        text: str,
        *,
        reply_to_id: str = "",
        reply_to_sender_jid: str = "",
    ) -> Dict[str, Any]:
        listener = self._connected_listener()
        if isinstance(target, str):
            result = listener.send_e2ee_message_blocking(
                target, text, reply_to_id, reply_to_sender_jid
            )
        else:
            result = listener.send_message_blocking(int(target), text, reply_to_id)
        return self._after_send(target, result, text=text)

    def send_file(
        self,
        target: Any,
        data: bytes,
        filename: str,
        mime_type: str,
        *,
        caption: str = "",
        reply_to_id: str = "",
        reply_to_sender_jid: str = "",
    ) -> Dict[str, Any]:
        actions = self.actions()
        major = mime_type.split("/", 1)[0]
        if isinstance(target, str):
            if major == "image" and mime_type != "image/gif":
                result = actions.send_e2ee_image_blocking(
                    target,
                    data,
                    mime_type,
                    caption,
                    0,
                    0,
                    reply_to_id,
                    reply_to_sender_jid,
                )
            elif major == "video":
                result = actions.send_e2ee_video_blocking(
                    target,
                    data,
                    mime_type,
                    caption,
                    0,
                    0,
                    0,
                    reply_to_id,
                    reply_to_sender_jid,
                )
            elif major == "audio":
                result = actions.send_e2ee_audio_blocking(
                    target,
                    data,
                    mime_type,
                    0,
                    False,
                    reply_to_id,
                    reply_to_sender_jid,
                )
            else:
                result = actions.send_e2ee_document_blocking(
                    target,
                    data,
                    filename,
                    mime_type,
                    reply_to_id,
                    reply_to_sender_jid,
                )
        elif major == "image":
            result = actions.send_image_blocking(
                int(target), data, filename, caption, reply_to_id
            )
        else:
            result = actions.send_file_blocking(
                int(target), data, filename, mime_type, caption, reply_to_id
            )
        return self._after_send(target, result, text=caption, file_name=filename)

    def _after_send(
        self, target: Any, result: Any, *, text: str = "", file_name: str = ""
    ) -> Dict[str, Any]:
        result = result if isinstance(result, dict) else {}
        message_id = str(result.get("messageId") or "")
        timestamp = int(result.get("timestampMs") or time.time() * 1000)
        self._remember_sent(message_id)
        key = chat_key(target)
        self.store.note_chat(
            key,
            target=target,
            e2ee=isinstance(target, str),
            last_message_ms=timestamp,
            snippet=(text or file_name)[:120],
        )
        if message_id:
            self.store.record(
                {
                    "id": message_id,
                    "chat": key,
                    "target": target,
                    "e2ee": isinstance(target, str),
                    "sender_id": self.user_id,
                    "sender_jid": "",
                    "own": True,
                    "text": text,
                    "timestamp_ms": timestamp,
                    "reply_to_id": "",
                    "reply_to_text": "",
                    "attachments": (
                        [{"type": "file", "file_name": file_name}] if file_name else []
                    ),
                    "sent_by_agent": True,
                }
            )
        return {
            "message_id": message_id,
            "timestamp_ms": timestamp,
            "delivery": result.get("deliveryStatus") or "",
        }

    # ── Facebook web endpoints ───────────────────────────────────────────

    def person_name(self, person_id: str) -> str:
        person_id = str(person_id)
        known = self.store.names.get(person_id)
        if known:
            return known
        info = self.person_info(person_id)
        return str(info.get("name") or "")

    def person_info(self, person_id: str) -> Dict[str, Any]:
        from fbchat_v2._features._facebook import _get_user_info

        result = run_coro(_get_user_info.func(self.data_fb(), str(person_id)))
        if not isinstance(result, dict) or result.get("error"):
            return {}
        info = {
            "id": str(result.get("idUser") or person_id),
            "name": result.get("nameUser") or "",
            "first_name": result.get("firstName") or "",
            "username": result.get("Username") or "",
            "profile_url": result.get("urlProfile") or "",
            "picture_url": result.get("thumbSrc") or "",
            "not_a_friend": bool(result.get("chatWithUSerIsNonFriend")),
        }
        if info["name"]:
            self.store.names[info["id"]] = info["name"]
            self.store._maybe_save()
        return info

    def search_people(self, text: str) -> List[Dict[str, Any]]:
        from fbchat_v2._features._facebook import _search

        result = run_coro(_search.func(self.data_fb(), text))
        if not isinstance(result, dict) or result.get("error"):
            raise SessionProblem(
                f"Facebook search failed: {(result or {}).get('messages') or 'no answer'}"
            )
        return [
            {
                "id": str(r.get("id")),
                "name": r.get("name") or "",
                "url": r.get("url") or "",
            }
            for r in result.get("searchResultsDict") or []
            if r.get("id")
        ]

    def refresh_chats(self, force: bool = False) -> None:
        """Merge Facebook's chat list (regular chats) into the local one."""
        if not force and time.monotonic() - self.store.chats_fetched_at < CHAT_LIST_TTL:
            return
        from fbchat_v2._features._thread import _all_thread_data

        result = _all_thread_data.func_blocking(self.data_fb())
        payload = json.loads(result["dataGet"])
        nodes = payload["o0"]["data"]["viewer"]["message_threads"]["nodes"]
        for node in parse_thread_nodes(nodes, self.user_id):
            for person_id, name in node.pop("people", {}).items():
                if name:
                    self.store.names.setdefault(person_id, name)
            key = node.pop("key")
            known = self.store.chat(key) or {}
            if known.get("target") is not None:
                node.pop("target", None)  # keep sending where it already works
            self.store.note_chat(key, **node)
        self.store.chats_fetched_at = time.monotonic()

    def fetch_history(self, thread_id: str, limit: int) -> List[Dict[str, Any]]:
        """Recent messages of a regular chat, from Facebook."""
        from fbchat_v2._core._utils import formAll, mainRequests, send_request

        form = formAll(self.data_fb(), requireGraphql=False)
        form["queries"] = json.dumps(
            {
                "o0": {
                    "doc_id": "1860982147341344",
                    "query_params": {
                        "id": str(thread_id),
                        "message_limit": int(limit),
                        "load_messages": True,
                        "load_read_receipts": False,
                        "before": None,
                    },
                }
            },
            separators=(",", ":"),
        )
        args = mainRequests(
            "https://www.facebook.com/api/graphqlbatch/",
            form,
            self.data_fb()["cookieFacebook"],
        )
        args["timeout"] = 30
        response = send_request(args)
        response.raise_for_status()
        thread = _first_batch_object(response.text)["o0"]["data"]["message_thread"]
        if not isinstance(thread, dict):
            return []
        nodes = ((thread.get("messages") or {}).get("nodes")) or []
        return parse_history_nodes(nodes, str(thread_id), self.user_id)


def _first_batch_object(text: str) -> Dict[str, Any]:
    body = (text or "").strip()
    if body.startswith("for (;;);"):
        body = body[len("for (;;);") :].lstrip()
    decoder = json.JSONDecoder()
    index = 0
    while index < len(body):
        while index < len(body) and body[index].isspace():
            index += 1
        if index >= len(body):
            break
        item, index = decoder.raw_decode(body, index)
        if isinstance(item, dict) and "o0" in item:
            if item["o0"].get("errors") and not item["o0"].get("data"):
                raise SessionProblem(
                    "Facebook did not return this chat's history: "
                    + str(item["o0"]["errors"][0].get("message") or "unknown error")
                )
            return item
    raise SessionProblem("Facebook returned no chat history.")


def parse_thread_nodes(nodes: Any, user_id: str) -> List[Dict[str, Any]]:
    """Facebook's chat list nodes as local chat entries."""
    out = []
    for node in nodes if isinstance(nodes, list) else []:
        if not isinstance(node, dict):
            continue
        thread_key = node.get("thread_key") or {}
        group_id = thread_key.get("thread_fbid")
        other = thread_key.get("other_user_id")
        if not group_id and not other:
            continue
        people: Dict[str, str] = {}
        for edge in (node.get("all_participants") or {}).get("edges") or []:
            actor = ((edge or {}).get("node") or {}).get("messaging_actor") or {}
            if actor.get("id"):
                people[str(actor["id"])] = str(actor.get("name") or "")
        last = ((node.get("last_message") or {}).get("nodes") or [{}])[0] or {}
        when = last.get("timestamp_precise") or node.get("updated_time_precise")
        is_group = bool(group_id) and not other
        key = str(group_id if is_group else other)
        name = node.get("name") or ("" if is_group else people.get(key, ""))
        if not name and is_group:
            name = ", ".join(n for pid, n in people.items() if pid != user_id and n)
        entry: Dict[str, Any] = {
            "key": key,
            "is_group": is_group,
            "name": name,
            "unread": int(node.get("unread_count") or 0),
            "last_message_ms": int(when) if str(when or "").isdigit() else None,
            "snippet": str(last.get("snippet") or "")[:120] or None,
            "members": [pid for pid in people if pid != user_id] if is_group else None,
            "people": people,
        }
        # Group chats are regular unless one was seen encrypted; one-to-one
        # chats keep no target here, so sending goes encrypted first (the
        # Messenger default) unless a live message showed otherwise.
        if is_group and key.isdigit():
            entry["target"] = int(key)
        out.append(entry)
    return out


def parse_history_nodes(
    nodes: Any, thread_id: str, user_id: str
) -> List[Dict[str, Any]]:
    out = []
    for node in nodes if isinstance(nodes, list) else []:
        if not isinstance(node, dict) or not node.get("message_id"):
            continue
        sender = str(((node.get("message_sender") or {}).get("id")) or "")
        when = node.get("timestamp_precise")
        attachments = []
        for blob in node.get("blob_attachments") or []:
            if not isinstance(blob, dict):
                continue
            typename = str(blob.get("__typename") or "")
            kind = {
                "MessageImage": "image",
                "MessageAnimatedImage": "gif",
                "MessageVideo": "video",
                "MessageAudio": "audio",
                "MessageFile": "file",
            }.get(typename, "file")
            url = (
                ((blob.get("large_preview") or {}).get("uri"))
                or blob.get("playable_url")
                or blob.get("url")
                or ""
            )
            attachments.append(
                {
                    "type": kind,
                    "url": str(url),
                    "file_name": str(blob.get("filename") or ""),
                    "mime_type": "",
                    "file_size": 0,
                }
            )
        replied = (node.get("replied_to_message") or {}).get("message") or {}
        out.append(
            {
                "id": str(node["message_id"]),
                "chat": thread_id,
                "target": int(thread_id) if thread_id.isdigit() else thread_id,
                "e2ee": False,
                "sender_id": sender,
                "sender_jid": "",
                "own": sender == user_id,
                "text": str(((node.get("message") or {}).get("text")) or ""),
                "timestamp_ms": int(when) if str(when or "").isdigit() else 0,
                "reply_to_id": str(replied.get("message_id") or ""),
                "reply_to_text": str(
                    ((replied.get("message") or {}).get("text")) or ""
                ),
                "attachments": attachments,
            }
        )
    return out


# ════════════════════════════════════════════════════════════════════════
# Registry: one session per account, shared by the listener and actions
# ════════════════════════════════════════════════════════════════════════

_SESSIONS: Dict[str, MessengerSession] = {}
_REGISTRY_LOCK = threading.Lock()


def get_session(identity: str, cookies: str) -> MessengerSession:
    with _REGISTRY_LOCK:
        session = _SESSIONS.get(identity)
        if session is not None and session.cookies == cookies:
            return session
        old = session
        session = MessengerSession(identity, cookies)
        _SESSIONS[identity] = session
    if old is not None:
        threading.Thread(target=old.stop, daemon=True).start()
    return session


def forget(identity: str, *, delete_files: bool = True) -> None:
    """Stop the account's connection and delete its device keys and log."""
    with _REGISTRY_LOCK:
        session = _SESSIONS.pop(identity, None)
    if session is not None:
        session.stop()
    if delete_files and identity:
        shutil.rmtree(state_dir(identity), ignore_errors=True)


def all_sessions() -> Tuple[MessengerSession, ...]:
    with _REGISTRY_LOCK:
        return tuple(_SESSIONS.values())
