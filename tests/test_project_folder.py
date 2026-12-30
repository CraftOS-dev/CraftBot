# -*- coding: utf-8 -*-
"""A chat with a project folder does its file work in that folder.

* one rule for every tool: a relative path starts from the project folder, a
  command or a search without a folder uses it; the event log keeps the call
  as the model wrote it;
* a chat without a project folder works, and is prompted, as before;
* the project's AGENTS.md enters the chat once, survives folds and /clear;
* at Strict, the project is writable for its own chat only;
* sub-agents work where their chat works, or in the same place of their
  worktree;
* deleting or clearing a chat never touches the project.
"""

from __future__ import annotations

import asyncio
import os
import platform
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_core import load_actions_from_directories, registry_instance
from agent_core.core.action import Action
from agent_core.core.action.project_folder import in_folder, inputs_in_project
from agent_core.core.event_stream.event import SESSION_ID_INPUT_KEY, EventType
from agent_core.core.impl.action.context import current_input_data
from agent_core.core.impl.action.manager import ActionManager
from agent_core.core.impl.event_stream.manager import EventStreamManager
from agent_core.core.impl.session.manager import SessionManager
from agent_core.core.session import Session
from agent_core.core.state.session import StateSession
from app.config import PROJECT_ROOT
from app.session import project_folder as pf

REPO_ROOT = Path(__file__).resolve().parent.parent
WINDOWS = platform.system() == "Windows"


@pytest.fixture(scope="module")
def registry():
    load_actions_from_directories(
        base_dir=str(REPO_ROOT), paths_to_scan=["app/data/action"]
    )
    return registry_instance


def _library_action(registry, name) -> Action:
    data = registry.find_action_by_name(name)
    assert data, name
    return Action.from_dict(data)


class _LLM:
    consecutive_failures = 0
    _max_consecutive_failures = 5

    def generate_response(self, user_prompt=None, **kwargs):
        return "SUMMARY"


@pytest.fixture
def world(tmp_path):
    """Sessions with real streams, and an ActionManager wired as the agent's."""
    streams = EventStreamManager(llm=_LLM())
    workspace = tmp_path / "workspace"
    sessions = SessionManager(
        event_stream_manager=streams,
        workspace_root=workspace,
        on_stream_create=lambda sid, wd: streams.create_stream(sid, None),
        on_stream_remove=streams.remove_stream,
    )
    actions = ActionManager(
        action_library=Mock(),
        llm_interface=Mock(),
        db_interface=Mock(),
        event_stream_manager=streams,
        context_engine=Mock(),
        state_manager=Mock(),
    )
    actions.set_project_folder_lookup(pf.folder_of)
    yield SimpleNamespace(
        sessions=sessions, streams=streams, actions=actions, workspace=workspace
    )
    for sid in list(sessions.sessions):
        StateSession.end(sid)


def _project(tmp_path, name="My project") -> Path:
    folder = tmp_path / name
    folder.mkdir(parents=True)
    return folder


# ── the rule ────────────────────────────────────────────────────────────────


def test_relative_paths_start_from_the_folder(tmp_path):
    folder = str(tmp_path)
    assert in_folder("src/app.py", folder) == os.path.join(folder, "src", "app.py")
    assert in_folder("./a.txt", folder) == os.path.join(folder, "a.txt")
    assert in_folder("..", folder) == str(tmp_path.parent)
    assert in_folder("テスト 計画.md", folder) == os.path.join(folder, "テスト 計画.md")


@pytest.mark.parametrize(
    "path",
    [
        str(Path(__file__).resolve()),
        "/etc/hosts",
        "C:/Users/me/file.txt",
        "C:file.txt",
        "\\\\server\\share\\f.txt",
        "~/notes.md",
        "https://example.com/a.png",
        "data:image/png;base64,AAAA",
        "",
        "  ",
        None,
        7,
    ],
)
def test_other_paths_stay_as_they_are(path, tmp_path):
    assert in_folder(path, str(tmp_path)) == path


