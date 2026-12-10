"""web_search's DuckDuckGo searches run one at a time in the process.

ddgs builds primp HTTP clients inside every search, and two threads building
them at once can deadlock against the GIL and freeze the whole process
(app/utils/ddgs_lock.py). The action is run here as production runs it: its
source executed, parallel calls on the action thread pool.
"""

import asyncio
import sys
import threading
import time
import types

import pytest

from agent_core.core.action_framework.loader import load_actions_from_directories
from agent_core.core.action_framework.registry import registry_instance
from agent_core.core.impl.action.executor import _atomic_action_internal_async
from app.config import PROJECT_ROOT


@pytest.fixture
def fake_ddgs(monkeypatch):
    """A ddgs whose searches record how many overlap; Google search is
    unavailable, so every call takes the DuckDuckGo path."""
    state = {"active": 0, "most": 0}
    guard = threading.Lock()

    class DDGS:
        def text(self, query, max_results=10):
            with guard:
                state["active"] += 1
                state["most"] = max(state["most"], state["active"])
            time.sleep(0.05)
            with guard:
                state["active"] -= 1
            return [{"title": query, "href": f"https://example.com/{query}"}]

    module = types.ModuleType("ddgs")
    module.DDGS = DDGS
    monkeypatch.setitem(sys.modules, "ddgs", module)
    monkeypatch.setitem(sys.modules, "googleapiclient.discovery", None)
    return state


def test_parallel_duckduckgo_searches_never_overlap(fake_ddgs):
    load_actions_from_directories(
        base_dir=str(PROJECT_ROOT), paths_to_scan=["app/data/action"]
    )
    code = registry_instance.find_action_by_name("web_search")["code"]

    async def search_in_parallel():
        return await asyncio.gather(
            *(
                _atomic_action_internal_async(
                    "web_search", code, {"query": f"q{i}", "num_results": 3}, "CLI"
                )
                for i in range(6)
            )
        )

    results = asyncio.run(search_in_parallel())
    assert [r["status"] for r in results] == ["success"] * 6
    assert [r["results"][0]["title"] for r in results] == [f"q{i}" for i in range(6)]
    assert fake_ddgs["most"] == 1
