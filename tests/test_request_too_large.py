# -*- coding: utf-8 -*-
"""A chat whose history no longer fits the model recovers by itself.

The local token count can be well under the provider's (about 1.6 times for
current Claude models), so a history sent whole, e.g. after a model switch,
can pass our own check and be refused. Only OpenAI's refusal was recognized:
on every other provider each later message was refused the same way.

* a refusal for size is recognized in every provider's own words;
* the router then shortens the history and asks again, and a history too
  large for one summary call is summarized in parts, so nothing is dropped;
* when nothing is left to shorten, the run stops and says why;
* the size of a session is the provider's last real count plus its reply; a
  failed call does not replace it.
"""

import asyncio
import re
from types import SimpleNamespace

import httpx
import pytest

from tests import test_context_budget as budget
from agent_core.core.errors import ErrorCategory
from agent_core.core.impl.action import router as router_module
from agent_core.core.impl.event_stream.event_stream import EventStream
from agent_core.core.impl.llm import LLMCallType
from agent_core.core.impl.llm.errors import (
    LLMConsecutiveFailureError,
    LLMContextOverflowError,
    classify_llm_error,
)
from agent_core.core.prompts import EVENT_STREAM_SUMMARIZATION_PROMPT
from agent_core.utils.token import count_tokens
from tests.test_decision_retries import _StreamContext

anthropic = pytest.importorskip("anthropic")
openai = pytest.importorskip("openai")

ACTION = LLMCallType.ACTION_SELECTION
SUMMARY_PROMPT = EVENT_STREAM_SUMMARIZATION_PROMPT.lstrip()[:40]


def _refusal(message, *, sdk=openai, status=400, **body):
    request = httpx.Request("POST", "http://provider")
    error = {429: sdk.RateLimitError, 400: sdk.BadRequestError}.get(
        status, sdk.APIStatusError
    )
    return error(
        message,
        response=httpx.Response(status, request=request),
        body={"message": message, "type": "invalid_request_error", **body},
    )


# ── recognizing it ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "provider, message",
    [
        ("anthropic", "prompt is too long: 1190105 tokens > 1000000 maximum"),
        (
            "anthropic",
            "input length and `max_tokens` exceed context limit: 970000 + 50000 > 1000000",
        ),
        (
            "openai",
            "Your input exceeds the context window of this model. Please adjust "
            "your input and try again.",
        ),
        (
            "deepseek",
            "This model's maximum context length is 1048576 tokens. However, you "
            "requested 1190105 tokens (1140105 in the messages, 50000 in the completion).",
        ),
        ("grok", "This model's maximum prompt length is 1000000 but the request"),
        ("qwen", "Range of input length should be [1, 991808]"),
        ("minimax", "invalid params, context window exceeds limit (2013)"),
        (
            "moonshot",
            "Invalid request: Your request exceeded model token limit: 262144",
        ),
        ("glm", "Prompt exceeds max length"),
        ("groq", "Please reduce the length of the messages or completion."),
        (
            "llamacpp",
            "the request exceeds the available context size, try increasing it",
        ),
        (
            "lmstudio",
            "The number of tokens to keep from the initial prompt is greater "
            "than the context length.",
        ),
        ("llamacpp", "Context size has been exceeded."),
        (
            "together",
            "Input length 131393 exceeds the maximum allowed input length of "
            "131040 tokens.",
        ),
        (
            "vllm",
            "The engine prompt length 40000 exceeds the max_model_len 32768. "
            "Please reduce prompt.",
        ),
        (
            "huggingface",
            "Input validation error: `inputs` tokens + `max_new_tokens` must be "
            "<= 4096. Given: 5000 `inputs` tokens and 100 `max_new_tokens`",
        ),
        (
            "huggingface",
            "Input validation error: `inputs` must have less than 4095 tokens.",
        ),
        ("deepseek", "输入过长"),
    ],
)
def test_every_providers_refusal_for_size_is_recognized(provider, message):
    sdk = anthropic if provider == "anthropic" else openai
    info = classify_llm_error(_refusal(message, sdk=sdk), provider=provider)
    assert info.category is ErrorCategory.CONTEXT_OVERFLOW
    assert info.message.startswith("Too long for this model.")
    assert info.message.endswith("choose a model with a larger context window.")


