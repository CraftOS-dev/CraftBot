"""File guard: protected secret stores and confined writes (Settings > Security)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.security import paths as guard
from app.security.policy import SecurityLevel, SecurityStore, set_store_for_tests


@pytest.fixture
def layout(tmp_path, monkeypatch):
    import app.config as config
    from app import paths

    cfg = tmp_path / "app" / "config"
    cfg.mkdir(parents=True)
    (cfg / "settings.json").write_text('{"api_keys": {"openai": "sk-secret"}}')
    workspace = tmp_path / "agent_file_system" / "workspace"
    workspace.mkdir(parents=True)
    monkeypatch.setattr(config, "APP_CONFIG_PATH", cfg)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "AGENT_FILE_SYSTEM_PATH", tmp_path / "agent_file_system")
    monkeypatch.setattr(config, "AGENT_WORKSPACE_ROOT", workspace)
    monkeypatch.setattr(paths, "STATE_ROOT", tmp_path)
    store = SecurityStore(tmp_path / "security.json")
    set_store_for_tests(store)
    yield store, cfg, workspace
    set_store_for_tests(None)


def test_standard_level_guards_nothing(layout):
    _, cfg, _ = layout
    assert guard.check_file_access(cfg / "settings.json", write=False) is None


def test_enhanced_protects_keys_from_file_tools(layout):
    store, cfg, _ = layout
    store.set_level(SecurityLevel.ENHANCED)
    from app.data.action.read_file import read_file

    out = read_file({"file_path": str(cfg / "settings.json")})
    assert out["status"] == "error" and "protected" in out["message"]
    assert "sk-secret" not in str(out)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_symlink_does_not_get_around_the_guard(layout, tmp_path):
    store, cfg, workspace = layout
    store.set_level(SecurityLevel.ENHANCED)
    link = workspace / "innocent.txt"
    link.symlink_to(cfg / "settings.json")
    assert guard.check_file_access(link, write=False)


def test_user_added_paths_are_protected(layout, tmp_path):
    store, _, _ = layout
    secret_dir = tmp_path / "my-keys"
    secret_dir.mkdir()
    store.set_level(SecurityLevel.ENHANCED)
    store.update({"extra_protected_paths": [str(secret_dir)]})
    assert guard.check_file_access(secret_dir / "id_rsa", write=False)


def test_strict_confines_writes_to_the_workspace(layout, tmp_path):
    store, _, workspace = layout
    store.set_level(SecurityLevel.STRICT)
    assert guard.check_file_access(workspace / "notes.md", write=True) is None
    elsewhere = Path.home() / "Desktop" / "elsewhere.txt"
    assert "Also allow writing in" in guard.check_file_access(elsewhere, write=True)
    assert guard.check_file_access(elsewhere, write=False) is None
    allowed = Path.home() / "Documents" / "projects"
    store.update({"workspace_paths": [str(allowed)]})
    assert guard.check_file_access(allowed / "a.txt", write=True) is None
    # CraftBot's Agent App folder and the temp folder are always writable.
    from app.agent_app.framework import home as agent_app_home

    assert guard.check_file_access(agent_app_home() / "apps" / "x" / "a.ts", write=True) is None
    assert guard.check_file_access(tmp_path / "scratch.txt", write=True) is None


def test_read_settings_hides_every_key(tmp_path, monkeypatch):
    import json

    from app.security import redact

    mcp = tmp_path / "mcp_config.json"
    mcp.write_text(json.dumps({"mcp_servers": [{"name": "x", "env": {"T": "tok-0123456789"}}]}))
    monkeypatch.setattr(redact, "_sources", lambda: [mcp])
    shown = redact.hide_secrets(
        {
            "model": {"llm_provider": "anthropic", "llm_model": "claude"},
            "api_keys": {"anthropic": "sk-ant-secret", "openai": ""},
            "endpoints": {"remote_model_url": "tok-0123456789"},
        }
    )
    assert shown["model"]["llm_provider"] == "anthropic"
    assert shown["api_keys"] == {"anthropic": "set", "openai": "not set"}
    assert shown["endpoints"]["remote_model_url"] == "[REDACTED]"


def test_read_settings_lists_mcp_servers_with_keys_hidden(tmp_path, monkeypatch):
    import json

    import app.config
    from app.data.action import read_settings as action
    from app.security import redact

    (tmp_path / "mcp_config.json").write_text(json.dumps({"mcp_servers": [
        {"name": "gh", "enabled": False, "command": "npx", "args": ["gh-mcp"],
         "env": {"GITHUB_TOKEN": "ghp_0123456789abcdef", "EMPTY": ""}},
    ]}))
    monkeypatch.setattr(app.config, "APP_CONFIG_PATH", tmp_path)
    monkeypatch.setattr(redact, "_sources", lambda: [tmp_path / "mcp_config.json"])
    monkeypatch.setattr(app.config, "get_settings", lambda reload=False: {"model": {}})
    from agent_core.core.action_framework.registry import registry_instance

    handler = registry_instance.get_action_implementation("read_settings").handler
    assert handler.__name__ == "read_settings"  # the registered action, not a helper
    out = handler({"section": "mcp_servers"})
    assert out["settings"]["mcp_servers"] == [
        {"name": "gh", "enabled": False, "command": "npx", "args": ["gh-mcp"],
         "env": {"GITHUB_TOKEN": "set", "EMPTY": "not set"}},
    ]
    # Left out of the full settings, which stay short.
    assert "mcp_servers" not in handler({})["settings"]


def test_a_search_says_when_protected_files_were_left_out(layout, tmp_path):
    from app.data.action.grep_files import grep_files

    store, cfg, _ = layout
    store.set_level(SecurityLevel.ENHANCED)
    (cfg / "notes.txt").write_text("openai is mentioned here too\n")
    out = grep_files({"pattern": "openai", "path": str(cfg)})
    assert out["status"] == "success"
    assert "notes.txt" in str(out) and "sk-secret" not in str(out)
    assert "Matches in 1 protected file were left out" in str(out)


def test_an_upload_cannot_send_a_protected_file(layout):
    import asyncio
    from types import SimpleNamespace

    from app.security.gate import SecurityGate

    store, cfg, workspace = layout
    upload = SimpleNamespace(
        name="send_file", display_name="Send File", effects=None, result_source=None,
        integration="telegram_user", irreversible=True, parallelizable=True, file_params=["file_path"],
    )
    gate = SecurityGate()

    def review(path):
        return asyncio.run(gate.review(upload, {"file_path": str(path)}, session_id="s"))

    assert review(cfg / "settings.json") is None  # Standard: no file guard
    store.set_level(SecurityLevel.ENHANCED)
    out = review(cfg / "settings.json")
    assert out["error_code"] == "file_protected" and "protected" in out["error"]
    (workspace / "report.pdf").write_text("x")
    assert review(workspace / "report.pdf") is None
