"""Browser chain steps, on a real Chromium.

A chain step that another step follows runs with ``observe=False``: its
result carries no page view, so the element numbers the agent saw before
the chain stay valid for the next step. If the page changed under the step
(navigation, a new tab, a failure), the result gets a fresh view and
``chain_break``, and the chain stops there.
"""

from __future__ import annotations

import asyncio

import pytest

from agent_core.core.impl.action.context import current_chain_position
from app.mini_browser import actions_api
from app.mini_browser import config as mb_config
from app.mini_browser import host as host_module
from app.mini_browser.config import MiniBrowserSettings
from app.mini_browser.fleet import BrowserFleet
from app.mini_browser.host import MiniBrowserHost
from tests.mini_browser_fixtures import LocalServer, import_playwright_or_skip

KEY = "chain-chat"

FORM = """<!doctype html><title>Form</title>
<form action="/done" method="get">
<label>First <input name="first"></label>
<label>Last <input name="last"></label>
<button type="submit">Send</button>
</form>
<a href="/done" target="_blank">Open in new tab</a>"""
DONE = "<!doctype html><title>Done</title><p>Thanks!</p>"


def _run(coro, timeout=60):
    async def bounded():
        return await asyncio.wait_for(coro, timeout)

    return asyncio.run(bounded())


@pytest.fixture(scope="module")
def site():
    server = LocalServer()
    server.add("/form", FORM)
    server.add("/done", DONE)
    yield server
    server.close()


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    import_playwright_or_skip()
    patch = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("chains")
    patch.setattr(mb_config, "profile_dir", lambda key: root / "profiles" / key)
    patch.setattr(
        mb_config, "workspace_dir", lambda owner: root / "ws" / (owner or "_")
    )
    patch.setattr(mb_config, "save_setting", lambda key, value: None)
    host = MiniBrowserHost(
        lambda: BrowserFleet(settings=MiniBrowserSettings(idle_shutdown_minutes=0))
    )
    patch.setattr(host_module, "_host", host)
    _run(host.call(KEY, lambda core: core.start()), timeout=120)
    yield host
    asyncio.run(host.shutdown(timeout=20))
    patch.undo()


def _op(host, op, observe=True, owner=KEY, **params):
    return _run(
        host.call(KEY, lambda core: core.agent_op(owner, op, params, observe=observe))
    )


def _id(page, label):
    for line in page["elements"]:
        if f'"{label}"' in line:
            return int(line[1 : line.index("]")])
    raise LookupError(label)


def test_steps_without_a_view_keep_the_numbers_valid(host, site):
    page = _op(host, "navigate", url=site.url("/form"))["page"]
    first, last, send = _id(page, "First"), _id(page, "Last"), _id(page, "Send")

    typed = _op(host, "type", observe=False, element_id=first, text="Ada")
    assert typed["status"] == "success"
    assert "page" not in typed and "chain_break" not in typed

    # The second step still acts on the numbers from before the chain.
    typed = _op(host, "type", observe=False, element_id=last, text="Lovelace")
    assert typed["status"] == "success" and "page" not in typed

    sent = _op(host, "click", observe=False, element_id=send)
    assert sent["status"] == "success"
    assert "/done" in sent["chain_break"]  # the page changed: the chain stops
    assert sent["page"]["title"] == "Done"  # with a fresh view of where it is


def test_the_last_step_of_a_chain_returns_its_view_as_usual(host, site):
    page = _op(host, "navigate", url=site.url("/form"))["page"]
    typed = _op(host, "type", element_id=_id(page, "First"), text="Ada")
    assert typed["page"]["url"].endswith("/form") and "chain_break" not in typed


def test_a_new_tab_breaks_the_chain(host, site):
    page = _op(host, "navigate", url=site.url("/form"), owner="popup-agent")["page"]
    opened = _op(
        host,
        "click",
        observe=False,
        owner="popup-agent",
        element_id=_id(page, "Open in new tab"),
    )
    assert opened["chain_break"]
    assert opened["page"]["url"].endswith("/done")


def test_a_failed_step_comes_back_with_a_view(host, site):
    _op(host, "navigate", url=site.url("/form"))
    failed = _op(host, "click", observe=False, element_id=99999)
    assert failed["status"] == "error"
    assert failed.get("page") and failed["chain_break"]


def test_run_action_knows_when_another_step_follows():
    assert actions_api.chain_step_follows() is False
    token = current_chain_position.set((0, 3))
    try:
        assert actions_api.chain_step_follows() is True
    finally:
        current_chain_position.reset(token)
    token = current_chain_position.set((2, 3))
    try:
        assert actions_api.chain_step_follows() is False  # the last step looks
    finally:
        current_chain_position.reset(token)
