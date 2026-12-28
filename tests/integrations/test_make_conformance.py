"""Make provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: finding the
zone, names to ids, waiting for runs, blueprints, confirmations and limits.
"""

from __future__ import annotations

import json
import time

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.make import MakeProvider
from craftos_integrations.providers.make.client import (
    blueprint_of,
    lean_run,
    moment,
    zone_of,
)

from ._fake_api import FakeApi, Seq, check_inputs, error
from .conformance import ProviderConformance

CRED = {
    "access_token": "t1",
    "zone": "eu1.make.com",
    "user_id": "7",
    "email": "ada@acme.com",
    "team_id": 1,
    "team": "Marketing",
}
API = "/api/v2"
ME = {"authUser": {"id": 7, "name": "Ada", "email": "ada@acme.com"}}
SCENARIO = {"id": 5, "name": "Orders", "teamId": 1, "isActive": True}
REFUSED = {
    "detail": "Invalid token header.",
    "message": "Access denied",
    "code": "SC401",
}
DESIGN = {"name": "Old name", "flow": [{"id": 1}], "metadata": {"version": 1}}


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    fake.on("GET", f"{API}/users/me", ME)
    orgs = [
        {"id": 3, "name": "Acme", "zone": "eu1.make.com"},
        {"id": 4, "name": "Elsewhere", "zone": "us1.make.com"},
    ]
    fake.on("GET", f"{API}/organizations", {"organizations": orgs})
    teams = {"teams": [{"id": 1, "name": "Marketing"}, {"id": 2, "name": "Sales"}]}
    fake.on("GET", f"{API}/teams", teams)
    fake.on("GET", f"{API}/scenarios", {"scenarios": [SCENARIO]})
    fake.on("GET", f"{API}/scenarios/5", {"scenario": SCENARIO})
    return fake


@pytest.fixture
def make(api):
    return MakeProvider().build_client(dict(CRED), lambda _c: None)


