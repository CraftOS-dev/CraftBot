"""Facebook Messenger connection, listener and client actions.

The Go helper and Facebook are replaced by a fake listener that speaks the
helper's event shapes and records every RPC. What is real: fbchat-v2's own
event parser, the session thread and its readiness and sign-out handling,
the local log, the listener's routing (self-chat instructions, notifications,
echo suppression, settings), name resolution, the encrypted-first channel
choice with its regular fallback, file routing by type, downloads, forwards
and teardown.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest

pytest.importorskip("fbchat_v2")

import craftos_integrations.providers.messenger._session as session_mod  # noqa: E402
import craftos_integrations.providers.messenger._signin as signin_mod  # noqa: E402
from craftos_integrations.config import ConfigStore  # noqa: E402
from craftos_integrations.credentials_store import save_config  # noqa: E402
from craftos_integrations.providers.messenger import MessengerProvider  # noqa: E402
from craftos_integrations.providers.messenger._session import (  # noqa: E402
    SessionProblem,
    run_coro,
)
from craftos_integrations.providers.messenger.client import (  # noqa: E402
    MessengerConfig,
    config_file,
)

ME = "100012345678"
ADA = "100098765432"
BO = "100055566677"
GROUP = "5544332211"
COOKIES = f"c_user={ME}; xs=X; datr=D; fr=F"
CRED = {"user_id": ME, "name": "Sam Lee", "cookies": COOKIES}
DATA_FB = {
    "FacebookID": ME,
    "cookieFacebook": COOKIES,
    "fb_dtsg": "dtsg",
    "jazoest": "1",
    "sessionID": "s",
    "clientRevision": "1",
}


class BridgeError(RuntimeError):
    pass


class FakeActions:
    def __init__(self, listener: "FakeListener") -> None:
        self._l = listener

    def __getattr__(self, name: str):
        def call(*args):
            self._l.calls.append((name, args))
            if name == "download_e2ee_media_blocking":
                return {"data": b"decrypted bytes"}
            if name == "download_media_blocking":
                return b"plain bytes"
            return self._l.sent_result()

        return call


class FakeListener:
    """Stands in for fbchat-v2's listeningE2EEEvent."""

    def __init__(self, data_fb: Dict[str, Any], session: Any) -> None:
        self.dataFB = data_fb
        self.session = session
        self.calls: List[Any] = []
        self.stopped = threading.Event()
        self.on = None
        self.state_cb = None
        self.refuse_e2ee: Exception | None = None
        self.counter = 0

    def on_message(self, fn):
        self.on = fn

    def set_connection_state_callback(self, cb):
        self.state_cb = cb

    def connect_mqtt_blocking(self):
        self.state_cb({"state": "connected"})
        self.stopped.wait(30)

    def stop(self):
        self.stopped.set()

    def sent_result(self):
        self.counter += 1
        return {
            "messageId": f"mid.sent{self.counter}",
            "timestampMs": 1765000000000 + self.counter,
        }

    def send_message_blocking(self, thread_id, text, reply_to_id=""):
        self.calls.append(("send_message", (thread_id, text, reply_to_id)))
        return self.sent_result()

    def send_e2ee_message_blocking(
        self, jid, text, reply_to_id="", reply_to_sender_jid=""
    ):
        if self.refuse_e2ee is not None:
            raise self.refuse_e2ee
        self.calls.append(("send_e2ee", (jid, text, reply_to_id, reply_to_sender_jid)))
        return self.sent_result()

    @property
    def actions(self):
        return FakeActions(self)

    def emit(self, event: Dict[str, Any]) -> None:
        self.on(event)


REAL_PERSON_NAME = session_mod.MessengerSession.person_name


