"""Higgsfield provider conformance + client and connect tests.

No network: Higgsfield's hosted API is faked at the client's transport (a
small JSON-RPC server answering initialize, tools/list and tools/call, plus
the presigned upload and result download URLs). What is real: session setup,
token refresh on a 401, SSE framing, no-retry on writes, argument fitting
against the live tool schemas, the ``params`` wrapping of generation tools,
waiting on jobs, the upload, download, element deletion and TikTok flows,
and the sign-in flow.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx
import pytest

import craftos_integrations.providers.higgsfield.client as client_mod
import craftos_integrations.providers.higgsfield.provider as provider_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.higgsfield import HiggsfieldProvider
from craftos_integrations.providers.higgsfield.client import (
    MCP_URL,
    RESOURCE,
    TOKEN_URL,
    HiggsfieldClient,
    HiggsfieldRegistration,
    fit_arguments,
    identity_from_tokens,
    job_ids_in,
    medias,
    parse_rpc_body,
    result_urls,
    shape_tool_result,
)

from .conformance import ProviderConformance

CRED = {
    "access_token": "hf-access",
    "refresh_token": "hf-refresh",
    "token_expiry": 9999999999.0,
    "client_id": "client-123",
    "user_id": "user_2AbC",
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
    }


PARAMS = schema("params", "context", required=("params",))

# Tool schemas shaped like Higgsfield's live tool list.
TOOLS: Dict[str, Dict[str, Any]] = {
    "generate_image": PARAMS,
    "generate_video": PARAMS,
    "generate_audio": PARAMS,
    "generate_3d": schema("params", required=("params",)),
    "generate_image_batch": schema("requests", "context", required=("requests",)),
    "generate_video_batch": schema("requests", "context", required=("requests",)),
    "generate_audio_batch": schema("requests", "context", required=("requests",)),
    "estimate_image_cost": PARAMS,
    "estimate_video_cost": PARAMS,
    "estimate_audio_cost": PARAMS,
    "upscale_image": schema("params", required=("params",)),
    "upscale_video": schema("params", required=("params",)),
    "remove_background": schema("params", required=("params",)),
    "outpaint_image": schema("params", required=("params",)),
    "reframe": schema("params", required=("params",)),
    "motion_control": schema("params", required=("params",)),
    "voice_change": schema("params", required=("params",)),
    "dubbing": schema("params", required=("params",)),
    "job_status": schema(
        "jobId", "folder_id", "raw_data", "source", "sync", required=("jobId",)
    ),
    "show_generations": schema("cursor", "only_completed", "size", "type"),
    "media_upload": schema("content_type", "filename", "files", "method"),
    "media_confirm": schema("type", "media_id", "media_ids", required=("type",)),
    "media_import_url": schema("url", "type", required=("url",)),
    "show_medias": schema("cursor", "size", "type"),
    "models_explore": schema(
        "action",
        "after",
        "context",
        "input",
        "limit",
        "model_id",
        "query",
        "type",
        "unlim",
        required=("action",),
    ),
    "list_voices": schema("cursor", "size"),
    "presets_show": schema(),
    "animation_actions": schema("after", "category", "group", "limit", "query"),
    "show_characters": schema(
        "action",
        "cursor",
        "images",
        "medias",
        "name",
        "size",
        "soul_id",
        "status",
        "type",
    ),
    "show_reference_elements": schema(
        "action",
        "category",
        "cursor",
        "description",
        "element_id",
        "medias",
        "name",
        "size",
    ),
    "elements_delete": schema(
        "everywhere",
        "operation",
        "element_ids",
        "expected_fingerprint",
        "folder_id",
        "scope",
        required=("everywhere", "operation"),
    ),
    "create_voice_from_confirmed_audio": schema(
        "audio_media_id", "name", "description", required=("audio_media_id", "name")
    ),
    "balance": schema(),
    "transactions": schema("cursor", "size"),
    "list_workspaces": schema(),
    "select_workspace": schema("clear", "workspace_id"),
    "show_plans_and_credits": schema("intent"),
    "video_analysis_create": schema("video_input_id", "youtube_url"),
    "video_analysis_status": schema("video_analyze_id", required=("video_analyze_id",)),
    "video_analysis_jobs": schema("cursor", "size"),
    "virality_predictor": schema("action", "params", required=("action", "params")),
    "personal_clipper_create": schema(
        "urls", "clip_aspect", "clips_num", "subtitle_font", required=("urls",)
    ),
    "personal_clipper_status": schema("row_id", required=("row_id",)),
    "personal_clipper_jobs": schema("cursor", "limit"),
    "tiktok_accounts": schema(),
    "tiktok_connect": schema("name"),
    "tiktok_prepare_publish": schema(
        "connector_id",
        "media_type",
        "mode",
        "video_url",
        "photo_images",
        "title",
        "description",
        "privacy_level",
        "is_aigc",
        "allow_comment",
        required=("connector_id", "media_type", "mode"),
    ),
    "tiktok_publish": schema(
        "connector_id",
        "media_type",
        "mode",
        "publish_session_id",
        "publish_token",
        "privacy_level",
        "title",
        "description",
        "is_aigc",
        required=(
            "connector_id",
            "media_type",
            "mode",
            "publish_session_id",
            "publish_token",
        ),
    ),
    "tiktok_publish_status": schema(
        "connector_id", "publish_id", required=("connector_id", "publish_id")
    ),
    "list_websites": schema(),
}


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


def tool_result(payload: Any) -> Dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload)}],
        "structuredContent": payload,
    }


def tool_error(text: str) -> Dict[str, Any]:
    return {"isError": True, "content": [{"type": "text", "text": text}]}


class FakeHiggsfield:
    """Higgsfield's hosted API: one JSON-RPC endpoint plus upload URLs."""

    def __init__(self):
        self.handlers: Dict[str, Callable[[Dict], Any]] = {}
        self.calls: List[Tuple[str, Dict[str, Any]]] = []
        self.methods: List[str] = []
        self.puts: List[Tuple[str, Dict[str, str], bytes]] = []
        self.initialize_status: List[int] = []
        self.call_status: List[int] = []
        self.token_posts: List[Dict[str, Any]] = []
        self.tokens_seen: List[str] = []
        self.tools = dict(TOOLS)

    def post(self, url, json=None, data=None, headers=None, content=None, timeout=None):
        headers = headers or {}
        if url == TOKEN_URL:
            self.token_posts.append(dict(data or {}))
            return FakeResponse(
                200,
                {
                    "access_token": "hf-fresh",
                    "refresh_token": "hf-refresh-2",
                    "expires_in": 3600,
                },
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

    def put(self, url, content=None, headers=None, timeout=None):
        self.puts.append((url, dict(headers or {}), content or b""))
        return FakeResponse(200, None)

    def calls_to(self, name: str) -> List[Dict[str, Any]]:
        return [args for n, args in self.calls if n == name]


@pytest.fixture
def server(monkeypatch):
    fake = FakeHiggsfield()
    monkeypatch.setattr(client_mod.httpx, "post", fake.post)
    monkeypatch.setattr(client_mod.httpx, "put", fake.put)
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)

    async def no_sleep(seconds):
        return None

    monkeypatch.setattr(client_mod.asyncio, "sleep", no_sleep)
    return fake


