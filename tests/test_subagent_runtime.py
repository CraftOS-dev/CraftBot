# -*- coding: utf-8 -*-
"""A sub-agent works like the main agent, on a context of its own.

It decides with the main agent's ActionRouter and AgentStep and runs actions
with the same ActionManager, against a scripted LLM and real tools. These
tests pin:

* its context: the type's prompt and actions, the query once in the first
  request, then only new events; nothing of another agent's context;
* the main loop's behaviour it inherits: parallel batches, retry feedback as
  the next turn, reasoning in the stream referred to (not repeated), folds;
* its own rules: only its actions run, the early-end guard, the budget
  statement (no turn or time limit), no turn cap;
* worktree isolation: its own git worktree and branch, no writes to the
  shared checkout, an unchanged worktree removed, a changed one named;
* its lifecycle: a workspace inside the spawning session's, Stop cancels it,
  and a finished sub-agent is released and forgotten.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agent_core import load_actions_from_directories, registry_instance
from agent_core.core.action import Action
from agent_core.core.event_stream.event import EventType
from agent_core.core.impl.action import router as router_module
from agent_core.core.impl.action.background import StopReason
from agent_core.core.impl.action.manager import ActionManager
from agent_core.core.impl.llm.interface import LLMContextOverflowError
from app import config as app_config
from app.event_stream import EventStreamManager
from app.internal_action_interface import InternalActionInterface
from app.subagent import (
    SubAgentDefinition,
    SubAgentManager,
    SubAgentRunner,
    get_subagent_definition,
    list_subagent_names,
)
from app.subagent import registry as registry_module

REPO_ROOT = Path(__file__).resolve().parent.parent


def _reply(*actions, reasoning="Next step."):
    return json.dumps(
        {
            "reasoning": reasoning,
            "actions": [
                {"action_name": name, "parameters": params} for name, params in actions
            ],
        }
    )


def _end(result="done", status="completed"):
    return _reply(("sub_task_end", {"status": status, "result": result}))


class _FakeLLM:
    """Answers each sub-agent's requests from its script (``replies[sub_id]``,
    else ``replies[None]``): a reply string, an exception to raise, or a
    callable (sync or async) returning either."""

    def __init__(self):
        self.replies = {}
        self.sent = {}
        self.caches = {}
        self.resets = 0
        self.fits = True
        self.on_history = []
        self.standalone = 0
        self.ended = []

    def create_session_cache(self, task_id, call_type, system_prompt):
        self.caches[task_id] = system_prompt
        return task_id

    def has_session_cache(self, task_id, call_type):
        return task_id in self.caches

    def reset_session_history(self, task_id, call_type):
        self.resets += 1

    def fits_context(self, task_id, call_type, system_prompt, pending):
        return self.fits

    def input_budget(self):
        return 1_000_000

    def session_turn_recorded(self, task_id, call_type):
        return True

    def checkpoint_session(self, *args):
        pass

    def end_all_session_caches(self, task_id):
        self.ended.append(task_id)
        self.caches.pop(task_id, None)

    async def generate_response_with_session_async(
        self,
        task_id,
        call_type,
        user_prompt,
        system_prompt_for_new_session=None,
        prompt_name=None,
        call_metadata=None,
    ):
        self.sent.setdefault(task_id, []).append(
            {
                "user": user_prompt,
                "system": system_prompt_for_new_session,
                "metadata": call_metadata,
                "prompt_name": prompt_name,
            }
        )
        script = self.replies.get(task_id) or self.replies[None]
        reply = script.popleft()
        if callable(reply):
            reply = reply()
            if asyncio.iscoroutine(reply):
                reply = await reply
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def generate_side_response_with_session(
        self, task_id, call_type, user_prompt, system_prompt, **kwargs
    ):
        self.on_history.append(task_id)
        return '{"summary": "SUMMARY ON HISTORY"}'

    def generate_response(self, *args, **kwargs):
        self.standalone += 1
        return "STANDALONE SUMMARY"

    def script(self, sub_id, *replies):
        self.replies[sub_id] = deque(replies)


@pytest.fixture(scope="module")
def registry():
    load_actions_from_directories(
        base_dir=str(REPO_ROOT), paths_to_scan=["app/data/action"]
    )
    return registry_instance


@pytest.fixture
def runtime(registry, tmp_path, monkeypatch):
    llm = _FakeLLM()
    events = EventStreamManager(llm=llm)
    # The router finds a session's stream through the global registry.
    monkeypatch.setattr(router_module, "get_event_stream_manager", lambda: events)

    def retrieve(name):
        found = registry.find_action_by_name(name)
        return Action.from_dict(found) if found else None

    library = SimpleNamespace(retrieve_action=retrieve)
    actions = ActionManager(
        action_library=library,
        llm_interface=llm,
        db_interface=Mock(),
        event_stream_manager=events,
        context_engine=Mock(),
        state_manager=Mock(),
    )
    parent = SimpleNamespace(id="parent", workspace_dir=str(tmp_path / "parent"))
    main = SimpleNamespace(id="main", workspace_dir=str(tmp_path / "main"))
    sessions = SimpleNamespace(
        get=lambda sid: parent if sid == "parent" else None, main=main
    )
    manager = SubAgentManager(events, llm, library, actions, sessions)
    monkeypatch.setattr(InternalActionInterface, "subagent_manager", manager)

    # What each stream held when it was released (streams go with the run).
    released = {}
    events.add_removal_listener(
        lambda sid, stream: released.__setitem__(sid, list(stream.tail_events))
    )
    return SimpleNamespace(
        llm=llm, events=events, manager=manager, actions=actions, released=released
    )


def _spawn(
    runtime, agent_type="general_agent", query="Read the file.", parent="parent"
):
    return runtime.manager.spawn(agent_type, query, parent_session_id=parent)


def _run(runtime, *subs):
    async def go():
        return await asyncio.wait_for(
            asyncio.gather(*(runtime.manager.run(sub) for sub in subs)), timeout=30
        )

    return asyncio.run(go())


def _tiny(monkeypatch, name="tiny_agent", **overrides):
    """A test-only type: general_agent's actions."""
    general = get_subagent_definition("general_agent")
    fields = {
        "name": name,
        "description": "test type",
        "system_prompt": "You are a test sub-agent.",
        "actions": general.actions,
        **overrides,
    }
    monkeypatch.setitem(registry_module._REGISTRY, name, SubAgentDefinition(**fields))
    return name


