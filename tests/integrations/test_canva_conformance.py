"""Canva provider conformance + client and connect tests.

No network: Canva's hosted MCP server is faked at the client's transport (a
small JSON-RPC server answering initialize, tools/list and tools/call, plus
the single-use upload URL and file downloads). What is real: session setup,
token refresh on a 401, SSE framing, no-retry on writes, argument fitting
against the live tool schemas, picking between Canva's two tool
generations, job polling with continuation tokens, the upload, export and
editing flows, edit links, inline media handling, and the sign-in flow.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import pytest

import craftos_integrations.providers.canva.client as client_mod
import craftos_integrations.providers.canva.provider as provider_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.canva import CanvaProvider
from craftos_integrations.providers.canva.client import (
    MCP_URL,
    RESOURCE,
    SCOPES,
    TOKEN_URL,
    CanvaClient,
    CanvaRegistration,
    design_id_from,
    export_format,
    file_urls,
    fit_arguments,
    identity_from_account,
    parse_rpc_body,
    shape_tool_result,
    with_edit_links,
)

from .conformance import ProviderConformance

CRED = {
    "access_token": "cv-access",
    "refresh_token": "cv-refresh",
    "token_expiry": 9999999999.0,
    "client_id": "client-123",
    "user_id": "UAF_AbC",
    "name": "Ada Lovelace",
    "team_id": "TAF_1",
}
UPLOAD_URL = "https://www.canva.com/_blob/upload/ingress/upload/file/agent-tool?_sat=x"


def run(coro):
    return asyncio.run(coro)


def schema(*props: str, required: Tuple[str, ...] = (), **typed: Any) -> Dict[str, Any]:
    properties = {p: {"type": "string"} for p in props}
    properties.update(typed)
    properties["user_intent"] = {"type": "string"}
    return {"type": "object", "properties": properties, "required": list(required)}


OBJ = {"type": "object"}
ARR = {"type": "array"}

# Canva's newer tool generation (shaped like its live tool list).
NEW_TOOLS: Dict[str, Dict[str, Any]] = {
    "comment-on-design": schema(
        "design_id", "message_plaintext", required=("design_id", "message_plaintext")
    ),
    "copy-design": schema("design_id", required=("design_id",), page_numbers=ARR),
    "create-brand-template-draft": schema(
        "brand_template_id", required=("brand_template_id",)
    ),
    "create-design": schema(
        "brief",
        "format",
        "brand_kit_id",
        required=("brief",),
        outline=OBJ,
        references=ARR,
    ),
    "create-design-from-brand-template": schema(
        "brand_template_id", required=("brand_template_id",), page_numbers=ARR
    ),
    "create-folder": schema(
        "name", "parent_folder_id", required=("name", "parent_folder_id")
    ),
    "create-upload-url": schema(),
    "edit-design": schema(
        "transaction_id",
        "finalize",
        required=("transaction_id",),
        operations=ARR,
        page_index={"type": "integer"},
        is_editable={"type": "boolean"},
        is_responsive={"type": "boolean"},
        is_empty={"type": "boolean"},
    ),
    "export-design": schema("design_id", required=("design_id", "format"), format=OBJ),
    "generate-image": schema(
        "prompt", "aspectRatio", required=("prompt",), imageReferences=ARR
    ),
    "get-assets": schema(required=("asset_ids",), asset_ids=ARR),
    "get-brand-template-dataset": schema("template_id", required=("template_id",)),
    "get-create-design-async-job": schema(
        "job_id", "continuation_token", required=("job_id", "continuation_token")
    ),
    "get-design-dataset": schema("design_id", required=("design_id",)),
    "get-design-pages": schema(
        "design_id",
        required=("design_id",),
        limit={"type": "integer"},
        offset={"type": "integer"},
    ),
    "get-export-formats": schema("design_id", required=("design_id",)),
    "get-generate-image-job": schema("jobId", required=("jobId",)),
    "get-logged-in-account-details": schema(),
    "get-separate-image-layers-job": schema(
        "job_id", "continuation_token", required=("job_id", "continuation_token")
    ),
    "help": schema("prompt", required=("prompt",)),
    "import-design-from-url": schema(
        "url", "name", "intended_design_type", required=("url", "name")
    ),
    "list-brand-kits": schema(
        "continuation",
        limit={"type": "integer"},
        resolve_icon_thumbnails={"type": "boolean"},
    ),
    "list-comments": schema(
        "design_id", "continuation", required=("design_id",), limit={"type": "integer"}
    ),
    "list-folder-items": schema(
        "folder_id",
        "sort_by",
        "continuation",
        required=("folder_id",),
        item_types=ARR,
    ),
    "list-replies": schema(
        "design_id",
        "comment_id",
        "continuation",
        required=("design_id", "comment_id"),
        limit={"type": "integer"},
    ),
    "merge-designs": schema(
        "type", "title", "design_id", required=("type", "operations"), operations=ARR
    ),
    "move-item-to-folder": schema(
        "item_id", "to_folder_id", required=("item_id", "to_folder_id")
    ),
    "publish-brand-template": schema("design_id", required=("design_id",)),
    "read-design": schema(
        "design_id",
        "transaction_id",
        required=("design_id",),
        open_transaction={"type": "boolean"},
        filter={
            "type": "object",
            "properties": {"fields": ARR, "pages": ARR},
        },
    ),
    "remove-background": schema("sourceMedia", required=("sourceMedia",)),
    "reply-to-comment": schema(
        "design_id",
        "comment_id",
        "message_plaintext",
        required=("design_id", "comment_id", "message_plaintext"),
    ),
    "resize-design": schema(
        "design_id", required=("design_id", "design_type"), design_type=OBJ
    ),
    "resolve-shortlink": schema("shortlink_id", required=("shortlink_id",)),
    "search-brand-templates": schema(
        "query",
        "dataset",
        "brand_kit_id",
        "continuation",
        limit={"type": "integer"},
        design_types=ARR,
    ),
    "search-designs": schema(
        "query",
        "sort_by",
        "ownership",
        "continuation",
        limit={"type": "integer"},
        design_types=ARR,
    ),
    "search-folders": schema(
        "query", "ownership", "continuation", limit={"type": "integer"}
    ),
    "separate-image-layers": schema("asset_id", "title", required=("asset_id",)),
    "upload-asset-from-url": schema("url", "name", required=("url", "name")),
    "autofill-design": schema(
        "brand_template_id",
        "design_id",
        "title",
        required=("data",),
        data=OBJ,
        update_in_place={"type": "boolean"},
    ),
}

# Canva's older tool generation (what differs from the newer one).
LEGACY_TOOLS: Dict[str, Dict[str, Any]] = {
    "generate-design": schema(
        "query",
        "design_type",
        "length",
        "brand_kit_id",
        required=("query", "design_type"),
        asset_ids=ARR,
        verbatim={"type": "boolean"},
    ),
    "create-design-from-candidate": schema(
        "job_id", "candidate_id", required=("job_id", "candidate_id")
    ),
    "get-design": schema("design_id", required=("design_id",)),
    "get-design-content": schema("design_id", required=("design_id",), pages=ARR),
    "start-editing-transaction": schema("design_id", required=("design_id",)),
    "perform-editing-operations": schema(
        "transaction_id",
        required=("transaction_id", "page_index", "operations"),
        page_index={"type": "integer"},
        operations=ARR,
    ),
    "commit-editing-transaction": schema(
        "transaction_id", required=("transaction_id",)
    ),
    "cancel-editing-transaction": schema(
        "transaction_id", required=("transaction_id",)
    ),
    "get-design-thumbnail": schema(
        "transaction_id", required=("transaction_id",), page_index={"type": "integer"}
    ),
}
ALL_TOOLS = {**NEW_TOOLS, **LEGACY_TOOLS}


def legacy_tools() -> Dict[str, Dict[str, Any]]:
    tools = {
        k: v
        for k, v in NEW_TOOLS.items()
        if k not in ("create-design", "read-design", "edit-design")
    }
    tools.update(LEGACY_TOOLS)
    return tools


class FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, headers=None, text=None):
        self.status_code = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.text = (
            text if text is not None else (json.dumps(body) if body is not None else "")
        )
        self.headers.setdefault("content-type", "application/json")

    def json(self):
        return json.loads(self.text)


def tool_result(
    payload: Any, extra: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload)}] + (extra or []),
        "structuredContent": payload,
    }


def tool_error(text: str) -> Dict[str, Any]:
    return {"isError": True, "content": [{"type": "text", "text": text}]}


class FakeCanva:
    """Canva's hosted MCP server: one JSON-RPC endpoint plus upload URLs."""

    def __init__(self):
        self.handlers: Dict[str, Callable[[Dict], Any]] = {}
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.methods: List[str] = []
        self.uploads: List[Tuple[str, Dict[str, str], bytes]] = []
        self.initialize_status: List[int] = []
        self.call_status: List[int] = []
        self.token_posts: List[Dict[str, Any]] = []
        self.tokens_seen: List[str] = []
        self.tools = dict(NEW_TOOLS)

    def post(self, url, json=None, data=None, headers=None, content=None, timeout=None):
        headers = headers or {}
        if url == TOKEN_URL:
            self.token_posts.append(dict(data or {}))
            return FakeResponse(
                200,
                {
                    "access_token": "cv-fresh",
                    "refresh_token": "cv-refresh-2",
                    "expires_in": 3600,
                },
            )
        if url == UPLOAD_URL:
            body = content.read() if hasattr(content, "read") else content
            self.uploads.append((url, dict(headers), body))
            return FakeResponse(200, {"mediaId": "MUP1"})
        assert url == MCP_URL
        self.tokens_seen.append(headers.get("Authorization", ""))
        method = json.get("method")
        self.methods.append(method)
        rid = json.get("id")
        if method == "initialize":
            status = self.initialize_status.pop(0) if self.initialize_status else 200
            if status != 200:
                return FakeResponse(status, {"error": "unauthorized"})
            return FakeResponse(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": rid,
                    "result": {"protocolVersion": "2025-06-18"},
                },
                headers={"Mcp-Session-Id": "session-1"},
            )
        if method == "notifications/initialized":
            return FakeResponse(202, None)
        if method == "tools/list":
            tools = [
                {"name": n, "description": f"{n} tool", "inputSchema": s}
                for n, s in self.tools.items()
            ]
            return FakeResponse(
                200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}
            )
        assert method == "tools/call"
        name = json["params"]["name"]
        args = json["params"]["arguments"]
        self.calls.append((name, args))
        if self.call_status:
            status = self.call_status.pop(0)
            if status != 200:
                return FakeResponse(status, {"error": "server"})
        handler = self.handlers.get(name)
        result = handler(args) if handler else tool_result({"ok": True})
        return FakeResponse(200, {"jsonrpc": "2.0", "id": rid, "result": result})

    def calls_to(self, name: str) -> List[Dict[str, Any]]:
        return [args for n, args in self.calls if n == name]


