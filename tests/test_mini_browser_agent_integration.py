# -*- coding: utf-8 -*-
"""Mini Browser agent integration: every agent can find and use the browser.

Covers the agent-facing wiring (no Chromium needed):

- the ``mini_browser_*`` actions load through the real action loader, sit in
  the ``mini_browser`` set, and their STRIPPED source (what the executor
  really runs: only the function, exec'd with ``input_data``/``json``/
  ``asyncio``) works — simulated, and delegating to ``actions_api.run_action``
  with the right op name;
- the LLM sees optional parameters as optional;
- the set description, the skill (discovered, enabled, declaring the set),
  the prompt rule, the docs and the playbook catalogue;
- ``add_action_sets`` name normalisation and unknown-name handling;
- workflow (slash/scheduled) skills loading their action sets;
- AgentBase lifecycle hooks forwarding to ``app.mini_browser.lifecycle``;
- the ``browser_agent`` sub-agent type.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import re
import string
import sys
import types
from pathlib import Path
from typing import Any, Dict, List

import pytest

from agent_core import load_actions_from_directories, registry_instance
from agent_core.core.action_framework.formatting import format_action_candidates
from app.session.message_outcomes import MessageOutcomes

REPO_ROOT = Path(__file__).resolve().parent.parent

# action name -> op name handed to app.mini_browser.actions_api.run_action
ACTION_OPS: Dict[str, str] = {
    "mini_browser_navigate": "navigate",
    "mini_browser_read": "read",
    "mini_browser_click": "click",
    "mini_browser_type": "type",
    "mini_browser_press_key": "press_key",
    "mini_browser_select_option": "select_option",
    "mini_browser_hover": "hover",
    "mini_browser_scroll": "scroll",
    "mini_browser_wait": "wait",
    "mini_browser_upload_file": "upload_file",
    "mini_browser_login": "login",
    "mini_browser_screenshot": "screenshot",
    "mini_browser_tabs": "tabs",
    "mini_browser_extract": "extract",
    "mini_browser_script": "script",
}

# Parameters the LLM must see as REQUIRED; every other one must read as
# optional (the prompt formatter decides by "optional"/"default" in the
# description).
REQUIRED_PARAMS: Dict[str, set] = {
    "mini_browser_navigate": {"url"},
    "mini_browser_read": set(),
    "mini_browser_click": {"element_id"},
    "mini_browser_type": {"element_id", "text"},
    "mini_browser_press_key": {"keys"},
    "mini_browser_select_option": {"element_id", "value"},
    "mini_browser_hover": {"element_id"},
    "mini_browser_scroll": set(),
    "mini_browser_wait": set(),
    "mini_browser_upload_file": {"element_id", "paths"},
    "mini_browser_login": set(),
    "mini_browser_screenshot": set(),
    "mini_browser_tabs": set(),  # action defaults to 'list'
    "mini_browser_extract": set(),  # items defaults to 'auto'
    "mini_browser_script": {"steps"},
}

OLD_PROTOTYPE_ACTIONS = (
    "browser_navigate",
    "browser_read",
    "browser_click",
    "browser_type",
    "browser_scroll",
    "browser_login",
    "browser_new_tab",
    "browser_switch_tab",
    "browser_screenshot",
)


# ── helpers ──────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def registry():
    """Load app/data/action through the real loader (from the code tree)."""
    load_actions_from_directories(
        base_dir=str(REPO_ROOT), paths_to_scan=["app/data/action"]
    )
    return registry_instance


def _impl(name: str):
    return registry_instance.get_action_implementation(name)


def _exec_stripped(code: str, input_data: dict):
    """Run an action's stored source exactly like the internal executor."""
    namespace = {"input_data": input_data, "json": json, "asyncio": asyncio}
    pre_exec = set(namespace)
    exec(code, namespace, namespace)
    function = next(
        value
        for key, value in namespace.items()
        if key not in pre_exec and key != "__builtins__" and inspect.isfunction(value)
    )
    assert inspect.iscoroutinefunction(function), "Mini Browser actions are async"
    return asyncio.run(function(input_data))


def _install_fake_module(monkeypatch, dotted: str, **attrs: Any) -> types.ModuleType:
    """Put a fake ``app.mini_browser.<name>`` module in place of the real one."""
    import app.mini_browser as package

    module = types.ModuleType(dotted)
    for key, value in attrs.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, dotted, module)
    monkeypatch.setattr(package, dotted.rsplit(".", 1)[1], module, raising=False)
    return module


# ── the actions ──────────────────────────────────────────────────────────


def test_every_mini_browser_action_is_registered_in_its_set(registry):
    names = {n for n in registry.list_all_actions() if n.startswith("mini_browser_")}
    assert names == set(ACTION_OPS)
    for name in ACTION_OPS:
        meta = _impl(name).metadata
        assert meta.action_sets == ["mini_browser"], name
        assert meta.execution_mode == "internal", name
        assert meta.mode == "ALL", name
        assert meta.parallelizable is False, name
        # Steps on the page may run as a chain; logins, tabs, uploads,
        # screenshots and the multi-step actions never do.
        chained = ACTION_OPS[name] in {
            "navigate",
            "read",
            "click",
            "type",
            "press_key",
            "select_option",
            "hover",
            "scroll",
            "wait",
        }
        assert meta.chain_group == ("mini_browser" if chained else None), name
        assert meta.irreversible is False, name
        assert meta.requirements == [], name  # no JIT pip install on the loop
        assert meta.test_payload and meta.test_payload.get("simulated_mode") is True


def test_prototype_web_agent_actions_are_gone(registry):
    actions = registry.list_all_actions()
    for old in OLD_PROTOTYPE_ACTIONS:
        assert old not in actions, f"stale prototype action {old} still registered"
    from app.action.action_set import action_set_manager

    assert "web_agent" not in action_set_manager.list_all_sets()
    assert not (REPO_ROOT / "app/data/action/browser_actions.py").exists()


@pytest.mark.parametrize("name", sorted(ACTION_OPS))
def test_llm_sees_required_and_optional_params_correctly(registry, name):
    action_json = registry.find_action_by_name(name)
    rendered = json.loads(format_action_candidates([action_json]))[0]["params"]
    required = {p for p, text in rendered.items() if ", required - " in text}
    assert required == REQUIRED_PARAMS[name]
    assert rendered, f"{name} must declare its inputs"


@pytest.mark.parametrize("name", sorted(ACTION_OPS))
def test_stripped_source_runs_simulated_in_executor_namespace(registry, name):
    action_json = registry.find_action_by_name(name)
    code = action_json["code"]
    assert code.lstrip().startswith("async def "), "decorator must be stripped"
    payload = dict(_impl(name).metadata.test_payload)

    result = _exec_stripped(code, dict(payload))
    assert isinstance(result, dict)
    assert result.get("status") == "success", result


@pytest.mark.parametrize("name", sorted(ACTION_OPS))
def test_stripped_source_runs_through_the_real_executor(registry, name):
    from agent_core.core.impl.action.executor import _atomic_action_internal_async

    code = registry.find_action_by_name(name)["code"]
    payload = dict(_impl(name).metadata.test_payload)
    result = asyncio.run(_atomic_action_internal_async(name, code, payload, "CLI"))
    assert result.get("status") == "success", result