def test_lists_objects_and_joined_roots(registry, tmp_path):
    folder = str(tmp_path)
    here = lambda *parts: os.path.join(folder, *parts)  # noqa: E731
    attach = _library_action(registry, "send_message_with_attachment")
    assert inputs_in_project(attach, {"file_paths": ["a.txt", here("b")]}, folder)[
        "file_paths"
    ] == [here("a.txt"), here("b")]
    ui = _library_action(registry, "render_ui")
    assert inputs_in_project(ui, {"images": {"x": "x.png"}}, folder)["images"] == {
        "x": here("x.png")
    }
    find = _library_action(registry, "find_files")
    assert (
        inputs_in_project(find, {"base_directory": f"src|{here('docs')}"}, folder)[
            "base_directory"
        ]
        == f"{here('src')}|{here('docs')}"
    )


@pytest.mark.parametrize(
    "name,param",
    [
        ("run_shell", "cwd"),
        ("grep_files", "path"),
        ("find_files", "base_directory"),
        ("list_folder", "path"),
        *([("run_powershell", "cwd")] if WINDOWS else []),
    ],
)
def test_no_folder_given_means_the_project_folder(registry, tmp_path, name, param):
    action = _library_action(registry, name)
    for given in ({}, {param: None}, {param: " "}):
        assert inputs_in_project(action, given, str(tmp_path))[param] == str(tmp_path)
    assert inputs_in_project(action, {param: "sub"}, str(tmp_path))[param] == str(
        tmp_path / "sub"
    )


def test_a_call_without_local_paths_is_not_copied(registry, tmp_path):
    action = _library_action(registry, "web_search")
    given = {"query": "src/app.py"}
    assert inputs_in_project(action, given, str(tmp_path)) is given


def test_every_local_path_input_is_declared(registry):
    """An input described as an absolute or local path follows the project
    folder. A new action that forgets to declare it would write elsewhere."""
    exempt = {
        # The Agent App framework's own registry path.
        ("agent_app_request_session", "path"),
        # Text that mentions a file; slides hold their pictures deeper inside.
        ("upload_drive_file", "name"),
        ("create_google_presentation", "slides"),
        ("add_google_slides", "slides"),
    }
    missing = []
    for name, impls in registry._registry.items():
        for impl in impls.values():
            meta = impl.metadata
            declared = {*(meta.file_params or ()), *(meta.path_params or ())}
            for param, spec in meta.input_schema.items():
                text = (
                    str(spec.get("description", "")) if isinstance(spec, dict) else ""
                )
                local = any(
                    words in text.lower()
                    for words in (
                        "absolute path",
                        "absolute output path",
                        "absolute local path",
                        "absolute image paths",
                        "working directory",
                        "local path",
                        "local file",
                        "local destination",
                        "local image path",
                    )
                )
                if local and param not in declared and (name, param) not in exempt:
                    missing.append((name, param))
    assert missing == []


def test_every_declared_path_is_an_input(registry):
    """A declared name the action does not have protects nothing."""
    unknown = [
        (name, param)
        for name, impls in registry._registry.items()
        for impl in impls.values()
        for param in (
            *(impl.metadata.file_params or ()),
            *(impl.metadata.path_params or ()),
            *filter(None, [impl.metadata.folder_param]),
        )
        if param not in impl.metadata.input_schema
    ]
    assert unknown == []


def test_the_declarations_never_reach_the_prompt(registry):
    from agent_core.core.action_framework.formatting import (
        candidate_dict_from_action,
        format_action_candidates,
    )

    text = format_action_candidates(
        [candidate_dict_from_action(_library_action(registry, "grep_files"))]
    )
    assert "path_params" not in text and "folder_param" not in text
    assert "kind" not in text


# ── running actions ─────────────────────────────────────────────────────────


def _run(world, action, session_id, **params):
    return asyncio.run(
        world.actions.execute_action(
            action, "", "", session_id=session_id, input_data=dict(params)
        )
    )


def _starts(world, session_id):
    stream = world.streams.get_stream_by_id(session_id)
    return [
        r.event
        for r in stream.tail_events
        if r.event.event_type is EventType.ACTION_START
    ]


