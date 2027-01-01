# -*- coding: utf-8 -*-
"""Decision replies on the Claude subscription are held to a schema (#575).

The router asks for DECISION_SCHEMA on its decision requests (and on no
other call, such as a fold's summary); the Claude Code client enforces it
with the CLI's --json-schema:

* the reply is the StructuredOutput call's input, returned as JSON text in
  the shape the router already parses;
* a reply the CLI rejected is written again (up to SCHEMA_MAX_TURNS turns),
  and only the attempt in progress is streamed: a new attempt restarts the
  sink, so nothing reaches it twice;
* when no reply matched, what the model wrote is returned as text so the
  router's own correction runs; with nothing written, the call fails as
  before;
* the request asks for that call, not for JSON text, so the first reply is
  one the CLI accepts;
* calls without a schema are sent and read exactly as before.
"""

from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace
from typing import List

import pytest

from agent_core.core.impl.action.reply_stream import ReplyStream
from agent_core.core.impl.llm.response_schema import (
    DECISION_SCHEMA,
    current_response_schema,
    response_schema,
)
from agent_core.core.impl.llm.streaming import (
    StreamRestarted,
    StreamSink,
    streaming_to,
)
from agent_core.core.models import claude_code_client as client_module
from agent_core.core.models.claude_code_client import (
    SCHEMA_MAX_TURNS,
    STRUCTURED_OUTPUT,
    ClaudeCodeClient,
    _content,
)
from craftos_integrations.llm_oauth import claude_code

from ..test_decision_retries import END_TURN, _LLM, _router, _Stream

SCHEMA = {
    "type": "object",
    "properties": {"greeting": {"type": "string"}},
    "required": ["greeting"],
}
FIRST = {"greeting": 7}  # rejected by the CLI: not a string
SECOND = {"greeting": "hi"}


# ─────────────────────────── CLI output lines ───────────────────────────


def _stream(inner: dict) -> dict:
    return {"type": "stream_event", "event": inner}


def _tool_use(index: int, tool_id: str) -> dict:
    return _stream(
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {
                "type": "tool_use",
                "id": tool_id,
                "name": STRUCTURED_OUTPUT,
                "input": {},
            },
        }
    )


def _json_delta(index: int, text: str) -> dict:
    return _stream(
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "input_json_delta", "partial_json": text},
        }
    )


def _assistant(*blocks: dict) -> dict:
    return {"type": "assistant", "message": {"content": list(blocks)}}


def _tool_result(tool_id: str, content: str, error: bool) -> dict:
    return {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": tool_id,
                    "content": content,
                    "is_error": error,
                }
            ]
        },
    }


def _result(**fields) -> dict:
    line = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "",
        "usage": {"input_tokens": 11, "output_tokens": 4},
    }
    line.update(fields)
    return line


def _attempt_lines(index: int, tool_id: str, value: dict) -> List[dict]:
    """One StructuredOutput call as the CLI streams it: a thinking block,
    stray text (not the reply), then the call's input in pieces."""
    text = json.dumps(value)
    return [
        _stream({"type": "message_start"}),
        _stream(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "hmm"},
            }
        ),
        _stream(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "NOT THE REPLY"},
            }
        ),
        _tool_use(index, tool_id),
        _json_delta(index, ""),
        *[_json_delta(index, text[i : i + 5]) for i in range(0, len(text), 5)],
        _assistant({"type": "tool_use", "name": STRUCTURED_OUTPUT, "input": value}),
    ]


RETRY_LINES = [
    {"type": "system", "subtype": "init"},
    *_attempt_lines(1, "t1", FIRST),
    _tool_result("t1", "Output does not match required schema: /greeting", True),
    *_attempt_lines(1, "t2", SECOND),
    _tool_result("t2", "Structured output provided successfully", False),
    _result(num_turns=3, structured_output=SECOND, result=json.dumps(SECOND)),
]


# ─────────────────────────── fakes ───────────────────────────


@pytest.fixture
def cli(monkeypatch):
    """Records each run's args; answers with ``cli.lines`` (and code)."""
    monkeypatch.setattr(claude_code, "has_credential", lambda: True)
    state = SimpleNamespace(lines=[], code=0, args=[], sent=[])

    def output():
        return "".join(json.dumps(line) + "\n" for line in state.lines)

    def run_cli(args, **kwargs):
        state.args.append(list(args))
        state.sent.append(kwargs["input"])
        return SimpleNamespace(returncode=state.code, stdout=output())

    def open_cli(args, **kwargs):
        state.args.append(list(args))
        return _Process(output(), state.code)

    monkeypatch.setattr(claude_code, "run_cli", run_cli)
    monkeypatch.setattr(claude_code, "open_cli", open_cli)
    return state


