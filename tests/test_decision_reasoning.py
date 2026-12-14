# -*- coding: utf-8 -*-
"""Settings > Model > Step reasoning.

Each decision asks the model for a short "reasoning" line unless the setting
is off. Unset, it is off for Anthropic only: Sonnet 5.5's safeguards refused
requests whose reply format asked Claude to write out its chain of thought
("[reasoning_extraction]"). These tests pin:

* each provider's own setting over its default, never another provider's;
* the rendered instructions (main agent and sub-agents) drop the field from
  the reply format and the examples, and nothing else;
* the router asks the host on every rendering, and keeps the field when the
  hook is missing or fails;
* a format correction shows the format the history's instructions ask for;
* the setting round-trips through settings.json and reaches every tab.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_core.core.impl.action import router as router_module
from agent_core.core.prompts.action import (
    SELECT_ACTION_INSTRUCTIONS,
    asks_for_reasoning,
    without_reasoning,
)
from app.config import decision_reasoning_enabled
from app.subagent.context_engine import SUBAGENT_DECISION_INSTRUCTIONS


# ── the default ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "saved, provider, expected",
    [
        ({}, "anthropic", False),
        ({}, "openai", True),
        ({}, "gemini", True),
        ({}, "bedrock", True),
        ({"anthropic": True}, "anthropic", True),
        ({"openai": False}, "openai", False),
        # Another provider's setting never stands in for this one's default.
        ({"openai": True}, "anthropic", False),
        ({"anthropic": False}, "openai", True),
    ],
)
def test_each_provider_has_its_own_setting(saved, provider, expected):
    assert (
        decision_reasoning_enabled({"decision_reasoning": saved}, provider) is expected
    )
    assert decision_reasoning_enabled({}, provider) is (provider != "anthropic")


# ── the rendered instructions ────────────────────────────────────────────────


def _examples(text: str):
    """The JSON example objects of a reply format."""
    return [
        json.loads(block)
        for block in re.findall(r"Example \([^)]*\):\n(\{.*?\n\})", text, re.S)
    ]


@pytest.mark.parametrize(
    "template, removed, examples",
    [(SELECT_ACTION_INSTRUCTIONS, 3, 2), (SUBAGENT_DECISION_INSTRUCTIONS, 1, 0)],
)
def test_without_reasoning_drops_only_the_field(template, removed, examples):
    rendered = template.format(action_candidates='{"name": "send_message"}')
    stripped = without_reasoning(rendered)

    assert asks_for_reasoning(rendered) and not asks_for_reasoning(stripped)
    assert "chain-of-thought" not in stripped
    assert len(rendered.splitlines()) - len(stripped.splitlines()) == removed
    kept = [line for line in rendered.splitlines() if '"reasoning":' not in line]
    assert stripped.splitlines() == kept
    assert len(_examples(stripped)) == examples
    for example in _examples(stripped):
        assert "reasoning" not in example and example["actions"]


def _router(hook):
    router = router_module.ActionRouter(
        None,
        None,
        SimpleNamespace(get_compiled_actions=lambda session_id: []),
        decision_reasoning=hook,
    )
    router._build_candidates_from_compiled_list = lambda *a, **k: []
    router._format_candidates = lambda candidates: "CANDIDATES"
    return router


def test_the_router_asks_the_host_on_every_rendering():
    state = {"on": True}
    router = _router(lambda: state["on"])
    assert asks_for_reasoning(router.decision_instructions("s1"))
    state["on"] = False
    assert not asks_for_reasoning(router.decision_instructions("s1"))


def test_the_field_stays_without_a_hook_or_when_it_fails():
    assert asks_for_reasoning(_router(None).decision_instructions("s1"))

    def broken():
        raise RuntimeError("settings unreadable")

    assert asks_for_reasoning(_router(broken).decision_instructions("s1"))


# ── corrections ──────────────────────────────────────────────────────────────


def test_a_correction_shows_the_format_the_history_asks_for():
    router = _router(None)
    decision = {"response": "hello"}
    error = router._detect_format_error(decision)
    assert error and "reasoning" not in error

    without = router._format_error_feedback(1, decision, error, with_reasoning=False)
    with_field = router._format_error_feedback(1, decision, error, with_reasoning=True)
    assert '"reasoning"' not in without and '"status"' in without
    assert '"reasoning": "<your reasoning here>"' in with_field


@pytest.mark.parametrize(
    "decision",
    [
        {"action": "send_message", "args": {}},
        {"args": {}},
        {"message": "hi"},
        {"actions": {"action_name": "end_turn"}},
    ],
)
def test_format_errors_never_ask_for_reasoning(decision):
    error = _router(None)._detect_format_error(decision)
    assert error and "reasoning" not in error


# ── the setting ──────────────────────────────────────────────────────────────


@pytest.fixture
def isolated_settings():
    """settings.json of the disposable test home (tests/conftest.py)."""
    from app.config import SETTINGS_CONFIG_PATH, reload_settings

    home = os.environ.get("CRAFTBOT_HOME")
    assert home, "tests must run on the disposable CRAFTBOT_HOME"
    assert Path(home).resolve() in Path(SETTINGS_CONFIG_PATH).resolve().parents
    before = (
        SETTINGS_CONFIG_PATH.read_text(encoding="utf-8")
        if SETTINGS_CONFIG_PATH.exists()
        else None
    )
    yield SETTINGS_CONFIG_PATH
    if before is None:
        SETTINGS_CONFIG_PATH.unlink(missing_ok=True)
    else:
        SETTINGS_CONFIG_PATH.write_text(before, encoding="utf-8")
    reload_settings()


def _use_provider(path, provider):
    """Save ``provider`` as the configured LLM provider in the test home."""
    from app.config import reload_settings

    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    settings.setdefault("model", {})["llm_provider"] = provider
    path.write_text(json.dumps(settings), encoding="utf-8")
    reload_settings()


def test_a_flip_changes_only_the_provider_chosen_on_the_page(isolated_settings):
    from app.config import get_decision_reasoning
    from app.ui_layer.settings.model_settings import (
        PROVIDER_INFO,
        get_decision_reasoning_settings,
        set_decision_reasoning,
    )

    # Anthropic is the saved provider; OpenAI is chosen on the page, unsaved.
    _use_provider(isolated_settings, "anthropic")
    shown = get_decision_reasoning_settings()["providers"]
    assert set(shown) == set(PROVIDER_INFO)
    assert shown["anthropic"] is False and shown["openai"] is True

    # OpenAI off, then on again: Anthropic keeps its own default (off).
    assert set_decision_reasoning("openai", False)["providers"]["openai"] is False
    result = set_decision_reasoning("openai", True)
    assert (
        result["success"]
        and result["provider"] == "openai"
        and result["enabled"] is True
    )
    assert result["providers"]["anthropic"] is False
    assert get_decision_reasoning("anthropic") is False

    # Turning it on for Anthropic leaves OpenAI and the rest as they were.
    set_decision_reasoning("openai", False)
    set_decision_reasoning("anthropic", True)
    assert get_decision_reasoning("anthropic") is True
    assert get_decision_reasoning("openai") is False
    assert get_decision_reasoning("gemini") is True
    saved = json.loads(isolated_settings.read_text(encoding="utf-8"))
    assert saved["model"]["decision_reasoning"] == {"openai": False, "anthropic": True}
    assert (
        saved["model"]["llm_provider"] == "anthropic"
    )  # the saved provider is untouched


def test_an_unknown_provider_is_refused(isolated_settings):
    from app.ui_layer.settings.model_settings import set_decision_reasoning

    assert set_decision_reasoning("", True)["success"] is False
    assert set_decision_reasoning("no-such-provider", True)["success"] is False


def test_a_change_reaches_every_tab_on_the_model_lane():
    from app.ui_layer.adapters.ws_lanes import message_lane
    from app.ui_layer.events.resource_changes import (
        Resource,
        resource_change_for_message,
    )

    assert resource_change_for_message(
        {"type": "decision_reasoning_set", "data": {"success": True}}
    ) == (Resource.MODEL_SETTINGS, [])
    assert message_lane({"type": "decision_reasoning_get"}) == "model"
    assert message_lane({"type": "decision_reasoning_set"}) == "model"
