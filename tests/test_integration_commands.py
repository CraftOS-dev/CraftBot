"""The /<integration> commands: ``connect`` takes a token, ``invite`` signs in
with the browser."""

import asyncio

import pytest

from app.ui_layer.commands.builtin.integrations import IntegrationCommand
from craftos_integrations import integration_registry
from craftos_integrations.providers import get_provider

BOTH = [i for i, meta in integration_registry().items() if meta["auth_type"] == "both"]


class System:
    """Records which integrations opened the browser sign-in."""

    def __init__(self, fails=False):
        self.registry = self
        self.fails = fails
        self.signed_in = []

    def get(self, provider_id):
        return get_provider(provider_id)

    async def add_account(self, provider_id):
        if self.fails:
            raise RuntimeError("no network")
        self.signed_in.append(provider_id)
        return True, "connected", []


@pytest.fixture
def run(monkeypatch):
    def _run(name, *args, system=None):
        system = system or System()
        monkeypatch.setattr(IntegrationCommand, "_system", lambda self: system)
        command = IntegrationCommand(None, name)
        return asyncio.run(command.execute(list(args))), system

    return _run


def test_these_have_two_ways_in():
    assert {"slack", "notion", "hubspot"} <= set(BOTH)


@pytest.mark.parametrize("name", BOTH)
def test_invite_opens_the_browser_sign_in(run, name):
    result, system = run(name, "invite")
    assert result.success and system.signed_in == [name]


@pytest.mark.parametrize("name", BOTH)
def test_connect_asks_for_the_token_and_names_invite(run, name):
    result, system = run(name, "connect")
    assert not result.success and not system.signed_in
    assert result.message.startswith(f"Usage: /{name} connect <")
    assert result.message.endswith(f"/{name} invite")
    assert IntegrationCommand(None, name).help_text.count("invite") == 1


def test_connect_with_a_token_does_not_open_the_browser(run, monkeypatch):
    import app.data.action.integrations._helpers as helpers

    seen = []

    def connect(system, name, credentials):
        seen.append(credentials)
        return True, "ok"

    monkeypatch.setattr(helpers, "system_connect_token", connect)
    result, system = run("notion", "connect", "ntn_1")
    assert result.success and not system.signed_in and seen == [{"token": "ntn_1"}]


def test_one_way_in_stays_as_it_is(run, monkeypatch):
    result, system = run("gmail", "connect")
    assert result.success and system.signed_in == ["gmail"]
    assert "invite" not in IntegrationCommand(None, "gmail").help_text
    telegram = get_provider("telegram_bot")
    monkeypatch.setattr(telegram, "shared_credentials", lambda: None)
    result, system = run("telegram_bot", "invite")
    assert not system.signed_in and result.message.startswith("Usage: /telegram_bot")


def test_a_failed_sign_in_is_an_answer(run):
    result, _system = run("slack", "invite", system=System(fails=True))
    assert not result.success and result.message