def make_client(
    cred: Optional[Dict[str, Any]] = None, persisted: Optional[List] = None
):
    client = HiggsfieldClient()
    sink = persisted if persisted is not None else []
    client.bind_credential(dict(cred or CRED), sink.append)
    return client


def completed_job(job_id: str, url: str = "https://cdn.higgsfield.ai/out/a.png"):
    return tool_result(
        {
            "id": job_id,
            "status": "completed",
            "model": "gpt_image_2",
            "type": "image",
            "results": {"min": {"url": url + "?thumb"}, "raw": {"url": url}},
        }
    )


class TestHiggsfieldConformance(ProviderConformance):
    provider = HiggsfieldProvider()
    credential_fixtures = [CRED, {"user_id": " ABC "}, {}]


# ── identity and connect UI ─────────────────────────────────────────────


def _jwt(claims: Dict[str, Any]) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"h.{body}.s"


def test_identity_and_default_alias():
    provider = HiggsfieldProvider()
    assert provider.identity_of(CRED) == "user_2abc"
    assert provider.identity_of({}) is None
    assert provider.identity_of(None) is None
    assert provider.default_alias(CRED) == "Ada@Example.com"
    assert provider.default_alias({"name": "Ada"}) == "Ada"


def test_identity_comes_from_the_id_token():
    who = identity_from_tokens(
        {
            "id_token": _jwt(
                {
                    "sub": "user_9",
                    "email": "a@b.com",
                    "given_name": "Ada",
                    "family_name": "L",
                }
            ),
            "access_token": "opaque",
        }
    )
    assert who == {"user_id": "user_9", "email": "a@b.com", "name": "Ada L"}
    assert (
        identity_from_tokens({"access_token": _jwt({"sub": "user_1"})})["user_id"]
        == "user_1"
    )


