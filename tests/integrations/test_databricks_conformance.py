"""Databricks provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: the workspace
sign-in, read-only SQL, waiting for long work, large results, and the errors
of runs and Genie.
"""

from __future__ import annotations

import base64
import csv
import json
import time

import httpx
import pytest

import craftos_integrations.providers._rest as rest
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.databricks import DatabricksProvider
from craftos_integrations.providers.databricks import client as module
from craftos_integrations.providers.databricks.client import (
    host_of,
    parameter,
    path_of,
    reads_only,
    sign_in_for,
)

from ._fake_api import FakeApi, Seq, check_inputs, error
from .conformance import ProviderConformance

HOST = "https://dbc-1.cloud.databricks.com"
CRED = {"access_token": "dapi1", "host": HOST, "user_id": "7", "email": "ada@acme.com"}
ME = {"id": "7", "userName": "ada@acme.com", "displayName": "Ada"}
SQL = "/api/2.0/sql/statements"
GENIE = "/api/2.0/genie/spaces/s1"


def statement(state="SUCCEEDED", rows=(("1", "a"),), total=None, **result):
    return {
        "statement_id": "st1",
        "status": {"state": state},
        "manifest": {
            "schema": {"columns": [{"name": "id"}, {"name": "name"}]},
            "total_row_count": len(rows) if total is None else total,
        },
        "result": {"data_array": [list(r) for r in rows], **result},
    }


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    fake.on("GET", "/api/2.0/preview/scim/v2/Me", ME)
    fake.on(
        "GET",
        "/api/2.0/sql/warehouses",
        {
            "warehouses": [
                {"id": "w1", "name": "Old", "state": "STOPPED"},
                {"id": "w2", "name": "Starter Warehouse", "state": "RUNNING"},
            ]
        },
    )
    fake.on("POST", SQL, statement())
    return fake


@pytest.fixture
def databricks(api):
    return DatabricksProvider().build_client(dict(CRED), lambda _c: None)