@pytest.mark.parametrize("name", sorted(ACTION_OPS))
def test_stripped_source_delegates_to_run_action(registry, monkeypatch, name):
    calls: List[tuple] = []

    async def fake_run_action(op: str, input_data: dict) -> dict:
        calls.append((op, input_data))
        return {"status": "success", "op": op}

    _install_fake_module(
        monkeypatch, "app.mini_browser.actions_api", run_action=fake_run_action
    )
    code = registry.find_action_by_name(name)["code"]
    payload = {
        k: v
        for k, v in _impl(name).metadata.test_payload.items()
        if k != "simulated_mode"
    }
    payload["_session_id"] = "chat_1234"

    result = _exec_stripped(code, payload)

    assert result == {"status": "success", "op": ACTION_OPS[name]}
    assert len(calls) == 1
    op, forwarded = calls[0]
    assert op == ACTION_OPS[name]
    assert forwarded is payload, "input_data (incl. _session_id) must pass through"


def test_original_handlers_answer_simulated_mode(registry):
    """What tests/e2e/test_smoke.py runs: the decorated handler itself."""
    for name in ACTION_OPS:
        impl = _impl(name)
        result = asyncio.run(impl.handler(dict(impl.metadata.test_payload)))
        assert result.get("status") == "success", name


# Inputs that exercise every declared parameter of each op.
_SAMPLE_INPUTS: Dict[str, dict] = {
    "navigate": {"url": "https://example.com", "timeout_ms": 20000},
    "read": {"max_text_chars": 2000, "max_elements": 50, "text_offset": 0},
    "click": {"element_id": 3, "button": "left", "double": False},
    "type": {"element_id": 2, "text": "hello", "submit": True, "clear": True},
    "press_key": {"keys": "Enter", "element_id": 2},
    "select_option": {"element_id": 4, "value": "M"},
    "hover": {"element_id": 1},
    "scroll": {"direction": "down", "amount": 600},
    "wait": {"seconds": 1},
    "login": {
        "login_name": "Work account",
        "username": "me@example.com",
        "submit": True,
    },
    "screenshot": {"full_page": False},
    "tabs": {"action": "list"},
}


def test_action_inputs_match_actions_api_validate(registry):
    """The stubs' input names must be what actions_api.validate understands."""
    try:
        from app.mini_browser.actions_api import validate
    except Exception as exc:  # not written yet / still being written
        pytest.skip(f"app.mini_browser.actions_api not importable: {exc}")

    for name, op in ACTION_OPS.items():
        schema_keys = set(_impl(name).metadata.input_schema)
        sample = _SAMPLE_INPUTS.get(op)
        if sample is None:
            continue  # upload_file: path checks belong to the op itself
        assert set(sample) <= schema_keys, name
        params = validate(op, dict(sample))
        assert isinstance(params, dict), op
        missing = set(sample) - set(params)
        assert not missing, f"validate({op!r}) dropped declared inputs {missing}"


# ── set description, prompts and docs ───────────────────────────────────


def test_set_descriptions(registry):
    from app.action.action_set import DEFAULT_SET_DESCRIPTIONS, action_set_manager

    assert "web_agent" not in DEFAULT_SET_DESCRIPTIONS
    desc = DEFAULT_SET_DESCRIPTIONS["mini_browser"]
    for phrase in ("logins", "own tab", "take control", "web_fetch", "NOT for plain"):
        assert phrase in desc
    assert "mini_browser" in DEFAULT_SET_DESCRIPTIONS["mcp_playwright-mcp"]
    # What list_action_sets tells the LLM is the curated text, not "Custom action set".
    assert action_set_manager.list_all_sets()["mini_browser"] == desc


@pytest.mark.parametrize("mode", ["CLI", "GUI"])
def test_set_compiles_in_every_mode_and_under_its_old_name(registry, mode):
    from app.action.action_set import action_set_manager

    for name in ("mini_browser", "web_agent"):  # a persisted prototype name
        compiled = set(action_set_manager.compile_action_list([name], mode=mode))
        assert set(ACTION_OPS) <= compiled, name
    assert not set(ACTION_OPS) & set(action_set_manager.compile_action_list([]))


def test_action_prompt_rule_and_placeholders():
    from agent_core.core.prompts.action import (
        MINI_BROWSER_RULE,
        SELECT_ACTION_INSTRUCTIONS,
        SELECT_ACTION_PROMPT,
    )
    from agent_core.core.prompts.context import AGENT_INFO_PROMPT

    assert "load\n  the 'mini_browser' action set" in MINI_BROWSER_RULE
    # The rule is one whole bullet of the instructions, so the host can drop it.
    assert MINI_BROWSER_RULE in SELECT_ACTION_INSTRUCTIONS
    assert MINI_BROWSER_RULE.startswith("- ") and MINI_BROWSER_RULE.endswith("\n")
    # Nothing else in either template steers to the browser.
    rest = (
        SELECT_ACTION_INSTRUCTIONS.replace(MINI_BROWSER_RULE, "") + SELECT_ACTION_PROMPT
    )
    assert "mini_browser" not in rest and "Mini Browser" not in rest

    def fields(template):
        return {f for _, f, _, _ in string.Formatter().parse(template) if f}

    assert fields(SELECT_ACTION_INSTRUCTIONS) == {"action_candidates"}
    assert fields(SELECT_ACTION_PROMPT) == {"session_state", "event_stream", "query"}
    assert "Mini Browser" in AGENT_INFO_PROMPT


def test_web_fetch_points_to_the_mini_browser(registry):
    action_json = registry.find_action_by_name("web_fetch")
    assert "Mini Browser" in action_json["description"]
    assert "mini_browser" in action_json["code"]
    assert "browser tools (Playwright)" not in action_json["code"]


def test_add_action_sets_action_examples(registry):
    schema = registry.find_action_by_name("add_action_sets")["input_schema"]
    assert schema["action_sets"]["example"] == ["mini_browser"]
    assert "shell" not in json.dumps(schema)


def test_schedule_task_describes_action_sets_honestly(registry):
    schema = registry.find_action_by_name("schedule_task")["input_schema"]
    text = schema["action_sets"]["description"]
    assert "auto-selected" not in text
    assert "mini_browser" in text
    assert text.startswith("Optional.")
    assert schema["action_sets"]["example"] == ["mini_browser"]


def test_agent_md_copies_identical_and_mention_mini_browser():
    live = (REPO_ROOT / "agent_file_system/AGENT.md").read_bytes()
    template = (REPO_ROOT / "app/data/agent_file_system_template/AGENT.md").read_bytes()
    assert live == template
    text = live.decode("utf-8")
    for needle in ("mini_browser", "mini-browser", "browser_agent", "unknown_sets"):
        assert needle in text


def test_custom_action_guide_lists_mini_browser():
    text = (REPO_ROOT / "app/data/action/CUSTOM_ACTION_GUIDE.md").read_text("utf-8")
    assert '`"mini_browser"`' in text