def test_connect_ui_is_one_click_sign_in():
    meta = provider_metadata(HiggsfieldProvider())
    assert meta["auth_type"] == "oauth"
    assert meta["fields"] == []
    assert meta["supports_listening"] is False
    assert any("credits" in step.lower() for step in meta["connect_help"])


def test_operation_inputs_match_client_signatures():
    client = make_client()
    ops = HiggsfieldProvider().operations()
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
    umbrella = [op for op in ops if "higgsfield" in op.tags]
    assert 15 <= len(umbrella) <= 25


def test_every_tool_the_client_calls_is_a_higgsfield_tool():
    """Each tool name the client sends is one Higgsfield's server lists."""
    source = inspect.getsource(client_mod.HiggsfieldClient)
    called = set(re.findall(r'self\.(?:tool|_params_tool)\(\s*"([a-z0-9_]+)"', source))
    assert len(called) >= 40
    assert called <= set(TOOLS), called - set(TOOLS)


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
    return store, removed, registrations


def test_sign_in_registers_once_and_uses_pkce_with_resource(login_env):
    store, removed, registrations = login_env
    FakeFlow.result = {
        "access_token": "tok",
        "refresh_token": "ref",
        "expires_in": 3600,
        "raw": {"id_token": _jwt({"sub": "User_777", "email": "a@b.com"})},
    }
    provider = HiggsfieldProvider()
    identity, cred, message = run(provider.run_login())
    assert identity == "user_777"
    assert cred["client_id"] == "client-1" and cred["refresh_token"] == "ref"
    assert cred["email"] == "a@b.com" and cred["token_expiry"] > 0
    assert "a@b.com" in message
    flow = FakeFlow.instances[0].kwargs
    assert flow["use_pkce"] is True
    assert flow["client_id_literal"] == "client-1"
    assert flow["extra_auth_params"] == {"resource": RESOURCE}
    assert flow["token_extra_params"] == {"resource": RESOURCE}
    assert set(flow["scopes"].split()) == {"openid", "email", "offline_access"}
    run(provider.run_login())
    assert len(registrations) == 1
    assert isinstance(store[client_mod.REGISTRATION_FILE], HiggsfieldRegistration)


def test_failed_sign_in_drops_the_registration(login_env):
    store, removed, registrations = login_env
    FakeFlow.result = {"error": "invalid_client"}
    identity, cred, message = run(HiggsfieldProvider().run_login())
    assert cred is None and "invalid_client" in message
    assert removed == [client_mod.REGISTRATION_FILE]


# ── transport ───────────────────────────────────────────────────────────


def test_session_opens_once_and_reuses_session_id(server):
    client = make_client()
    run(client.get_balance())
    run(client.list_workspaces())
    assert server.methods.count("initialize") == 1
    assert server.methods.count("tools/list") == 1