@pytest.fixture
def fake(tmp_path, monkeypatch):
    import json

    from fbchat_v2._features._thread import _all_thread_data

    monkeypatch.setattr(ConfigStore, "project_root", tmp_path)
    holder: Dict[str, Any] = {"data": dict(DATA_FB)}
    # Nothing reaches facebook.com: an empty chat list and no history unless
    # a test says otherwise.
    empty = {"o0": {"data": {"viewer": {"message_threads": {"nodes": []}}}}}
    monkeypatch.setattr(
        _all_thread_data,
        "func_blocking",
        lambda data_fb, *, client=None: {"dataGet": json.dumps(empty)},
    )
    monkeypatch.setattr(
        session_mod.MessengerSession, "fetch_history", lambda self, key, limit: []
    )

    def make(self, data_fb):
        listener = FakeListener(data_fb, self)
        holder["listener"] = listener
        return listener

    monkeypatch.setattr(session_mod.MessengerSession, "_make_listener", make)
    monkeypatch.setattr(
        session_mod.MessengerSession, "_load_data_fb", lambda self: holder["data"]
    )
    monkeypatch.setattr(
        session_mod.MessengerSession,
        "person_name",
        lambda self, pid: {ADA: "Ada Lovelace", BO: "Bo Chen"}.get(pid, ""),
    )
    yield holder
    for session in session_mod.all_sessions():
        session_mod.forget(session.identity, delete_files=False)


def make_client():
    return MessengerProvider().build_client(dict(CRED), lambda _c: None)


def connected(holder) -> FakeListener:
    client = make_client()
    session = client.session()
    session.wait_ready(5)
    return holder["listener"]


def regular(mid, sender=ADA, thread=ADA, text="hi", ts=1765000000000, **data):
    return {
        "type": "message",
        "timestamp": ts,
        "data": {
            "id": mid,
            "threadId": int(thread),
            "senderId": int(sender),
            "text": text,
            "timestampMs": ts,
            **data,
        },
    }


def encrypted(mid, sender=ADA, chat=ADA, text="hi", ts=1765000000000, **data):
    return {
        "type": "e2eeMessage",
        "timestamp": ts,
        "data": {
            "id": mid,
            "chatJid": f"{chat}@msgr",
            "senderJid": f"{sender}:2@msgr",
            "senderId": int(sender),
            "text": text,
            "timestampMs": ts,
            **data,
        },
    }


def drain(session) -> List[Dict[str, Any]]:
    return session.next_events(0.2)


# ── connection ───────────────────────────────────────────────────────────


def test_events_reach_the_log_and_the_queue(fake):
    listener = connected(fake)
    session = listener.session
    listener.emit({"type": "ready", "data": {}})
    listener.emit(regular("mid.1", text="Dinner at 7?"))
    listener.emit(encrypted("3EB01", text="Encrypted hello", ts=1765000000500))
    listener.emit(regular("mid.1", text="Dinner at 7?"))  # duplicate
    items = drain(session)
    assert [i["message"]["id"] for i in items] == ["mid.1", "3EB01"]
    # Both channels of the chat with Ada share one key.
    assert [m["id"] for m in session.store.recent(ADA, 10)] == ["mid.1", "3EB01"]
    chat = session.store.chat(ADA)
    assert chat["target"] == f"{ADA}@msgr" and chat["e2ee"]
    listener.emit(
        {
            "type": "messageEdit",
            "data": {
                "messageId": "mid.1",
                "threadId": int(ADA),
                "newText": "Dinner at 7:30?",
                "editCount": 1,
            },
        }
    )
    listener.emit(
        {
            "type": "reaction",
            "data": {
                "messageId": "mid.1",
                "threadId": int(ADA),
                "actorId": int(ADA),
                "reaction": "❤",
            },
        }
    )
    listener.emit(
        {
            "type": "messageUnsend",
            "data": {"messageId": "3EB01", "threadId": f"{ADA}@msgr", "isE2EE": True},
        }
    )
    assert session.store.get("mid.1")["text"] == "Dinner at 7:30?"
    assert session.store.get("mid.1")["reactions"] == {ADA: "❤"}
    assert session.store.get("3EB01")["unsent"]
    assert drain(session) == []


def test_a_broken_event_never_kills_the_reader(fake):
    listener = connected(fake)
    listener.emit({"type": "message", "data": "not a dict"})
    listener.emit({"weird": True})
    listener.emit(regular("mid.ok"))
    assert [i["message"]["id"] for i in drain(listener.session)] == ["mid.ok"]