class _Process:
    def __init__(self, stdout: str, code: int) -> None:
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(stdout)
        self.stderr = io.StringIO("")
        self._code = code
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self):
        self.returncode = self._code
        return self._code

    def kill(self):
        self.returncode = -9


class _Collect(StreamSink):
    def __init__(self) -> None:
        self.cancelled = False
        self.parts: List[str] = []
        self.begins = 0
        self.since_begin: List[str] = []

    def on_begin(self) -> None:
        self.begins += 1
        self.since_begin = []

    def on_text(self, delta: str) -> None:
        self.parts.append(delta)
        self.since_begin.append(delta)


@pytest.fixture
def logs(monkeypatch):
    lines: List[tuple] = []
    monkeypatch.setattr(
        client_module,
        "logger",
        SimpleNamespace(
            debug=lambda message: lines.append(("debug", message)),
            warning=lambda message: lines.append(("warning", message)),
        ),
    )
    return lines


def _ask(schema=SCHEMA, sink=None):
    with streaming_to(sink), response_schema(schema):
        return ClaudeCodeClient().create(
            model="sonnet", messages=[{"role": "user", "content": "hi"}]
        )


def _flag(args: List[str], name: str):
    return args[args.index(name) + 1] if name in args else None


# ─────────────────────────── requests ───────────────────────────


def test_a_call_without_a_schema_is_sent_and_read_as_before(cli):
    cli.lines = [_result(result="plain answer")]
    reply = _ask(schema=None)
    (args,) = cli.args
    assert "--json-schema" not in args
    assert _flag(args, "--max-turns") == "1"
    assert reply.content[0].text == "plain answer"


def test_a_call_with_a_schema_asks_the_cli_to_enforce_it(cli, logs):
    cli.lines = [
        *_attempt_lines(1, "t1", SECOND),
        _result(structured_output=SECOND, result="ignored"),
    ]
    reply = _ask()
    (args,) = cli.args
    assert json.loads(_flag(args, "--json-schema")) == SCHEMA
    assert _flag(args, "--max-turns") == str(SCHEMA_MAX_TURNS) == "3"
    assert json.loads(reply.content[0].text) == SECOND
    assert reply.usage.input_tokens == 11 and reply.usage.output_tokens == 4
    assert ("debug", f"[CLAUDE CODE] {STRUCTURED_OUTPUT} attempts: 1 (success)") in logs


def test_the_preamble_asks_for_the_system_prompts_format_not_a_chat_reply():
    preamble = _content([{"role": "user", "content": "hi"}])[0]["text"]
    assert "format the system prompt asks for" in preamble
    assert "not as a message to the user" in preamble


def test_a_call_with_a_schema_asks_for_the_tool_the_cli_accepts(cli):
    """Asked for text, the model writes text, which the CLI rejects: the same
    reply is then written again in a second request."""
    cli.lines = [_result(structured_output=SECOND, result="plain answer")]
    _ask()
    _ask(schema=None)
    (asked, *conversation), (as_text, *same) = (
        json.loads(sent)["message"]["content"] for sent in cli.sent
    )
    assert f"by calling the {STRUCTURED_OUTPUT} tool" in asked["text"]
    assert "Never write that object as text" in asked["text"]
    assert "exactly the format" not in asked["text"]
    assert STRUCTURED_OUTPUT not in as_text["text"]
    assert conversation == same


# ─────────────────────────── retries ───────────────────────────


@pytest.mark.parametrize("streamed", [False, True])
def test_a_rejected_reply_written_again_returns_the_accepted_one(cli, logs, streamed):
    cli.lines = RETRY_LINES
    reply = _ask(sink=_Collect() if streamed else None)
    assert json.loads(reply.content[0].text) == SECOND
    assert ("debug", f"[CLAUDE CODE] {STRUCTURED_OUTPUT} attempts: 2 (success)") in logs
    assert not any(level == "warning" for level, _ in logs)


def test_only_the_attempt_in_progress_streams_and_a_new_one_restarts_the_sink(cli):
    cli.lines = RETRY_LINES
    sink = _Collect()
    _ask(sink=sink)
    # Once when the call starts, once more when the second attempt begins.
    assert sink.begins == 2
    assert "".join(sink.since_begin) == json.dumps(SECOND)
    # Stray text and thinking never reach the sink: only the calls' input.
    assert "".join(sink.parts) == json.dumps(FIRST) + json.dumps(SECOND)


