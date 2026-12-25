"""Vercel provider conformance + client, connect and folder deploy tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones. What is real: team scoping, error wording,
retries, choosing the files of a folder, sending only what Vercel lacks,
waiting for builds, promote and rollback choices, and variable lookup.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers.vercel.client as client_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.vercel import VercelProvider
from craftos_integrations.providers.vercel._files import IgnoreRules, collect
from craftos_integrations.providers.vercel.client import (
    VercelClient,
    describe_error,
    host_of,
)

from .conformance import ProviderConformance

CRED = {
    "access_token": "vcp_test",
    "user_id": "User_1",
    "username": "ada",
    "email": "ada@example.com",
    "team_id": "team_A",
    "team_name": "Acme",
}
DEPLOYMENT = {
    "id": "dpl_1",
    "name": "site",
    "url": "site-1.vercel.app",
    "readyState": "READY",
    "target": "production",
    "projectId": "prj_1",
}


def run(coro):
    return asyncio.run(coro)


class Seq(list):
    """One answer per call; the last one repeats."""


class Api:
    """Scripted Vercel: ``routes[(method, path)]`` is a body, a Response, a
    Seq of them, or a function of the request."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {}
        self.calls: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if isinstance(answer, Seq):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(request)
        if answer is None:
            return httpx.Response(
                404, json={"error": {"code": "not_found", "message": "Not Found"}}
            )
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def sent(self, n: int = -1) -> Any:
        return json.loads(self.calls[n].content)

    def paths(self) -> List[str]:
        return [f"{c.method} {c.url.path}" for c in self.calls]


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    monkeypatch.setattr(client_mod.httpx, "request", request)
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def client() -> VercelClient:
    return VercelProvider().build_client(dict(CRED), lambda c: None)


def error(status: int, code: str, message: str = "No", **more: Any) -> httpx.Response:
    body = {"error": {"code": code, "message": message, **more}}
    return httpx.Response(status, json=body)


