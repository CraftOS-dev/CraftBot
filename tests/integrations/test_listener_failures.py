"""Every listening integration tells "no network" from "the login is dead".

Real listeners over a fake network: without one, ``start()`` fails in a way
that is retried; with a refused login it raises ``SignedOut``. The clients
that poll in a task of their own must stop claiming to listen when a poll is
refused, so the supervisor asks again, and must not start over from scratch.
"""

from __future__ import annotations

import asyncio
import time
from importlib import import_module

import httpx
import pytest

import craftos_integrations.providers.dropbox.listener as dropbox_listener
from craftos_integrations.contracts import SignedOut
from craftos_integrations.helpers import failure
from craftos_integrations.providers import get_provider

NOW = time.time()
OAUTH = {"access_token": "t", "refresh_token": "r", "token_expiry": NOW + 3600}
CREDENTIALS = {
    "slack": {"bot_token": "xoxb-1", "workspace_id": "W", "team_name": "T"},
    "discord": {"bot_token": "b", "bot_id": "1"},
    "github": {"access_token": "t", "username": "me"},
    "jira": {"domain": "x.atlassian.net", "email": "a@x.y", "api_token": "t"},
    "telegram_bot": {"bot_token": "1:a", "bot_username": "b"},
    "twitter": {
        "api_key": "a",
        "api_secret": "b",
        "access_token": "c",
        "access_token_secret": "d",
        "user_id": "1",
        "username": "me",
    },
    "outlook": {**OAUTH, "client_id": "c", "email": "a@x.y"},
    "gmail": {**OAUTH, "client_id": "c", "client_secret": "s", "email": "a@x.y"},
    "dropbox": {**OAUTH, "app_key": "k", "account_id": "1", "email": "a@x.y"},
    "monday": {"access_token": "t", "user_id": "1", "email": "a@x.y"},
    "wechat": {
        "bot_token": "b",
        "bot_id": "1",
        "owner_user_id": "o",
        "base_url": "https://wechat.test",
    },
}
CURSORS = {
    "monday": {"since": NOW - 7200},
    "dropbox": {"cursor": "c0", "watch": ["/w"]},
    "gmail": {"history_id": "9", "seen_ids": ["old"]},
}
# Poll in a task of their own; the others poll inside start().
OWN_LOOP = ("slack", "github", "jira", "telegram_bot", "twitter", "outlook", "gmail")

GOOD = {
    "ok": True,
    "ret": 0,
    "msgs": [],
    "id": "1",
    "login": "me",
    "displayName": "me",
    "user_id": "U1",
    "mail": "a@x.y",
    "emailAddress": "a@x.y",
    "historyId": "5",
    "value": [],
    "issues": [],
    "channels": [],
    "cursor": "c1",
    "changes": True,
    "entries": [],
    "data": {"id": "1", "username": "me", "notifications": [], "boards": []},
    "result": {"id": 1, "username": "b"},
}


