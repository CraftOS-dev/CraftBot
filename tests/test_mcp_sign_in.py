"""Browser sign-in for remote MCP servers: discovery, registration, PKCE,
renewal, and that a token never reaches another server."""

import asyncio
import base64
import hashlib
import json
import threading
import time
import urllib.request
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from agent_core.core.impl.mcp import client as client_module
from agent_core.core.impl.mcp import oauth
from agent_core.core.impl.mcp.client import MCPClient
from agent_core.core.impl.mcp.config import MCPConfig, MCPServerConfig
from agent_core.core.impl.mcp.oauth import MCPAuth, OAuthError, parse_challenge
from agent_core.core.impl.mcp.server import StreamableHTTPTransport, auth_for

URL = "https://mcp.example.com/v1/mcp"


class Memory(dict):
    load = dict.get
    save = dict.__setitem__

    def delete(self, key):
        self.pop(key, None)


class World:
    """An MCP server and its authorization server, as one HTTP handler."""

    def __init__(self):
        self.valid = {"token-1"}
        self.issued = 0
        self.expires_in = 3600
        self.requests = []
        self.challenge = (
            'Bearer resource_metadata="https://mcp.example.com/meta", scope="read"'
        )
        self.resource = {
            "resource": URL,
            "authorization_servers": ["https://auth.example.com/tenant"],
            "scopes_supported": ["read", "write"],
        }
        self.issuer = {
            "issuer": "https://auth.example.com/tenant",
            "authorization_endpoint": "https://auth.example.com/authorize",
            "token_endpoint": "https://auth.example.com/token",
            "registration_endpoint": "https://auth.example.com/register",
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "none"],
            "scopes_supported": ["read", "write", "offline_access"],
        }
        self.registration = {"client_id": "client-1"}
        self.insufficient = False
        self.refresh_works = True
        self.page = None

    def __call__(self, request):
        self.requests.append(request)
        address = str(request.url)
        if address == URL:
            return self._mcp(request)
        if address == "https://mcp.example.com/meta":
            return httpx.Response(200, json=self.resource)
        if "/.well-known/oauth-authorization-server" in address:
            return httpx.Response(200, json=self.issuer)
        if address.endswith("/register"):
            return httpx.Response(201, json=self.registration)
        if address.endswith("/token"):
            return self._token(request)
        return httpx.Response(404)

    def _mcp(self, request):
        token = request.headers.get("authorization", "")[len("Bearer ") :]
        if token not in self.valid:
            return httpx.Response(401, headers={"WWW-Authenticate": self.challenge})
        message = json.loads(request.content)
        if "id" not in message:
            return httpx.Response(202)
        if self.insufficient and message["method"] == "tools/call":
            return httpx.Response(
                403,
                headers={
                    "WWW-Authenticate": 'Bearer error="insufficient_scope", '
                    'scope="read write"'
                },
            )
        result = {"protocolVersion": "2025-11-25", "capabilities": {}, "tools": []}
        return httpx.Response(
            200, json={"jsonrpc": "2.0", "id": message["id"], "result": result}
        )

    def _token(self, request):
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.form = form
        if form["grant_type"] == "refresh_token" and not self.refresh_works:
            return httpx.Response(400, json={"error": "invalid_grant"})
        self.issued += 1
        token = f"token-{self.issued}"
        self.valid = {token}
        return httpx.Response(
            200,
            json={
                "access_token": token,
                "refresh_token": f"refresh-{self.issued}",
                "expires_in": self.expires_in,
            },
        )

    def sent(self, path):
        return [r for r in self.requests if r.url.path == path]


@pytest.fixture
def world(monkeypatch):
    world = World()
    world.store = Memory()

    async def open_page(url, port, path):
        world.page = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        world.port = port
        return world.answer

    world.answer = ("code-1", None)
    monkeypatch.setattr(oauth, "_store", world.store)
    monkeypatch.setattr(oauth, "_open_page", open_page)
    world.valid = set()
    transport = httpx.MockTransport(world)

    def connect(url=URL, name="notes", env=None):
        auth = MCPAuth(name, url, env, _http_transport=transport)
        return StreamableHTTPTransport(
            url, server_name=name, auth=auth, _http_transport=transport
        )

    world.connect = connect
    return world


def run(coroutine):
    return asyncio.run(coroutine)


def test_a_server_that_wants_a_sign_in_says_so(world):
    server = world.connect()
    assert run(server.connect()) is False
    assert server.auth.sign_in_required
    assert "Sign in for 'notes'" in server.last_error