def test_tools_work_in_the_project_and_the_log_keeps_the_call(
    world, registry, tmp_path
):
    folder = _project(tmp_path)
    session = world.sessions.create_session(project_folder=str(folder))
    out = _run(
        world,
        _library_action(registry, "write_file"),
        session.id,
        file_path="src/hello.txt",
        content="hi",
    )
    assert out["status"] == "success"
    assert (folder / "src" / "hello.txt").read_text() == "hi"
    (start,) = _starts(world, session.id)
    assert start.action_input["file_path"] == "src/hello.txt"
    assert str(folder) not in start.message

    shell = _run(
        world,
        _library_action(registry, "run_shell"),
        session.id,
        command="cd" if WINDOWS else "pwd",
    )
    assert pf.same_folder(shell["stdout"].strip(), str(folder))
    assert "cwd" not in _starts(world, session.id)[-1].action_input

    found = _run(
        world, _library_action(registry, "grep_files"), session.id, pattern="hi"
    )
    assert found["status"] == "success" and "hello.txt:1: hi" in found["content"]


def test_the_gate_reads_the_real_path(world, registry, tmp_path):
    folder = _project(tmp_path)
    session = world.sessions.create_session(project_folder=str(folder))
    seen = []

    class Gate:
        async def review(self, action, input_data, *, session_id):
            seen.append(input_data)
            return {"status": "error", "error": "no"}

    world.actions.set_action_gate(Gate())
    _run(world, _library_action(registry, "run_shell"), session.id, command="dir")
    assert seen[0]["cwd"] == str(folder)


def test_a_chat_without_a_folder_runs_as_before(world, registry, tmp_path):
    session = world.sessions.create_session()
    seen = []

    async def execute(action, input_data):
        seen.append(input_data)
        return {"status": "success"}

    world.actions.execute_atomic_action = execute
    _run(world, _library_action(registry, "grep_files"), session.id, pattern="x")
    assert set(seen[0]) == {"pattern", SESSION_ID_INPUT_KEY}


def test_ten_chats_in_ten_folders_do_not_mix(world, registry, tmp_path):
    folders = [_project(tmp_path, f"worktree {i} 作業") for i in range(10)]
    chats = [world.sessions.create_session(project_folder=str(f)) for f in folders]
    write = registry.find_action_by_name("write_file")

    async def work():
        await asyncio.gather(
            *(
                world.actions.execute_action(
                    Action.from_dict(write),
                    "",
                    "",
                    session_id=chat.id,
                    input_data={"file_path": "out/result.txt", "content": chat.id},
                )
                for chat in chats
                for _ in range(3)
            )
        )

    asyncio.run(work())
    for folder, chat in zip(folders, chats):
        files = [p for p in folder.rglob("*") if p.is_file()]
        assert [p.relative_to(folder).as_posix() for p in files] == ["out/result.txt"]
        assert files[0].read_text() == chat.id
    assert not list(world.workspace.rglob("result.txt"))


# ── the session ─────────────────────────────────────────────────────────────


def _state_block(session_id):
    from agent_core.core.impl.context.engine import ContextEngine

    return ContextEngine.get_session_state(Mock(), session_id)


def test_the_session_block_names_the_folder(world, tmp_path):
    folder, other = _project(tmp_path), _project(tmp_path, "shared lib")
    chat = world.sessions.create_session(
        project_folder=str(folder), extra_folders=[str(other)], opened_in="Zed"
    )
    block = _state_block(chat.id)
    assert (
        f"Project Folder: {folder}\n"
        "The user's project for this chat. Read, create and change the project's "
        "files here, and run its commands here: a command without cwd runs in it, "
        "and a relative path starts from it. Keep notes and drafts in the Session "
        "Workspace, so they do not enter the project.\n"
        f"Your own files are in {PROJECT_ROOT}: `app/config/...`, `skills/...`, "
        "`agent_file_system/...` and `logs/...` in your instructions, manual and "
        "skills start there. Write their full path in this chat.\n"
        f"Other project folders: {other}\n"
        "The user may read this chat in another app, which shows text and files "
        "only: do not use render_ui.\n"
        "</session>"
    ) in block
    own = world.sessions.create_session(project_folder=str(folder))
    assert "another app" not in _state_block(own.id)
    assert "Other project folders" not in _state_block(own.id)


