"""mini_browser_extract and mini_browser_script, on a real Chromium.

Both are declarative: fixed engine code interprets them and the model never
writes page code. extract collects rows in one call (read-only, element
numbers stay valid, secret fields are never read). script runs known steps
in one call: element numbers only until the page changes, its own site only
unless allowed, for_each opens each matched link and comes back, and one
page view at the end.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.mini_browser import actions_api
from app.mini_browser import config as mb_config
from app.mini_browser import host as host_module
from app.mini_browser.config import MiniBrowserSettings
from app.mini_browser.errors import MiniBrowserError
from app.mini_browser.fleet import BrowserFleet
from app.mini_browser.host import MiniBrowserHost
from tests.bench.site import build_site
from tests.mini_browser_fixtures import import_playwright_or_skip

KEY = "extract-chat"
LOGIN = """<!doctype html><title>Login</title>
<form><input name="user" value="ada"><input type="password" name="pw" value="hunter2-secret">
<input name="pin" value="4321"></form>"""
BIG = (
    "<!doctype html><title>Big</title><ul>"
    + "".join(
        f"<li class='row'>Row {i}: " + "lorem ipsum dolor sit amet " * 4 + "</li>"
        for i in range(180)
    )
    + "</ul>"
)


def _run(coro, timeout=90):
    async def bounded():
        return await asyncio.wait_for(coro, timeout)

    return asyncio.run(bounded())


@pytest.fixture(scope="module")
def site():
    server = build_site()
    server.add("/login", LOGIN)
    server.add("/big", BIG)
    yield server
    server.close()


@pytest.fixture(scope="module")
def host(tmp_path_factory):
    import_playwright_or_skip()
    patch = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("extract")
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


def _op(host, op, **data):
    """Validate like run_action, then run the op in the agent's tab."""

    async def go(core):
        params = actions_api.validate(op, data, actions_api.core_url_context(core))
        return await core.agent_op(KEY, op, params)

    return _run(host.call(KEY, go))


def _id(page, label):
    for line in page["elements"]:
        if f'"{label}"' in line:
            return int(line[1 : line.index("]")])
    raise LookupError(label)


# ── extract ─────────────────────────────────────────────────────────────────


def test_extract_collects_one_row_per_item_with_its_fields(host, site):
    _op(host, "navigate", url=site.url("/shop/search"))
    result = _op(
        host,
        "extract",
        items=".card",
        fields={"name": {"selector": "h2"}, "link": {"selector": "a", "take": "href"}},
    )
    assert result["status"] == "success" and result["total"] == 12
    assert result["rows"][2] == {"name": "Lamp Model 3", "link": site.url("/shop/p/3")}
    assert "page" not in result  # read-only: element numbers stay as they are


def test_auto_finds_the_main_repeated_group(host, site):
    _op(host, "navigate", url=site.url("/shop/search"))
    rows = _op(host, "extract", items="auto")["rows"]
    assert len(rows) == 12 and rows[0]["link"].endswith("/shop/p/1")
    assert "Lamp Model 1" in rows[0]["text"]


def test_secret_fields_are_never_read(host, site):
    _op(host, "navigate", url=site.url("/login"))
    row = _op(
        host,
        "extract",
        items="form",
        fields={
            "user": {"selector": "[name=user]", "take": "value"},
            "pw": {"selector": "[name=pw]", "take": "value"},
            "pw_attr": {"selector": "[name=pw]", "take": "attr:value"},
            "pin": {"selector": "[name=pin]", "take": "value"},
        },
    )["rows"][0]
    assert row == {"user": "ada", "pw": None, "pw_attr": None, "pin": None}


def test_too_many_rows_go_to_a_file(host, site):
    _op(host, "navigate", url=site.url("/big"))
    result = _op(host, "extract", items="li.row", fields={"text": "text"}, limit=200)
    assert result["rows_in_file"] == 180 and len(result["rows"]) < 180
    with open(result["file_path"], encoding="utf-8") as handle:
        assert len(json.load(handle)) == 180
    assert len(json.dumps(result["rows"])) <= 12000


# ── script ──────────────────────────────────────────────────────────────────


def test_a_script_searches_then_visits_each_result_and_comes_back(host, site):
    page = _op(host, "navigate", url=site.url("/shop"))["page"]
    result = _op(
        host,
        "script",
        steps=[
            {
                "op": "type",
                "element_id": _id(page, "Search products"),
                "text": "lamp",
                "submit": True,
            },
            {
                "op": "for_each",
                "links": ".card h2 a",
                "max": 3,
                "fields": {"price": {"selector": ".price"}},
            },
        ],
    )
    assert result["status"] == "success", result
    assert [r["price"] for r in result["collected"]] == [
        "Price: $19.00",
        "Price: $29.00",
        "Price: $39.00",
    ]
    assert result["collected"][0]["url"].endswith("/shop/p/1")
    assert result["page"]["url"].split("?")[0].endswith("/shop/search")  # came back
    assert [s["status"] for s in result["steps"]] == ["success", "success"]


def test_element_numbers_stop_working_once_the_page_changed(host, site):
    page = _op(host, "navigate", url=site.url("/shop"))["page"]
    search = _id(page, "Search products")
    result = _op(
        host,
        "script",
        steps=[
            {"op": "type", "element_id": search, "text": "lamp", "submit": True},
            {"op": "click", "element_id": search},
        ],
    )
    assert result["status"] == "error"
    assert "page changed at step 1" in result["message"]
    assert len(result["steps"]) == 1 and result["page"]


def test_a_script_stays_on_its_site(host, site):
    _op(host, "navigate", url=site.url("/shop"))
    other = site.url("/form", host="localhost")  # another origin
    result = _op(host, "script", steps=[{"op": "navigate", "url": other}])
    assert result["status"] == "error" and "would leave" in result["message"]
    assert result["page"]["url"].startswith(site.url("/shop"))


@pytest.mark.parametrize(
    "steps",
    [
        [{"op": "login"}],
        [{"op": "upload_file", "element_id": 1, "paths": ["/etc/hosts"]}],
        [{"op": "wait", "for_user": True}],
        [{"op": "click"}] * 26,
        [],
    ],
)
def test_a_script_refuses_what_it_may_not_do(steps):
    with pytest.raises(MiniBrowserError):
        actions_api.validate("script", {"steps": steps})


def test_extract_refuses_event_handlers_and_bad_fields():
    for fields in ({"x": "attr:onclick"}, {"x": "eval"}, {"bad name!": "text"}):
        with pytest.raises(MiniBrowserError):
            actions_api.validate("extract", {"fields": fields})