def test_after_the_sign_in_the_server_connects(world):
    async def scenario():
        server = world.connect()
        await server.connect()
        await server.auth.sign_in()
        assert not server.auth.sign_in_required and server.auth.signed_in
        assert await server.connect()
        await server.disconnect()

    run(scenario())
    (registered,) = world.sent("/register")
    body = json.loads(registered.content)
    assert body["redirect_uris"] == [f"http://localhost:{world.port}/callback"]
    assert body["token_endpoint_auth_method"] == "none"
    page = world.page
    assert page["client_id"] == "client-1" and page["resource"] == URL
    # What the server asked for, and what keeps the user signed in.
    assert page["scope"] == "read offline_access"
    assert page["code_challenge_method"] == "S256" and len(page["state"]) > 20
    digest = hashlib.sha256(world.form["code_verifier"].encode()).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert page["code_challenge"] == expected
    assert world.form["resource"] == URL
    assert world.form["redirect_uri"] == page["redirect_uri"]


def _signed_in(world, **options):
    server = world.connect(**options)
    run(server.auth.sign_in())
    return server


def test_a_token_is_renewed_before_it_runs_out(world):
    world.expires_in = 30
    server = _signed_in(world)
    world.expires_in = 3600
    assert run(server.connect())
    assert world.form["grant_type"] == "refresh_token"
    assert world.form["refresh_token"] == "refresh-1"
    assert run(server.auth.access_token()) == "token-2"


def test_a_refused_token_is_renewed_and_the_request_repeated(world):
    server = _signed_in(world)

    async def scenario():
        await server.connect()
        world.valid = {"something else"}
        return await server.send_request("tools/list")

    assert "result" in run(scenario())
    assert world.issued == 2


def test_requests_at_the_same_time_renew_once(world):
    server = _signed_in(world)

    async def scenario():
        await server.connect()
        world.valid = {"something else"}
        return await asyncio.gather(
            *(server.send_request("tools/list") for _ in range(5))
        )

    assert all("result" in answer for answer in run(scenario()))
    assert world.issued == 2


def test_when_renewal_fails_the_user_signs_in_again(world):
    server = _signed_in(world)

    async def scenario():
        await server.connect()
        world.valid, world.refresh_works = {"x"}, False
        return await server.send_request("tools/list")

    answer = run(scenario())
    assert "sign-in required" in answer["error"]["message"]
    assert server.auth.sign_in_required


def test_a_missing_permission_is_asked_for_at_the_next_sign_in(world):
    server = _signed_in(world)

    async def scenario():
        await server.connect()
        world.insufficient = True
        answer = await server.send_request("tools/call", {"name": "x"})
        assert "permission" in answer["error"]["message"]
        await server.auth.sign_in()

    run(scenario())
    assert world.page["scope"] == "read write offline_access"
    # The client registered before is used again.
    assert len(world.sent("/register")) == 1


def test_a_server_with_a_key_keeps_its_own_message(world):
    world.issuer = {"issuer": "https://auth.example.com/tenant"}
    server = world.connect()
    assert run(server.connect()) is False
    assert not server.auth.sign_in_required
    assert "check this server's headers" in server.last_error


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"resource": "https://other.example.com/mcp"}, "different server"),
        ({"resource": "https://mcp.example.com/v2"}, "different server"),
        ({"authorization_servers": ["http://auth.example.com"]}, "no authorization"),
    ],
)
def test_metadata_for_another_server_is_refused(world, change, reason):
    world.resource.update(change)
    server = world.connect()
    run(server.connect())
    with pytest.raises(OAuthError, match=reason):
        run(server.auth.sign_in())
    assert world.page is None


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"issuer": "https://evil.example.com"}, "different sign-in service"),
        ({"token_endpoint": "http://auth.example.com/token"}, "usable sign-in"),
        ({"code_challenge_methods_supported": ["plain"]}, "PKCE"),
        ({"registration_endpoint": None}, "MCP_OAUTH_CLIENT_ID"),
    ],
)
def test_an_unsafe_or_closed_sign_in_service_is_explained(world, change, reason):
    world.issuer.update(change)
    with pytest.raises(OAuthError, match=reason):
        run(world.connect().auth.sign_in())
    assert world.page is None


def test_an_app_registered_by_hand(world):
    env = {"MCP_OAUTH_CLIENT_ID": "mine", "MCP_OAUTH_CLIENT_SECRET": "s:1"}
    _signed_in(world, env=env)
    assert not world.sent("/register")
    assert world.page["redirect_uri"] == "http://localhost:8765/callback"
    (token,) = world.sent("/token")
    expected = base64.b64encode(b"mine:s%3A1").decode()
    assert token.headers["authorization"] == f"Basic {expected}"
    assert "client_secret" not in world.form


