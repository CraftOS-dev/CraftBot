"""Evernote provider conformance + client, connect and ENML tests.

No network: Evernote's hosted API is faked at the client's transport (a
small JSON-RPC server answering initialize, tools/list, tools/call and
resources/read). What is real: session setup, token refresh on a 401, SSE
framing, argument fitting against the live tool schemas, every composite
operation (note with body, task with details, nested tag, batched moves,
the attachment upload and download flows), the sign-in flow, and the ENML
conversion both ways.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

import craftos_integrations.providers.evernote.client as client_mod
import craftos_integrations.providers.evernote.provider as provider_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.evernote import EvernoteProvider
from craftos_integrations.providers.evernote.client import (
    MCP_URL,
    RESOURCE,
    TOKEN_URL,
    EvernoteClient,
    EvernoteRegistration,
    fit_arguments,
    parse_rpc_body,
    shape_tool_result,
)
from craftos_integrations.providers.evernote.enml import enml_to_text, text_to_enml

from .conformance import ProviderConformance

EVERNOTE_CRED = {
    "access_token": "en-access",
    "refresh_token": "en-refresh",
    "token_expiry": 9999999999.0,
    "client_id": "client-123",
    "user_id": "U-12345",
    "email": "Ada@Example.com",
    "name": "Ada Lovelace",
}


def run(coro):
    return asyncio.run(coro)


def schema(*props: str, required: Tuple[str, ...] = ()) -> Dict[str, Any]:
    return {
        "type": "object",
        "properties": {p: {"type": "string"} for p in props},
        "required": list(required),
        "additionalProperties": False,
    }


# Tool schemas shaped like Evernote's documented tools.
TOOLS: Dict[str, Dict[str, Any]] = {
    "create_note": schema("title", "notebookId", "workspaceId", "tagIds"),
    "get_note": schema("noteId", required=("noteId",)),
    "edit_note": schema("noteId", "mode", "content", "find", "title"),
    "delete_note": schema("noteId"),
    "restore_note": schema("noteId"),
    "move_notes": schema("noteIds", "destinationNotebookId", "destinationWorkspaceId"),
    "update_note_tags": schema("noteIds", "tagIdsToAdd", "tagIdsToRemove"),
    "search_notes": schema(
        "query", "maxResults", "clientTimeZone", "fullBooleanSearch"
    ),
    "semantic_search": schema("query", "limit"),
    "search_notebooks": schema("query", "maxResults", "defaultOnly", "sortBy"),
    "create_notebook": schema("label", "workspaceId"),
    "rename_notebook": schema("notebookId", "label"),
    "move_notebook": schema("notebookId", "destinationSpaceId"),
    "search_spaces": schema("query"),
    "get_space": schema("spaceId"),
    "create_space": schema("name", "description", "type", "defaultPrivilege"),
    "search_tags": schema("query"),
    "create_tag": schema("name"),
    "edit_tag": schema("tagId", "name", "parentId"),
    "search_tasks": schema(
        "status",
        "assigneeScope",
        "dueDate",
        "priority",
        "flagged",
        "recurring",
        "searchString",
        "noteId",
        "cursor",
    ),
    "create_task": schema("label", "noteId", "taskGroupNoteLevelId", "mode", "find"),
    "get_task": schema("taskId"),
    "update_task": schema(
        "taskId",
        "status",
        "label",
        "dueDate",
        "priority",
        "flag",
        "description",
        "timeZone",
    ),
    "delete_task": schema("taskId"),
    "get_attachment": schema("noteId", "hash"),
    "start_attachment_upload": schema("noteId", "hash", "sizeBytes"),
    "finalize_attachment": schema(
        "noteId", "hash", "sizeBytes", "mimeType", "filename", "sourceUrl"
    ),
}


class FakeResponse:
    def __init__(self, status: int = 200, body: Any = None, headers=None, text=None):
        self.status_code = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        if text is not None:
            self.text = text
        else:
            self.text = json.dumps(body) if body is not None else ""
        self.headers.setdefault("content-type", "application/json")

    def json(self):
        return json.loads(self.text)


def tool_result(payload: Any, text: Optional[str] = None) -> Dict[str, Any]:
    """A tools/call result carrying structured content (and its JSON text)."""
    return {
        "content": [
            {"type": "text", "text": text if text is not None else json.dumps(payload)}
        ],
        "structuredContent": payload,
    }


class FakeEvernote:
    """Evernote's hosted API: one JSON-RPC endpoint plus the storage URLs."""

    def __init__(self, handlers: Optional[Dict[str, Callable[[Dict], Any]]] = None):
        self.handlers = handlers or {}
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.methods: List[str] = []
        self.storage: List[Tuple[str, str, Dict[str, str], bytes]] = []
        self.initialize_status: List[int] = []
        self.token_posts: List[Dict[str, Any]] = []
        self.tokens_seen: List[str] = []

    def post(self, url, json=None, data=None, headers=None, content=None, timeout=None):
        headers = headers or {}
        if url == TOKEN_URL:
            self.token_posts.append(dict(data or {}))
            return FakeResponse(
                200,
                {
                    "access_token": "en-fresh",
                    "refresh_token": "en-refresh-2",
                    "expires_in": 3600,
                },
            )
        if url.startswith("https://storage.example/"):
            self.storage.append(("POST", url, dict(headers), content or b""))
            return FakeResponse(
                201, None, headers={"Location": "https://storage.example/session/1"}
            )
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
            tools = [{"name": n, "inputSchema": s} for n, s in TOOLS.items()]
            return FakeResponse(
                200, {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}
            )
        if method == "resources/read":
            result = {
                "contents": [{"uri": json["params"]["uri"], "text": "ENML guide"}]
            }
            return FakeResponse(200, {"jsonrpc": "2.0", "id": rid, "result": result})
        assert method == "tools/call"
        name = json["params"]["name"]
        args = json["params"]["arguments"]
        self.calls.append((name, args))
        handler = self.handlers.get(name)
        result = handler(args) if handler else tool_result({"ok": True})
        return FakeResponse(200, {"jsonrpc": "2.0", "id": rid, "result": result})

    def put(self, url, content=None, headers=None, timeout=None):
        self.storage.append(("PUT", url, dict(headers or {}), content or b""))
        return FakeResponse(200, None)

    def calls_to(self, name: str) -> List[Dict[str, Any]]:
        return [args for n, args in self.calls if n == name]