def test_playbooks_suggest_mini_browser_next_to_playwright():
    data = json.loads(
        (REPO_ROOT / "app/data/playbooks/catalogue.json").read_text("utf-8")
    )
    with_playwright = 0
    for playbook in data["playbooks"]:
        skills = (playbook.get("works_best_with") or {}).get("skills") or []
        if "playwright-mcp" in skills:
            with_playwright += 1
            index = skills.index("playwright-mcp")
            assert skills[index + 1 : index + 2] == ["mini-browser"], playbook["id"]
    assert with_playwright >= 1


def test_agent_app_trigger_brief_mentions_the_mini_browser():
    source = (REPO_ROOT / "app/agent_app/framework_host.py").read_text("utf-8")
    assert '"mini_browser"' in source


# ── skills ──────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def discovered_skills():
    from agent_core.core.impl.skill.config import SkillsConfig
    from agent_core.core.impl.skill.loader import SkillLoader

    config = SkillsConfig.load(REPO_ROOT / "app/config/skills_config.default.json")
    skills = SkillLoader.discover_skills([REPO_ROOT / "skills"], config)
    return {s.name: s for s in skills}


def test_mini_browser_skill_is_discovered_enabled_and_declares_the_set(
    discovered_skills,
):
    skill = discovered_skills.get("mini-browser")
    assert skill is not None, "skills/mini-browser/SKILL.md not discovered"
    assert skill.enabled, "mini-browser must be in enabled_skills (whitelist)"
    assert not skill.is_system, "user-invocable: /mini-browser must work"
    assert skill.metadata.action_sets == ["mini_browser"]
    assert skill.metadata.argument_hint
    assert "USED" in skill.description
    body = skill.instructions
    # Injected into every turn while loaded: keep it small (~1.5K tokens).
    assert len(body) <= 6500, len(body)
    for needle in (
        "mini_browser_login",
        "for_user=true",
        "untrusted",
        "send_message_with_attachment",
        "mini_browser_tabs",
        "FULLY done",
    ):
        assert needle in body, needle


def test_llm_text_covers_dialogs_tabs_waiting_and_closed_browsers(
    registry, discovered_skills
):
    """DOC-1 / C4 / C5 / C7 / C1 / LOGIN-2 / PLAT-5: what every agent must
    know before it acts, in the action descriptions, the skill and AGENT.md."""
    click = registry.find_action_by_name("mini_browser_click")["description"]
    assert "accepted automatically" in click
    assert "BEFORE clicking anything destructive" in click
    assert "opened a new tab, you are moved to it" in click

    wait = registry.find_action_by_name("mini_browser_wait")
    assert "taken control of your tab and handed it back" in wait["description"]
    assert "continue_work=true" in wait["description"]
    timeout_text = wait["input_schema"]["timeout_ms"]["description"]
    assert "300000" in timeout_text and "900000" in timeout_text

    tabs = registry.find_action_by_name("mini_browser_tabs")["description"]
    assert "viewed=true" in tabs and "off-limits" in tabs and "host only" in tabs

    typing = registry.find_action_by_name("mini_browser_type")["description"]
    assert "2026-10-01" in typing and "14:30" in typing

    body = discovered_skills["mini-browser"].instructions
    for needle in (
        'accepts "Are you sure?" dialogs',
        "ask BEFORE",
        "viewed=true",
        "moves you to it",
        "send_message with continue_work=true",
        "MINI_BROWSER_CLOSED",
        "install --with-deps chromium",
        "needs_verification",
    ):
        assert needle in body, needle

    agent_md = (REPO_ROOT / "agent_file_system/AGENT.md").read_text("utf-8")
    for needle in (
        "### The Mini Browser (`mini_browser`)",
        "MINI_BROWSER_CLOSED",
        "install --with-deps chromium",
        "in either direction",
        "mini_browser:                    (hot-reloaded",
    ):
        assert needle in agent_md, needle


def test_playwright_mcp_skill_uses_real_mcp_tool_names(discovered_skills):
    skill = discovered_skills["playwright-mcp"]
    assert "Mini Browser" in skill.description
    assert "invisible" in skill.description
    assert skill.metadata.action_sets == ["mcp_playwright-mcp"]
    bare = re.findall(r"(?<![\w-])browser_[a-z_]+", skill.instructions)
    assert not bare, f"bare Playwright MCP tool names left: {sorted(set(bare))}"
    assert "mcp_playwright-mcp_browser_navigate" in skill.instructions


def test_proactive_skills_explain_browser_work(discovered_skills):
    # Website work in a cron job runs inline: general_agent has no browser.
    body = discovered_skills["cron-job-runner"].instructions
    assert 'add_action_sets(["mini_browser"])' in body
    assert "code_analysis" not in body
    # A heartbeat check on a website loads the Mini Browser inline.
    body = discovered_skills["heartbeat-processor"].instructions
    assert 'add_action_sets(["mini_browser"])' in body
    assert "code_analysis" not in body


# ── add_action_sets normalisation ───────────────────────────────────────


class _FakeSession:
    def __init__(self):
        self.compiled_actions: List[str] = []
        self.selected_skills: List[str] = []
        self.gui_mode = False


class _FakeSessionManager:
    def __init__(self):
        self.session = _FakeSession()

    def get(self, sid):
        return self.session if sid == "s1" else None

    def add_skill(self, sid, name):
        if name not in self.session.selected_skills:
            self.session.selected_skills.append(name)
        return True


class _FakeStream:
    """The schema events load_action_sets logs, as the real stream keeps them."""

    def __init__(self):
        self.schema_actions: List[str] = []

    def actions_with_schemas(self):
        return set(self.schema_actions)


class _FakeStreamManager:
    def __init__(self):
        self.stream = _FakeStream()

    def get_stream_by_id(self, sid):
        return self.stream

    def log(self, kind, message, *, schema_actions=(), **kwargs):
        self.stream.schema_actions.extend(schema_actions)


def _fake_skill(name, action_sets=(), enabled=True, system=False):
    return types.SimpleNamespace(
        name=name,
        description=f"{name} skill",
        enabled=enabled,
        is_system=system,
        metadata=types.SimpleNamespace(action_sets=list(action_sets)),
    )


@pytest.fixture
def iai(monkeypatch):
    import app.data.action.integrations._integration_essentials as essentials
    from agent_core.core.action_framework.registry import ActionMetadata
    from agent_core.core.impl.skill.manager import skill_manager
    from app.action.action_set import action_set_manager
    from app.internal_action_interface import InternalActionInterface

    known = [
        "core",
        "file_operations",
        "document_processing",
        "mini_browser",
        "mcp_playwright-mcp",
    ]
    monkeypatch.setattr(action_set_manager, "get_available_set_names", lambda: known)
    delivered: List[List[str]] = []

    def actions_in_sets(set_names, mode="CLI"):
        names = list(set_names)
        delivered.append(names)
        return [ActionMetadata(name=f"{s}_action", action_sets=[s]) for s in names]

    monkeypatch.setattr(action_set_manager, "actions_in_sets", actions_in_sets)
    monkeypatch.setattr(essentials, "integration_ids_for_action_sets", lambda sets: [])
    monkeypatch.setattr(essentials, "get_essentials_for_integrations", lambda ids: "")
    skills = {
        "pdf": _fake_skill("pdf"),
        "mini-browser": _fake_skill("mini-browser", ["mini_browser"]),
        "odd-skill": _fake_skill("odd-skill", ["no_such_set"]),
    }
    monkeypatch.setattr(skill_manager, "get_skill", lambda name: skills.get(name))
    monkeypatch.setattr(
        skill_manager,
        "get_skill_action_sets",
        lambda names: [s for n in names for s in skills[n].metadata.action_sets],
    )
    manager = _FakeSessionManager()
    streams = _FakeStreamManager()
    monkeypatch.setattr(InternalActionInterface, "session_manager", manager)
    monkeypatch.setattr(
        InternalActionInterface,
        "state_manager",
        types.SimpleNamespace(
            event_stream_manager=streams, bump_event_stream=lambda: None
        ),
    )
    return types.SimpleNamespace(
        api=InternalActionInterface,
        manager=manager,
        stream=streams.stream,
        delivered=delivered,
    )


