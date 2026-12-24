"""Composio provider conformance + client, connect and settings tests.

No network: Composio Connect is faked at the client's transport by a small
server that answers initialize, tools/list and tools/call and keeps real
connection state (accounts, open sign-ins). What is real: session setup,
sign-in renewal, event-stream framing, no repeat of writes, the read-only
gate, connection states, account picking, the catalog and the settings page's
backend.
"""

from __future__ import annotations

import asyncio
import base64
import json
import threading
from typing import Any, Callable, Dict, List, Optional

import httpx
import pytest

import craftos_integrations.providers.composio.catalog as catalog_mod
import craftos_integrations.providers.composio.client as client_mod
import craftos_integrations.providers.composio.provider as provider_mod
from app.ui_layer.settings.composio_apps import control_apps
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.core.storage import FileCredentialStore
from craftos_integrations.core.system import IntegrationSystem
from craftos_integrations.providers.composio import ComposioProvider
from craftos_integrations.providers.composio.catalog import (
    App,
    Catalog,
    catalog,
    parse_table,
)
from craftos_integrations.providers.composio.client import (
    RESOURCE,
    ComposioApps,
    ComposioClient,
    ComposioRegistration,
    app_connection,
    key_identity,
    only_reads,
    parse_rpc_body,
    read_answer,
    sign_in_kind,
    sign_in_link,
    who_signed_in,
)

from .conformance import ProviderConformance

CRED = {
    "access_token": "access-1",
    "refresh_token": "refresh-1",
    "token_expiry": 9999999999.0,
    "client_id": "client-1",
    "user_id": "User_2AbC",
    "email": "Ada@Example.com",
    "name": "Ada Lovelace",
}
KEY = "ck_test_abcdef123456"


def schema(*props: str) -> Dict[str, Any]:
    return {"type": "object", "properties": {p: {} for p in props}}


TOOLS = {
    "COMPOSIO_SEARCH_TOOLS": schema("queries", "session", "model", "search_strategy"),
    "COMPOSIO_GET_TOOL_SCHEMAS": schema("tool_slugs", "session_id"),
    "COMPOSIO_MULTI_EXECUTE_TOOL": schema(
        "tools", "sync_response_to_workbench", "session_id"
    ),
    "COMPOSIO_MANAGE_CONNECTIONS": schema("toolkits", "session_id"),
    "COMPOSIO_REMOTE_WORKBENCH": schema("code_to_execute", "session_id"),
    "COMPOSIO_REMOTE_BASH_TOOL": schema("command", "session_id"),
}


class FakeComposio:
    """Composio Connect for one user."""

    def __init__(self) -> None:
        self.tokens = {"access-1"}
        self.keys = {KEY}
        self.sessions: set = set()
        self.opened = 0
        self.calls: List[tuple] = []
        self.accounts: Dict[str, List[Dict[str, Any]]] = {}
        self.links: Dict[str, str] = {}
        self.overrides: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        # Answers sent instead of the next tool calls.
        self.queue: List[Any] = []
        self.as_stream = False
        self.lock = threading.Lock()

    def post(self, client, body, headers, timeout) -> httpx.Response:
        with self.lock:
            return self._answer(body, headers)

    def _answer(self, body, headers) -> httpx.Response:
        token = headers.get("Authorization", "").removeprefix("Bearer ")
        if (
            token not in self.tokens
            and headers.get("x-consumer-api-key") not in self.keys
        ):
            return httpx.Response(401, text="unauthorized")
        method = body["method"]
        if method == "initialize":
            self.opened += 1
            sid = f"s{self.opened}"
            self.sessions.add(sid)
            return self._ok(
                body, {"protocolVersion": "2025-06-18"}, {"mcp-session-id": sid}
            )
        if headers.get("Mcp-Session-Id") not in self.sessions:
            return httpx.Response(404, text="no session")
        if "id" not in body:
            return httpx.Response(202)
        if method == "tools/list":
            tools = [{"name": n, "inputSchema": s} for n, s in TOOLS.items()]
            return self._ok(body, {"tools": tools})
        name, args = body["params"]["name"], body["params"]["arguments"]
        self.calls.append((name, args))
        if self.queue:
            answer = self.queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if name in self.overrides:
            payload = self.overrides[name](args)
        elif name == "COMPOSIO_MANAGE_CONNECTIONS":
            payload = {
                "successful": True,
                "data": {
                    "message": "ok",
                    "results": {t["name"]: self._manage(t) for t in args["toolkits"]},
                },
            }
        else:
            payload = {"successful": True, "data": {"echo": args}}
        return self._ok(
            body, {"content": [{"type": "text", "text": json.dumps(payload)}]}
        )

    def _manage(self, item: Dict[str, Any]) -> Dict[str, Any]:
        slug, action = item["name"], item["action"]
        accounts = self.accounts.setdefault(slug, [])
        if action == "add":
            new = {
                "id": f"{slug}_acct{len(accounts) + 1}",
                "alias": item.get("alias", ""),
                "status": "INITIATED",
                "is_default": not accounts,
            }
            accounts.append(new)
            return {
                "toolkit": slug,
                "status": "initiated",
                "redirect_url": f"https://connect.composio.dev/link/{new['id']}",
                "accounts": accounts,
            }
        if action == "rename":
            self._find(slug, item["account_id"])["alias"] = item["alias"]
        if action == "remove":
            accounts.remove(self._find(slug, item["account_id"]))
        return {
            "toolkit": slug,
            "status": "active" if accounts else "initiated",
            "accounts": [dict(a) for a in accounts],
        }

    def _find(self, slug: str, account_id: str) -> Dict[str, Any]:
        return next(a for a in self.accounts[slug] if a["id"] == account_id)

    def add(self, slug: str, account_id: str, status: str = "ACTIVE", **more) -> None:
        self.accounts.setdefault(slug, []).append(
            {
                "id": account_id,
                "alias": "",
                "status": status,
                "is_default": False,
                **more,
            }
        )

    def finish_sign_in(self, slug: str) -> None:
        self.accounts[slug][-1]["status"] = "ACTIVE"

    def asked(self, action: str) -> List[str]:
        return [
            t["name"]
            for name, args in self.calls
            if name == "COMPOSIO_MANAGE_CONNECTIONS"
            for t in args["toolkits"]
            if t["action"] == action
        ]

    def _ok(self, body, result, headers: Optional[Dict[str, str]] = None):
        message = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        if self.as_stream:
            return httpx.Response(
                200,
                headers={**(headers or {}), "content-type": "text/event-stream"},
                text=f": ping\n\nevent: message\ndata: {message}\n\n",
            )
        return httpx.Response(
            200,
            headers={**(headers or {}), "content-type": "application/json"},
            text=message,
        )