def test_401_on_session_refreshes_once_and_retries(server):
    persisted: List[Dict[str, Any]] = []
    client = make_client(persisted=persisted)
    server.initialize_status = [401]
    res = run(client.get_balance())
    assert res["ok"] is True
    assert server.token_posts[0]["grant_type"] == "refresh_token"
    assert server.token_posts[0]["client_id"] == "client-123"
    assert server.token_posts[0]["resource"] == RESOURCE
    assert persisted[-1]["access_token"] == "hf-fresh"
    assert persisted[-1]["refresh_token"] == "hf-refresh-2"
    assert server.tokens_seen[-1] == "Bearer hf-fresh"


def test_expired_token_refreshes_before_the_call(server):
    client = make_client({**CRED, "token_expiry": 1.0})
    run(client.get_balance())
    assert len(server.token_posts) == 1
    assert server.tokens_seen[0] == "Bearer hf-fresh"


def test_a_dead_sign_in_stops_after_one_refresh(server, monkeypatch):
    def refused(url, json=None, data=None, headers=None, **kw):
        if url == TOKEN_URL:
            server.token_posts.append(dict(data or {}))
            return FakeResponse(400, {"error": "invalid_grant"})
        server.methods.append(json.get("method"))
        return FakeResponse(401, {"error": "Unauthorized"})

    monkeypatch.setattr(client_mod.httpx, "post", refused)
    res = run(make_client().generate_image("a cat", wait=False))
    assert "Reconnect Higgsfield" in res["error"]
    assert len(server.token_posts) == 1
    assert "tools/call" not in server.methods


def test_reads_retry_server_errors_but_writes_go_out_once(server):
    client = make_client()
    run(client.get_balance())  # open the session and read the tool list
    server.call_status = [503, 200]
    assert run(client.get_balance())["ok"] is True
    assert len(server.calls_to("balance")) == 3
    server.call_status = [503, 200]
    res = run(client.generate_image("a red bicycle", wait=False))
    assert "error" in res
    assert len(server.calls_to("generate_image")) == 1


def test_a_timed_out_write_points_at_the_history(server, monkeypatch):
    client = make_client()
    run(client.get_balance())

    def slow(*args, **kwargs):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(client_mod.httpx, "post", slow)
    res = run(client.generate_video("a drone shot"))
    assert "list_higgsfield_generations" in res["error"]


def test_sse_response_is_parsed():
    body = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":7,"result":{"ok":1}}\n\n'
    )
    assert parse_rpc_body("text/event-stream", body, 7) == {
        "jsonrpc": "2.0",
        "id": 7,
        "result": {"ok": 1},
    }


def test_tool_result_shapes():
    assert shape_tool_result(
        tool_error("Out of credits. Recovery: show_plans_and_credits")
    ) == {"error": "Out of credits. Recovery: show_plans_and_credits"}
    assert shape_tool_result(tool_result({"a": 1})) == {"ok": True, "result": {"a": 1}}
    plain = {"content": [{"type": "text", "text": "hello"}]}
    assert shape_tool_result(plain) == {"ok": True, "result": "hello"}


def test_fit_arguments():
    declared = schema("a", "b")
    assert fit_arguments(declared, {"a": 1, "z": 2}) == ({"a": 1}, ["z"])
    assert fit_arguments({"type": "object"}, {"z": 2}) == ({"z": 2}, [])
    assert fit_arguments(None, {"z": 2}) == ({"z": 2}, [])


def test_missing_tool_is_reported(server):
    server.tools.pop("dubbing")
    res = run(make_client().dub_video("v1", "spa"))
    assert "does not offer 'dubbing'" in res["error"]
    assert server.calls_to("dubbing") == []


def test_failed_call_lists_accepted_arguments(server):
    server.handlers["video_analysis_status"] = lambda a: tool_error("not found")
    res = run(make_client().get_video_analysis("x"))
    assert res["error"] == "not found"
    assert res["details"]["accepted_arguments"] == ["video_analyze_id"]


# ── generation ──────────────────────────────────────────────────────────