def test_signed_out_cookies_pause_the_account(fake):
    fake["data"] = None
    client = make_client()
    with pytest.raises(SessionProblem) as err:
        client.session().wait_ready(5)
    assert "Reconnect Facebook Messenger" in str(err.value)
    listener = MessengerProvider().make_listener(client, None, lambda e: None)
    with pytest.raises(RuntimeError, match="signed this Messenger session out"):
        asyncio.run(listener.start())
    assert "error" in client.send_text("me", "hello")


def test_cookies_of_another_account_are_refused(fake):
    fake["data"] = dict(DATA_FB, FacebookID=BO)
    with pytest.raises(SessionProblem, match="different Facebook account"):
        make_client().session().wait_ready(5)


def test_library_failure_is_reported_and_retried_later(fake, monkeypatch):
    def broken(self, data_fb):
        raise RuntimeError("bridge binary version does not match")

    monkeypatch.setattr(session_mod.MessengerSession, "_make_listener", broken)
    session = make_client().session()
    with pytest.raises(SessionProblem, match="Messenger disconnected"):
        session.wait_ready(5)
    assert not session.signed_out
    with pytest.raises(SessionProblem):
        session.ensure_started()  # within the restart delay: no tight loop


def test_new_cookies_replace_the_running_session(fake):
    first = make_client().session()
    first.wait_ready(5)
    second = session_mod.get_session(ME, COOKIES + "; wd=1")
    assert second is not first
    assert session_mod.get_session(ME, COOKIES + "; wd=1") is second


def test_teardown_stops_and_deletes_device_and_log(fake, tmp_path):
    listener = connected(fake)
    listener.emit(regular("mid.1"))
    listener.session.store.flush()
    folder = Path(tmp_path) / ".credentials" / "messenger" / ME
    (folder / "e2ee_device.json").write_text("{}")
    assert (folder / "messages.json").exists()
    asyncio.run(MessengerProvider().teardown_account(ME))
    assert listener.stopped.is_set()
    assert not folder.exists()


def test_real_listener_keeps_device_keys_on_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(ConfigStore, "project_root", tmp_path)
    session = session_mod.MessengerSession(ME, COOKIES)
    listener = session._make_listener(dict(DATA_FB))
    assert listener.e2ee_memory_only is False
    assert listener.enable_e2ee is True
    assert listener.device_path == str(
        tmp_path / ".credentials" / "messenger" / ME / "e2ee_device.json"
    )


def test_run_coro_works_from_a_worker_thread_under_nest_asyncio():
    import nest_asyncio

    loop = asyncio.new_event_loop()
    nest_asyncio.apply(loop)
    try:

        async def answer():
            await asyncio.sleep(0)
            return 42

        out: Dict[str, Any] = {}
        thread = threading.Thread(
            target=lambda: out.setdefault("v", run_coro(answer()))
        )
        thread.start()
        thread.join(5)
        assert out["v"] == 42
    finally:
        loop.close()


# ── listener routing ─────────────────────────────────────────────────────


def run_cycle(client, cursor=None, wait=0.3):
    emitted: List[Dict[str, Any]] = []

    async def emit(event):
        emitted.append(event)

    listener = MessengerProvider().make_listener(client, cursor, emit)

    async def cycle():
        import craftos_integrations.providers.messenger.listener as lmod

        old = lmod.WAIT_SECONDS
        lmod.WAIT_SECONDS = wait
        try:
            await listener.start()
        finally:
            lmod.WAIT_SECONDS = old

    asyncio.run(cycle())
    return emitted, listener