def test_a_chat_without_a_folder_has_no_new_lines(world):
    chat = world.sessions.create_session()
    block = _state_block(chat.id)
    assert "Project Folder" not in block and "another app" not in block
    assert block.endswith("event-stream summarization.\n</session>")


def test_the_folder_survives_saving_and_older_sessions_load(tmp_path):
    saved = Session(
        id="a", project_folder="/p", extra_folders=["/q"], opened_in="Zed"
    ).to_dict()
    again = Session.from_dict(saved)
    assert (again.project_folder, again.extra_folders, again.opened_in) == (
        "/p",
        ["/q"],
        "Zed",
    )
    for key in ("project_folder", "extra_folders", "opened_in"):
        del saved[key]
    old = Session.from_dict(saved)
    assert (old.project_folder, old.extra_folders, old.opened_in) == (None, [], None)


def test_deleting_and_clearing_a_chat_leave_the_project_alone(world, tmp_path):
    folder = _project(tmp_path)
    (folder / "AGENTS.md").write_text("Use tabs.")
    (folder / "a.bin").write_bytes(b"\x00\x01")
    before = {p.name: p.read_bytes() for p in folder.iterdir()}
    chat = world.sessions.create_session(project_folder=str(folder))
    world.sessions.clear_session(chat.id)
    assert chat.project_folder == str(folder)
    assert world.sessions.delete_session(chat.id)
    assert not Path(chat.workspace_dir).exists()
    assert {p.name: p.read_bytes() for p in folder.iterdir()} == before


def test_checking_a_folder(tmp_path):
    folder = _project(tmp_path)
    (folder / "f.txt").write_text("x")
    assert pf.checked_project(f" {folder}{os.sep} ").folder == str(folder)
    assert pf.checked_project(str(folder), [str(folder), str(tmp_path)]).extra == (
        str(tmp_path),
    )
    for bad in (None, "", "relative/dir", str(folder / "gone"), str(folder / "f.txt")):
        with pytest.raises(pf.ProjectFolderError):
            pf.checked_project(bad)


@pytest.mark.skipif(not WINDOWS, reason="only Windows has them")
def test_the_drives_come_without_asking_each_one(monkeypatch, tmp_path):
    """A network drive that is not connected answers only after a timeout."""
    monkeypatch.setattr(pf.os.path, "exists", lambda path: pytest.fail(path))
    assert tmp_path.drive + "\\" in pf._drives()


@pytest.mark.skipif(not WINDOWS, reason="only Windows has them")
@pytest.mark.parametrize("slash", ["\\", "/"])
def test_cmd_never_runs_in_the_windows_folder_instead(monkeypatch, slash):
    """cmd.exe cannot start in a network folder: it starts in C:\\Windows and
    runs the command there."""
    from app.data.action import run_shell

    monkeypatch.setattr(os.path, "isdir", lambda path: True)
    for start in ("Popen", "run"):
        monkeypatch.setattr(subprocess, start, lambda *a, **k: pytest.fail("it ran"))
    result = run_shell.shell_exec_windows(
        {"command": "echo hi", "cwd": f"{slash * 2}server{slash}share{slash}site"}
    )
    assert result["status"] == "error"
    assert "run_powershell" in result["message"]


def test_a_folder_that_is_gone_is_reported(world, tmp_path):
    folder = _project(tmp_path)
    chat = world.sessions.create_session(project_folder=str(folder))
    assert pf.missing_folder(chat.id) is None
    folder.rmdir()
    assert pf.missing_folder(chat.id) == str(folder)
    assert pf.missing_folder(world.sessions.create_session().id) is None


# ── AGENTS.md ───────────────────────────────────────────────────────────────


def _instructions(world, session_id):
    return [
        r.event.message
        for r in world.streams.get_stream_by_id(session_id).tail_events
        if r.event.event_type is EventType.PROJECT_INSTRUCTIONS
    ]


