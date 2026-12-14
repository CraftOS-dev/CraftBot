"""The /api/debug/* routes exist only with CRAFTBOT_DEBUG_ENDPOINTS=1.

/api/debug/loop returns source paths and stack samples and, like the other
debug routes, does not check the /ws session token.
"""

from types import SimpleNamespace

import pytest
from aiohttp import web

from app.ui_layer.adapters.browser_adapter import BrowserAdapter

DEBUG_PATHS = {"/api/debug/loop", "/api/debug/flood", "/api/debug/block"}


def _registered_paths(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("CRAFTBOT_DEBUG_ENDPOINTS", raising=False)
    else:
        monkeypatch.setenv("CRAFTBOT_DEBUG_ENDPOINTS", value)

    async def handler(request):
        return web.Response()

    adapter = SimpleNamespace(
        _app=web.Application(),
        _debug_loop_handler=handler,
        _debug_flood_handler=handler,
        _debug_block_handler=handler,
    )
    BrowserAdapter._register_debug_routes(adapter)
    return {r.resource.canonical for r in adapter._app.router.routes()}


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_debug_routes_absent_unless_enabled(monkeypatch, value):
    assert not DEBUG_PATHS & _registered_paths(monkeypatch, value)


def test_debug_routes_present_when_enabled(monkeypatch):
    assert DEBUG_PATHS <= _registered_paths(monkeypatch, "1")
