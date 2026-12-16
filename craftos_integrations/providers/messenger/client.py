"""Facebook Messenger client: a personal account, bound to one sign-in.

Every call goes through the account's live session (``_session.py``):
sending and reacting use the connected helper, reading uses the local log
(plus Facebook's history for regular chats), and lookups use Facebook's
web endpoints with the same signed-in session.

Who ``to``/``chat`` means (``resolve``):
- ``me`` (also ``self``, ``myself``, ``user``, ``owner``): your own chat
  with yourself, where you talk to the agent;
- a numeric id: a person's Facebook id, or a group chat id;
- a full chat JID (``...@msgr``): an encrypted chat, used as-is;
- a name: matched against your chats; never guessed from a Facebook-wide
  search (that returns candidates to choose from instead).

One-to-one chats are end-to-end encrypted by default on Messenger, so a
person without an earlier regular chat is messaged on the encrypted channel;
if Messenger refuses that channel, the regular one is used.
"""

from __future__ import annotations

import mimetypes
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...logger import get_logger
from . import _session
from ._session import SELF_WORDS, SessionProblem, chat_key, run_coro

logger = get_logger(__name__)

MAX_FILE_BYTES = 95 * 1024 * 1024
MAX_TEXT = 20000


@dataclass
class MessengerCredential:
    user_id: str = ""
    name: str = ""
    cookies: str = ""


@dataclass
class MessengerConfig:
    """Runtime settings persisted to ``messenger_config.json``."""

    # When True, only forward what you send to yourself (your own chat);
    # messages from other people never reach the agent.
    self_messages_only: bool = False


MESSENGER = IntegrationSpec(
    name="messenger",
    cred_class=MessengerCredential,
    cred_file="messenger.json",
)


def config_file() -> str:
    return MESSENGER.cred_file.replace(".json", "_config.json")


def iso(ms: Any) -> str:
    try:
        value = int(ms)
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat()


def _fail(message: str) -> Dict[str, Any]:
    return {"error": message}


def _fb_result(result: Any, done: str) -> Dict[str, Any]:
    """The web endpoints answer {status, message}; their text is not English."""
    if isinstance(result, dict) and result.get("status") == "success":
        return {"ok": True, "message": done}
    detail = ""
    if isinstance(result, dict):
        detail = str(result.get("message") or result.get("messages") or "")
    return _fail(f"Facebook refused the change. {detail}".strip())


