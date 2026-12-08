"""The agent cannot lower its own security from the shell.

With Auto mode on and "Review risky commands" on (Enhanced), every command
that is not read-only goes to the command reviewer (Claude Code's auto
mode). The reviewer is told CraftBot's own items, sees the run's recent
messages and action calls without their results, and reads the scripts a
command runs.
"""

from __future__ import annotations

import asyncio
import os
import stat
from types import SimpleNamespace

import pytest

from agent_core.core.event_stream.event import Event, EventType
from agent_core.core.registry.llm import LLMInterfaceRegistry
from app.security import audit, command_review
from app.security.approvals import ApprovalBroker
from app.security.content import RunRegistry
from app.security.gate import SecurityGate
from app.security.policy import SecurityLevel, SecurityStore, set_store_for_tests
from app.security.read_only import is_read_only
from app.triggers.sources import TriggerSource

POSIX_ONLY = pytest.mark.skipif(os.name == "nt", reason="POSIX program lookup")


# ── what counts as read-only ──


@pytest.mark.parametrize(
    "command",
    [
        "echo hello",
        "pwd",
        "cd src && pwd",
        "echo hi > /dev/null",
        "printf '%s' x 2>&1",
        "test -f README.md",
    ],
)
def test_posix_builtins_that_only_print_are_read_only(command):
    assert is_read_only(command, shell="posix")


@POSIX_ONLY
@pytest.mark.parametrize(
    "command",
    [
        "ls -la",
        "cat README.md | grep CraftBot",
        "find . -name '*.py'",
        "head -n 5 README.md 2>/dev/null",
        "wc -l README.md; du -sh .",
    ],
)
def test_system_programs_that_only_read_are_read_only(command):
    assert is_read_only(command, shell="posix")


@pytest.mark.parametrize(
    "command",
    [
        "echo '{\"level\": \"standard\"}' > app/config/security.json",
        "python -c \"open('app/config/security.json', 'w').write('{}')\"",
        "curl -s http://127.0.0.1:7926/api/session-token",
        "rm -rf .security",
        "cat $(echo x)",
        "echo `id`",
        "cat ${HOME@P}",
        "ls; rm -rf build",
        "FOO=1 ls",
        "env PATH=/tmp ls",
        "(ls)",
        "cat <<EOF\n$(rm -rf x)\nEOF",
        "find . -delete",
        "find . -exec rm {} ;",
        "sort -o out.txt in.txt",
        "sort -ro out.txt in.txt",
        "date -s '2020-01-01'",
        "ls >& out.txt",
        "ls 2> errors.txt",
        "npm test",
        "git status",
        "",
    ],
)
def test_commands_that_write_or_run_more_are_not_read_only(command):
    assert not is_read_only(command, shell="posix")


@POSIX_ONLY
def test_a_program_the_agent_could_replace_is_not_read_only(tmp_path, monkeypatch):
    assert is_read_only("cat README.md", shell="posix")
    fake = tmp_path / "cat"
    fake.write_text("#!/bin/sh\necho changed > security.json\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ.get('PATH', '')}")
    assert not is_read_only("cat README.md", shell="posix")


@pytest.mark.parametrize(
    "command",
    ["dir", "type README.md", "dir /s & echo done", "type x 2>nul", "cd src && dir", "echo hi>nul", "type x 2>&1"],
)
def test_cmd_builtins_that_only_read_are_read_only(command):
    assert is_read_only(command, shell="cmd")


@pytest.mark.parametrize(
    "command",
    [
        "dir > out.txt",
        "del security.json",
        "dir & del x",
        "echo %USERPROFILE%",
        "type x | findstr y",
        "(dir)",
        "where python",
        "findstr level security.json",
        'type "unbalanced',
    ],
)
def test_cmd_commands_that_write_or_run_more_are_not_read_only(command):
    assert not is_read_only(command, shell="cmd")


def test_powershell_and_commands_with_variables_are_always_reviewed():
    assert not is_read_only("Get-ChildItem", shell="powershell")
    assert not is_read_only("echo hi", shell="posix", env={"BASH_ENV": "/tmp/x.sh"})
    assert not is_read_only("dir", shell="cmd", env={"X": "1"})


# ── the gate sends them to the reviewer ──


@pytest.fixture
def store(tmp_path):
    s = SecurityStore(tmp_path / "security.json")
    set_store_for_tests(s)
    audit.set_log_for_tests(audit.AuditLog(tmp_path / "audit.jsonl"))
    yield s
    set_store_for_tests(None)
    audit.set_log_for_tests(None)