@pytest.mark.parametrize(
    "provider, message",
    [
        ("anthropic", "Claude Code inference failed: Prompt is too long"),
        (
            "gemini",
            "Gemini API error 400: The input token count (1190105) exceeds the "
            "maximum number of tokens allowed (1048576).",
        ),
        ("bedrock", "ValidationException: Input is too long for requested model."),
        ("byteplus", "Input length 240000 exceeds the maximum length 229376"),
    ],
)
def test_it_is_recognized_in_errors_without_a_type(provider, message):
    info = classify_llm_error(RuntimeError(message), provider=provider)
    assert info.category is ErrorCategory.CONTEXT_OVERFLOW


def test_a_payload_too_large_status_needs_no_words():
    info = classify_llm_error(_refusal("no body", status=413), provider="cerebras")
    assert info.category is ErrorCategory.CONTEXT_OVERFLOW


@pytest.mark.parametrize(
    "error, category",
    [
        (
            _refusal(
                "max_tokens is too large: 50000. This model supports at most 16384 "
                "completion tokens"
            ),
            ErrorCategory.BAD_REQUEST,
        ),
        (
            _refusal("Request too large on tokens per min (TPM)", status=429),
            ErrorCategory.RATE_LIMIT,
        ),
        (_refusal("Unsupported parameter: 'top_k'"), ErrorCategory.BAD_REQUEST),
        (_refusal("Incorrect API key provided"), ErrorCategory.AUTH),
    ],
)
def test_other_refusals_keep_their_category(error, category):
    assert classify_llm_error(error, provider="openai").category is category


# ── recovering from it ───────────────────────────────────────────────────────


class _Claude:
    """Counts tokens as Claude does against the local count, and refuses what
    does not fit its window."""

    RATIO, WINDOW = 1.6, 20_000

    def __init__(self):
        self.messages = self
        self.refused = 0
        self.summarized = []

    def create(self, *, messages, system="", **kwargs):
        texts = [str(system)] if system else []
        for message in messages:
            content = message["content"]
            blocks = [content] if isinstance(content, str) else content
            texts += [b if isinstance(b, str) else b["text"] for b in blocks]
        text = "\n".join(texts)
        size = int(count_tokens(text) * self.RATIO)
        if size > self.WINDOW:
            self.refused += 1
            raise _refusal(
                f"prompt is too long: {size} tokens > {self.WINDOW} maximum",
                sdk=anthropic,
            )
        summary = text.lstrip().startswith(SUMMARY_PROMPT)
        if summary:
            self.summarized.append(text)
        return SimpleNamespace(
            content=[
                SimpleNamespace(
                    type="text",
                    text=f"SUMMARY {len(self.summarized)}"
                    if summary
                    else '{"actions": [{"action_name": "end_turn", "parameters": {}}]}',
                )
            ],
            stop_reason="end_turn",
            usage=SimpleNamespace(
                input_tokens=size,
                output_tokens=9,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=0,
            ),
        )


def _chat(monkeypatch, claude):
    iface = budget._make("anthropic", "claude-sonnet-5-5", claude)
    monkeypatch.setattr(iface, "_context_limits", lambda: (claude.WINDOW, None))
    monkeypatch.setattr(iface, "_output_reservation", lambda reasoning: 2_000)
    monkeypatch.setattr("app.config.get_keep_recent_tokens", lambda: 1_000)
    iface.create_session_cache("s1", ACTION, "SYSTEM")
    stream = EventStream(llm=iface, temp_dir=None)
    manager = SimpleNamespace(get_stream_by_id=lambda session_id: stream)
    monkeypatch.setattr(router_module, "get_event_stream_manager", lambda: manager)
    router = router_module.ActionRouter(None, iface, _StreamContext(stream))

    def turn():
        return asyncio.run(
            router._prompt_for_decision(
                stream.to_prompt_snapshot(),
                is_task=True,
                session_id="s1",
                render_prompt=lambda up_to=None: stream.to_prompt_snapshot(up_to=up_to),
                instructions="INSTR",
            )
        )

    return iface, stream, turn


