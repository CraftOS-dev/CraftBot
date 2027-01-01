"""n8n provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: addresses as
people copy them, old and new servers, starting workflows through webhooks and
chats, and what a failed execution says.
"""

from __future__ import annotations

import base64
import json

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.n8n import N8nProvider
from craftos_integrations.providers.n8n.client import (
    filter_of,
    moment,
    server_of,
    user_in,
    workflow_of,
    writable,
)

from ._fake_api import FakeApi, Seq, check_inputs, error
from .conformance import ProviderConformance

SERVER = "https://acme.app.n8n.cloud"
API = "/api/v1"
CRED = {"access_token": "k1", "url": SERVER, "user_id": "u1", "email": "ada@acme.com"}
WID = "aB3dE5gH7jK9mN1p"
ONE = f"{API}/workflows/{WID}"


def token(**claims):
    middle = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"e30.{middle.rstrip('=')}.sig"


def node(name, kind, **more):
    return {"id": name, "name": name, "type": kind, "parameters": {}, **more}


def webhook(path="orders", **params):
    return node(
        "Webhook",
        "n8n-nodes-base.webhook",
        webhookId="w-1",
        parameters={"path": path, "httpMethod": "POST", **params},
    )


def flow(*nodes, **more):
    return {
        "id": WID,
        "name": "Orders",
        "active": True,
        "nodes": list(nodes),
        "connections": {},
        "settings": {"executionOrder": "v1", "somethingNew": True},
        "createdAt": "2027-01-01",
        "tags": [],
        **more,
    }


def rows(*found, cursor=None):
    return {"data": list(found), "nextCursor": cursor}


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    listed = rows(
        {"id": WID, "name": "Orders", "active": True}, {"id": "2", "name": "Old"}
    )
    fake.on("GET", f"{API}/workflows", listed)
    fake.on("GET", ONE, flow(webhook()))
    fake.on("PUT", ONE, flow(webhook()))
    fake.on("GET", f"{API}/projects", rows({"id": "p1", "name": "Marketing"}))
    fake.on("GET", f"{API}/tags", rows({"id": "t1", "name": "live"}))
    fake.on("GET", f"{API}/data-tables", rows({"id": "d1", "name": "guests"}))
    return fake


@pytest.fixture
def n8n(api):
    return N8nProvider().build_client(dict(CRED), lambda _c: None)