def test_medias_normalizes_ids_and_objects():
    assert medias("m1") == [{"value": "m1", "role": "image"}]
    assert medias([{"id": "j1", "role": "start_image"}, "", {"x": 1}]) == [
        {"value": "j1", "role": "start_image"}
    ]
    assert medias(["a"], "audio") == [{"value": "a", "role": "audio"}]


def test_generate_image_wraps_params_and_waits_for_the_result(server):
    states = iter(["in_progress", "completed"])

    def status(args):
        state = next(states)
        if state == "completed":
            return completed_job(args["jobId"])
        return tool_result(
            {"id": args["jobId"], "status": state, "poll_after_seconds": 2}
        )

    server.handlers["generate_image"] = lambda a: tool_result(
        {
            "jobs": [{"job_id": "job-1", "status": "queued"}],
            "adjustments": {"model": "gpt_image_2"},
        }
    )
    server.handlers["job_status"] = status
    res = run(
        make_client().generate_image(
            "a red bicycle",
            aspect_ratio="16:9",
            references=["m1"],
            options={"quality": "high"},
        )
    )
    params = server.calls_to("generate_image")[0]["params"]
    assert params == {
        "model": "auto",
        "prompt": "a red bicycle",
        "aspect_ratio": "16:9",
        "medias": [{"value": "m1", "role": "image"}],
        "quality": "high",
    }
    out = res["result"]
    assert out["job_ids"] == ["job-1"] and out["all_done"] is True
    assert out["jobs"][0]["urls"] == ["https://cdn.higgsfield.ai/out/a.png"]
    assert out["submission"]["adjustments"] == {"model": "gpt_image_2"}


def test_generate_video_returns_at_once_with_frame_roles(server):
    server.handlers["generate_video"] = lambda a: tool_result(
        {"job_id": "v-1", "status": "queued"}
    )
    res = run(
        make_client().generate_video("a drone shot", duration=5, start_image="img-1")
    )
    params = server.calls_to("generate_video")[0]["params"]
    assert params["medias"] == [{"value": "img-1", "role": "start_image"}]
    assert params["duration"] == 5 and params["model"] == "auto"
    assert res["result"]["job_ids"] == ["v-1"] and "jobs" not in res["result"]
    assert server.calls_to("job_status") == []


def test_quote_ref_generates_exactly_the_quote(server):
    run(make_client().generate_video("ignored", quote_ref="q-9"))
    assert server.calls_to("generate_video")[0] == {"params": {"ref": "q-9"}}


def test_audio_defaults_to_seed_audio_with_a_preset_voice(server):
    run(make_client().generate_audio("Hello there", voice_id="v-1", wait=False))
    params = server.calls_to("generate_audio")[0]["params"]
    assert params == {
        "model": "seed_audio",
        "prompt": "Hello there",
        "voice_id": "v-1",
        "voice_type": "preset",
    }


def test_batch_indexes_requests(server):
    server.handlers["generate_image_batch"] = lambda a: tool_result(
        {"jobs": [{"index": 0, "job_id": "a"}, {"index": 1, "job_id": "b"}]}
    )
    res = run(
        make_client().generate_batch(
            "image", [{"prompt": "one"}, {"prompt": "two", "medias": ["m1"]}]
        )
    )
    requests = server.calls_to("generate_image_batch")[0]["requests"]
    assert requests[0] == {"index": 0, "params": {"prompt": "one", "model": "auto"}}
    assert requests[1]["params"]["medias"] == [{"value": "m1", "role": "image"}]
    assert res["result"]["job_ids"] == ["a", "b"]
    assert "error" in run(make_client().generate_batch("gif", [{}]))


def test_estimate_cost_routes_by_kind(server):
    client = make_client()
    run(client.estimate_cost("video", {"prompt": "x", "duration": 5}))
    assert server.calls_to("estimate_video_cost")[0] == {
        "params": {"prompt": "x", "duration": 5}
    }
    run(client.estimate_cost("3d", {"model": "image_to_3d", "medias": ["m1"]}))
    assert server.calls_to("generate_3d")[0]["params"]["get_cost"] is True
    assert "error" in run(client.estimate_cost("nope", {"a": 1}))