def test_listener_routes_instructions_notifications_and_echoes(fake):
    listener = connected(fake)
    client = make_client()
    session = listener.session
    # The agent's own reply in the self-chat must not come back as an order.
    sent = client.send_text("me", "Done: booked the table.")
    assert sent["ok"]
    listener.emit(
        regular(
            sent["message_id"], sender=ME, thread=ME, text="Done: booked the table."
        )
    )
    listener.emit(regular("mid.self", sender=ME, thread=ME, text="what is on today"))
    listener.emit(encrypted("3EB.mine", sender=ME, chat=ADA, text="sent from my phone"))
    listener.emit(
        encrypted(
            "3EB.ada",
            text="Photo",
            attachments=[
                {
                    "type": "image",
                    "mimeType": "image/jpeg",
                    "fileSize": 2048,
                    "directPath": "/v/t",
                    "mediaKey": "k",
                    "mediaSha256": "s",
                    "mediaEncSha256": "e",
                }
            ],
            replyTo={"messageId": "3EB.mine", "text": "sent from my phone"},
        )
    )
    listener.emit(
        regular(
            "mid.group",
            sender=BO,
            thread=GROUP,
            text="Who is in?",
            threadName="Friday dinner",
            threadType=2,
        )
    )
    emitted, _ = run_cycle(client)
    by_id = {e["messageId"]: e for e in emitted}
    assert set(by_id) == {"mid.self", "3EB.ada", "mid.group"}

    own = by_id["mid.self"]
    assert own["is_self_message"] is True and own["contactName"] == "You"
    assert own["integrationType"] == "messenger" and own["channelId"] == ME

    ada = by_id["3EB.ada"]
    assert ada["is_self_message"] is False
    assert ada["contactName"] == "Ada Lovelace" and ada["contactId"] == ADA
    assert ada["channelId"] == ADA
    assert ada["attachments"] == [
        {
            "kind": "photo",
            "id": "3EB.ada",
            "mime": "image/jpeg",
            "size": 2048,
            "extra": {"index": 0},
        }
    ]
    assert ada["replyTo"]["message_id"] == "3EB.mine"
    assert ada["replyTo"]["is_own"] is True and ada["replyTo"]["sender_name"] == "You"

    group = by_id["mid.group"]
    assert group["channelName"] == "Friday dinner" and group["contactName"] == "Bo Chen"
    assert session.store.chat(GROUP)["is_group"]


def test_listener_cursor_dedups_across_restarts(fake):
    listener = connected(fake)
    client = make_client()
    listener.emit(regular("mid.1"))
    emitted, first = run_cycle(client)
    assert len(emitted) == 1
    cursor = first.cursor()
    assert cursor == {"seen": ["mid.1"]}
    # The same message delivered again after a restart is not re-announced.
    listener.session.store.forget_messages()
    listener.emit(regular("mid.1"))
    emitted, _ = run_cycle(client, cursor)
    assert emitted == []


def test_self_messages_only_keeps_other_people_out(fake):
    save_config(config_file(), MessengerConfig(self_messages_only=True))
    listener = connected(fake)
    listener.emit(regular("mid.ada"))
    listener.emit(regular("mid.self", sender=ME, thread=ME, text="note to agent"))
    emitted, _ = run_cycle(make_client())
    assert [e["messageId"] for e in emitted] == ["mid.self"]


def test_untouched_listener_keeps_its_cursor():
    listener = MessengerProvider().make_listener(
        object(), {"seen": ["a"]}, lambda e: None
    )
    assert listener.cursor() == {"seen": ["a"]}


# ── who "to" means, and sending ──────────────────────────────────────────


def test_new_person_gets_the_encrypted_channel(fake):
    listener = connected(fake)
    result = make_client().send_text(ADA, "Hello Ada")
    assert result["ok"] and result["message_id"]
    assert listener.calls[-1] == ("send_e2ee", (f"{ADA}@msgr", "Hello Ada", "", ""))
    logged = listener.session.store.get(result["message_id"])
    assert logged["own"] and logged["sent_by_agent"] and logged["chat"] == ADA


def test_refused_encrypted_channel_falls_back_to_the_regular_chat(fake):
    listener = connected(fake)
    listener.refuse_e2ee = BridgeError("no E2EE devices for user")
    result = make_client().send_text(ADA, "Hello Ada")
    assert result["ok"]
    assert listener.calls[-1] == ("send_message", (int(ADA), "Hello Ada", ""))