class FakeStream:
    """httpx.stream stand-in serving a few known URLs."""

    files = {
        "https://export-download.canva.com/a/deck.pdf": ("application/pdf", b"%PDF-1"),
        "https://media.canva.com/img/out.png": ("image/png", b"\x89PNG"),
        "https://www.canva.com/page": ("text/html", b"<html></html>"),
    }

    def __init__(self, method, url, timeout=None, follow_redirects=False):
        self.url = url

    def __enter__(self):
        ctype, body = self.files.get(self.url, ("text/plain", b""))
        self.status_code = 200 if self.url in self.files else 404
        self.headers = {"content-type": ctype}
        self._body = body
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        yield self._body


@pytest.fixture
def server(monkeypatch):
    fake = FakeCanva()
    monkeypatch.setattr(client_mod.httpx, "post", fake.post)
    monkeypatch.setattr(client_mod.httpx, "stream", FakeStream)
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(client_mod.asyncio, "sleep", no_sleep)
    return fake


def make_client(
    cred: Optional[Dict[str, Any]] = None, persisted: Optional[List] = None
):
    client = CanvaClient()
    sink = persisted if persisted is not None else []
    client.bind_credential(dict(cred or CRED), sink.append)
    return client


class TestCanvaConformance(ProviderConformance):
    provider = CanvaProvider()
    credential_fixtures = [CRED, {"user_id": " ABC "}, {}]