def test_project_instructions_enter_once_and_again_when_changed(world, tmp_path):
    folder = _project(tmp_path)
    (folder / "CLAUDE.md").write_text("From CLAUDE")
    (folder / "AGENTS.md").write_text("Run npm test. テスト", encoding="utf-8")
    chat = world.sessions.create_session(project_folder=str(folder))
    (text,) = _instructions(world, chat.id)
    assert text == (
        "Project instructions from AGENTS.md in the project folder. Follow them for "
        "work in this project. The user's messages and your own rules come first."
        "\n\nRun npm test. テスト"
    )
    world.sessions.log_project_instructions(chat.id)
    asyncio.run(world.sessions.restore_project_instructions())
    assert len(_instructions(world, chat.id)) == 1
    (folder / "AGENTS.md").write_text("Run pytest.")
    world.sessions.log_project_instructions(chat.id)
    assert len(_instructions(world, chat.id)) == 2
    world.sessions.clear_session(chat.id)
    assert _instructions(world, chat.id)[0].endswith("Run pytest.")
    assert len(_instructions(world, chat.id)) == 1


def test_claude_md_is_read_when_there_is_no_agents_md(world, tmp_path):
    folder = _project(tmp_path)
    (folder / "CLAUDE.md").write_text("From CLAUDE")
    chat = world.sessions.create_session(project_folder=str(folder))
    assert _instructions(world, chat.id)[0].startswith(
        "Project instructions from CLAUDE.md"
    )
    empty = _project(tmp_path, "empty")
    chat = world.sessions.create_session(project_folder=str(empty))
    assert _instructions(world, chat.id) == []
    assert _instructions(world, world.sessions.create_session().id) == []


def test_long_instructions_are_cut_never_turned_into_a_pointer(tmp_path):
    from agent_core.core.impl.event_stream.event_stream import EventStream

    folder = _project(tmp_path)
    (folder / "AGENTS.md").write_text("é" * 40_000, encoding="utf-8")
    from agent_core.core.session.project_instructions import read_project_instructions

    text = read_project_instructions(str(folder))
    assert text.count("é") == 32 * 1024 // 2
    assert f"Read the rest in {folder / 'AGENTS.md'}" in text
    stream = EventStream(llm=_LLM(), temp_dir=tmp_path)
    stream.log("project_instructions", text, event_type=EventType.PROJECT_INSTRUCTIONS)
    assert stream.tail_events[-1].event.message == text
    assert stream.project_instructions() == text


def test_a_fold_keeps_the_newest_instructions(tmp_path):
    from agent_core.core.impl.event_stream.event_stream import EventStream

    stream = EventStream(llm=_LLM(), temp_dir=tmp_path)
    for text in ("old rules", "new rules"):
        stream.log(
            "project_instructions", text, event_type=EventType.PROJECT_INSTRUCTIONS
        )
    for i in range(60):
        stream.log("note", f"{i} " + "word " * 200, event_type=EventType.INTERNAL)
    stream.mark_delivered()
    before = stream.loaded_instruction_tokens()
    assert before > 0
    for _ in range(2):
        stream.summarize_by_LLM(keep_tokens=500)
        kept = [
            r.event.message
            for r in stream.tail_events
            if r.event.event_type is EventType.PROJECT_INSTRUCTIONS
        ]
        assert kept == ["new rules"]
        for i in range(40):
            stream.log("note", f"{i} " + "more " * 200, event_type=EventType.INTERNAL)
        stream.mark_delivered()
    assert stream.loaded_instruction_tokens() == before


# ── security ────────────────────────────────────────────────────────────────


def test_strict_writes_in_the_project_for_its_own_chat_only(
    world, tmp_path, monkeypatch
):
    import tempfile

    from app.security import paths
    from app.security.policy import SecurityPolicy

    # The test's own folder is in the system temp folder, which is writable.
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    policy = SecurityPolicy(confine_writes=True, protect_secret_files=True)
    monkeypatch.setattr(paths, "get_policy", lambda: policy)
    folder = _project(tmp_path)
    mine = world.sessions.create_session(project_folder=str(folder))
    other = world.sessions.create_session()

    def check(session, path):
        token = current_input_data.set({SESSION_ID_INPUT_KEY: session.id})
        try:
            return paths.check_file_access(path, write=True)
        finally:
            current_input_data.reset(token)

    assert check(mine, folder / "a.py") is None
    assert "outside the folders" in check(other, folder / "a.py")
    assert "outside the folders" in check(mine, tmp_path / "elsewhere.py")
    assert "outside the folders" in check(mine, folder / ".." / "elsewhere.py")