# ── context ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("agent_type", list_subagent_names())
def test_every_type_decides_on_its_own_prompt_and_actions(runtime, agent_type):
    sub = _spawn(runtime, agent_type)
    try:
        runner = SubAgentRunner(runtime.manager, sub)
        system = runner.context.make_prompt()[0]
        instructions = runner.router.decision_instructions(sub.id)
        definition = get_subagent_definition(agent_type)
        assert system.startswith(definition.system_prompt.strip())
        assert "<current_date>" in system
        for name in definition.actions:
            assert f'"name":"{name}"' in instructions, name
        assert '"actions": [' in instructions  # the main agent's reply format
        # Nothing of the main agent's own rules or catalog.
        assert "Message Routing" not in system + instructions
        assert "action_set_catalog" not in system + instructions
        assert "skill_catalog" not in system + instructions
    finally:
        runtime.manager.release(sub.id)


def test_the_first_request_holds_the_query_once_then_only_new_events(runtime, tmp_path):
    source = tmp_path / "input.txt"
    source.write_text("FILE-CONTENT-MARKER", encoding="utf-8")
    query = "Read input.txt and report its content."
    sub = _spawn(runtime, query=query)
    runtime.llm.script(
        sub.id,
        _reply(("read_file", {"file_path": str(source)}), reasoning="Read it first."),
        _end("FILE-CONTENT-MARKER"),
    )
    _run(runtime, sub)

    first, second = runtime.llm.sent[sub.id]
    assert first["metadata"] == {"request": "full", "reason": "first"}
    assert first["user"].count(query) == 1
    assert "Budget: no turn or time limit" in first["user"]
    assert first["prompt_name"] == "SUBAGENT_GENERAL_AGENT"
    assert "general-purpose sub-agent" in first["system"]

    assert second["metadata"] == {"request": "delta"}
    assert query not in second["user"]
    assert "FILE-CONTENT-MARKER" in second["user"]
    # The reply the history ends with is referred to, not repeated.
    assert "input as in your reply above" in second["user"]
    assert "Read it first." not in second["user"]
    assert runtime.llm.resets == 1  # only the first request started a history

    kinds = [r.event.event_type for r in runtime.released[sub.id]]
    assert EventType.REASONING in kinds
    assert (sub.status, sub.result, sub.iterations) == (
        "completed",
        "FILE-CONTENT-MARKER",
        2,
    )


def test_parallel_sub_agents_keep_their_contexts_apart(runtime, tmp_path):
    subs, ready = [], set()
    for index in range(2):
        marker = f"private-worker-{index}"
        source = tmp_path / f"input-{index}.txt"
        source.write_text(marker, encoding="utf-8")
        output = tmp_path / f"output-{index}.txt"
        sub = _spawn(runtime, query=marker)
        subs.append((sub, output, marker))

        async def first_turn(sub=sub, source=source, output=output, marker=marker):
            # Neither proceeds until both are running: they run concurrently.
            ready.add(sub.id)
            while len(ready) < 2:
                await asyncio.sleep(0)
            return _reply(
                ("read_file", {"file_path": str(source)}),
                ("write_file", {"file_path": str(output), "content": marker}),
            )

        runtime.llm.script(sub.id, first_turn, _end(marker))

    _run(runtime, *(sub for sub, _, _ in subs))

    for index, (sub, output, marker) in enumerate(subs):
        other = subs[1 - index][2]
        sent = "\n".join(r["user"] for r in runtime.llm.sent[sub.id])
        assert other not in sent
        assert output.read_text(encoding="utf-8") == marker
        assert (sub.status, sub.result, sub.iterations) == ("completed", marker, 2)
    assert runtime.actions.inflight_ids() == set()


# ── the main loop's behaviour ────────────────────────────────────────────────


def test_a_reply_that_does_not_parse_is_corrected_as_the_next_turn(runtime):
    sub = _spawn(runtime)
    runtime.llm.script(sub.id, "not json at all", _end())
    _run(runtime, sub)

    first, retry = runtime.llm.sent[sub.id]
    assert retry["metadata"] == {"request": "correction"}
    assert retry["user"].startswith("Previous attempt 1 failed to parse")
    assert sub.query not in retry["user"]
    assert runtime.llm.resets == 1
    assert (sub.status, sub.iterations) == ("completed", 1)


def test_a_fence_around_the_reply_costs_no_retry(runtime):
    sub = _spawn(runtime)
    runtime.llm.script(sub.id, f"```json\n{_end()}\n```")
    _run(runtime, sub)
    assert len(runtime.llm.sent[sub.id]) == 1
    assert sub.status == "completed"


