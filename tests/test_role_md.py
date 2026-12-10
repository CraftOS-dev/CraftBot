# -*- coding: utf-8 -*-
"""ROLE.md: the agent's role, in its own system prompt block after SOUL.md.

These tests pin:

* the role block follows the soul block and carries ROLE.md as written;
* a ROLE.md over the limit is cut at a line break, ends with a note naming
  the file, and is logged once rather than on every prompt;
* no ROLE.md (or an empty one) adds no block;
* the shipped default is a short generic role, seeded like SOUL.md;
* Settings → General → Advanced can read, save and restore ROLE.md.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.config
from agent_core.core.impl.context import engine as engine_module
from agent_core.core.impl.context.engine import ROLE_MD_MAX_CHARS, ContextEngine

ONLY_SOUL_AND_ROLE = {
    "agent_info": False,
    "role_info": False,
    "user_profile": False,
    "soul": True,
    "role": True,
    "language_instruction": False,
    "policy": False,
    "environment": False,
    "file_system": False,
    "capability_catalog": False,
}


@pytest.fixture
def agent_fs(monkeypatch, tmp_path):
    folder = tmp_path / "agent_file_system"
    folder.mkdir()
    monkeypatch.setattr(app.config, "AGENT_FILE_SYSTEM_PATH", folder)
    return folder


@pytest.fixture
def warnings(monkeypatch):
    logged: list = []
    monkeypatch.setattr(
        engine_module,
        "logger",
        SimpleNamespace(warning=logged.append, info=lambda *a, **k: None),
    )
    return logged


def _system_prompt(engine: ContextEngine) -> str:
    system, _ = engine.make_prompt(
        system_flags=ONLY_SOUL_AND_ROLE,
        user_flags={"query": False, "expected_output": False},
    )
    return system


def test_the_role_block_follows_the_soul(agent_fs):
    (agent_fs / "SOUL.md").write_text("# Soul\nWarm and direct.", encoding="utf-8")
    (agent_fs / "ROLE.md").write_text("# Role\nRuns the books.", encoding="utf-8")

    system = _system_prompt(ContextEngine(state_manager=None))

    assert system.index("</agent_soul>") < system.index("<agent_role>")
    role = system[system.index("<agent_role>") : system.index("</agent_role>")]
    assert "# Role\nRuns the books." in role
    assert "truncated" not in role


def test_a_long_role_is_cut_with_a_note_and_logged_once(agent_fs, warnings):
    line = "x" * 99 + "\n"
    content = line * (ROLE_MD_MAX_CHARS // len(line) + 50)
    (agent_fs / "ROLE.md").write_text(content, encoding="utf-8")
    total = len(content.strip())
    engine = ContextEngine(state_manager=None)

    block = engine.create_system_role()
    engine.create_system_role()

    body = block[block.index("\n\n") + 2 : block.index("</agent_role>")]
    kept, note = body.rstrip().rsplit("\n\n", 1)
    assert len(kept) <= ROLE_MD_MAX_CHARS
    assert kept.endswith("x" * 99)
    assert note == (
        f"[ROLE.md truncated: the first {len(kept):,} of {total:,} characters "
        f"are shown. Read {agent_fs / 'ROLE.md'} for the rest.]"
    )
    assert len(warnings) == 1
    assert "ROLE.md" in warnings[0] and f"{total:,}" in warnings[0]


def test_a_role_at_the_limit_is_kept_whole(agent_fs, warnings):
    content = "y" * ROLE_MD_MAX_CHARS
    (agent_fs / "ROLE.md").write_text(content, encoding="utf-8")

    block = ContextEngine(state_manager=None).create_system_role()

    assert content in block
    assert "truncated" not in block
    assert warnings == []


@pytest.mark.parametrize("content", [None, "", "  \n"])
def test_no_role_adds_no_block(agent_fs, content):
    if content is not None:
        (agent_fs / "ROLE.md").write_text(content, encoding="utf-8")

    assert ContextEngine(state_manager=None).create_system_role() == ""


def test_the_default_role_is_short_and_seeded():
    from app import state_sync

    template = app.config.AGENT_FILE_SYSTEM_TEMPLATE_PATH / "ROLE.md"
    text = template.read_text(encoding="utf-8")
    assert "helpful assistant" in text and "computer-based task" in text
    assert len(text) < 200
    assert "ROLE.md" in state_sync.SEEDED_AGENT_FILES


def test_settings_reads_saves_and_restores_the_role(monkeypatch, tmp_path):
    from app.ui_layer.settings import general_settings

    monkeypatch.setattr(general_settings, "AGENT_FILE_SYSTEM_PATH", tmp_path)

    read = general_settings.read_agent_file("ROLE.md")
    assert read["success"] and "helpful assistant" in read["content"]

    assert general_settings.write_agent_file("ROLE.md", "# Role\nCustom")["success"]
    assert general_settings.read_agent_file("ROLE.md")["content"] == "# Role\nCustom"

    restored = general_settings.restore_agent_file("ROLE.md")
    assert restored["success"] and "helpful assistant" in restored["content"]