class TestDatabricksConformance(ProviderConformance):
    provider = DatabricksProvider()
    credential_fixtures = [CRED, {"host": HOST, "user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(DatabricksProvider())


@pytest.mark.parametrize(
    "given",
    [
        "dbc-1.cloud.databricks.com",
        "https://DBC-1.cloud.databricks.com/",
        " https://dbc-1.cloud.databricks.com/sql/editor?o=123#x ",
    ],
)
def test_the_address_as_people_copy_it(given):
    assert host_of(given) == HOST


@pytest.mark.parametrize(
    "given, said",
    [
        ("", "Type the address"),
        ("my workspace", "no workspace address"),
        ("http://dbc-1.cloud.databricks.com", "no workspace address"),
        ("https://accounts.cloud.databricks.com", "account console"),
    ],
)
def test_wrong_addresses_are_told_apart(given, said):
    good, message, _c = DatabricksProvider().verify_token({"host": given})
    assert not good and said in message


def test_connect_with_a_token_and_a_warehouse(api):
    provider = DatabricksProvider()
    form = {"host": HOST, "access_token": "dapi1", "warehouse": "old"}
    good, message, credential = provider.verify_token(form)
    assert good
    assert message == "Databricks connected: ada@acme.com on dbc-1.cloud.databricks.com"
    assert credential["warehouse_id"] == "w1" and credential["kind"] == "token"
    assert provider.identity_of(credential) == f"{HOST}:7"
    refused = provider.verify_token({**form, "warehouse": "Nope"})
    assert "There are: Old, Starter Warehouse." in refused[1]


@pytest.mark.parametrize("status", [401, 403])
def test_a_wrong_token_at_connect(api, status):
    answer = error(status, {"error_code": status, "message": "Invalid access token."})
    api.on("GET", "/api/2.0/preview/scim/v2/Me", answer)
    good, message, _c = DatabricksProvider().verify_token(
        {"host": HOST, "access_token": "x"}
    )
    assert not good and "did not accept the access token" in message


def test_without_a_token_the_workspace_sign_in_opens(api, monkeypatch):
    seen = {}

    async def run(flow):
        seen["url"] = flow._build_auth_url()[0]
        return {"access_token": "t1", "refresh_token": "r1", "expires_in": 3600}

    monkeypatch.setattr(rest.OAuthFlow, "run", run)
    provider = DatabricksProvider()
    good, message, credential = provider.verify_token(
        {"host": "dbc-1.cloud.databricks.com", "warehouse": "Starter Warehouse"}
    )
    assert good and "ada@acme.com" in message
    assert seen["url"].startswith(f"{HOST}/oidc/v1/authorize?client_id=databricks-cli")
    assert "redirect_uri=http%3A%2F%2Flocalhost%3A8020&" in seen["url"] + "&"
    assert "code_challenge_method=S256" in seen["url"]
    assert credential["kind"] == "oauth" and credential["warehouse_id"] == "w2"
    assert credential["host"] == HOST and credential["client_id"] == "databricks-cli"


def test_the_card_shows_the_form_only():
    shown = provider_metadata(DatabricksProvider())
    assert shown["auth_type"] == "token"
    assert [f["key"] for f in shown["fields"]] == ["host", "warehouse", "access_token"]
    assert sign_in_for(HOST).token_url == f"{HOST}/oidc/v1/token"


def test_an_old_sign_in_is_renewed_at_its_own_workspace(api):
    saved = {}
    old = {**CRED, "kind": "oauth", "refresh_token": "r1", "token_expiry": 1.0}
    client = DatabricksProvider().build_client(
        {**old, "client_id": "databricks-cli"}, saved.update
    )
    new = {"access_token": "t2", "refresh_token": "r2", "expires_in": 3600}
    api.on("POST", f"{HOST}/oidc/v1/token", new)
    assert client.get_account()["result"]["home"] == "/Workspace/Users/ada@acme.com"
    assert api.form(0) == {
        "grant_type": "refresh_token",
        "refresh_token": "r1",
        "client_id": "databricks-cli",
    }
    assert api.calls[1].headers["authorization"] == "Bearer t2"
    assert saved["refresh_token"] == "r2" and saved["host"] == HOST


def test_a_dead_token_later(api, databricks):
    api.on(
        "GET", "/api/2.0/preview/scim/v2/Me", error(403, {"message": "Invalid token"})
    )
    with pytest.raises(ValueError, match="Reconnect Databricks"):
        databricks.get_account()
    no_right = error(403, {"message": "User has no USE CATALOG on 'main'."})
    api.on("GET", "/api/2.1/unity-catalog/schemas", no_right)
    with pytest.raises(ValueError, match="no USE CATALOG on 'main'"):
        databricks.list_schemas("main")


# ── SQL ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "sql",
    [
        "select 1",
        "(SELECT 1) UNION (SELECT 2);",
        "-- delete this\nWITH x AS (SELECT 'insert; into' AS a) SELECT * FROM x",
        "SHOW CREATE TABLE main.sales.orders",
        "DESCRIBE HISTORY t",
        "SELECT * FROM t WHERE `delete` = 'a''b;c'",
        "/* update */ EXPLAIN SELECT 1",
    ],
)
def test_statements_that_only_read(sql):
    assert reads_only(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "DELETE FROM t",
        "select 1; drop table t",
        "WITH x AS (SELECT 1) INSERT INTO t SELECT * FROM x",
        "OPTIMIZE t",
        "/* select */ DROP TABLE t",
    ],
)
def test_statements_that_change_something(api, databricks, sql):
    assert not reads_only(sql)
    with pytest.raises(ValueError, match="Use run_databricks_sql"):
        databricks.query(sql)
    assert not api.calls


def test_a_query_on_a_warehouse_that_runs(api, databricks):
    found = databricks.query("SELECT :day", params={"day": "2027-01-15", "n": 3})
    sent = api.json()
    assert sent["warehouse_id"] == "w2" and sent["disposition"] == "INLINE"
    assert sent["parameters"] == [
        {"name": "day", "value": "2027-01-15", "type": "STRING"},
        {"name": "n", "value": "3", "type": "BIGINT"},
    ]
    assert found["result"]["columns"] == ["id", "name"]
    assert found["result"]["rows"] == [["1", "a"]]