def test_a_timeout_is_never_resent(fake):
    listener = connected(fake)
    listener.refuse_e2ee = BridgeError(
        "sendE2EEMessage timed out waiting for bridge availability"
    )
    result = make_client().send_text(ADA, "Hello Ada")
    assert "error" in result
    assert not [c for c in listener.calls if c[0] == "send_message"]


def test_known_chats_keep_their_channel_and_names_resolve(fake, monkeypatch):
    listener = connected(fake)
    session = listener.session
    listener.emit(
        regular(
            "mid.g", sender=BO, thread=GROUP, threadName="Friday dinner", threadType=2
        )
    )
    listener.emit(encrypted("3EB.a", text="hey"))
    session.store.names[ADA] = "Ada Lovelace"
    monkeypatch.setattr(
        session_mod.MessengerSession, "refresh_chats", lambda self, force=False: None
    )
    client = make_client()
    assert client.send_text("Friday dinner", "I'm in")["ok"]
    assert listener.calls[-1] == ("send_message", (int(GROUP), "I'm in", ""))
    assert client.send_text("ada lovelace", "See you")["ok"]
    assert listener.calls[-1][0] == "send_e2ee"
    assert client.send_text("me", "note")["ok"]
    assert listener.calls[-1] == ("send_e2ee", (f"{ME}@msgr", "note", "", ""))
    # Once you write to yourself, your own chat keeps the channel you used.
    listener.emit(regular("mid.self", sender=ME, thread=ME, text="hi agent"))
    assert client.send_text("me", "reply")["ok"]
    assert listener.calls[-1] == ("send_message", (int(ME), "reply", ""))
    session.store.note_chat("777", name="Ada Smith")
    ambiguous = client.send_text("Ada", "?")
    assert "several chats" in ambiguous["error"] and ADA in ambiguous["error"]
    assert "search_messenger_people" in client.send_text("Nobody Here", "?")["error"]


def test_reply_goes_to_the_quoted_chat(fake):
    listener = connected(fake)
    listener.emit(encrypted("3EB.q", text="Are you coming?"))
    result = make_client().send_text(text="Yes!", reply_to="3EB.q")
    assert result["ok"] and result["chat"] == ADA
    assert listener.calls[-1] == (
        "send_e2ee",
        (f"{ADA}@msgr", "Yes!", "3EB.q", f"{ADA}:2@msgr"),
    )
    assert "error" in make_client().send_text(text="Yes!", reply_to="mid.unknown")


def test_empty_and_huge_messages_are_refused(fake):
    connected(fake)
    client = make_client()
    assert "empty" in client.send_text(ADA, "  ")["error"]
    assert "longer" in client.send_text(ADA, "x" * 20001)["error"]


def test_files_go_out_by_type(fake, tmp_path):
    listener = connected(fake)
    client = make_client()
    photo = tmp_path / "menu.jpg"
    photo.write_bytes(b"\xff\xd8jpeg")
    doc = tmp_path / "plan.pdf"
    doc.write_bytes(b"%PDF")
    assert client.send_file(ADA, str(photo), caption="Menu")["ok"]
    assert listener.calls[-1][0] == "send_e2ee_image_blocking"
    assert listener.calls[-1][1][:4] == (
        f"{ADA}@msgr",
        b"\xff\xd8jpeg",
        "image/jpeg",
        "Menu",
    )
    assert client.send_file(ADA, str(doc))["ok"]
    assert listener.calls[-1][0] == "send_e2ee_document_blocking"
    listener.emit(regular("mid.g", sender=BO, thread=GROUP, threadType=2))
    assert client.send_file(GROUP, str(photo))["ok"]
    assert listener.calls[-1][0] == "send_image_blocking"
    assert client.send_file(GROUP, str(doc))["ok"]
    assert listener.calls[-1][0] == "send_file_blocking"
    assert "No file" in client.send_file(ADA, str(tmp_path / "missing.txt"))["error"]