class TestN8nConformance(ProviderConformance):
    provider = N8nProvider()
    credential_fixtures = [CRED, {"url": SERVER, "user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(N8nProvider())


@pytest.mark.parametrize(
    "given, found",
    [
        ("acme.app.n8n.cloud", SERVER),
        ("https://ACME.app.n8n.cloud/home/workflows?tab=1", SERVER),
        ("https://acme.app.n8n.cloud/workflow/aB3dE5gH7jK9mN1p", SERVER),
        ("localhost:5678", "http://localhost:5678"),
        ("192.168.1.20:5678/", "http://192.168.1.20:5678"),
        ("https://acme.com/n8n/settings/api", "https://acme.com/n8n"),
        ("https://acme.com/n8n/api/v1", "https://acme.com/n8n"),
        ("https://ada:secret@acme.com", "https://acme.com"),
    ],
)
def test_addresses_as_people_copy_them(given, found):
    assert server_of(given) == found


def test_connect_with_a_key_that_names_its_user(api):
    provider = N8nProvider()
    key = token(sub="u-42", iss="n8n")
    owner = {"id": "u-42", "email": "ada@acme.com", "firstName": "Ada"}
    api.on("GET", f"{API}/users/u-42", owner)
    form = {"url": f"{SERVER}/home", "api_key": key}
    good, message, credential = provider.verify_token(form)
    assert good and message == "n8n connected: ada@acme.com on acme.app.n8n.cloud"
    assert api.calls[0].headers["x-n8n-api-key"] == key
    assert provider.identity_of(credential) == f"{SERVER}:u-42"
    assert provider_metadata(provider)["auth_type"] == "token"
    # Only owners may read users.
    api.on("GET", f"{API}/users/u-42", error(403))
    good, message, credential = provider.verify_token(form)
    assert good and message == "n8n connected: acme.app.n8n.cloud"
    assert credential["user_id"] == "u-42"
    assert provider.default_alias(credential) == "acme.app.n8n.cloud"


def test_a_key_of_an_old_server_stands_for_itself(api):
    assert user_in("n8n_api_1234") == "" and user_in("a.b.c") == ""
    form = {"url": SERVER, "api_key": "n8n_api_1234"}
    credential = N8nProvider().verify_token(form)[2]
    assert credential["user_id"].startswith("key-") and len(api.calls) == 1


@pytest.mark.parametrize(
    "answer, said",
    [
        (error(401, {"message": "unauthorized"}), "did not accept the API key"),
        (error(403, {"message": "Forbidden"}), "too few scopes"),
        (error(404), "no n8n API at this address"),
        (httpx.Response(200, text="<!doctype html>"), "It is no n8n server"),
    ],
)
def test_what_is_wrong_at_connect(api, answer, said):
    api.on("GET", f"{API}/workflows", answer)
    good, message, _c = N8nProvider().verify_token({"url": SERVER, "api_key": "x"})
    assert not good and said in message
    assert "Type the address" in N8nProvider().verify_token({"api_key": "x"})[1]


# ── values ──────────────────────────────────────────────────────────────


def test_conditions():
    found = filter_of({"status": "open", "visits": {">": 3, "<=": 9}})
    assert found["type"] == "and"
    assert [f["condition"] for f in found["filters"]] == ["eq", "gt", "lte"]
    with pytest.raises(ValueError, match="condition is one of"):
        filter_of({"a": {"~": 1}})


def test_dates():
    assert moment("2027-01-15T10:00:00+09:00") == "2027-01-15T01:00:00.000Z"
    with pytest.raises(ValueError, match="is not a date"):
        moment("today")


def test_workflows_as_people_have_them(tmp_path):
    source = {"name": "A", "nodes": [], "connections": {}}
    saved = tmp_path / "a.json"
    saved.write_text(json.dumps(source), encoding="utf-8")
    for given in (source, json.dumps(source), str(saved)):
        assert workflow_of(given) == source
    with pytest.raises(ValueError, match='has a "nodes" list'):
        workflow_of({"name": "A"})
    with pytest.raises(ValueError, match="Could not read"):
        workflow_of(str(tmp_path / "nope.json"))


def test_only_what_n8n_takes_back_is_sent():
    sent = writable(flow(webhook()))
    assert set(sent) == {"name", "nodes", "connections", "settings"}
    assert sent["settings"] == {"executionOrder": "v1"}


# ── workflows ───────────────────────────────────────────────────────────


def test_workflows_by_name_id_or_link(api, n8n):
    assert n8n._workflow("orders") == WID
    before = len(api.calls)
    assert n8n._workflow(WID) == WID and n8n._workflow("17") == "17"
    assert n8n._workflow(f"{SERVER}/workflow/{WID}?projectId=1") == WID
    assert len(api.calls) == before
    with pytest.raises(ValueError, match="no workflow 'Nope'. There are: Orders, Old"):
        n8n._workflow("Nope")


def test_long_lists_are_read_to_the_end(api, n8n):
    pages = Seq(
        [rows({"id": "1", "name": "A"}, cursor="c2"), rows({"id": "2", "name": "Bab"})]
    )
    api.on("GET", f"{API}/workflows", pages)
    found = n8n.list_workflows(words="ba", active=False)["result"]
    assert [w["name"] for w in found["workflows"]] == ["Bab"]
    assert api.query()["cursor"] == "c2" and api.query()["active"] == "false"


def test_a_workflow_shows_what_starts_it(api, n8n):
    nodes = [
        webhook(authentication="none"),
        webhook("orders/:id") | {"name": "One"},
        webhook() | {"name": "Off", "disabled": True},
        node("Every day", "n8n-nodes-base.scheduleTrigger"),
        node(
            "Chat",
            "@n8n/n8n-nodes-langchain.chatTrigger",
            webhookId="w-9",
            parameters={"public": True},
        ),
        node(
            "Set", "n8n-nodes-base.set", credentials={"x": {"id": "1", "name": "Key"}}
        ),
    ]
    api.on("GET", ONE, flow(*nodes))
    found = n8n.get_workflow("Orders")["result"]
    starts = {s["node"]: s.get("url") for s in found["starts"]}
    assert starts == {
        "Webhook": f"{SERVER}/webhook/orders",
        "One": f"{SERVER}/webhook/w-1/orders/:id",
        "Every day": None,
        "Chat": f"{SERVER}/webhook/w-9/chat",
    }
    assert found["nodes"][-1]["credentials"] == ["Key"]
    assert found["link"] == f"{SERVER}/workflow/{WID}"


def test_a_webhook_is_called_without_the_key(api, n8n):
    api.on("POST", f"{SERVER}/webhook/orders", {"total": 3})
    found = n8n.run_workflow("Orders", {"city": "Osaka"})["result"]
    assert found["answer"] == {"total": 3} and api.json() == {"city": "Osaka"}
    assert "x-n8n-api-key" not in api.calls[-1].headers


def test_get_webhooks_and_values_in_the_address(api, n8n):
    api.on("GET", ONE, flow(webhook("orders/:id", httpMethod="GET")))
    api.on("GET", f"{SERVER}/webhook/w-1/orders/a b", httpx.Response(200, text="ok"))
    found = n8n.run_workflow("Orders", {"id": "a b", "full": 1})["result"]
    assert found["answer"] == "ok" and api.query() == {"full": "1"}
    url = f"{SERVER}/webhook/w-1/orders/:order_2/:id"
    filled, left = n8n._filled(url, {"order_2": 5, "id": 6, "x": 1})
    assert filled.endswith("/orders/5/6") and left == {"x": 1}
    with pytest.raises(ValueError, match="needs 'id' in data"):
        n8n.run_workflow("Orders", {})


def test_a_chat_goes_on_with_its_session(api, n8n):
    chat = node(
        "Chat",
        "@n8n/n8n-nodes-langchain.chatTrigger",
        webhookId="w-9",
        parameters={"public": True},
    )
    api.on("GET", ONE, flow(webhook(), chat))
    api.on("POST", f"{SERVER}/webhook/w-9/chat", {"output": "Hi"})
    found = n8n.run_workflow("Orders", message="Hello")["result"]
    assert api.json()["chatInput"] == "Hello" and api.json()["action"] == "sendMessage"
    n8n.run_workflow("Orders", message="And?", session=found["session"])
    assert api.json()["sessionId"] == found["session"]
    chat["parameters"]["public"] = False
    api.on("GET", ONE, flow(chat))
    with pytest.raises(ValueError, match="not public"):
        n8n.run_workflow("Orders", message="Hello")


def test_workflows_that_cannot_be_started(api, n8n):
    api.on("GET", ONE, flow(node("Every day", "n8n-nodes-base.scheduleTrigger")))
    with pytest.raises(ValueError, match="this one has none. Add a Webhook node"):
        n8n.run_workflow("Orders")
    api.on("GET", ONE, flow(webhook(), active=False))
    with pytest.raises(ValueError, match="The workflow is off"):
        n8n.run_workflow("Orders")
    api.on("GET", ONE, flow(webhook(authentication="headerAuth")))
    with pytest.raises(ValueError, match=r"its own sign-in \(headerAuth\)"):
        n8n.run_workflow("Orders")
    api.on("POST", f"{SERVER}/webhook/orders", error(403, {"message": "No"}))
    with pytest.raises(ValueError, match="refused the sign-in in headers"):
        n8n.run_workflow("Orders", headers={"X-Key": "wrong"})
    assert api.calls[-1].headers["x-key"] == "wrong"


def test_a_new_workflow_is_off(api, n8n):
    api.on("POST", f"{API}/workflows", flow(active=False))
    source = {"nodes": [webhook()], "connections": {}, "id": "old", "active": True}
    made = n8n.create_workflow(source, "Orders", "Marketing")["result"]
    assert made["active"] is False and "set_n8n_workflow_active" in made["note"]
    assert api.json()["projectId"] == "p1" and "id" not in api.json()


def test_changes_keep_the_rest(api, n8n):
    n8n.update_workflow("Orders", settings={"timezone": "Asia/Tokyo"})
    sent = api.json()
    assert sent["settings"] == {"executionOrder": "v1", "timezone": "Asia/Tokyo"}
    assert sent["nodes"] == [webhook()] and sent["name"] == "Orders"
    n8n.update_workflow("Orders", {"nodes": [], "connections": {}}, only_draft=True)
    assert api.json()["nodes"] == [] and api.json()["name"] == "Orders"
    assert api.query() == {"publishIfActive": "false"}
    with pytest.raises(ValueError, match="at least one thing"):
        n8n.update_workflow("Orders")
    with pytest.raises(ValueError, match="not color"):
        n8n.update_workflow("Orders", settings={"color": "red"})


def test_on_and_off_on_new_and_old_servers(api, n8n):
    api.on("POST", f"{ONE}/publish", flow())
    assert n8n.set_workflow_active("Orders")["result"]["active"] is True
    assert api.paths()[-1] == f"POST {ONE}/publish"
    api.on("POST", f"{ONE}/deactivate", flow(active=False))
    assert n8n.set_workflow_active("Orders", False)["result"]["active"] is False
    assert api.paths()[-2:] == [f"POST {ONE}/unpublish", f"POST {ONE}/deactivate"]


def test_a_copy_gets_its_own_webhook(api, n8n):
    api.on("POST", f"{API}/workflows", flow(active=False))
    n8n.copy_workflow("Orders", "Orders B")
    copy = api.json()["nodes"][0]
    assert "webhookId" not in copy and copy["parameters"]["path"] != "orders"
    assert copy["parameters"]["path"].startswith("orders-")
    assert api.json()["name"] == "Orders B"
    for path, start, end in (
        ("orders/:id2", "orders-", "/:id2"),
        (":id2", "copy-", "/:id2"),
    ):
        api.on("GET", ONE, flow(webhook(path)))
        n8n.copy_workflow("Orders", "Orders C")
        new = api.json()["nodes"][0]["parameters"]["path"]
        assert new.startswith(start) and new.endswith(end)


def test_a_workflow_that_is_on_is_turned_off_before_it_goes(api, n8n):
    api.on("POST", f"{ONE}/unpublish", flow(active=False))
    busy = error(409, {"message": "Workflow is still being unpublished"})
    api.on("DELETE", ONE, Seq([busy, flow()]))
    assert n8n.delete_workflow("Orders")["result"]["name"] == "Orders"
    assert api.paths()[-3:] == [f"POST {ONE}/unpublish", *[f"DELETE {ONE}"] * 2]
    assert api.pauses == [2]
    api.on("GET", ONE, flow(active=False))
    api.on("DELETE", ONE, error(409, {"message": "In use"}))
    with pytest.raises(ValueError, match="In use"):
        n8n.delete_workflow("Orders")


def test_refusals_say_what_is_missing(api, n8n):
    plan = "Your license does not allow for feat:variables."
    api.on("GET", f"{API}/variables", error(403, {"message": plan}))
    with pytest.raises(ValueError, match="does not allow for feat:variables$"):
        n8n.list_variables()
    api.on("GET", f"{API}/variables", error(403, {"message": "Forbidden"}))
    with pytest.raises(ValueError, match="no scope for this"):
        n8n.list_variables()
    api.on(
        "POST", f"{SERVER}/webhook/orders", error(500, {"message": "Error in workflow"})
    )
    with pytest.raises(ValueError, match="The workflow failed: Error in workflow"):
        n8n.run_workflow("Orders")


def test_back_to_an_older_version(api, n8n):
    old = {"nodes": [node("Old", "n8n-nodes-base.set")], "connections": {"a": {}}}
    api.on("GET", f"{ONE}/versions/v1", old)
    n8n.restore_version("Orders", "v1")
    assert api.json()["nodes"] == old["nodes"] and api.json()["connections"] == {
        "a": {}
    }


# ── executions ──────────────────────────────────────────────────────────


def test_failed_executions_with_the_names_of_their_workflows(api, n8n):
    one = {"id": 7, "workflowId": WID, "status": "error", "mode": "webhook"}
    old = {"id": 6, "workflowId": "2", "finished": True}
    api.on("GET", f"{API}/executions", rows(one, old))
    found = n8n.list_executions(status="error", since="2027-01-08")["result"]
    assert [e["workflow"] for e in found["executions"]] == ["Orders", "Old"]
    assert found["executions"][1]["status"] == "success"
    first = next(c for c in api.calls if c.url.path.endswith("/executions"))
    assert dict(first.url.params)["startedAfter"].startswith("2027-01-0")


def test_why_an_execution_failed(api, n8n):
    good = {"data": {"main": [[{"json": {"id": 1}}, {"json": {"id": 2}}]]}}
    wrong = {
        "message": "Bad request",
        "description": "No channel",
        "node": {"name": "Slack"},
    }
    result = {
        "runData": {
            "Webhook": [{**good, "executionTime": 3}],
            "Slack": [{"error": wrong, "executionTime": 90}],
        },
        "lastNodeExecuted": "Slack",
        "error": wrong,
    }
    execution = {"id": 7, "status": "error", "data": {"resultData": result}}
    api.on("GET", f"{API}/executions/7", execution)
    found = n8n.get_execution("7")["result"]
    told = {"message": "Bad request", "why": "No channel", "node": "Slack"}
    assert found["error"] == told and found["last_node"] == "Slack"
    assert found["nodes"][0] == {"node": "Webhook", "ms": 3, "items": 2}
    result.update(lastNodeExecuted="Webhook", error=None)
    api.on("GET", f"{API}/executions/7", execution)
    assert n8n.get_execution("7", items=1)["result"]["output"] == [{"id": 1}]


def test_stop_them_all(api, n8n):
    api.on("POST", f"{API}/executions/stop", {"stopped": 2})
    assert n8n.stop_executions("Orders", waiting_too=True)["result"] == {"stopped": 2}
    status = ["queued", "running", "waiting"]
    assert api.json() == {"status": status, "workflowId": WID}


# ── tags, variables, projects ───────────────────────────────────────────


def test_new_tags_are_made_on_the_way(api, n8n):
    now = [{"id": "t0", "name": "draft"}, {"id": "t5", "name": "kept"}]
    api.on("GET", f"{ONE}/tags", now)
    api.on("POST", f"{API}/tags", {"id": "t9", "name": "new"})
    api.on("PUT", f"{ONE}/tags", [{"id": "t5", "name": "kept"}])
    n8n.set_workflow_tags("Orders", add=["Live", "new"], remove=["Draft"])
    assert api.json() == [{"id": "t5"}, {"id": "t1"}, {"id": "t9"}]


def test_a_variable_is_changed_or_made(api, n8n):
    old = {"id": "v1", "key": "rate", "value": "1", "project": None}
    other = {**old, "id": "v2", "project": {"id": "p1", "name": "Marketing"}}
    api.on("GET", f"{API}/variables", rows(old, other))
    api.on("PUT", f"{API}/variables/v2", httpx.Response(204))
    api.on("POST", f"{API}/variables", httpx.Response(201))
    n8n.set_variable("rate", "", "Marketing")
    assert api.json() == {"key": "rate", "projectId": "p1", "value": ""}
    n8n.set_variable("new", "2")
    assert api.paths()[-1] == f"POST {API}/variables"
    api.on("GET", f"{API}/variables", rows())
    with pytest.raises(ValueError, match="no variable 'rate'. There are: none"):
        n8n.delete_variable("rate")


def test_a_workflow_moves_into_a_folder(api, n8n):
    folders = {"count": 1, "data": [{"id": "f1", "name": "Campaigns"}]}
    api.on("GET", f"{API}/projects/p1/folders", folders)
    api.on("PUT", f"{ONE}/transfer", httpx.Response(204))
    n8n.move_workflow("Orders", "marketing", "campaigns")
    assert f"PUT {ONE}/transfer" in api.paths()
    assert api.json()["parentFolderId"] == "f1"
    assert api.query() == {"publishIfActive": "false"}
    there = flow(webhook(), shared=[{"projectId": "p1"}])
    api.on("GET", ONE, there)
    api.on("GET", f"{API}/projects/personal/folders", folders)
    n8n.move_workflow(WID, "Personal", "Campaigns")
    assert not any(p == f"GET {API}/projects" for p in api.paths()[-4:])
    before = len(api.calls)
    n8n.move_workflow("Orders", "Marketing")
    assert not any("transfer" in p for p in api.paths()[before:])


# ── data tables and AI agents ───────────────────────────────────────────


def test_rows_of_a_table(api, n8n):
    path = f"{API}/data-tables/d1/rows"
    api.on("GET", path, rows({"id": 1, "name": "Ada"}))
    n8n.list_rows("Guests", where={"name": "Ada"})
    sent = json.loads(api.query()["filter"])
    assert sent["filters"] == [
        {"columnName": "name", "condition": "eq", "value": "Ada"}
    ]
    api.on("POST", path, {"success": True, "insertedRows": 500})
    assert n8n.add_rows("guests", [{"name": "x"}] * 501)["result"]["added"] == 501
    assert len(api.json()["data"]) == 1
    api.on("PATCH", f"{path}/update", [{"id": 1}])
    assert n8n.update_rows("guests", {"id": 1}, {"visits": 4})["result"]["changed"] == 1
    api.on("POST", f"{path}/upsert", [{"id": 2}])
    n8n.update_rows("guests", {"name": "Bob"}, {"name": "Bob"}, or_add=True)
    assert api.paths()[-1] == f"POST {path}/upsert"


def test_rows_are_never_deleted_by_accident(api, n8n):
    path = f"{API}/data-tables/d1/rows"
    for wrong in ({}, {"where": {"a": 1}, "all_of_them": True}):
        with pytest.raises(ValueError, match="Give where, or set all_of_them"):
            n8n.delete_rows("guests", **wrong)
    with pytest.raises(ValueError, match="where is empty"):
        n8n.update_rows("guests", {}, {"a": 1})
    api.on("DELETE", f"{path}/delete", [{"id": 1}])
    assert n8n.delete_rows("guests", {"id": 1})["result"] == {"deleted": 1}
    api.on("DELETE", f"{path}/clear", {"deletedCount": 9})
    assert n8n.delete_rows("guests", all_of_them=True)["result"] == {"deleted": 9}


def test_an_agent_answers_or_fails(api, n8n):
    path = f"{API}/agents/a1/run"
    api.on("POST", path, {"response": "Two", "sessionId": "s1", "status": "success"})
    found = n8n.ask_ai_agent("a1", "How many?")["result"]
    assert found == {"answer": "Two", "session": "s1", "status": "success"}
    api.on("POST", path, {"status": "error", "error": "No model"})
    with pytest.raises(ValueError, match="agent failed: No model"):
        n8n.ask_ai_agent("a1", "How many?")


def test_an_old_server_says_so(api, n8n):
    with pytest.raises(ValueError, match="older n8n server does not know"):
        n8n.list_ai_agents()