@pytest.fixture
def server(monkeypatch):
    fake = FakeEvernote()
    monkeypatch.setattr(client_mod.httpx, "post", fake.post)
    monkeypatch.setattr(client_mod.httpx, "put", fake.put)
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(client_mod, "_local_time_zone", lambda: "Asia/Tokyo")
    return fake


def make_client(
    cred: Optional[Dict[str, Any]] = None, persisted: Optional[List] = None
):
    client = EvernoteClient()
    sink = persisted if persisted is not None else []
    client.bind_credential(dict(cred or EVERNOTE_CRED), sink.append)
    return client


class TestEvernoteConformance(ProviderConformance):
    provider = EvernoteProvider()
    credential_fixtures = [EVERNOTE_CRED, {"user_id": " ABC "}, {}]


# ── identity and connect UI ─────────────────────────────────────────────


def test_identity_and_default_alias():
    provider = EvernoteProvider()
    assert provider.identity_of(EVERNOTE_CRED) == "u-12345"
    assert provider.identity_of({}) is None
    assert provider.identity_of(None) is None
    assert provider.default_alias(EVERNOTE_CRED) == "Ada@Example.com"
    assert provider.default_alias({"name": "Ada"}) == "Ada"


def test_connect_ui_is_one_click_sign_in():
    meta = provider_metadata(EvernoteProvider())
    assert meta["auth_type"] == "oauth"
    assert meta["fields"] == []
    assert meta["supports_listening"] is False
    assert any("paid" in step.lower() for step in meta["connect_help"])