@pytest.fixture
def server(monkeypatch):
    fake = FakeComposio()
    saved: Dict[str, Any] = {}
    monkeypatch.setattr(
        ComposioClient,
        "_post_sync",
        lambda self, body, headers, timeout: fake.post(self, body, headers, timeout),
    )
    monkeypatch.setattr(client_mod, "load_config", lambda f, cls: saved.get(f))
    monkeypatch.setattr(client_mod, "save_config", saved.__setitem__)
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(client_mod, "WAIT_PAUSE", 0.01)
    monkeypatch.setattr(catalog, "_checked_at", 1e12)  # no refresh over the network
    fake.saved = saved
    return fake


def make(server, credential=None, persist=lambda c: None) -> ComposioClient:
    return ComposioProvider().build_client(dict(credential or CRED), persist)


def run_op(client, name: str, **inputs) -> Dict[str, Any]:
    op = next(o for o in ComposioProvider().operations() if o.name == name)
    unknown = set(inputs) - set(op.input_schema)
    assert not unknown, f"{name} has no input {unknown}"
    return asyncio.run(op.fn(client, inputs))


class TestComposioConformance(ProviderConformance):
    provider = ComposioProvider()
    credential_fixtures = [CRED, {"api_key": KEY}]


# ── sign-in and session ──────────────────────────────────────────────────


@pytest.mark.parametrize("as_stream", [False, True])
def test_one_session_serves_every_call(server, as_stream):
    server.as_stream = as_stream
    client = make(server)
    for _ in range(3):
        assert client.get_tool_schemas(["a_b"])["ok"]
    assert server.opened == 1
    assert server.calls[0] == ("COMPOSIO_GET_TOOL_SCHEMAS", {"tool_slugs": ["A_B"]})


def test_expired_sign_in_is_renewed_once_and_saved(server, monkeypatch):
    server.tokens = {"access-2"}
    posted = []

    def token_endpoint(url, data=None, **kwargs):
        posted.append(data)
        return httpx.Response(
            200, json={"access_token": "access-2", "refresh_token": "refresh-2"}
        )

    monkeypatch.setattr(client_mod.httpx, "post", token_endpoint)
    saved = {}
    client = make(server, persist=saved.update)
    assert client.get_tool_schemas(["x"])["ok"]
    assert len(posted) == 1
    assert posted[0]["refresh_token"] == "refresh-1"
    assert posted[0]["client_id"] == "client-1"
    assert posted[0]["resource"] == RESOURCE
    assert (saved["access_token"], saved["refresh_token"]) == ("access-2", "refresh-2")
    assert saved["email"] == CRED["email"]