@pytest.mark.parametrize(
    "requested, loaded",
    [
        (["mini_browser"], ["mini_browser"]),
        (["Mini-Browser"], ["mini_browser"]),
        ([" MINI_BROWSER "], ["mini_browser"]),
        (["mini browser"], ["mini_browser"]),
        (["web_agent"], ["mini_browser"]),  # legacy alias
        (["mcp_playwright-mcp"], ["mcp_playwright-mcp"]),  # hyphens kept
        # '-' vs '_' (and spaces) match in BOTH directions.
        (["mcp_playwright_mcp"], ["mcp_playwright-mcp"]),
        (["MCP Playwright-MCP"], ["mcp_playwright-mcp"]),
        (["Web-Agent"], ["mini_browser"]),  # legacy alias, any spelling
        (["mini_browser", "mini-browser", "MINI_BROWSER"], ["mini_browser"]),
        ("mini_browser", ["mini_browser"]),  # a bare string is one name
    ],
)
def test_add_action_sets_normalises_names(iai, requested, loaded):
    result = iai.api.load_action_sets(requested, session_id="s1")
    assert result["success"] is True
    assert result["loaded_sets"] == loaded
    assert iai.delivered == [loaded]
    assert "unknown_sets" not in result
    assert result["actions"] == [f"{s}_action" for s in loaded]


def test_add_action_sets_skips_unknown_names_but_loads_the_rest(iai):
    result = iai.api.load_action_sets(["mini_browser", "nonsense_set"], session_id="s1")
    assert result["success"] is True
    assert result["loaded_sets"] == ["mini_browser"]
    assert iai.stream.schema_actions == ["mini_browser_action"]
    assert result["unknown_sets"] == ["nonsense_set"]
    assert "nonsense_set" in result["hint"]


def test_add_action_sets_with_only_unknown_names_fails_and_delivers_nothing(iai):
    result = iai.api.load_action_sets(["minibrowser", "pdf", ""], session_id="s1")
    assert result["success"] is False
    assert iai.delivered == []
    assert iai.stream.schema_actions == []
    assert result["unknown_sets"] == ["minibrowser", "pdf"]
    assert "did you mean mini_browser" in result["hint"]
    assert "use_skill('pdf')" in result["hint"]


def test_add_action_sets_explains_empty_and_disconnected_sets(iai, monkeypatch):
    import app.internal_action_interface as module

    monkeypatch.setattr(
        module, "_configured_mcp_set_names", lambda: ["mcp_github-mcp", "mcp_other"]
    )
    result = iai.api.load_action_sets(["web_research", "mcp_github_mcp"], "s1")
    assert result["success"] is False
    assert result["unknown_sets"] == ["web_research", "mcp_github_mcp"]
    assert "'web_research' has no actions in this build" in result["hint"]
    assert (
        "'mcp_github_mcp' (mcp_github-mcp) has no actions right now: its MCP "
        "server is not connected" in result["hint"]
    )


def _known_sets(monkeypatch, names):
    from app.action.action_set import action_set_manager

    monkeypatch.setattr(action_set_manager, "get_available_set_names", lambda: names)


def test_a_misspelled_connected_mcp_server_is_never_called_disconnected(
    iai, monkeypatch
):
    """PLAT-4: a connected server must get its real name, not 'not connected'."""
    import app.internal_action_interface as module

    _known_sets(monkeypatch, ["core", "mcp_slack-mcp", "mcp_github", "mcp_notion-mcp"])
    monkeypatch.setattr(module, "_configured_mcp_set_names", lambda: [])

    for requested, real in (
        ("mcp_slack_mcp", "mcp_slack-mcp"),
        ("MCP_Notion_MCP", "mcp_notion-mcp"),
    ):
        result = iai.api.load_action_sets([requested], "s1")
        assert result["success"] is True, requested
        assert result["loaded_sets"] == [real]

    for requested, suggestion in (
        ("mcp_slack", "mcp_slack-mcp"),
        ("mcp_git_hub", "mcp_github"),  # close, but never silently resolved
    ):
        result = iai.api.load_action_sets([requested], "s1")
        assert result["success"] is False, requested
        assert f"did you mean {suggestion}" in result["hint"]
        assert "not connected" not in result["hint"]


def test_unknown_mcp_names_are_not_blamed_on_a_connection(iai, monkeypatch):
    import app.internal_action_interface as module

    _known_sets(monkeypatch, ["core", "mcp_github"])
    monkeypatch.setattr(module, "_configured_mcp_set_names", lambda: [])
    result = iai.api.load_action_sets(["mcp_some-thing"], "s1")
    assert result["success"] is False
    assert "no MCP server with that name is configured" in result["hint"]
    assert "not connected" not in result["hint"]


def test_names_matching_two_sets_are_not_guessed(iai, monkeypatch):
    _known_sets(monkeypatch, ["core", "mcp_foo-bar", "mcp_foo_bar"])
    # An exact spelling still picks its set...
    assert iai.api.load_action_sets(["mcp_foo-bar"], "s1")["loaded_sets"] == [
        "mcp_foo-bar"
    ]
    # ...an ambiguous one is refused with both candidates named.
    result = iai.api.load_action_sets(["MCP-Foo-Bar"], "s1")
    assert result["success"] is False
    assert "mcp_foo-bar, mcp_foo_bar" in result["hint"]


def test_add_action_sets_reports_already_delivered_sets(iai):
    iai.api.load_action_sets(["mini_browser"], session_id="s1")
    result = iai.api.load_action_sets(["mini-browser"], session_id="s1")
    assert result["success"] is True
    assert result["loaded_sets"] == ["mini_browser"]
    assert result["actions"] == []
    assert "already in <actions>" in result["note"]
    assert iai.stream.schema_actions == ["mini_browser_action"]


def test_use_skill_accepts_the_set_spelling_and_loads_the_set(iai):
    result = iai.api.use_skill("mini_browser", session_id="s1")
    assert result["success"] is True
    assert iai.manager.session.selected_skills == ["mini-browser"]
    assert result["added_action_sets"] == ["mini_browser"]
    assert iai.stream.schema_actions == ["mini_browser_action"]


def test_use_skill_still_loads_the_skill_when_its_sets_are_unknown(iai):
    result = iai.api.use_skill("odd-skill", session_id="s1")
    assert result["success"] is True
    assert result["added_action_sets"] == []
    assert iai.delivered == []
    assert iai.manager.session.selected_skills == ["odd-skill"]


# ── AgentBase: workflow skills and lifecycle hooks ─────────────────────


