# -*- coding: utf-8 -*-
"""
A long user message stays behind a file pointer the agent can act on (#441).

Observed in V1.4.2: a 26,014-character prompt showed in the chat, "Working..."
ran for a while, then disappeared with no reply. The event stream saves any
event over MAX_EVENT_INLINE_CHARS to a file and keeps a pointer, and the
pointer for a user message read "Action None completed. The output is too long
therefore is saved in ...". A synced session sends only new events, so that
pointer was all the model got of the request: it looked like an action result,
nothing in it was the request, and the agent could end the run without a word.
read_file, which it pointed to, cut each line at 2,000 characters, and looped
on a line longer than its 80,000-character output cap.

The message is still saved to a file, so a long one never fills the context.
Its pointer now says it is the user's request, shows its beginning and end,
and tells the agent to read the rest with read_file's char_offset mode, which
returns the saved text exactly. And a run woken by the user's own message that
ends without a reply is reminded once, then the user is told no reply came.

See agent_core/core/impl/event_stream/event_stream.py, app/data/action/
read_file.py and AgentBase._chase_missing_reply in app/agent_base.py.
"""

import asyncio
import json
import re
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from agent_core.core.event_stream.event import EventRecord, EventType
from agent_core.core.impl.action import router as router_module
from agent_core.core.impl.action.router import ActionRouter
from agent_core.core.impl.event_stream.event_stream import (
    MAX_EVENT_INLINE_CHARS,
    EventStream,
    user_message_for_query,
)
from agent_core.core.impl.llm.interface import LLMInterface
from agent_core.core.impl.llm import transports as _transports
from agent_core.core.trigger import Trigger
from agent_core.utils.token import count_tokens
from app import config as app_config
from app.agent_base import AgentBase
from app.data.action.read_file import read_file
from app.models.factory import ModelFactory
from app.triggers.runtime import _merge_triggers

SESSION = "chat_441"
MARKERS = ("BEGIN-MARK-7f3a", "MIDDLE-MARK-7f3a", "END-MARK-7f3a")
BEGIN, MIDDLE, END = MARKERS


def long_message(tag: str = "", size: int = 26_014, sep: str = " ") -> str:
    """One paragraph (a single line, unless ``sep`` breaks it) of ``size``
    characters with a marker at its beginning, middle and end; ``tag`` makes
    the markers distinct."""
    begin, middle, end = (m + tag for m in MARKERS)
    body = sep.join(["Context about our content operations and positioning."] * 9000)
    text = f"{begin} {body}"
    half = size // 2
    text = f"{text[:half]} {middle} {text[half:]}"
    text = text[: size - len(end) - 1] + f" {end}"
    assert len(text) == size
    return text


LONG = long_message()  # the size reported in #441


class _SummarizingLLM:
    consecutive_failures = 0
    _max_consecutive_failures = 5

    def generate_response(self, user_prompt=None, prompt_name=None, **kw):
        return "SUMMARY OF OLD EVENTS"


def _stream(tmp_path) -> EventStream:
    return EventStream(llm=_SummarizingLLM(), temp_dir=tmp_path / "events")


def _manager_over(es: EventStream) -> SimpleNamespace:
    """The EventStreamManager surface AgentBase uses, over one stream."""
    return SimpleNamespace(
        # to_memory is the manager's (EVENT_UNPROCESSED.md), not the stream's.
        log=lambda kind, message, task_id=None, to_memory=True, **kw: es.log(
            kind, message, **kw
        ),
        get_stream_by_id=lambda sid: es,
        has_stream=lambda sid: True,
    )


def _claim(es: EventStream, *texts: str, platform=None) -> None:
    """What react() does when a user-message trigger carrying ``texts`` is
    claimed: AgentBase._log_deferred_user_messages."""
    label = f"user message from platform: {platform}" if platform else "user message"
    trigger = SimpleNamespace(
        source="user_message",
        payload={
            "platform": platform,
            "queued_user_messages": [
                {"label": label, "content": t, "display": t} for t in texts
            ],
        },
    )
    agent = AgentBase.__new__(AgentBase)
    agent.event_stream_manager = _manager_over(es)
    agent.state_manager = SimpleNamespace(bump_event_stream=lambda: None)
    asyncio.run(agent._log_deferred_user_messages(trigger, SESSION))