def test_editing_tools_send_their_fields(server):
    client = make_client()
    run(client.cut_out_background("m1", wait=False))
    assert server.calls_to("remove_background")[0] == {
        "params": {"media_id": "m1", "media_type": "image"}
    }
    run(client.reframe_video("v1", "9:16", wait=False))
    assert server.calls_to("reframe")[0]["params"]["medias"] == [
        {"value": "v1", "role": "video"}
    ]
    run(client.upscale_image("i1", 1024, 768, wait=False))
    assert server.calls_to("upscale_image")[0]["params"] == {
        "image_id": "i1",
        "width": 1024,
        "height": 768,
    }
    run(client.change_voice("v1", "voice-1"))
    assert server.calls_to("voice_change")[0]["params"]["voice_type"] == "preset"


# ── jobs, media, downloads ──────────────────────────────────────────────


def test_job_helpers():
    assert job_ids_in({"jobs": [{"id": "a"}, {"job_id": "b"}]}) == ["a", "b"]
    assert job_ids_in({"job_id": "c", "status": "queued"}) == ["c"]
    assert job_ids_in({"id": "d", "status": "queued"}) == ["d"]
    job = {
        "results": [
            {"thumbnail_url": "https://cdn/t.jpg", "url": "https://cdn/full.mp4"},
            {"preview": {"url": "https://cdn/p.jpg"}},
        ]
    }
    assert result_urls(job) == ["https://cdn/full.mp4"]
    assert result_urls({"results": {"min": {"url": "https://cdn/m.png"}}}) == [
        "https://cdn/m.png"
    ]


def test_wait_for_jobs_stops_at_the_timeout(server):
    server.handlers["job_status"] = lambda a: tool_result(
        {"id": a["jobId"], "status": "in_progress"}
    )
    res = run(make_client().wait_for_jobs(["j1"], timeout_seconds=0))
    assert res["result"]["all_done"] is False
    assert res["result"]["still_running"] == ["j1"]
    assert server.calls_to("job_status")[0] == {"jobId": "j1", "sync": True}


def test_upload_file_runs_the_whole_flow(server, tmp_path):
    photo = tmp_path / "photo.png"
    photo.write_bytes(b"PNGDATA")
    server.handlers["media_upload"] = lambda a: tool_result(
        {
            "media_id": "m-1",
            "upload_url": "https://upload.higgsfield.ai/put/1",
            "url": "https://cdn/m-1.png",
        }
    )
    server.handlers["media_confirm"] = lambda a: tool_result(
        {"id": "m-1", "status": "confirmed"}
    )
    res = run(make_client().upload_file(str(photo)))
    assert server.calls_to("media_upload")[0] == {
        "filename": "photo.png",
        "content_type": "image/png",
    }
    assert server.puts == [
        (
            "https://upload.higgsfield.ai/put/1",
            {"Content-Type": "image/png"},
            b"PNGDATA",
        )
    ]
    assert server.calls_to("media_confirm")[0] == {"type": "image", "media_id": "m-1"}
    assert res["result"]["media_id"] == "m-1" and res["result"]["type"] == "image"
    assert "error" in run(make_client().upload_file(str(tmp_path / "missing.png")))


class FakeStream:
    def __init__(self, body: bytes, ctype: str):
        self.status_code = 200
        self.headers = {"content-type": ctype}
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_bytes(self):
        yield self._body


def test_download_results_saves_the_files(server, tmp_path, monkeypatch):
    server.handlers["job_status"] = lambda a: completed_job(a["jobId"])
    monkeypatch.setattr(
        client_mod.httpx,
        "stream",
        lambda method, url, **kw: FakeStream(b"IMG", "image/png"),
    )
    res = run(make_client().download_results("job-1", str(tmp_path / "out")))
    files = res["result"]["files"]
    assert len(files) == 1 and files[0]["bytes"] == 3
    assert (tmp_path / "out" / "a.png").read_bytes() == b"IMG"
    assert "save_dir" in run(make_client().download_results("job-1", ""))["error"]