def test_refused_renewal_says_reconnect_but_an_outage_does_not(server, monkeypatch):
    server.tokens = set()
    monkeypatch.setattr(
        client_mod.httpx, "post", lambda *a, **k: httpx.Response(400, json={})
    )
    assert "Reconnect Composio" in make(server).get_tool_schemas(["x"])["error"]

    def down(*args, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(client_mod.httpx, "post", down)
    error = make(server).get_tool_schemas(["x"])["error"]
    assert "Couldn't reach Composio" in error and "Reconnect" not in error


def test_closed_session_is_reopened(server):
    client = make(server)
    assert client.get_tool_schemas(["x"])["ok"]
    server.sessions.clear()
    assert client.get_tool_schemas(["x"])["ok"]
    assert server.opened == 2


def test_api_key_signs_in_and_never_renews(server, monkeypatch):
    provider = ComposioProvider()
    ok, _, credential = provider.verify_token({"api_key": f" {KEY} "})
    assert ok and credential["api_key"] == KEY
    identity = provider.identity_of(credential)
    assert identity == key_identity(KEY) and "abcdef" not in identity
    assert provider.default_alias(credential) == "API key …3456"
    assert asyncio.run(provider.refresh(credential)) is None

    for wrong, hint in (("ak_1", "ck_"), ("", "Paste"), ("ck_wrong", "refused")):
        ok, message, credential = provider.verify_token({"api_key": wrong})
        assert not ok and credential is None and hint in message


def test_browser_sign_in_registers_once_and_reads_who_signed_in(monkeypatch):
    stored: Dict[str, Any] = {}
    registered = []
    flows = []

    def jwt(claims):
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
        return f"h.{body.rstrip('=')}.s"

    class Flow:
        result = {
            "access_token": "opaque",
            "refresh_token": "r",
            "expires_in": 3600,
            "raw": {
                "id_token": jwt({"sub": "User_9", "email": "ada@example.com"}),
            },
        }

        def __init__(self, **kwargs):
            flows.append(kwargs)

        async def run(self):
            return self.result

    monkeypatch.setattr(provider_mod, "OAuthFlow", Flow)
    monkeypatch.setattr(
        provider_mod,
        "register_client_sync",
        lambda uri: registered.append(uri) or "client-9",
    )
    monkeypatch.setattr(provider_mod, "load_credential", lambda f, c: stored.get(f))
    monkeypatch.setattr(provider_mod, "save_credential", stored.__setitem__)
    monkeypatch.setattr(provider_mod, "remove_credential", lambda f: stored.pop(f))

    provider = ComposioProvider()
    for _ in range(2):
        identity, credential, message = asyncio.run(provider.run_login())
    assert identity == "user_9" and "ada@example.com" in message
    assert credential["client_id"] == "client-9"
    assert len(registered) == 1
    assert flows[0]["use_pkce"] and flows[0]["token_extra_params"] == {
        "resource": RESOURCE
    }

    Flow.result = {"error": "invalid_client"}
    identity, credential, message = asyncio.run(provider.run_login())
    assert credential is None and "invalid_client" in message
    assert not stored, "a registration that failed is dropped"


def test_stored_registration_needs_the_same_redirect(monkeypatch):
    old = ComposioRegistration(client_id="old", redirect_uri="http://localhost:1")
    monkeypatch.setattr(provider_mod, "load_credential", lambda f, c: old)
    monkeypatch.setattr(provider_mod, "save_credential", lambda f, c: None)
    monkeypatch.setattr(provider_mod, "register_client_sync", lambda uri: "new")
    assert provider_mod._client_id() == "new"


def test_metadata_offers_both_ways_in():
    meta = provider_metadata(ComposioProvider())
    assert meta["auth_type"] == "both"
    assert [f["key"] for f in meta["fields"]] == ["api_key"]
    assert meta["fields"][0]["password"] is True


# ── finding and running tools ────────────────────────────────────────────


def test_an_unknown_tool_name_does_not_lose_the_other_schemas(server):
    def answer(args):
        known = [s for s in args["tool_slugs"] if s == "X_GET"]
        return {
            "successful": False,
            "error": "Some tools were not found",
            "data": {
                "success": False,
                "tool_schemas": {
                    s: {"tool_slug": s, "input_schema": {"type": "object"}}
                    for s in known
                },
                "not_found": ["X_NOPE"],
                "suggestions": {"X_NOPE": ["X_GET", "X_LIST"]},
            },
        }

    server.overrides["COMPOSIO_GET_TOOL_SCHEMAS"] = answer
    client = make(server)
    assert client.get_tool_schemas(["x_get", "x_nope"])["result"] == {
        "X_GET": {"input_schema": {"type": "object"}},
        "not_found": {"X_NOPE": ["X_GET", "X_LIST"]},
    }
    assert client.get_tool_schemas(["x_nope"]) == {
        "error": "No tool X_NOPE, closest: X_GET, X_LIST"
    }


def big_tool(size: int) -> Dict[str, Any]:
    return {
        "toolkit": "X",
        "description": "Does it. " * 40,
        "hasFullSchema": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "title": "Title",
                    "description": "d" * size,
                    "examples": ["e" * size],
                }
            },
        },
    }


def test_a_large_search_keeps_the_best_schemas_and_stays_readable():
    results = [
        {"primary_tool_slugs": ["A_1", "A_2"], "related_tool_slugs": ["A_3"]},
        {"primary_tool_slugs": ["B_1"], "related_tool_slugs": ["A_1", "NO_SCHEMA"]},
    ]
    schemas = {s: big_tool(2500) for s in ("A_3", "A_2", "B_1", "A_1", "A_4", "A_5")}
    schemas["NO_SCHEMA"] = {"description": "Short.", "schemaRef": {"tool": "x"}}
    out = client_mod.fit_schemas({"results": results}, schemas)
    size = len(json.dumps(out, ensure_ascii=False))
    assert size <= client_mod.LOOKUP_SIZE
    # The first tool of each task leads, and every tool is still named.
    assert list(out["tools"])[:3] == ["A_1", "B_1", "A_2"]
    assert set(out["tools"]) | set(out["other_tools"]) == set(schemas)
    assert out["other_tools"]["NO_SCHEMA"] == "Short."
    assert "get_composio_tool_schemas" in out["note"]
    # Examples and titles go; an argument that is called "title" stays.
    title = out["tools"]["A_1"]["input_schema"]["properties"]["title"]
    assert title == {"type": "string", "description": "d" * 2500}

    # One huge tool does not keep the smaller ones out.
    schemas["A_1"] = big_tool(20_000)
    out = client_mod.fit_schemas({"results": results}, schemas)
    assert "A_1" in out["other_tools"] and "B_1" in out["tools"]