def _saved_path(pointer: str) -> str:
    return re.search(r"saved in full to (.+?)\]\n", pointer).group(1)


def _read_as_told(pointer: str) -> tuple[str, int]:
    """Do what the pointer tells the agent: read_file the saved file from
    char_offset 0, then from each char_offset the footer gives. Returns the
    text read (footers removed) and the number of calls."""
    path = _saved_path(pointer)
    assert f'file_path "{path}" and char_offset 0' in pointer
    text, offset, calls = "", 0, 0
    while True:
        result = read_file({"file_path": path, "char_offset": offset})
        calls += 1
        assert result["status"] == "success"
        content = result["content"]
        footer = re.search(r"\n\[read_file: [^\]]*\]\Z", content)
        if footer:
            content = content[: footer.start()]
        text += content
        assert len(content) == result["chars_returned"]
        if not result["has_more"]:
            return text, calls
        offset = int(re.search(r"char_offset=(\d+)", footer.group(0)).group(1))


# --- The stream: a typed pointer with the message's beginning and end ---------


def test_a_long_user_message_is_saved_to_a_file_behind_a_typed_pointer(tmp_path):
    es = _stream(tmp_path)
    es.log("user message", LONG, event_type=EventType.USER_MESSAGE)

    pointer = es.tail_events[-1].event
    assert pointer.message.startswith(
        "[Long user message: 26,014 characters, saved in full to "
    )
    assert "Action None" not in pointer.message
    assert "the user's own message: their request to you" in pointer.message
    # Its beginning and end are in the stream; the rest is only in the file.
    assert BEGIN in pointer.message and END in pointer.message
    assert MIDDLE not in pointer.message
    assert len(pointer.message) < 5_000
    meta = pointer.externalized
    assert (meta["content"], meta["chars"]) == ("user_message", 26_014)
    assert meta["path"] == _saved_path(pointer.message)
    with open(meta["path"], encoding="utf-8", newline="") as f:
        assert f.read() == LONG
    # Persisted with the stream (session storage), and loaded back.
    record = es.tail_events[-1]
    assert EventRecord.from_dict(record.to_dict()).event.externalized == meta