def test_download_refuses_a_running_job(server, tmp_path):
    server.handlers["job_status"] = lambda a: tool_result(
        {"id": "j", "status": "queued"}
    )
    assert (
        "still queued"
        in run(make_client().download_results("j", str(tmp_path)))["error"]
    )


# ── characters, elements, TikTok, other tools ───────────────────────────


def test_train_character_needs_five_to_twenty_photos(server):
    client = make_client()
    assert "5-20" in run(client.train_character("Maya", ["a"]))["error"]
    run(client.train_character("Maya", [f"m{i}" for i in range(5)]))
    sent = server.calls_to("show_characters")[0]
    assert sent["action"] == "train" and len(sent["images"]) == 5


def test_delete_element_previews_then_executes_with_the_fingerprint(server):
    def delete(args):
        if args.get("expected_fingerprint"):
            return tool_result({"deleted": 1})
        return tool_result({"preview": {"count": 1}, "expected_fingerprint": "fp-1"})

    server.handlers["elements_delete"] = delete
    res = run(make_client().delete_element("e-1"))
    first, second = server.calls_to("elements_delete")
    assert first == {
        "operation": "elements",
        "everywhere": True,
        "element_ids": ["e-1"],
    }
    assert second["expected_fingerprint"] == "fp-1"
    assert res["result"] == {"deleted": 1}


def test_clone_voice_uploads_audio_first(server, tmp_path):
    clip = tmp_path / "voice.mp3"
    clip.write_bytes(b"ID3")
    server.handlers["media_upload"] = lambda a: tool_result(
        {"media_id": "a-1", "upload_url": "https://upload.higgsfield.ai/put/2"}
    )
    run(make_client().clone_voice("Narrator", file_path=str(clip)))
    assert server.calls_to("media_confirm")[0]["type"] == "audio"
    assert server.calls_to("create_voice_from_confirmed_audio")[0] == {
        "audio_media_id": "a-1",
        "name": "Narrator",
    }


def test_tiktok_publish_reuses_the_prepare_token(server):
    server.handlers["tiktok_prepare_publish"] = lambda a: tool_result(
        {"publish_session_id": "s-1", "_meta": {"publish_token": "pt-1"}}
    )
    client = make_client()
    run(client.prepare_tiktok_post("c-1", "video", video_url="https://cdn/v.mp4"))
    assert server.calls_to("tiktok_prepare_publish")[0]["media_type"] == "VIDEO"
    run(client.publish_tiktok_post("c-1", "s-1", "VIDEO", title="Hi"))
    sent = server.calls_to("tiktok_publish")[0]
    assert sent["publish_token"] == "pt-1" and sent["mode"] == "UPLOAD_TO_DRAFT"
    assert (
        "prepare"
        in run(make_client().publish_tiktok_post("c-1", "s-9", "VIDEO"))["error"]
    )


def test_analysis_and_workspace_validation(server):
    client = make_client()
    assert "exactly one" in run(client.analyze_video())["error"]
    run(client.analyze_video(youtube_url="https://youtu.be/x"))
    assert server.calls_to("video_analysis_create")[0] == {
        "youtube_url": "https://youtu.be/x"
    }
    assert "workspace_id" in run(client.select_workspace())["error"]
    run(client.select_workspace(clear=True))
    assert server.calls_to("select_workspace")[0] == {"clear": True}


def test_other_tools_are_listed_described_and_called(server):
    client = make_client()
    listed = run(client.list_tools("websites"))["result"]
    assert [t["name"] for t in listed["tools"]] == ["list_websites"]
    described = run(client.describe_tool("tiktok_publish"))["result"]
    assert "publish_token" in described["input_schema"]["properties"]
    assert "no tool" in run(client.describe_tool("nope"))["error"]
    run(client.call_any_tool("list_websites", {}))
    assert server.calls_to("list_websites") == [{}]
