"""Network guard: public addresses only, every redirect hop checked."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.security import net
from app.security.policy import SecurityLevel, SecurityStore, set_store_for_tests


@pytest.fixture
def guarded(tmp_path, monkeypatch):
    store = SecurityStore(tmp_path / "security.json")
    store.set_level(SecurityLevel.ENHANCED)
    set_store_for_tests(store)
    dns = {
        "public.example": ("93.184.216.34",),
        "intranet.example": ("10.1.2.3",),
        "metadata.example": ("169.254.169.254",),
        "mapped.example": ("::ffff:127.0.0.1",),
        "mixed.example": ("93.184.216.34", "192.168.1.5"),
    }
    monkeypatch.setattr(net, "_resolve", lambda host, port: dns[host])
    yield store
    set_store_for_tests(None)


@pytest.mark.parametrize(
    "address,blocked",
    [
        ("8.8.8.8", False),
        ("127.0.0.1", True),
        ("10.0.0.1", True),
        ("169.254.169.254", True),
        ("100.64.0.1", True),  # carrier-grade NAT
        ("::ffff:127.0.0.1", True),  # IPv4-mapped loopback
        ("fd00::1", True),
        ("0.0.0.0", True),
        ("2606:4700::1111", False),
    ],
)
def test_addresses_are_judged_by_class(address, blocked):
    assert bool(net.address_refusal(address)) is blocked


def test_every_resolved_address_must_be_public(guarded):
    assert net.url_refusal("https://public.example/") is None
    for host in ("intranet", "metadata", "mapped", "mixed"):
        assert net.url_refusal(f"https://{host}.example/")


def test_names_that_do_not_resolve_are_refused(guarded, monkeypatch):
    def fail(host, port):
        raise net.socket.gaierror("no such host")

    monkeypatch.setattr(net, "_resolve", fail)
    assert "could not be resolved" in net.url_refusal("https://nowhere.example/")


def test_allowlist_matches_domains_and_subdomains(guarded):
    guarded.update({"allowed_domains": ["example"]})
    assert net.url_refusal("https://public.example/") is None
    guarded.update({"allowed_domains": ["other.org"]})
    assert "not one of the sites the user allows" in net.url_refusal("https://public.example/")


class _Session:
    """Replies with a redirect chain; records what was requested."""

    def __init__(self, chain):
        self.chain = list(chain)
        self.calls = []

    def request(self, method, url, allow_redirects, **kwargs):
        self.calls.append((method, url, dict(kwargs.get("headers") or {})))
        status, location = self.chain.pop(0)
        return SimpleNamespace(
            url=url,
            status_code=status,
            is_redirect=location is not None,
            headers={"location": location} if location else {},
            close=lambda: None,
        )


def test_a_redirect_into_the_local_network_is_refused(guarded):
    session = _Session([(302, "https://intranet.example/admin")])
    with pytest.raises(net.NetworkBlocked):
        net.guarded_request("GET", "https://public.example/", session=session)
    assert len(session.calls) == 1


def test_credentials_are_not_carried_to_another_host(guarded, monkeypatch):
    monkeypatch.setattr(
        net, "_resolve", lambda host, port: ("93.184.216.34",)
    )
    session = _Session([(302, "https://elsewhere.example/"), (200, None)])
    net.guarded_request(
        "GET",
        "https://public.example/",
        session=session,
        headers={"Authorization": "Bearer t", "Accept": "*/*"},
    )
    assert session.calls[0][2].get("Authorization") == "Bearer t"
    assert "Authorization" not in session.calls[1][2]
    assert session.calls[1][2].get("Accept") == "*/*"


def test_connections_are_pinned_to_the_checked_address():
    import requests

    session = net._pinned_session("https://public.example/path", "93.184.216.34")
    adapter = session.get_adapter("https://public.example/path")
    request = requests.Request("GET", "https://public.example/path").prepare()
    host_params, pool_kwargs = adapter.build_connection_pool_key_attributes(request, True)
    assert host_params["host"] == "93.184.216.34"
    # TLS still checks the certificate for the name, not the address.
    assert pool_kwargs["server_hostname"] == "public.example"
    assert pool_kwargs["assert_hostname"] == "public.example"


def test_addresses_keep_the_systems_order(monkeypatch):
    infos = [(None, None, None, None, (a, 443)) for a in ("52.1.2.3", "2600:1f18::1", "52.1.2.3")]
    monkeypatch.setattr(net.socket, "getaddrinfo", lambda *a, **k: infos)
    assert net._resolve("aws.example", 443) == ("52.1.2.3", "2600:1f18::1")


def test_an_unreachable_address_falls_back_to_the_next(monkeypatch):
    import requests
    from urllib3.exceptions import MaxRetryError, NewConnectionError

    tried = []

    class Pinned:
        def __init__(self, address):
            self.address = address

        def request(self, method, url, **kwargs):
            tried.append(self.address)
            if self.address.startswith("2600"):
                reason = NewConnectionError(None, "Network is unreachable")
                raise requests.exceptions.ConnectionError(MaxRetryError(None, url, reason))
            return SimpleNamespace(status_code=200, is_redirect=False)

    monkeypatch.setattr(net, "_pinned_session", lambda url, address: Pinned(address))
    response = net._request_pinned("GET", "https://aws.example/", ("2600:1f18::1", "52.1.2.3"), {})
    assert response.status_code == 200 and tried == ["2600:1f18::1", "52.1.2.3"]


def test_the_user_can_allow_local_addresses(guarded):
    assert net.url_refusal("http://intranet.example:3000/") is not None
    guarded.update({"allowed_local_hosts": ["intranet.example"]})
    assert net.url_refusal("http://intranet.example:3000/") is None
    guarded.update({"allowed_local_hosts": ["10.1.2.3"]})
    assert net.url_refusal("http://intranet.example/") is None
    # Listing one address does not open a host that also resolves elsewhere.
    guarded.update({"allowed_local_hosts": ["192.168.1.5"]})
    assert net.url_refusal("https://mixed.example/") is not None
    # A listed local address is reachable even with "Only allow these sites".
    guarded.update({"allowed_local_hosts": ["intranet.example"], "allowed_domains": ["public.example"]})
    assert net.url_refusal("http://intranet.example/") is None
    assert net.url_refusal("https://elsewhere.example/") is not None


def test_a_name_only_the_proxy_can_resolve_is_left_to_the_proxy(guarded, monkeypatch):
    import socket

    def fail(host, port):
        raise socket.gaierror("no DNS here")

    monkeypatch.setattr(net, "_resolve", fail)
    monkeypatch.setattr(net, "_uses_proxy", lambda url: True)
    assert net.url_refusal("https://public.example/") is None
    monkeypatch.setattr(net, "_uses_proxy", lambda url: False)
    assert "could not be resolved" in net.url_refusal("https://public.example/")


@pytest.fixture
def own_ports(monkeypatch):
    # Ports nothing listens on, so a check that failed could not reach a
    # running CraftBot.
    monkeypatch.setenv("VITE_PORT", "1")
    monkeypatch.setenv("BROWSER_PORT", "2")


def test_allowed_local_addresses_never_open_craftbots_own_interface(guarded, own_ports, monkeypatch):
    dns = {"localhost": ("127.0.0.1", "::1"), "alias.example": ("127.0.0.1",)}
    monkeypatch.setattr(net, "_resolve", lambda host, port: dns[host])
    guarded.update({"allowed_local_hosts": ["localhost", "127.0.0.1", "::1", "alias.example"]})
    # The user's own local servers stay reachable.
    assert net.url_refusal("http://localhost:3000/") is None
    assert net.url_refusal("http://alias.example:8080/") is None
    for url in (
        "http://localhost:1/",
        "http://127.0.0.1:2/api/session-token",
        "http://[::1]:2/ws",
        "http://foo.localhost:1/",
        "http://alias.example:2/",
    ):
        refusal = net.url_refusal(url)
        assert refusal and "CraftBot's own interface" in refusal, url
    from app.mini_browser.urls import UI_ORIGIN_REASON

    assert net.navigation_refusal("http://localhost:2/") == UI_ORIGIN_REASON


def test_http_request_never_opens_craftbots_own_interface(tmp_path, own_ports):
    from app.data.action.http_request import send_http_requests

    store = SecurityStore(tmp_path / "security.json")
    store.update({"allowed_local_hosts": ["localhost"]})  # Standard: guard off
    set_store_for_tests(store)
    try:
        result = send_http_requests({"url": "http://localhost:2/api/session-token"})
    finally:
        set_store_for_tests(None)
    assert result["status"] == "error"
    assert "CraftBot's own interface" in result["message"]