@pytest.mark.parametrize(
    "text",
    [
        LONG,
        long_message(size=90_004),  # one line longer than read_file's output cap
        long_message(sep="\r\n"),  # Windows line breaks, kept as sent
        long_message(size=400_000, sep="\n"),  # far past any inline limit
    ],
    ids=["26014-one-line", "90004-one-line", "crlf-lines", "400000-lines"],
)
def test_reading_the_file_as_the_pointer_says_returns_the_exact_message(tmp_path, text):
    es = _stream(tmp_path)
    _claim(es, text)

    pointer = es.tail_events[-1].event.message
    read, calls = _read_as_told(pointer)

    assert read == text
    assert calls == -(-len(text) // 80_000)  # whole pages of 80,000 characters


def test_the_stream_keeps_only_the_pointer_however_long_the_message(tmp_path):
    """The point of the file: a message far larger than the context window
    costs the stream a few thousand characters, and stays that way."""
    es = _stream(tmp_path)
    _claim(es, long_message(size=400_000, sep="\n"))

    events = [r for r in es.tail_events if r.event.kind != "datetime"]
    assert [r.event.kind for r in events] == ["user message"]
    assert count_tokens(events[0].event.message) < 2_000
    assert es.collapse_undelivered_oversize() == 0  # nothing left to shrink


def test_short_user_messages_stay_inline(tmp_path):
    es = _stream(tmp_path)
    _claim(es, "  hello there  ")

    assert es.tail_events[-1].event.message == "hello there"
    assert es.tail_events[-1].event.externalized is None


def test_a_batch_gets_a_pointer_and_a_file_per_message(tmp_path):
    es = _stream(tmp_path)
    first, second = long_message("-one"), long_message("-two", size=40_000)

    _claim(es, first, second)

    pointers = [r.event for r in es.tail_events if r.event.kind == "user message"]
    assert len(pointers) == 2
    assert pointers[0].externalized["path"] != pointers[1].externalized["path"]
    assert [_read_as_told(p.message)[0] for p in pointers] == [first, second]


def test_a_fold_takes_a_pointer_like_any_event(tmp_path):
    es = _stream(tmp_path)
    _claim(es, LONG)
    for text in ("done", "anything else?", "no"):  # past the pinned newest two
        es.log("agent message", text, event_type=EventType.AGENT_MESSAGE)
    es.mark_delivered()

    es.summarize_by_LLM(keep_tokens=10)

    assert not any(r.event.kind == "user message" for r in es.tail_events)


# --- Other long events --------------------------------------------------------


def test_large_action_output_still_moves_to_a_file(tmp_path):
    es = _stream(tmp_path)
    output = "row of tool output " * 2000
    es.log(
        "action_end", output, event_type=EventType.ACTION_END, action_name="run_shell"
    )

    event = es.tail_events[-1].event
    assert event.message.startswith(
        "Action run_shell completed. The output is too long"
    )
    assert "'read_file'" in event.message and "'grep_files'" in event.message
    assert "char_offset" in event.message
    assert event.externalized["content"] == "output"


def test_retrieval_outputs_and_schemas_stay_inline_until_delivered(tmp_path):
    es = _stream(tmp_path)
    big = "matched line " * 3000
    es.log("action_end", big, event_type=EventType.ACTION_END, action_name="read_file")
    es.log("schemas", "schema " * 4000, event_type=EventType.ACTION_SCHEMAS)
    assert es.tail_events[-2].event.message == big.strip()

    # The router's last resort still collapses a retrieval output it cannot send.
    assert es.collapse_undelivered_oversize() > 0
    assert es.tail_events[-2].event.message.startswith("Action read_file completed.")
    assert es.tail_events[-1].event.message.startswith("schema schema")


def test_an_event_without_an_action_no_longer_claims_one_completed(tmp_path):
    es = _stream(tmp_path)
    pointer = es._externalize_message("x" * 20_000)
    es.log("agent message", "y" * 20_000, event_type=EventType.AGENT_MESSAGE)

    assert "Action None" not in pointer
    assert pointer.startswith("The content of this event is too long")
    assert es.tail_events[-1].event.message.startswith(
        "The content of this agent message event is too long"
    )


# --- read_file: lines too long to read by line --------------------------------


def test_read_file_by_line_sends_a_line_past_the_cap_to_char_offset(tmp_path):
    """An agent that raised max_line_length to see a long line whole was told
    "continue with offset=1" for line 2, forever: no read could return it."""
    path = tmp_path / "saved.txt"
    first = "short first line\n"
    huge = long_message(size=90_004)
    path.write_text(first + huge, encoding="utf-8", newline="")

    result = read_file(
        {"file_path": str(path), "offset": 1, "max_line_length": 200_000}
    )

    assert result["lines_returned"] == 0
    assert f"char_offset={len(first)}" in result["content"]
    assert "continue with offset" not in result["content"]
    assert f"char_offset={len(first)}" in result["message"]
    rest = read_file({"file_path": str(path), "char_offset": len(first)})
    assert rest["content"].startswith(BEGIN)
    assert rest["has_more"] is True


def test_read_file_points_truncated_lines_to_char_offset(tmp_path):
    path = tmp_path / "saved.txt"
    path.write_text(LONG, encoding="utf-8")

    result = read_file({"file_path": str(path)})

    assert result["truncated_lines"] == 1
    assert "read them whole with char_offset" in result["content"]


def test_read_file_by_character_past_the_end(tmp_path):
    path = tmp_path / "saved.txt"
    path.write_text("abc", encoding="utf-8")

    whole = read_file({"file_path": str(path), "char_offset": 0})
    past = read_file({"file_path": str(path), "char_offset": 9})

    assert (whole["content"], whole["has_more"]) == ("abc", False)
    assert past["content"].startswith("\n[read_file: char_offset 9 is at or past")
    assert past["has_more"] is False


# --- The turn's instruction refers to a long message --------------------------


def _chat(payload: dict):
    """The trigger AgentBase._handle_chat_message emits for ``payload``."""
    specs = []

    async def emit(spec):
        specs.append(spec)

    agent = AgentBase.__new__(AgentBase)
    agent.llm = SimpleNamespace(reset_failure_counter=lambda: None)
    agent.session_manager = SimpleNamespace(
        get=lambda sid: SimpleNamespace(
            id=sid, agent_app_project_id=None, type=None, title="t"
        )
    )
    agent.trigger_service = SimpleNamespace(emit=emit)
    asyncio.run(agent._handle_chat_message({"session_id": SESSION, **payload}))
    return specs[0]


def _query_for(text: str) -> str:
    return _chat({"text": text}).description


def test_the_query_refers_to_a_long_message_instead_of_repeating_it():
    query = _query_for(LONG)

    assert not any(m in query for m in MARKERS)
    assert "a long message (26,014 characters), in the user message event" in query
    assert _query_for("short " + BEGIN).endswith("short " + BEGIN)


def test_the_stream_copy_decides_whether_the_query_refers():
    """An Agent App session appends a note to the stream copy: a message just
    under the limit can be saved to a file all the same."""
    text = "x" * (MAX_EVENT_INLINE_CHARS - 10)

    assert user_message_for_query(text) == text
    referred = user_message_for_query(text, text + "\n\n" + "note " * 10)
    assert referred.startswith("[a long message (15,990 characters)")


def test_a_batch_checklist_refers_to_a_long_message():
    def user_trigger(text):
        return Trigger(
            fire_at=0,
            priority=3,
            next_action_description="d",
            session_id=SESSION,
            payload={
                "queued_user_messages": [
                    {"label": "user message", "content": text, "display": text}
                ]
            },
            source="user_message",
        )

    merged = _merge_triggers(user_trigger("short one"), [user_trigger(LONG)])

    assert "[user message] short one" in merged.next_action_description
    assert not any(m in merged.next_action_description for m in MARKERS)
    assert "a long message (26,014 characters)" in merged.next_action_description


# --- Router: what the model is sent -------------------------------------------


class _ContextEngine:
    """The stream accessors of the real ContextEngine, over one EventStream."""

    def __init__(self, stream: EventStream):
        self.stream = stream

    def get_compiled_actions(self, session_id=None):
        return []

    def get_session_state(self, session_id=None):
        return ""

    def make_prompt(self, user_flags=None, system_flags=None):
        return "SYSTEM PROMPT", None

    def get_event_stream(self, session_id=None, up_to=None):
        return self.stream.to_prompt_snapshot(up_to=up_to)

    def get_event_stream_delta(self, call_type, session_id=None, up_to=None):
        delta, has_delta = self.stream.get_delta_events(call_type, up_to=up_to)
        return (delta, True) if has_delta else ("", False)

    def mark_event_stream_synced(self, call_type, session_id=None, up_to=None):
        self.stream.mark_session_synced(call_type, up_to=up_to)

    def reset_event_stream_sync(self, call_type, session_id=None, reason=""):
        self.stream.reset_session_sync(call_type, reason=reason)


def _router_over(es: EventStream, llm, monkeypatch) -> ActionRouter:
    """The real ActionRouter, deciding over ``es`` with ``llm``."""
    monkeypatch.setattr(
        router_module,
        "get_event_stream_manager",
        lambda: SimpleNamespace(get_stream_by_id=lambda sid: es),
    )
    router = ActionRouter(None, llm, _ContextEngine(es))
    router._validate_parallel_actions = lambda actions, *a, **k: actions
    return router


def _turn(router: ActionRouter, query: str):
    return asyncio.run(router.select_action_in_session(query=query, session_id=SESSION))


def _user_turn(router, es, *texts):
    """A turn answering ``texts``: claimed into the stream, then decided."""
    _claim(es, *texts)
    return _turn(router, _query_for(texts[-1]))


def _real_llm_interface() -> LLMInterface:
    """A real LLMInterface on an OpenAI-compatible provider, with a session
    history."""
    ctx = {
        "provider": "grok",
        "model": "grok-3",
        "client": object(),
        "gemini_client": None,
        "remote_url": None,
        "byteplus": None,
        "anthropic_client": None,
        "bedrock_client": None,
        "initialized": True,
        "auth_mode": "api_key",
    }
    with patch.object(ModelFactory, "create", return_value=ctx):
        iface = LLMInterface(
            provider="grok", model="grok-3", api_key="k", base_url="", max_tokens=8000
        )
    iface.create_session_cache(SESSION, "action_selection", "SYSTEM PROMPT")
    return iface


@pytest.fixture
def provider(tmp_path, monkeypatch):
    """The real router and LLMInterface over one stream. ``sent`` gets each
    request's messages exactly as handed to the provider transport, which
    answers with what a model told to read the file would do."""
    es = _stream(tmp_path)
    sent: list = []

    def generate_openai(self, system_prompt, user_prompt, messages_override=None, **kw):
        messages = [dict(m) for m in messages_override or []] or [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        sent.append(messages)
        found = re.search(r"saved in full to (.+?)\]\n", _payload(messages))
        action = (
            {
                "action_name": "read_file",
                "parameters": {"file_path": found.group(1), "char_offset": 0},
            }
            if found
            else {"action_name": "send_message", "parameters": {"message": "ok"}}
        )
        decision = {"reasoning": "r", "actions": [action]}
        return {"content": json.dumps(decision), "tokens_used": 1}

    monkeypatch.setattr(LLMInterface, "_generate_openai", generate_openai)
    monkeypatch.setitem(_transports.TRANSPORTS, "chat_completions", generate_openai)
    settings = {
        "model": {"context_window": 128000},
        "context": {"keep_recent_tokens": 20000},
    }
    monkeypatch.setattr(app_config, "get_settings", lambda *a, **k: settings)

    def build():
        return _router_over(es, _real_llm_interface(), monkeypatch)

    return es, build, sent


def _payload(messages) -> str:
    return "\n".join(str(m.get("content", "")) for m in messages)


def test_a_new_chat_hands_the_provider_the_pointer_not_the_whole_message(provider):
    es, build, sent = provider
    router = build()

    decisions = _user_turn(router, es, LONG)

    payload = _payload(sent[-1])
    assert [payload.count(m) for m in MARKERS] == [1, 0, 1]
    assert payload.count("[Long user message: 26,014 characters") == 1
    assert "Action None completed" not in payload
    assert decisions[0]["action_name"] == "read_file"
    path = decisions[0]["parameters"]["file_path"]
    assert _read_as_told(es.tail_events[-1].event.message)[0] == LONG
    assert path == es.tail_events[-1].event.externalized["path"]


def test_an_established_chat_hands_the_provider_the_new_pointer(provider):
    """#441 itself: a synced session sends only new events. The new event is
    a pointer that says it is the user's request and how to read it."""
    es, build, sent = provider
    router = build()
    _user_turn(router, es, "earlier question about pricing")
    es.log("agent message", "earlier answer", event_type=EventType.AGENT_MESSAGE)
    _turn(router, "Perform the next best action")

    decisions = _user_turn(router, es, LONG)

    new_turn = str(sent[-1][-1]["content"])
    assert "earlier question about pricing" not in new_turn  # a delta, not a resend
    assert "[Long user message: 26,014 characters" in new_turn
    assert BEGIN in new_turn and END in new_turn
    assert "char_offset 0" in new_turn
    assert "Action None completed" not in _payload(sent[-1])
    assert decisions[0]["action_name"] == "read_file"


# --- A run woken by the user's own message ends with a reply ------------------


def test_the_users_own_messages_owe_a_reply_and_a_third_partys_do_not():
    typed = _chat({"text": "hi"}).payload
    own = _chat(
        {
            "text": "hi",
            "platform": "whatsapp",
            "external_event": True,
            "is_self_message": True,
        }
    ).payload
    other = _chat(
        {
            "text": "hi",
            "platform": "whatsapp",
            "external_event": True,
            "is_self_message": False,
        }
    ).payload

    assert AgentBase._owes_reply(typed) is True
    assert AgentBase._owes_reply(own) is True
    assert AgentBase._owes_reply(other) is False
    assert AgentBase._owes_reply({"run_source": "schedule"}) is False


def test_answered_last_user_message(tmp_path):
    es = _stream(tmp_path)
    assert es.answered_last_user_message() is True  # nothing to answer
    es.log("user message", "hi", event_type=EventType.USER_MESSAGE)
    es.log("action_start", "read_file", event_type=EventType.ACTION_START)
    assert es.answered_last_user_message() is False
    es.log("agent message", "hello", event_type=EventType.AGENT_MESSAGE)
    assert es.answered_last_user_message() is True
    es.log("user message", "and?", event_type=EventType.USER_MESSAGE)
    assert es.answered_last_user_message() is False


def _ending_turn(monkeypatch, es, payload, *, awaiting_answer=False, output=None):
    """AgentBase._finalize_turn for a turn whose actions end the run."""
    from app.agent_app import framework_host

    monkeypatch.setattr(framework_host, "get_host", lambda: None)
    agent = types.SimpleNamespace(
        state_manager=types.SimpleNamespace(bump_event_stream=Mock()),
        session_manager=types.SimpleNamespace(touch_session=Mock()),
        event_stream_manager=_manager_over(es),
        trigger_service=types.SimpleNamespace(emit=AsyncMock()),
        _on_run_end=AsyncMock(),
        _display_react_error=AsyncMock(),
        _run_key=AgentBase._run_key,
        _run_waits_for=lambda session_id, run_key: [],
    )
    agent._chase_missing_reply = lambda session, trigger: (
        AgentBase._chase_missing_reply(agent, session, trigger)
    )
    session = types.SimpleNamespace(id=SESSION)
    trigger = types.SimpleNamespace(payload=payload)
    asyncio.run(
        AgentBase._finalize_turn(
            agent,
            session,
            trigger,
            {"run_ends": True, "awaiting_answer": awaiting_answer, **(output or {})},
        )
    )
    return agent


def test_a_run_ending_without_a_reply_is_reminded_once(tmp_path, monkeypatch):
    es = _stream(tmp_path)
    _claim(es, LONG)
    es.log("action_start", "end_turn", event_type=EventType.ACTION_START)

    agent = _ending_turn(monkeypatch, es, {"reply_owed": True, "run_key": "r1"})

    agent._on_run_end.assert_not_awaited()
    spec = agent.trigger_service.emit.await_args.args[0]
    assert spec.source == "run_continuation"
    assert spec.payload == {"reply_owed": True, "run_key": "r1", "reply_nudged": True}
    reminder = es.tail_events[-1].event
    assert reminder.event_type is EventType.INTERNAL
    assert "without replying to the user's latest message" in reminder.message
    agent._display_react_error.assert_not_awaited()


def test_a_turn_redone_after_a_crash_is_not_asked_for_its_reply_again(
    tmp_path, monkeypatch
):
    # Its message went out before the crash; the redone turn logged the user's
    # message once more and skipped the send.
    es = _stream(tmp_path)
    _claim(es, LONG)

    replay = {"end_turn": True, "_idempotent_replay": True}
    for output in (replay, {"parallel_results": [{"status": "ok"}, replay]}):
        agent = _ending_turn(monkeypatch, es, {"reply_owed": True}, output=output)

        agent.trigger_service.emit.assert_not_awaited()
        agent._on_run_end.assert_awaited_once()
        agent._display_react_error.assert_not_awaited()


def test_a_second_end_without_a_reply_tells_the_user(tmp_path, monkeypatch):
    es = _stream(tmp_path)
    _claim(es, LONG)

    agent = _ending_turn(
        monkeypatch, es, {"reply_owed": True, "reply_nudged": True, "run_key": "r1"}
    )

    agent.trigger_service.emit.assert_not_awaited()
    agent._on_run_end.assert_awaited_once()
    info = agent._display_react_error.await_args.args[1]
    assert agent._display_react_error.await_args.kwargs == {"critical": False}
    assert info.code == "NO_REPLY"
    assert "without replying" in info.message


@pytest.mark.parametrize(
    ("payload", "awaiting_answer", "replied"),
    [
        ({"reply_owed": True}, False, True),  # it replied
        ({"reply_owed": True}, True, False),  # it asked a question and waits
        ({"run_source": "schedule"}, False, False),  # nobody's message to answer
    ],
    ids=["replied", "awaiting-answer", "not-owed"],
)
def test_runs_that_owe_nothing_end_as_before(
    tmp_path, monkeypatch, payload, awaiting_answer, replied
):
    es = _stream(tmp_path)
    _claim(es, "please check the report")
    if replied:
        es.log("agent message", "Done.", event_type=EventType.AGENT_MESSAGE)

    agent = _ending_turn(monkeypatch, es, payload, awaiting_answer=awaiting_answer)

    agent.trigger_service.emit.assert_not_awaited()
    agent._display_react_error.assert_not_awaited()
    agent._on_run_end.assert_awaited_once()