def test_a_small_search_keeps_everything():
    schemas = {"A_1": big_tool(100)}
    out = client_mod.fit_schemas({"results": []}, schemas)
    assert out["tools"]["A_1"]["input_schema"] == schemas["A_1"]["input_schema"]
    assert "other_tools" not in out and "note" not in out


def test_search_returns_tools_state_and_session(server):
    server.overrides["COMPOSIO_SEARCH_TOOLS"] = lambda args: {
        "successful": True,
        "data": {
            "results": [
                {"use_case": "q", "primary_tool_slugs": ["LINEAR_X"], "error": None}
            ],
            "tool_schemas": {
                "LINEAR_X": {
                    "toolkit": "linear",
                    "tool_slug": "LINEAR_X",
                    "description": "Makes one.",
                    "input_schema": {},
                }
            },
            "next_steps_guidance": ["Call COMPOSIO_MANAGE_CONNECTIONS"],
            "toolkit_connection_statuses": [
                {
                    "toolkit": "linear",
                    "has_active_connection": True,
                    "accounts": [{"id": "linear_red", "status": "ACTIVE"}],
                },
                {"toolkit": "notion", "has_active_connection": False, "accounts": []},
            ],
            "session": {"id": "trs_1", "instructions": "long text"},
            "time_info": {"current_time_utc": "now"},
        },
    }
    client = make(server)
    out = run_op(client, "search_composio_tools", tasks=["create a Linear issue"])
    assert out["status"] == "success"
    result = out["result"]
    assert result["session_id"] == "trs_1"
    assert result["connections"] == [
        {"app": "linear", "status": "connected", "accounts": [{"id": "linear_red"}]},
        {"app": "notion", "status": "not_connected"},
    ]
    assert result["results"] == [{"use_case": "q", "primary_tool_slugs": ["LINEAR_X"]}]
    assert result["tools"] == {"LINEAR_X": {"description": "Makes one."}}
    assert "other_tools" not in result and "next_steps_guidance" not in result
    assert "time_info" not in result
    assert client.remembered_apps() == ["linear"]
    args = server.calls[0][1]
    assert args == {
        "queries": [{"use_case": "create a Linear issue"}],
        "session": {"generate_id": True},
    }
    run_op(
        client,
        "search_composio_tools",
        tasks=["again"],
        session_id="trs_1",
        fresh=True,
        known_fields="team:Design",
    )
    assert server.calls[1][1] == {
        "queries": [{"use_case": "again", "known_fields": "team:Design"}],
        "session": {"id": "trs_1"},
        "search_strategy": "tool_search",
    }


def execute(*rows, **more):
    return lambda args: {
        "successful": not any(r.get("error") for r in rows),
        "data": {"results": list(rows), **more},
        "error": "some failed" if any(r.get("error") for r in rows) else None,
    }


def test_running_tools_reports_each_one(server):
    server.overrides["COMPOSIO_MULTI_EXECUTE_TOOL"] = execute(
        {
            "index": 0,
            "tool_slug": "GMAIL_SEND_EMAIL",
            "response": {"successful": True, "data": {"id": "m1"}},
        },
        {
            "index": 1,
            "tool_slug": "SLACK_SEND_MESSAGE",
            "response": {"successful": False, "error": "no such channel"},
        },
    )
    out = run_op(
        make(server),
        "run_composio_tools",
        tools=[
            {
                "tool": "gmail_send_email",
                "arguments": '{"to": "a@example.com"}',
                "app_account": "gmail_red",
            },
            {"tool": "SLACK_SEND_MESSAGE", "arguments": {"channel": "x"}},
        ],
        session_id="trs_1",
    )
    assert out["result"] == {
        "results": [
            {"tool": "GMAIL_SEND_EMAIL", "data": {"id": "m1"}},
            {"tool": "SLACK_SEND_MESSAGE", "error": "no such channel"},
        ],
        "failed": 1,
    }
    assert server.calls[0][1] == {
        "tools": [
            {
                "tool_slug": "GMAIL_SEND_EMAIL",
                "arguments": {"to": "a@example.com"},
                "account": "gmail_red",
            },
            {"tool_slug": "SLACK_SEND_MESSAGE", "arguments": {"channel": "x"}},
        ],
        "sync_response_to_workbench": False,
        "session_id": "trs_1",
    }