@register_client
class MessengerClient(BasePlatformClient):
    """A personal Messenger account (see ``provider.py`` for the binding)."""

    spec = MESSENGER
    PLATFORM_ID = MESSENGER.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[MessengerCredential] = None

    # ── binding and session ──────────────────────────────────────────────

    def has_credentials(self) -> bool:
        return self._cred is not None

    def _load(self) -> MessengerCredential:
        if self._cred is None:
            raise RuntimeError("Messenger client used before bind_credential()")
        return self._cred

    @property
    def identity(self) -> str:
        return self._load().user_id

    @property
    def supports_listening(self) -> bool:
        return True

    def session(self) -> "_session.MessengerSession":
        cred = self._load()
        return _session.get_session(cred.user_id, cred.cookies)

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(
        self, recipient: str, text: str, **kwargs: Any
    ) -> Dict[str, Any]:
        import asyncio

        return await asyncio.to_thread(self.send_text, recipient, text)

    # ── who a "to" or "chat" means ───────────────────────────────────────

    def resolve(self, who: str) -> Tuple[str, Any, Dict[str, Any]]:
        """(chat key, send target, chat info). Raises ValueError when unclear."""
        session = self.session()
        text = str(who or "").strip()
        if not text:
            raise ValueError("Say who: a name, a Facebook id, or 'me'.")
        if text.lower() in SELF_WORDS:
            key = session.user_id
            chat = session.store.chat(key) or {}
            # Like any one-to-one chat: the channel seen last, else encrypted
            # first (with the regular fallback in _send_with_channel_choice).
            target = chat.get("target")
            return (
                key,
                target if target is not None else f"{key}@msgr",
                {"key": key, "name": "You", **chat},
            )
        if "@" in text:
            key = chat_key(text)
            return key, text, session.store.chat(key) or {"key": key}
        if text.isdigit():
            chat = session.store.chat(text)
            if chat is None:
                try:
                    session.refresh_chats()
                except Exception as e:  # noqa: BLE001 - the id still works
                    logger.info(f"[MESSENGER] chat list unavailable: {e}")
                chat = session.store.chat(text)
            if chat and chat.get("target") is not None:
                return text, chat["target"], chat
            return text, f"{text}@msgr", chat or {"key": text}
        return self._resolve_name(text)

    def _resolve_name(self, name: str) -> Tuple[str, Any, Dict[str, Any]]:
        session = self.session()
        try:
            session.refresh_chats()
        except Exception as e:  # noqa: BLE001 - fall back to chats seen live
            logger.info(f"[MESSENGER] chat list unavailable: {e}")
        wanted = name.casefold()
        chats = session.store.all_chats()
        for chat in chats:
            if not chat.get("name") and not chat.get("is_group"):
                chat["name"] = session.store.names.get(chat["key"], "")
        exact = [c for c in chats if str(c.get("name") or "").casefold() == wanted]
        partial = [c for c in chats if wanted in str(c.get("name") or "").casefold()]
        matches = exact or partial
        if len(matches) == 1:
            chat = matches[0]
            target = chat.get("target")
            if target is None:
                target = (
                    f"{chat['key']}@msgr"
                    if not chat.get("is_group")
                    else int(chat["key"])
                )
            return chat["key"], target, chat
        if len(matches) > 1:
            options = "; ".join(
                f"{c.get('name')} ({c['key']}{', group' if c.get('is_group') else ''})"
                for c in matches[:8]
            )
            raise ValueError(
                f"'{name}' matches several chats: {options}. Use the id of the right one."
            )
        raise ValueError(
            f"No chat named '{name}'. Use search_messenger_people to find their "
            "Facebook id, then message that id."
        )

    def _message(self, message_id: str) -> Dict[str, Any]:
        message = self.session().store.get(str(message_id or ""))
        if message is None:
            raise ValueError(
                "That message is not in the local log (it has messages from "
                "since Messenger was connected). Read the chat first, then use "
                "an id from it."
            )
        return message

    # ── messages ─────────────────────────────────────────────────────────

    def send_text(
        self, to: str = "", text: str = "", reply_to: str = ""
    ) -> Dict[str, Any]:
        text = str(text or "")
        if not text.strip():
            return _fail("The message is empty.")
        if len(text) > MAX_TEXT:
            return _fail(f"The message is longer than {MAX_TEXT} characters.")
        try:
            reply_jid = ""
            if reply_to:
                original = self._message(reply_to)
                reply_jid = original.get("sender_jid") or ""
                if not to:
                    to = original["chat"]
            key, target, chat = self.resolve(to)
            sent = self._send_with_channel_choice(
                key,
                target,
                chat,
                lambda t: self.session().send_text(
                    t,
                    text,
                    reply_to_id=reply_to or "",
                    reply_to_sender_jid=reply_jid if isinstance(t, str) else "",
                ),
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not send the message: {e}")
        return {"ok": True, "chat": key, "to": chat.get("name") or key, **sent}

    def _send_with_channel_choice(
        self, key: str, target: Any, chat: Dict[str, Any], send: Any
    ) -> Dict[str, Any]:
        """Send on the chat's channel; a new one-to-one chat tries the
        encrypted channel first and the regular one if Messenger refuses."""
        guessed = isinstance(target, str) and chat.get("target") is None
        try:
            return send(target)
        except Exception as e:  # noqa: BLE001
            if not guessed or not key.isdigit() or "timed out" in str(e).lower():
                raise
            logger.info(
                f"[MESSENGER] encrypted send refused ({e}); using the regular chat"
            )
            result = send(int(key))
            return result

    def send_file(
        self, to: str = "", file_path: str = "", caption: str = "", reply_to: str = ""
    ) -> Dict[str, Any]:
        path = Path(str(file_path or "")).expanduser()
        if not path.is_file():
            return _fail(f"No file at {file_path}.")
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            return _fail("The file is larger than 95 MB, which Messenger refuses.")
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        try:
            reply_jid = ""
            if reply_to:
                original = self._message(reply_to)
                reply_jid = original.get("sender_jid") or ""
                if not to:
                    to = original["chat"]
            key, target, chat = self.resolve(to)
            data = path.read_bytes()
            sent = self._send_with_channel_choice(
                key,
                target,
                chat,
                lambda t: self.session().send_file(
                    t,
                    data,
                    path.name,
                    mime,
                    caption=caption or "",
                    reply_to_id=reply_to or "",
                    reply_to_sender_jid=reply_jid if isinstance(t, str) else "",
                ),
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not send the file: {e}")
        return {
            "ok": True,
            "chat": key,
            "to": chat.get("name") or key,
            "file": path.name,
            **sent,
        }

    def forward_message(self, message_id: str = "", to: str = "") -> Dict[str, Any]:
        """Send a logged message's text and files to another chat."""
        import tempfile

        try:
            message = self._message(message_id)
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        if message.get("unsent"):
            return _fail("That message was unsent.")
        sent: List[str] = []
        text = str(message.get("text") or "")
        attachments = message.get("attachments") or []
        if text.strip():
            result = self.send_text(to, text)
            if "error" in result:
                return result
            sent.append(str(result.get("message_id") or ""))
        if attachments:
            with tempfile.TemporaryDirectory(prefix="craftbot-messenger-") as folder:
                for index in range(len(attachments)):
                    saved = self.download_attachment(message["id"], folder, index)
                    if "error" in saved:
                        return {**saved, "forwarded_so_far": sent}
                    result = self.send_file(to, saved["path"])
                    if "error" in result:
                        return {**result, "forwarded_so_far": sent}
                    sent.append(str(result.get("message_id") or ""))
        if not sent:
            return _fail("That message has nothing to forward.")
        return {"ok": True, "message_ids": sent}

    def react(self, message_id: str = "", reaction: str = "❤️") -> Dict[str, Any]:
        try:
            message = self._message(message_id)
            actions = self.session().actions()
            target = message["target"]
            if isinstance(target, str):
                actions.send_e2ee_reaction_blocking(
                    target,
                    message["id"],
                    message.get("sender_jid") or "",
                    reaction or "",
                )
            else:
                actions.send_reaction_blocking(
                    int(target), message["id"], reaction or ""
                )
            self.session().store.react(message["id"], self.identity, reaction or "")
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not take the reaction: {e}")
        if reaction:
            return {"ok": True, "message": f"Reacted {reaction}."}
        return {"ok": True, "message": "Reaction removed."}

    def unreact(self, message_id: str = "") -> Dict[str, Any]:
        return self.react(message_id, "")

    def _own(self, message_id: str) -> Dict[str, Any]:
        message = self._message(message_id)
        if not message.get("own"):
            raise ValueError("Only your own messages can be changed.")
        return message

    def edit_message(self, message_id: str = "", text: str = "") -> Dict[str, Any]:
        if not str(text or "").strip():
            return _fail("The new text is empty.")
        try:
            message = self._own(message_id)
            actions = self.session().actions()
            target = message["target"]
            if isinstance(target, str):
                actions.edit_e2ee_message_blocking(target, message["id"], text)
            else:
                actions.edit_message_blocking(message["id"], text)
            self.session().store.update(message["id"], text=text, edited=True)
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not edit the message: {e}")
        return {"ok": True, "message": "Message edited."}

    def unsend_message(self, message_id: str = "") -> Dict[str, Any]:
        try:
            message = self._own(message_id)
            actions = self.session().actions()
            target = message["target"]
            if isinstance(target, str):
                actions.unsend_e2ee_message_blocking(target, message["id"])
            else:
                actions.unsend_message_blocking(message["id"])
            self.session().store.update(message["id"], text="", unsent=True)
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not unsend the message: {e}")
        return {"ok": True, "message": "Message unsent for everyone."}

    def set_typing(self, to: str = "", typing: bool = True) -> Dict[str, Any]:
        try:
            key, target, chat = self.resolve(to)
            actions = self.session().actions()
            if isinstance(target, str):
                actions.send_e2ee_typing_blocking(target, bool(typing))
            else:
                group = bool(chat.get("is_group"))
                actions.send_typing_indicator_blocking(
                    int(target), bool(typing), group, 2 if group else 1
                )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not show typing: {e}")
        return {"ok": True, "message": "Typing shown." if typing else "Typing cleared."}

    def mark_read(self, chat: str = "") -> Dict[str, Any]:
        try:
            key, target, info = self.resolve(chat)
            if isinstance(target, str):
                return _fail(
                    "Encrypted chats are marked read when you open them on your "
                    "phone; Messenger offers no way to do it from here."
                )
            self.session().actions().mark_read_blocking(
                int(target), int(time.time() * 1000)
            )
            self.session().store.note_chat(key, unread=0)
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not mark the chat read: {e}")
        return {"ok": True, "message": f"Marked {info.get('name') or key} as read."}

    # ── reading ──────────────────────────────────────────────────────────

    def _chat_view(self, chat: Dict[str, Any]) -> Dict[str, Any]:
        session = self.session()
        key = chat["key"]
        name = chat.get("name") or (
            "You" if key == session.user_id else session.store.names.get(key, "")
        )
        return {
            "chat": key,
            "name": name,
            "is_group": bool(chat.get("is_group")),
            "encrypted": bool(chat.get("e2ee")),
            "unread": int(chat.get("unread") or 0),
            "last_message": chat.get("snippet") or "",
            "last_activity": iso(chat.get("last_message_ms")),
        }

    def list_chats(self, limit: int = 20, unread_only: bool = False) -> Dict[str, Any]:
        note = ""
        try:
            session = self.session()
            try:
                session.refresh_chats()
            except SessionProblem:
                raise
            except Exception as e:  # noqa: BLE001 - the live log still answers
                note = f"Facebook's chat list was unavailable ({e}); showing chats seen since connecting."
            chats = session.store.all_chats()
        except SessionProblem as e:
            return _fail(str(e))
        chats.sort(key=lambda c: c.get("last_message_ms") or 0, reverse=True)
        if unread_only:
            chats = [c for c in chats if int(c.get("unread") or 0) > 0]
        limit = max(1, min(int(limit or 20), 100))
        out = {"ok": True, "chats": [self._chat_view(c) for c in chats[:limit]]}
        if note:
            out["note"] = note
        return out

    def _message_view(self, message: Dict[str, Any]) -> Dict[str, Any]:
        session = self.session()
        sender = str(message.get("sender_id") or "")
        view = {
            "message_id": message["id"],
            "chat": message.get("chat"),
            "from": "You"
            if message.get("own")
            else (session.store.names.get(sender) or sender),
            "from_id": sender,
            "text": message.get("text") or "",
            "time": iso(message.get("timestamp_ms")),
        }
        if message.get("reply_to_id"):
            view["reply_to"] = {
                "message_id": message["reply_to_id"],
                "text": message.get("reply_to_text") or "",
            }
        attachments = message.get("attachments") or []
        if attachments:
            view["attachments"] = [
                {
                    "index": i,
                    "type": a.get("type"),
                    "name": a.get("file_name") or "",
                    "size": a.get("file_size") or 0,
                }
                for i, a in enumerate(attachments)
            ]
        if message.get("reactions"):
            view["reactions"] = message["reactions"]
        if message.get("edited"):
            view["edited"] = True
        if message.get("unsent"):
            view["unsent"] = True
        return view

    def read_chat(self, chat: str = "", limit: int = 20) -> Dict[str, Any]:
        limit = max(1, min(int(limit or 20), 100))
        note = ""
        try:
            key, target, info = self.resolve(chat)
            session = self.session()
            regular = not isinstance(target, str)
            # A one-to-one chat may hold older regular messages from before
            # it moved to encryption: read those too when Facebook has them.
            if regular or (key.isdigit() and info.get("target") is None):
                try:
                    for message in session.fetch_history(key, limit):
                        session.store.record(message)
                except SessionProblem as e:
                    note = str(e) if regular else ""
                except Exception as e:  # noqa: BLE001
                    if regular:
                        note = f"Facebook's history was unavailable ({e}); showing the local log."
            if not regular:
                note = (
                    "Encrypted chat: Facebook keeps no readable copy of encrypted "
                    "messages, so this shows the ones CraftBot has seen since it "
                    "connected, plus any older regular messages."
                )
            messages = session.store.recent(key, limit)
            for m in messages:
                sender = str(m.get("sender_id") or "")
                if sender and not m.get("own") and sender not in session.store.names:
                    try:
                        session.person_name(sender)
                    except Exception:  # noqa: BLE001 - names are a nicety
                        pass
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        out = {
            "ok": True,
            "chat": key,
            "name": info.get("name") or session.store.names.get(key, "") or key,
            "messages": [self._message_view(m) for m in messages],
        }
        if note:
            out["note"] = note
        return out

    def get_message(self, message_id: str = "") -> Dict[str, Any]:
        try:
            return {"ok": True, **self._message_view(self._message(message_id))}
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))

    def search_messages(
        self, text: str = "", chat: str = "", limit: int = 20
    ) -> Dict[str, Any]:
        if not str(text or "").strip():
            return _fail("Say what to look for.")
        try:
            key = self.resolve(chat)[0] if chat else None
            found = self.session().store.search(
                str(text), key, max(1, min(int(limit or 20), 100))
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        return {
            "ok": True,
            "messages": [self._message_view(m) for m in found],
            "note": "Searches the messages CraftBot has seen or read so far.",
        }

    def download_attachment(
        self, message_id: str = "", save_dir: str = "", index: int = 0
    ) -> Dict[str, Any]:
        if not str(save_dir or "").strip():
            return _fail("save_dir is required.")
        try:
            message = self._message(message_id)
            attachments = message.get("attachments") or []
            if not 0 <= int(index) < len(attachments):
                return _fail(f"That message has {len(attachments)} attachment(s).")
            att = attachments[int(index)]
            data = self._download(att)
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        except Exception as e:  # noqa: BLE001
            return _fail(f"Messenger did not hand over the file: {e}")
        folder = Path(save_dir).expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        name = Path(att.get("file_name") or "").name
        if not name:
            ext = mimetypes.guess_extension(att.get("mime_type") or "") or ""
            name = f"messenger_{message['id'][-12:]}_{index}{ext}".replace("$", "")
        path = folder / name
        path.write_bytes(data)
        return {"ok": True, "path": str(path), "size": len(data)}

    def _download(self, att: Dict[str, Any]) -> bytes:
        actions = self.session().actions()
        if att.get("direct_path") and att.get("media_key"):
            kind = att.get("type") or "file"
            media_type = {"file": "document", "voice": "audio", "gif": "video"}.get(
                kind, kind
            )
            result = actions.download_e2ee_media_blocking(
                att["direct_path"],
                att["media_key"],
                att.get("media_sha256") or "",
                att.get("media_enc_sha256") or "",
                media_type,
                att.get("mime_type") or "",
                int(att.get("file_size") or 0),
            )
            data = result.get("data") if isinstance(result, dict) else None
            if not isinstance(data, bytes):
                raise RuntimeError("the encrypted file could not be decrypted")
            return data
        url = att.get("url") or att.get("preview_url")
        if not url:
            raise ValueError(
                "This attachment has no file to download (a link or location)."
            )
        return actions.download_media_blocking(url)

    def message_requests(self) -> Dict[str, Any]:
        from fbchat_v2._messaging import _message_requests

        try:
            session = self.session()
            result = run_coro(_message_requests.func(session.data_fb()))
        except SessionProblem as e:
            return _fail(str(e))
        if not isinstance(result, dict) or not result.get("success"):
            return _fail("Facebook did not return your message requests.")
        data = result.get("data") or {}
        requests = []
        for k, v in data.items():
            if k == "total_count" or not isinstance(v, dict):
                continue
            sender = str(v.get("senderID") or "")
            requests.append(
                {
                    "from_id": sender,
                    "from": session.store.names.get(sender, ""),
                    "last_message": v.get("snippet") or "",
                    "time": iso(v.get("timestamp_precise")),
                }
            )
        return {"ok": True, "requests": requests}

    # ── people ───────────────────────────────────────────────────────────

    def search_people(self, name: str = "") -> Dict[str, Any]:
        wanted = str(name or "").strip()
        if not wanted:
            return _fail("Say who to look for.")
        try:
            session = self.session()
            try:
                session.refresh_chats()
            except SessionProblem:
                raise
            except Exception:  # noqa: BLE001 - Facebook search still runs
                pass
            folded = wanted.casefold()
            in_chats = [
                {
                    "id": c["key"],
                    "name": c.get("name") or session.store.names.get(c["key"], ""),
                    "in_your_chats": True,
                    "is_group": bool(c.get("is_group")),
                }
                for c in session.store.all_chats()
                if folded
                in str(
                    c.get("name") or session.store.names.get(c["key"], "")
                ).casefold()
            ]
            known = {p["id"] for p in in_chats}
            on_facebook = [
                {**p, "in_your_chats": False}
                for p in session.search_people(wanted)
                if p["id"] not in known
            ]
        except SessionProblem as e:
            return _fail(str(e))
        return {"ok": True, "people": in_chats + on_facebook}

    def get_person(self, person: str = "") -> Dict[str, Any]:
        try:
            key, _target, chat = self.resolve(person)
            if chat.get("is_group"):
                return _fail("That is a group chat; use get_messenger_group_members.")
            info = self.session().person_info(key)
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        if not info:
            return _fail("Facebook returned no profile for that id.")
        return {"ok": True, **info}

    def _person_id(self, person: str) -> str:
        key, _target, chat = self.resolve(person)
        if chat.get("is_group"):
            raise ValueError("That is a group chat, not a person.")
        return key

    def block(self, person: str = "", blocked: bool = True) -> Dict[str, Any]:
        from fbchat_v2._features._facebook import _blocking

        try:
            person_id = self._person_id(person)
            result = run_coro(
                _blocking.func(
                    self.session().data_fb(),
                    person_id,
                    "block" if blocked else "unblock",
                )
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        if isinstance(result, dict) and (
            result.get("success") or result.get("status") == "success"
        ):
            return {"ok": True, "message": "Blocked." if blocked else "Unblocked."}
        detail = str(
            (result or {}).get("messages") or (result or {}).get("message") or ""
        )
        return _fail(f"Facebook refused. {detail}".strip())

    def unblock(self, person: str = "") -> Dict[str, Any]:
        return self.block(person, False)

    # ── groups and chat settings ─────────────────────────────────────────

    def _group(self, chat: str) -> Tuple[str, Dict[str, Any]]:
        key, target, info = self.resolve(chat)
        if isinstance(target, str) or not key.isdigit():
            raise ValueError("This works on regular group chats only.")
        return key, info

    def group_members(self, chat: str = "") -> Dict[str, Any]:
        try:
            key, info = self._group(chat)
            session = self.session()
            session.refresh_chats(force=True)
            info = session.store.chat(key) or info
            if not info.get("is_group"):
                return _fail("That chat is not a group.")
            members = [
                {"id": m, "name": session.store.names.get(m, "")}
                for m in info.get("members") or []
            ]
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        return {
            "ok": True,
            "chat": key,
            "name": info.get("name") or "",
            "members": members,
        }

    def rename_group(self, chat: str = "", name: str = "") -> Dict[str, Any]:
        from fbchat_v2._features._thread import _changeNameThread

        if not str(name or "").strip():
            return _fail("The new name is empty.")
        try:
            key, _ = self._group(chat)
            result = run_coro(
                _changeNameThread.func(self.session().data_fb(), key, name)
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        if isinstance(result, dict) and result.get("status") == "success":
            self.session().store.note_chat(key, name=name)
        return _fb_result(result, f"Renamed the group to {name}.")

    def set_nickname(
        self, chat: str = "", person: str = "", nickname: str = ""
    ) -> Dict[str, Any]:
        from fbchat_v2._features._thread import _changeNickname

        try:
            key, target, _info = self.resolve(chat)
            if isinstance(target, str):
                return _fail("Nicknames can be set in regular chats only.")
            person_id = self._person_id(person) if person else key
            result = run_coro(
                _changeNickname.func(
                    self.session().data_fb(), key, person_id, nickname or ""
                )
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        return _fb_result(result, "Nickname set." if nickname else "Nickname cleared.")

    def set_chat_emoji(self, chat: str = "", emoji: str = "") -> Dict[str, Any]:
        from fbchat_v2._features._thread import _changeEmoji

        if not emoji:
            return _fail("Say which emoji.")
        try:
            key, target, _info = self.resolve(chat)
            if isinstance(target, str):
                return _fail("The chat emoji can be changed in regular chats only.")
            result = run_coro(_changeEmoji.func(self.session().data_fb(), key, emoji))
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        return _fb_result(result, f"Chat emoji set to {emoji}.")

    def set_group_admin(
        self, chat: str = "", person: str = "", admin: bool = True
    ) -> Dict[str, Any]:
        from fbchat_v2._features._thread import _addAdmin

        try:
            key, _ = self._group(chat)
            person_id = self._person_id(person)
            result = run_coro(
                _addAdmin.func(self.session().data_fb(), key, person_id, bool(admin))
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        return _fb_result(result, "Made an admin." if admin else "No longer an admin.")

    def set_chat_theme(self, chat: str = "", theme: str = "") -> Dict[str, Any]:
        from fbchat_v2._messaging import _changeTheme

        if not str(theme or "").strip():
            return _fail("Say which theme.")
        try:
            key, target, _info = self.resolve(chat)
            if isinstance(target, str):
                return _fail("Themes can be changed in regular chats only.")
            result = run_coro(
                _changeTheme.changeTheme(self.session().data_fb(), key, theme)
            )
        except (ValueError, SessionProblem) as e:
            return _fail(str(e))
        if isinstance(result, dict) and result.get("error"):
            return _fail(
                f"Facebook refused the theme. {result.get('messages') or ''}".strip()
            )
        return {"ok": True, "message": f"Theme set to {theme}."}

    def list_themes(self) -> Dict[str, Any]:
        from fbchat_v2._messaging import _changeTheme

        try:
            result = run_coro(_changeTheme.listThemes(self.session().data_fb()))
        except SessionProblem as e:
            return _fail(str(e))
        if not isinstance(result, dict) or result.get("error"):
            return _fail("Facebook did not return the chat themes.")
        themes = [
            {"id": str(t.get("id") or ""), "name": t.get("name") or ""}
            for t in result.get("data") or []
            if isinstance(t, dict)
        ]
        return {"ok": True, "themes": themes}

    # ── Notes and status ─────────────────────────────────────────────────

    def get_note(self) -> Dict[str, Any]:
        from fbchat_v2._messaging import _createNotes

        try:
            result = run_coro(_createNotes.checkNote(self.session().data_fb()))
        except SessionProblem as e:
            return _fail(str(e))
        if not isinstance(result, dict) or not result.get("success"):
            return _fail("Facebook did not say whether you have a note up.")
        has = bool((result.get("data") or {}).get("has_notes"))
        return {"ok": True, "has_note": has}

    def create_note(self, text: str = "", audience: str = "friends") -> Dict[str, Any]:
        from fbchat_v2._messaging import _createNotes

        if not str(text or "").strip():
            return _fail("The note is empty.")
        privacy = {
            "friends": "FRIENDS",
            "public": "PUBLIC",
            "contacts": "MUTUAL_FOLLOWERS",
        }.get(str(audience or "friends").lower(), "FRIENDS")
        try:
            result = run_coro(
                _createNotes.createNote(self.session().data_fb(), text, privacy)
            )
        except SessionProblem as e:
            return _fail(str(e))
        if not isinstance(result, dict) or not result.get("success"):
            detail = (result or {}).get("messages") if isinstance(result, dict) else ""
            return _fail(f"Facebook refused the note. {detail or ''}".strip())
        created = ((result.get("data") or {}).get("xfb_rich_status_create")) or {}
        status = created.get("status") if isinstance(created, dict) else None
        note_id = str(status.get("id") or "") if isinstance(status, dict) else ""
        return {"ok": True, "message": "Note posted for 24 hours.", "note_id": note_id}

    def delete_note(self, note_id: str = "") -> Dict[str, Any]:
        from fbchat_v2._messaging import _createNotes

        if not str(note_id or "").strip():
            return _fail("note_id is required.")
        try:
            result = run_coro(
                _createNotes.deleteNote(self.session().data_fb(), note_id)
            )
        except SessionProblem as e:
            return _fail(str(e))
        if not isinstance(result, dict) or not result.get("success"):
            detail = (result or {}).get("messages") if isinstance(result, dict) else ""
            return _fail(f"Facebook refused. {detail or ''}".strip())
        return {"ok": True, "message": "Note deleted."}

    def get_status(self) -> Dict[str, Any]:
        cred = self._load()
        session = self.session()
        state = (
            "signed_out"
            if session.signed_out
            else "connected"
            if session.ready
            else "connecting"
            if session.running
            else "idle"
        )
        return {
            "ok": True,
            "account": cred.name or cred.user_id,
            "facebook_id": cred.user_id,
            "state": state,
            "problem": session.problem,
            "connected_since": (
                datetime.fromtimestamp(
                    session.connected_at, tz=timezone.utc
                ).isoformat()
                if session.connected_at
                else ""
            ),
            "last_event": (
                datetime.fromtimestamp(
                    session.last_event_at, tz=timezone.utc
                ).isoformat()
                if session.last_event_at
                else ""
            ),
            "chats_in_log": len(session.store.chats),
        }