def test_operation_inputs_match_client_signatures():
    client = make_client()
    ops = EvernoteProvider().operations()
    assert 30 <= len(ops) <= 75
    for op in ops:
        method = inspect.getclosurevars(op.fn).nonlocals.get("method")
        assert method, op.name
        params = set(inspect.signature(getattr(client, method)).parameters)
        assert set(op.input_schema) <= params, op.name
        required = {k for k, v in op.input_schema.items() if v.get("required")}
        signature = inspect.signature(getattr(client, method)).parameters
        no_default = {
            name
            for name, p in signature.items()
            if p.default is inspect.Parameter.empty
        }
        assert no_default <= required, op.name
    umbrella = [op for op in ops if "evernote" in op.tags]
    assert 15 <= len(umbrella) <= 25


def test_every_tool_an_operation_calls_is_documented():
    """Each Evernote tool name the client calls is one of the 28 tools
    Evernote documents."""
    documented = set(TOOLS) | {"search_assigned_tasks"}
    source = inspect.getsource(client_mod.EvernoteClient)
    called = set(name for name in documented if f'"{name}"' in source)
    assert called == documented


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
def login_env(monkeypatch):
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
    monkeypatch.setattr(
        provider_mod,
        "fetch_identity_sync",
        lambda token: {"user_id": "U-777", "email": "a@b.com", "name": "A"},
    )
    return store, removed, registrations


def test_sign_in_registers_once_and_uses_pkce_with_resource(login_env):
    store, removed, registrations = login_env
    FakeFlow.result = {
        "access_token": "tok",
        "refresh_token": "ref",
        "expires_in": 3600,
    }
    provider = EvernoteProvider()
    identity, cred, message = run(provider.run_login())
    assert identity == "u-777"
    assert cred["client_id"] == "client-1" and cred["refresh_token"] == "ref"
    assert cred["token_expiry"] > 0
    assert "a@b.com" in message
    flow = FakeFlow.instances[0].kwargs
    assert flow["use_pkce"] is True
    assert flow["client_id_literal"] == "client-1"
    assert flow["extra_auth_params"] == {"resource": RESOURCE}
    assert flow["token_extra_params"] == {"resource": RESOURCE}
    assert set(flow["scopes"].split()) == {"read", "create", "write", "delete"}
    # A second sign-in reuses the stored registration.
    run(provider.run_login())
    assert len(registrations) == 1
    assert isinstance(store[client_mod.REGISTRATION_FILE], EvernoteRegistration)


def test_failed_sign_in_drops_the_registration(login_env):
    store, removed, registrations = login_env
    FakeFlow.result = {"error": "invalid_client"}
    identity, cred, message = run(EvernoteProvider().run_login())
    assert cred is None and "invalid_client" in message
    assert removed == [client_mod.REGISTRATION_FILE]


# ── transport ───────────────────────────────────────────────────────────


def test_session_opens_once_and_reuses_session_id(server):
    client = make_client()
    run(client.get_note("n1"))
    run(client.get_note("n2"))
    assert server.methods.count("initialize") == 1
    assert server.methods.count("tools/list") == 1
    assert server.calls_to("get_note") == [{"noteId": "n1"}, {"noteId": "n2"}]


def test_401_on_session_refreshes_once_and_retries(server):
    persisted: List[Dict[str, Any]] = []
    client = make_client(persisted=persisted)
    server.initialize_status = [401]
    res = run(client.get_note("n1"))
    assert res["ok"] is True
    assert server.token_posts[0]["grant_type"] == "refresh_token"
    assert server.token_posts[0]["client_id"] == "client-123"
    assert server.token_posts[0]["resource"] == RESOURCE
    assert persisted[-1]["access_token"] == "en-fresh"
    assert persisted[-1]["refresh_token"] == "en-refresh-2"
    assert server.tokens_seen[-1] == "Bearer en-fresh"


def test_expired_token_refreshes_before_the_call(server):
    client = make_client({**EVERNOTE_CRED, "token_expiry": 1.0})
    run(client.get_note("n1"))
    assert len(server.token_posts) == 1
    assert server.tokens_seen[0] == "Bearer en-fresh"


def test_sse_response_is_parsed():
    body = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":7,"result":{"ok":1}}\n\n'
    )
    msg = parse_rpc_body("text/event-stream", body, 7)
    assert msg == {"jsonrpc": "2.0", "id": 7, "result": {"ok": 1}}
    assert parse_rpc_body("application/json", '{"id": 3, "result": {}}', 3)["id"] == 3