def test_running_tools_fails_when_all_of_them_fail(server):
    server.overrides["COMPOSIO_MULTI_EXECUTE_TOOL"] = execute(
        {"index": 0, "error": "No active connection for gmail"}
    )
    out = run_op(
        make(server), "run_composio_tools", tools=[{"tool": "GMAIL_SEND_EMAIL"}]
    )
    assert out["status"] == "error"
    assert out["message"] == "GMAIL_SEND_EMAIL: No active connection for gmail"


def test_large_results_keep_their_preview_and_file(server):
    server.overrides["COMPOSIO_MULTI_EXECUTE_TOOL"] = execute(
        {
            "index": 0,
            "tool_slug": "GMAIL_FETCH_EMAILS",
            "response": {"successful": True, "data_preview": {"messages": ["…"]}},
        },
        remote_file_info={"path": "/tmp/r.json"},
    )
    out = run_op(
        make(server),
        "run_composio_read_tools",
        tools=[{"tool": "GMAIL_FETCH_EMAILS", "arguments": {}}],
        save_to_workbench=True,
    )
    assert out["result"]["results"][0]["data"] == {"data_preview": {"messages": ["…"]}}
    assert out["result"]["remote_file_info"] == {"path": "/tmp/r.json"}
    assert server.calls[0][1]["sync_response_to_workbench"] is True


def test_writes_go_out_once_and_reads_repeat(server):
    call = {"tool": "GMAIL_SEND_EMAIL", "arguments": {}}
    client = make(server)
    server.queue = [httpx.Response(503), httpx.Response(503)]
    assert run_op(client, "run_composio_tools", tools=[call])["status"] == "error"
    assert len(server.calls) == 1

    server.queue = [httpx.ReadTimeout("slow")]
    out = run_op(client, "run_composio_tools", tools=[call])
    assert "may still have gone through" in out["message"]
    assert len(server.calls) == 2

    server.calls.clear()
    server.queue = [httpx.Response(503), httpx.Response(429)]
    read = {"tool": "GMAIL_FETCH_EMAILS", "arguments": {}}
    assert (
        run_op(client, "run_composio_read_tools", tools=[read])["status"] == "success"
    )
    assert len(server.calls) == 3


def test_read_operation_refuses_writes_before_anything_runs(server):
    out = run_op(
        make(server),
        "run_composio_read_tools",
        tools=[{"tool": "GMAIL_FETCH_EMAILS"}, {"tool": "GMAIL_SEND_EMAIL"}],
    )
    assert out["status"] == "error"
    assert "GMAIL_SEND_EMAIL" in out["message"]
    assert "GMAIL_FETCH_EMAILS" not in out["message"]
    assert not server.calls


@pytest.mark.parametrize(
    "tool, reads",
    [
        ("GMAIL_FETCH_EMAILS", True),
        ("LINEAR_GET_PROJECT_UPDATE", True),
        ("DOCUSIGN_GET_BULK_SEND_BATCH_STATUS", True),
        ("GOOGLE_SEARCH_CONSOLE_SUBMIT_SITEMAP", False),
        ("GOOGLECALENDAR_CALENDAR_LIST_DELETE", False),
        ("SENDLANE_LIST_DELETE", False),
        ("POSTHOG_LIST_OR_DELETE_PERSONS_WITH_OPTIONAL_FILTERS", False),
        ("GMAIL_SEND_EMAIL", False),
        ("GITHUB_STAR_A_GIST", False),
        ("", False),
    ],
)
def test_only_reads(server, tool, reads):
    assert only_reads(tool) is reads


def test_bad_tool_calls_are_explained(server):
    client = make(server)
    for tools, hint in (
        ([], "at least one"),
        ([{"arguments": {}}], "needs `tool`"),
        ([{"tool": "A_B", "arguments": "{oops"}], "must be an object"),
        ([{"tool": "A_B"}] * 51, "at most 50"),
    ):
        assert hint in run_op(client, "run_composio_tools", tools=tools)["message"]
    assert not server.calls


def test_sandbox_uses_the_argument_name_composio_declares(server, monkeypatch):
    client = make(server)
    run_op(client, "run_composio_python", code="print(1)", session_id="t")
    run_op(client, "run_composio_shell", command="ls")
    assert server.calls == [
        (
            "COMPOSIO_REMOTE_WORKBENCH",
            {"code_to_execute": "print(1)", "session_id": "t"},
        ),
        ("COMPOSIO_REMOTE_BASH_TOOL", {"command": "ls"}),
    ]


# ── app connections ──────────────────────────────────────────────────────