# ── sub-agents ──────────────────────────────────────────────────────────────


@pytest.fixture
def subagents(world, monkeypatch):
    from app.internal_action_interface import InternalActionInterface
    from app.subagent.manager import SubAgentManager

    library = Mock()
    library.retrieve_action = lambda name: None
    world.sessions.ensure_main()
    manager = SubAgentManager(
        event_stream_manager=world.streams,
        llm_interface=Mock(),
        action_library=library,
        action_manager=world.actions,
        session_manager=world.sessions,
    )
    monkeypatch.setattr(InternalActionInterface, "subagent_manager", manager)
    return manager


def test_a_sub_agent_works_in_the_project_of_its_chat(world, subagents, tmp_path):
    from app.subagent.context_engine import SubAgentContextEngine

    folder = _project(tmp_path)
    chat = world.sessions.create_session(project_folder=str(folder))
    sub = subagents.spawn("coding_agent", "do it", parent_session_id=chat.id)
    nested = subagents.spawn("coding_agent", "more", parent_session_id=sub.id)
    for agent in (sub, nested):
        assert pf.folder_of(agent.id) == str(folder)
        assert (
            f"<project>\nProject folder: {folder}. A command without cwd runs in it, "
            "and a relative path starts from it.\n</project>"
        ) in SubAgentContextEngine(agent, world.streams).get_session_state()
    plain = subagents.spawn(
        "coding_agent", "x", parent_session_id=world.sessions.create_session().id
    )
    assert pf.folder_of(plain.id) is None
    assert (
        "<project>"
        not in SubAgentContextEngine(plain, world.streams).get_session_state()
    )


def _git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        **({"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}),
    )


def test_in_a_worktree_it_is_the_same_place_of_the_worktree(world, subagents, tmp_path):
    from app.subagent import worktree as wt
    from app.subagent.runner import SubAgentRunner

    repository = _project(tmp_path, "repo")
    (repository / "packages" / "web").mkdir(parents=True)
    (repository / "packages" / "web" / "a.txt").write_text("a")
    _git(repository, "init", "-q")
    _git(repository, "add", ".")
    _git(repository, "commit", "-qm", "one")
    folder = repository / "packages" / "web"
    chat = world.sessions.create_session(project_folder=str(folder))
    sub = subagents.spawn(
        "coding_agent",
        "do it",
        parent_session_id=chat.id,
        isolation="worktree",
        repository=str(folder),
    )
    sub.worktree = wt.create(sub.repository, sub.id, tmp_path / "copy")
    sub.project = sub.project.in_worktree(sub.worktree)
    assert Path(sub.project.folder) == Path(sub.worktree.path) / "packages" / "web"
    assert pf.folder_of(sub.id) == sub.project.folder

    runner = SubAgentRunner.__new__(SubAgentRunner)
    runner.sub = sub
    # A relative write is in its own copy; the shared checkout stays refused.
    assert runner._write_outside_worktree("write_file", {"file_path": "b.txt"}) is None
    assert "shared checkout" in runner._write_outside_worktree(
        "write_file", {"file_path": str(folder / "b.txt")}
    )
    outside = pf.Project(str(tmp_path / "elsewhere")).in_worktree(sub.worktree)
    assert outside.folder == sub.worktree.path


def test_isolation_uses_the_project_when_no_repository_is_given(
    registry, world, monkeypatch, tmp_path
):
    from app.internal_action_interface import InternalActionInterface

    folder = _project(tmp_path)
    chat = world.sessions.create_session(project_folder=str(folder))
    asked = {}

    class Manager:
        def get(self, session_id):
            return None

        def spawn(self, agent_type, query, **kwargs):
            asked.update(kwargs)
            raise ValueError("stop here")

    monkeypatch.setattr(InternalActionInterface, "subagent_manager", Manager())
    action = _library_action(registry, "spawn_subagent")
    spawn = registry.get_action_implementation("spawn_subagent").handler
    assert action.path_params == ["repository"]
    asyncio.run(
        spawn(
            {
                "agent_type": "coding_agent",
                "query": "q",
                "isolation": "worktree",
                "_session_id": chat.id,
            }
        )
    )
    assert asked["repository"] == str(folder)