def test_prose_around_the_reply_is_asked_again(runtime):
    # Nothing outside the JSON object reaches anyone: a report written there
    # instead of in sub_task_end's result would be lost without a word.
    sub = _spawn(runtime)
    runtime.llm.script(sub.id, f"I'll finish now.\n```json\n{_end()}\n```", _end())
    _run(runtime, sub)
    assert len(runtime.llm.sent[sub.id]) == 2
    assert router_module.STRAY_TEXT_ERROR in runtime.llm.sent[sub.id][1]["user"]
    assert sub.status == "completed"


@pytest.mark.parametrize("end_first", [False, True])
def test_an_end_sent_with_work_waits_for_the_work(runtime, tmp_path, end_first):
    # Observed 2026-12-12: write_file + sub_task_end in one reply ran only
    # sub_task_end, and the result named a file that was never written.
    target = tmp_path / "effects.js"
    write = ("write_file", {"file_path": str(target), "content": "// effects"})
    end = ("sub_task_end", {"status": "completed", "result": "wrote effects.js"})
    sub = _spawn(runtime)
    runtime.llm.script(
        sub.id,
        _reply(*([end, write] if end_first else [write, end])),
        _end("wrote effects.js"),
    )
    _run(runtime, sub)

    assert target.read_text(encoding="utf-8") == "// effects"
    # The end came back as dropped, so the second reply ended the run.
    second = runtime.llm.sent[sub.id][1]["user"]
    assert "'sub_task_end' cannot run in parallel" in second
    assert "re-issue it ALONE" in second
    assert (sub.status, sub.result, sub.iterations) == (
        "completed",
        "wrote effects.js",
        2,
    )


def _work(runtime, sub, n=100):
    for i in range(n):
        runtime.events.log("action_end", f"page {i} " + "x " * 50, task_id=sub.id)


@pytest.fixture
def small_keep(monkeypatch):
    settings = {"context": {"keep_recent_tokens": 500}}
    monkeypatch.setattr(app_config, "get_settings", lambda *a, **k: settings)


def test_a_request_that_would_not_fit_folds_on_the_history(
    runtime, tmp_path, small_keep
):
    source = tmp_path / "input.txt"
    source.write_text("content", encoding="utf-8")
    read = _reply(("read_file", {"file_path": str(source)}))
    sub = _spawn(runtime)

    def work_then_read():
        _work(runtime, sub)  # carried by the next request
        return read

    def overflow_next_then_read():
        runtime.llm.fits = False
        return read

    runtime.llm.script(sub.id, work_then_read, overflow_next_then_read, lambda: _end())
    _run(runtime, sub)

    folded = runtime.llm.sent[sub.id][2]
    assert runtime.llm.on_history == [sub.id] and runtime.llm.standalone == 0
    assert folded["metadata"] == {"request": "full", "reason": "fold"}
    assert "SUMMARY ON HISTORY" in folded["user"]
    assert folded["user"].count(sub.query) == 1
    assert sub.status == "completed"


def test_a_refused_request_folds_once_and_is_resent_whole(
    runtime, tmp_path, small_keep
):
    source = tmp_path / "input.txt"
    source.write_text("content", encoding="utf-8")
    read = _reply(("read_file", {"file_path": str(source)}))
    sub = _spawn(runtime)

    def work_then_read():
        _work(runtime, sub)
        return read

    runtime.llm.script(
        sub.id,
        work_then_read,
        read,
        LLMContextOverflowError("request too large"),
        _end(),
    )
    _run(runtime, sub)

    resent = runtime.llm.sent[sub.id][3]
    assert runtime.llm.standalone == 1 and runtime.llm.on_history == []
    assert resent["metadata"] == {"request": "full", "reason": "overflow"}
    assert "STANDALONE SUMMARY" in resent["user"]
    assert resent["user"].count(sub.query) == 1
    assert sub.status == "completed"


# ── its own rules ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["send_message", "spawn_subagent"])
def test_an_action_outside_its_definition_never_runs(runtime, name):
    sub = _spawn(runtime)
    runtime.llm.script(sub.id, _reply((name, {"message": "hi"})), _end())
    _run(runtime, sub)

    delta = runtime.llm.sent[sub.id][1]["user"]
    assert f"'{name}' is not one of your actions" in delta
    assert f"Running action {name}" not in delta
    assert sub.status == "completed"


def test_the_early_end_guard_refuses_each_end_it_vetoes(runtime, monkeypatch):
    refused = "Return the verdict as JSON."
    agent_type = _tiny(
        monkeypatch,
        early_end_guard=lambda sub, params: (
            None if params["result"] == "valid" else refused
        ),
    )
    sub = _spawn(runtime, agent_type)
    runtime.llm.script(sub.id, _end("first"), _end("second"), _end("valid"))
    _run(runtime, sub)

    sent = runtime.llm.sent[sub.id]
    assert refused in sent[1]["user"] and refused in sent[2]["user"]
    assert (sub.status, sub.result, sub.iterations) == ("completed", "valid", 3)


def test_a_guard_that_keeps_refusing_lets_the_end_through(runtime, monkeypatch):
    from app.subagent.runner import MAX_END_REFUSALS

    refused = "Return the verdict as JSON."
    agent_type = _tiny(monkeypatch, early_end_guard=lambda sub, params: refused)
    sub = _spawn(runtime, agent_type)
    ends = [_end(f"prose {i}") for i in range(MAX_END_REFUSALS + 1)]
    runtime.llm.script(sub.id, *ends)
    _run(runtime, sub)

    # Refused MAX_END_REFUSALS times, then the end goes through: its caller
    # handles the result the guard refused.
    assert (sub.status, sub.result) == ("completed", f"prose {MAX_END_REFUSALS}")
    assert sub.iterations == MAX_END_REFUSALS + 1


