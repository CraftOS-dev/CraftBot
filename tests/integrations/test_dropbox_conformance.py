"""Dropbox provider conformance + client, connect and listener tests.

No network: requests are faked at the client's transport. What is real:
path rules, Dropbox-API-Arg encoding, token refresh and the 401 retry,
rate-limit retries, chunked uploads, batch-job polling, shared-link reuse,
both connect paths, and the watch-folder listener.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from typing import Any, Dict, List

import pytest

import craftos_integrations.providers.dropbox.client as client_mod
import craftos_integrations.providers.dropbox.listener as listener_mod
import craftos_integrations.providers.dropbox.provider as provider_mod
from craftos_integrations.config import ConfigStore
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.dropbox import DropboxProvider
from craftos_integrations.providers.dropbox.client import (
    DropboxClient,
    api_arg,
    normalize_path,
)

from .conformance import ProviderConformance

DROPBOX_CRED = {
    "access_token": "sl.fake-access",
    "refresh_token": "fake-refresh",
    "token_expiry": 9999999999.0,
    "app_key": "appkey123",
    "account_id": "dbid:AAH4f99T0taONIb-OurWxbNQ6ywGRopQngc",
    "email": "User@Example.com",
    "display_name": "Ada Lovelace",
    "team_name": "",
}


def run(coro):
    return asyncio.run(coro)


class FakeResponse:
    def __init__(
        self,
        status: int = 200,
        body: Any = None,
        headers: Dict[str, str] = None,
        content: bytes = b"",
    ):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.content = content or (
            json.dumps(body).encode() if body is not None else b""
        )
        self.text = self.content.decode("utf-8", errors="replace")

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


def make_client(cred=None, persisted=None) -> DropboxClient:
    client = DropboxClient()
    client.bind_credential(
        dict(cred or DROPBOX_CRED),
        (persisted.append if persisted is not None else lambda c: None),
    )
    return client


def script(
    client: DropboxClient, responses: List[FakeResponse]
) -> List[Dict[str, Any]]:
    """Replace the transport with a scripted one; returns the request log."""
    calls: List[Dict[str, Any]] = []

    def fake_send(method, url, **kw):
        calls.append({"method": method, "url": url, **kw})
        return responses.pop(0)

    client._send_sync = fake_send  # type: ignore[method-assign]
    return calls


@pytest.fixture
def no_shared_key(monkeypatch):
    monkeypatch.setattr(
        ConfigStore, "get_oauth", classmethod(lambda cls, key, default="": "")
    )


@pytest.fixture
def shared_key(monkeypatch):
    monkeypatch.setattr(
        ConfigStore,
        "get_oauth",
        classmethod(
            lambda cls, key, default="": (
                "craftbotkey" if key == "DROPBOX_SHARED_APP_KEY" else ""
            )
        ),
    )


class TestDropboxConformance(ProviderConformance):
    provider = DropboxProvider()
    credential_fixtures = [DROPBOX_CRED, {"account_id": " DBID:x "}, {}]


# ── identity and connect UI ─────────────────────────────────────────────


def test_identity_and_default_alias():
    provider = DropboxProvider()
    assert provider.identity_of(DROPBOX_CRED) == DROPBOX_CRED["account_id"].lower()
    assert provider.identity_of({}) is None
    assert provider.identity_of(None) is None
    assert provider.default_alias(DROPBOX_CRED) == "User@Example.com"


def test_connect_ui_uses_own_app_key_until_craftbot_key_exists(no_shared_key):
    meta = provider_metadata(DropboxProvider())
    assert meta["auth_type"] == "token"
    assert [f["key"] for f in meta["fields"]] == ["app_key"]
    assert any("http://localhost:8765" in step for step in meta["connect_help"])
    assert meta["supports_listening"] is True
    assert meta["config_fields"][0]["key"] == "watch_folders"


def test_connect_ui_is_one_click_with_craftbot_key(shared_key):
    meta = provider_metadata(DropboxProvider())
    assert meta["auth_type"] == "oauth"
    assert meta["fields"] == []


def test_operation_inputs_match_client_signatures():
    client = make_client()
    ops = DropboxProvider().operations()
    assert 30 <= len(ops) <= 75
    for op in ops:
        method = op.fn.__code__.co_freevars and inspect.getclosurevars(
            op.fn
        ).nonlocals.get("method")
        assert method, op.name
        params = set(inspect.signature(getattr(client, method)).parameters)
        assert set(op.input_schema) <= params, op.name
    umbrella = [op for op in ops if "dropbox" in op.tags]
    assert 15 <= len(umbrella) <= 25


# ── connect paths ───────────────────────────────────────────────────────


def test_sign_in_uses_pkce_with_the_given_app_key(monkeypatch):
    seen: Dict[str, Any] = {}

    async def fake_run(self):
        seen["client_id"] = self._client_id()
        seen["pkce"] = self.use_pkce
        seen["secret"] = self._client_secret()
        seen["params"] = dict(self.extra_auth_params)
        seen["scopes"] = self.scopes
        return {
            "access_token": "sl.new",
            "refresh_token": "rt",
            "expires_in": 14400,
            "raw": {"account_id": "dbid:raw"},
        }

    monkeypatch.setattr(provider_mod.OAuthFlow, "run", fake_run)
    monkeypatch.setattr(
        provider_mod,
        "fetch_account_sync",
        lambda token: {
            "account_id": "dbid:AAA",
            "email": "a@b.com",
            "name": {"display_name": "A B"},
        },
    )
    credential, message = run(provider_mod._sign_in("userappkey"))
    assert seen == {
        "client_id": "userappkey",
        "pkce": True,
        "secret": None,
        "params": {"token_access_type": "offline", "force_reauthentication": "true"},
        "scopes": "",
    }
    assert credential["app_key"] == "userappkey"
    assert credential["refresh_token"] == "rt"
    assert credential["account_id"] == "dbid:AAA"
    assert credential["token_expiry"] > 0
    assert "a@b.com" in message


def test_sign_in_without_refresh_token_is_refused(monkeypatch):
    async def fake_run(self):
        return {"access_token": "sl.new", "refresh_token": "", "expires_in": 14400}

    monkeypatch.setattr(provider_mod.OAuthFlow, "run", fake_run)
    monkeypatch.setattr(
        provider_mod, "fetch_account_sync", lambda token: {"account_id": "dbid:AAA"}
    )
    credential, message = run(provider_mod._sign_in("k"))
    assert credential is None and "refresh token" in message


def test_verify_token_runs_the_sign_in_with_the_users_app_key(monkeypatch):
    async def fake_sign_in(app_key):
        return {**DROPBOX_CRED, "app_key": app_key}, "Dropbox connected: me"

    monkeypatch.setattr(provider_mod, "_sign_in", fake_sign_in)
    ok, message, credential = DropboxProvider().verify_token({"app_key": "  mykey  "})
    assert ok and credential["app_key"] == "mykey"
    ok, message, _ = DropboxProvider().verify_token({"app_key": ""})
    assert not ok and "App key" in message


def test_run_login_needs_craftbot_key(no_shared_key):
    identity, credential, message = run(DropboxProvider().run_login())
    assert identity is None and credential is None and "own Dropbox app" in message


# ── wire helpers ────────────────────────────────────────────────────────


def test_path_rules():
    assert normalize_path("/") == ""
    assert normalize_path("") == ""
    assert normalize_path("Projects/plan.pdf") == "/Projects/plan.pdf"
    assert normalize_path("/Projects/") == "/Projects"
    assert normalize_path("C:\\x") == "/C:/x"
    assert normalize_path("id:abc123") == "id:abc123"


def test_api_arg_is_ascii_safe():
    encoded = api_arg({"path": "/報告/résumé.pdf"})
    assert encoded.isascii()
    assert json.loads(encoded)["path"] == "/報告/résumé.pdf"


# ── transport: refresh, retries, errors ─────────────────────────────────


def test_expired_token_refreshes_before_the_call(monkeypatch):
    persisted: List[Dict[str, Any]] = []
    client = make_client({**DROPBOX_CRED, "token_expiry": 1.0}, persisted)
    posts: List[Dict[str, Any]] = []

    def fake_post(url, data=None, timeout=None, **kw):
        posts.append({"url": url, "data": data})
        return FakeResponse(200, {"access_token": "sl.fresh", "expires_in": 14400})

    monkeypatch.setattr(client_mod.httpx, "post", fake_post)
    calls = script(
        client,
        [
            FakeResponse(
                200, {"used": 1, "allocation": {".tag": "individual", "allocated": 4}}
            )
        ],
    )
    res = run(client.get_space_usage())
    assert res["ok"]
    assert posts[0]["data"] == {
        "grant_type": "refresh_token",
        "refresh_token": "fake-refresh",
        "client_id": "appkey123",
    }
    assert calls[0]["headers"]["Authorization"] == "Bearer sl.fresh"
    assert persisted and persisted[-1]["access_token"] == "sl.fresh"


def test_401_refreshes_once_and_retries(monkeypatch):
    client = make_client()
    monkeypatch.setattr(
        client_mod.httpx,
        "post",
        lambda url, data=None, timeout=None, **kw: FakeResponse(
            200, {"access_token": "sl.r2", "expires_in": 14400}
        ),
    )
    calls = script(
        client,
        [
            FakeResponse(
                401,
                {
                    "error_summary": "expired_access_token/",
                    "error": {".tag": "expired_access_token"},
                },
            ),
            FakeResponse(200, {"account_id": "dbid:x", "name": {}, "email": "e"}),
        ],
    )
    assert run(client.get_account())["ok"]
    assert [c["headers"]["Authorization"] for c in calls] == [
        "Bearer sl.fake-access",
        "Bearer sl.r2",
    ]


def test_rate_limit_is_retried_after_retry_after(monkeypatch):
    client = make_client()
    responses = [
        FakeResponse(
            429, {"error_summary": "too_many_requests/"}, {"Retry-After": "1"}
        ),
        FakeResponse(200, {"entries": [], "has_more": False}),
    ]
    sleeps: List[float] = []
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(
        client_mod.httpx, "request", lambda method, url, **kw: responses.pop(0)
    )
    res = run(client.list_folder("/"))
    assert res["ok"] and sleeps == [1.0]


def test_conflict_error_carries_summary_and_structured_error():
    client = make_client()
    script(
        client,
        [
            FakeResponse(
                409,
                {
                    "error_summary": "path/not_found/..",
                    "error": {".tag": "path", "path": {".tag": "not_found"}},
                },
            )
        ],
    )
    res = run(client.get_metadata("/missing.txt"))
    assert res["error"] == "Dropbox error: path/not_found"
    assert res["details"]["error"][".tag"] == "path"


def test_argumentless_endpoints_send_json_null():
    client = make_client()
    calls = script(client, [FakeResponse(200, {"account_id": "dbid:x", "name": {}})])
    run(client.get_account())
    assert calls[0]["content"] == b"null"


# ── files ───────────────────────────────────────────────────────────────


def test_list_folder_maps_root_and_leans_entries():
    client = make_client()
    calls = script(
        client,
        [
            FakeResponse(
                200,
                {
                    "entries": [
                        {
                            ".tag": "file",
                            "name": "a.pdf",
                            "path_display": "/a.pdf",
                            "id": "id:1",
                            "size": 2048,
                            "server_modified": "t",
                            "rev": "r1",
                        }
                    ],
                    "has_more": True,
                    "cursor": "c1",
                },
            )
        ],
    )
    res = run(client.list_folder("/"))
    assert calls[0]["json"]["path"] == ""
    entry = res["result"]["entries"][0]
    assert entry["path"] == "/a.pdf" and entry["size_human"] == "2.0 KB"
    assert res["result"]["cursor"] == "c1"


def test_small_upload_is_one_call(tmp_path):
    client = make_client()
    src = tmp_path / "notes.txt"
    src.write_text("hello")
    calls = script(
        client,
        [
            FakeResponse(
                200, {"name": "notes.txt", "path_display": "/Docs/notes.txt", "size": 5}
            )
        ],
    )
    res = run(client.upload_file(str(src), "/Docs/"))
    assert res["ok"]
    assert calls[0]["url"].endswith("/files/upload")
    arg = json.loads(calls[0]["headers"]["Dropbox-API-Arg"])
    assert arg == {
        "path": "/Docs/notes.txt",
        "mode": "add",
        "autorename": True,
        "mute": False,
    }
    assert calls[0]["content"] == b"hello"


def test_large_upload_uses_a_session(tmp_path, monkeypatch):
    monkeypatch.setattr(client_mod, "SINGLE_UPLOAD_MAX", 4)
    monkeypatch.setattr(client_mod, "UPLOAD_CHUNK", 4)
    client = make_client()
    src = tmp_path / "big.bin"
    src.write_bytes(b"0123456789")
    calls = script(
        client,
        [
            FakeResponse(200, {"session_id": "s1"}),
            FakeResponse(200, {}),
            FakeResponse(
                200, {"name": "big.bin", "path_display": "/big.bin", "size": 10}
            ),
        ],
    )
    res = run(client.upload_file(str(src), "/big.bin"))
    assert res["ok"]
    endpoints = [c["url"].rsplit("/2/", 1)[1] for c in calls]
    assert endpoints == [
        "files/upload_session/start",
        "files/upload_session/append_v2",
        "files/upload_session/finish",
    ]
    assert [c["content"] for c in calls] == [b"0123", b"4567", b"89"]
    finish = json.loads(calls[2]["headers"]["Dropbox-API-Arg"])
    assert finish["cursor"] == {"session_id": "s1", "offset": 8}


def test_download_into_a_folder_keeps_the_name(tmp_path):
    client = make_client()
    script(
        client,
        [
            FakeResponse(
                200,
                None,
                {
                    "Dropbox-API-Result": json.dumps(
                        {"name": "plan.pdf", "path_display": "/plan.pdf", "rev": "r"}
                    )
                },
                content=b"%PDF",
            )
        ],
    )
    res = run(client.download_file("/plan.pdf", str(tmp_path)))
    assert (tmp_path / "plan.pdf").read_bytes() == b"%PDF"
    assert res["result"]["saved_to"].endswith("plan.pdf")


def test_read_text_refuses_binary():
    client = make_client()
    script(
        client,
        [
            FakeResponse(
                200, None, {"Dropbox-API-Result": "{}"}, content=b"\x00\x01binary"
            )
        ],
    )
    assert "binary" in run(client.read_text_file("/x.bin"))["error"]


def test_batch_move_waits_for_the_job():
    client = make_client()
    script(
        client,
        [
            FakeResponse(200, {".tag": "async_job_id", "async_job_id": "j1"}),
            FakeResponse(
                200,
                {
                    ".tag": "complete",
                    "entries": [
                        {
                            ".tag": "success",
                            "success": {
                                ".tag": "file",
                                "name": "a",
                                "path_display": "/B/a",
                            },
                        }
                    ],
                },
            ),
        ],
    )
    res = run(client.move_many([{"from_path": "/A/a", "to_path": "/B/a"}]))
    assert res["result"]["done"] == 1 and res["result"]["entries"][0]["path"] == "/B/a"


def test_existing_shared_link_is_returned():
    client = make_client()
    existing = {
        ".tag": "file",
        "url": "https://www.dropbox.com/scl/fi/x",
        "name": "a.pdf",
        "path_lower": "/a.pdf",
        "link_permissions": {},
    }
    script(
        client,
        [
            FakeResponse(
                409,
                {
                    "error_summary": "shared_link_already_exists/",
                    "error": {
                        ".tag": "shared_link_already_exists",
                        "shared_link_already_exists": {"metadata": existing},
                    },
                },
            )
        ],
    )
    res = run(client.create_shared_link("/a.pdf"))
    assert res["ok"] and res["result"]["url"] == existing["url"]


# ── listener ────────────────────────────────────────────────────────────


def test_listener_idles_without_watch_folders(monkeypatch):
    monkeypatch.setattr(listener_mod, "watched_folders", lambda: [])
    monkeypatch.setattr(listener_mod, "IDLE_SECONDS", 0)

    async def emit(_event):
        raise AssertionError("no events expected")

    listener = DropboxProvider().make_listener(object(), None, emit)
    run(listener.start())


def test_listener_reports_changes_in_watched_folders(monkeypatch):
    monkeypatch.setattr(listener_mod, "watched_folders", lambda: ["/invoices"])
    client = make_client()
    events: List[Dict[str, Any]] = []

    async def emit(event):
        events.append(event)

    async def latest(path, recursive=True):
        return {"ok": True, "result": {"cursor": "c0"}}

    async def longpoll(cursor, timeout=120):
        return {"ok": True, "result": {"changes": True}}

    async def changes(cursor):
        return {
            "ok": True,
            "result": {
                "cursor": "c1",
                "entries": [
                    {
                        ".tag": "file",
                        "name": "a.pdf",
                        "path_lower": "/invoices/a.pdf",
                        "path_display": "/Invoices/a.pdf",
                        "size": 1024,
                    },
                    {
                        ".tag": "deleted",
                        "name": "old.pdf",
                        "path_lower": "/invoices/old.pdf",
                        "path_display": "/Invoices/old.pdf",
                    },
                    {
                        ".tag": "file",
                        "name": "x.txt",
                        "path_lower": "/other/x.txt",
                        "path_display": "/Other/x.txt",
                    },
                ],
            },
        }

    client.get_latest_cursor = latest
    client.longpoll = longpoll
    client.changes_since = changes
    listener = DropboxProvider().make_listener(client, None, emit)
    run(listener.start())  # first cycle: takes a cursor
    assert listener.cursor() == {"cursor": "c0", "watch": ["/invoices"]}
    run(listener.start())  # second cycle: changes arrive
    assert len(events) == 1
    body = events[0]["messageBody"]
    assert (
        "/Invoices/a.pdf" in body
        and "Deleted: /Invoices/old.pdf" in body
        and "x.txt" not in body
    )
    assert events[0]["attachments"][0]["id"] == "/Invoices/a.pdf"
    assert events[0]["is_self_message"] is False
    assert listener.cursor()["cursor"] == "c1"


def test_listener_replaces_an_expired_cursor(monkeypatch):
    monkeypatch.setattr(listener_mod, "watched_folders", lambda: [""])
    client = make_client()

    async def longpoll(cursor, timeout=120):
        return {
            "error": "Dropbox error: reset",
            "details": {"status": 409, "error": {".tag": "reset"}},
        }

    async def emit(_event):
        pass

    client.longpoll = longpoll
    listener = DropboxProvider().make_listener(
        client, {"cursor": "old", "watch": [""]}, emit
    )
    run(listener.start())
    assert listener.cursor()["cursor"] == ""


def test_attachment_hint_names_the_download_action():
    from app.integrations import format_attachment_descriptors

    lines = format_attachment_descriptors(
        "dropbox", [{"kind": "document", "id": "/Invoices/a.pdf", "name": "a.pdf"}]
    )
    assert "download_dropbox_file(path='/Invoices/a.pdf', dest_path=...)" in lines[0]
