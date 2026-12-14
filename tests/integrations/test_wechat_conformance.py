"""WeChat provider conformance + protocol tests.

No network: the iLink HTTP calls, the CDN, and the QR status long-poll are
monkeypatched. What is real: the AES-128-ECB media crypto, message
parsing, the listener's poll cycle and cursor, the reply-token echo, the
QR login state machine (including the phone-number step), and the host
helper that stores the account when a QR login completes.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
import threading
from typing import Any, Dict, List

import pytest

import craftos_integrations.providers.wechat._qr_login as qr_mod
import craftos_integrations.providers.wechat.client as client_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.wechat import WeChatProvider
from craftos_integrations.providers.wechat.client import (
    STALE_SESSION_CODE,
    aes_ecb_decrypt,
    aes_ecb_encrypt,
    account_state,
    forget_account,
    padded_size,
    parse_aes_key,
    parse_inbound,
    post_headers,
    shape_business,
)

from .conformance import ProviderConformance

# Realistic SHAPE, fake values: what a confirmed QR login stores.
WECHAT_CRED = {
    "bot_token": "fake-bot-token",
    "bot_id": "A5ACE6FD482E@im.bot",
    "owner_user_id": "owner-user@im.wechat",
    "base_url": "https://ilinkai.weixin.qq.com",
}
IDENTITY = "a5ace6fd482e@im.bot"
OWNER = WECHAT_CRED["owner_user_id"]


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def fresh_state():
    forget_account(IDENTITY)
    yield
    forget_account(IDENTITY)


def make_client():
    return WeChatProvider().build_client(dict(WECHAT_CRED), lambda _c: None)


class TestWeChatConformance(ProviderConformance):
    provider = WeChatProvider()
    credential_fixtures = [WECHAT_CRED, {"bot_id": "  X@im.bot "}, {}]


# ── identity + metadata ─────────────────────────────────────────────────


def test_identity_is_lowercased_bot_id():
    provider = WeChatProvider()
    assert provider.identity_of(WECHAT_CRED) == IDENTITY
    assert provider.identity_of({"bot_id": ""}) is None
    assert provider.identity_of(None) is None  # junk shape, never raises


def test_metadata_declares_qr_login_with_code_step():
    meta = provider_metadata(WeChatProvider())
    assert meta["auth_type"] == "interactive"
    assert meta["qr_login"] is True
    assert meta["qr_login_code"] is True
    assert meta["supports_listening"] is True
    assert meta["fields"] == []


def test_whatsapp_reaches_its_qr_flow_through_the_same_contract():
    from craftos_integrations.providers.whatsapp_web import WhatsAppWebProvider

    meta = provider_metadata(WhatsAppWebProvider())
    assert meta["qr_login"] is True
    assert meta["qr_login_code"] is False


def test_refresh_is_a_noop():
    assert run(WeChatProvider().refresh(dict(WECHAT_CRED))) is None


def test_operation_inputs_match_client_signatures():
    client = make_client()
    names = {
        "send_wechat_message": "send_text",
        "send_wechat_file": "send_file",
        "set_wechat_typing": "set_typing",
        "download_wechat_media": "download_media",
        "list_wechat_messages": "list_messages",
        "get_wechat_message": "get_message",
        "list_wechat_contacts": "list_contacts",
        "get_wechat_account_info": "get_account_info",
    }
    ops = {op.name: op for op in WeChatProvider().operations()}
    assert set(ops) == set(names)
    for op_name, method in names.items():
        params = set(inspect.signature(getattr(client, method)).parameters)
        assert set(ops[op_name].input_schema) <= params, op_name


def test_sends_are_serial_and_flagged():
    ops = {op.name: op for op in WeChatProvider().operations()}
    for name in ("send_wechat_message", "send_wechat_file"):
        assert ops[name].destructive and not ops[name].parallelizable
    assert not ops["set_wechat_typing"].parallelizable


# ── wire helpers + crypto ───────────────────────────────────────────────


def test_post_headers_carry_bot_auth_and_random_uin():
    headers = post_headers("tok")
    assert headers["AuthorizationType"] == "ilink_bot_token"
    assert headers["Authorization"] == "Bearer tok"
    assert headers["iLink-App-Id"] == "bot"
    assert headers["iLink-App-ClientVersion"] == str((2 << 16) | (4 << 8) | 10)
    assert base64.b64decode(headers["X-WECHAT-UIN"]).decode().isdigit()
    assert "Authorization" not in post_headers()


def test_aes_ecb_round_trip_and_padded_size():
    key = bytes(range(16))
    for size in (0, 1, 15, 16, 17, 1000):
        data = bytes(size)
        cipher = aes_ecb_encrypt(data, key)
        assert len(cipher) == padded_size(size)
        assert aes_ecb_decrypt(cipher, key) == data


def test_parse_aes_key_accepts_both_encodings():
    key = bytes(range(16))
    raw_b64 = base64.b64encode(key).decode()
    hex_b64 = base64.b64encode(key.hex().encode()).decode()
    assert parse_aes_key(raw_b64) == key
    assert parse_aes_key(hex_b64) == key
    with pytest.raises(ValueError):
        parse_aes_key(base64.b64encode(b"short").decode())


def test_stale_session_becomes_a_reconnect_error():
    res = shape_business({"ok": True, "result": {"ret": STALE_SESSION_CODE}}, "send")
    assert "Reconnect WeChat" in res["error"]
    assert res["details"]["code"] == STALE_SESSION_CODE
    assert shape_business({"ok": True, "result": {"ret": 0}}, "send") == {
        "ok": True,
        "result": {"ret": 0},
    }


# ── inbound parsing ─────────────────────────────────────────────────────


def _text_msg(mid: str, text: str, sender: str = OWNER, **extra) -> Dict[str, Any]:
    return {
        "message_id": mid,
        "from_user_id": sender,
        "message_type": 1,
        "context_token": f"ctx-{mid}",
        "create_time_ms": 1764300000000,
        "item_list": [{"type": 1, "text_item": {"text": text}}],
        **extra,
    }


def test_parse_inbound_text_updates_reply_token_and_log():
    state = account_state(IDENTITY)
    sender, text, attachments, record = parse_inbound(state, _text_msg("1", "hello"))
    assert (sender, text, attachments) == (OWNER, "hello", [])
    assert state.peers[OWNER].context_token == "ctx-1"
    assert state.messages["1"]["direction"] == "in"
    # A redelivered message is dropped, a bot echo is ignored.
    assert parse_inbound(state, _text_msg("1", "hello")) is None
    assert parse_inbound(state, {**_text_msg("2", "echo"), "message_type": 2}) is None


def test_parse_inbound_media_voice_and_quote():
    state = account_state(IDENTITY)
    msg = {
        "message_id": "9",
        "from_user_id": OWNER,
        "item_list": [
            {"type": 2, "image_item": {"media": {"encrypt_query_param": "q"}}},
            {"type": 3, "voice_item": {"text": "call me", "playtime": 3200}},
            {
                "type": 1,
                "text_item": {"text": "see above"},
                "ref_msg": {
                    "title": "Report",
                    "message_item": {"type": 1, "text_item": {"text": "draft"}},
                },
            },
        ],
    }
    sender, text, attachments, _ = parse_inbound(state, msg)
    assert text.startswith("[Quoting: Report | draft]")
    assert "call me" in text and "see above" in text
    assert [a["kind"] for a in attachments] == ["photo", "voice"]
    assert attachments[0]["id"] == "9:0" and "9:0" in state.media
    assert attachments[1]["extra"] == {"seconds": 3}


# ── listener ────────────────────────────────────────────────────────────


def _wire_listener(client, batches: List[Dict[str, Any]], calls: List[str]):
    async def get_updates(cursor, hold):
        calls.append(cursor)
        return batches.pop(0)

    async def noop():
        return None

    client.get_updates = get_updates
    client.notify_start = noop
    client.notify_stop = noop


def test_listener_emits_owner_as_self_and_persists_cursor():
    client = make_client()
    events: List[Dict[str, Any]] = []
    calls: List[str] = []
    _wire_listener(
        client,
        [
            {
                "ret": 0,
                "get_updates_buf": "buf-1",
                "longpolling_timeout_ms": 20000,
                "msgs": [
                    _text_msg("1", "do the report"),
                    _text_msg("2", "hi", sender="stranger"),
                ],
            }
        ],
        calls,
    )

    async def emit(event):
        events.append(event)

    listener = WeChatProvider().make_listener(
        client, {"get_updates_buf": "buf-0"}, emit
    )
    run(listener.start())
    assert calls == ["buf-0"]
    assert [e["is_self_message"] for e in events] == [True, False]
    assert events[0]["integrationType"] == "wechat"
    assert events[0]["messageBody"] == "do the report"
    assert events[0]["channelId"] == OWNER
    cursor = listener.cursor()
    assert cursor["get_updates_buf"] == "buf-1"
    assert cursor["peers"][OWNER]["context_token"] == "ctx-1"


def test_listener_restores_reply_tokens_from_cursor():
    client = make_client()
    _wire_listener(client, [{"ret": 0, "msgs": []}], [])

    async def emit(_event):
        pass

    cursor = {
        "get_updates_buf": "b",
        "peers": {OWNER: {"context_token": "old", "last_inbound_at": 5.0}},
    }
    listener = WeChatProvider().make_listener(client, cursor, emit)
    run(listener.start())
    assert account_state(IDENTITY).peers[OWNER].context_token == "old"


def test_stale_session_pauses_without_further_calls():
    client = make_client()
    calls: List[str] = []
    _wire_listener(client, [{"ret": STALE_SESSION_CODE, "msgs": []}], calls)

    async def emit(_event):
        pass

    listener = WeChatProvider().make_listener(client, None, emit)
    with pytest.raises(RuntimeError, match="session expired"):
        run(listener.start())
    assert client.session_expired
    with pytest.raises(RuntimeError, match="session expired"):
        run(listener.start())
    assert len(calls) == 1  # the second cycle failed fast, no network
    # Sends refuse the same way.
    assert "Reconnect WeChat" in run(client.send_text("hi"))["error"]


# ── sending ─────────────────────────────────────────────────────────────


def _record_posts(client, replies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    posts: List[Dict[str, Any]] = []

    async def fake_post(endpoint, payload, action, timeout=15.0):
        posts.append({"endpoint": endpoint, "payload": payload})
        return replies.pop(0) if replies else {"ok": True, "result": {"ret": 0}}

    client._post = fake_post
    return posts


def test_send_text_echoes_reply_token_and_defaults_to_owner():
    client = make_client()
    account_state(IDENTITY).peer(OWNER).context_token = "ctx-9"
    posts = _record_posts(
        client, [{"ok": True, "result": {"ret": 0, "message_id": 77}}]
    )
    res = run(client.send_text("hello"))
    assert res["ok"] and res["result"]["to_user_id"] == OWNER
    msg = posts[0]["payload"]["msg"]
    assert posts[0]["endpoint"] == "ilink/bot/sendmessage"
    assert msg["to_user_id"] == OWNER and msg["context_token"] == "ctx-9"
    assert msg["message_type"] == 2 and msg["message_state"] == 2
    assert msg["item_list"] == [{"type": 1, "text_item": {"text": "hello"}}]


def test_stale_reply_token_is_retried_once_without_it():
    client = make_client()
    account_state(IDENTITY).peer(OWNER).context_token = "stale"
    stale = {"error": "x", "details": {"code": STALE_SESSION_CODE, "body": {}}}
    posts = _record_posts(client, [stale, {"ok": True, "result": {"ret": 0}}])
    assert run(client.send_text("hi"))["ok"]
    assert posts[0]["payload"]["msg"]["context_token"] == "stale"
    assert "context_token" not in posts[1]["payload"]["msg"]


def test_long_text_is_split_on_boundaries():
    client = make_client()
    posts = _record_posts(client, [])
    text = ("para one " * 300).strip() + "\n\n" + ("para two " * 300).strip()
    res = run(client.send_text(text))
    assert res["result"]["parts"] == len(posts) >= 2
    assert all(
        len(p["payload"]["msg"]["item_list"][0]["text_item"]["text"]) <= 4000
        for p in posts
    )


def test_send_file_uploads_encrypted_and_picks_item_type(tmp_path, monkeypatch):
    client = make_client()
    image = tmp_path / "chart.png"
    image.write_bytes(b"\x89PNG fake bytes")
    uploads: List[bytes] = []

    def fake_cdn_upload(url, ciphertext):
        uploads.append(ciphertext)
        return "download-param"

    monkeypatch.setattr(client_mod, "_cdn_upload_sync", fake_cdn_upload)
    upload_reply = {"ok": True, "result": {"ret": 0, "upload_param": "up"}}
    posts = _record_posts(client, [upload_reply, {"ok": True, "result": {"ret": 0}}])
    res = run(client.send_file(str(image)))
    assert res["ok"] and res["result"]["sent_as"] == "photo"

    upload = posts[0]["payload"]
    assert upload["media_type"] == 1
    assert upload["rawsize"] == image.stat().st_size
    assert upload["rawfilemd5"] == hashlib.md5(image.read_bytes()).hexdigest()
    assert upload["filesize"] == padded_size(upload["rawsize"]) == len(uploads[0])
    key = bytes.fromhex(upload["aeskey"])
    assert aes_ecb_decrypt(uploads[0], key) == image.read_bytes()

    item = posts[1]["payload"]["msg"]["item_list"][0]
    assert item["type"] == 2
    media = item["image_item"]["media"]
    assert media["encrypt_query_param"] == "download-param"
    assert parse_aes_key(media["aes_key"]) == key

    # send_as='file' attaches even an image.
    posts = _record_posts(client, [upload_reply, {"ok": True, "result": {"ret": 0}}])
    res = run(client.send_file(str(image), send_as="file"))
    assert res["result"]["sent_as"] == "document"
    assert (
        posts[1]["payload"]["msg"]["item_list"][0]["file_item"]["file_name"]
        == "chart.png"
    )


def test_download_media_decrypts_to_save_dir(tmp_path, monkeypatch):
    client = make_client()
    key = bytes(range(16))
    plain = b"%PDF-1.7 the report"
    state = account_state(IDENTITY)
    parse_inbound(
        state,
        {
            "message_id": "5",
            "from_user_id": OWNER,
            "item_list": [
                {
                    "type": 4,
                    "file_item": {
                        "file_name": "report.pdf",
                        "len": str(len(plain)),
                        "media": {
                            "encrypt_query_param": "q",
                            "aes_key": base64.b64encode(key.hex().encode()).decode(),
                        },
                    },
                }
            ],
        },
    )
    monkeypatch.setattr(
        client_mod, "_cdn_download_sync", lambda url: aes_ecb_encrypt(plain, key)
    )
    res = run(client.download_media("5:0", str(tmp_path)))
    assert res["ok"], res
    assert res["result"]["name"] == "report.pdf"
    assert (tmp_path / "report.pdf").read_bytes() == plain
    assert "error" in run(client.download_media("nope", str(tmp_path)))


def test_teardown_drops_account_state():
    account_state(IDENTITY).peer(OWNER).context_token = "x"
    run(WeChatProvider().teardown_account(IDENTITY.upper()))
    assert OWNER not in account_state(IDENTITY).peers


# ── QR login ────────────────────────────────────────────────────────────


class FakeQrServer:
    """Answers get_qrcode_status from a script, recording each verify_code."""

    def __init__(self, script: List[Dict[str, Any]]) -> None:
        self.script = script
        self.codes: List[str] = []
        self.lock = threading.Lock()

    def poll(self, base_url, qrcode_value, code):
        with self.lock:
            self.codes.append(code)
            return self.script.pop(0) if self.script else {"status": "wait"}


@pytest.fixture
def qr_server(monkeypatch):
    monkeypatch.setattr(
        qr_mod, "_fetch_qr_sync", lambda: {"qrcode": "qr-1", "content": "https://x"}
    )
    monkeypatch.setattr(
        qr_mod, "_qr_data_url", lambda content: "data:image/png;base64,AAAA"
    )
    qr_mod._FLOWS.clear()

    def install(script):
        server = FakeQrServer(script)
        monkeypatch.setattr(qr_mod, "_poll_status_sync", server.poll)
        return server

    yield install
    for flow in list(qr_mod._FLOWS.values()):
        flow.state = qr_mod.CANCELLED
    qr_mod._FLOWS.clear()


async def _until(provider, sid, wanted, timeout=5.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        status = await provider.qr_login_status(sid)
        if status["status"] == wanted:
            return status
        await asyncio.sleep(0.02)
    raise AssertionError(f"never reached {wanted}; last {status}")


def test_qr_login_with_phone_number_step(qr_server):
    server = qr_server(
        [
            {"status": "wait"},
            {"status": "scaned"},
            {"status": "need_verifycode"},
            {"status": "need_verifycode"},  # first number was wrong
            {"status": "scaned"},
            {
                "status": "confirmed",
                "bot_token": "tok",
                "ilink_bot_id": "B0T@im.bot",
                "ilink_user_id": "owner@im.wechat",
                "baseurl": "https://ilinkai.weixin.qq.com/",
            },
        ]
    )
    provider = WeChatProvider()

    async def scenario():
        started = await provider.start_qr_login(force=True)
        assert started["status"] == "qr_ready" and started["qr_code"].startswith(
            "data:image/png"
        )
        sid = started["session_id"]
        first = await _until(provider, sid, "code_required")
        assert first["code_rejected"] is False
        await provider.submit_qr_login_code(sid, "1111")
        wrong = await _until(provider, sid, "code_required")
        assert wrong["code_rejected"] is True
        await provider.submit_qr_login_code(sid, "2222")
        done = await _until(provider, sid, "connected")
        # Idempotent: a second poll returns the same completion.
        again = await provider.qr_login_status(sid)
        return done, again

    done, again = run(scenario())
    assert done["connected"] and done["identity"] == "b0t@im.bot"
    assert done["credential"] == {
        "bot_token": "tok",
        "bot_id": "B0T@im.bot",
        "owner_user_id": "owner@im.wechat",
        "base_url": "https://ilinkai.weixin.qq.com",
    }
    assert again == done
    assert "1111" in server.codes and "2222" in server.codes
    # After "scaned" accepted the number, later polls omit it.
    assert server.codes[-1] == ""


def test_qr_login_cancel_and_unknown_session(qr_server):
    qr_server([])
    provider = WeChatProvider()

    async def scenario():
        started = await provider.start_qr_login(force=True)
        await provider.cancel_qr_login(started["session_id"])
        return await provider.qr_login_status(started["session_id"])

    assert run(scenario())["status"] == "cancelled"
    assert run(provider.qr_login_status("missing"))["status"] == "timeout"


def test_qr_login_stops_after_three_expired_codes(qr_server):
    qr_server([{"status": "expired"}] * 3)
    provider = WeChatProvider()

    async def scenario():
        started = await provider.start_qr_login(force=True)
        return await _until(provider, started["session_id"], "timeout")

    assert "connection attempt" in run(scenario())["message"]


# ── host wiring ─────────────────────────────────────────────────────────


def test_host_stores_the_account_when_a_qr_login_completes(tmp_path, monkeypatch):
    import app.integrations as host
    from craftos_integrations.core.storage import FileCredentialStore
    from craftos_integrations.core.system import IntegrationSystem

    provider = WeChatProvider()
    system = IntegrationSystem(
        store=FileCredentialStore(root=tmp_path), providers=[provider]
    )
    monkeypatch.setattr(host, "_system", system)

    async def connected(_sid):
        return {
            "success": True,
            "status": "connected",
            "connected": True,
            "identity": IDENTITY,
            "credential": dict(WECHAT_CRED),
        }

    monkeypatch.setattr(provider, "qr_login_status", connected)
    result = run(host.qr_login_status("wechat", "sid"))
    assert result["connected"]
    assert [a.identity for a in system.list_accounts("wechat")] == [IDENTITY]
    with pytest.raises(LookupError):
        run(host.qr_login_start("gmail"))


def test_attachment_hint_names_the_download_action():
    from app.integrations import format_attachment_descriptors

    lines = format_attachment_descriptors(
        "wechat", [{"kind": "document", "id": "5:0", "name": "report.pdf"}]
    )
    assert lines == [
        '[Attachment: document "report.pdf" — retrieve with '
        "download_wechat_media(media_id='5:0', save_dir=...)]"
    ]