def test_connect_wait_rename_disconnect(server):
    client = make(server)
    out = run_op(client, "connect_composio_app", app="Google Sheets", nickname="work")
    link = out["result"]["link"]
    assert link == "https://connect.composio.dev/link/googlesheets_acct1"
    assert server.asked("add") == ["googlesheets"]

    waited = run_op(
        client, "wait_for_composio_app", app="googlesheets", timeout_seconds=0
    )
    assert waited["result"]["status"] == "waiting"
    server.finish_sign_in("googlesheets")
    waited = run_op(client, "wait_for_composio_app", app="googlesheets")
    assert waited["result"]["status"] == "connected"
    assert waited["result"]["accounts"][0]["name"] == "work"
    assert client.remembered_apps() == ["googlesheets"]

    again = run_op(client, "connect_composio_app", app="googlesheets")
    assert "already connected" in again["result"]["message"]
    assert "link" not in again["result"]
    assert server.asked("add") == ["googlesheets"], "no second sign-in was opened"

    renamed = run_op(
        client, "rename_composio_app_account", app="googlesheets", nickname="home"
    )
    assert renamed["result"]["accounts"][0]["name"] == "home"

    gone = run_op(client, "disconnect_composio_app", app="googlesheets")
    assert gone["result"]["removed"] == "googlesheets_acct1"
    assert gone["result"]["status"] == "not_connected"
    assert client.remembered_apps() == []


def test_a_second_account_is_waited_for(server):
    server.add("gmail", "gmail_old")
    client = make(server)
    out = run_op(client, "connect_composio_app", app="gmail", another_account=True)
    assert out["result"]["status"] == "waiting"
    state = client.sign_in_state("gmail")["result"]
    assert state["status"] == "waiting", "the first account is not the new one"
    server.finish_sign_in("gmail")
    state = client.sign_in_state("gmail")["result"]
    assert state["status"] == "connected" and len(state["accounts"]) == 2


def test_several_accounts_must_be_named(server):
    server.add("gmail", "gmail_a", alias="work")
    server.add("gmail", "gmail_b", current_user_info={"email": "me@example.com"})
    client = make(server)
    out = run_op(client, "disconnect_composio_app", app="gmail")
    assert out["status"] == "error"
    assert "gmail_a (work)" in out["message"]
    assert "gmail_b (me@example.com)" in out["message"]
    assert server.asked("remove") == []
    out = run_op(client, "disconnect_composio_app", app="gmail", app_account="WORK")
    assert out["result"]["removed"] == "gmail_a"


def test_a_removal_composio_did_not_make_is_an_error(server):
    server.add("gmail", "gmail_a")
    server.overrides["COMPOSIO_MANAGE_CONNECTIONS"] = lambda args: {
        "successful": True,
        "data": {"results": {"gmail": {"accounts": server.accounts["gmail"]}}},
    }
    out = run_op(make(server), "disconnect_composio_app", app="gmail")
    assert out["status"] == "error" and "still lists" in out["message"]


def test_link_must_be_composios_own(server):
    server.overrides["COMPOSIO_MANAGE_CONNECTIONS"] = lambda args: {
        "successful": True,
        "data": {
            "results": {
                "gmail": {
                    "status": "initiated",
                    "redirect_url": "https://composio.dev.evil.example/link/1",
                }
            }
        },
    }
    out = run_op(make(server), "connect_composio_app", app="gmail")
    assert out["status"] == "error" and "evil" not in out["message"]
    assert sign_in_link("https://connect.composio.dev/link/1")
    assert not sign_in_link("http://connect.composio.dev/link/1")
    assert not sign_in_link(None)


def test_apps_that_open_differently(server):
    client = make(server)
    free = next(a for a in catalog.apps() if not a.needs_sign_in)
    out = run_op(client, "connect_composio_app", app=free.slug)
    assert "no sign-in" in out["result"]["message"] and not server.calls

    own = next(a for a in catalog.apps() if a.needs_own_app)
    server.overrides["COMPOSIO_MANAGE_CONNECTIONS"] = lambda args: {
        "successful": True,
        "data": {
            "results": {
                own.slug: {"status": "failed", "error_message": "No connected account"}
                if args["toolkits"][0]["action"] == "list"
                else {"status": "failed", "error_message": "No auth config"}
            }
        },
    }
    message = run_op(client, "connect_composio_app", app=own.slug)["message"]
    assert "No auth config" in message and "your OAuth app" in message

    out = run_op(client, "connect_composio_app", app="linaer")
    assert "linear (Linear)" in out["message"]


def test_connection_states():
    def state(**entry):
        return app_connection("x", entry)["status"]

    assert state(accounts=[{"id": "1", "status": "ACTIVE"}]) == "connected"
    assert state(status="active") == "connected"
    assert state(accounts=[{"id": "1", "status": "EXPIRED"}]) == "expired"
    assert state(accounts=[{"id": "1", "status": "INITIATED"}]) == "not_connected"
    assert state(status="initiated", accounts=[]) == "not_connected"
    assert (
        state(status="failed", error_message="No connected accounts found")
        == "not_connected"
    )
    assert state(status="failed", error_message="Unknown toolkit") == "unknown"
    assert app_connection("x", None)["status"] == "unknown"


def test_connections_are_asked_in_batches_and_one_may_fail(server):
    slugs = [a.slug for a in catalog.apps() if a.needs_sign_in][:70]
    server.add(slugs[0], "a1")
    client = make(server)
    client.list_tools_sync()
    server.queue = []
    states = client.connections(slugs)["result"]
    assert list(states) == slugs
    assert sorted(len(a["toolkits"]) for _, a in server.calls) == [6, 32, 32]
    assert states[slugs[0]]["status"] == "connected"

    refused = {"successful": False, "error": "try later"}
    server.overrides["COMPOSIO_MANAGE_CONNECTIONS"] = lambda args: (
        refused
        if args["toolkits"][0]["name"] == slugs[32]
        else {"successful": True, "data": {"results": {slugs[0]: {"accounts": []}}}}
    )
    states = client.connections(slugs[:40])["result"]
    assert states[slugs[33]]["error"] == "try later"
    assert states[slugs[0]]["status"] == "not_connected"

    server.overrides["COMPOSIO_MANAGE_CONNECTIONS"] = lambda args: refused
    assert client.connections(slugs[:40])["error"] == "try later"


