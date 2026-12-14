# -*- coding: utf-8 -*-
"""What an Agent App command hands back, as it enters the agent's context.

An action's result goes into the event stream whole. A command whose output
is one JSON document (every A2App operation) used to come back twice: the
text in ``stdout`` and the same document decoded in ``data``. It now comes
back once, decoded; text output stays text.
"""

from __future__ import annotations

import asyncio
import json

from app.agent_app import framework, framework_commands
from app.agent_app.framework_cli import CLIResult


def _run(monkeypatch, tmp_path, stdout, code=0):
    class FakeCLI:
        package_dir = tmp_path
        home = tmp_path

        async def run(self, surface, args, **_):
            return CLIResult(code, stdout, "")

    monkeypatch.setattr(framework, "configured_cli", lambda: FakeCLI())
    return asyncio.run(
        framework_commands.command("a2app", [str(tmp_path), "items", "items.list"])
    )


def test_a_json_answer_comes_back_once_decoded(monkeypatch, tmp_path):
    answer = {
        "a2app": True,
        "ok": True,
        "operation": "items.list",
        "result": {"items": []},
    }
    result = _run(monkeypatch, tmp_path, json.dumps(answer, indent=2) + "\n")

    assert result["data"] == answer
    assert "stdout" not in result
    assert result["status"] == "success" and result["exit_code"] == 0


def test_a_text_screen_stays_text(monkeypatch, tmp_path):
    screen = "items: add, list\n\n  HERE\n  items.add  Add an item.\n"
    result = _run(monkeypatch, tmp_path, screen)

    assert result["stdout"] == screen
    assert result["data"] is None


def test_a_refusal_keeps_its_answer(monkeypatch, tmp_path):
    refusal = {"a2app": True, "ok": False, "code": "not_here"}
    result = _run(monkeypatch, tmp_path, json.dumps(refusal), code=1)

    assert result["status"] == "error" and result["data"] == refusal
    assert "stdout" not in result