def test_tool_result_shapes():
    assert shape_tool_result(
        {"isError": True, "content": [{"type": "text", "text": "bad"}]}
    ) == {"error": "bad"}
    # Text that repeats the structured content is dropped.
    assert shape_tool_result(tool_result({"a": 1})) == {"ok": True, "result": {"a": 1}}
    # Other text (the ENML body) is kept beside it.
    merged = shape_tool_result(tool_result({"title": "T"}, text="<en-note>x</en-note>"))
    assert merged["result"] == {"title": "T", "text": "<en-note>x</en-note>"}
    assert shape_tool_result({"content": [{"type": "text", "text": '{"b": 2}'}]}) == {
        "ok": True,
        "result": {"b": 2},
    }


# ── argument fitting ────────────────────────────────────────────────────


def test_fit_arguments():
    s = schema("noteId", "label")
    fitted, ignored = fit_arguments(
        s, {"noteId": "n", "name": "x", "bogus": 1}, {"name": ("title", "label")}
    )
    assert fitted == {"noteId": "n", "label": "x"}
    assert ignored == ["bogus"]
    # No schema: unchanged.
    assert fit_arguments(None, {"a": 1}) == ({"a": 1}, [])
    # Open schema: unknown names pass through.
    open_schema = {"properties": {}, "additionalProperties": True}
    assert fit_arguments(open_schema, {"a": 1}) == ({"a": 1}, [])
    # Two arguments never land on the same field.
    fitted, ignored = fit_arguments(
        schema("id"),
        {"noteId": "n", "tagId": "t"},
        {"noteId": ("id",), "tagId": ("id",)},
    )
    assert fitted == {"id": "n"} and ignored == ["tagId"]


def test_undeclared_arguments_are_dropped_and_reported(server):
    client = make_client()
    res = run(client.semantic_search("pricing", limit=5))
    # semantic_search declares "limit", not "maxResults".
    assert server.calls_to("semantic_search") == [{"query": "pricing", "limit": 5}]
    assert "ignored_arguments" not in res
    res = run(client.search_notes("tag:work", offset=20))
    assert server.calls_to("search_notes")[-1] == {
        "query": "tag:work",
        "clientTimeZone": "Asia/Tokyo",
    }
    assert res["ignored_arguments"] == ["offset"]


def test_aliases_reach_undocumented_parameter_names(server):
    client = make_client()
    run(client.create_notebook("Recipes", space_id="sp1"))
    run(client.rename_notebook("nb1", "Recipes 2026"))
    run(client.get_space("sp1"))
    assert server.calls_to("create_notebook") == [
        {"label": "Recipes", "workspaceId": "sp1"}
    ]
    assert server.calls_to("rename_notebook") == [
        {"notebookId": "nb1", "label": "Recipes 2026"}
    ]
    assert server.calls_to("get_space") == [{"spaceId": "sp1"}]


def test_missing_tool_names_the_available_ones(server):
    client = make_client()
    res = run(client.search_assigned_tasks(status="open"))
    assert "search_assigned_tasks" in res["error"]
    assert "search_tasks" in res["details"]["available_tools"]
    assert server.calls_to("search_assigned_tasks") == []


def test_failed_call_lists_accepted_arguments(server):
    server.handlers["get_note"] = lambda args: {
        "isError": True,
        "content": [{"type": "text", "text": "Note not found"}],
    }
    res = run(make_client().get_note("missing"))
    assert res["error"] == "Note not found"
    assert res["details"]["accepted_arguments"] == ["noteId"]
    assert res["details"]["required_arguments"] == ["noteId"]


def test_extra_fields_go_out_verbatim(server):
    run(make_client().search_notes("x", extra_fields={"sortBy": "updated"}))
    assert server.calls_to("search_notes")[-1]["sortBy"] == "updated"


# ── notes ───────────────────────────────────────────────────────────────