def test_reactions_edits_and_unsend(fake):
    listener = connected(fake)
    client = make_client()
    listener.emit(encrypted("3EB.ada", text="hey"))
    listener.emit(regular("mid.g", sender=BO, thread=GROUP, threadType=2))
    assert client.react("3EB.ada", "\U0001f44d")["ok"]
    assert listener.calls[-1] == (
        "send_e2ee_reaction_blocking",
        (f"{ADA}@msgr", "3EB.ada", f"{ADA}:2@msgr", "\U0001f44d"),
    )
    assert client.unreact("mid.g")["ok"]
    assert listener.calls[-1] == ("send_reaction_blocking", (int(GROUP), "mid.g", ""))
    assert "own messages" in client.edit_message("3EB.ada", "changed")["error"]
    mine = client.send_text(ADA, "typo")["message_id"]
    assert client.edit_message(mine, "fixed")["ok"]
    assert listener.calls[-1] == (
        "edit_e2ee_message_blocking",
        (f"{ADA}@msgr", mine, "fixed"),
    )
    assert client.unsend_message(mine)["ok"]
    assert listener.calls[-1] == ("unsend_e2ee_message_blocking", (f"{ADA}@msgr", mine))
    assert listener.session.store.get(mine)["unsent"]


def test_typing_and_read_marks(fake):
    listener = connected(fake)
    client = make_client()
    listener.emit(regular("mid.g", sender=BO, thread=GROUP, threadType=2))
    assert client.set_typing(ADA)["ok"]
    assert listener.calls[-1] == ("send_e2ee_typing_blocking", (f"{ADA}@msgr", True))
    assert client.set_typing(GROUP, False)["ok"]
    assert listener.calls[-1] == (
        "send_typing_indicator_blocking",
        (int(GROUP), False, True, 2),
    )
    assert "Encrypted chats" in client.mark_read(ADA)["error"]
    assert client.mark_read(GROUP)["ok"]
    assert listener.calls[-1][0] == "mark_read_blocking"


# ── reading ──────────────────────────────────────────────────────────────


THREADS = {
    "o0": {
        "data": {
            "viewer": {
                "message_threads": {
                    "sync_sequence_id": "5",
                    "nodes": [
                        {
                            "thread_key": {"other_user_id": ADA},
                            "unread_count": 1,
                            "last_message": {
                                "nodes": [
                                    {
                                        "snippet": "See you",
                                        "timestamp_precise": "1765000009000",
                                    }
                                ]
                            },
                            "all_participants": {
                                "edges": [
                                    {
                                        "node": {
                                            "messaging_actor": {
                                                "id": ADA,
                                                "name": "Ada Lovelace",
                                            }
                                        }
                                    }
                                ]
                            },
                        },
                        {
                            "thread_key": {"thread_fbid": GROUP},
                            "name": "Friday dinner",
                            "unread_count": 0,
                            "last_message": {
                                "nodes": [
                                    {
                                        "snippet": "Who is in?",
                                        "timestamp_precise": "1765000001000",
                                    }
                                ]
                            },
                            "all_participants": {"edges": []},
                        },
                    ],
                }
            }
        }
    }
}


@pytest.fixture
def thread_list(monkeypatch):
    import json

    from fbchat_v2._features._thread import _all_thread_data

    calls = []

    def fake(data_fb, *, client=None):
        calls.append(data_fb["FacebookID"])
        return {"dataGet": json.dumps(THREADS), "last_seq_id": 5}

    monkeypatch.setattr(_all_thread_data, "func_blocking", fake)
    return calls


def test_list_chats_merges_facebook_and_live_chats(fake, thread_list):
    listener = connected(fake)
    listener.emit(
        encrypted("3EB.x", sender=BO, chat=BO, text="new chat", ts=1765000020000)
    )
    result = make_client().list_chats()
    chats = result["chats"]
    assert [c["chat"] for c in chats] == [BO, ADA, GROUP]
    ada = chats[1]
    assert (
        ada["name"] == "Ada Lovelace"
        and ada["unread"] == 1
        and ada["last_message"] == "See you"
    )
    assert [c["chat"] for c in make_client().list_chats(unread_only=True)["chats"]] == [
        ADA
    ]
    assert len(thread_list) == 1  # cached for a minute