def test_it_takes_as_many_turns_as_it_needs(runtime, tmp_path):
    # More turns than the 40 general_agent was once capped at.
    source = tmp_path / "input.txt"
    source.write_text("content", encoding="utf-8")
    sub = _spawn(runtime)
    runtime.llm.script(
        sub.id,
        *[_reply(("read_file", {"file_path": str(source)}))] * 45,
        _end("read it 45 times"),
    )
    _run(runtime, sub)
    assert (sub.status, sub.result, sub.iterations) == (
        "completed",
        "read it 45 times",
        46,
    )


def test_an_unavailable_llm_ends_the_run_with_its_cause(runtime):
    from agent_core.core.impl.llm.errors import LLMConsecutiveFailureError

    sub = _spawn(runtime)
    runtime.llm.script(sub.id, LLMConsecutiveFailureError(5))
    _run(runtime, sub)
    assert sub.status == "failed" and sub.iterations == 1
    assert "stopped on an error" in sub.result


# ── lifecycle ────────────────────────────────────────────────────────────────


def test_its_workspace_is_inside_the_spawning_session(runtime, tmp_path):
    child = _spawn(runtime)
    orphan = _spawn(runtime, parent="unknown")
    try:
        streams = runtime.events
        assert Path(streams.get_stream_by_id(child.id).temp_dir) == (
            tmp_path / "parent" / child.id
        )
        assert Path(streams.get_stream_by_id(orphan.id).temp_dir) == (
            tmp_path / "main" / orphan.id
        )
        assert (tmp_path / "parent" / child.id).is_dir()
    finally:
        runtime.manager.release(child.id)
        runtime.manager.release(orphan.id)


def test_a_finished_sub_agent_is_released_and_forgotten(runtime):
    sub = _spawn(runtime)
    runtime.llm.script(sub.id, _end())
    _run(runtime, sub)
    assert runtime.manager.get(sub.id) is None
    assert not runtime.events.has_stream(sub.id)
    assert sub.id in runtime.llm.ended
    # Released after sub_task_end's own action_end, which follows the end.
    kinds = [r.event.kind for r in runtime.released[sub.id]]
    assert kinds[-2:] == ["subagent_end", "action_end"]


def test_stopping_the_spawning_run_stops_the_sub_agent(runtime):
    sub = _spawn(runtime)
    started = asyncio.Event()

    async def hang():
        started.set()
        await asyncio.sleep(30)

    runtime.llm.script(sub.id, hang)

    async def go():
        task = asyncio.create_task(runtime.manager.run(sub))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert sub.status == "failed"
    assert "stopped with the run that spawned it" in sub.result
    assert runtime.manager.get(sub.id) is None
    assert not runtime.events.has_stream(sub.id)


def test_spawn_subagent_runs_on_the_spawning_loop_and_returns_the_result(runtime):
    from app.data.action.spawn_subagent import spawn_subagent

    runtime.llm.script(None, _end("THE RESULT"))
    output = asyncio.run(
        spawn_subagent(
            {
                "agent_type": "general_agent",
                "query": "Answer.",
                "_session_id": "parent",
            }
        )
    )
    assert output["status"] == "completed"
    assert output["result"] == "THE RESULT"
    assert output["iterations"] == 1
    assert runtime.manager.get(output["child_task_id"]) is None


# ── worktree isolation ───────────────────────────────────────────────────────


