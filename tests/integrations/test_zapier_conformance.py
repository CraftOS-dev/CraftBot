"""Zapier provider conformance + client tests.

No network: httpx runs against a mock transport with a stand-in for Zapier's
hosted server that knows the documented inputs of its tools. What is real:
the two modes, input names read from the tool list, finding a run's output,
and the wording when something is missing.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.zapier import ZapierProvider
from craftos_integrations.providers.zapier.client import HOST, HOSTED, _seek, fit

from ._fake_api import FakeApi, check_inputs, error
from .conformance import ProviderConformance

CRED = {"kind": "oauth", "access_token": "t1", "user_id": "u1", "email": "ada@acme.com"}
TOKEN = {"kind": "token", "access_token": "ct_1"}
RUN = {"app", "action", "instructions", "params", "output", "connection_id"}
ZAP, DRAFT = {"workflow_id"}, {"workflow_id", "draft_id"}
# Documented by Zapier's partners; the ones for Zaps follow its SDK's words.
TOOLS = {
    "inspect_zapier_actions": {
        "action",
        "connection_id",
        "enum_cursor",
        "enum_property",
        "enum_search",
        "params",
        "selected_api",
        "tool_name",
    },
    "discover_zapier_actions": {"app"},
    "enable_zapier_action": {"app", "action"},
    "disable_zapier_action": {"app", "action"},
    "auto_provision_mcp": set(),
    "execute_zapier_read_action": RUN,
    "execute_zapier_write_action": RUN,
    "list_zapier_connections": {"selected_api", "cursor", "include_shared", "limit"},
    "manage_zapier_connections": {"selected_api", "connection_id", "action"},
    "get_configuration_url": set(),
    "list_zapier_skills": set(),
    "get_zapier_skill": {"name"},
    "create_zapier_skill": {"name", "description", "skillDefinition"},
    "update_zapier_skill": {"name", "description", "skillDefinition", "newName"},
    "delete_zapier_skill": {"name"},
    "list_workflows": {"limit", "cursor"},
    "get_workflow": ZAP,
    "create_workflow": {"name", "description"},
    "import_zap_to_workflow": {"zapId"},
    "update_workflow": {*ZAP, "name", "description"},
    "delete_workflow": ZAP,
    "enable_workflow": ZAP,
    "disable_workflow": ZAP,
    "run_workflow": {*ZAP, "input"},
    "list_workflow_versions": ZAP,
    "get_workflow_version": {*ZAP, "version_id"},
    "create_workflow_draft": ZAP,
    "list_workflow_drafts": ZAP,
    "get_workflow_draft": DRAFT,
    "update_workflow_draft": {*DRAFT, "source_files", "trigger"},
    "run_workflow_draft": {*DRAFT, "input"},
    "publish_workflow_draft": DRAFT,
    "discard_workflow_draft": DRAFT,
    "list_workflow_runs": {*ZAP, "kind", "limit"},
    "check_workflow_run": {"runId"},
    "get_run_output": {"durable_run_id", "include_results"},
    "get_trigger_run": {"trigger_id"},
    "search_triggers": {"app"},
    "get_trigger_fields": {"app", "trigger", "connection_id", "inputs"},
    "get_trigger_field_choices": {"app", "trigger", "field", "connection_id", "inputs"},
}


class Hosted:
    """``answers[tool]`` is a value or a function of the inputs."""

    def __init__(self, api) -> None:
        self.tools = {n: {i: {} for i in sorted(s)} for n, s in TOOLS.items()}
        choice = {"enum": ["add_connection", "set_default"]}
        self.tools["manage_zapier_connections"]["action"] = choice
        self.answers, self.asked = {}, []
        api.on("POST", HOSTED, self)

    def __call__(self, request):
        body = json.loads(request.content)
        method, params = body["method"], body.get("params") or {}
        if method == "notifications/initialized":
            return httpx.Response(202)
        result = {}
        if method == "tools/list":
            result["tools"] = [
                {
                    "name": n,
                    "description": f"About {n}",
                    "inputSchema": {"properties": s},
                }
                for n, s in self.tools.items()
            ]
        if method == "tools/call":
            name, given = params["name"], params["arguments"]
            assert set(given) <= set(self.tools[name]), (name, given)
            self.asked.append((name, given))
            answer = self.answers.get(name, {"ok": 1})
            answer = answer(given) if callable(answer) else answer
            if isinstance(answer, Exception):
                result = {
                    "isError": True,
                    "content": [{"type": "text", "text": str(answer)}],
                }
            else:
                result["content"] = [{"type": "text", "text": json.dumps(answer)}]
        return {"jsonrpc": "2.0", "id": body["id"], "result": result}


@pytest.fixture
def api(monkeypatch):
    return FakeApi(monkeypatch)


@pytest.fixture
def hosted(api):
    return Hosted(api)


@pytest.fixture
def zapier(hosted):
    return ZapierProvider().build_client(dict(CRED), lambda _c: None)


class TestZapierConformance(ProviderConformance):
    provider = ZapierProvider()
    credential_fixtures = [CRED, TOKEN, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(ZapierProvider())


def test_every_action_uses_inputs_its_tool_has(hosted, zapier):
    """The stand-in refuses anything else."""
    hosted.answers["check_workflow_run"] = {"durable_run_id": "dr1"}
    for op in ZapierProvider().operations():
        full = {k: s["example"] for k, s in op.input_schema.items()}
        needed = {k: v for k, v in full.items() if op.input_schema[k]["required"]}
        if op.name == "call_zapier_tool":
            full = needed = {"name": "get_configuration_url"}
        for given in (full, needed):
            if op.name.startswith("update_") and given is needed:
                continue
            result = asyncio.run(op.fn(zapier, dict(given)))
            assert result["status"] == "success", (op.name, result)
    zapier.set_zap_on("w1", on=False)
    assert {name for name, _given in hosted.asked} == set(TOOLS)


def test_connect_by_sign_in(api, zapier):
    assert provider_metadata(ZapierProvider())["auth_type"] == "both"
    me = {"sub": "U-9", "name": "Ada", "email": "ada@acme.com"}
    api.on("GET", f"{HOST}/api/v1/oauth/userinfo", me)
    credential = {"kind": "oauth"}
    ZapierProvider()._who(zapier, credential)
    assert ZapierProvider().identity_of(credential) == "u-9"
    api.on("GET", f"{HOST}/api/v1/oauth/userinfo", {})
    with pytest.raises(ValueError, match="did not say who signed in"):
        ZapierProvider()._who(zapier, credential)


def test_connect_with_a_token(api, hosted):
    provider = ZapierProvider()
    good, message, credential = provider.verify_token({"token": "ct_1"})
    assert good and message == "Zapier connected: Zapier server"
    assert provider.identity_of(credential).startswith("server:")
    api.on("POST", HOSTED, error(401, {"error": "invalid_token"}))
    assert (
        "did not accept the connection token"
        in provider.verify_token({"token": "x"})[1]
    )


# ── modes and missing tools ─────────────────────────────────────────────


def test_a_managed_server(hosted, zapier):
    hosted.tools = {"slack_send_message": {"instructions": {"type": "string"}}}
    assert zapier.get_account()["result"]["mode"] == "managed"
    with pytest.raises(ValueError, match="is in managed mode"):
        zapier.list_actions()
    [tool] = zapier.list_tools("slack")["result"]["tools"]
    assert tool["name"] == "slack_send_message" and "instructions" in tool["inputs"]
    assert zapier.call_tool("slack_send_message", {"instructions": "hi"})["ok"]
    with pytest.raises(ValueError, match="no tool 'x'"):
        zapier.call_tool("x")


def test_an_account_that_cannot_build_zaps(hosted, zapier):
    del hosted.tools["create_workflow"]
    with pytest.raises(ValueError, match="Next Gen Zaps"):
        zapier.create_zap("x")
    assert zapier.get_account()["result"]["can_build_zaps"] is False


def test_an_action_that_is_not_enabled(hosted, zapier):
    said = ValueError("Action channel_message is not enabled for slack.")
    hosted.answers["execute_zapier_write_action"] = said
    with pytest.raises(ValueError, match=r"not enabled for slack\. Enable it with"):
        zapier.run_action("slack", "channel_message", "Say hi")


# ── inputs ──────────────────────────────────────────────────────────────


def test_inputs_take_the_names_of_the_tool():
    schema = {"properties": {"workflowId": {}, "draftId": {}, "input": {}}}
    given = {"zap": "w1", "draft": "d1", "inputs": {"a": 1}, "page": "c", "name": None}
    assert fit(schema, given) == {
        "workflowId": "w1",
        "draftId": "d1",
        "input": {"a": 1},
    }
    # One id is enough for a tool with a plain "id"; two never share it.
    assert fit({"properties": {"id": {}}}, {"zap": "w1"}) == {"id": "w1"}
    assert fit({}, {"zap": "w1"}) == {"workflow_id": "w1"}


def test_actions_of_one_app(hosted, zapier):
    hosted.answers["inspect_zapier_actions"] = {
        "actions": [
            {"app": "Google Sheets", "action": "add_row"},
            {"app": "Slack", "action": "channel_message"},
        ],
        "total": 2,
    }
    found = zapier.list_actions("google_sheets")["result"]
    assert [a["action"] for a in found["actions"]] == ["add_row"]


def test_running_an_action(hosted, zapier):
    zapier.run_action("slack", "message", "Say hi", {"channel": "C1"})
    name, given = hosted.asked[-1]
    assert name == "execute_zapier_write_action"
    assert given == {
        "app": "slack",
        "action": "message",
        "instructions": "Say hi",
        "params": {"channel": "C1"},
        "output": "Everything the action returns.",
    }


def test_connecting_an_app_or_choosing_a_default(hosted, zapier):
    zapier.connect_app("SlackCLIAPI")
    assert hosted.asked[-1][1] == {
        "selected_api": "SlackCLIAPI",
        "action": "add_connection",
    }
    zapier.set_default_connection("SlackCLIAPI", "7")
    assert hosted.asked[-1][1] == {
        "selected_api": "SlackCLIAPI",
        "connection_id": "7",
        "action": "set_default",
    }


def test_saving_a_draft_checks_the_names(hosted, zapier):
    zapier.save_draft("w1", "d1", {"source_files": {"a.ts": "x"}})
    assert hosted.asked[-1][1] == {
        "source_files": {"a.ts": "x"},
        "workflow_id": "w1",
        "draft_id": "d1",
    }
    with pytest.raises(ValueError, match="no 'code'. It takes: draft_id, source_files"):
        zapier.save_draft("w1", "d1", {"code": "x"})


# ── runs ────────────────────────────────────────────────────────────────


def test_a_run_comes_with_its_output(hosted, zapier):
    hosted.answers["check_workflow_run"] = {
        "run": {"status": "failed", "durableRunId": "dr9"}
    }
    hosted.answers["get_run_output"] = {"error": "No channel"}
    found = zapier.get_run("r1")["result"]
    assert found["output"] == {"error": "No channel"}
    assert hosted.asked == [
        ("check_workflow_run", {"runId": "r1"}),
        ("get_run_output", {"durable_run_id": "dr9"}),
    ]
    hosted.answers["check_workflow_run"] = {
        "run": {"status": "queued", "durableRunId": None}
    }
    assert "output" not in zapier.get_run("r1")["result"]


def test_seek():
    assert _seek({"a": [{"durable_run_id": "x"}]}, "durablerunid") == "x"
    assert _seek({"durable_run_id": None}, "durablerunid") == ""