def test_read_chat_merges_history_and_says_when_encrypted(
    fake, thread_list, monkeypatch
):
    listener = connected(fake)
    history = [
        {
            "id": "mid.h1",
            "chat": GROUP,
            "target": int(GROUP),
            "e2ee": False,
            "sender_id": BO,
            "own": False,
            "text": "Who is in?",
            "timestamp_ms": 1,
            "attachments": [],
        },
    ]
    monkeypatch.setattr(
        session_mod.MessengerSession,
        "fetch_history",
        lambda self, key, limit: list(history) if key == GROUP else [],
    )
    group = make_client().read_chat("Friday dinner")
    assert group["ok"] and group["name"] == "Friday dinner"
    assert [m["message_id"] for m in group["messages"]] == ["mid.h1"]
    assert (
        group["messages"][0]["from"] == "Bo Chen"
        or group["messages"][0]["from_id"] == BO
    )
    listener.emit(encrypted("3EB.a", text="encrypted words"))
    ada = make_client().read_chat(ADA)
    assert [m["text"] for m in ada["messages"]] == ["encrypted words"]
    assert "Encrypted chat" in ada["note"]


def test_search_and_get_message(fake):
    listener = connected(fake)
    listener.emit(encrypted("3EB.a", text="Dinner at 7?"))
    listener.emit(
        regular("mid.g", sender=BO, thread=GROUP, text="dinner moved", threadType=2)
    )
    client = make_client()
    found = client.search_messages("dinner")
    assert {m["message_id"] for m in found["messages"]} == {"3EB.a", "mid.g"}
    assert client.get_message("3EB.a")["text"] == "Dinner at 7?"
    assert "not in the local log" in client.get_message("nope")["error"]


def test_downloads_decrypt_or_fetch(fake, tmp_path):
    listener = connected(fake)
    listener.emit(
        encrypted(
            "3EB.f",
            attachments=[
                {
                    "type": "file",
                    "fileName": "plan.pdf",
                    "mimeType": "application/pdf",
                    "fileSize": 9,
                    "directPath": "/v/t",
                    "mediaKey": "k",
                    "mediaSha256": "s",
                    "mediaEncSha256": "e",
                },
                {
                    "type": "image",
                    "url": "https://scontent.example/p.jpg",
                    "mimeType": "image/jpeg",
                },
                {
                    "type": "link",
                    "url": "https://example.com",
                    "description": "Example",
                },
            ],
        )
    )
    client = make_client()
    first = client.download_attachment("3EB.f", str(tmp_path / "out"))
    assert Path(first["path"]).read_bytes() == b"decrypted bytes"
    assert Path(first["path"]).name == "plan.pdf"
    assert listener.calls[-1][0] == "download_e2ee_media_blocking"
    assert listener.calls[-1][1][4] == "document"
    second = client.download_attachment("3EB.f", str(tmp_path / "out"), 1)
    assert Path(second["path"]).read_bytes() == b"plain bytes"
    assert (
        "attachment(s)"
        in client.download_attachment("3EB.f", str(tmp_path), 9)["error"]
    )
    assert "save_dir" in client.download_attachment("3EB.f", "")["error"]


def test_forward_sends_text_and_files(fake, tmp_path):
    listener = connected(fake)
    listener.emit(
        encrypted(
            "3EB.f",
            text="Here is the plan",
            attachments=[
                {
                    "type": "file",
                    "fileName": "plan.pdf",
                    "mimeType": "application/pdf",
                    "directPath": "/v/t",
                    "mediaKey": "k",
                    "mediaSha256": "s",
                    "mediaEncSha256": "e",
                }
            ],
        )
    )
    listener.emit(regular("mid.g", sender=BO, thread=GROUP, threadType=2))
    result = make_client().forward_message("3EB.f", GROUP)
    assert result["ok"] and len(result["message_ids"]) == 2
    sent = [
        c[0] for c in listener.calls if c[0] in ("send_message", "send_file_blocking")
    ]
    assert sent == ["send_message", "send_file_blocking"]