class Network:
    """``state``: ok | offline | refused."""

    def __init__(self):
        self.state = "ok"

    def answer(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if self.state == "offline":
            raise httpx.ConnectError("Temporary failure in name resolution")

        def reply(body, status=200):
            return httpx.Response(status, json=body, request=request)

        if self.state == "refused":
            if "/token" in url:
                return reply({"error": "invalid_grant"}, 400)
            if "slack.com" in url:
                return reply({"ok": False, "error": "token_revoked"})
            if "wechat.test" in url:
                return reply({"ret": -14, "errcode": -14})
            if "longpoll" in url:  # carries no login
                return reply({"changes": True})
            return reply(
                {"ok": False, "error_code": 401, "description": "Unauthorized"}, 401
            )
        if "getUpdates" in url:
            return reply({"ok": True, "result": []})
        if "/notifications" in url:
            return reply([])
        return reply(GOOD)


@pytest.fixture
def network(monkeypatch):
    fake = Network()
    monkeypatch.setattr(
        httpx.HTTPTransport,
        "handle_request",
        lambda self, request: fake.answer(request),
    )
    monkeypatch.setattr(dropbox_listener, "watched_folders", lambda: ["/w"])

    async def no_gateway(self):
        await asyncio.sleep(3600)

    from craftos_integrations.providers.discord.client import DiscordClient

    monkeypatch.setattr(DiscordClient, "_gateway_loop", no_gateway)
    return fake


def listener_for(provider_id):
    provider = get_provider(provider_id)
    client = provider.build_client(dict(CREDENTIALS[provider_id]), lambda c: None)

    async def emit(event):
        pass

    return client, provider.make_listener(client, CURSORS.get(provider_id), emit)


@pytest.mark.parametrize("provider_id", sorted(CREDENTIALS))
def test_no_network_is_temporary_and_a_refused_login_is_not(network, provider_id):
    async def main():
        client, listener = listener_for(provider_id)
        network.state = "offline"
        for _ in range(2):
            with pytest.raises(RuntimeError) as error:
                await listener.start()
            assert not isinstance(error.value, SignedOut)

        network.state = "ok"
        await listener.start()  # the same listener recovers by itself
        await listener.stop()

        client, listener = listener_for(provider_id)
        network.state = "refused"
        for _ in range(2):
            with pytest.raises(SignedOut):
                await listener.start()
        await listener.stop()

    asyncio.run(main())


@pytest.mark.parametrize("provider_id", OWN_LOOP)
def test_a_refused_poll_hands_over_and_carries_on(network, provider_id, monkeypatch):
    package = get_provider(provider_id).__module__.rpartition(".")[0]
    for module in ("client", "listener") if provider_id == "slack" else ("client",):
        for constant in ("POLL_INTERVAL", "RETRY_DELAY"):
            target = import_module(f"{package}.{module}")
            monkeypatch.setattr(target, constant, 0.02, raising=False)

    async def until(check):
        for _ in range(300):
            if check():
                return True
            await asyncio.sleep(0.01)
        return False

    async def main():
        client, listener = listener_for(provider_id)
        if provider_id == "slack":
            listener.poll_interval = 0.02
        await listener.start()
        assert client.is_listening
        # Where each client had got to; starting again must not move it.
        marks = {
            "_history_id": "77",
            "_last_poll_time": "2020-01-01 00:00",
            "_last_modified": "then",
            "_since_id": "77",
            "_poll_offset": 77,
        }
        marks = {k: v for k, v in marks.items() if hasattr(client, k)}

        network.state = "refused"
        assert await until(lambda: not client.is_listening), "still claims to listen"
        for name, value in marks.items():
            setattr(client, name, value)
        with pytest.raises(SignedOut):
            await listener.start()

        network.state = "ok"
        await listener.start()
        assert client.is_listening
        assert {k: getattr(client, k) for k in marks} == marks
        await listener.stop()

    asyncio.run(main())


def test_an_unaccepted_token_is_renewed_before_giving_up(network):
    """Google can drop an access token early while the login is still good."""

    async def main():
        client, listener = listener_for("gmail")
        answer = network.answer

        def only_the_renewed_token(request):
            if "gmail" in str(request.url):
                fresh = request.headers["authorization"] == "Bearer renewed"
                network.state = "ok" if fresh else "refused"
            else:
                return httpx.Response(
                    200, json={"access_token": "renewed"}, request=request
                )
            return answer(request)

        network.answer = only_the_renewed_token
        with pytest.raises(SignedOut):
            await listener.start()
        await listener.start()  # the next try, a second later
        assert client.is_listening
        await listener.stop()

    asyncio.run(main())


@pytest.mark.parametrize(
    "result, refused",
    [
        ({"error": "API error: 401", "details": "Unauthorized"}, True),
        ({"error": "no", "details": {"status": 401}}, True),
        ({"error": "API error: 403", "details": "401"}, False),
        ({"error": "API error: 500"}, False),
        ({"error": "[Errno -3] Temporary failure in name resolution"}, False),
    ],
)
def test_only_a_401_is_a_refused_login(result, refused):
    assert isinstance(failure(result), SignedOut) is refused