def test_create_note_writes_the_body_in_one_step(server):
    server.handlers["create_note"] = lambda args: tool_result(
        {"noteId": "N1", "title": args["title"]}
    )
    res = run(
        make_client().create_note(
            "Plan", text="# Goals\n- Ship & test", notebook_id="nb1", tag_ids=["t1"]
        )
    )
    assert res["ok"] is True and res["result"]["noteId"] == "N1"
    assert "content_error" not in res["result"]
    assert server.calls_to("create_note") == [
        {"title": "Plan", "notebookId": "nb1", "tagIds": ["t1"]}
    ]
    assert server.calls_to("edit_note") == [
        {
            "noteId": "N1",
            "mode": "append",
            "content": "<h1>Goals</h1><ul><li>Ship &amp; test</li></ul>",
        }
    ]


def test_create_note_reports_a_failed_body(server):
    server.handlers["create_note"] = lambda args: tool_result({"noteId": "N1"})
    server.handlers["edit_note"] = lambda args: {
        "isError": True,
        "content": [{"type": "text", "text": "not valid ENML"}],
    }
    res = run(make_client().create_note("Plan", enml="<bad"))
    assert res["ok"] is True
    assert res["result"]["noteId"] == "N1"
    assert res["result"]["content_error"] == "not valid ENML"


def test_create_note_refuses_two_destinations(server):
    res = run(make_client().create_note("x", notebook_id="a", space_id="b"))
    assert "not both" in res["error"]
    assert server.calls == []


def test_read_note_text_converts_the_enml_body(server):
    enml = (
        '<?xml version="1.0"?><en-note><div>Hello &amp; welcome</div>'
        '<ul><li>One</li></ul><div><en-todo checked="true"/>Done</div></en-note>'
    )
    server.handlers["get_note"] = lambda args: tool_result(
        {"noteId": "N1", "title": "Hi", "tasks": [{"id": "T1"}]}, text=enml
    )
    res = run(make_client().read_note_text("N1"))
    assert res["result"]["title"] == "Hi"
    assert res["result"]["text"] == "Hello & welcome\n- One\n[x] Done"
    assert res["result"]["tasks"] == [{"id": "T1"}]


def test_append_and_edit_validation(server):
    client = make_client()
    run(client.append_to_note("N1", text="more", at_start=True))
    assert server.calls_to("edit_note")[-1] == {
        "noteId": "N1",
        "mode": "prepend",
        "content": "<div>more</div>",
    }
    assert "find" in run(client.edit_note("N1", mode="replace", content="x"))["error"]
    assert "mode" in run(client.edit_note("N1", mode="rewrite", content="x"))["error"]
    run(client.edit_note("N1", mode="replace", find="<li>a</li>"))
    assert server.calls_to("edit_note")[-1] == {
        "noteId": "N1",
        "mode": "replace",
        "find": "<li>a</li>",
        "content": "",
    }


def test_move_notes_batches_by_five(server):
    ids = [f"n{i}" for i in range(7)]
    res = run(make_client().move_notes(ids, notebook_id="nb"))
    calls = server.calls_to("move_notes")
    assert [c["noteIds"] for c in calls] == [ids[:5], ids[5:]]
    assert all(c["destinationNotebookId"] == "nb" for c in calls)
    assert isinstance(res["result"], list) and len(res["result"]) == 2
    assert "exactly one" in run(make_client().move_notes(ids))["error"]


def test_update_note_tags_maps_names(server):
    run(make_client().update_note_tags(["n1"], add_tag_ids=["t1"]))
    assert server.calls_to("update_note_tags") == [
        {"noteIds": ["n1"], "tagIdsToAdd": ["t1"]}
    ]


def test_trash_and_recent_compose_queries(server):
    client = make_client()
    run(client.list_trash("budget"))
    run(client.recent_notes(3))
    queries = [c["query"] for c in server.calls_to("search_notes")]
    assert queries == ["intrash:true budget", "updated:day-3"]


def test_formatting_guide_reads_the_resource(server):
    res = run(make_client().formatting_guide())
    assert res == {"ok": True, "result": "ENML guide"}


# ── notebooks, tags, tasks ──────────────────────────────────────────────


