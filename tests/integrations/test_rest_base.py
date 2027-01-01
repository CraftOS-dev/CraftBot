"""The base that REST integrations share: sign-in, refresh, retries, errors
and files (``craftos_integrations/providers/_rest.py``)."""

from __future__ import annotations

import asyncio
import threading
import time

import httpx
import pytest

import craftos_integrations.providers._rest as rest
from craftos_integrations.providers._rest import (
    ApiError,
    RestClient,
    RestProvider,
    SignIn,
    clean,
    compact,
    ok,
    read_file,
    save_file,
    seg,
    text,
)

from ._fake_api import FakeApi, Seq, error

OPEN = SignIn(
    authorize_url="https://acme.test/authorize",
    token_url="https://acme.test/token",
    scopes=("read", "write"),
    register_url="https://acme.test/register",
    registration_file="acme_test_app.json",
    resource="https://api.acme.test",
)
OWN_APP = SignIn(
    authorize_url="https://acme.test/authorize",
    token_url="https://acme.test/token",
    id_key="ACME_SHARED_CLIENT_ID",
    secret_key="ACME_SHARED_CLIENT_SECRET",
    basic=True,
)


class AcmeClient(RestClient):
    PLATFORM_ID = "acme"
    SERVICE = "Acme"
    BASE = "https://api.acme.test/v1"
    HINTS = {403: "Ask an admin."}
    SIGN_IN = OPEN


class AcmeProvider(RestProvider):
    id = "acme"
    display_name = "Acme"
    fields = [{"key": "api_key", "label": "API key"}]
    client_cls = AcmeClient

    def _who(self, client, credential):
        me = client._call("GET", "/me")
        credential.update(user_id=text(me["id"]), email=text(me["email"]))


@pytest.fixture
def api(monkeypatch):
    return FakeApi(monkeypatch)


@pytest.fixture
def store(monkeypatch):
    """Registrations in memory: the real store is the user's own."""
    kept = {}
    monkeypatch.setattr(rest, "load_credential", lambda name, _kind: kept.get(name))
    monkeypatch.setattr(rest, "save_credential", kept.__setitem__)
    monkeypatch.setattr(
        rest, "remove_credential", lambda name: kept.pop(name, None) is not None
    )
    return kept


def client(**credential):
    saved = []
    made = AcmeProvider().build_client(
        {"access_token": "t1", **credential}, saved.append
    )
    made.saved = saved
    return made


def signed_in(**more):
    return client(
        kind="oauth", refresh_token="r1", client_id="app1", token_expiry=0.0, **more
    )


# ── values and files ────────────────────────────────────────────────────


def test_values():
    assert clean({"a": 0, "b": False, "c": None, "d": ""}) == {"a": 0, "b": False}
    assert compact({"a": {"b": None}, "c": [], "d": 0, "e": [{"f": ""}]}) == {
        "d": 0,
        "e": [{}],
    }
    assert seg(" a/b?c ") == "a%2Fb%3Fc"
    assert text(None) == "" and text({"a": 1}) == "" and text(7) == "7"


def test_files_never_replace_each_other(tmp_path):
    first = save_file(str(tmp_path / "new"), "../re:port.pdf", b"1")
    second = save_file(str(tmp_path / "new"), "../re:port.pdf", b"2")
    assert first.endswith("re_port.pdf") and second.endswith("re_port (1).pdf")
    assert read_file(first) == ("re_port.pdf", b"1", "application/pdf")
    with pytest.raises(ValueError, match="Could not read"):
        read_file(str(tmp_path / "none.txt"))
    with pytest.raises(ValueError, match="larger than 0 MB"):
        read_file(first, most_mb=0)


# ── requests ────────────────────────────────────────────────────────────


def test_a_request(api):
    api.on("GET", "/v1/things", {"things": [1]})
    body = client()._call("GET", "/things", params={"q": "a b", "n": None, "x": True})
    assert body == {"things": [1]}
    assert api.query() == {"q": "a b", "x": "true"}
    assert api.calls[0].headers["authorization"] == "Bearer t1"
    client()._call("GET", "https://api.acme.test/v1/things", auth=False)
    assert "authorization" not in api.calls[1].headers


@pytest.mark.parametrize(
    "body",
    [
        {"message": "Bad name."},
        {"error": {"message": "Bad name"}},
        {"errors": [{"detail": "Bad name"}]},
        {"error": "bad", "error_description": "Bad name"},
        [{"error": "Bad name"}],
        {"title": "Bad name"},
    ],
)
def test_errors_use_the_service_own_words(api, body):
    api.on("POST", "/v1/things", error(400, body))
    with pytest.raises(ApiError, match="^Bad name$"):
        client()._call("POST", "/things", json={})


