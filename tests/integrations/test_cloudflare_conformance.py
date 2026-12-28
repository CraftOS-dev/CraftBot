"""Cloudflare provider conformance + transport, client and connect tests.

No network: httpx is replaced by a mock transport that plays both
``api.cloudflare.com`` and Cloudflare's hosted server. For the hosted server
it reads the request out of the program CraftBot sends, so the same client
tests run through both ways to connect.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import re
from pathlib import Path
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers.cloudflare._transport as transport_mod
import craftos_integrations.providers.cloudflare.provider as provider_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.cloudflare import CloudflareProvider
from craftos_integrations.providers.cloudflare._blake3 import blake3
from craftos_integrations.providers.cloudflare._files import collect
from craftos_integrations.providers.cloudflare._transport import (
    HOSTED,
    TOKEN_URL,
    CloudflareError,
    hosted_failure,
    parse_rpc,
    program,
)
from craftos_integrations.providers.cloudflare.client import (
    CloudflareClient,
    modules_of,
    redirect_rule,
    rule_target,
)

from .conformance import ProviderConformance

ACCOUNT = "a" * 32
ZONE = "b" * 32
TOKEN = {"kind": "token", "access_token": "cf-token", "account_id": ACCOUNT}
SIGNED_IN = {
    "kind": "oauth",
    "access_token": "mcp-1",
    "refresh_token": "ref-1",
    "token_expiry": 9999999999.0,
    "client_id": "client-1",
    "user_id": "user:U1",
    "email": "Ada@Example.com",
    "account_id": ACCOUNT,
}


def run(coro):
    return asyncio.run(coro)


class Call:
    def __init__(self, method, path, body, headers, query):
        self.method, self.path, self.body = method, path, body
        self.headers, self.query = headers, query


class Seq(list):
    """One answer per call; the last one repeats."""


class Cloudflare:
    """Scripted API: ``routes[(method, path)]`` is a result, an httpx
    Response, a Seq of them, or a function of the call."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {
            ("GET", "/zones"): [{"id": ZONE, "name": "acme.dev"}]
        }
        self.calls: List[Call] = []
        self.tokens = {"mcp-1", "cf-token"}
        self.rpc: List[str] = []
        self.tool_text: Any = None

    # one API request, whichever way it came
    def answer(self, call: Call) -> httpx.Response:
        self.calls.append(call)
        answer = self.routes.get((call.method, call.path))
        if isinstance(answer, Seq):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(call)
        if answer is None and (call.method, call.path) not in self.routes:
            return refusal(404, 7003, "No route for that URI")
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(
            200, json={"success": True, "errors": [], "messages": [], "result": answer}
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        url = str(request.url)
        if url == HOSTED:
            return self.hosted(request)
        if url.startswith("https://api.cloudflare.com/client/v4"):
            path = request.url.raw_path.decode().split("?")[0]
            kind = request.headers.get("content-type", "")
            body: Any = request.content or None
            if "json" in kind:
                body = json.loads(request.content)
            elif "multipart" in kind:
                body = form_of(request)
            return self.answer(
                Call(
                    request.method,
                    path.replace("/client/v4", "", 1),
                    body,
                    dict(request.headers),
                    dict(request.url.params),
                )
            )
        return self.routes[(request.method, url)]

    def hosted(self, request: httpx.Request) -> httpx.Response:
        if request.headers["authorization"].split()[-1] not in self.tokens:
            return httpx.Response(401, json={"error": "invalid_token"})
        message = json.loads(request.content)
        self.rpc.append(message["method"])
        if message["method"] == "initialize":
            result: Any = {"protocolVersion": "2025-06-18"}
        elif message["method"] == "notifications/initialized":
            return httpx.Response(202)
        elif message["params"]["name"] == "whoami":
            text = json.dumps({"id": "user:U1", "email": "ada@example.com"})
            result = {"content": [{"type": "text", "text": text}]}
        else:
            result = self.execute(message["params"]["arguments"])
        body = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "mcp-session-id": "s1"},
            text=f"event: message\ndata: {json.dumps(body)}\n\n",
        )

    def execute(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        assert arguments["truncate"] is False
        call = call_of(arguments["code"])
        response = self.answer(call)
        if response.status_code >= 400:
            text = (
                f"Error: Cloudflare API error: {call.method} {call.path} returned HTTP "
                f"{response.status_code} (Ray ID 8f).\n\n{response.text}\n\nAsk for it."
            )
            return {"isError": True, "content": [{"type": "text", "text": text}]}
        if "fetch(" in arguments["code"]:
            data = base64.b64encode(response.content).decode()
            value: Any = {"base64": data, "byteLength": len(response.content)}
        elif "json" in response.headers.get("content-type", ""):
            value = response.json()
        else:
            value = response.text
        return {"content": [{"type": "text", "text": json.dumps({"r": value})}]}


def refusal(status: int, code: int, message: str) -> httpx.Response:
    body = {"success": False, "errors": [{"code": code, "message": message}]}
    return httpx.Response(status, json={**body, "result": None})


def form_of(request: httpx.Request) -> Dict[str, Any]:
    from email.parser import BytesParser

    head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
    message = BytesParser().parsebytes(head + request.content)
    return {
        part.get_param("name", header="content-disposition"): part.get_payload(
            decode=True
        )
        for part in message.get_payload()
    }


def literal(code: str, name: str) -> Any:
    found = re.search(rf"\b{name}: ", code)
    if not found:
        return None
    return json.JSONDecoder().raw_decode(code[found.end() :])[0]


def call_of(code: str) -> Call:
    """The request a program sends, read from its literals."""
    raw = re.search(r'fetch\("https://api.cloudflare.com/client/v4([^"]+)", ', code)
    if raw:
        options = json.JSONDecoder().raw_decode(code[raw.end() :])[0]
        return Call(options["method"], raw.group(1), None, options["headers"], {})
    url = httpx.URL("https://x" + literal(code, "path"))
    body: Any = None
    appended = re.findall(r"form\.append\((.+)\);", code)
    if appended:
        body = {}
        for args in appended:
            name = json.JSONDecoder().raw_decode(args)[0]
            blob = re.search(r'bytes\("([^"]*)"\)', args)
            text = args[len(json.dumps(name)) + 2 :]
            body[name] = (
                base64.b64decode(blob.group(1)) if blob else json.loads(text).encode()
            )
    elif "body: bytes(" in code:
        found = re.search(r'body: bytes\("([^"]*)"\)', code)
        body = base64.b64decode(found.group(1))
    elif "body: " in code:
        body = literal(code, "body")
    path = url.raw_path.decode().split("?")[0]
    headers = {k.lower(): v for k, v in (literal(code, "headers") or {}).items()}
    return Call(literal(code, "method"), path, body, headers, dict(url.params))


@pytest.fixture
def cf(monkeypatch):
    fake = Cloudflare()
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    monkeypatch.setattr(transport_mod.httpx, "request", request)
    monkeypatch.setattr(transport_mod.time, "sleep", lambda s: None)
    return fake


@pytest.fixture(params=["token", "oauth"])
def client(request) -> CloudflareClient:
    credential = TOKEN if request.param == "token" else SIGNED_IN
    return CloudflareProvider().build_client(dict(credential), lambda c: None)


class TestCloudflareConformance(ProviderConformance):
    provider = CloudflareProvider()
    credential_fixtures = [SIGNED_IN, TOKEN, {"access_token": "t"}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = CloudflareClient()
    for op in CloudflareProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_connect_form_offers_both_ways():
    meta = provider_metadata(CloudflareProvider())
    assert meta["auth_type"] == "both"
    assert [f["key"] for f in meta["fields"]] == ["api_token", "account_id"]
    assert "Full access" in meta["connect_help"][0]


def test_identities_never_show_the_token():
    provider = CloudflareProvider()
    assert provider.identity_of(SIGNED_IN) == "user:u1"
    assert provider.identity_of(TOKEN) == f"account:{ACCOUNT}"
    lone = provider.identity_of({"kind": "token", "access_token": "secret"})
    assert lone.startswith("token:") and "secret" not in lone


@pytest.fixture
def sign_in(cf, monkeypatch):
    saved: Dict[str, Any] = {}
    monkeypatch.setattr(
        provider_mod, "load_credential", lambda name, cls: saved.get(name)
    )
    monkeypatch.setattr(provider_mod, "save_credential", saved.__setitem__)
    monkeypatch.setattr(provider_mod, "remove_credential", lambda n: saved.pop(n, None))
    cf.routes[("POST", provider_mod.REGISTER_URL)] = httpx.Response(
        201, json={"client_id": "client-1"}
    )
    cf.routes[("GET", provider_mod.METADATA_URL)] = httpx.Response(
        200, json={"scopes_supported": ["user:read", "zone.read", "zone.write"]}
    )
    cf.routes[("GET", "/accounts")] = [{"id": ACCOUNT, "name": "Acme"}]
    return saved


def test_one_click_sign_in(sign_in, monkeypatch):
    seen: Dict[str, Any] = {}

    async def fake_run(self):
        seen.update(
            client=self._client_id(),
            pkce=self.use_pkce,
            scopes=self.scopes,
            params=dict(self.extra_auth_params),
        )
        return {"access_token": "mcp-1", "refresh_token": "r", "expires_in": 3600}

    monkeypatch.setattr(provider_mod.OAuthFlow, "run", fake_run)
    identity, credential, message = run(CloudflareProvider().run_login())
    assert seen == {
        "client": "client-1",
        "pkce": True,
        "scopes": "user:read zone.read",
        "params": {"resource": HOSTED},
    }
    assert identity == "user:u1"
    assert message == "Cloudflare connected: ada@example.com"
    assert credential["account_id"] == ACCOUNT and credential["kind"] == "oauth"
    assert provider_mod.REGISTRATION_FILE in sign_in


def test_failed_sign_in_registers_again_next_time(sign_in, monkeypatch):
    async def fake_run(self):
        return {"error": "access_denied"}

    monkeypatch.setattr(provider_mod.OAuthFlow, "run", fake_run)
    identity, credential, message = run(CloudflareProvider().run_login())
    assert identity is None and credential is None and "access_denied" in message
    assert provider_mod.REGISTRATION_FILE not in sign_in


def test_token_check(cf):
    cf.routes[("GET", "/user/tokens/verify")] = {"status": "active"}
    cf.routes[("GET", "/user")] = refusal(403, 10000, "Authentication error")
    cf.routes[("GET", "/accounts")] = [{"id": ACCOUNT, "name": "Acme"}]
    ok, message, credential = CloudflareProvider().verify_token({"api_token": " t "})
    assert ok and message == "Cloudflare connected: Acme"
    assert credential["account_id"] == ACCOUNT
    cf.routes[("GET", "/user/tokens/verify")] = refusal(401, 1000, "Invalid API Token")
    ok, message, _ = CloudflareProvider().verify_token({"api_token": "t"})
    assert not ok and "copied it all" in message
    cf.routes[("GET", f"/accounts/{ACCOUNT}/tokens/verify")] = {"status": "active"}
    ok, _, _ = CloudflareProvider().verify_token(
        {"api_token": "t", "account_id": ACCOUNT}
    )
    assert ok


# ── the hosted way ──────────────────────────────────────────────────────


def test_values_cannot_become_code():
    evil = '"}); fetch("https://evil.test"); ({"'
    code = program("POST", "/x", json={"name": evil + "\u2028"})
    assert json.dumps(evil)[1:-1] in code and "\u2028" not in code
    assert call_of(code).body == {"name": evil + "\u2028"}


def test_expired_sign_in_refreshes_once_and_is_saved(cf):
    saved: List[Dict[str, Any]] = []
    client = CloudflareProvider().build_client(
        {**SIGNED_IN, "access_token": "old"}, saved.append
    )
    cf.routes[("POST", TOKEN_URL)] = httpx.Response(
        200, json={"access_token": "mcp-1", "refresh_token": "ref-2", "expires_in": 60}
    )
    assert client.get_zone(ZONE)["error"].startswith("No route")
    assert saved[0]["access_token"] == "mcp-1" and saved[0]["refresh_token"] == "ref-2"
    assert cf.rpc.count("initialize") == 1


def test_dead_sign_in_asks_to_reconnect(cf):
    client = CloudflareProvider().build_client(
        {**SIGNED_IN, "access_token": "old"}, lambda c: None
    )
    cf.routes[("POST", TOKEN_URL)] = httpx.Response(
        400, json={"error": "invalid_grant"}
    )
    result = client.list_zones()
    assert "Reconnect Cloudflare" in result["error"]


def test_hosted_errors_keep_status_and_body():
    text = (
        "Error: Cloudflare API error: GET /zones/x returned HTTP 403 (Ray ID 8f).\n\n"
        '{\n  "success": false,\n  "errors": [{"code": 10000, "message": "No"}]\n}\n\n'
        "The endpoint needs zone.read."
    )
    error = hosted_failure(text)
    assert error.status == 403 and error.body["errors"][0]["code"] == 10000
    assert hosted_failure("Error: boom").status == 0


def test_rpc_answers_from_json_and_streams():
    body = '{"jsonrpc":"2.0","id":2,"result":{"a":1}}'
    assert parse_rpc("application/json", body, 2)["result"] == {"a": 1}
    stream = f'data: {{"method":"x"}}\r\n\r\nevent: message\r\ndata: {body}\r\n\r\n'
    assert parse_rpc("text/event-stream", stream, 2)["result"] == {"a": 1}
    assert parse_rpc("application/json", body, 3) is None


def test_large_uploads_need_a_token(cf, tmp_path, monkeypatch):
    monkeypatch.setattr(transport_mod, "MAX_HOSTED_BODY", 3)
    big = tmp_path / "big.bin"
    big.write_bytes(b"12345")
    client = CloudflareProvider().build_client(dict(SIGNED_IN), lambda c: None)
    assert "API token" in client.upload_object("photos", str(big))["error"]


# ── shared behaviour, both ways ─────────────────────────────────────────


def test_missing_permission_names_the_fix(cf, client):
    cf.routes[("GET", f"/zones/{ZONE}")] = refusal(403, 10000, "Authentication error")
    message = client.get_zone(ZONE)["error"]
    fix = "Full access" if client._load().kind == "oauth" else "dash.cloudflare.com"
    assert message.startswith("Authentication error.") and fix in message


def test_zone_from_any_name_inside_it(cf, client):
    cf.routes[("GET", "/zones")] = lambda call: (
        [{"id": ZONE}] if call.query["name"] == "acme.dev" else []
    )
    assert client._zone("https://api.eu.acme.dev/x") == ZONE
    assert client._zone(ZONE.upper()) == ZONE
    with pytest.raises(ValueError, match="other.dev is not a domain"):
        client._zone("other.dev")


def test_dns_records(cf, client):
    path = f"/zones/{ZONE}/dns_records"
    record = {"id": "c" * 32, "type": "A", "name": "x.acme.dev", "content": "1.1.1.1"}
    cf.routes[("POST", path)] = record
    client.create_dns_record("acme.dev", "a", "x.acme.dev", "1.1.1.1", proxied=False)
    assert cf.calls[-1].body == {
        "type": "A",
        "name": "x.acme.dev",
        "content": "1.1.1.1",
        "proxied": False,
        "ttl": 1,
    }
    client.create_dns_record("acme.dev", "MX", "@", "mx.acme.dev")
    assert cf.calls[-1].body["priority"] == 10
    cf.routes[("GET", path)] = [record]
    cf.routes[("PATCH", f"{path}/{'c' * 32}")] = {**record, "content": "2.2.2.2"}
    changed = client.update_dns_record("acme.dev", "x.acme.dev", content="2.2.2.2")
    assert changed["result"]["content"] == "2.2.2.2"
    assert cf.calls[-1].body == {"type": "A", "content": "2.2.2.2"}
    cf.routes[("GET", path)] = [record, {**record, "id": "d" * 32}]
    assert "Use an id" in client.delete_dns_record("acme.dev", "x.acme.dev")["error"]


def test_first_redirect_creates_the_list_and_later_ones_join_it(cf, client):
    entry = f"/zones/{ZONE}/rulesets/phases/http_request_dynamic_redirect/entrypoint"
    cf.routes[("GET", entry)] = refusal(404, 10003, "could not find entrypoint")
    cf.routes[("PUT", entry)] = {"rules": []}
    assert client.create_redirect(ZONE, "https://acme.dev/a", "https://b.dev")["ok"]
    assert len(cf.calls[-1].body["rules"]) == 1
    cf.routes[("GET", entry)] = {"id": "rs1", "rules": [{"id": "r1"}]}
    cf.routes[("POST", f"/zones/{ZONE}/rulesets/rs1/rules")] = lambda call: {
        "rules": [{"id": "r2", "expression": call.body["expression"]}]
    }
    made = client.create_redirect(ZONE, "https://acme.dev/b", "https://b.dev")
    assert made["result"]["id"] == "r2"
    assert "no rule r9" in client.delete_redirect(ZONE, "r9")["error"]


def test_redirect_expressions():
    rule = redirect_rule("acme.dev/blog/*", "blog.acme.dev/${1}", 301, True, None)
    source = 'r"http*://acme.dev/blog/*"'
    assert rule["expression"] == f"(http.request.full_uri wildcard {source})"
    value = rule["action_parameters"]["from_value"]
    assert value["target_url"]["expression"] == (
        f"wildcard_replace(http.request.full_uri, {source}, "
        'r"https://blog.acme.dev/${2}")'
    )
    fixed = redirect_rule("https://a.dev/x", "https://b.dev", 302, False, "n")
    assert fixed["action_parameters"]["from_value"]["target_url"] == {
        "value": "https://b.dev"
    }
    with pytest.raises(ValueError, match="quotes"):
        redirect_rule('a.dev/"', "b.dev", 301, True, None)


def test_ip_rule_targets():
    assert rule_target("203.0.113.9/24")["value"] == "203.0.113.0/24"
    assert rule_target("jp") == {"target": "country", "value": "JP"}
    assert rule_target("as13335") == {"target": "asn", "value": "AS13335"}
    assert rule_target("2001:db8::1")["target"] == "ip6"
    with pytest.raises(ValueError, match="not an IP address"):
        rule_target("everyone")


def test_traffic_totals(cf, client):
    day = {
        "dimensions": {"date": "2026-12-24"},
        "sum": {"requests": 10, "bytes": 5, "pageViews": 3},
        "uniq": {"uniques": 2},
    }
    data = {"viewer": {"zones": [{"httpRequests1dGroups": [day, day]}]}}
    cf.routes[("POST", "/graphql")] = httpx.Response(200, json={"data": data})
    result = client.get_traffic("acme.dev", days=2)["result"]
    assert result["totals"]["requests"] == 20
    assert result["days"][0]["visitors"] == 2
    cf.routes[("POST", "/graphql")] = httpx.Response(
        200, json={"data": None, "errors": [{"message": "too wide"}]}
    )
    if client._load().kind == "token":
        assert client.get_traffic("acme.dev")["error"] == "too wide"


# ── Workers and sites ───────────────────────────────────────────────────


@pytest.fixture
def workers(cf):
    base = f"/accounts/{ACCOUNT}/workers"
    script = f"{base}/scripts/api"
    cf.routes.update(
        {
            ("GET", f"{script}/settings"): refusal(404, 10007, "not found"),
            ("PUT", script): {"id": "api"},
            ("GET", f"{script}/subdomain"): Seq([{"enabled": False}]),
            ("POST", f"{script}/subdomain"): {"enabled": True},
            ("GET", f"{base}/subdomain"): {"subdomain": "ada"},
            ("GET", f"{base}/domains"): [],
        }
    )
    return base, script


def upload_of(cf, script):
    return next(c for c in cf.calls if (c.method, c.path) == ("PUT", script)).body


def test_new_worker_is_published_and_reachable(cf, client, workers):
    base, script = workers
    cf.routes[("GET", f"{script}/subdomain")] = Seq(
        [{"enabled": False}, {"enabled": False}, {"enabled": True}]
    )
    code = "export default { fetch() { return new Response('hi') } }"
    result = client.deploy_worker("api", code=code, variables={"A": "1", "N": [1]})
    assert result["result"]["urls"] == ["https://api.ada.workers.dev"]
    form = upload_of(cf, script)
    metadata = json.loads(form["metadata"])
    assert form["worker.js"].decode() == code
    assert metadata["main_module"] == "worker.js"
    assert metadata["bindings"] == [
        {"type": "plain_text", "name": "A", "text": "1"},
        {"type": "json", "name": "N", "json": [1]},
    ]
    assert "keep_bindings" not in metadata


def test_redeploy_keeps_bindings_date_and_site(cf, client, workers):
    base, script = workers
    cf.routes[("GET", f"{script}/settings")] = {
        "bindings": [{"type": "secret_text", "name": "K"}, {"type": "d1", "name": "D"}],
        "compatibility_date": "2025-01-01",
    }
    cf.routes[("GET", f"{base}/scripts")] = [{"id": "api", "has_assets": True}]
    client.deploy_worker("api", code="addEventListener('fetch', () => {})")
    metadata = json.loads(upload_of(cf, script)["metadata"])
    assert metadata["keep_bindings"] == ["d1", "secret_text"]
    assert metadata["compatibility_date"] == "2025-01-01"
    assert metadata["keep_assets"] is True and metadata["body_part"] == "worker.js"


def test_worker_code_comes_back_as_files():
    text = (
        '--b1\r\nContent-Disposition: form-data; name="worker.js"; '
        'filename="worker.js"\r\nContent-Type: application/javascript+module\r\n\r\n'
        "export default {}\r\n\r\n--b1--\r\n"
    )
    assert modules_of(text) == {"worker.js": "export default {}\r\n"}
    assert modules_of("addEventListener()") == {"worker.js": "addEventListener()"}


@pytest.fixture
def site(tmp_path):
    folder = tmp_path / "site"
    for name, text in {
        "index.html": "<h1>Hi</h1>",
        "404.html": "gone",
        "css/a.css": "a{}",
        ".env": "SECRET=1",
        "_headers": "/*\n  X-Frame-Options: DENY",
        "node_modules/x.js": "x",
    }.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return folder


def test_site_files(site):
    found = collect(str(site))
    assert [f.name for f in found.files] == ["/404.html", "/index.html", "/css/a.css"]
    assert found.env_files == [".env"] and list(found.settings) == ["_headers"]


def test_site_uploads_what_is_missing(cf, client, workers, site):
    base, script = workers
    key = next(f for f in collect(str(site)).files if f.name == "/index.html").sha()
    session = f"{script}/assets-upload-session"
    cf.routes[("POST", session)] = {"jwt": "up", "buckets": [[key]]}
    cf.routes[("POST", f"{base}/assets/upload")] = {"jwt": "done"}
    result = client.deploy_site(str(site), "api")["result"]
    assert result["files"] == 3 and result["uploaded"] == 1
    assert result["left_out_env_files"] == [".env"]
    manifest = next(c for c in cf.calls if c.path == session).body["manifest"]
    assert manifest["/index.html"] == {"hash": key, "size": 11}
    upload = next(c for c in cf.calls if c.path.endswith("/assets/upload"))
    assert upload.headers["authorization"] == "Bearer up"
    assert upload.query == {"base64": "true"}
    assert upload.body[key] == base64.b64encode(b"<h1>Hi</h1>")
    metadata = json.loads(upload_of(cf, script)["metadata"])
    assert metadata["assets"]["jwt"] == "done"
    assert metadata["assets"]["config"]["not_found_handling"] == "404-page"
    assert "DENY" in metadata["assets"]["config"]["_headers"]


# ── Pages ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("size", "digest"),
    [
        (0, "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262"),
        (1023, "10108970eeda3eb932baac1428c7a2163b0e924c9a9e25b35bba72b28f70bd11"),
        (1024, "42214739f095a406f3fc83deb889744ac00df831c10daa55189b5d121c855af7"),
        (1025, "d00278ae47eb27b34faecf67b4fe263f82d5412916c1ffd97c8cb7fb814b8444"),
        (5120, "9cadc15fed8b5d854562b26a9536d9707cadeda9b143978f319ab34230535833"),
        (31744, "62b6960e1a44bcc1eb1a611a8d6235b6b4b78f32e7abc4fb4c6cdcce94895c47"),
        (102400, "bc3e3d41a1146b069abffad3c0d44860cf664390afce4d9661f7902e7943e085"),
    ],
)
def test_blake3_official_vectors(size, digest):
    assert blake3(bytes(i % 251 for i in range(size))).hex() == digest


def test_pages_file_key_matches_cloudflares_example(tmp_path):
    (tmp_path / "hello.txt").write_bytes(b"Hello, World!")
    key = collect(str(tmp_path)).files[0].pages_key()
    assert key == "7d210d8a1c7bde2e87e5d0e0a8d701ba"


def test_pages_deploy(cf, client, site):
    base = f"/accounts/{ACCOUNT}/pages/projects"
    cf.routes.update(
        {
            ("GET", f"{base}/site"): refusal(404, 8000007, "Project not found"),
            ("POST", base): {"name": "site"},
            ("GET", f"{base}/site/upload-token"): {"jwt": "pj"},
            ("POST", "/pages/assets/check-missing"): lambda c: c.body["hashes"][:1],
            ("POST", "/pages/assets/upload"): None,
            ("POST", "/pages/assets/upsert-hashes"): None,
            ("POST", f"{base}/site/deployments"): {"id": "d1", "url": "https://x"},
        }
    )
    assert "Set create to true" in client.deploy_pages(str(site), "site")["error"]
    result = client.deploy_pages(str(site), "site", branch="draft", create=True)
    assert result["result"]["url"] == "https://x" and result["result"]["uploaded"] == 1
    upload = next(c for c in cf.calls if c.path == "/pages/assets/upload")
    assert upload.headers["authorization"] == "Bearer pj"
    assert upload.body[0]["base64"] is True
    form = cf.calls[-1].body
    assert set(json.loads(form["manifest"])) == {
        "/404.html",
        "/index.html",
        "/css/a.css",
    }
    assert form["branch"] == b"draft" and b"DENY" in form["_headers"]


# ── storage ─────────────────────────────────────────────────────────────


def test_object_round_trip_is_byte_exact(cf, client, tmp_path):
    data = b'{ "a":1 }\n'
    source = tmp_path / "data.json"
    source.write_bytes(data)
    path = f"/accounts/{ACCOUNT}/r2/buckets/photos/objects/2026/my%20data.json"
    cf.routes[("PUT", path)] = {"key": "x"}
    assert client.upload_object("photos", str(source), "2026/my data.json")["ok"]
    assert cf.calls[-1].body in (data, {"a": 1})  # the fake decodes direct JSON
    assert cf.calls[-1].headers["content-type"] == "application/json"
    cf.routes[("GET", path)] = httpx.Response(
        200, content=data, headers={"content-type": "application/json"}
    )
    saved = client.download_object("photos", "2026/my data.json", str(tmp_path / "out"))
    assert Path(saved["result"]["file"]).read_bytes() == data


def test_database_by_name(cf, client):
    base = f"/accounts/{ACCOUNT}/d1/database"
    uuid = "f64788e9-fccd-4d4a-a28a-cb84f88f6111"
    cf.routes[("GET", base)] = [
        {"name": "orders-old", "uuid": "x"},
        {"name": "orders", "uuid": uuid},
    ]
    cf.routes[("POST", f"{base}/{uuid}/query")] = [
        {"results": [{"n": 1}], "meta": {"changes": 0, "rows_read": 1}}
    ]
    result = client.query_database("orders", "SELECT 1", [5])["result"]
    assert result["rows"] == [{"n": 1}] and result["rows_read"] == 1
    assert cf.calls[-1].body == {"sql": "SELECT 1", "params": [5]}
    with pytest.raises(ValueError, match="no D1 database named nope"):
        client.query_database("nope", "SELECT 1")


def test_kv_values(cf, client):
    space = f"/accounts/{ACCOUNT}/storage/kv/namespaces/{'e' * 32}"
    path = f"{space}/values/user%3A1%2Fx"
    cf.routes[("PUT", path)] = None
    client.set_value("e" * 32, "user:1/x", {"plan": "pro"}, expires_in_seconds=60)
    assert cf.calls[-1].body == b'{"plan": "pro"}'
    assert cf.calls[-1].query == {"expiration_ttl": "60"}
    cf.routes[("GET", path)] = httpx.Response(200, content=b"12")
    assert client.get_value("e" * 32, "user:1/x")["result"]["value"] == "12"
    cf.routes[("GET", path)] = httpx.Response(200, content=b"\xff\x00")
    assert "save_dir" in client.get_value("e" * 32, "user:1/x")["error"]


# ── tunnels and email ───────────────────────────────────────────────────


def test_tunnel_route_keeps_the_others_and_adds_dns(cf, client):
    tunnel = "f64788e9-fccd-4d4a-a28a-cb84f88f6111"
    config = f"/accounts/{ACCOUNT}/cfd_tunnel/{tunnel}/configurations"
    last = {"service": "http_status:404"}
    other = {"hostname": "b.acme.dev", "service": "http://b"}
    old = {"hostname": "a.acme.dev", "service": "http://old"}
    cf.routes[("GET", config)] = {"config": {"ingress": [old, other, last]}}
    cf.routes[("PUT", config)] = {}
    cf.routes[("GET", f"/zones/{ZONE}/dns_records")] = []
    cf.routes[("POST", f"/zones/{ZONE}/dns_records")] = {"id": "x"}
    assert client.set_tunnel_route(tunnel, "a.acme.dev", "http://localhost:3000")["ok"]
    put = next(c for c in cf.calls if c.method == "PUT")
    assert put.body["config"]["ingress"] == [
        other,
        {"hostname": "a.acme.dev", "service": "http://localhost:3000"},
        last,
    ]
    assert cf.calls[-1].body["content"] == f"{tunnel}.cfargotunnel.com"
    assert cf.calls[-1].body["proxied"] is True


def test_email_routing_is_never_turned_on_silently(cf, client):
    base = f"/zones/{ZONE}/email/routing"
    cf.routes[("GET", base)] = {"enabled": False}
    result = client.create_email_rule("acme.dev", "hi@acme.dev", "ada@example.org")
    assert "MX records" in result["error"]
    assert all(c.method == "GET" for c in cf.calls)
    cf.routes[("POST", f"{base}/dns")] = {}
    cf.routes[("POST", f"{base}/rules")] = {"tag": "r1"}
    result = client.create_email_rule(
        "acme.dev", "hi@acme.dev", "ada@example.org", turn_on=True
    )
    assert result["result"]["id"] == "r1"


# ── any other endpoint ──────────────────────────────────────────────────


def test_call_api(cf, client):
    cf.routes[("GET", f"/accounts/{ACCOUNT}/queues")] = [{"queue_name": "q"}]
    full = "https://api.cloudflare.com/client/v4/accounts/{account_id}/queues"
    for path in ("/accounts/{account_id}/queues", full):
        result = client.call_api("get", path, query={"page": 1})
        assert result["result"]["result"] == [{"queue_name": "q"}]
    assert "path starts with" in client.call_api("GET", "https://evil.test/x")["error"]
    assert "path starts with" in client.call_api("GET", "/a/../b")["error"]
    assert "Unknown method" in client.call_api("TRACE", "/zones")["error"]


def test_busy_api_is_retried_with_a_token(cf):
    client = CloudflareProvider().build_client(dict(TOKEN), lambda c: None)
    cf.routes[("GET", "/zones")] = Seq([refusal(429, 971, "slow down"), []])
    assert client.list_zones()["result"] == {"zones": []}
    cf.routes[("POST", "/zones")] = refusal(500, 1, "internal")
    before = len(cf.calls)
    assert "internal" in client.add_zone("a.dev")["error"]
    assert len(cf.calls) == before + 1


def test_operation_errors_reach_the_agent_as_messages(cf, client):
    ops = {op.name: op for op in CloudflareProvider().operations()}
    cf.routes[("GET", "/zones")] = []
    result = run(ops["get_cloudflare_zone"].fn(client, {"zone": "nope.dev"}))
    assert result["status"] == "error" and "not a domain" in result["message"]
    with pytest.raises(CloudflareError):
        client._transport.send("GET", "/nothing")