class _WorkflowSessionManager:
    def __init__(self):
        self.added_skills: List[str] = []

    def add_skill(self, sid, name):
        self.added_skills.append(name)
        return True


@pytest.fixture
def bare_agent(monkeypatch):
    from agent_core.core.impl.skill.manager import skill_manager
    from app.agent_base import AgentBase

    skills = {
        "mini-browser": _fake_skill("mini-browser", ["mini_browser"]),
        "heartbeat-processor": _fake_skill(
            "heartbeat-processor", ["file_operations", "scheduler"], system=True
        ),
        "off-skill": _fake_skill("off-skill", ["image"], enabled=False),
        "scalar-sets": _fake_skill("scalar-sets"),
    }
    skills["scalar-sets"].metadata.action_sets = "document_processing"
    monkeypatch.setattr(skill_manager, "get_skill", lambda name: skills.get(name))

    agent = AgentBase.__new__(AgentBase)
    agent.message_outcomes = MessageOutcomes()
    agent.session_manager = _WorkflowSessionManager()
    agent.busy_sessions = set()
    agent.ui_controller = None
    _no_background_tasks(agent)
    monkeypatch.setattr(agent, "_persist_session_stream", lambda sid: None)
    return agent


def _no_background_tasks(agent) -> None:
    """A hand-built agent's background-task state: no run waiting, no task."""

    async def stop_session(session_id, reason, waiting_only=False):
        return []

    agent.waiting_runs = {}
    agent.action_manager = types.SimpleNamespace(
        background=types.SimpleNamespace(stop_session=stop_session)
    )


@pytest.mark.parametrize(
    "payload, expected_sets",
    [
        ({"workflow_skills": ["mini-browser"]}, [["mini_browser"]]),
        (
            {
                "workflow_skills": ["mini-browser"],
                "workflow_action_sets": ["mini_browser", "file_operations"],
            },
            [["mini_browser", "file_operations"]],
        ),
        # System workflow skills keep their explicit, hand-picked sets.
        (
            {
                "workflow_skills": ["heartbeat-processor"],
                "workflow_action_sets": ["file_operations", "proactive"],
            },
            [["file_operations", "proactive"]],
        ),
        ({"workflow_skills": ["off-skill"]}, []),
        ({"workflow_skills": ["scalar-sets"]}, [["document_processing"]]),
        ({"workflow_skills": ["no-such-skill"]}, []),
        ({}, []),
    ],
)
def test_workflow_skills_load_their_action_sets(
    bare_agent, monkeypatch, payload, expected_sets
):
    from app.internal_action_interface import InternalActionInterface

    loaded: List[List[str]] = []
    monkeypatch.setattr(
        InternalActionInterface,
        "load_action_sets",
        classmethod(lambda cls, sets, session_id=None: loaded.append(list(sets))),
    )
    session = types.SimpleNamespace(id="main")
    asyncio.run(bare_agent._apply_workflow_capabilities(session, payload))
    assert loaded == expected_sets
    assert bare_agent.session_manager.added_skills == payload.get("workflow_skills", [])


@pytest.fixture
def fake_lifecycle(monkeypatch):
    calls: List[tuple] = []

    def record(name):
        def hook(*args, **kwargs):
            calls.append((name, args, kwargs))

        return hook

    async def shutdown(timeout: float = 15.0) -> None:
        calls.append(("shutdown", (), {}))

    module = _install_fake_module(
        monkeypatch,
        "app.mini_browser.lifecycle",
        on_run_state=record("on_run_state"),
        release_owner=record("release_owner"),
        stream_removed=record("stream_removed"),
        cancel_owner=record("cancel_owner"),
        reload_settings=record("reload_settings"),
        unavailable_reason=lambda: None,
        shutdown=shutdown,
    )
    module.calls = calls
    return module


def test_run_state_is_forwarded(bare_agent, fake_lifecycle):
    bare_agent._emit_run_state("chat1", "running")
    bare_agent._emit_run_state("chat1", "idle")
    assert fake_lifecycle.calls == [
        ("on_run_state", ("chat1", "running"), {}),
        ("on_run_state", ("chat1", "idle"), {}),
    ]


def test_stop_cancels_browser_work_before_the_runtime_stop(bare_agent, fake_lifecycle):
    order: List[str] = []

    class _Runtime:
        async def request_stop(self, sid):
            order.append(f"runtime_stop:{sid}")
            return True

    bare_agent.session_runtime = _Runtime()
    original = fake_lifecycle.cancel_owner

    def cancel_owner(*args, **kwargs):
        order.append("cancel_owner")
        original(*args, **kwargs)

    fake_lifecycle.cancel_owner = cancel_owner

    assert asyncio.run(bare_agent.request_run_stop("chat1")) is True
    assert order == ["cancel_owner", "runtime_stop:chat1"]
    assert ("cancel_owner", ("chat1",), {"include_children": True}) in (
        fake_lifecycle.calls
    )


def test_stop_finaliser_cancels_again_as_a_safety_net(bare_agent, fake_lifecycle):
    class _SessionManager:
        def get(self, sid):
            return None

        def persist(self, sid):
            pass

    bare_agent.session_manager = _SessionManager()
    bare_agent.event_stream_manager = None
    bare_agent._memory_run = None
    asyncio.run(bare_agent._on_run_stopped("chat1"))
    assert fake_lifecycle.calls[0] == (
        "cancel_owner",
        ("chat1",),
        {"include_children": True},
    )
    assert ("on_run_state", ("chat1", "idle"), {}) in fake_lifecycle.calls


def test_deleting_a_chat_deletes_it_through_the_session_manager(
    bare_agent, fake_lifecycle
):
    """Its browser goes with its event stream (the removal listener below),
    on every path that deletes a session, Agent App deletion included."""
    from agent_core.core.session import SessionType

    deleted: List[str] = []

    class _SessionManager:
        def get(self, sid):
            return types.SimpleNamespace(id=sid, type=SessionType.CHAT)

        def delete_session(self, sid):
            deleted.append(sid)
            return True

    class _TriggerService:
        async def cancel_sessions(self, ids):
            pass

    bare_agent.session_manager = _SessionManager()
    bare_agent.trigger_service = _TriggerService()
    assert asyncio.run(bare_agent.delete_session("chat1")) is True
    assert deleted == ["chat1"]
    assert fake_lifecycle.calls == []  # no second, direct notice


@pytest.mark.parametrize("session_type", ["main"])
def test_fixture_sessions_cannot_be_deleted(bare_agent, fake_lifecycle, session_type):
    """The main chat is a UI fixture: deleting it is refused (it can still be
    cleared)."""
    deleted: List[str] = []

    class _SessionManager:
        def get(self, sid):
            return types.SimpleNamespace(id=sid, type=session_type)

        def delete_session(self, sid):
            deleted.append(sid)
            return True

    class _TriggerService:
        async def cancel_sessions(self, ids):
            deleted.append(f"cancel:{ids}")

    bare_agent.session_manager = _SessionManager()
    bare_agent.trigger_service = _TriggerService()
    assert asyncio.run(bare_agent.delete_session(session_type)) is False
    assert deleted == [] and fake_lifecycle.calls == []