def test_error_hints_and_plain_failures(api):
    api.on("GET", "/v1/a", error(403, {"message": "No access"}))
    with pytest.raises(ApiError, match=r"^No access\. Ask an admin\.$"):
        client()._call("GET", "/a")
    api.on("POST", "/v1/b", httpx.Response(502, text="<html>"))
    with pytest.raises(ApiError, match="^Acme returned HTTP 502$"):
        client()._call("POST", "/b")
    api.on("GET", "/v1/c", error(401))
    with pytest.raises(ApiError, match="Reconnect Acme in Settings"):
        client()._call("GET", "/c")


def test_only_reads_repeat_after_a_fault(api):
    api.on("GET", "/v1/a", Seq([error(503), {"a": 1}]))
    assert client()._call("GET", "/a") == {"a": 1}
    api.calls.clear()
    api.on("POST", "/v1/a", error(503))
    with pytest.raises(ApiError):
        client()._call("POST", "/a", json={})
    assert len(api.calls) == 1


def test_rate_limits(api):
    api.on("POST", "/v1/a", Seq([error(429, retry_after="7"), {"a": 1}]))
    assert client()._call("POST", "/a", json={}) == {"a": 1}
    assert api.pauses == [7.0]
    api.on("GET", "/v1/a", error(429, retry_after="600"))
    with pytest.raises(ApiError, match="Try again in 10 min"):
        client()._call("GET", "/a")
    api.calls.clear()
    api.on("GET", "/v1/b", error(429, {"message": "Slow down"}))
    with pytest.raises(ApiError, match="Slow down"):
        client()._call("GET", "/b")
    assert len(api.calls) == 4


def test_no_answer(api):
    def late(_request):
        raise httpx.ReadTimeout("late")

    api.on("GET", "/v1/a", late)
    with pytest.raises(ApiError, match=r"did not answer in time\.$"):
        client()._call("GET", "/a")
    api.on("POST", "/v1/a", late)
    with pytest.raises(ApiError, match="may still have been made"):
        client()._call("POST", "/a", json={})


def test_a_raw_answer_follows_to_the_file_without_the_token(api):
    api.on("GET", "/v1/f", httpx.Response(302, headers={"location": "https://cdn.x/f"}))
    api.on("GET", "https://cdn.x/f", httpx.Response(200, content=b"\x00\x01"))
    assert client()._call("GET", "/f", raw=True).content == b"\x00\x01"
    assert "authorization" not in api.calls[1].headers


# ── refresh ─────────────────────────────────────────────────────────────


def test_an_old_sign_in_is_renewed_before_the_request(api):
    api.on("POST", "/token", {"access_token": "t2", "expires_in": 3600})
    api.on("GET", "/v1/a", {})
    acme = signed_in()
    acme._cred.token_expiry = time.time() + 5
    acme._call("GET", "/a")
    assert api.form(0) == {
        "grant_type": "refresh_token",
        "refresh_token": "r1",
        "client_id": "app1",
        "resource": "https://api.acme.test",
    }
    assert api.calls[1].headers["authorization"] == "Bearer t2"
    assert acme.saved[0]["refresh_token"] == "r1"
    assert acme.saved[0]["token_expiry"] > time.time() + 3000


def test_a_refused_token_is_renewed_once(api):
    api.on("GET", "/v1/a", Seq([error(401), {"a": 1}]))
    api.on("POST", "/token", {"access_token": "t2", "refresh_token": "r2"})
    acme = signed_in()
    assert acme._call("GET", "/a") == {"a": 1}
    assert acme.saved[0]["refresh_token"] == "r2"
    api.on("GET", "/v1/a", error(401))
    api.calls.clear()
    with pytest.raises(ApiError, match="Reconnect"):
        acme._call("GET", "/a")
    assert api.paths() == ["GET /v1/a", "POST /token", "GET /v1/a"]


def test_a_dead_refresh_token_asks_to_reconnect(api):
    api.on("GET", "/v1/a", error(401))
    api.on("POST", "/token", error(400, {"error": "invalid_grant"}))
    acme = signed_in()
    with pytest.raises(ApiError, match="Reconnect"):
        acme._call("GET", "/a")
    assert acme.saved == []


def test_calls_at_the_same_time_renew_once(api):
    renewed = []

    def token(_request):
        renewed.append(1)
        return {"access_token": "t2", "refresh_token": "r2"}

    api.on("POST", "/token", token)
    acme = signed_in()
    threads = [
        threading.Thread(target=acme._refresh_sync, args=("t1",)) for _ in range(8)
    ]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(renewed) == 1


