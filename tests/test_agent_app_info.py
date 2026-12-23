"""What an Agent App's panel shows about it (framework_app_info.py)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.agent_app import framework, framework_app_info as info
from app.agent_app.framework_store import HostStore


def _write(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        value if isinstance(value, str) else json.dumps(value), encoding="utf-8"
    )


@pytest.fixture
def app(tmp_path):
    root = tmp_path / "notes"
    _write(
        root,
        "manifest.json",
        {
            "modules": [
                {"name": "notes", "summary": "write and find notes"},
                {"name": "empty", "summary": "nothing yet"},
            ],
            "capabilities": {
                "integrations": ["github"],
                "tag_note": {"description": "Suggest tags"},
            },
            "modificationLock": True,
        },
    )
    _write(
        root,
        "operations.json",
        {
            "operations": [
                {
                    "name": "notes.list",
                    "module": "notes",
                    "readOnly": True,
                    "description": "List",
                    "params": {"limit": {"type": "number"}},
                },
                {
                    "name": "notes.update",
                    "module": "notes",
                    "params": {"id": {"required": True, "description": "Which one"}},
                },
                {"name": "notes.publish", "module": "notes", "params": {}},
                {
                    "name": "notes.clear",
                    "module": "notes",
                    "destructive": True,
                    "description": "Delete all",
                },
                {"name": "ping", "readOnly": True, "description": "Say hello"},
            ]
        },
    )
    _write(
        root,
        "AGENT_APP.md",
        "# Notes\n\n"
        "- `notes.list` *(read-only)*: List notes, newest first. Params: `limit`.\n"
        "- `notes.publish` \u2014 Publish a note. [Proposal: the owner approves it]. Params: none.\n",
    )
    _write(
        root,
        "events.json",
        {
            "events": [
                {
                    "name": "a",
                    "capability": "summarize",
                    "description": "Summarize a note",
                },
                {"name": "b", "capability": "bare"},
                {"name": "c"},
            ]
        },
    )
    return root


def test_the_jobs_an_app_can_ask_for_come_from_its_events_and_its_manifest(app):
    assert info.jobs(str(app)) == [
        {"name": "summarize", "description": "Summarize a note"},
        {"name": "bare", "description": "bare"},
        {"name": "tag_note", "description": "Suggest tags"},
    ]
    assert info.code_locked(str(app))
    # An app that carries none of these files has none of it.
    assert info.jobs(str(app / "nowhere")) == []
    assert not info.code_locked(str(app / "nowhere"))


def test_commands_are_told_apart_by_what_they_do_and_described_by_the_manual(app):
    notes, bare = info.local_commands(str(app))
    assert (notes["name"], notes["summary"]) == ("notes", "write and find notes")
    assert [(c["name"], c["kind"], c["description"]) for c in notes["commands"]] == [
        ("notes.list", "read", "List notes, newest first."),
        ("notes.update", "change", ""),
        ("notes.publish", "propose", "Publish a note."),
        ("notes.clear", "ask", "Delete all"),
    ]
    assert notes["commands"][1]["params"] == [
        {"name": "id", "required": True, "description": "Which one"}
    ]
    assert notes["commands"][0]["params"][0]["required"] is False
    # An operation outside every module still shows; an empty module does not.
    assert (bare["name"], bare["commands"][0]["name"]) == ("", "ping")


def test_a_connected_app_is_asked_for_the_same_over_its_own_surface():
    groups = info.described_commands(
        [
            {
                "name": "crm",
                "operations": [
                    {
                        "name": "deals.move",
                        "summary": "Move a deal",
                        "signature": "deals.move --id <string> [--stage <string>]",
                    },
                    {"name": "deals.drop", "blocked": "not allowed"},
                ],
            },
            {"name": "empty", "operations": []},
        ]
    )
    assert groups == [
        {
            "name": "crm",
            "summary": "",
            "commands": [
                {
                    "name": "deals.move",
                    "description": "Move a deal",
                    "kind": "change",
                    "params": [
                        {"name": "id", "required": True, "description": "string"},
                        {"name": "stage", "required": False, "description": "string"},
                    ],
                }
            ],
        }
    ]


def test_the_safety_check_tells_passed_failed_and_unchecked_steps_apart():
    steps = info.check_steps(
        {
            "stderr": "▸ build\n✓ framework files (present and valid)\n✓ describe budget (all) — 9 level(s)\n✗ build failed\n✓ Gate: all steps passed",
            "data": {
                "failures": [{"step": "build", "message": "no main.ts"}],
                "unchecked": [{"step": "transports", "reason": "not running"}],
            },
        }
    )
    assert [(s["name"], s["state"], s["detail"]) for s in steps] == [
        ("framework files (present and valid)", "passed", ""),
        ("describe budget (all)", "passed", ""),
        ("build", "failed", "no main.ts"),
        ("transports", "unchecked", "not running"),
    ]


def test_facts_are_read_as_the_app_states_them(tmp_path):
    assert info._interface(tmp_path) is None
    _write(tmp_path, "frontend/package.json", {"dependencies": {"react": "^19.0.0"}})
    assert info._interface(tmp_path) == "React 19"
    assert (
        info._repository({"location": "github:CraftOS-dev/notes"})
        == "https://github.com/CraftOS-dev/notes"
    )
    assert info._repository({"location": "C:/somewhere"}) is None
    # MCP is named only where it is served.
    assert info._transports({"transports": ["mcp", "cli"]}, {}) == ["cli"]
    assert info._transports({}, {"transports": ["mcp"], "mcpUrl": "x"}) == ["mcp"]


def test_an_apps_purpose_is_the_first_sentence_under_its_heading():
    purpose = info._purpose(
        "# Requirements\n\n### Purpose\n\nNotes keeps notes\nfor one person. It does more.\n\n### Scope\nEverything."
    )
    assert purpose == "Notes keeps notes for one person."
    # The template names the section where the app words its heading.
    named = "## Why it exists <!-- a2app: Purpose -->\nTo find notes.\n## Purpose\nNo."
    assert info._purpose(named) == "To find notes."
    assert info._purpose("### Scope\nEverything.") == ""
    # Written without a full stop, or with another language's.
    assert info._purpose("## Purpose\nKeep notes\n\nMore") == "Keep notes"
    assert info._purpose("## Purpose\nメモを残す。探す。") == "メモを残す。"


def test_reading_about_an_app_does_not_ask_every_app_again(app, tmp_path, monkeypatch):
    from app.agent_app.framework_host import FrameworkHost

    row = {"path": str(app), "id": "a", "status": "running", "url": "http://x"}
    asked = []

    async def list_apps():
        asked.append("list")
        return {"status": "success", "data": {"apps": [row]}}

    monkeypatch.setattr(framework, "list_apps", list_apps)
    monkeypatch.setenv("A2APP_HOME", str(tmp_path / "home"))
    host = SimpleNamespace()
    host.selected = lambda *a: FrameworkHost.selected(host, *a)
    host.known = lambda *a: FrameworkHost.known(host, *a)

    # Before the first list there is nothing to go by.
    facts = asyncio.run(info.info(host, str(app), "a"))
    assert asked == ["list"]
    assert (facts["address"], facts["codeLocked"]) == ("http://x", True)

    monkeypatch.setitem(framework._last_listed, framework.home(), [row])
    assert asyncio.run(info.info(host, str(app), "a")) == facts
    assert asyncio.run(info.commands(host, str(app), "a"))[0]["name"] == "notes"
    assert asked == ["list"]
    # An app that is gone, or another at the same place, is asked for afresh.
    assert framework.last_listed(str(app), "b") is None
    row["status"] = "missing"
    assert framework.last_listed(str(app), "a") is None


@pytest.mark.parametrize("override", ["", "profile", "a/../profile"])
def test_the_app_list_is_found_again_however_the_profile_is_written(
    tmp_path, monkeypatch, override
):
    """The list is kept under the folder the CLI resolves its profile to."""
    from app.agent_app.framework_cli import AgentAppCLI

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("A2APP_HOME", override)
    cli = AgentAppCLI(tmp_path, home=framework.home())
    assert framework.home() == cli.home
    row = {"path": "p", "id": "a", "status": "running"}
    monkeypatch.setitem(framework._last_listed, cli.home, [row])
    assert framework.last_listed("p", "a") is row


# ── Bringing the adapter up to date ──────────────────────────────────────────


@pytest.fixture
def update(tmp_path, monkeypatch):
    """A host whose app is running, and what the framework was asked to do."""
    root = tmp_path / "app"
    _write(root, "manifest.json", {"adapterVersion": "0.2.0"})
    row = {"path": str(root), "id": "a", "status": "running"}
    calls = []
    fails = set()

    async def housekeeping(cli, path, app_id, operation, *args):
        calls.append(operation)
        return {"ok": True, "version": "0.2.1"}

    async def command(surface, args, **_):
        calls.append(args[1])
        bad = args[1] in fails
        return {
            "status": "error" if bad else "success",
            "stderr": "cannot write" if bad else "",
        }

    async def change_state(path, app_id, operation, **_):
        calls.append(operation)
        bad = operation in fails
        fails.discard(operation)
        return (
            {"status": "error", "message": "no answer"}
            if bad
            else {"status": "success"}
        )

    monkeypatch.setattr(info, "housekeeping", housekeeping)
    monkeypatch.setattr(info, "command", command)
    monkeypatch.setattr(framework, "change_app_state_locked", change_state)
    monkeypatch.setattr(framework, "configured_cli", lambda: SimpleNamespace())

    async def selected(path, app_id):
        return row

    async def changed():
        calls.append("changed")

    host = SimpleNamespace(
        selected=selected,
        app_key=lambda path, app_id: "k",
        changed=changed,
        store=HostStore(tmp_path / "host.sqlite3"),
        bridge=SimpleNamespace(runs={}),
    )
    return SimpleNamespace(
        host=host,
        row=row,
        calls=calls,
        fails=fails,
        run=lambda: asyncio.run(info.update_adapter(host, str(root), "a")),
    )


def test_a_running_app_restarts_on_its_new_adapter(update):
    assert update.run() == {"version": "0.2.1"}
    assert update.calls == [
        "adapter-begin",
        "adapter-sync",
        "stop",
        "start",
        "adapter-end",
        "changed",
    ]


def test_a_stopped_app_stays_stopped(update):
    update.row["status"] = "stopped"
    update.run()
    assert "start" not in update.calls and "stop" not in update.calls


def test_an_app_that_does_not_come_back_gets_its_old_adapter_back(update):
    update.fails.add("start")
    with pytest.raises(RuntimeError, match="no answer"):
        update.run()
    assert update.calls == [
        "adapter-begin",
        "adapter-sync",
        "stop",
        "start",
        "adapter-undo",
        "stop",
        "start",
    ]


def test_an_app_at_work_is_not_restarted_under_its_tasks(update):
    update.host.bridge.runs["r"] = {
        "path": update.row["path"],
        "authority": SimpleNamespace(active=True),
    }
    with pytest.raises(ValueError, match="active tasks"):
        update.run()
    assert update.calls == []


def test_the_persons_permission_survives_a_change_craftbot_itself_makes(
    update, monkeypatch
):
    from app.agent_app import framework_bridge

    prints = iter(["before", "after"])
    monkeypatch.setattr(
        framework_bridge, "capability_fingerprint", lambda path: next(prints)
    )
    update.host.store.put(
        "attachment", "k", {"capabilityFingerprint": "before", "tasksAllowed": True}
    )
    asyncio.run(info.lock_code(update.host, update.row["path"], "a", True))
    assert update.host.store.get("attachment", "k") == {
        "capabilityFingerprint": "after",
        "tasksAllowed": True,
    }