def test_a_service_that_insists_on_a_secret(world):
    world.issuer["token_endpoint_auth_methods_supported"] = ["client_secret_post"]
    world.registration = {"client_id": "client-1", "client_secret": "s1"}
    _signed_in(world)
    (registered,) = world.sent("/register")
    body = json.loads(registered.content)
    assert body["token_endpoint_auth_method"] == "client_secret_post"
    assert world.form["client_secret"] == "s1"


def test_a_cancelled_sign_in_keeps_nothing(world):
    world.answer = (None, "access_denied")
    server = world.connect()
    with pytest.raises(OAuthError, match="access_denied"):
        run(server.auth.sign_in())
    assert not world.store and not server.auth.signed_in


def test_a_token_belongs_to_one_name_and_address(world):
    _signed_in(world)
    assert run(world.connect().auth.access_token()) == "token-1"
    assert run(world.connect(url=URL + "2").auth.access_token()) is None
    assert run(world.connect(name="other").auth.access_token()) is None


def test_older_servers_are_their_own_sign_in_service(world):
    world.challenge = "Bearer"
    world.resource = {}
    world.issuer.update(
        issuer="https://mcp.example.com",
        token_endpoint="https://mcp.example.com/token",
    )
    real = world.__call__

    def handler(request):
        if "oauth-protected-resource" in str(request.url):
            return httpx.Response(404)
        return real(request)

    transport = httpx.MockTransport(handler)
    auth = MCPAuth("notes", URL, _http_transport=transport)
    run(auth.sign_in())
    assert auth.signed_in and world.page["resource"] == URL


def test_plain_http_is_for_this_computer_only():
    assert oauth._secure("http://127.0.0.1:3000/mcp")
    assert not oauth._secure("http://mcp.example.com/mcp")
    assert not oauth._secure("javascript:alert(1)") and not oauth._secure(None)


def test_challenges_are_read_in_any_form():
    header = 'Basic realm="x", Bearer error=invalid_token, scope="a b"'
    assert parse_challenge(header) == {"error": "invalid_token", "scope": "a b"}
    assert parse_challenge("") == {} and parse_challenge("Basic x=1") == {}


def _config(**fields):
    data = {"name": "notes", "transport": "http", "url": URL, **fields}
    return MCPServerConfig.from_dict(data)


def test_a_configured_key_is_used_instead_of_a_sign_in(world):
    assert auth_for(_config()) is not None
    assert auth_for(_config(headers={"authorization": "Bearer key"})) is None
    assert auth_for(_config(headers={"X-Api-Key": "key"})) is not None


def test_the_client_reports_and_ends_a_sign_in(world, monkeypatch):
    client = object.__new__(MCPClient)
    client._initialized = False
    client.__init__()
    client._config = MCPConfig(mcp_servers=[_config()])
    monkeypatch.setattr(
        client_module,
        "auth_for",
        lambda config: MCPAuth(
            config.name, config.url, _http_transport=httpx.MockTransport(world)
        ),
    )
    assert client.sign_in_state("notes") == "none"
    assert client.sign_in_state("missing") == "none"
    run(client.sign_in("notes"))
    assert client.sign_in_state("notes") == "signed_in"
    run(client.sign_out("notes"))
    assert client.sign_in_state("notes") == "none" and not world.store


def test_tokens_are_kept_in_an_owner_only_file(tmp_path):
    from app.mcp.sign_in import CredentialFiles

    files = CredentialFiles(tmp_path / ".credentials")
    assert files.load("k") is None
    files.save("k", {"access_token": "secret-token"})
    assert files.load("k") == {"access_token": "secret-token"}
    files.delete("k")
    files.delete("k")
    assert files.load("k") is None


def test_the_browser_comes_back_to_craftbot(world, monkeypatch):
    """The real callback server, with a browser that signs in at once."""
    from app.mcp import sign_in
    from craftos_integrations import oauth_flow

    def browser(url):
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        back = f"{query['redirect_uri']}?code=code-9&state={query['state']}"

        def visit():
            time.sleep(0.2)
            urllib.request.urlopen(back, timeout=10).read()

        threading.Thread(target=visit).start()
        return True

    monkeypatch.setattr(oauth_flow.webbrowser, "open", browser)
    monkeypatch.setattr(oauth, "_open_page", sign_in._open_page)
    server = world.connect()
    run(server.auth.sign_in())
    assert world.form["code"] == "code-9" and server.auth.signed_in
