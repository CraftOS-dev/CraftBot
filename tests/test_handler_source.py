# -*- coding: utf-8 -*-
"""An action runs its own code, also after its file changed on disk.

The action runtime reads a handler's source from its file. The file can
change under a running CraftBot (an update, a branch switch), and the line
the handler was loaded from can then belong to another action.
"""

import importlib.util
import os

import pytest

from agent_core.core.action_framework import registry

BEFORE = """\
def decorate(function):
    return function


@decorate
def archive_chat(input_data):
    return "archived"


@decorate
async def delete_chat(input_data):
    return "deleted"
"""
# Lines were added above, and one function has a new body.
AFTER = BEFORE.replace("@decorate\n", "@decorate\n@decorate\n@decorate\n").replace(
    '"deleted"', '"deleted now"'
)


@pytest.fixture
def loaded(tmp_path):
    path = tmp_path / "chat_actions.py"
    path.write_text(BEFORE, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("chat_actions_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, path


def _change(path, text):
    path.write_text(text, encoding="utf-8")
    later = os.stat(path).st_mtime_ns + 2_000_000_000
    os.utime(path, ns=(later, later))


def test_a_changed_file_never_gives_another_actions_code(loaded):
    module, path = loaded
    archive, delete = module.archive_chat, module.delete_chat
    assert registry._handler_source(archive).startswith("def archive_chat(")
    assert registry._handler_source(delete).startswith("async def delete_chat(")
    _change(path, AFTER)
    assert registry._handler_source(archive).rstrip().endswith('return "archived"')
    assert registry._handler_source(delete).rstrip().endswith('return "deleted now"')


def test_the_source_has_no_decorator_and_is_cached(loaded, monkeypatch):
    module, _ = loaded
    source = registry._handler_source(module.archive_chat)
    assert "decorate" not in source
    monkeypatch.setattr(registry, "_functions_in", None)
    assert registry._handler_source(module.archive_chat) is source


def test_a_file_that_does_not_parse_is_read_as_before(loaded):
    module, path = loaded
    _change(path, BEFORE + "\ndef broken(:\n")
    assert registry._handler_source(module.archive_chat).startswith("def archive_chat(")
