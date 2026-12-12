"""Coding worker wiring: its definition, tools, platform-specific shell and the
spawn_subagent surface that isolates parallel writers.

Its runtime behaviour, worktree isolation included, is pinned with every
other type in test_subagent_runtime.py.
"""

import platform
import runpy
from pathlib import Path
from unittest.mock import Mock

import pytest

from agent_core import load_actions_from_directories, registry_instance
from app.subagent import get_subagent_definition, list_subagent_names

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def registry():
    load_actions_from_directories(
        base_dir=str(REPO_ROOT), paths_to_scan=["app/data/action"]
    )
    return registry_instance


def test_definition_is_discovered_with_resolvable_tools(registry):
    definition = get_subagent_definition("coding_agent")
    for name in definition.actions:
        assert registry.find_action_by_name(name) is not None, name
    assert definition.actions.count("sub_task_end") == 1
    assert {
        "find_files",
        "grep_files",
        "read_file",
        "write_file",
        "stream_edit",
        "run_shell",
    } <= set(definition.actions)
    assert not {"spawn_subagent", "send_message", "add_action_sets", "use_skill"} & set(
        definition.actions
    )
    # The type's own prompt only: the runtime appends <actions> and the format.
    assert "{" not in definition.system_prompt
    spawn = registry.find_action_by_name("spawn_subagent")
    assert "coding_agent" in spawn["input_schema"]["agent_type"]["enum"]
    assert definition.description in spawn["description"]
    assert spawn["parallelizable"] is True


def test_only_coding_agent_claims_code_work(registry):
    """The spawning agent routes by the type descriptions: one owner for code."""
    claims = [
        name
        for name in list_subagent_names()
        if "code" in get_subagent_definition(name).description.lower()
    ]
    assert claims == ["coding_agent"]


def test_spawn_subagent_picks_the_parallel_writer_method_by_the_work(registry):
    spawn = registry.find_action_by_name("spawn_subagent")
    schema = spawn["input_schema"]
    assert schema["isolation"]["enum"] == ["worktree"]
    assert schema["isolation"]["required"] is False
    assert schema["repository"]["required"] is False
    # Every session sees this text. Parts that own their files work in place in
    # any folder; parts that must change the same files get worktrees in a git
    # repository and run one after another anywhere else.
    text = spawn["description"]
    assert "Parts that can each own their files, in any folder" in text
    assert "name in each query the files it owns" in text
    assert "Parts that must change the same files, in a git repository" in text
    assert "isolation='worktree'" in text
    assert "Parts that must change the same files anywhere else" in text
    assert "run them one after another" in text


@pytest.mark.parametrize("system", ["Windows", "Linux", "Darwin"])
def test_definition_only_offers_powershell_on_windows(monkeypatch, system):
    register = Mock()
    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr("app.subagent.registry.register_subagent", register)
    runpy.run_path(str(REPO_ROOT / "app/subagent/definitions/coding_agent.py"))
    register.assert_called_once()
    actions = register.call_args.kwargs["actions"]
    assert "run_shell" in actions
    assert ("run_powershell" in actions) == (system == "Windows")