class TestVercelConformance(ProviderConformance):
    provider = VercelProvider()
    credential_fixtures = [CRED, {"user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = VercelClient()
    for op in VercelProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_connect_form():
    meta = provider_metadata(VercelProvider())
    assert meta["auth_type"] == "token"
    assert [f["key"] for f in meta["fields"]] == ["access_token", "team"]
    assert meta["fields"][1]["optional"] is True


@pytest.fixture
def two_teams(api):
    api.routes[("GET", "/v2/user")] = {
        "user": {"id": "User_1", "username": "ada", "defaultTeamId": "team_A"}
    }
    api.routes[("GET", "/v2/teams")] = {
        "teams": [
            {"id": "team_A", "slug": "acme", "name": "Acme"},
            {"id": "team_B", "slug": "side", "name": "Side Project"},
        ]
    }
    return api


def test_token_connects_in_the_default_team(two_teams):
    provider = VercelProvider()
    ok, message, credential = provider.verify_token({"access_token": " vcp_x "})
    assert ok and message == "Vercel connected: ada in Acme"
    assert provider.identity_of(credential) == "user_1:team_a"
    assert provider.default_alias(credential) == "Acme"
    assert two_teams.calls[0].headers["authorization"] == "Bearer vcp_x"


@pytest.mark.parametrize("typed", ["side", "Side Project", "vercel.com/side/"])
def test_token_connects_in_the_named_team(two_teams, typed):
    ok, _message, credential = VercelProvider().verify_token(
        {"access_token": "x", "team": typed}
    )
    assert ok and credential["team_id"] == "team_B"


def test_unknown_team_and_bad_token_are_refused(two_teams):
    provider = VercelProvider()
    ok, message, _ = provider.verify_token({"access_token": "x", "team": "nope"})
    assert not ok and "It can use: acme, side" in message
    two_teams.routes[("GET", "/v2/user")] = error(403, "forbidden", invalidToken=True)
    ok, message, _ = provider.verify_token({"access_token": "x"})
    assert not ok and "did not accept the token" in message
    assert provider.verify_token({})[0] is False


# ── transport ───────────────────────────────────────────────────────────


def test_every_call_names_the_team(api, client):
    api.routes[("GET", "/v5/domains")] = {"domains": []}
    client.list_domains()
    client.list_domains(team="side")
    client.list_domains(team="team_B")
    seen = [dict(c.url.params) for c in api.calls]
    assert [{k: v for k, v in q.items() if k != "limit"} for q in seen] == [
        {"teamId": "team_A"},
        {"slug": "side"},
        {"teamId": "team_B"},
    ]


def test_error_wording():
    dead = {"error": {"message": "Not authorized", "invalidToken": True}}
    assert "reconnect Vercel" in describe_error(403, dead)
    role = {"error": {"message": "You don't have permission"}}
    assert "role in this team" in describe_error(403, role)
    assert "team it belongs to" in describe_error(404, {"error": {"message": "x"}})
    assert describe_error(400, {"error": {"message": "Bad name."}}) == "Bad name"
    assert describe_error(502, "<html>") == "Vercel returned HTTP 502"


def test_retries(api, client):
    api.routes[("DELETE", "/v9/projects/site")] = Seq([error(429, "rate_limited"), {}])
    assert client.delete_project("site")["ok"] and len(api.calls) == 2
    api.calls.clear()
    api.routes[("DELETE", "/v9/projects/site")] = error(500, "internal")
    assert "error" in client.delete_project("site") and len(api.calls) == 1
    api.calls.clear()
    api.routes[("GET", "/v5/domains")] = Seq([error(500, "internal"), {"domains": []}])
    assert client.list_domains()["ok"] and len(api.calls) == 2


def test_price_turns_a_team_name_into_its_id(api, client):
    api.routes[("GET", "/v2/teams")] = {"teams": [{"id": "team_B", "slug": "side"}]}
    base = "/v1/registrar/domains/a.dev"
    api.routes[("GET", f"{base}/availability")] = {"available": True}
    api.routes[("GET", f"{base}/price")] = {"years": 1, "purchasePrice": 13}
    result = client.price_domain("a.dev", team="side")["result"]
    assert result == {
        "domain": "a.dev",
        "available": True,
        "years": 1,
        "purchasePrice": 13,
    }
    assert api.calls[-1].url.params["teamId"] == "team_B"


# ── folder deployments ──────────────────────────────────────────────────


@pytest.fixture
def site(tmp_path):
    files = {
        "index.html": "<h1>Hi</h1>",
        "src/app.js": "run()",
        "src/.env.local": "KEY=1",
        ".env": "SECRET=1",
        ".env.example": "SECRET=",
        "node_modules/x/index.js": "x",
        ".git/config": "x",
        "dist/out.js": "x",
        "notes/draft.md": "x",
        "notes/keep.md": "x",
        ".gitignore": "/dist\nnotes/*\n!notes/keep.md\n",
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def test_folder_choice_leaves_out_secrets_and_ignored_files(site):
    chosen = collect(str(site))
    assert [f.name for f in chosen.files] == [
        ".env.example",
        "index.html",
        "notes/keep.md",
        "src/app.js",
    ]
    assert chosen.env_files == [".env", "src/.env.local"]
    html = next(f for f in chosen.files if f.name == "index.html")
    assert html.sha == hashlib.sha1(b"<h1>Hi</h1>").hexdigest() and html.size == 11
    (site / ".vercelignore").write_text("src\n", encoding="utf-8")
    names = [f.name for f in collect(str(site)).files]
    assert "dist/out.js" in names and "src/app.js" not in names


def test_ignore_patterns():
    rules = IgnoreRules("# note\n*.log\nbuild/\n/top.txt\na/**/z\n[Dd]ebug?.txt\n")
    assert rules.ignores("deep/x.log", False)
    assert rules.ignores("pkg/build", True) and not rules.ignores("build", False)
    assert rules.ignores("top.txt", False) and not rules.ignores("in/top.txt", False)
    assert rules.ignores("a/b/c/z", False) and rules.ignores("a/z", False)
    assert rules.ignores("debug1.txt", False) and not rules.ignores("debug.txt", False)


def test_only_missing_files_are_uploaded(api, client, site):
    html = hashlib.sha1(b"<h1>Hi</h1>").hexdigest()
    api.routes[("POST", "/v13/deployments")] = Seq(
        [
            error(400, "missing_files", missing=[html, html]),
            {**DEPLOYMENT, "target": None},
        ]
    )
    api.routes[("POST", "/v2/files")] = {"urls": []}
    result = client.deploy_folder(str(site), "site")["result"]
    assert api.paths() == [
        "POST /v13/deployments",
        "POST /v2/files",
        "POST /v13/deployments",
    ]
    upload = api.calls[1]
    assert upload.headers["x-vercel-digest"] == html
    assert upload.content == b"<h1>Hi</h1>"
    body = api.sent()
    assert body["project"] == "site" and "target" not in body
    assert {"file": "index.html", "sha": html, "size": 11} in body["files"]
    assert api.calls[-1].url.params["skipAutoDetectionConfirmation"] == "1"
    assert result["environment"] == "preview" and result["uploaded"] == 1
    assert result["left_out_env_files"] == [".env", "src/.env.local"]


def test_production_deploy_and_missing_project(api, client, site):
    api.routes[("POST", "/v13/deployments")] = DEPLOYMENT
    client.deploy_folder(str(site), "site", production=True, framework="vite")
    assert api.sent()["target"] == "production"
    assert api.sent()["projectSettings"] == {"framework": "vite"}
    api.routes[("POST", "/v13/deployments")] = error(404, "project_not_found")
    assert "create_vercel_project" in client.deploy_folder(str(site), "new")["error"]


def test_empty_or_missing_folder_is_refused(tmp_path):
    with pytest.raises(ValueError, match="nothing to deploy"):
        collect(str(tmp_path))
    with pytest.raises(ValueError, match="Folder not found"):
        collect(str(tmp_path / "gone"))


# ── deployments ─────────────────────────────────────────────────────────


def test_waiting_for_a_build_ends_with_its_log_on_failure(api, client):
    api.routes[("GET", "/v13/deployments/dpl_1")] = Seq(
        [
            {**DEPLOYMENT, "readyState": "BUILDING"},
            {**DEPLOYMENT, "readyState": "ERROR", "errorMessage": "exit 1"},
        ]
    )
    api.routes[("GET", "/v3/deployments/dpl_1/events")] = [
        {"type": "stdout", "payload": {"text": "Building\n"}},
        {"type": "deployment-state", "payload": {"text": "skip"}},
        {"type": "stderr", "payload": {"text": "Module not found"}},
    ]
    result = client.get_deployment("dpl_1", wait_seconds=60)["result"]
    assert result["state"] == "ERROR" and result["error"] == "exit 1"
    assert result["build_log_end"] == "Building\nModule not found"


def test_deployment_by_url():
    assert host_of("https://site-1.vercel.app/about?x=1") == "site-1.vercel.app"
    assert host_of("dpl_1") == "dpl_1"


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        ({"type": "github", "repoId": 7}, {"repoId": 7}),
        ({"type": "gitlab", "projectId": 8}, {"projectId": 8}),
        (
            {"type": "bitbucket", "uuid": "u", "workspaceUuid": "w"},
            {"repoUuid": "u", "workspaceUuid": "w"},
        ),
    ],
)
def test_branch_deploy_uses_the_linked_repository(api, client, link, expected):
    project = {"id": "prj_1", "name": "site", "link": link}
    api.routes[("GET", "/v9/projects/site")] = project
    api.routes[("POST", "/v13/deployments")] = DEPLOYMENT
    client.deploy_branch("site", "main")
    source = api.sent()["gitSource"]
    assert source == {"type": link["type"], "ref": "main", **expected}
    api.routes[("GET", "/v9/projects/site")] = {"id": "prj_1", "name": "site"}
    assert "deploy_vercel_folder" in client.deploy_branch("site", "main")["error"]


def test_promote_switches_a_production_build_and_rebuilds_a_preview(api, client):
    api.routes[("GET", "/v13/deployments/dpl_1")] = DEPLOYMENT
    api.routes[("POST", "/v10/projects/prj_1/promote/dpl_1")] = {}
    assert client.promote("dpl_1")["result"]["promoted"]["id"] == "dpl_1"
    api.routes[("GET", "/v13/deployments/dpl_1")] = {**DEPLOYMENT, "target": None}
    api.routes[("POST", "/v13/deployments")] = {**DEPLOYMENT, "id": "dpl_2"}
    result = client.promote("dpl_1")["result"]
    assert result["id"] == "dpl_2" and "goes live" in result["note"]
    assert api.sent() == {
        "name": "site",
        "deploymentId": "dpl_1",
        "target": "production",
    }


def test_rollback_picks_the_version_before_the_live_one(api, client):
    api.routes[("GET", "/v9/projects/site")] = {
        "id": "prj_1",
        "targets": {"production": {"id": "dpl_live", "createdAt": 200}},
    }

    def row(uid, created):
        return {"uid": uid, "created": created, "state": "READY"}

    api.routes[("GET", "/v7/deployments")] = {
        "deployments": [row("dpl_new", 300), row("dpl_live", 200), row("dpl_old", 100)]
    }
    api.routes[("POST", "/v1/projects/prj_1/rollback/dpl_old")] = {}
    result = client.rollback("site", reason="broken")["result"]
    assert result["rolled_back_to"]["id"] == "dpl_old"
    assert api.calls[-1].url.params["description"] == "broken"
    api.routes[("GET", "/v7/deployments")] = {"deployments": [row("dpl_live", 200)]}
    assert "no earlier" in client.rollback("site")["error"]


# ── variables ───────────────────────────────────────────────────────────


def test_variables_are_upserted_and_values_never_listed(api, client):
    path = "/v10/projects/site/env"
    api.routes[("POST", path)] = {"created": [{"key": "A"}, {"key": "B"}], "failed": []}
    result = client.set_env("site", {"A": 1, "B": None}, sensitive=True)["result"]
    assert result["set"] == ["A", "B"]
    assert api.calls[-1].url.params["upsert"] == "true"
    assert api.sent()[0] == {
        "key": "A",
        "value": "1",
        "type": "sensitive",
        "target": ["production", "preview"],
    }
    assert api.sent()[1]["value"] == ""
    api.routes[("GET", path)] = {
        "envs": [{"id": "e1", "key": "A", "value": "cipher", "target": "production"}]
    }
    assert client.list_env("site")["result"]["variables"] == [
        {"id": "e1", "key": "A", "environments": ["production"]}
    ]


def test_variable_checks(client):
    with pytest.raises(ValueError, match="Unknown environment staging"):
        client.set_env("site", {"A": "1"}, environments=["staging"])
    branch = client.set_env("site", {"A": "1"}, git_branch="f1")
    assert "preview environment only" in branch["error"]


def test_variable_by_name_must_be_unique(api, client):
    path = "/v10/projects/site/env"
    api.routes[("GET", path)] = {
        "envs": [
            {"id": "e1", "key": "A", "target": ["production"]},
            {"id": "e2", "key": "A", "target": ["preview"]},
            {"id": "e3", "key": "B", "target": ["preview"]},
        ]
    }
    message = client.delete_env("site", "A")["error"]
    assert "e1 (production); e2 (preview)" in message
    assert "no variable C" in client.delete_env("site", "C")["error"]
    api.routes[("DELETE", "/v9/projects/site/env/e3")] = {}
    assert client.delete_env("site", "B")["ok"]
    api.routes[("GET", "/v1/projects/site/env/e2")] = {"key": "A", "type": "sensitive"}
    assert "never shows" in client.get_env_value("site", "e2")["error"]


# ── domains, firewall, config ───────────────────────────────────────────


def test_new_domain_comes_with_the_records_to_add(api, client):
    api.routes[("POST", "/v10/projects/site/domains")] = {
        "name": "a.dev",
        "verified": False,
    }
    api.routes[("GET", "/v6/domains/a.dev/config")] = {
        "misconfigured": True,
        "recommendedIPv4": [
            {"rank": 2, "value": ["2.2"]},
            {"rank": 1, "value": ["1.1"]},
        ],
        "recommendedCNAME": [{"rank": 1, "value": "cname.vercel-dns.com"}],
    }
    setup = client.add_project_domain("site", "a.dev")["result"]["setup"]
    assert setup["configured"] is False
    assert setup["records_to_add"] == {
        "A (apex domain)": ["1.1"],
        "CNAME (subdomain)": "cname.vercel-dns.com",
    }


def test_dns_record_shapes(api, client):
    api.routes[("POST", "/v2/domains/a.dev/records")] = {"uid": "rec_1"}
    client.create_dns_record("a.dev", "mx", "@", "mx.a.dev")
    assert api.sent() == {
        "type": "MX",
        "name": "",
        "value": "mx.a.dev",
        "mxPriority": 10,
    }
    srv = {"priority": 1, "weight": 1, "port": 1, "target": "t"}
    client.create_dns_record("a.dev", "SRV", "_sip", srv=srv)
    assert api.sent() == {"type": "SRV", "name": "_sip", "srv": srv}
    assert "needs a value" in client.create_dns_record("a.dev", "A")["error"]


def test_unblock_removes_every_rule_for_the_address(api, client):
    api.routes[("GET", "/v9/projects/site")] = {"id": "prj_1"}
    api.routes[("GET", "/v1/security/firewall/config/active")] = {
        "ips": [
            {"id": "i1", "ip": "1.1.1.1"},
            {"id": "i2", "ip": "1.1.1.1"},
            {"id": "i3", "ip": "2.2.2.2"},
        ]
    }
    api.routes[("PATCH", "/v1/security/firewall/config")] = {}
    assert client.unblock_ip("site", "1.1.1.1")["result"]["rules_removed"] == 2
    assert api.sent() == {"action": "ip.remove", "id": "i2", "value": None}
    assert "no rule" in client.unblock_ip("site", "9.9.9.9")["error"]


def test_config_items(api, client):
    path = "/v1/global-config/ecfg_1/items"
    api.routes[("PATCH", path)] = {"status": "ok"}
    client.update_config_items("ecfg_1", {"sale": False}, ["old"])
    assert api.sent() == {
        "items": [
            {"operation": "upsert", "key": "sale", "value": False},
            {"operation": "delete", "key": "old"},
        ]
    }
    api.routes[("GET", path)] = [{"key": "sale", "value": False}]
    assert client.get_config_items("ecfg_1")["result"] == {"items": {"sale": False}}


# ── runtime logs ────────────────────────────────────────────────────────


def test_runtime_logs_stop_when_the_stream_goes_quiet(api, client, monkeypatch):
    api.routes[("GET", "/v13/deployments/dpl_1")] = DEPLOYMENT

    class Stream:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def iter_lines(self):
            yield json.dumps(
                {
                    "level": "error",
                    "message": "boom",
                    "requestMethod": "GET",
                    "requestPath": "/api",
                    "responseStatusCode": 500,
                    "source": "serverless",
                }
            )
            yield ""
            yield json.dumps({"source": "delimiter"})
            raise httpx.ReadTimeout("quiet")

    monkeypatch.setattr(client_mod.httpx, "stream", lambda *a, **k: Stream())
    result = client.get_runtime_logs("dpl_1", seconds=5)["result"]
    assert result["entries"] == [
        {
            "level": "error",
            "request": "GET /api",
            "status": 500,
            "source": "serverless",
            "message": "boom",
        }
    ]


def test_operation_errors_reach_the_agent_as_messages(api, client):
    ops = {op.name: op for op in VercelProvider().operations()}
    result = run(ops["get_vercel_project"].fn(client, {"project": "gone"}))
    assert result["status"] == "error" and "Not Found" in result["message"]