def test_the_reply_stream_holds_only_the_accepted_attempt(cli):
    first = {"reasoning": "first try", "actions": "oops"}
    second = {
        "reasoning": "second try",
        "actions": [{"action_name": "end_turn", "parameters": {}}],
    }
    cli.lines = [
        *_attempt_lines(1, "t1", first),
        _tool_result("t1", "Output does not match required schema", True),
        *_attempt_lines(1, "t2", second),
        _result(structured_output=second),
    ]

    async def run():
        attempt = ReplyStream(session_id="s").begin_attempt()
        await asyncio.to_thread(_ask, DECISION_SCHEMA, attempt.sink)
        return attempt

    attempt = asyncio.run(run())
    assert attempt.parser.reasoning() == "second try"
    assert [record.obj for record in attempt.parser.actions] == second["actions"]


def test_a_new_attempt_after_actions_already_started_fails_the_call(cli):
    # The router keeps the started actions (ReplyAttempt.salvage) instead of
    # streaming a second reply into them.
    cli.lines = RETRY_LINES

    async def run():
        attempt = ReplyStream(session_id="s").begin_attempt()
        attempt._work_started = True
        return await asyncio.to_thread(_ask, SCHEMA, attempt.sink)

    with pytest.raises(StreamRestarted):
        asyncio.run(run())


# ─────────────────────────── fallback ───────────────────────────


@pytest.mark.parametrize(
    "final,code",
    [
        (
            _result(
                subtype="error_max_turns",
                is_error=True,
                errors=["Reached maximum number of turns (3)"],
            ),
            1,
        ),
        (_result(subtype="error_max_structured_output_retries", is_error=True), 1),
    ],
)
@pytest.mark.parametrize("streamed", [False, True])
def test_a_validation_failure_returns_the_models_last_attempt_for_correction(
    cli, logs, final, code, streamed
):
    cli.lines = [*_attempt_lines(1, "t1", FIRST), final]
    cli.code = code
    reply = _ask(sink=_Collect() if streamed else None)
    assert json.loads(reply.content[0].text) == FIRST
    assert any(level == "warning" for level, _ in logs)


def test_a_success_without_structured_output_returns_the_result_as_before(cli):
    cli.lines = [
        _assistant({"type": "text", "text": "Hello there!"}),
        _result(result="Hello there!"),
    ]
    assert _ask().content[0].text == "Hello there!"


USAGE_LIMIT = "You've hit your 5-hour limit · resets 11pm"


@pytest.mark.parametrize("code", [0, 1])
@pytest.mark.parametrize("streamed", [False, True])
def test_a_usage_limit_fails_the_call_instead_of_becoming_the_reply(
    cli, code, streamed
):
    # What the CLI wrote when the subscription hit its limit: the limit as
    # assistant text, then an is_error result, with no StructuredOutput call.
    cli.lines = [
        _assistant({"type": "text", "text": USAGE_LIMIT}),
        _result(is_error=True, result=USAGE_LIMIT),
    ]
    cli.code = code
    with pytest.raises(RuntimeError, match="5-hour limit"):
        _ask(sink=_Collect() if streamed else None)


@pytest.mark.parametrize(
    "lines,code",
    [
        (  # auth failure
            [
                _assistant(
                    {"type": "text", "text": "Invalid API key · Please run /login"}
                ),
                _result(is_error=True, result="Invalid API key · Please run /login"),
            ],
            1,
        ),
        (  # API error
            [
                _result(
                    subtype="error_during_execution",
                    is_error=True,
                    errors=["overloaded"],
                )
            ],
            1,
        ),
        ([_result(is_error=True, result="rate limited")], 0),
        # a schema-failure subtype, but the model never called StructuredOutput
        ([_result(subtype="error_max_turns", is_error=True, result="max turns")], 1),
        ([], 1),  # non-zero exit, no output
    ],
)
def test_any_other_failure_still_fails_the_call(cli, lines, code):
    cli.lines, cli.code = lines, code
    with pytest.raises(RuntimeError, match="Claude Code"):
        _ask()


# ─────────────────────────── the router ───────────────────────────


class _SchemaLLM(_LLM):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.schemas = []

    def _answer(self, system, user, metadata):
        self.schemas.append(current_response_schema())
        return super()._answer(system, user, metadata)