def test_the_usual_and_the_named_warehouse(api):
    client = DatabricksProvider().build_client(
        {**CRED, "warehouse_id": "w9"}, lambda _c: None
    )
    client.query("SELECT 1")
    assert api.json()["warehouse_id"] == "w9" and len(api.calls) == 1
    client.query("SELECT 1", warehouse="OLD")
    assert api.json()["warehouse_id"] == "w1"


def test_parameter_types():
    assert parameter("a", True)["type"] == "BOOLEAN"
    assert parameter("a", True)["value"] == "true"
    assert parameter("a", 1.5) == {"name": "a", "value": "1.5", "type": "DOUBLE"}
    assert parameter("a", None)["value"] is None
    assert parameter("a", ["x"])["value"] == '["x"]'


def test_a_slow_statement_is_waited_for(api, databricks):
    api.on("POST", SQL, statement("PENDING", ()))
    answers = Seq([statement("RUNNING", ()), statement()])
    api.on("GET", f"{SQL}/st1", answers)
    assert databricks.query("SELECT 1")["result"]["state"] == "SUCCEEDED"
    assert api.pauses == [1.0, 1.5]


def test_a_statement_that_takes_longer_can_be_picked_up(api, databricks):
    api.on("POST", SQL, statement("RUNNING", ()))
    api.on("GET", f"{SQL}/st1", statement("RUNNING", ()))
    found = databricks.query("SELECT 1", wait_seconds=1)["result"]
    assert (
        found["statement_id"] == "st1" and "get_databricks_statement" in found["note"]
    )
    api.on("GET", f"{SQL}/st1", statement())
    assert databricks.get_statement("st1")["result"]["rows"] == [["1", "a"]]


def test_a_failed_statement_says_why(api, databricks):
    failed = statement("FAILED", ())
    failed["status"]["error"] = {"message": "[TABLE_OR_VIEW_NOT_FOUND] orders"}
    api.on("POST", SQL, failed)
    with pytest.raises(ValueError, match="TABLE_OR_VIEW_NOT_FOUND"):
        databricks.run_sql("DROP TABLE orders")


def test_more_rows_than_asked_for(api, databricks):
    first = statement(rows=[("1", "a"), ("2", "b")], total=5, next_chunk_index=1)
    api.on("POST", SQL, first)
    api.on("GET", f"{SQL}/st1/result/chunks/1", {"data_array": [["3", "c"]]})
    found = databricks.query("SELECT 1", max_rows=2)["result"]
    assert found["row_count"] == 5 and len(found["rows"]) == 2
    assert "save_to" in found["note"] and len(api.calls) == 2