def test_move_notebook_out_of_its_space_sends_null(server):
    client = make_client()
    run(client.move_notebook("nb1", out_of_space=True))
    assert server.calls_to("move_notebook") == [
        {"notebookId": "nb1", "destinationSpaceId": None}
    ]
    assert "space_id" in run(client.move_notebook("nb1"))["error"]


def test_create_tag_nests_under_the_parent(server):
    server.handlers["create_tag"] = lambda args: tool_result({"tagId": "T9"})
    res = run(make_client().create_tag("child", parent_id="P1"))
    assert res["result"]["parentId"] == "P1"
    assert server.calls_to("edit_tag") == [{"tagId": "T9", "parentId": "P1"}]


def test_edit_tag_to_top_level_sends_null(server):
    run(make_client().edit_tag("T1", move_to_top=True))
    assert server.calls_to("edit_tag") == [{"tagId": "T1", "parentId": None}]


def test_create_task_sets_details_in_one_step(server):
    server.handlers["create_task"] = lambda args: tool_result({"taskId": "K1"})
    res = run(
        make_client().create_task(
            "Send contract",
            due_date="2026-12-10T17:00:00+09:00",
            priority="high",
            flagged=True,
        )
    )
    assert server.calls_to("create_task") == [{"label": "Send contract"}]
    assert server.calls_to("update_task") == [
        {
            "taskId": "K1",
            "dueDate": "2026-12-10T17:00:00+09:00",
            "priority": "high",
            "flag": True,
            "timeZone": "Asia/Tokyo",
        }
    ]
    assert res["result"]["details_set"] == ["dueDate", "flag", "priority", "timeZone"]


def test_create_task_placement_rules(server):
    client = make_client()
    assert "note_id" in run(client.create_task("x", group_id="g"))["error"]
    assert (
        "anchor" in run(client.create_task("x", note_id="n", position="after"))["error"]
    )
    assert server.calls == []


def test_search_tasks_builds_the_due_range(server):
    run(
        make_client().search_tasks(
            status="open", due_to="2026-12-31T00:00:00Z", text="pay"
        )
    )
    assert server.calls_to("search_tasks") == [
        {
            "status": "open",
            "dueDate": {"to": "2026-12-31T00:00:00Z"},
            "searchString": "pay",
        }
    ]


def test_complete_and_clear_due_date(server):
    client = make_client()
    run(client.complete_task("K1"))
    run(client.complete_task("K1", reopen=True))
    run(client.update_task("K1", clear_due_date=True))
    calls = server.calls_to("update_task")
    assert calls[0] == {"taskId": "K1", "status": "completed"}
    assert calls[1] == {"taskId": "K1", "status": "open"}
    assert calls[2] == {"taskId": "K1", "dueDate": None}
    assert "at least one" in run(client.update_task("K1"))["error"]


# ── attachments ─────────────────────────────────────────────────────────


def test_attach_file_runs_the_whole_upload(server, tmp_path):
    data = b"%PDF-1.4 fake"
    path = tmp_path / "contract.pdf"
    path.write_bytes(data)
    digest = hashlib.md5(data).hexdigest()
    server.handlers["start_attachment_upload"] = lambda args: tool_result(
        {"uploadUrl": "https://storage.example/init?sig=1", "alreadyUploaded": False}
    )
    tag = f'<en-media hash="{digest}" type="application/pdf"/>'
    server.handlers["finalize_attachment"] = lambda args: tool_result(
        {"resourceId": "R1", "enMediaTag": tag}
    )
    res = run(make_client().attach_file("N1", str(path)))
    assert res["result"]["shown_in_note"] is True
    assert server.calls_to("start_attachment_upload") == [
        {"noteId": "N1", "hash": digest, "sizeBytes": len(data)}
    ]
    post, put = server.storage
    assert post[0] == "POST" and post[2]["x-goog-resumable"] == "start"
    assert post[2]["x-upload-content-length"] == str(len(data))
    assert put[0] == "PUT" and put[1] == "https://storage.example/session/1"
    assert put[2]["Content-Type"] == "application/octet-stream" and put[3] == data
    assert server.calls_to("finalize_attachment") == [
        {
            "noteId": "N1",
            "hash": digest,
            "sizeBytes": len(data),
            "mimeType": "application/pdf",
            "filename": "contract.pdf",
        }
    ]
    assert server.calls_to("edit_note") == [
        {"noteId": "N1", "mode": "append", "content": tag}
    ]


