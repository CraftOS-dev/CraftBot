"""Facebook Messenger (personal account) conformance, sign-in and log tests.

No network, no browser: the sign-in window is replaced by a launcher that
returns cookies, and the cookie check is replaced where it would call
Facebook. What is real: the provider contract, the operation surface and
its client signatures, the sign-in state machine the host polls, the cookie
header, the local message log (dedup, caps, edits, reactions, search,
persistence), Facebook's chat-list and history parsers, and the host's
attachment hint.

The connection, listener and client actions (which need fbchat-v2) are in
test_messenger_session.py.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import sys
import threading
import time
import types
from typing import Any, Dict

import pytest

import craftos_integrations.providers.messenger._signin as signin_mod
from craftos_integrations.config import ConfigStore
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.messenger import MessengerProvider
from craftos_integrations.providers.messenger._session import (
    MAX_MESSAGES_PER_CHAT,
    Store,
    chat_key,
    parse_history_nodes,
    parse_thread_nodes,
)

from .conformance import ProviderConformance

ME = "100012345678"
ADA = "100098765432"
GROUP = "5544332211"
CRED = {"user_id": ME, "name": "Sam Lee", "cookies": "c_user=100012345678; xs=abc"}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(ConfigStore, "project_root", tmp_path)
    signin_mod._SIGNINS.clear()
    yield
    signin_mod._SIGNINS.clear()


class TestMessengerConformance(ProviderConformance):
    provider = MessengerProvider()
    credential_fixtures = [CRED, {"user_id": " 42 "}, {}]


# ── identity + metadata ─────────────────────────────────────────────────


def test_identity_is_the_facebook_id():
    provider = MessengerProvider()
    assert provider.identity_of(CRED) == ME
    assert provider.identity_of({"user_id": "abc"}) is None
    assert provider.identity_of({}) is None
    assert provider.identity_of(None) is None  # junk shape, never raises
    assert provider.default_alias(CRED) == "Sam Lee"
    assert provider.default_alias({"name": ""}) is None


def test_metadata_is_an_interactive_sign_in_without_fields():
    meta = provider_metadata(MessengerProvider())
    assert meta["auth_type"] == "interactive"
    assert meta["qr_login"] is True
    assert meta["qr_login_code"] is False
    assert meta["supports_listening"] is True
    assert meta["fields"] == []
    assert MessengerProvider().settings_connect_hint


def test_refresh_is_a_noop():
    assert run(MessengerProvider().refresh(dict(CRED))) is None


# ── operations ───────────────────────────────────────────────────────────

METHODS = {
    "send_messenger_message": "send_text",
    "send_messenger_file": "send_file",
    "forward_messenger_message": "forward_message",
    "react_to_messenger_message": "react",
    "unreact_messenger_message": "unreact",
    "edit_messenger_message": "edit_message",
    "unsend_messenger_message": "unsend_message",
    "set_messenger_typing": "set_typing",
    "mark_messenger_chat_read": "mark_read",
    "list_messenger_chats": "list_chats",
    "read_messenger_chat": "read_chat",
    "get_messenger_message": "get_message",
    "search_messenger_messages": "search_messages",
    "download_messenger_attachment": "download_attachment",
    "list_messenger_message_requests": "message_requests",
    "search_messenger_people": "search_people",
    "get_messenger_person": "get_person",
    "block_messenger_person": "block",
    "unblock_messenger_person": "unblock",
    "get_messenger_group_members": "group_members",
    "rename_messenger_group": "rename_group",
    "set_messenger_nickname": "set_nickname",
    "set_messenger_chat_emoji": "set_chat_emoji",
    "list_messenger_themes": "list_themes",
    "set_messenger_chat_theme": "set_chat_theme",
    "set_messenger_group_admin": "set_group_admin",
    "get_messenger_status": "get_status",
    "get_messenger_note": "get_note",
    "create_messenger_note": "create_note",
    "delete_messenger_note": "delete_note",
}


def make_client():
    return MessengerProvider().build_client(dict(CRED), lambda _c: None)


def test_operation_inputs_match_client_signatures():
    client = make_client()
    ops = {op.name: op for op in MessengerProvider().operations()}
    assert set(ops) == set(METHODS)
    for op_name, method in METHODS.items():
        params = set(inspect.signature(getattr(client, method)).parameters)
        assert set(ops[op_name].input_schema) <= params, op_name


def test_operation_sets_and_umbrella_size():
    ops = MessengerProvider().operations()
    assert 30 <= len(ops) <= 75
    everyday = [op for op in ops if "messenger" in op.tags]
    assert 15 <= len(everyday) <= 25
    sets: Dict[str, int] = {}
    for op in ops:
        for tag in op.tags:
            assert tag.startswith("messenger")
            sets[tag] = sets.get(tag, 0) + 1
    assert all(count >= 3 for count in sets.values()), sets


def test_sends_and_irreversible_changes_are_serial_and_flagged():
    ops = {op.name: op for op in MessengerProvider().operations()}
    for name in (
        "send_messenger_message",
        "send_messenger_file",
        "forward_messenger_message",
        "unsend_messenger_message",
        "block_messenger_person",
        "delete_messenger_note",
    ):
        assert ops[name].destructive and not ops[name].parallelizable, name
    for op in ops.values():
        if op.name.split("_")[0] in (
            "send",
            "set",
            "create",
            "delete",
            "edit",
            "rename",
        ):
            assert not op.parallelizable, op.name


def test_every_operation_names_its_display_param():
    for op in MessengerProvider().operations():
        if op.display_param is not None:
            assert op.display_param in op.input_schema, op.name


# ── sign-in window ───────────────────────────────────────────────────────


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_cookie_header_keeps_only_session_cookies_in_order():
    header = signin_mod._cookie_header(
        {"fr": "F", "xs": "X", "c_user": ME, "locale": "en_US", "datr": "D", "sb": ""}
    )
    assert header == f"c_user={ME}; xs=X; datr=D; fr=F"


def test_sign_in_reports_signing_in_then_connected(monkeypatch):
    release = threading.Event()

    def launcher(signin, profile):
        signin.status = "signing_in"
        signin.message = signin_mod.SIGNING_IN_MESSAGE
        signin.launched.set()
        release.wait(5)
        return {"c_user": ME, "xs": "X", "datr": "D", "fr": "F"}

    seen = {}
    monkeypatch.setattr(
        signin_mod,
        "verify_cookies",
        lambda header: seen.setdefault("header", header) and dict(CRED, cookies=header),
    )
    started = signin_mod.start(launcher)
    assert started["success"] and started["status"] == "signing_in"
    assert "window" in started["message"]
    assert "qr_code" not in started
    assert signin_mod.status(started["session_id"])["status"] == "signing_in"
    release.set()
    assert wait_for(
        lambda: signin_mod.status(started["session_id"])["status"] == "connected"
    )
    done = signin_mod.status(started["session_id"])
    assert done["connected"] is True
    assert done["identity"] == ME
    assert done["credential"]["cookies"] == f"c_user={ME}; xs=X; datr=D; fr=F"
    # A late second poller still gets the final answer.
    assert signin_mod.status(started["session_id"])["connected"] is True


def test_closed_window_is_a_cancel_and_failures_are_explained(monkeypatch):
    def closed(signin, profile):
        signin.finish("cancelled", "The sign-in window was closed.")
        return None

    result = signin_mod.start(closed)
    assert wait_for(
        lambda: signin_mod.status(result["session_id"])["status"] == "cancelled"
    )

    def no_window(signin, profile):
        signin.finish("error", signin_mod.NO_WINDOW_MESSAGE)
        return None

    failed = signin_mod.start(no_window)
    assert failed["success"] is False and failed["status"] == "error"
    assert "desktop session" in failed["message"]

    def accepted(signin, profile):
        signin.launched.set()
        return {"c_user": ME, "xs": "X"}

    def rejected(header):
        raise RuntimeError(
            "Facebook did not accept this sign-in. Try connecting again."
        )

    monkeypatch.setattr(signin_mod, "verify_cookies", rejected)
    bad = signin_mod.start(accepted)
    assert wait_for(lambda: signin_mod.status(bad["session_id"])["status"] == "error")
    assert "did not accept" in signin_mod.status(bad["session_id"])["message"]


def test_missing_library_says_restart(monkeypatch):
    def launcher(signin, profile):
        signin.launched.set()
        return {"c_user": ME, "xs": "X"}

    def missing(header):
        raise ImportError("No module named 'fbchat_v2'")

    monkeypatch.setattr(signin_mod, "verify_cookies", missing)
    result = signin_mod.start(launcher)
    assert wait_for(
        lambda: signin_mod.status(result["session_id"])["status"] == "error"
    )
    assert "Restart CraftBot" in signin_mod.status(result["session_id"])["message"]


def test_missing_library_is_reported_before_any_window_opens(monkeypatch):
    opened = []
    fake_playwright = types.ModuleType("playwright.sync_api")
    fake_playwright.sync_playwright = lambda: opened.append(True)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_playwright)
    monkeypatch.setitem(sys.modules, "fbchat_v2", None)  # import raises
    result = signin_mod.start()
    assert result["status"] == "error"
    assert "Restart CraftBot" in result["message"]
    assert not opened


def test_a_new_sign_in_cancels_the_open_one_and_cancel_works():
    def waiting(signin, profile):
        signin.status = "signing_in"
        signin.launched.set()
        signin.cancelled.wait(5)
        signin.finish("cancelled", "Sign-in cancelled.")
        return None

    first = signin_mod.start(waiting)
    second = signin_mod.start(waiting)
    assert wait_for(
        lambda: signin_mod.status(first["session_id"])["status"] == "cancelled"
    )
    assert signin_mod.cancel(second["session_id"])["success"]
    assert wait_for(
        lambda: signin_mod.status(second["session_id"])["status"] == "cancelled"
    )
    assert signin_mod.status("nope")["status"] == "error"


def test_provider_drives_the_sign_in_through_the_qr_contract(monkeypatch):
    def fake_browser(signin, profile):
        signin.status = "signing_in"
        signin.launched.set()
        signin.cancelled.wait(5)
        return None

    monkeypatch.setattr(signin_mod, "_run_browser", fake_browser)
    provider = MessengerProvider()
    started = run(provider.start_qr_login(force=True))
    assert started["status"] == "signing_in"
    assert (
        run(provider.qr_login_status(started["session_id"]))["status"] == "signing_in"
    )
    run(provider.cancel_qr_login(started["session_id"]))
    assert wait_for(
        lambda: (
            run(provider.qr_login_status(started["session_id"]))["status"]
            == "cancelled"
        )
    )


def test_wait_for_sign_in_reads_cookies_and_spots_a_closed_window():
    class Page:
        def wait_for_timeout(self, ms):
            pass

    class Context:
        def __init__(self, jars):
            self.jars = list(jars)
            self.pages = [Page()]

        def cookies(self, url):
            jar = self.jars.pop(0) if len(self.jars) > 1 else self.jars[0]
            if jar is None:
                self.pages = []
                return []
            return [
                {"name": k, "value": v, "domain": ".facebook.com"}
                for k, v in jar.items()
            ]

    signin = signin_mod._SignIn()
    context = Context(
        [{"datr": "D"}, {"datr": "D", "c_user": ME, "xs": "X", "fr": "F"}]
    )
    assert signin_mod._wait_for_sign_in(signin, context) == {
        "datr": "D",
        "c_user": ME,
        "xs": "X",
        "fr": "F",
    }
    closed = signin_mod._SignIn()
    assert signin_mod._wait_for_sign_in(closed, Context([{}, None])) is None
    assert closed.status == "cancelled"


# ── local message log ────────────────────────────────────────────────────


def message(mid: str, chat: str = ADA, ts: int = 1, **extra: Any) -> Dict[str, Any]:
    return {"id": mid, "chat": chat, "timestamp_ms": ts, "text": f"text {mid}", **extra}


def test_store_dedups_orders_caps_and_persists(tmp_path):
    path = tmp_path / "messages.json"
    store = Store(path)
    assert store.record(message("m2", ts=2))
    assert store.record(message("m1", ts=1))
    assert not store.record(message("m1", ts=1))
    assert [m["id"] for m in store.recent(ADA, 10)] == ["m1", "m2"]
    for i in range(MAX_MESSAGES_PER_CHAT + 5):
        store.record(message(f"x{i}", ts=10 + i))
    assert len(store.recent(ADA, 1000)) == MAX_MESSAGES_PER_CHAT
    assert store.get("m1") is None  # the oldest fell off
    store.note_chat(ADA, name="Ada", target=f"{ADA}@msgr")
    store.names[ADA] = "Ada"
    store.flush()
    again = Store(path)
    assert again.chat(ADA)["name"] == "Ada"
    assert again.get(f"x{MAX_MESSAGES_PER_CHAT + 4}") is not None
    assert again.names[ADA] == "Ada"


def test_store_edits_unsends_reacts_and_searches(tmp_path):
    store = Store(tmp_path / "m.json")
    store.record(message("a", text="Dinner at 7?"))
    store.record(message("b", chat=GROUP, text="dinner moved to 8"))
    store.update("a", text="Dinner at 7:30?", edited=True)
    store.react("a", ADA, "❤")
    store.react("a", ME, "\U0001f44d")
    store.react("a", ADA, "")
    got = store.get("a")
    assert got["text"] == "Dinner at 7:30?" and got["edited"]
    assert got["reactions"] == {ME: "\U0001f44d"}
    assert {m["id"] for m in store.search("DINNER", None, 10)} == {"a", "b"}
    assert [m["id"] for m in store.search("dinner", GROUP, 10)] == ["b"]
    store.update("b", text="", unsent=True)
    assert store.get("b")["unsent"]


def test_note_chat_keeps_known_fields_and_caps_chats(tmp_path, monkeypatch):
    import craftos_integrations.providers.messenger._session as session_mod

    monkeypatch.setattr(session_mod, "MAX_CHATS", 3)
    store = Store(None)
    store.note_chat("a", name="Ada", snippet="hi")
    store.note_chat("a", name=None, snippet="")
    assert store.chat("a")["name"] == "Ada" and store.chat("a")["snippet"] == "hi"
    store.record(message("m", chat="a"))
    for key in ("b", "c", "d"):
        store.note_chat(key)
    assert store.chat("a") is None and store.get("m") is None


def test_chat_key_unifies_both_channels_of_a_one_to_one_chat():
    assert chat_key(f"{ADA}@msgr") == ADA
    assert chat_key(f"{ADA}:3@msgr") == ADA
    assert chat_key(int(ADA)) == ADA
    assert chat_key("123@g.us") == "123@g.us"


# ── Facebook's chat list and history ─────────────────────────────────────


THREADS = [
    {
        "thread_key": {"thread_fbid": None, "other_user_id": ADA},
        "name": None,
        "unread_count": 2,
        "last_message": {
            "nodes": [{"snippet": "See you", "timestamp_precise": "1765000000000"}]
        },
        "all_participants": {
            "edges": [
                {"node": {"messaging_actor": {"id": ADA, "name": "Ada Lovelace"}}},
                {"node": {"messaging_actor": {"id": ME, "name": "Sam Lee"}}},
            ]
        },
    },
    {
        "thread_key": {"thread_fbid": GROUP, "other_user_id": None},
        "name": "",
        "unread_count": 0,
        "updated_time_precise": "1764000000000",
        "last_message": {"nodes": []},
        "all_participants": {
            "edges": [
                {"node": {"messaging_actor": {"id": ADA, "name": "Ada Lovelace"}}},
                {"node": {"messaging_actor": {"id": "300", "name": "Bo Chen"}}},
                {"node": {"messaging_actor": {"id": ME, "name": "Sam Lee"}}},
            ]
        },
    },
    {"thread_key": {}},
    "junk",
]


def test_parse_thread_nodes_one_to_one_and_group():
    one, group = parse_thread_nodes(THREADS, ME)
    assert one["key"] == ADA and one["name"] == "Ada Lovelace" and not one["is_group"]
    assert one["unread"] == 2 and one["snippet"] == "See you"
    assert one["last_message_ms"] == 1765000000000
    # One-to-one chats leave the channel open: encrypted first when sending.
    assert "target" not in one
    assert group["key"] == GROUP and group["is_group"] and group["target"] == int(GROUP)
    assert group["name"] == "Ada Lovelace, Bo Chen"
    assert group["members"] == [ADA, "300"]
    assert group["last_message_ms"] == 1764000000000


def test_parse_history_nodes():
    nodes = [
        {
            "message_id": "mid.1",
            "message_sender": {"id": ADA},
            "message": {"text": "Photo from Friday"},
            "timestamp_precise": "1765000000001",
            "blob_attachments": [
                {
                    "__typename": "MessageImage",
                    "filename": "image-1.jpg",
                    "large_preview": {"uri": "https://scontent.example/1.jpg"},
                }
            ],
            "replied_to_message": {
                "message": {"message_id": "mid.0", "message": {"text": "Got it?"}}
            },
        },
        {
            "message_id": "mid.2",
            "message_sender": {"id": ME},
            "message": {"text": "Thanks"},
        },
        {"no_id": True},
    ]
    first, second = parse_history_nodes(nodes, GROUP, ME)
    assert (
        first["chat"] == GROUP and first["target"] == int(GROUP) and not first["e2ee"]
    )
    assert first["attachments"][0]["type"] == "image"
    assert first["attachments"][0]["url"] == "https://scontent.example/1.jpg"
    assert first["reply_to_id"] == "mid.0" and first["reply_to_text"] == "Got it?"
    assert not first["own"] and second["own"]


# ── host attachment hint ─────────────────────────────────────────────────


def test_host_attachment_hint_names_the_download_action():
    from app.integrations import format_attachment_descriptors

    lines = format_attachment_descriptors(
        "messenger",
        [
            {
                "kind": "photo",
                "id": "mid.$abc",
                "mime": "image/jpeg",
                "extra": {"index": 1},
            },
            {
                "kind": "location",
                "id": "mid.$abc",
                "extra": {"index": 2, "latitude": 1.0},
            },
        ],
    )
    assert "download_messenger_attachment(message_id='mid.$abc', index=1)" in lines[0]
    assert "download_messenger_attachment" not in lines[1]


def test_config_file_name():
    from craftos_integrations.providers.messenger.client import config_file

    assert config_file() == "messenger_config.json"
    assert json.dumps(MessengerProvider().config_fields)