def test_an_app_with_a_secret_signs_its_requests(api, monkeypatch):
    monkeypatch.setenv("ACME_SHARED_CLIENT_ID", "id")
    monkeypatch.setenv("ACME_SHARED_CLIENT_SECRET", "s")
    api.on("POST", "/token", {"access_token": "t2"})
    assert OWN_APP.renew("r1", "")["access_token"] == "t2"
    assert api.calls[0].headers["authorization"] == "Basic aWQ6cw=="
    assert api.form() == {"grant_type": "refresh_token", "refresh_token": "r1"}


# ── connect ─────────────────────────────────────────────────────────────


def test_connect_with_a_token(api):
    api.on("GET", "/v1/me", {"id": "U1", "email": "ada@example.com"})
    provider = AcmeProvider()
    good, message, credential = provider.verify_token({"api_key": " Bearer k1 "})
    assert good and message == "Acme connected: ada@example.com"
    assert credential["access_token"] == "k1" and credential["kind"] == "token"
    assert provider.identity_of(credential) == "u1"
    assert provider.verify_token({})[1] == "Paste your Acme API key."
    api.on("GET", "/v1/me", error(401))
    assert (
        "Check that you copied all of it" in provider.verify_token({"api_key": "x"})[1]
    )
    api.on("GET", "/v1/me", error(403, {"message": "Blocked"}))
    assert "Blocked. Ask an admin." in provider.verify_token({"api_key": "x"})[1]


def test_which_sign_ins_are_offered(monkeypatch):
    provider = AcmeProvider()
    assert provider.auth_type == "both"
    monkeypatch.setattr(AcmeClient, "SIGN_IN", OWN_APP)
    monkeypatch.delenv("ACME_SHARED_CLIENT_ID", raising=False)
    assert provider.auth_type == "token"
    assert "API key instead" in asyncio.run(provider.run_login())[2]
    monkeypatch.setenv("ACME_SHARED_CLIENT_ID", "id")
    monkeypatch.setenv("ACME_SHARED_CLIENT_SECRET", "s")
    assert provider.auth_type == "both"
    monkeypatch.setattr(AcmeClient, "SIGN_IN", None)
    assert provider.auth_type == "token"
    with pytest.raises(NotImplementedError):
        provider.oauth_spec()


@pytest.fixture
def browser(monkeypatch):
    """The sign-in page: gives back ``result``."""

    class Page:
        result = {"access_token": "t1", "refresh_token": "r1", "expires_in": 60}

    async def run(self):
        Page.url = self._build_auth_url()[0]
        return Page.result

    monkeypatch.setattr(rest.OAuthFlow, "run", run)
    return Page


def test_connect_with_the_sign_in_page(api, store, browser):
    api.on("POST", "/register", httpx.Response(201, json={"client_id": "app1"}))
    api.on("GET", "/v1/me", {"id": "U1", "email": "ada@example.com"})
    provider = AcmeProvider()
    identity, credential, message = asyncio.run(provider.run_login())
    assert identity == "u1" and message == "Acme connected: ada@example.com"
    assert credential["kind"] == "oauth" and credential["client_id"] == "app1"
    assert api.json(0)["redirect_uris"] == ["http://localhost:8765"]
    assert "code_challenge_method=S256" in browser.url
    assert "scope=read+write" in browser.url and "resource=https" in browser.url
    # The registration is used again; a failed sign-in drops it.
    asyncio.run(provider.run_login())
    assert api.paths().count("POST /register") == 1
    browser.result = {"error": "access_denied"}
    assert asyncio.run(provider.run_login())[2] == "Acme sign-in failed: access_denied"
    assert store == {}


def test_a_sign_in_with_what_the_user_typed(api, store, browser):
    api.on("GET", "/v1/me", {"id": "U1", "email": "ada@example.com"})
    typed = SignIn(
        authorize_url="https://own.test/authorize",
        token_url="https://own.test/token",
        app_id="typed-id",
    )
    assert typed.ready() and typed.client_id() == "typed-id"
    good, message, credential = AcmeProvider()._sign_in_now(typed, name="Known")
    assert good and message == "Acme connected: ada@example.com"
    assert credential["name"] == "Known" and credential["client_id"] == "typed-id"
    assert browser.url.startswith("https://own.test/authorize?client_id=typed-id")
    api.on("POST", "/token", {"access_token": "t2"})
    typed.renew("r1", credential["client_id"])
    assert api.form()["client_id"] == "typed-id"
    browser.result = {"error": "access_denied"}
    good, message, credential = AcmeProvider()._sign_in_now(typed)
    assert not good and credential is None and "access_denied" in message


def test_a_service_that_refuses_registration(api, store, browser):
    api.on("POST", "/register", error(403))
    identity, credential, message = asyncio.run(AcmeProvider().run_login())
    assert identity is None and credential is None
    assert message == "Could not reach the Acme sign-in: registration failed (403)"


def test_ok_is_the_house_envelope():
    assert ok([1]) == {"ok": True, "result": [1]}