def test_all_rows_go_into_a_file(api, databricks, tmp_path):
    store = "https://store.example.com/part"
    big = statement(rows=(), total=3)
    big["result"] = {
        "external_links": [
            {
                "external_link": f"{store}1",
                "next_chunk_index": 1,
                "http_headers": {"x-key": "k"},
            }
        ]
    }
    api.on("POST", SQL, big)
    more = {"external_links": [{"external_link": f"{store}2"}]}
    api.on("GET", f"{SQL}/st1/result/chunks/1", more)
    api.on("GET", f"{store}1", [["1", "a, b"], ["2", None]])
    api.on("GET", f"{store}2", [["3", "日本"]])
    found = databricks.query("SELECT 1", save_to=str(tmp_path))["result"]
    assert api.json(1)["disposition"] == "EXTERNAL_LINKS"
    assert "authorization" not in api.calls[2].headers
    assert api.calls[2].headers["x-key"] == "k"
    assert found["saved_rows"] == 3 and "note" not in found
    with open(found["file"], encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows == [["id", "name"], ["1", "a, b"], ["2", ""], ["3", "日本"]]


def test_a_result_too_large_for_a_file(api, databricks, tmp_path):
    huge = statement()
    huge["manifest"]["total_byte_count"] = module.MOST_BYTES + 1
    api.on("POST", SQL, huge)
    with pytest.raises(ValueError, match="Select fewer rows"):
        databricks.query("SELECT 1", save_to=str(tmp_path))


def test_history_filters_travel_with_dots(api, databricks):
    entry = {"query_id": "q", "duration": 2500, "metrics": {"read_bytes": 9}}
    api.on("GET", "/api/2.0/sql/history/queries", {"res": [entry]})
    found = databricks.list_history(failed_only=True, warehouse="Old")
    assert api.query()["filter_by.statuses"] == "FAILED"
    assert api.query()["filter_by.warehouse_ids"] == "w1"
    assert found["result"]["queries"][0]["seconds"] == 2.5


# ── lists, tables, files ────────────────────────────────────────────────


def test_empty_pages_are_skipped(api, databricks):
    pages = Seq(
        [{"next_page_token": "p2"}, {"catalogs": [{"name": "main"}]}],
    )
    api.on("GET", "/api/2.1/unity-catalog/catalogs", pages)
    assert databricks.list_catalogs()["result"] == {"catalogs": [{"name": "main"}]}
    assert api.query()["page_token"] == "p2"


def test_a_table_with_its_columns(api, databricks):
    found = {
        "full_name": "main.sales.orders",
        "updated_at": 1766973600000,
        "columns": [
            {"name": "id", "type_text": "bigint", "nullable": False},
            {
                "name": "day",
                "type_text": "date",
                "nullable": True,
                "partition_index": 0,
            },
        ],
    }
    api.on("GET", "/api/2.1/unity-catalog/tables/main.sales.orders", found)
    shown = databricks.get_table("main.sales.orders")["result"]
    assert shown["columns"] == [
        {"name": "id", "type": "bigint", "nullable": False},
        {"name": "day", "type": "date", "partition": True},
    ]


def test_volume_paths():
    assert path_of("/Volumes/a/b/c/x y.csv") == "/Volumes/a/b/c/x%20y.csv"
    assert path_of("dbfs/Volumes/a/b/c/") == "/Volumes/a/b/c"
    with pytest.raises(ValueError, match="Give a volume path"):
        path_of("/Workspace/x")


def test_files_up_and_down(api, databricks, tmp_path):
    source = tmp_path / "Q1 Umsätze.csv"
    source.write_bytes(b"a,b")
    target = "/api/2.0/fs/files/Volumes/m/s/raw/Q1 Umsätze.csv"
    api.on("PUT", target, httpx.Response(204))
    done = databricks.upload_file(str(source), "/Volumes/m/s/raw/")["result"]
    assert done == {"path": "/Volumes/m/s/raw/Q1 Umsätze.csv", "bytes": 3}
    assert api.calls[-1].content == b"a,b" and api.query()["overwrite"] == "false"
    api.on("GET", target, httpx.Response(200, content=b"\x00\x01"))
    got = databricks.download_file(done["path"], str(tmp_path / "in"))["result"]
    assert open(got["file"], "rb").read() == b"\x00\x01"


# ── jobs, code, pipelines ───────────────────────────────────────────────


def test_jobs_by_name(api, databricks):
    api.on("GET", "/api/2.2/jobs/list", {"jobs": [{"job_id": 5}]})
    api.on("POST", "/api/2.2/jobs/run-now", {"run_id": 9})
    done = databricks.run_job("Nightly load", {"n": 3})["result"]
    assert api.query(0)["name"] == "Nightly load" and done["run_id"] == 9
    assert api.json() == {"job_id": 5, "job_parameters": {"n": "3"}}
    api.on("GET", "/api/2.2/jobs/list", {"jobs": [{"job_id": 5}, {"job_id": 6}]})
    with pytest.raises(ValueError, match="Several jobs are named 'Nightly load': 5, 6"):
        databricks.delete_job("Nightly load")
    api.on("GET", "/api/2.2/jobs/list", {})
    with pytest.raises(ValueError, match="no job named"):
        databricks.get_job("Nope")


def test_a_run_is_waited_for_and_explained(api, databricks):
    task = {"task_key": "load", "run_id": 10}
    ended = {
        "state": "TERMINATED",
        "termination_details": {"code": "RUN_EXECUTION_ERROR", "message": "Failed"},
    }
    api.on("POST", "/api/2.2/jobs/runs/submit", {"run_id": 9})
    runs = Seq(
        [
            {"run_id": 9, "status": {"state": "RUNNING"}, "tasks": [task]},
            {"run_id": 9, "status": ended, "tasks": [{**task, "status": ended}]},
        ]
    )
    api.on("GET", "/api/2.2/jobs/runs/get", runs)
    output = {"error": "ZeroDivisionError", "error_trace": "line 3"}
    api.on("GET", "/api/2.2/jobs/runs/get-output", output)
    found = databricks.run_notebook("/Workspace/Users/ada/report")["result"]
    assert "existing_cluster_id" not in api.json(0)["tasks"][0]
    assert found["state"] == "TERMINATED" and found["result"] == "RUN_EXECUTION_ERROR"
    assert found["tasks"][0]["error"] == "ZeroDivisionError"
    assert api.pauses == [5]


def test_the_older_shape_of_a_run(api, databricks):
    old = {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}
    run = {"run_id": 9, "state": old, "tasks": [{"task_key": "a", "state": old}]}
    api.on("GET", "/api/2.2/jobs/runs/get", run)
    # A task without an output answers 400.
    api.on("GET", "/api/2.2/jobs/runs/get-output", error(400))
    found = databricks.get_run("9")["result"]
    assert found["tasks"] == [{"task": "a", "state": "TERMINATED", "result": "SUCCESS"}]


def test_a_repair_names_the_one_before(api, databricks):
    history = [{"type": "ORIGINAL"}, {"id": 3}, {"id": 4}]
    api.on("GET", "/api/2.2/jobs/runs/get", {"repair_history": history})
    api.on("POST", "/api/2.2/jobs/runs/repair", {"repair_id": 5})
    databricks.repair_run("9")
    assert api.json() == {
        "run_id": 9,
        "latest_repair_id": 4,
        "rerun_all_failed_tasks": True,
    }


def test_code_on_a_cluster(api, databricks):
    api.on("POST", "/api/1.2/contexts/create", {"id": "c1"})
    api.on(
        "GET",
        "/api/1.2/contexts/status",
        Seq([{"status": "Pending"}, {"status": "Running"}]),
    )
    api.on("POST", "/api/1.2/commands/execute", {"id": "x1"})
    done = {"status": "Finished", "results": {"resultType": "text", "data": "4"}}
    api.on("GET", "/api/1.2/commands/status", Seq([{"status": "Running"}, done]))
    api.on("POST", "/api/1.2/contexts/destroy", {})
    assert databricks.run_code("cl", "print(4)")["result"] == {"output": "4"}
    assert api.paths()[-1] == "POST /api/1.2/contexts/destroy"
    bad = {"resultType": "error", "summary": "NameError: x"}
    api.on("GET", "/api/1.2/commands/status", {"status": "Finished", "results": bad})
    # The session cannot be closed either: the user still sees the real error.
    api.on("POST", "/api/1.2/contexts/destroy", error(500))
    with pytest.raises(ValueError, match="NameError: x"):
        databricks.run_code("cl", "x")


def test_a_pipeline_for_some_tables(api, databricks):
    api.on("POST", "/api/2.0/pipelines/p1/updates", {"update_id": "u"})
    databricks.run_pipeline("p1", tables=["orders"])
    assert api.json() == {"refresh_selection": ["orders"]}
    databricks.run_pipeline("p1", True, ["orders"])
    assert api.json() == {"full_refresh_selection": ["orders"]}
    databricks.run_pipeline("p1")
    assert api.json() == {}


# ── workspace, Genie, dashboards, models ────────────────────────────────


def test_notebooks_in_and_out(api, databricks, tmp_path):
    source = "# Databricks notebook source\nprint('é')"
    coded = base64.b64encode(source.encode()).decode()
    api.on("POST", "/api/2.0/workspace/import", {})
    databricks.write_notebook("/Workspace/Users/ada/report", source)
    assert api.json() == {
        "path": "/Workspace/Users/ada/report",
        "overwrite": False,
        "format": "SOURCE",
        "language": "PYTHON",
        "content": coded,
    }
    exported = {"content": coded, "file_type": "py"}
    api.on("GET", "/api/2.0/workspace/export", exported)
    assert databricks.read_notebook("/x/report")["result"]["content"] == source
    saved = databricks.read_notebook("/x/report", str(tmp_path))["result"]["file"]
    assert saved.endswith("report.py")
    with pytest.raises(ValueError, match="Give content or file"):
        databricks.write_notebook("/x")


def test_genie_answers_with_sql_and_rows(api, databricks):
    begun = {"conversation_id": "c1", "message_id": "m1"}
    api.on("POST", f"{GENIE}/start-conversation", begun)
    message = f"{GENIE}/conversations/c1/messages/m1"
    parts = [
        {"text": {"content": "Asia sold most."}},
        {"attachment_id": "a1", "query": {"query": "SELECT 1", "description": "d"}},
        {"suggested_questions": {"questions": ["And last year?"]}},
    ]
    done = {"status": "COMPLETED", "attachments": parts}
    api.on("GET", message, Seq([{"status": "ASKING_AI"}, done]))
    rows = {"statement_response": statement(total=40)}
    api.on("GET", f"{message}/attachments/a1/query-result", rows)
    found = databricks.ask_genie("s1", "Which region sold most?")["result"]
    assert found["answer"] == "Asia sold most." and found["sql"] == "SELECT 1"
    assert found["rows"] == [["1", "a"]] and found["row_count"] == 40
    assert found["ask_next"] == ["And last year?"] and found["conversation_id"] == "c1"


def test_genie_goes_on_fails_or_needs_longer(api, databricks):
    api.on("POST", f"{GENIE}/conversations/c1/messages", {"id": "m2"})
    message = f"{GENIE}/conversations/c1/messages/m2"
    api.on("GET", message, {"status": "EXECUTING_QUERY"})
    found = databricks.ask_genie("s1", "And now?", "c1", wait_seconds=1)["result"]
    assert (
        found["message_id"] == "m2" and "get_databricks_genie_answer" in found["note"]
    )
    api.on("GET", message, {"status": "FAILED", "error": {"error": "No tables."}})
    with pytest.raises(ValueError, match="Genie could not answer: No tables"):
        databricks.get_genie_answer("s1", "c1", "m2")


def test_a_dashboard_shows_its_sql(api, databricks):
    design = {
        "datasets": [{"displayName": "Orders", "queryLines": ["SELECT 1\n", "FROM t"]}],
        "pages": [{"displayName": "Overview"}],
    }
    found = {"dashboard_id": "d1", "serialized_dashboard": json.dumps(design)}
    api.on("GET", "/api/2.0/lakeview/dashboards/d1", found)
    shown = databricks.get_dashboard("d1")["result"]
    assert shown["datasets"] == [{"name": "Orders", "sql": "SELECT 1\nFROM t"}]
    assert shown["pages"] == ["Overview"]


def test_experiment_runs_read_as_plain_values(api, databricks):
    run = {
        "info": {"run_id": "r", "status": "FINISHED", "start_time": 1766973600000},
        "data": {
            "metrics": [{"key": "auc", "value": 0.0}],
            "params": [{"key": "lr", "value": "0.1"}],
        },
    }
    api.on("POST", "/api/2.0/mlflow/runs/search", Seq([error(503), {"runs": [run]}]))
    found = databricks.find_experiment_runs("1", order_by="metrics.auc DESC")
    row = found["result"]["runs"][0]
    assert row["metrics"] == {"auc": 0.0} and row["params"] == {"lr": "0.1"}
    assert time.strptime(row["started"][:10], "%Y-%m-%d")
