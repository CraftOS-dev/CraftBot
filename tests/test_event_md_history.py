# -*- coding: utf-8 -*-
"""
A session's EVENT.md is its full history, like a Claude Code transcript: it is
never trimmed, every fold is recorded in it with the summary that replaced the
folded events, and an output the stream saved to a file is written as the same
pointer the agent got.

See agent_core/core/impl/event_stream/manager.py and event_stream.py.
"""

from agent_core.core.event_stream.event import EventType
from agent_core.core.impl.event_stream.event_stream import (
    EventStream,
    MAX_EVENT_INLINE_CHARS,
)
from agent_core.core.impl.event_stream import manager as manager_module
from agent_core.core.impl.event_stream.manager import EventStreamManager
from agent_core.core.session import MAIN_SESSION_ID
from agent_core.utils import file_utils

FIRST = "Task brief ORCHID-4471: migrate billing to Postgres 17."


class _FakeLLM:
    consecutive_failures = 0
    _max_consecutive_failures = 5

    def generate_response(self, user_prompt=None, prompt_name=None, **kw):
        return "SUMMARY OF OLD EVENTS"


def _session(tmp_path):
    ws = tmp_path / "s1"
    ws.mkdir()
    mgr = EventStreamManager(llm=_FakeLLM())
    stream = mgr.create_stream("s1", ws)
    return mgr, stream, ws / "EVENT.md"


def _long_task(mgr, events=60):
    mgr.log("user message", FIRST, event_type=EventType.USER_MESSAGE, task_id="s1")
    for i in range(events):
        mgr.log(
            "action_end",
            f"step {i}: " + "ok " * 400,
            event_type=EventType.ACTION_END,
            task_id="s1",
        )


def test_event_md_is_never_trimmed(tmp_path, monkeypatch):
    # A tiny trim threshold that would have cut EVENT.md many times over.
    monkeypatch.setattr(
        manager_module,
        "rotate_md_file_if_needed",
        lambda path: file_utils.rotate_md_file_if_needed(path, max_bytes=1000),
    )
    mgr, _, event_md = _session(tmp_path)
    _long_task(mgr)
    lines = event_md.read_text(encoding="utf-8").splitlines()
    assert lines[0].endswith(f"[user message]: {FIRST}")
    assert sum("[action_end]" in line for line in lines) == 60


def test_fold_is_recorded_with_its_summary(tmp_path):
    mgr, stream, event_md = _session(tmp_path)
    _long_task(mgr)
    stream.mark_delivered()
    assert stream.summarize_by_LLM(keep_tokens=500) > 0

    text = event_md.read_text(encoding="utf-8")
    # The folded events stay where they were; the fold is appended after them.
    assert text.splitlines()[0].endswith(f"[user message]: {FIRST}")
    marker = text[text.index("[summarization]: Folded ") :]
    assert (
        "from here the agent sees this summary instead:\nSUMMARY OF OLD EVENTS"
        in marker
    )
    # The agent's context no longer holds the first message.
    assert FIRST not in stream.to_prompt_snapshot()


def test_fold_without_summary_is_recorded(tmp_path):
    class _FailingLLM(_FakeLLM):
        def generate_response(self, *a, **kw):
            raise RuntimeError("down")

    ws = tmp_path / "s1"
    ws.mkdir()
    mgr = EventStreamManager(llm=_FailingLLM())
    stream = mgr.create_stream("s1", ws)
    _long_task(mgr)
    stream.mark_delivered()
    stream.summarize_by_LLM(keep_tokens=500)
    text = (ws / "EVENT.md").read_text(encoding="utf-8")
    assert "without a summary; the agent no longer sees them." in text


def test_main_stream_folds_are_recorded_once_wired(tmp_path):
    mgr = EventStreamManager(llm=_FakeLLM())
    main = mgr.create_stream(MAIN_SESSION_ID, tmp_path)
    mgr.log(
        "user message",
        FIRST,
        event_type=EventType.USER_MESSAGE,
        task_id=MAIN_SESSION_ID,
    )
    for i in range(60):
        mgr.log(
            "action_end",
            "ok " * 400,
            event_type=EventType.ACTION_END,
            task_id=MAIN_SESSION_ID,
        )
    main.mark_delivered()
    main.summarize_by_LLM(keep_tokens=500)
    assert "[summarization]: Folded " in (tmp_path / "EVENT.md").read_text(
        encoding="utf-8"
    )


def test_saved_output_is_a_pointer_in_event_md_only(tmp_path):
    mgr, stream, event_md = _session(tmp_path)
    big = "row," * (MAX_EVENT_INLINE_CHARS // 2)
    mgr.log(
        "agent message",
        big,
        event_type=EventType.AGENT_MESSAGE,
        action_name="http_request",
        task_id="s1",
    )
    pointer = stream.tail_events[-1].event.message
    assert "is saved in" in pointer

    md = event_md.read_text(encoding="utf-8")
    assert pointer in md and big not in md
    # The memory queue keeps the full text.
    assert big in (event_md.parent / "EVENT_UNPROCESSED.md").read_text(encoding="utf-8")


def test_short_output_is_written_as_before(tmp_path):
    mgr, _, event_md = _session(tmp_path)
    mgr.log("action_end", "  done  ", event_type=EventType.ACTION_END, task_id="s1")
    assert event_md.read_text(encoding="utf-8").endswith("[action_end]:   done  \n")


def test_bare_stream_folds_as_before():
    stream = EventStream(llm=_FakeLLM())
    assert stream.on_fold is None
    for i in range(60):
        stream.log("action_end", "ok " * 400)
    stream.mark_delivered()
    assert stream.summarize_by_LLM(keep_tokens=500) > 0
    assert stream.head_summary == "SUMMARY OF OLD EVENTS"