def test_an_unread_state_does_not_forget_an_app(server):
    server.saved[client_mod.APPS_FILE] = ComposioApps(
        connected={"user_2abc": ["gmail"]}
    )
    client = make(server)
    client._remember({"gmail": app_connection("gmail", None)})
    assert client.remembered_apps() == ["gmail"]
    client._remember({"gmail": app_connection("gmail", {"accounts": []})})
    assert client.remembered_apps() == []


def test_list_connections_covers_remembered_and_common_apps(server):
    rare = catalog.apps()[-1].slug
    server.saved[client_mod.APPS_FILE] = ComposioApps(connected={"user_2abc": [rare]})
    server.add(rare, "r1")
    server.add("notion", "n1", status="EXPIRED")
    out = run_op(make(server), "list_composio_connections")["result"]
    assert {(a["app"], a["status"]) for a in out["apps"]} == {
        (rare, "connected"),
        ("notion", "expired"),
    }
    named = run_op(make(server), "list_composio_connections", apps=["Linear"])
    assert named["result"] == [{"app": "linear", "status": "not_connected"}]


def test_two_threads_share_one_client(server):
    client = make(server)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(client.connections(["gmail"])))
        for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 8 and all(r.get("ok") for r in results)
    assert server.opened == 1


# ── reading answers ──────────────────────────────────────────────────────


def test_answers():
    def text(value):
        return {"content": [{"type": "text", "text": value}]}

    assert read_answer(text('{"successful": true, "data": {"a": 1}}')) == {
        "ok": True,
        "result": {"a": 1},
    }
    assert read_answer(text('{"successful": false, "error": {"message": "bad"}}')) == {
        "error": "bad"
    }
    assert read_answer(text("plain"))["result"] == "plain"
    assert read_answer({**text("broken"), "isError": True}) == {"error": "broken"}
    assert parse_rpc_body("application/json", "<html>", 1) is None
    assert parse_rpc_body("application/json", '{"id": 2, "result": {}}', 1) is None
    assert who_signed_in({"id_token": "junk"}) == {
        "user_id": "",
        "email": "",
        "name": "",
    }


# ── catalog ──────────────────────────────────────────────────────────────

ROWS = """
| Toolkit | Slug | Tools | Triggers | Auth | Managed App |
|---|---|---|---|---|---|
| [Linear](/toolkits/linear.md) | `LINEAR` | 48 | 12 | OAUTH2, API_KEY | Yes |
| [Ex\\_a](/toolkits/exa.md) | `EXA` | 7 | 0 | API_KEY | — |
| [Bad](/toolkits/bad.md) | `../BAD` | 7 | 0 | API_KEY | No |
"""


def test_a_refresh_keeps_the_most_used_apps_first(monkeypatch):
    """Composio's table is alphabetical."""
    fresh = Catalog()
    fresh._use([App("gmail", "Gmail", "mail"), App("slack", "Slack", "chat")])
    rows = "\n".join(
        f"| [{name}](/toolkits/{slug}.md) | `{slug.upper()}` | 3 | 0 | API_KEY | — |"
        for slug, name in (("abc", "Abc"), ("gmail", "Gmail"), ("slack", "Slack"))
    )
    monkeypatch.setattr(
        catalog_mod.httpx,
        "get",
        lambda url, **kw: httpx.Response(
            200, text=rows, request=httpx.Request("GET", url)
        ),
    )
    fresh._refresh()
    assert [a.slug for a in fresh._apps] == ["gmail", "slack", "abc"]
    assert fresh.get("slack").category == "chat" and fresh.get("slack").tools == 3


def test_catalog_file_is_complete():
    apps = catalog.apps()
    assert len(apps) > 2000 and len({a.slug for a in apps}) == len(apps)
    gmail = catalog.get("GMAIL")
    assert gmail.managed and sign_in_kind(gmail) == "browser"
    assert {sign_in_kind(a) for a in apps} == {"none", "browser", "own_app", "key"}


def test_catalog_table():
    apps = parse_table(ROWS, {"linear": "project management"})
    assert apps == [
        App(
            "linear",
            "Linear",
            "project management",
            ("API_KEY", "OAUTH2"),
            True,
            48,
            12,
        ),
        App("exa", "Ex_a", "", ("API_KEY",), False, 7),
    ]


def test_catalog_search(monkeypatch):
    monkeypatch.setattr(catalog, "_checked_at", 1e12)
    assert catalog.search("line")[0].slug == "line"
    assert catalog.search("google sheets")[0].slug == "googlesheets"
    assert catalog.search("mail")[0].slug == "gmail"
    assert catalog.find("Google Sheets").slug == "googlesheets"
    assert catalog.find("") is None
    assert catalog.search("zzzzqqq") == []