# ── identity and connect UI ─────────────────────────────────────────────


def _jwt(claims: Dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"h.{body}.s"


def test_identity_and_default_alias():
    provider = CanvaProvider()
    assert provider.identity_of(CRED) == "uaf_abc"
    assert provider.identity_of({}) is None
    assert provider.identity_of(None) is None
    assert provider.default_alias(CRED) == "Ada Lovelace"
    assert provider.default_alias({}) is None


def test_identity_comes_from_the_account_tool_then_the_token():
    who = identity_from_account({"id": "UAF9", "name": "Ada", "team_id": "T1"})
    assert who == {"user_id": "UAF9", "name": "Ada", "team_id": "T1"}
    assert identity_from_account(None, _jwt({"sub": "UAF7"}))["user_id"] == "UAF7"
    assert identity_from_account(None, "opaque")["user_id"] == ""


def test_connect_ui_is_one_click_sign_in():
    meta = provider_metadata(CanvaProvider())
    assert meta["auth_type"] == "oauth"
    assert meta["fields"] == []
    assert meta["supports_listening"] is False
    assert any("pro" in step.lower() for step in meta["connect_help"])


def test_operation_inputs_match_client_signatures():
    client = make_client()
    ops = CanvaProvider().operations()
    assert 30 <= len(ops) <= 75
    for op in ops:
        method = inspect.getclosurevars(op.fn).nonlocals.get("method")
        assert method, op.name
        signature = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(signature), op.name
        required = {k for k, v in op.input_schema.items() if v.get("required")}
        no_default = {
            n for n, p in signature.items() if p.default is inspect.Parameter.empty
        }
        assert no_default <= required, op.name
    umbrella = [op for op in ops if "canva" in op.tags]
    assert 15 <= len(umbrella) <= 25


def test_every_tool_the_client_calls_is_a_canva_tool():
    """Each tool name the client sends is one Canva's server lists."""
    source = inspect.getsource(client_mod)
    called = set(re.findall(r'self\.tool\(\s*"([a-z-]+)"', source))
    for group in re.findall(r"self\._choose\(([^)]*)\)", source):
        called |= set(re.findall(r'"([a-z-]+)"', group))
    called |= set(client_mod.JOB_POLLERS.values())
    called |= {"commit-editing-transaction", "cancel-editing-transaction"}
    assert len(called) >= 40
    assert called <= set(ALL_TOOLS), called - set(ALL_TOOLS)


# ── sign-in ─────────────────────────────────────────────────────────────


class FakeFlow:
    instances: List["FakeFlow"] = []
    result: Dict[str, Any] = {}

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        FakeFlow.instances.append(self)

    async def run(self):
        return dict(FakeFlow.result)


@pytest.fixture
def login_env(monkeypatch, server):
    store: Dict[str, Any] = {}
    removed: List[str] = []
    registrations: List[str] = []
    FakeFlow.instances = []
    monkeypatch.setattr(provider_mod, "OAuthFlow", FakeFlow)
    monkeypatch.setattr(provider_mod, "load_credential", lambda f, cls: store.get(f))
    monkeypatch.setattr(
        provider_mod, "save_credential", lambda f, v: store.__setitem__(f, v)
    )
    monkeypatch.setattr(
        provider_mod,
        "remove_credential",
        lambda f: (removed.append(f), store.pop(f, None)),
    )

    def register(redirect_uri):
        registrations.append(redirect_uri)
        return {"client_id": f"client-{len(registrations)}"}

    monkeypatch.setattr(provider_mod, "register_client_sync", register)
    server.handlers["get-logged-in-account-details"] = lambda a: tool_result(
        {"id": "UAF_777", "name": "Ada", "team_id": "TAF_9"}
    )
    return store, removed, registrations


def test_sign_in_registers_once_uses_pkce_and_names_the_account(login_env, server):
    store, removed, registrations = login_env
    FakeFlow.result = {
        "access_token": "tok",
        "refresh_token": "ref",
        "expires_in": 3600,
    }
    provider = CanvaProvider()
    identity, cred, message = run(provider.run_login())
    assert identity == "uaf_777"
    assert cred["client_id"] == "client-1" and cred["refresh_token"] == "ref"
    assert cred["name"] == "Ada" and cred["team_id"] == "TAF_9"
    assert cred["token_expiry"] > 0
    assert "Ada" in message
    flow = FakeFlow.instances[0].kwargs
    assert flow["use_pkce"] is True
    assert flow["client_id_literal"] == "client-1"
    assert flow["extra_auth_params"] == {"resource": RESOURCE}
    assert flow["token_extra_params"] == {"resource": RESOURCE}
    assert set(flow["scopes"].split()) == set(SCOPES.split())
    assert {"design:content:write", "brandtemplate:content:write"} <= set(
        SCOPES.split()
    )
    assert server.tokens_seen[-1] == "Bearer tok"
    run(provider.run_login())
    assert len(registrations) == 1
    assert isinstance(store[client_mod.REGISTRATION_FILE], CanvaRegistration)


def test_failed_sign_in_drops_the_registration(login_env):
    store, removed, registrations = login_env
    FakeFlow.result = {"error": "invalid_client"}
    identity, cred, message = run(CanvaProvider().run_login())
    assert cred is None and "invalid_client" in message
    assert removed == [client_mod.REGISTRATION_FILE]


# ── transport ───────────────────────────────────────────────────────────


def test_session_opens_once_and_reuses_session_id(server):
    client = make_client()
    run(client.get_account())
    run(client.list_brand_kits())
    assert server.methods.count("initialize") == 1
    assert server.methods.count("tools/list") == 1


def test_401_on_session_refreshes_once_and_retries(server):
    persisted: List[Dict[str, Any]] = []
    client = make_client(persisted=persisted)
    server.initialize_status = [401]
    res = run(client.get_account())
    assert res["ok"] is True
    assert server.token_posts[0]["grant_type"] == "refresh_token"
    assert server.token_posts[0]["client_id"] == "client-123"
    assert server.token_posts[0]["resource"] == RESOURCE
    assert persisted[-1]["access_token"] == "cv-fresh"
    assert persisted[-1]["refresh_token"] == "cv-refresh-2"
    assert server.tokens_seen[-1] == "Bearer cv-fresh"


def test_expired_token_refreshes_before_the_call(server):
    client = make_client({**CRED, "token_expiry": 1.0})
    run(client.get_account())
    assert len(server.token_posts) == 1
    assert server.tokens_seen[0] == "Bearer cv-fresh"


def test_a_dead_sign_in_stops_after_one_refresh(server, monkeypatch):
    def refused(url, json=None, data=None, headers=None, **kw):
        if url == TOKEN_URL:
            server.token_posts.append(dict(data or {}))
            return FakeResponse(400, {"error": "invalid_grant"})
        server.methods.append(json.get("method"))
        return FakeResponse(401, {"error": "invalid_token"})

    monkeypatch.setattr(client_mod.httpx, "post", refused)
    client = make_client()
    res = run(client.search_designs("deck"))
    assert "Reconnect Canva" in res["error"]
    assert len(server.token_posts) == 1
    res = run(client.create_design("A poster"))
    assert "Reconnect Canva" in res["error"]


def test_reads_retry_server_errors_but_writes_go_out_once(server):
    client = make_client()
    run(client.get_account())  # open the session and read the list
    server.call_status = [503]
    assert run(client.search_designs())["ok"] is True
    assert len(server.calls_to("search-designs")) == 2
    server.call_status = [503]
    res = run(client.comment_on_design("DAF1", "Looks good"))
    assert "error" in res
    assert len(server.calls_to("comment-on-design")) == 1


def test_a_timed_out_write_points_at_the_designs(server, monkeypatch):
    client = make_client()
    run(client.get_account())

    def slow(*a, **kw):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(client, "_post_sync", slow)
    res = run(client.copy_design("DAF1"))
    assert "search_canva_designs" in res["error"]


def test_sse_response_is_parsed():
    body = 'event: message\ndata: {"jsonrpc":"2.0","id":7,"result":{"x":1}}\n\n'
    assert parse_rpc_body("text/event-stream", body, 7)["result"] == {"x": 1}
    assert parse_rpc_body("application/json", '{"jsonrpc":"2.0","id":8,"result":{}}', 8)
    assert parse_rpc_body("application/json", "not json", 1) is None


# ── results and arguments ───────────────────────────────────────────────


def test_tool_result_shapes_and_inline_media():
    env, media = shape_tool_result(tool_result({"a": 1}))
    assert env == {"ok": True, "result": {"a": 1}} and media == []
    png = base64.b64encode(b"\x89PNG").decode()
    env, media = shape_tool_result(
        {
            "content": [
                {"type": "text", "text": '{"jobId": "j"}'},
                {"type": "image", "data": png, "mimeType": "image/png"},
            ]
        }
    )
    assert env["result"] == {"jobId": "j"}
    assert media == [("image/png", b"\x89PNG")]
    assert png not in json.dumps(env)
    env, _ = shape_tool_result(tool_error("license_required: upgrade at canva.com/pro"))
    assert env["error"].startswith("license_required")


def test_fit_arguments_and_user_intent(server):
    assert fit_arguments(schema("a"), {"a": 1, "b": 2}) == ({"a": 1}, ["b"])
    assert fit_arguments(None, {"b": 2}) == ({"b": 2}, [])
    client = make_client()
    run(client.search_designs("deck", limit=5))
    args = server.calls_to("search-designs")[0]
    assert args["query"] == "deck" and args["sort_by"] == "relevance"
    assert args["limit"] == 5 and "deck" in args["user_intent"]


def test_missing_tool_and_failed_call_list_accepted_arguments(server):
    server.tools.pop("help")
    client = make_client()
    res = run(client.ask_help("How do I add a QR code?"))
    assert "does not offer" in res["error"]
    server.handlers["create-folder"] = lambda a: tool_error("parent folder not found")
    res = run(client.create_folder("Launch", "FAFnope"))
    assert res["error"] == "parent folder not found"
    assert "parent_folder_id" in res["details"]["accepted_arguments"]
    assert "user_intent" not in res["details"]["accepted_arguments"]


def test_edit_links_for_designs_only():
    result = with_edit_links(
        {
            "items": [
                {"design_id": "DAF1", "title": "Deck"},
                {"id": "DAF2", "title": "Post", "urls": {"edit_url": "https://x/edit"}},
                {"id": "MAF3", "title": "Photo"},
            ]
        }
    )
    items = result["items"]
    assert items[0]["edit_url"] == "https://www.canva.com/design/DAF1/edit"
    assert "edit_url" not in items[1]
    assert "edit_url" not in items[2]


def test_helpers():
    assert design_id_from("https://www.canva.com/design/DAGx_1/abc/edit") == "DAGx_1"
    assert design_id_from(" DAF9 ") == "DAF9"
    assert export_format("JPEG", pages=[1], quality=90) == {
        "type": "jpg",
        "pages": [1],
        "quality": 90,
    }
    assert file_urls(
        {
            "a": "https://www.canva.com/design/D/edit",
            "b": "https://media.canva.com/x.png",
        }
    ) == ["https://media.canva.com/x.png"]


# ── designs ─────────────────────────────────────────────────────────────


def _design_job(server, finals: List[Dict[str, Any]]):
    server.handlers["create-design"] = lambda a: tool_result(
        {
            "job_id": "job-1",
            "status": "pending",
            "continuation_token": "t1",
            "polling_policy": {"wait_seconds": 15},
        }
    )
    queue = list(finals)
    server.handlers["get-create-design-async-job"] = lambda a: tool_result(queue.pop(0))


def test_create_design_waits_with_the_latest_token(server):
    _design_job(
        server,
        [
            {
                "job_id": "job-1",
                "status": "in_progress",
                "continuation_token": "t2",
                "polling_policy": {"wait_seconds": 5, "instructions": "Wait"},
            },
            {
                "job_id": "job-1",
                "status": "completed",
                "design": {
                    "id": "DAF1",
                    "title": "Summer sale",
                    "url": "https://www.canva.com/d/x",
                },
            },
        ],
    )
    client = make_client()
    res = run(
        client.create_design("Instagram post for our summer sale", brand_kit_id="BK1")
    )
    assert res["ok"] is True
    view = res["result"]
    assert view["status"] == "completed"
    assert view["design"]["edit_url"] == "https://www.canva.com/design/DAF1/edit"
    sent = server.calls_to("create-design")[0]
    assert sent["brief"].startswith("Instagram") and sent["brand_kit_id"] == "BK1"
    polls = server.calls_to("get-create-design-async-job")
    assert [p["continuation_token"] for p in polls] == ["t1", "t2"]


def test_create_design_without_wait_and_check_job_later(server):
    _design_job(
        server,
        [
            {
                "job_id": "job-1",
                "status": "completed",
                "design": {"id": "DAF1", "title": "T"},
            }
        ],
    )
    client = make_client()
    res = run(client.create_design("A flyer", wait=False))
    assert res["result"]["status"] == "pending"
    assert res["result"]["continuation_token"] == "t1"
    assert server.calls_to("get-create-design-async-job") == []
    res = run(client.check_job("job-1"))
    assert res["result"]["status"] == "completed"
    assert run(make_client().check_job("job-9"))["error"].startswith("Say which kind")
    assert (
        "continuation_token"
        in run(make_client().check_job("job-9", kind="design"))["error"]
    )


def test_failed_design_start_is_an_error(server):
    server.handlers["create-design"] = lambda a: tool_result(
        {"status": "failed", "failure": {"reason": "quota_exceeded"}}
    )
    res = run(make_client().create_design("A poster"))
    assert res["details"] == {"reason": "quota_exceeded"}


def test_older_generator_returns_candidates_for_the_user(server):
    server.tools = legacy_tools()
    server.handlers["generate-design"] = lambda a: tool_result(
        {
            "job": {
                "id": "job-7",
                "status": "success",
                "result": {
                    "generated_designs": [
                        {"candidate_id": "dg-1"},
                        {"candidate_id": "dg-2"},
                    ]
                },
            }
        }
    )
    client = make_client()
    assert "design_type" in run(client.create_design("A poster"))["error"]
    res = run(client.create_design("A poster", design_type="poster"))
    assert res["result"]["job_id"] == "job-7"
    assert [c["candidate_id"] for c in res["result"]["candidates"]] == ["dg-1", "dg-2"]
    assert server.calls_to("generate-design")[0]["query"] == "A poster"
    server.handlers["create-design-from-candidate"] = lambda a: tool_result(
        {
            "design_summary": {
                "id": "DAF5",
                "title": "Poster",
                "urls": {"edit_url": "https://e"},
            }
        }
    )
    res = run(client.create_design_from_candidate("job-7", "dg-2"))
    assert server.calls_to("create-design-from-candidate")[0] == {
        "job_id": "job-7",
        "candidate_id": "dg-2",
        "user_intent": "Turn the design option the user chose into an editable design",
    }


def test_design_links_and_shortlinks_become_ids(server):
    server.handlers["resolve-shortlink"] = lambda a: tool_result(
        {"url": "https://www.canva.com/design/DAFshort/tok/view"}
    )
    client = make_client()
    run(client.copy_design("https://canva.link/abc123", page_numbers=[1, 3]))
    assert server.calls_to("resolve-shortlink")[0]["shortlink_id"] == "abc123"
    assert server.calls_to("copy-design")[0]["design_id"] == "DAFshort"
    assert server.calls_to("copy-design")[0]["page_numbers"] == [1, 3]
    # Tools that take share links keep them whole (the link carries access).
    run(client.list_design_pages("https://www.canva.com/design/DAF1/tok/view"))
    assert server.calls_to("get-design-pages")[0]["design_id"].startswith("https://")


def test_read_and_get_design_pick_the_offered_tool(server):
    client = make_client()
    run(client.read_design("DAF1", pages=[2]))
    assert server.calls_to("read-design")[0]["filter"] == {"pages": [2]}
    run(client.get_design("DAF1"))
    assert len(server.calls_to("read-design")) == 2  # no get-design: read-design
    server.tools = legacy_tools()
    legacy = make_client()
    run(legacy.read_design("DAF1", pages=[2]))
    assert server.calls_to("get-design-content")[0]["pages"] == [2]
    server.handlers["get-design"] = lambda a: tool_result(
        {"design": {"id": "DAF1", "title": "Deck"}}
    )
    res = run(legacy.get_design("DAF1"))
    assert res["result"]["design"]["edit_url"].endswith("/DAF1/edit")


def test_resize_sends_the_target_in_the_declared_shape(server):
    client = make_client()
    assert "preset" in run(client.resize_design("DAF1"))["error"]
    run(client.resize_design("DAF1", width=1080, height=1920))
    assert server.calls_to("resize-design")[0]["design_type"] == {
        "type": "custom",
        "width": 1080,
        "height": 1920,
    }
    server.tools["resize-design"] = schema("design_id", "design_type")
    string_client = make_client()
    run(string_client.resize_design("DAF1", preset="presentation"))
    assert server.calls_to("resize-design")[1]["design_type"] == "presentation"


def test_merge_and_import_validation(server):
    client = make_client()
    assert "type is" in run(client.merge_designs("join", [{}]))["error"]
    assert (
        "title"
        in run(client.merge_designs("create_new_design", [{"type": "insert_pages"}]))[
            "error"
        ]
    )
    run(
        client.merge_designs(
            "modify_existing_design", [{"type": "delete_pages"}], design_id="DAF1"
        )
    )
    assert server.calls_to("merge-designs")[0]["design_id"] == "DAF1"
    assert "https" in run(client.import_design("ftp://x/a.pdf", "A"))["error"]
    run(client.import_design("https://example.com/a.pdf", "Board deck", "presentation"))
    assert (
        server.calls_to("import-design-from-url")[0]["intended_design_type"]
        == "presentation"
    )


# ── images and uploads ──────────────────────────────────────────────────


def test_upload_file_posts_raw_bytes_to_the_single_use_url(server, tmp_path):
    server.handlers["create-upload-url"] = lambda a: tool_result(
        {"uploadUrl": UPLOAD_URL, "httpMethod": "POST", "resultNote": "ids"}
    )
    path = tmp_path / "logo.png"
    path.write_bytes(b"\x89PNGdata")
    res = run(make_client().upload_file(str(path)))
    assert res["result"]["media_id"] == "MUP1" and res["result"]["id"] == "MUP1"
    url, headers, body = server.uploads[0]
    assert body == b"\x89PNGdata"
    assert headers["Content-Type"] == "application/octet-stream"
    assert "Authorization" not in headers
    assert (
        "No file"
        in run(make_client().upload_file(str(tmp_path / "missing.png")))["error"]
    )


def test_generate_image_uploads_references_waits_and_saves(server, tmp_path):
    server.handlers["create-upload-url"] = lambda a: tool_result(
        {"uploadUrl": UPLOAD_URL}
    )
    server.handlers["generate-image"] = lambda a: tool_result({"jobId": "img-1"})
    png = base64.b64encode(b"\x89PNGinline").decode()
    states = [
        tool_result({"status": "PENDING"}),
        tool_result(
            {
                "status": "SUCCESS",
                "result": {
                    "media_id": "MGEN",
                    "image_url": "https://media.canva.com/img/out.png",
                    "open_url": "https://www.canva.com/page",
                },
            },
            extra=[{"type": "image", "data": png, "mimeType": "image/png"}],
        ),
    ]
    server.handlers["get-generate-image-job"] = lambda a: states.pop(0)
    ref = tmp_path / "ref.jpg"
    ref.write_bytes(b"jpeg")
    out_dir = tmp_path / "out"
    res = run(
        make_client().generate_image(
            "A lighthouse at dawn",
            aspect_ratio="landscape_16_9",
            reference_media_ids=["MEXIST"],
            reference_files=[str(ref)],
            save_dir=str(out_dir),
        )
    )
    sent = server.calls_to("generate-image")[0]
    assert sent["aspectRatio"] == "LANDSCAPE_16_9"
    assert sent["imageReferences"] == [
        {"type": "MEDIA", "id": "MEXIST"},
        {"type": "MEDIA", "id": "MUP1"},
    ]
    view = res["result"]
    assert view["status"] == "success"
    assert [Path(f["path"]).name for f in view["saved_files"]] == ["out.png"]
    assert Path(view["media"][0]["path"]).read_bytes() == b"\x89PNGinline"
    assert png not in json.dumps(res)


def test_cut_out_background_and_layers(server):
    client = make_client()
    run(client.cut_out_background("MAF1"))
    assert server.calls_to("remove-background")[0]["sourceMedia"] == "MAF1"
    server.handlers["separate-image-layers"] = lambda a: tool_result(
        {"job_id": "lay-1", "status": "pending", "continuation_token": "c1"}
    )
    server.handlers["get-separate-image-layers-job"] = lambda a: tool_result(
        {
            "job_id": "lay-1",
            "status": "completed",
            "design": {"id": "DAF8", "title": "Layers"},
        }
    )
    res = run(client.separate_image_layers("MAF1", title="Poster"))
    assert res["result"]["design"]["edit_url"].endswith("/DAF8/edit")
    assert (
        server.calls_to("get-separate-image-layers-job")[0]["continuation_token"]
        == "c1"
    )


# ── export ──────────────────────────────────────────────────────────────


def test_export_builds_the_format_and_saves_before_links_expire(server, tmp_path):
    server.handlers["export-design"] = lambda a: tool_result(
        {
            "job": {
                "id": "e1",
                "status": "success",
                "urls": ["https://export-download.canva.com/a/deck.pdf"],
            }
        }
    )
    client = make_client()
    res = run(
        client.export_design(
            "DAF1", "PDF", pages=[1, 2], size="a4", save_dir=str(tmp_path)
        )
    )
    sent = server.calls_to("export-design")[0]
    assert sent["format"] == {"type": "pdf", "pages": [1, 2], "size": "a4"}
    saved = res["result"]["saved_files"]
    assert Path(saved[0]["path"]).read_bytes() == b"%PDF-1"
    assert res["result"]["edit_url"].endswith("/DAF1/edit")
    res = run(client.export_design("DAF1", "pdf"))
    assert res["result"]["download_urls"] and "expire" in res["result"]["note"]


def test_export_puts_top_level_settings_where_the_schema_declares_them(server):
    server.tools["export-design"] = schema("design_id", "quality", format=OBJ)
    run(make_client().export_design("DAF1", "jpg", quality=80))
    sent = server.calls_to("export-design")[0]
    assert sent["quality"] == 80 and sent["format"] == {"type": "jpg"}


def test_download_file_renames_and_refuses_pages(server, tmp_path):
    client = make_client()
    res = run(
        client.download_file(
            "https://media.canva.com/img/out.png", str(tmp_path), "poster"
        )
    )
    assert Path(res["result"]["path"]).name == "poster.png"
    res = run(client.download_file("https://www.canva.com/page", str(tmp_path)))
    assert "web page" in res["error"]


# ── editing ─────────────────────────────────────────────────────────────


def test_editing_with_the_newer_tools(server):
    server.handlers["read-design"] = lambda a: tool_result(
        {"transaction": {"status": "open", "transaction_id": "TX1"}, "richtexts": []}
    )
    server.handlers["edit-design"] = lambda a: tool_result(
        {
            "edit_operation_results": [
                {"status": "success", "operation_info": {"type": "replace_text"}},
                {"status": "failed", "operation_info": {"type": "update_fill"}},
            ]
        }
    )
    client = make_client()
    res = run(client.start_edit("DAF1"))
    assert res["result"]["transaction_id"] == "TX1"
    assert server.calls_to("read-design")[0]["open_transaction"] is True
    res = run(client.replace_text("TX1", 1, "EL1", "Summer Sale"))
    sent = server.calls_to("edit-design")[0]
    assert sent["finalize"] == "keep_open"
    assert sent["operations"] == [
        {"type": "replace_text", "element_id": "EL1", "text": "Summer Sale"}
    ]
    assert res["failed_operations"][0]["operation_info"]["type"] == "update_fill"
    run(client.preview_edit("TX1", page_index=1))
    preview = server.calls_to("read-design")[1]
    assert preview["design_id"] == "DAF1" and preview["transaction_id"] == "TX1"
    assert preview["filter"] == {"fields": ["thumbnails"], "pages": [1]}
    res = run(client.save_edit("TX1"))
    assert server.calls_to("edit-design")[1] == {
        "transaction_id": "TX1",
        "finalize": "commit",
        "user_intent": "Save the approved edits",
    }
    assert res["result"]["edit_url"].endswith("/DAF1/edit")
    run(client.discard_edit("TX2"))
    assert server.calls_to("edit-design")[2]["finalize"] == "cancel"


def test_editing_with_the_older_tools(server):
    server.tools = legacy_tools()
    server.handlers["start-editing-transaction"] = lambda a: tool_result(
        {
            "transaction": {"transaction_id": "TX9"},
            "edit_design_url": "https://www.canva.com/d/e",
        }
    )
    client = make_client()
    res = run(client.start_edit("DAF1"))
    assert res["result"]["transaction_id"] == "TX9"
    assert "edit_url" not in res["result"]  # Canva's own edit_design_url stays
    run(client.edit_design("TX9", 2, [{"type": "delete_element", "element_id": "E"}]))
    assert server.calls_to("perform-editing-operations")[0]["page_index"] == 2
    assert "finalize" not in server.calls_to("perform-editing-operations")[0]
    run(client.preview_edit("TX9", page_index=2))
    assert server.calls_to("get-design-thumbnail")[0] == {
        "transaction_id": "TX9",
        "page_index": 2,
        "user_intent": "Preview draft edits to a Canva design",
    }
    run(client.save_edit("TX9"))
    run(client.discard_edit("TX9"))
    assert server.calls_to("commit-editing-transaction")[0]["transaction_id"] == "TX9"
    assert server.calls_to("cancel-editing-transaction")[0]["transaction_id"] == "TX9"


# ── folders, comments, brand ────────────────────────────────────────────


def test_folders_and_comments(server):
    client = make_client()
    run(client.list_folder_items())
    assert server.calls_to("list-folder-items")[0]["folder_id"] == "root"
    run(client.move_item("https://www.canva.com/design/DAF1/x/edit", "FAF2"))
    assert server.calls_to("move-item-to-folder")[0]["item_id"] == "DAF1"
    run(client.reply_to_comment("DAF1", "C1", "Done"))
    assert server.calls_to("reply-to-comment")[0]["message_plaintext"] == "Done"
    assert "comment text" in run(client.comment_on_design("DAF1", " "))["error"]


def test_brand_routing_and_validation(server):
    client = make_client()
    assert "either" in run(client.get_template_fields())["error"]
    run(client.get_template_fields(brand_template_id="BTM1"))
    assert server.calls_to("get-brand-template-dataset")[0]["template_id"] == "BTM1"
    run(client.get_template_fields(design_id="DAF1"))
    assert server.calls_to("get-design-dataset")[0]["design_id"] == "DAF1"
    assert "either" in run(client.autofill_design({"a": 1}, "BTM1", "DAF1"))["error"]
    run(
        client.autofill_design(
            {"title": {"type": "text", "text": "Hi"}}, brand_template_id="BTM1"
        )
    )
    sent = server.calls_to("autofill-design")[0]
    assert sent["brand_template_id"] == "BTM1" and "update_in_place" not in sent


# ── every other tool ────────────────────────────────────────────────────


def test_other_tools_are_listed_described_and_called(server):
    client = make_client()
    res = run(client.list_tools("brand"))
    names = [t["name"] for t in res["result"]["tools"]]
    assert "list-brand-kits" in names and "help" not in names
    res = run(client.describe_tool("help"))
    assert "prompt" in res["result"]["input_schema"]["properties"]
    assert "no tool" in run(client.describe_tool("nope"))["error"]
    run(client.call_any_tool("get-assets", {"asset_ids": ["M1"]}))
    assert server.calls_to("get-assets")[0] == {"asset_ids": ["M1"]}