@pytest.mark.parametrize("sessions", [True, False])
@pytest.mark.parametrize("is_task", [True, False])
def test_every_decision_request_asks_for_the_decision_schema(
    monkeypatch, sessions, is_task
):
    llm = _SchemaLLM(["not json", END_TURN], sessions=sessions)
    router = _router(monkeypatch, llm, _Stream())
    asyncio.run(
        router._prompt_for_decision(
            "FULL",
            is_task=is_task,
            session_id="s1" if is_task else None,
            render_prompt=lambda up_to=None: "FULL",
            instructions="INSTR",
        )
    )
    # The first request and the correction, on whichever path they took.
    assert llm.schemas == [DECISION_SCHEMA, DECISION_SCHEMA]
    assert current_response_schema() is None


def test_a_folds_summary_is_asked_for_without_the_schema(monkeypatch):
    stream = _Stream()
    stream.synced = True  # the next request would be a delta
    llm = _SchemaLLM([END_TURN])
    llm.fits_context = lambda *args: False  # ... which does not fit: fold
    router = _router(monkeypatch, llm, stream)
    folds = []
    monkeypatch.setattr(
        router,
        "_fold",
        lambda *args, **kwargs: folds.append(current_response_schema()),
    )
    asyncio.run(
        router._prompt_for_decision(
            "FULL",
            is_task=True,
            session_id="s1",
            render_prompt=lambda up_to=None: "FULL",
            instructions="INSTR",
        )
    )
    assert folds == [None]
    assert llm.schemas == [DECISION_SCHEMA]


# ─────────────────────────── usage ───────────────────────────


def _request(message_id: str, value: dict, **usage) -> dict:
    return {
        "type": "assistant",
        "message": {
            "id": message_id,
            "usage": usage,
            "content": [
                {"type": "tool_use", "name": STRUCTURED_OUTPUT, "input": value}
            ],
        },
    }


# As the CLI reports a retry: each request's usage on its message, and the
# result line's summed over both.
RETRY_USAGE_LINES = [
    _request(
        "m1",
        FIRST,
        input_tokens=2,
        output_tokens=25,
        cache_creation_input_tokens=1271,
        cache_read_input_tokens=0,
    ),
    _tool_result("t1", "Output does not match required schema", True),
    _request(
        "m2",
        SECOND,
        input_tokens=2,
        output_tokens=24,
        cache_creation_input_tokens=104,
        cache_read_input_tokens=1271,
    ),
    _result(
        structured_output=SECOND,
        usage={
            "input_tokens": 4,
            "output_tokens": 102,
            "cache_creation_input_tokens": 1375,
            "cache_read_input_tokens": 1271,
        },
    ),
]


def test_a_retry_reports_the_last_requests_input_as_the_context_size(cli, logs):
    cli.lines = RETRY_USAGE_LINES
    usage = _ask().usage
    # The context the accepted reply was written in, not both requests' sum.
    assert (
        usage.input_tokens,
        usage.cache_creation_input_tokens,
        usage.cache_read_input_tokens,
    ) == (2, 104, 1271)
    assert usage.output_tokens == 102  # every attempt's output
    assert (
        "debug",
        "[CLAUDE CODE] 2 requests: reporting the last one's 1377 input tokens; "
        "the retries added 1273 more",
    ) in logs


def test_the_fold_decision_sees_the_context_size_after_a_retry(cli):
    from agent_core.core.impl.llm.transports import anthropic_messages

    cli.lines = RETRY_USAGE_LINES
    reported = []
    iface = SimpleNamespace(
        _anthropic_client=ClaudeCodeClient(),
        model="sonnet",
        temperature=0,
        provider="anthropic",
        _call_log_to_db=lambda *args, **kwargs: None,
        _report_usage_async=lambda *args: reported.append(args),
    )
    with response_schema(DECISION_SCHEMA):
        result = anthropic_messages.generate(iface, "system", "user", reasoning=None)
    assert json.loads(result["content"]) == SECOND
    # (service, provider, model, input, output, cached): the input is what
    # LLMInterface keeps as the session's last input tokens.
    ((_, _, _, input_tokens, output_tokens, cached),) = reported
    assert (input_tokens, output_tokens, cached) == (2 + 104 + 1271, 102, 1271)


def test_one_attempt_reports_the_result_lines_usage(cli):
    cli.lines = [
        _request("m1", SECOND, input_tokens=9, cache_read_input_tokens=1),
        _result(structured_output=SECOND),
    ]
    usage = _ask().usage
    assert (usage.input_tokens, usage.output_tokens) == (11, 4)