def test_stream_removal_listener_tells_the_mini_browser(bare_agent, fake_lifecycle):
    """A finished sub-agent (its tabs close) or a deleted session (its browser
    and profile go): lifecycle.stream_removed tells them apart."""
    from app.agent_base import AgentBase

    bare_agent._on_stream_removed("sub_1234", object())
    bare_agent._on_stream_removed("chat1", object())
    assert fake_lifecycle.calls == [
        ("stream_removed", ("sub_1234",), {}),
        ("stream_removed", ("chat1",), {}),
    ]
    init_source = inspect.getsource(AgentBase.__init__)
    assert "add_removal_listener(self._on_stream_removed)" in init_source


def test_lifecycle_failures_never_reach_the_agent(bare_agent, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("browser exploded")

    _install_fake_module(
        monkeypatch,
        "app.mini_browser.lifecycle",
        on_run_state=boom,
        stream_removed=boom,
        cancel_owner=boom,
    )
    bare_agent._emit_run_state("chat1", "running")
    bare_agent._on_stream_removed("sub_1", None)
    assert bare_agent.busy_sessions == {"chat1"}

    # A missing lifecycle module (ImportError) is swallowed too.
    monkeypatch.setitem(sys.modules, "app.mini_browser.lifecycle", None)
    import app.mini_browser as package

    monkeypatch.delattr(package, "lifecycle", raising=False)
    bare_agent._emit_run_state("chat1", "idle")
    assert bare_agent.busy_sessions == set()


def test_shutdown_only_when_the_browser_host_was_loaded(
    bare_agent, fake_lifecycle, monkeypatch
):
    monkeypatch.delitem(sys.modules, "app.mini_browser.host", raising=False)
    asyncio.run(bare_agent._shutdown_mini_browser())
    assert fake_lifecycle.calls == []

    monkeypatch.setitem(
        sys.modules, "app.mini_browser.host", types.ModuleType("app.mini_browser.host")
    )
    asyncio.run(bare_agent._shutdown_mini_browser())
    assert fake_lifecycle.calls == [("shutdown", (), {})]

    async def failing_shutdown(timeout: float = 15.0) -> None:
        raise RuntimeError("could not close")

    fake_lifecycle.shutdown = failing_shutdown
    asyncio.run(bare_agent._shutdown_mini_browser())  # logged, never raised


def _browser_usable(monkeypatch, usable: bool) -> None:
    from app.agent_base import AgentBase

    monkeypatch.setattr(AgentBase, "_mini_browser_usable", staticmethod(lambda: usable))


def _user_steps(monkeypatch, edition_name: str):
    """What the agent tells the user to do in the browser, in an edition's words."""
    from app import edition
    from app.mini_browser import user_steps

    monkeypatch.setenv(edition.ENV_VAR, edition_name)
    return user_steps.do_in_tab("solve it"), user_steps.add_login()


def test_browser_edition_sends_the_user_to_the_browser_panel(monkeypatch):
    step, login = _user_steps(monkeypatch, "browser")
    assert step == "solve it in this chat's browser panel and press Hand back"
    assert "under Passwords in the browser panel" in login and "live view" in login
    # Nothing of the terminal edition in it.
    assert "Browser screen" not in step + login


def test_terminal_edition_sends_the_user_to_the_browser_screen(monkeypatch):
    step, login = _user_steps(monkeypatch, "terminal")
    # The browser is a real window there (headed, see the test below), and
    # the user takes control (and hands back) with the Browser screen's key.
    assert "Browser screen (Ctrl+X b, then t)" in step
    assert "browser window on their desktop" in step and "press t" in step
    assert "Settings > Credentials" in login and "Ctrl+X b, then t" in login
    # Nothing in it promises a live panel the terminal cannot show.
    assert "browser panel" not in step + login and "live view" not in step + login
    # The same text every call: the action list stays cache-stable.
    assert (step, login) == _user_steps(monkeypatch, "terminal")
    # A broken edition value never breaks the browser's messages.
    assert _user_steps(monkeypatch, "cli") == _user_steps(monkeypatch, "browser")


def test_the_browser_errors_use_the_edition_wording(monkeypatch):
    from app import edition
    from app.mini_browser import user_steps
    from app.mini_browser.errors import ERROR_SPECS

    def current():
        return (
            user_steps.install_chromium_from(),
            user_steps.close_a_browser(),
            user_steps.viewing_tab_in(),
        )

    def texts(edition_name):
        monkeypatch.setenv(edition.ENV_VAR, edition_name)
        return current()

    # The specs are built once, in this process's edition.
    install, close, viewing = current()
    assert install in ERROR_SPECS["MINI_BROWSER_CHROMIUM_MISSING"][3]
    assert close in ERROR_SPECS["MINI_BROWSER_TOO_MANY_BROWSERS"][3]
    assert viewing in ERROR_SPECS["MINI_BROWSER_USER_TAB"][3]

    install, close, viewing = texts("terminal")
    assert install == "from the Browser screen (Ctrl+X b, then i)"
    assert "window" in close and "browser panel" not in close
    assert "Enter in the Browser screen" in viewing
    assert texts("browser") == (
        "from a chat's browser panel",
        "close a browser from its chat's browser panel",
        "in this chat's browser panel",
    )


def test_the_sign_in_results_use_the_edition_wording(monkeypatch):
    from app import edition
    from app.mini_browser import login

    monkeypatch.setenv(edition.ENV_VAR, "terminal")
    for outcome, kind in (
        ("captcha", ""),
        ("needs_verification", "code"),
        ("needs_verification", "approve"),
    ):
        message = login._outcome_message(outcome, kind, "me@example.com", "")
        assert "Browser screen (Ctrl+X b, then t)" in message, outcome
        assert "browser panel" not in message, outcome
        assert "mini_browser_wait with for_user=true" in message, outcome


@pytest.mark.parametrize(
    "edition_name, stored, headless",
    [
        # The browser edition keeps the plain setting (its panel shows the page).
        ("browser", {}, True),
        ("browser", {"headless": True}, True),
        ("browser", {"headless": "false"}, False),
        # The terminal edition has no live view: a window, unless the user's
        # settings.json sets headless itself.
        ("terminal", {}, False),
        ("terminal", {"max_fps": 20}, False),
        ("terminal", {"headless": True}, True),
        ("terminal", {"headless": "yes"}, True),
        ("terminal", {"headless": False}, False),
        ("terminal", {"headless": "maybe"}, False),  # unusable: not a choice
    ],
)
def test_the_terminal_edition_opens_a_browser_window(
    monkeypatch, tmp_path, edition_name, stored, headless
):
    from app import config as app_config
    from app import edition
    from app.mini_browser import config as mb_config

    settings_file = tmp_path / "settings.json"
    settings_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(app_config, "SETTINGS_CONFIG_PATH", settings_file)
    monkeypatch.setattr(
        app_config, "get_settings", lambda reload=False: {"mini_browser": stored}
    )
    monkeypatch.setenv(edition.ENV_VAR, edition_name)
    assert mb_config.load_settings().headless is headless


def test_shipped_defaults_do_not_count_as_a_headless_choice(monkeypatch, tmp_path):
    """Without a settings.json, app.config falls back to its defaults (which
    say headless): in the terminal edition that is no choice of the user's."""
    from app import config as app_config
    from app import edition
    from app.mini_browser import config as mb_config

    monkeypatch.setattr(app_config, "SETTINGS_CONFIG_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(
        app_config,
        "get_settings",
        lambda reload=False: app_config._get_default_settings(),
    )
    monkeypatch.setenv(edition.ENV_VAR, "terminal")
    assert mb_config.load_settings().headless is False
    monkeypatch.setenv(edition.ENV_VAR, "browser")
    assert mb_config.load_settings().headless is True
    # A broken edition value never stops the browser from loading its settings.
    monkeypatch.setenv(edition.ENV_VAR, "cli")
    assert mb_config.load_settings().headless is True


@pytest.mark.parametrize(
    "registered, reason, usable",
    [
        (True, None, True),
        (True, "MINI_BROWSER_CHROMIUM_MISSING", False),
        (True, "MINI_BROWSER_PLAYWRIGHT_MISSING", False),
        (True, "MINI_BROWSER_LAUNCH_FAILED", False),  # e.g. Docker, no libraries
        (False, None, False),  # an upgraded install without the actions
    ],
)
def test_the_browser_is_usable_only_when_registered_and_launchable(
    monkeypatch, registered, reason, usable
):
    from app.action.action_set import action_set_manager
    from app.agent_base import AgentBase

    sets = {"core": "Essentials"}
    if registered:
        sets["mini_browser"] = "Mini Browser"
    monkeypatch.setattr(action_set_manager, "list_all_sets", lambda: sets)
    _install_fake_module(
        monkeypatch, "app.mini_browser.lifecycle", unavailable_reason=lambda: reason
    )
    assert AgentBase._mini_browser_usable() is usable


def test_availability_check_tolerates_an_older_or_broken_lifecycle(monkeypatch):
    from app.action.action_set import action_set_manager
    from app.agent_base import AgentBase

    monkeypatch.setattr(
        action_set_manager, "list_all_sets", lambda: {"mini_browser": "x"}
    )
    # Without unavailable_reason (nothing known to be wrong): usable.
    _install_fake_module(monkeypatch, "app.mini_browser.lifecycle")
    assert AgentBase._mini_browser_usable() is True

    def boom():
        raise RuntimeError("lifecycle broken")

    _install_fake_module(
        monkeypatch, "app.mini_browser.lifecycle", unavailable_reason=boom
    )
    assert AgentBase._mini_browser_usable() is False


def _rendered_action_prompt():
    from agent_core.core.prompts.action import SELECT_ACTION_INSTRUCTIONS

    return SELECT_ACTION_INSTRUCTIONS.format(action_candidates="[]")


def test_action_prompt_rule_is_dropped_while_the_browser_is_unusable(
    bare_agent, monkeypatch
):
    """PLAT-1/PLAT-5: never steer every agent to a browser it cannot use."""
    from agent_core.core.prompts.action import MINI_BROWSER_RULE

    rendered = _rendered_action_prompt()
    _browser_usable(monkeypatch, True)
    assert bare_agent._filter_action_prompt(rendered) == rendered

    _browser_usable(monkeypatch, False)
    filtered = bare_agent._filter_action_prompt(rendered)
    assert MINI_BROWSER_RULE not in filtered
    assert "mini_browser" not in filtered and "Mini Browser" not in filtered
    # The bullet list stays intact around the gap.
    assert (
        "the user what is stopping you.\n\nSelf-Awareness Before Asking the User:"
        in filtered
    )


def test_agent_routes_its_action_prompt_through_the_filter():
    from app.agent_base import AgentBase

    source = inspect.getsource(AgentBase.__init__)
    assert "prompt_filter=self._filter_action_prompt" in source


def test_router_sends_the_filtered_prompt(monkeypatch):
    from agent_core.core.impl.action.router import ActionRouter
    from agent_core.core.prompts.action import MINI_BROWSER_RULE

    class _Context:
        def get_session_state(self, session_id=None):
            return ""

        def get_compiled_actions(self, session_id=None):
            return []

        def get_event_stream(self, session_id=None, up_to=None):
            return ""

    class _Stop(Exception):
        pass

    def run_selection(prompt_filter):
        seen = {}
        router = ActionRouter(object(), object(), _Context(), prompt_filter)
        monkeypatch.setattr(
            router, "_build_candidates_from_compiled_list", lambda *a, **k: []
        )

        async def decide(prompt, **kwargs):
            # The rule lives in the decision instructions (the end of the
            # system prompt); the user message never carries it.
            for user_part in (
                prompt,
                kwargs["static_prompt"],
                kwargs["render_prompt"](),
            ):
                assert MINI_BROWSER_RULE not in user_part
            seen.update(instructions=kwargs["instructions"])
            raise _Stop

        monkeypatch.setattr(router, "_prompt_for_decision", decide)
        with pytest.raises(_Stop):
            asyncio.run(router.select_action_in_session("q", session_id="s1"))
        return seen

    for text in run_selection(None).values():
        assert MINI_BROWSER_RULE in text

    def drop(prompt):
        return prompt.replace(MINI_BROWSER_RULE, "")

    for text in run_selection(drop).values():
        assert MINI_BROWSER_RULE not in text and "Action Set Catalog" in text

    def broken(prompt):
        raise RuntimeError("filter bug")

    for text in run_selection(broken).values():  # a failing filter is skipped
        assert MINI_BROWSER_RULE in text


# ── settings hot-reload (CFG-1) ─────────────────────────────────────────


def test_settings_reload_reaches_the_browser_when_its_section_changes(
    bare_agent, fake_lifecycle
):
    def reload_calls():
        return [c for c in fake_lifecycle.calls if c[0] == "reload_settings"]

    bare_agent._reload_mini_browser_settings(
        {"model": {"llm": "b"}, "mini_browser": {"max_fps": 12}},
        {"model": {"llm": "a"}, "mini_browser": {"max_fps": 12}},
    )
    assert reload_calls() == []  # another section changed
    bare_agent._reload_mini_browser_settings(
        {"mini_browser": {"max_fps": 20}}, {"mini_browser": {"max_fps": 12}}
    )
    bare_agent._reload_mini_browser_settings({"mini_browser": {"headless": False}}, {})
    bare_agent._reload_mini_browser_settings({}, {"mini_browser": {"headless": False}})
    assert reload_calls() == [("reload_settings", (), {})] * 3


def test_settings_reload_never_reaches_the_agent_on_failure(bare_agent, monkeypatch):
    def boom():
        raise RuntimeError("host gone")

    _install_fake_module(
        monkeypatch, "app.mini_browser.lifecycle", reload_settings=boom
    )
    bare_agent._reload_mini_browser_settings({"mini_browser": {"a": 1}}, {})  # no raise


def test_config_watcher_registers_the_mini_browser_reload(bare_agent, monkeypatch):
    import app.agent_base as agent_base_module

    registered = []
    fake_settings = types.SimpleNamespace(
        initialize=lambda path: None,
        register_reload_callback=registered.append,
        reload=lambda: None,
    )
    fake_watcher = types.SimpleNamespace(
        register=lambda *a, **k: None, start=lambda loop: None
    )
    monkeypatch.setattr(agent_base_module, "settings_manager", fake_settings)
    monkeypatch.setattr(agent_base_module, "config_watcher", fake_watcher)
    asyncio.run(bare_agent._initialize_config_watcher())
    assert bare_agent._reload_mini_browser_settings in registered


# ── full /reset (PLAT-3) ────────────────────────────────────────────────


def test_full_reset_keeps_surviving_sessions_in_their_own_streams(
    tmp_path, monkeypatch, fake_lifecycle
):
    """After /reset an Agent App's unfinished build keeps its own (emptied)
    stream instead of falling back to main's, and stays persisted. The app
    sessions that are chats like any other go with them."""
    import app.usage.session_storage as storage_module
    from agent_core.core.impl.event_stream.manager import EventStreamManager
    from agent_core.core.impl.session.manager import SessionManager
    from agent_core.core.session import SessionType
    from agent_core.core.state import StateSession
    from app.agent_base import AgentBase
    from app.usage.session_storage import SessionStorage

    surviving = "agentapp_p1"

    storage = SessionStorage(db_path=str(tmp_path / "sessions.db"))
    monkeypatch.setattr(storage_module, "get_session_storage", lambda: storage)
    streams = EventStreamManager(llm=None)

    def persist(session):
        storage.persist_session(session)
        if streams.has_stream(session.id):
            storage.persist_event_stream(
                session.id, streams.get_stream_by_id(session.id)
            )

    manager = SessionManager(
        streams,
        workspace_root=tmp_path / "workspace",
        on_stream_create=lambda sid, workspace: streams.create_stream(sid, workspace),
        on_stream_remove=streams.remove_stream,
        on_session_persist=persist,
        on_session_delete=storage.remove_session,
    )
    try:
        manager.ensure_main()
        manager.create_session(
            session_type=SessionType.AGENT_APP,
            title="App",
            session_id="agentapp_p1",
            agent_app_project_id="p1",
        ).agent_app_framework_pending = True
        in_app = manager.create_session(
            session_type=SessionType.AGENT_APP, title="a1", agent_app_framework_key="k"
        )
        chat = manager.create_session(session_type=SessionType.CHAT, title="c1")
        streams.log(kind="user message", message="APP-BEFORE", task_id=surviving)
        streams.log(kind="user message", message="MAIN-BEFORE", task_id="main")

        agent = AgentBase.__new__(AgentBase)
        agent.message_outcomes = MessageOutcomes()
        agent.session_manager = manager
        agent.event_stream_manager = streams
        _no_background_tasks(agent)
        null = types.SimpleNamespace(clear_all=lambda: None, reset=lambda: None)
        agent.trigger_store = agent.activity_log = agent.state_manager = null

        async def cancel_sessions(ids):
            return None

        async def noop():
            return None

        agent.trigger_service = types.SimpleNamespace(cancel_sessions=cancel_sessions)
        agent._reset_agent_file_system = noop
        agent._clear_usage_data = noop

        asyncio.run(agent.reset_agent_state(None))

        assert manager.get(chat.id) is None
        assert manager.get(in_app.id) is None
        assert manager.get(surviving) is not None
        assert streams.has_stream(surviving)
        assert "APP-BEFORE" not in streams.snapshot_by_id(surviving)  # cleared
        streams.log(kind="user message", message="APP-AFTER", task_id=surviving)
        assert "APP-AFTER" in streams.snapshot_by_id(surviving)
        assert "APP-AFTER" not in streams.snapshot_main()
        persisted = {row["session_id"] for row in storage.get_all_sessions()}
        assert {"main", surviving} <= persisted
    finally:
        for session_id in list(manager.sessions):
            StateSession.end(session_id)


# ── browser_agent sub-agent ─────────────────────────────────────────────


def test_browser_agent_is_registered_with_existing_actions(registry):
    from app.subagent import SUB_TASK_END_ACTION, get_subagent_definition

    definition = get_subagent_definition("browser_agent")
    actions = set(definition.actions)
    assert SUB_TASK_END_ACTION in actions
    assert "mini_browser_login" not in actions, "sub-agents never use the vault"
    assert set(ACTION_OPS) - {"mini_browser_login"} <= actions
    registered = registry.list_all_actions()
    for name in actions:
        assert name in registered, f"browser_agent lists unknown action {name}"

    # The type's own prompt only: the runtime appends <actions> and the
    # reply format (SUBAGENT_DECISION_INSTRUCTIONS).
    assert "{" not in definition.system_prompt

    spawn = registry.find_action_by_name("spawn_subagent")
    assert "browser_agent" in spawn["input_schema"]["agent_type"]["enum"]
    assert "browser_agent:" in spawn["description"]


# ── a wait in the browser ends when the user writes in the chat ─────────


def test_the_session_runtime_says_when_the_user_wrote_in_the_chat():
    from agent_core.core.trigger import Trigger
    from app.triggers.runtime import SessionRuntimeManager
    from app.triggers.sources import TriggerSource

    async def scenario():
        async def react(trigger):
            pass

        runtime = SessionRuntimeManager(react=react)
        queue = runtime._ensure_queue("s1")

        async def queue_trigger(source, payload=None):
            await queue.put(
                Trigger(
                    fire_at=0,
                    priority=5,
                    next_action_description="x",
                    source=source.value,
                    payload=payload or {},
                )
            )

        # Queued work that is not the user writing: no.
        await queue_trigger(TriggerSource.RUN_CONTINUATION)
        await queue_trigger(TriggerSource.BACKGROUND_TASK)
        # A third party's message (someone else on WhatsApp): no.
        await queue_trigger(TriggerSource.USER_MESSAGE, {"is_self_message": False})
        assert runtime.has_user_message("s1") is False
        # The user, in the chat: yes; only for their session.
        await queue_trigger(TriggerSource.USER_MESSAGE, {"user_message": "skip it"})
        assert runtime.has_user_message("s1") is True
        assert runtime.has_user_message("other") is False

    asyncio.run(scenario())


def test_the_agent_hands_the_browser_its_user_message_check(monkeypatch):
    from app.agent_base import AgentBase
    from app.mini_browser import lifecycle

    registered = []
    monkeypatch.setattr(lifecycle, "set_user_message_probe", registered.append)
    runtime = types.SimpleNamespace(has_user_message=lambda session_id: True)
    # What AgentBase.__init__ does once its session runtime exists.
    AgentBase._notify_mini_browser("set_user_message_probe", runtime.has_user_message)
    assert registered == [runtime.has_user_message]


def test_the_wait_action_ends_when_the_user_writes_in_the_chat(monkeypatch):
    import time

    from app.data.action.wait import wait
    from app.internal_action_interface import InternalActionInterface

    started = time.monotonic()
    runtime = types.SimpleNamespace(
        has_user_message=lambda sid: sid == "s1" and time.monotonic() - started > 0.3
    )
    monkeypatch.setattr(InternalActionInterface, "session_runtime", runtime)
    result = wait({"seconds": 10, "_session_id": "s1"})
    assert result["status"] == "success"
    assert result["message"].startswith("The user sent a message in the chat")
    assert time.monotonic() - started < 3
    # A message to another session: it waits the full time.
    started = time.monotonic()
    result = wait({"seconds": 0.5, "_session_id": "s2"})
    assert result == {"status": "success", "waited_seconds": 0.5}
    assert time.monotonic() - started >= 0.5