def _git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture
def repo(tmp_path):
    """A git repository with one commit: a.txt, .env ignored and listed in
    .worktreeinclude."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "user.email", "test@example.com")
    (root / "a.txt").write_text("base", encoding="utf-8")
    (root / ".gitignore").write_text(".env\nbuild/\n", encoding="utf-8")
    (root / ".worktreeinclude").write_text(".env\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    (root / ".env").write_text("SECRET=1", encoding="utf-8")
    (root / "build").mkdir()
    (root / "build" / "out.txt").write_text("built", encoding="utf-8")
    return root


def _isolated(runtime, repo, agent_type="coding_agent"):
    return runtime.manager.spawn(
        agent_type,
        "Change a.txt.",
        parent_session_id="parent",
        isolation="worktree",
        repository=str(repo),
    )


def test_an_isolated_sub_agent_works_in_its_own_worktree(runtime, repo):
    sub = _isolated(runtime, repo)
    seen = {}

    def write_shared():
        seen["worktree"] = Path(sub.worktree.path)
        return _reply(
            ("write_file", {"file_path": str(repo / "a.txt"), "content": "x"})
        )

    def write_own():
        target = seen["worktree"] / "a.txt"
        return _reply(("write_file", {"file_path": str(target), "content": "changed"}))

    runtime.llm.script(sub.id, write_shared, write_own, _end("changed a.txt"))
    _run(runtime, sub)

    worktree, branch = seen["worktree"], f"worktree-{sub.id}"
    first, refused = runtime.llm.sent[sub.id][:2]
    assert f"You work in your own git worktree: {worktree}" in first["user"]
    assert "is in the shared checkout" in refused["user"]
    # Its writes never touched the shared checkout.
    assert (repo / "a.txt").read_text(encoding="utf-8") == "base"
    assert (worktree / "a.txt").read_text(encoding="utf-8") == "changed"
    # Gitignored files are copied only when .worktreeinclude lists them.
    assert (worktree / ".env").read_text(encoding="utf-8") == "SECRET=1"
    assert not (worktree / "build").exists()
    # A changed worktree is kept, and its result names it for the merge.
    assert sub.status == "completed"
    assert sub.result.startswith("changed a.txt\n\n")
    assert f"Worktree: {worktree}" in sub.result
    assert f"Branch: {branch}" in sub.result
    assert "uncommitted changes" in sub.result
    assert branch in _git(repo, "branch", "--list", branch)


def test_an_unchanged_worktree_is_removed_with_its_branch(runtime, repo):
    sub = _isolated(runtime, repo)
    seen = {}

    def end():
        seen["worktree"] = Path(sub.worktree.path)
        return _end("nothing to change")

    runtime.llm.script(sub.id, end)
    _run(runtime, sub)

    assert (sub.status, sub.result) == ("completed", "nothing to change")
    assert not seen["worktree"].exists()
    assert _git(repo, "branch", "--list", f"worktree-{sub.id}") == ""
    assert str(seen["worktree"]) not in _git(repo, "worktree", "list")


def test_a_committed_change_is_kept_on_its_branch(runtime, repo):
    sub = _isolated(runtime, repo)

    def commit():
        worktree = Path(sub.worktree.path)
        (worktree / "a.txt").write_text("committed", encoding="utf-8")
        _git(worktree, "commit", "-q", "-am", "change a.txt")
        return _end("committed")

    runtime.llm.script(sub.id, commit)
    _run(runtime, sub)

    branch = f"worktree-{sub.id}"
    assert "1 new commit(s))" in sub.result
    assert _git(repo, "show", f"{branch}:a.txt") == "committed"
    assert (repo / "a.txt").read_text(encoding="utf-8") == "base"


def test_isolation_outside_a_git_repository_is_an_error(runtime, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    sub = _isolated(runtime, plain)
    _run(runtime, sub)

    assert sub.status == "error"
    assert "needs a git repository" in sub.result
    assert runtime.llm.sent.get(sub.id) is None


@pytest.mark.parametrize("folder", ["build", "build/new"])
def test_isolation_of_a_folder_git_ignores_is_an_error(runtime, repo, folder):
    """A worktree neither holds nor merges back ignored files: the work would
    be lost, so isolation is refused, for a folder that exists or not yet."""
    sub = _isolated(runtime, repo / folder)
    _run(runtime, sub)

    assert sub.status == "error"
    assert "ignores it" in sub.result
    assert "give each its own files" in sub.result
    assert runtime.llm.sent.get(sub.id) is None
    assert _git(repo, "branch", "--list", f"worktree-{sub.id}") == ""


def test_a_folder_still_to_be_created_is_isolated(runtime, repo):
    sub = _isolated(runtime, repo / "src" / "new_module")
    runtime.llm.script(sub.id, _end("nothing to change"))
    _run(runtime, sub)

    assert (sub.status, sub.result) == ("completed", "nothing to change")


@pytest.mark.parametrize(
    "isolation, repository",
    [("worktree", None), (None, "/some/repo"), ("container", "/some/repo")],
)
def test_isolation_and_repository_go_together(runtime, isolation, repository):
    with pytest.raises(ValueError):
        runtime.manager.spawn(
            "coding_agent",
            "q",
            parent_session_id="parent",
            isolation=isolation,
            repository=repository,
        )


def test_spawn_subagent_passes_the_isolation_on(runtime, repo):
    from app.data.action.spawn_subagent import spawn_subagent

    def end():
        (Path(sub_of(runtime).worktree.path) / "new.txt").write_text("n")
        return _end("added new.txt")

    def sub_of(runtime):
        return next(iter(runtime.manager.subagents.values()))

    runtime.llm.script(None, end)
    output = asyncio.run(
        spawn_subagent(
            {
                "agent_type": "coding_agent",
                "query": "Add new.txt.",
                "_session_id": "parent",
                "isolation": "worktree",
                "repository": str(repo / "a.txt"),
            }
        )
    )
    assert output["status"] == "completed"
    assert f"Branch: worktree-{output['child_task_id']}" in output["result"]
    assert not (repo / "new.txt").exists()

    missing = asyncio.run(
        spawn_subagent(
            {
                "agent_type": "coding_agent",
                "query": "q",
                "_session_id": "parent",
                "isolation": "worktree",
            }
        )
    )
    assert missing["status"] == "error" and "repository" in missing["message"]


# ── background tasks ─────────────────────────────────────────────────────────
#
# End to end with real processes: the sub-agent's run_shell goes on as a
# background task (a real python http.server), the real task_* actions
# control it, and a task still running when the sub-agent ends is stopped
# then, its result naming it.


@pytest.fixture
def tasks_runtime(runtime, monkeypatch):
    from agent_core.core.registry.action import ActionManagerRegistry

    # The task_* actions reach the registry through the global ActionManager.
    monkeypatch.setattr(
        ActionManagerRegistry, "_provider_factory", lambda: runtime.actions
    )
    # As AgentBase wires it: a chat's agent reaches its sub-agents' tasks.
    runtime.actions.background.configure(chat_of=runtime.manager.chat_of)
    return runtime


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _port_answers(port: int, *, up: bool, within: float = 15.0) -> bool:
    """Whether the port reaches the wanted state (answering or not) in time."""
    import urllib.request

    def answers() -> bool:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2):
                return True
        except Exception:
            return False

    loop = asyncio.get_running_loop()
    deadline = loop.time() + within
    while loop.time() < deadline:
        if await asyncio.to_thread(answers) == up:
            return True
        await asyncio.sleep(0.2)
    return False


def _server(port: int) -> dict:
    import sys

    return {
        "command": f'"{sys.executable}" -m http.server {port} --bind 127.0.0.1',
        "run_in_background": True,
        "wait_for_result": False,
    }


def _ends(runtime, sub_id, action_name):
    return [
        r.event
        for r in runtime.released[sub_id]
        if r.event.event_type is EventType.ACTION_END
        and r.event.action_name == action_name
    ]


def test_the_task_controls_are_registered_actions(registry):
    # CONTROL_ACTIONS names the actions of app/data/action/background_tasks.py.
    from agent_core.core.impl.action.background import CONTROL_ACTIONS

    for name in CONTROL_ACTIONS:
        assert registry.find_action_by_name(name), name


def test_a_sub_agent_ends_with_its_server_running_and_the_server_stops(
    tasks_runtime,
):
    runtime = tasks_runtime
    background = runtime.actions.background
    port = _free_port()
    sub = _spawn(runtime)
    seen = {}

    async def server_is_up_then_end():
        assert await _port_answers(port, up=True)
        seen["task"] = background.running(sub.id)[0]
        return _end("The server answered.")

    runtime.llm.script(
        sub.id, _reply(("run_shell", _server(port))), server_is_up_then_end
    )
    _run(runtime, sub)
    task = seen["task"]
    # Nothing holds it: it ends on its first sub_task_end.
    assert sub.status == "completed" and sub.iterations == 2
    # The call's own wait_for_result is kept.
    assert task.wait_for_result is False
    handle = next(
        r.event
        for r in runtime.released[sub.id]
        if r.event.event_type is EventType.ACTION_BACKGROUND
    )
    assert "If it is still running when you end, it is stopped" in handle.message
    # Stopped at its end, before its stream went: process tree gone.
    assert task.state == "stopped" and task.stop_reason.value == "starter_ended"
    assert [e.action_status for e in _ends(runtime, sub.id, "run_shell")] == ["stopped"]
    assert not background.running(sub.id)
    assert asyncio.run(_port_answers(port, up=False))
    # The result the spawning agent gets says what was stopped.
    assert sub.result == (
        f"The server answered.\n\nBackground task {task.id} (run_shell) was "
        "stopped when the sub-agent ended."
    )


def test_a_sub_agent_that_stops_its_server_reports_only_its_result(tasks_runtime):
    runtime = tasks_runtime
    background = runtime.actions.background
    port = _free_port()
    sub = _spawn(runtime)
    seen = {}

    async def server_is_up_then_stop():
        assert await _port_answers(port, up=True)
        seen["task"] = background.running(sub.id)[0]
        return _reply(("task_stop", {"task_id": seen["task"].id}))

    runtime.llm.script(
        sub.id,
        _reply(("run_shell", _server(port))),
        server_is_up_then_stop,
        _end("Started the server, it answered, then I stopped it."),
    )
    _run(runtime, sub)
    task = seen["task"]
    assert sub.status == "completed" and sub.iterations == 3
    assert task.state == "stopped" and task.stop_reason.value == "agent"
    assert asyncio.run(_port_answers(port, up=False))
    # Nothing ran at its end, so its result is its own report.
    assert sub.result == "Started the server, it answered, then I stopped it."


def test_a_sub_agent_waits_for_its_task_with_task_output(tasks_runtime):
    import sys

    runtime = tasks_runtime
    sub = _spawn(runtime)
    seen = {}
    command = f'"{sys.executable}" -c "import time; time.sleep(1); print(\'DONE\')"'

    def wait_for_it():
        seen["task"] = runtime.actions.background.running(sub.id)[0]
        return _reply(
            (
                "task_output",
                {"task_id": seen["task"].id, "block": True, "timeout_seconds": 30},
            )
        )

    runtime.llm.script(
        sub.id,
        _reply(("run_shell", {"command": command, "run_in_background": True})),
        wait_for_it,
        _end("It printed DONE."),
    )
    _run(runtime, sub)
    # One blocking call waited: no refusal, no polling turns.
    assert sub.status == "completed" and sub.iterations == 3
    assert seen["task"].state == "completed"
    output = _ends(runtime, sub.id, "task_output")[-1].action_output
    assert output["state"] == "completed" and "DONE" in output["output"]


def test_a_sub_agent_ended_by_an_error_stops_what_it_started(tasks_runtime):
    from agent_core.core.impl.llm.errors import LLMConsecutiveFailureError

    runtime = tasks_runtime
    port = _free_port()
    sub = _spawn(runtime)
    seen = {}

    async def fail_once_up():
        assert await _port_answers(port, up=True)
        seen["task"] = runtime.actions.background.running(sub.id)[0]
        return LLMConsecutiveFailureError(5)

    runtime.llm.script(sub.id, _reply(("run_shell", _server(port))), fail_once_up)
    _run(runtime, sub)
    assert sub.status == "failed"
    # Stopped before its stream went: the end is in its own stream.
    ended = _ends(runtime, sub.id, "run_shell")
    assert [e.action_status for e in ended] == ["stopped"]
    assert "the agent that started it ended" in ended[0].message
    # The result the spawning agent gets says what was stopped.
    assert sub.result.startswith("(sub-agent stopped on an error: ")
    assert sub.result.endswith(
        f"\n\nBackground task {seen['task'].id} (run_shell) was stopped when "
        "the sub-agent ended."
    )
    assert not runtime.actions.background.running(sub.id)
    assert asyncio.run(_port_answers(port, up=False))


# ── background sub-agents ────────────────────────────────────────────────────
#
# A sub-agent spawned with run_in_background leaves the
# background tasks it started running when it ends: its result reaches the
# spawning session at once (a note of its spawn_subagent task), and it
# continues when one of them ends or it is sent a message. Spawned through
# the real spawn_subagent action, from the "parent" session.


async def _spawn_in_background(runtime):
    parent = runtime.manager.session_manager.get("parent")
    workspace = Path(parent.workspace_dir)
    workspace.mkdir(parents=True, exist_ok=True)
    runtime.events.create_stream("parent", temp_dir=workspace)
    handle = await runtime.actions.execute_action(
        runtime.manager.action_library.retrieve_action("spawn_subagent"),
        context="",
        event_stream="",
        session_id="parent",
        input_data={
            "agent_type": "general_agent",
            "query": "Start the server and check it.",
            "run_in_background": True,
        },
    )
    return runtime.actions.background.get("parent", handle["task_id"])


def _parent_events(runtime, event_type):
    stream = runtime.events.get_stream_by_id("parent")
    return [
        r.event for r in list(stream.tail_events) if r.event.event_type is event_type
    ]


async def _until(check, within: float = 15.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + within
    while not check():
        assert loop.time() < deadline, "timed out"
        await asyncio.sleep(0.05)


def _server_is_up_then_end(runtime, port, seen):
    async def reply():
        assert await _port_answers(port, up=True)
        seen["sub"] = next(iter(runtime.manager.subagents.values()))
        seen["server"] = runtime.actions.background.running(seen["sub"].id)[0]
        return _end("The server answered.")

    return reply


def test_a_background_sub_agent_leaves_its_server_running_and_continues_when_it_ends(
    tasks_runtime,
):
    runtime = tasks_runtime
    port = _free_port()
    seen = {}
    runtime.llm.script(
        None,
        _reply(("run_shell", _server(port))),
        _server_is_up_then_end(runtime, port, seen),
        _end("The server was stopped."),
    )

    async def scenario():
        task = await _spawn_in_background(runtime)
        await _until(lambda: _parent_events(runtime, EventType.TASK_NOTIFICATION))
        # Its result reached the spawning session; it sleeps, the server runs.
        assert seen["sub"].status == "completed" and task.running
        # The spawning run has the result: it no longer waits for the task.
        assert task.wait_for_result is False
        assert await _port_answers(port, up=True)
        # The user stops the server: the sub-agent continues, then ends.
        await runtime.actions.background.stop(seen["server"], StopReason.USER)
        assert await task.wait(15)
        return task

    task = asyncio.run(scenario())
    sub, server = seen["sub"], seen["server"]
    note = _parent_events(runtime, EventType.TASK_NOTIFICATION)[0].message
    assert "Sub-agent result (completed): The server answered." in note
    assert f"{server.id} (run_shell) keep running" in note
    events = [r.event for r in runtime.released[sub.id]]
    handle = next(e for e in events if e.event_type is EventType.ACTION_BACKGROUND)
    assert "It keeps running after you end" in handle.message
    # Woken by the server's end, which its next request carried.
    assert [e.kind for e in events].count("subagent_resume") == 1
    woken = runtime.llm.sent[sub.id][2]["user"]
    assert "Sub-agent resumed." in woken and server.id in woken
    assert sub.iterations == 3
    # Its final result ends its task, in the spawning session's stream.
    assert task.state == "completed"
    assert task.result["result"] == "The server was stopped."
    ends = _parent_events(runtime, EventType.ACTION_END)
    assert [e.action_name for e in ends] == ["spawn_subagent"]
    assert not runtime.manager.subagents  # released


def test_a_background_sub_agent_continues_when_sent_a_message(tasks_runtime):
    runtime = tasks_runtime
    port = _free_port()
    seen = {}
    runtime.llm.script(
        None,
        _reply(("run_shell", _server(port))),
        _server_is_up_then_end(runtime, port, seen),
        lambda: _reply(("task_stop", {"task_id": seen["server"].id})),
        _end("Stopped it as you asked."),
    )

    async def scenario():
        task = await _spawn_in_background(runtime)
        await _until(lambda: _parent_events(runtime, EventType.TASK_NOTIFICATION))
        assert task.send("Stop the server now.")
        assert await task.wait(15)
        return task

    task = asyncio.run(scenario())
    sub, server = seen["sub"], seen["server"]
    assert "Stop the server now." in runtime.llm.sent[sub.id][2]["user"]
    assert server.state == "stopped" and server.stop_reason.value == "agent"
    assert asyncio.run(_port_answers(port, up=False))
    assert task.result["result"] == "Stopped it as you asked."


def test_the_spawning_agent_lists_and_stops_its_sub_agents_task(tasks_runtime):
    runtime = tasks_runtime
    port = _free_port()
    seen = {}
    runtime.llm.script(
        None,
        _reply(("run_shell", _server(port))),
        _server_is_up_then_end(runtime, port, seen),
        _end("The server was stopped."),
    )

    async def call(name, **params):
        return await runtime.actions.execute_action(
            runtime.manager.action_library.retrieve_action(name),
            context="",
            event_stream="",
            session_id="parent",
            input_data=params,
        )

    async def scenario():
        task = await _spawn_in_background(runtime)
        await _until(lambda: _parent_events(runtime, EventType.TASK_NOTIFICATION))
        # The spawning session's agent sees the sub-agent's server...
        listed = await call("task_list")
        server = seen["server"]
        rows = {row["task_id"]: row for row in listed["tasks"]}
        assert set(rows) == {task.id, server.id}
        assert rows[server.id]["session_id"] == seen["sub"].id
        # A shell task reads no messages: sending it one is an error.
        refused = await call("task_message", task_id=server.id, message="status?")
        assert refused["status"] == "error"
        assert "does not read messages" in refused["message"]
        # ...and stops it by its id; the sub-agent continues, then ends.
        stopped = await call("task_stop", task_id=server.id)
        assert stopped["state"] == "stopped"
        assert await task.wait(15)
        return task

    task = asyncio.run(scenario())
    server = seen["server"]
    assert server.stop_reason.value == "agent"
    assert asyncio.run(_port_answers(port, up=False))
    assert task.result["result"] == "The server was stopped."


def test_stopping_a_sleeping_background_sub_agent_stops_what_it_started(
    tasks_runtime,
):
    runtime = tasks_runtime
    port = _free_port()
    seen = {}
    runtime.llm.script(
        None,
        _reply(("run_shell", _server(port))),
        _server_is_up_then_end(runtime, port, seen),
    )

    async def scenario():
        task = await _spawn_in_background(runtime)
        await _until(lambda: _parent_events(runtime, EventType.TASK_NOTIFICATION))
        await runtime.actions.background.stop(task, StopReason.AGENT)
        return task

    task = asyncio.run(scenario())
    server = seen["server"]
    assert task.state == "stopped"
    assert server.state == "stopped" and server.stop_reason.value == "starter_ended"
    assert asyncio.run(_port_answers(port, up=False))
    assert not runtime.manager.subagents  # released


def test_stopping_a_background_sub_agent_kills_the_command_it_is_running(
    tasks_runtime,
):
    runtime = tasks_runtime
    port = _free_port()
    # A command in the sub-agent's turn: it would run until its timeout.
    runtime.llm.script(
        None, _reply(("run_shell", {"command": _server(port)["command"]}))
    )

    async def scenario():
        task = await _spawn_in_background(runtime)
        assert await _port_answers(port, up=True)
        await runtime.actions.background.stop(task, StopReason.AGENT)
        assert await _port_answers(port, up=False, within=5)
        await _until(lambda: not runtime.manager.subagents)
        return task

    task = asyncio.run(scenario())
    assert task.state == "stopped"


def test_stopping_the_spawning_run_kills_its_sub_agents_command(tasks_runtime):
    from agent_core.core.impl.action.cancellation import kill_session_processes
    from app.data.action.spawn_subagent import spawn_subagent

    runtime = tasks_runtime
    port = _free_port()
    runtime.llm.script(
        None, _reply(("run_shell", {"command": _server(port)["command"]}))
    )

    async def scenario():
        spawn = asyncio.ensure_future(
            spawn_subagent(
                {
                    "agent_type": "general_agent",
                    "query": "Start the server.",
                    "_session_id": "parent",
                }
            )
        )
        assert await _port_answers(port, up=True)
        # What stopping the chat does (SessionRuntime): cancel its turn and
        # kill its session's processes.
        spawn.cancel()
        await asyncio.to_thread(kill_session_processes, "parent")
        assert await _port_answers(port, up=False, within=5)
        await asyncio.wait({spawn}, timeout=15)
        assert spawn.done()

    asyncio.run(scenario())
    assert not runtime.manager.subagents


def test_a_background_sub_agent_with_nothing_running_ends_at_once(tasks_runtime):
    runtime = tasks_runtime
    runtime.llm.script(None, _end("Nothing needed starting."))

    async def scenario():
        task = await _spawn_in_background(runtime)
        assert await task.wait(15)
        return task

    task = asyncio.run(scenario())
    assert task.state == "completed"
    assert task.result["result"] == "Nothing needed starting."
    assert not _parent_events(runtime, EventType.TASK_NOTIFICATION)


# ── cheaper types: a reasoning ceiling and their own decision prompt ─────────


def test_a_type_runs_every_call_under_its_reasoning_ceiling(runtime, monkeypatch):
    from agent_core.core.impl.llm import interface as llm_interface

    name = _tiny(monkeypatch, reasoning="low")
    sub = _spawn(runtime, name)
    seen = []

    def reply():
        seen.append(llm_interface._reasoning_ceiling.get())
        return _end("ok")

    runtime.llm.script(sub.id, reply)
    _run(runtime, sub)
    assert seen and seen[0] is not None and seen[0].value == "low"
    # Outside the run, nothing is capped.
    assert llm_interface._reasoning_ceiling.get() is None


def test_a_type_without_a_ceiling_runs_at_the_chats_level(runtime, monkeypatch):
    from agent_core.core.impl.llm import interface as llm_interface

    name = _tiny(monkeypatch)
    sub = _spawn(runtime, name)
    seen = []

    def reply():
        seen.append(llm_interface._reasoning_ceiling.get())
        return _end("ok")

    runtime.llm.script(sub.id, reply)
    _run(runtime, sub)
    assert seen == [None]


def test_the_browser_agent_decides_on_its_own_lean_prompt(runtime):
    sub = _spawn(runtime, "browser_agent", query="Find the price of lamp 3.")
    try:
        runner = SubAgentRunner(runtime.manager, sub)
        instructions = runner.router.decision_instructions(sub.id)
        assert "up to 5 mini_browser_* actions" in instructions  # chains
        assert "write_file" not in instructions  # nothing it cannot do
        # Facts go in an optional "notes" line, which stays when Step
        # reasoning is off (Anthropic's default).
        assert '"notes"' in instructions
        from agent_core.core.prompts.action import without_reasoning

        assert '"notes"' in without_reasoning(instructions)
        assert '"actions": [' in instructions  # the reply keys every parser knows
        definition = get_subagent_definition("browser_agent")
        assert definition.reasoning == "low"
        assert "Close the extra tabs" not in definition.system_prompt
    finally:
        runtime.manager.release(sub.id)