def test_attach_file_skips_upload_when_bytes_exist(server, tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(b"png")
    server.handlers["start_attachment_upload"] = lambda args: tool_result(
        {"uploadUrl": "https://storage.example/x", "alreadyUploaded": True}
    )
    server.handlers["finalize_attachment"] = lambda args: tool_result(
        {"enMediaTag": "<en-media/>"}
    )
    res = run(make_client().attach_file("N1", str(path), position="none"))
    assert server.storage == []
    assert res["result"]["shown_in_note"] is False
    assert server.calls_to("edit_note") == []
    assert (
        "No file"
        in run(make_client().attach_file("N1", str(tmp_path / "missing")))["error"]
    )


class FakeStream:
    def __init__(self, chunks: List[bytes], status: int = 200):
        self.chunks = chunks
        self.status_code = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        yield from self.chunks


def test_download_into_a_folder_uses_the_attachment_name(server, tmp_path, monkeypatch):
    server.handlers["get_attachment"] = lambda args: tool_result(
        {"url": "https://files.example/abc", "expiresAt": "soon"}
    )
    server.handlers["get_note"] = lambda args: tool_result(
        {
            "resources": [
                {"hash": "abc123", "filename": "scan.pdf", "mime": "application/pdf"}
            ]
        }
    )
    requested: List[str] = []

    def stream(method, url, **kwargs):
        requested.append(url)
        return FakeStream([b"12", b"345"])

    monkeypatch.setattr(client_mod.httpx, "stream", stream)
    (tmp_path / "scan.pdf").write_bytes(b"old")
    res = run(make_client().download_attachment("N1", "ABC123", str(tmp_path)))
    assert server.calls_to("get_attachment") == [{"noteId": "N1", "hash": "abc123"}]
    assert requested == ["https://files.example/abc"]
    saved = Path(res["result"]["path"])
    assert saved.name == "scan (1).pdf" and saved.read_bytes() == b"12345"
    assert res["result"]["size"] == 5


# ── ENML ────────────────────────────────────────────────────────────────


def test_text_to_enml_markdown_and_escaping():
    enml = text_to_enml(
        "# Title\nQ&A <now> with **bold**, *it* and [link](https://x.com/?a=1&b=2)\n\n"
        "- one\n- [x] done\n1. first\n> quote\n---\n```\na < b\n```"
    )
    assert enml == (
        "<h1>Title</h1>"
        '<div>Q&amp;A &lt;now&gt; with <b>bold</b>, <i>it</i> and <a href="https://x.com/?a=1&amp;b=2">link</a></div>'
        "<div><br/></div>"
        "<ul><li>one</li></ul>"
        '<div><en-todo checked="true"/>done</div>'
        "<ol><li>first</li></ol>"
        "<blockquote>quote</blockquote>"
        "<hr/>"
        "<pre>a &lt; b</pre>"
    )
    assert (
        text_to_enml("a\n\nb", markdown=False)
        == "<div>a</div><div><br/></div><div>b</div>"
    )
    # snake_case and arithmetic are not emphasis; overlapping markup falls back.
    assert text_to_enml("snake_case 2*3*4") == "<div>snake_case 2*3*4</div>"
    assert text_to_enml("**a *b** c*") == "<div>**a *b** c*</div>"


def test_enml_to_text():
    enml = (
        '<?xml version="1.0"?><!DOCTYPE en-note SYSTEM "x"><en-note>'
        "<h2>Plan</h2><div>Line &amp; more</div><div><br/></div>"
        '<div><a href="https://x.com">site</a></div>'
        '<en-media hash="h1" type="image/png"/></en-note>'
    )
    assert enml_to_text(enml) == (
        "Plan\nLine & more\n\nsite (https://x.com)\n[attachment image/png h1]"
    )