class TestMakeConformance(ProviderConformance):
    provider = MakeProvider()
    credential_fixtures = [CRED, {"zone": "eu1.make.com", "user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(MakeProvider())


def test_the_zone_is_found_with_the_token(api):
    api.on("GET", f"https://eu1.make.com{API}/users/me", error(401, REFUSED))
    api.on("GET", f"https://us1.make.com{API}/users/me", ME)
    here = {"organizations": [{"id": 4, "name": "Elsewhere", "zone": "us1.make.com"}]}
    api.on("GET", f"https://us1.make.com{API}/organizations", here)
    provider = MakeProvider()
    good, message, credential = provider.verify_token({"api_token": "Token t1"})
    assert good and message == "Make connected: ada@acme.com, team Marketing"
    assert credential["zone"] == "us1.make.com" and credential["team_id"] == 1
    assert api.calls[0].headers["authorization"] == "Token t1"
    assert provider.identity_of(credential) == "us1.make.com:7"
    assert provider_metadata(provider)["auth_type"] == "token"


def test_connect_with_a_team_or_a_private_zone(api):
    provider = MakeProvider()
    form = {
        "api_token": "t1",
        "team": "acme / sales",
        "zone": "https://make.acme.com/x",
    }
    api.on(
        "GET",
        f"https://make.acme.com{API}/organizations",
        {"organizations": [{"id": 3, "name": "Acme"}]},
    )
    good, _message, credential = provider.verify_token(form)
    assert good and credential["team_id"] == 2
    assert credential["zone"] == "make.acme.com"
    refused = provider.verify_token({"api_token": "t1", "team": "Legal"})
    assert "There are: Acme / Marketing, Acme / Sales." in refused[1]


def test_a_wrong_token_and_one_with_too_few_scopes(api):
    api.on("GET", f"{API}/users/me", error(401, REFUSED))
    good, message, _c = MakeProvider().verify_token({"api_token": "x"})
    assert not good and "did not accept the API token" in message
    assert len(api.calls) == 6
    api.on("GET", f"{API}/users/me", error(403, {"message": "Permission denied"}))
    message = MakeProvider().verify_token({"api_token": "x"})[1]
    assert "too few scopes" in message


def test_zones():
    assert zone_of("https://EU1.make.com/123/scenarios") == "eu1.make.com"
    for wrong in ("www.make.com", "eu1", ""):
        with pytest.raises(ValueError, match="no Make zone"):
            zone_of(wrong)


# ── values, errors, limits ──────────────────────────────────────────────


def test_dates_and_runs():
    assert moment("2027-01-15T00:00:00Z") == 1799971200000
    day = moment("2027-01-15", end=True) - moment("2027-01-15")
    assert day == 86_400_000 and moment(None) is None
    with pytest.raises(ValueError, match="is not a date"):
        moment("tomorrow")
    row = {"id": "e1", "status": 3, "duration": 1540, "centicredits": 250}
    shown = {"run_id": "e1", "status": "error", "seconds": 1.5, "credits": 2.5}
    assert lean_run(row) == shown


def test_blueprints_as_people_have_them(tmp_path):
    saved = tmp_path / "b.json"
    saved.write_text(json.dumps(DESIGN), encoding="utf-8")
    wrapped = {"code": "OK", "response": {"blueprint": DESIGN, "scheduling": {}}}
    for given in (DESIGN, json.dumps(DESIGN), str(saved), wrapped):
        assert blueprint_of(given) == DESIGN
    with pytest.raises(ValueError, match='"flow" list'):
        blueprint_of({"name": "x"})
    with pytest.raises(ValueError, match="no valid JSON"):
        blueprint_of("{oops")
    with pytest.raises(ValueError, match="Could not read"):
        blueprint_of(str(tmp_path / "nope.json"))


def test_errors_say_the_reason(api, make):
    answer = {
        "message": "Validation failed",
        "detail": "Bad request.",
        "suberrors": [{"message": "flow[0].module is unknown"}],
        "code": "SC400",
    }
    api.on("POST", f"{API}/scenarios", error(400, answer))
    with pytest.raises(ValueError, match=r"failed: Bad request; flow\[0\].module"):
        make.create_scenario("N", DESIGN)
    in_use = {"message": "Confirmation required", "code": "IM004"}
    api.on("DELETE", f"{API}/hooks/9", error(406, in_use))
    with pytest.raises(ValueError, match="set even_if_used to true"):
        make.delete_webhook("9")
    api.on("DELETE", f"{API}/hooks/9", {"hook": 9})
    make.delete_webhook("9", even_if_used=True)
    assert api.query()["confirmed"] == "true"


def test_the_minute_limit_is_waited_for_but_used_up_credits_are_not(api, make):
    soon = str(int(time.time()) + 40)
    limited = error(429, {"message": "Requests limit"}, x_ratelimit_reset=soon)
    api.on("GET", f"{API}/scenario-labels", Seq([limited, {"labels": []}]))
    assert make.list_labels()["ok"] and 35 < api.pauses[0] <= 41
    paused = error(429, {"message": "Organization is paused", "code": "IM310"})
    api.on("POST", f"{API}/scenarios/5/run", paused)
    before = len(api.calls)
    with pytest.raises(ValueError, match="Organization is paused"):
        make.run_scenario("5")
    assert len(api.calls) == before + 1


def test_a_fault_is_tried_again_soon(api, make):
    """The rate headers are on every answer and mean nothing for a fault."""
    later = str(int(time.time()) + 55)
    broken = error(502, {"message": "Bad gateway"}, x_ratelimit_reset=later)
    api.on("GET", f"{API}/scenario-labels", Seq([broken, {"labels": []}]))
    make.list_labels()
    assert api.pauses == [1.0]


# ── names, teams, folders ───────────────────────────────────────────────


def test_scenarios_by_name_id_or_link(api, make):
    rows = [SCENARIO, {"id": 6, "name": "Orders old"}]
    api.on("GET", f"{API}/scenarios", {"scenarios": rows})
    assert make._scenario("orders") == 5
    assert api.query()["search"] == "orders" and api.query()["teamId"] == "1"
    assert make._scenario("6") == 6
    assert make._scenario("https://eu1.make.com/1/scenarios/77/edit") == 77
    api.on("GET", f"{API}/scenarios", {"scenarios": [SCENARIO, {**SCENARIO, "id": 8}]})
    with pytest.raises(ValueError, match="Several are named 'Orders': 5, 8"):
        make._scenario("Orders")


def test_the_usual_team_needs_no_request_and_another_is_looked_up(api, make):
    make.list_scenarios()
    assert api.paths() == [f"GET {API}/scenarios"]
    make.list_scenarios(team="Sales", active=False)
    assert api.query()["teamId"] == "2" and api.query()["isActive"] == "false"
    make.list_scenarios(team="Sales")
    assert len(api.calls) == 5  # the teams are kept


def test_folders_by_path(api, make):
    tree = [
        {"id": 1, "name": "Marketing", "children": [{"id": 2, "name": "Archive"}]},
        {"id": 3, "name": "Sales", "children": [{"id": 4, "name": "Archive"}]},
    ]
    api.on("GET", f"{API}/scenarios-folders", {"scenariosFolders": tree})
    assert make._folder("sales/archive", 1) == 4
    with pytest.raises(ValueError, match="Several folders match 'Archive'"):
        make._folder("Archive", 1)
    api.on("POST", f"{API}/scenarios-folders/move-scenarios", {"movedScenarioIds": [5]})
    make.move_scenarios(["Orders"], "none")
    sent = {"teamId": 1, "scenarioIds": [5], "targetFolderId": None}
    assert api.json() == sent


# ── scenarios ───────────────────────────────────────────────────────────


def test_a_run_is_started_and_followed(api, make):
    api.on("POST", f"{API}/scenarios/5/run", {"executionId": "e1"})
    done = {"status": "SUCCESS", "outputs": {"weather": "sunny"}}
    steps = Seq([error(404, {"message": "Not found"}), {"status": "RUNNING"}, done])
    api.on("GET", f"{API}/scenarios/5/executions/e1", steps)
    found = make.run_scenario("Orders", {"city": "Osaka"})["result"]
    assert api.json(1) == {"data": {"city": "Osaka"}, "responsive": False}
    assert found == {
        "run_id": "e1",
        "status": "success",
        "outputs": {"weather": "sunny"},
    }
    assert api.pauses == [1.0, 1.5]


def test_a_run_that_waits_for_a_person_or_is_not_waited_for(api, make):
    api.on("POST", f"{API}/scenarios/5/run", {"executionId": "e1"})
    parked = {"status": "PAUSED", "interruptReason": "hitl"}
    api.on("GET", f"{API}/scenarios/5/executions/e1", parked)
    assert "a person's answer" in make.run_scenario("5")["result"]["note"]
    before = len(api.calls)
    found = make.run_scenario("5", wait_seconds=0)["result"]
    assert found["status"] == "running" and "get_make_run" in found["note"]
    assert len(api.calls) == before + 1


def test_an_old_run_without_its_outputs(api, make):
    log = {"id": "e1", "status": 3, "duration": 1000}
    api.on("GET", f"{API}/scenarios/5/logs/e1", {"scenarioLog": log})
    assert make.get_run("5", "e1")["result"]["status"] == "error"
    failed = {"status": "ERROR", "error": {"message": "Invalid token"}}
    api.on("GET", f"{API}/scenarios/5/executions/e1", failed)
    assert make.get_run("5", "e1")["result"]["error"] == {"message": "Invalid token"}


def test_a_scenario_is_made_off_and_on_demand(api, make):
    api.on("POST", f"{API}/scenarios", {"scenario": {**SCENARIO, "isActive": False}})
    made = make.create_scenario("Orders", DESIGN)["result"]
    sent = api.json()
    assert json.loads(sent["blueprint"])["name"] == "Orders"
    assert json.loads(sent["scheduling"]) == {"type": "on-demand"}
    assert made["active"] is False and "set_make_scenario_active" in made["note"]


def test_a_scenario_from_a_template(api, make):
    path = f"{API}/templates/public/12-orders"
    api.on("GET", path, {"templatePublic": {"id": 12, "name": "Orders to Slack"}})
    every = {"type": "indefinitely", "interval": 900}
    got = {"blueprint": {"flow": []}, "scheduling": every}
    api.on("GET", f"{path}/blueprint", got)
    api.on("POST", f"{API}/scenarios", {"scenario": SCENARIO})
    make.create_scenario_from_template("12-orders")
    sent = api.json()
    assert sent["basedon"] == 12 and json.loads(sent["scheduling"]) == every
    assert json.loads(sent["blueprint"])["name"] == "Orders to Slack"


def test_a_new_name_also_goes_into_the_blueprint(api, make):
    api.on("PATCH", f"{API}/scenarios/5", {"scenario": SCENARIO})
    make.update_scenario("5", name="New", blueprint=DESIGN)
    assert json.loads(api.json()["blueprint"])["name"] == "New"
    with pytest.raises(ValueError, match="at least one thing"):
        make.update_scenario("5")


def test_the_trash_and_back(api, make):
    path = f"{API}/scenarios/move-to-trash"
    api.on("POST", path, {"trashedScenarioIds": [5]})
    assert make.delete_scenario("Orders")["result"]["deleted"] == 5
    assert api.json() == {"teamId": 1, "scenarioIds": [5]}
    kept = [{"scenarioId": 5, "detail": "No right."}]
    api.on("POST", path, {"rejectedScenarios": kept})
    with pytest.raises(ValueError, match="kept the scenario: No right"):
        make.delete_scenario("Orders")
    back = {"scenario": {"id": 5, "containsErrors": True}}
    api.on("POST", f"{API}/scenarios/5/restore", back)
    assert make.restore_scenario("Orders")["result"]["broken"] is True
    assert api.query(-2)["deleted"] == "true"


def test_a_copy_for_another_team(api, make):
    api.on("POST", f"{API}/scenarios/5/clone", {"scenario": {**SCENARIO, "id": 9}})
    make.copy_scenario("5", "Copy", to_team="Sales", replace={"webhooks": {"1": 2}})
    assert api.query()["organizationId"] == "3"
    assert api.json() == {
        "name": "Copy",
        "teamId": 2,
        "states": False,
        "hook": {"1": 2},
    }
    with pytest.raises(ValueError, match="not apps"):
        make.copy_scenario("5", "Copy", replace={"apps": {}})


def test_inputs_leave_the_outputs_alone(api, make):
    path = f"{API}/scenarios/5/interface"
    api.on("GET", path, {"interface": {"input": [], "output": [{"name": "w"}]}})
    api.on("PATCH", path, {"interface": {}})
    make.set_scenario_inputs("5", [{"name": "city", "type": "text"}])
    assert api.json()["interface"]["output"] == [{"name": "w"}]


def test_a_blueprint_goes_into_a_file(api, make, tmp_path):
    got = {"response": {"blueprint": DESIGN, "version": 3}}
    api.on("GET", f"{API}/scenarios/5/blueprint", got)
    found = make.get_blueprint("5", save_to=str(tmp_path))["result"]
    assert found["file"].endswith("Old name.blueprint.json")
    assert blueprint_of(found["file"]) == DESIGN


# ── runs ────────────────────────────────────────────────────────────────


def test_edits_are_no_runs(api, make):
    logs = [{"id": "e1", "status": 1}, {"id": "m1", "type": "modify"}]
    api.on("GET", f"{API}/scenarios/5/logs", {"scenarioLogs": logs})
    found = make.list_runs("5", status="success", until="2027-01-15", limit=2)["result"]
    assert [r["run_id"] for r in found["runs"]] == ["e1"] and found["next_page"] == 2
    assert api.query()["status"] == "1" and api.query()["pg[limit]"] == "2"
    with pytest.raises(ValueError, match="success, warning or error"):
        make.list_runs("5", status="bad")


def test_failed_runs_over_all_scenarios(api, make):
    row = {"id": "e1", "scenarioId": 5, "scenarioName": "Orders", "status": 3}
    path = f"{API}/organizations/3/scenarios/executions/search"
    api.on("POST", path, {"results": [{**row, "errorMessage": "Invalid token"}]})
    found = make.find_runs("token", status="error")["result"]["runs"][0]
    assert found["scenario"] == "Orders" and found["error"] == "Invalid token"
    assert api.json()["teamId"] == 1 and api.json()["status"] == [3]
    make.find_runs(whole_organization=True)
    assert "teamId" not in api.json()


def test_a_list_or_all_but_never_neither(api, make):
    api.on("POST", f"{API}/dlqs/retry", {"dlqs": ["a"]})
    make.retry_incomplete_runs("5", ids=["a"])
    assert api.json() == {"ids": ["a"]} and api.query()["scenarioId"] == "5"
    for wrong in ({}, {"ids": ["a"], "all_of_them": True}):
        with pytest.raises(ValueError, match="Give ids, or set all_of_them"):
            make.delete_incomplete_runs("5", **wrong)
    with pytest.raises(ValueError, match="Give keys"):
        make.delete_records("1")


# ── data stores, webhooks, connections, variables ───────────────────────


def test_a_data_store_comes_with_its_fields(api, make):
    fields = [{"name": "email", "type": "text"}]
    api.on("POST", f"{API}/data-structures", {"dataStructure": {"id": 8}})
    api.on("POST", f"{API}/data-stores", {"dataStore": {"id": 9, "name": "Guests"}})
    assert make.create_data_store("Guests", fields)["result"]["id"] == 9
    assert api.json(0)["spec"] == fields and api.json(1)["datastructureId"] == 8
    # Without room for the store, its structure goes again.
    api.on("POST", f"{API}/data-stores", error(400, {"message": "No space left"}))
    api.on("DELETE", f"{API}/data-structures/8", {})
    with pytest.raises(ValueError, match="No space left"):
        make.create_data_store("Guests", fields)
    assert api.paths()[-1] == f"DELETE {API}/data-structures/8"


def test_records(api, make):
    api.on("GET", f"{API}/data-stores", {"dataStores": [{"id": 9, "name": "Guests"}]})
    api.on("PATCH", f"{API}/data-stores/9/data/a/b", {"key": "a/b", "data": {}})
    make.update_record("guests", "a/b", {"visits": 4})
    assert api.calls[-1].url.raw_path.endswith(b"/data/a%2Fb")
    api.on("GET", f"{API}/data-stores/9/data", {"records": [{"key": "a"}], "count": 1})
    assert make.list_records("9")["result"]["total"] == 1


def test_a_webhook_with_what_waits(api, make):
    hook = {"id": 9, "name": "Order", "url": "https://hook.eu1.make.com/x"}
    api.on("GET", f"{API}/hooks", {"hooks": [hook]})
    api.on("GET", f"{API}/hooks/9", {"hook": {**hook, "queueCount": 1}})
    api.on("GET", f"{API}/hooks/9/ping", {"dataStructure": [{"name": "id"}]})
    waiting = {"incomings": [{"id": "i1", "data": {"id": 3}}]}
    api.on("GET", f"{API}/hooks/9/incomings", waiting)
    found = make.get_webhook("https://hook.eu1.make.com/x")["result"]
    assert found["queue"][0]["data"] == {"id": 3} and found["fields"] == [
        {"name": "id"}
    ]


def test_a_link_to_connect_an_app(api, make):
    answer = {"request": {"id": "r1"}, "publicUri": "https://eu1.make.com/r/1"}
    api.on("POST", f"{API}/credential-requests/requests/v2", answer)
    assert make.request_connection("slack")["result"]["link"].endswith("/r/1")
    assert api.json()["provider"] == {"providerMakeUserId": 7}
    assert api.json()["credentials"] == [{"appName": "slack", "appModules": ["*"]}]


def test_variables_are_made_or_changed_with_their_type(api, make):
    path = f"{API}/teams/1/variables"
    api.on("GET", path, {"teamVariables": [{"name": "old", "typeId": 2}]})
    api.on("PATCH", f"{path}/old", {})
    api.on("POST", path, {})
    make.set_variable("old", "5")
    assert api.json() == {"typeId": 2, "value": "5"}
    make.set_variable("rate", "0.1", "number")
    assert api.json() == {"typeId": 1, "value": 0.1, "name": "rate"}
    make.set_variable("on", "True", "boolean")
    assert api.json()["value"] is True
    for value, kind in (("true", "number"), ("1", "boolean"), ("x", "number")):
        with pytest.raises(ValueError, match=f"is no {kind}"):
            make.set_variable("v", value, kind)


def test_usage_adds_up(api, make):
    days = [
        {"date": "2027-01-01", "operations": 5, "centicredits": "250"},
        {"date": "2027-01-02", "operations": 0, "centicredits": 0},
    ]
    api.on("GET", f"{API}/organizations/3/usage", {"data": days})
    found = make.get_usage(whole_organization=True)["result"]
    assert found["last_30_days"] == {"operations": 5, "credits": 2.5, "bytes": 0}
    assert len(found["days"]) == 1


def test_an_ai_agent_answers(api, make):
    steps = [{"toolCalls": [{"name": "Find order"}]}]
    answer = {"response": "Two orders.", "threadId": "th1", "executionSteps": steps}
    api.on("POST", f"{API}/ai-agents/v1/agents/a1/run", answer)
    found = make.ask_ai_agent("a1", "How many orders?")["result"]
    assert found["answer"] == "Two orders." and found["tools_used"] == ["Find order"]
    assert api.json()["config"] == {} and api.query()["teamId"] == "1"
    api.on(
        "GET", f"{API}/ai-agents/v1/agents", httpx.Response(200, json=[{"id": "a1"}])
    )
    assert make.list_ai_agents()["result"]["agents"] == [{"id": "a1"}]