def test_status_reports_the_connection(fake):
    connected(fake)
    status = make_client().get_status()
    assert status["state"] == "connected" and status["facebook_id"] == ME
    assert status["account"] == "Sam Lee"


# ── people and Facebook's web endpoints ──────────────────────────────────


def test_search_people_lists_chats_first_then_facebook(fake, thread_list, monkeypatch):
    from fbchat_v2._features._facebook import _search

    async def fake_search(data_fb, keyword, *, client=None):
        return {
            "success": 1,
            "searchResultsDict": [
                {"id": ADA, "name": "Ada Lovelace", "url": "https://facebook.com/ada"},
                {"id": "999", "name": "Ada Byron", "url": "https://facebook.com/ab"},
            ],
        }

    monkeypatch.setattr(_search, "func", fake_search)
    connected(fake)
    people = make_client().search_people("ada")["people"]
    assert people[0] == {
        "id": ADA,
        "name": "Ada Lovelace",
        "in_your_chats": True,
        "is_group": False,
    }
    assert people[1]["id"] == "999" and people[1]["in_your_chats"] is False
    assert len(people) == 2


def test_person_info_is_read_and_cached(fake, monkeypatch):
    from fbchat_v2._features._facebook import _get_user_info

    monkeypatch.setattr(session_mod.MessengerSession, "person_name", REAL_PERSON_NAME)
    calls = []

    async def fake_info(data_fb, user_id, *, client=None):
        calls.append(user_id)
        return {
            "idUser": user_id,
            "nameUser": "Ada Lovelace",
            "Username": "ada",
            "urlProfile": "https://facebook.com/ada",
        }

    monkeypatch.setattr(_get_user_info, "func", fake_info)
    listener = connected(fake)
    session = listener.session
    assert session.person_name(ADA) == "Ada Lovelace"
    assert session.person_name(ADA) == "Ada Lovelace"
    assert calls == [ADA]
    person = make_client().get_person(ADA)
    assert person["username"] == "ada"


def test_group_settings_translate_facebook_answers(fake, monkeypatch):
    from fbchat_v2._features._thread import _changeNameThread

    async def renamed(data_fb, thread_id, name, *, client=None):
        return {"status": "success", "message": "(vi) ok"}

    monkeypatch.setattr(_changeNameThread, "func", renamed)
    listener = connected(fake)
    listener.emit(regular("mid.g", sender=BO, thread=GROUP, threadType=2))
    client = make_client()
    assert client.rename_group(GROUP, "Saturday dinner") == {
        "ok": True,
        "message": "Renamed the group to Saturday dinner.",
    }
    assert listener.session.store.chat(GROUP)["name"] == "Saturday dinner"
    assert "regular group chats only" in client.rename_group(ADA, "x")["error"]


def test_verify_cookies_reads_the_account(monkeypatch):
    from fbchat_v2._core import _session as fb_session
    from fbchat_v2._features._facebook import _get_user_info

    async def home(cookies, storage=None):
        return dict(DATA_FB) if "xs=" in cookies else None

    async def info(data_fb, user_id, *, client=None):
        return {"idUser": user_id, "nameUser": "Sam Lee"}

    monkeypatch.setattr(fb_session, "dataGetHome", home)
    monkeypatch.setattr(_get_user_info, "func", info)
    assert signin_mod.verify_cookies(COOKIES) == {
        "user_id": ME,
        "name": "Sam Lee",
        "cookies": COOKIES,
    }
    with pytest.raises(RuntimeError, match="did not accept"):
        signin_mod.verify_cookies("c_user=1")


def test_wait_ready_times_out_with_a_clear_message(fake, monkeypatch):
    class Silent(FakeListener):
        def connect_mqtt_blocking(self):
            self.stopped.wait(30)

    monkeypatch.setattr(
        session_mod.MessengerSession, "_make_listener", lambda self, d: Silent(d, self)
    )
    session = make_client().session()
    with pytest.raises(SessionProblem, match="still connecting"):
        session.wait_ready(0.5)