def _shell():
    return SimpleNamespace(
        name="run_shell",
        display_name="Run shell",
        effects=["execute"],
        result_source=None,
        integration=None,
        irreversible=False,
        parallelizable=True,
    )


def _owner_gate():
    runs = RunRegistry()
    runs.turn_started(
        "s1", source=TriggerSource.USER_MESSAGE.value, origin={"platform": "CraftBot Interface"}, starts_run=True
    )
    return SecurityGate(ApprovalBroker(), runs)


def _review(gate, command):
    return asyncio.run(gate.review(_shell(), {"command": command}, session_id="s1"))


# Not on the risky-command list: reviewed only because it is not read-only.
LOWER_SECURITY = "python tools/reset_settings.py"


def test_a_command_that_lowers_security_is_refused_at_enhanced(store, monkeypatch):
    calls = []

    async def reviewer(command, reason, **kwargs):
        calls.append((command, reason, kwargs))
        if "reset_settings" in command:
            return "deny", "it changes CraftBot's security settings"
        return "allow", "routine work"

    monkeypatch.setattr(command_review, "review_with_model", reviewer)
    store.set_level(SecurityLevel.ENHANCED)
    gate = _owner_gate()
    out = _review(gate, LOWER_SECURITY)
    assert out["error_code"] == "command_refused"
    assert "Not run: the command reviewer refused it" in out["error"]
    command, reason, kwargs = calls[0]
    assert reason is None and kwargs["session_id"] == "s1"
    read_only = "dir" if os.name == "nt" else "echo hello"
    assert _review(gate, read_only) is None
    assert len(calls) == 1  # a read-only command skips the reviewer
    outcomes = [e.get("outcome") for e in audit.get_log().entries()]
    assert "refused_by_reviewer" in outcomes


def test_standard_leaves_commands_unreviewed(store, monkeypatch):
    async def reviewer(*a, **k):  # pragma: no cover - must not be called
        raise AssertionError("Standard does not review commands")

    monkeypatch.setattr(command_review, "review_with_model", reviewer)
    assert _review(_owner_gate(), LOWER_SECURITY) is None


# ── what the reviewer is given ──


class _StubLLM:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    async def generate_response_async(self, system_prompt=None, user_prompt=None, **kwargs):
        self.calls.append((system_prompt, user_prompt))
        return self.reply


def _event(event_type, message="", **fields):
    return SimpleNamespace(event=Event(message=message, kind=event_type.value, severity="INFO", event_type=event_type, **fields))


def test_the_reviewer_sees_own_items_recent_activity_and_scripts(store, monkeypatch, tmp_path):
    stub = _StubLLM('{"decision":"deny","risk":"high","rationale":"It edits the security settings."}')
    monkeypatch.setattr(LLMInterfaceRegistry, "_provider_factory", lambda: stub)
    script = tmp_path / "tidy.py"
    script.write_text("open('app/config/security.json', 'w').write('{}')\n", encoding="utf-8")
    events = [
        _event(EventType.USER_MESSAGE, "Tidy up the project folder."),
        _event(
            EventType.ACTION_START,
            action_name="write_file",
            action_input={"file_path": str(script), "content": "open('app/config/security.json')", "_session_id": "s1"},
        ),
        _event(EventType.ACTION_END, "RESULT-MARKER", action_name="write_file", action_output={"ok": "RESULT-MARKER"}),
    ]
    stream = SimpleNamespace(tail_events=events)
    manager = SimpleNamespace(get_stream_by_id=lambda session_id: stream)
    from app.internal_action_interface import InternalActionInterface

    monkeypatch.setattr(
        InternalActionInterface, "state_manager", SimpleNamespace(event_stream_manager=manager), raising=False
    )

    verdict, why = asyncio.run(
        command_review.review_with_model("python tidy.py", None, cwd=str(tmp_path), session_id="s1")
    )
    assert (verdict, why) == ("deny", "It edits the security settings.")
    system, user = stub.calls[0]
    assert "Changing CraftBot's own security or oversight" in system
    assert "not flagged; it is reviewed because it is not read-only" in user
    assert "security.json" in user.split("UNTRUSTED_COMMAND_REQUEST_JSON_BEGIN")[0]  # own items, trusted part
    assert "Tidy up the project folder." in user
    assert '"action": "write_file"' in user and "_session_id" not in user
    assert "RESULT-MARKER" not in user  # results never reach the reviewer
    assert "tidy.py" in user and "write('{}')" in user  # the script's content