def test_catalog_refresh_keeps_a_good_list(monkeypatch):
    fresh = Catalog()
    fresh._checked_at = 1e12
    count = len(fresh.apps())

    def page(text):
        request = httpx.Request("GET", catalog_mod.TABLE_URL)
        monkeypatch.setattr(
            catalog_mod.httpx,
            "get",
            lambda *a, **k: httpx.Response(200, text=text, request=request),
        )

    page(ROWS)
    fresh._refresh()
    assert len(fresh.apps()) == count, "a page that lost its table is ignored"
    many = "\n".join(
        f"| [App {n}](/toolkits/a{n}.md) | `A{n}` | 1 | 0 | API_KEY | No |"
        for n in range(count)
    )
    page(many)
    fresh._refresh()
    assert fresh.get("a5").name == "App 5" and fresh.get("gmail") is None


# ── the settings page's backend ──────────────────────────────────────────


@pytest.fixture
def system(server, tmp_path):
    system = IntegrationSystem(
        store=FileCredentialStore(root=tmp_path), providers=[ComposioProvider()]
    )
    system.store_credential("composio", "user_2abc", dict(CRED))
    return system


def ask(system, action, **data):
    answer, note = asyncio.run(
        control_apps(system, {"request_id": "r1", "action": action, **data})
    )
    assert answer["request_id"] == "r1" and answer["action"] == action
    json.dumps(answer)
    return answer, note


def test_settings_connects_and_disconnects_an_app(server, system):
    listing, _ = ask(system, "catalog", account="user_2abc")
    assert listing["success"] and listing["remembered"] == []
    assert listing["apps"][0][:2] == ["gmail", "Gmail"]
    assert "composio" not in [row[0] for row in listing["apps"]]

    opened, note = ask(system, "connect", app="linear")
    assert opened["link"].startswith("https://connect.composio.dev/link/")
    assert note == ""
    waiting, note = ask(system, "sign_in_state", app="linear")
    assert waiting["connection"]["status"] == "waiting" and note == ""

    server.finish_sign_in("linear")
    done, note = ask(system, "sign_in_state", app="linear")
    assert done["connection"]["status"] == "connected"
    assert "connected the app 'linear'" in note

    account = done["connection"]["accounts"][0]["id"]
    named, _ = ask(system, "rename", app="linear", app_account=account, nickname="hq")
    assert named["connection"]["accounts"][0]["name"] == "hq"
    states, _ = ask(system, "status", apps=["linear", "notion"])
    assert [c["status"] for c in states["connections"]] == [
        "connected",
        "not_connected",
    ]
    gone, note = ask(system, "disconnect", app="linear", app_account=account)
    assert gone["connection"]["status"] == "not_connected"
    assert "disconnected" in note


def test_settings_answers_every_failure(server, system):
    for data, hint in (
        ({"action": "format_disk"}, "Unknown action"),
        ({"action": "catalog", "account": "nobody"}, "nobody"),
        ({"action": "disconnect", "app": "linear"}, "no connected account"),
    ):
        action = data.pop("action")
        answer, note = ask(system, action, **data)
        assert not answer["success"] and hint in answer["error"] and note == ""
    answer, _ = ask(None, "catalog")
    assert answer["error"] == "Connect Composio first."


def test_the_settings_page_is_answered_over_its_own_socket(server, system):
    """Through the browser adapter: the page that asked gets the answer, and
    the agent hears of a new app."""
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    adapter = BrowserAdapter.__new__(BrowserAdapter)
    sent, told, page = [], [], object()

    async def send_to(ws, message):
        sent.append((ws, message))

    adapter._system_for = lambda name: system if name == "composio" else None
    adapter._send_to = send_to
    adapter._notify_agent_integration_event = told.append

    def say(action, **data):
        message = {"type": "composio_apps", "request_id": "r7", "action": action}
        asyncio.run(adapter._handle_ws_message({**message, **data}, page))
        ws, reply = sent.pop()
        assert ws is page and reply["type"] == "composio_apps_result"
        assert reply["data"]["request_id"] == "r7" and reply["data"]["success"]
        return reply["data"]

    assert say("connect", app="linear")["link"] and told == []
    server.finish_sign_in("linear")
    assert say("sign_in_state", app="linear")["connection"]["status"] == "connected"
    assert len(told) == 1 and "linear" in told[0]


def test_settings_never_returns_a_credential(server, system):
    for action in ("catalog", "status"):
        text = json.dumps(ask(system, action, apps=["gmail"])[0])
        assert CRED["access_token"] not in text and CRED["refresh_token"] not in text


def test_settings_says_when_composio_itself_must_sign_in_again(server, system):
    assert ask(system, "status", apps=["gmail"])[0]["success"]
    server.queue = [httpx.Response(400, text="bad request")]
    assert ask(system, "status", apps=["gmail"])[0]["signed_out"] is False

    server.tokens.clear()
    answer, _ = ask(system, "status", apps=["gmail"])
    assert not answer["success"] and answer["signed_out"] is True