@pytest.mark.parametrize("over", ["a little", "too much for one summary"])
def test_a_chat_switched_to_a_model_it_does_not_fit_recovers(monkeypatch, over):
    claude = _Claude()
    iface, stream, turn = _chat(monkeypatch, claude)
    # Read on the previous model; the switch starts a new history.
    size = 13_000 if over == "a little" else 16_500
    number = 0
    while count_tokens(stream.to_prompt_snapshot()) < size:
        stream.log("action_end", f"<step {number}> " + "some result text " * 60)
        number += 1
    stream.mark_delivered()
    stream.log("user", "carry on")
    assert count_tokens(stream.to_prompt_snapshot()) < iface.input_budget()

    assert turn()["actions"][0]["action_name"] == "end_turn"
    assert claude.refused == (1 if over == "a little" else 2)
    assert len(claude.summarized) == (1 if over == "a little" else 2)
    # Every old event was either summarized or is still there, in order.
    seen = "\n".join(claude.summarized) + stream.to_prompt_snapshot()
    assert re.findall(r"<step (\d+)>", seen) == [str(n) for n in range(number)]
    if over != "a little":
        assert "SUMMARY 1" in claude.summarized[1]  # built on the first part's
    assert iface._consecutive_failures == 0

    stream.log("user", "and again")
    turn()
    assert claude.refused == (1 if over == "a little" else 2)


def test_when_nothing_is_left_to_shorten_the_run_stops_and_says_why(monkeypatch):
    claude = _Claude()
    _, stream, turn = _chat(monkeypatch, claude)
    stream.log("user", "one very long message " * 3_400)
    with pytest.raises(LLMConsecutiveFailureError) as stopped:
        turn()
    assert isinstance(stopped.value, LLMContextOverflowError)
    assert stopped.value.last_error_info.message.startswith(
        "Too long for this model. Anthropic: prompt is too long: "
    )


# ── the size of a session ────────────────────────────────────────────────────


def test_a_failed_call_keeps_the_last_real_count():
    claude = _Claude()
    iface = budget._make("anthropic", "claude-sonnet-5-5", claude)
    iface.create_session_cache("s1", ACTION, "SYSTEM")
    iface.generate_response_with_session("s1", ACTION, "hello", log_response=False)
    size, readout = (
        iface.last_input_tokens("s1", ACTION),
        iface.last_request("s1", ACTION),
    )
    assert size

    def fail(**kwargs):
        raise anthropic.APIConnectionError(request=httpx.Request("POST", "http://p"))

    claude.create = fail
    with pytest.raises(RuntimeError):
        iface.generate_response_with_session("s1", ACTION, "more", log_response=False)
    assert iface.last_input_tokens("s1", ACTION) == size
    assert iface.last_request("s1", ACTION) == readout


@pytest.mark.parametrize(
    "message",
    [
        {"role": "assistant", "content": "a long reply " * 50},
        {"role": "assistant", "content": [{"text": "a long reply " * 50}]},
        {"role": "model", "parts": [{"text": "a long reply " * 50}]},
    ],
)
def test_the_last_reply_counts_towards_the_next_request(monkeypatch, message):
    iface = budget._make()
    monkeypatch.setattr(iface, "input_budget", lambda: 10_000)
    reply = count_tokens("a long reply " * 50)
    iface._session_histories[f"s1:{ACTION}"] = [{"role": "user"}, message]
    iface._last_input_tokens[f"s1:{ACTION}"] = 10_000 - reply
    assert iface.fits_context("s1", ACTION, "SYSTEM", "")
    assert not iface.fits_context("s1", ACTION, "SYSTEM", "one more event")
