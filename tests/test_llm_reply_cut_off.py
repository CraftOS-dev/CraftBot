# -*- coding: utf-8 -*-
"""A reply the provider cut off at the output limit is reported as cut off.

Every transport reads its provider's stop reason into the result's
``cut_off``, and the interface hands it on with the reply text (LLMReply),
so the action router can warn the agent through its event stream.

A reply of which nothing was written, because thinking took the whole limit,
is asked for once more with less thinking. The same request used to be sent
three times, each billed in full, and the error blamed the API key.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests import test_context_budget as budget
from agent_core.core.impl.llm.errors import LLMConsecutiveFailureError
from agent_core.core.impl.llm.interface import LLMInterface, LLMReply
from agent_core.core.impl.llm.transports import (
    anthropic_messages,
    bedrock_converse,
    byteplus_responses,
    chat_completions,
)
from agent_core.core.llm.google_gemini_client import GeminiClient


def _iface(provider, **clients):
    return SimpleNamespace(
        provider=provider,
        model="m",
        temperature=0.0,
        max_tokens=8000,
        _call_log_to_db=lambda *args, **kwargs: None,
        _report_usage_async=lambda *args, **kwargs: None,
        _bedrock_model_supports_caching=lambda: False,
        **clients,
    )


def _openai(finish_reason):
    choice = SimpleNamespace(
        message=SimpleNamespace(content='{"a": 1}'), finish_reason=finish_reason
    )
    usage = SimpleNamespace(
        prompt_tokens=1, completion_tokens=1, prompt_tokens_details=None
    )

    def create(**kwargs):
        return SimpleNamespace(choices=[choice], usage=usage)

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    return chat_completions.generate_openai(
        _iface("openai", client=client), None, "u", reasoning=None
    )


def _anthropic(stop_reason):
    response = SimpleNamespace(
        content=[SimpleNamespace(type="text", text='{"a": 1}')],
        stop_reason=stop_reason,
        usage=SimpleNamespace(
            input_tokens=1,
            output_tokens=1,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=0,
        ),
    )
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: response))
    return anthropic_messages.generate(
        _iface("anthropic", _anthropic_client=client), None, "u", reasoning=None
    )


def _bedrock(stop_reason):
    response = {
        "output": {"message": {"content": [{"text": '{"a": 1}'}]}},
        "stopReason": stop_reason,
        "usage": {"inputTokens": 1, "outputTokens": 1},
    }
    client = SimpleNamespace(converse=lambda **kwargs: response)
    return bedrock_converse.generate(
        _iface("bedrock", _bedrock_client=client), None, "u", reasoning=None
    )


@pytest.mark.parametrize(
    "call, limit, finished",
    [
        (_openai, "length", "stop"),
        (_anthropic, "max_tokens", "end_turn"),
        (_bedrock, "max_tokens", "end_turn"),
    ],
)
def test_transports_report_a_reply_stopped_at_the_output_limit(call, limit, finished):
    assert call(limit)["cut_off"] is True
    assert call(finished)["cut_off"] is False


def test_a_chat_completion_without_a_finish_reason_is_not_cut_off():
    assert _openai(None)["cut_off"] is False


def test_gemini_reports_max_tokens():
    assert GeminiClient._cut_off({"candidates": [{"finishReason": "MAX_TOKENS"}]})
    assert not GeminiClient._cut_off({"candidates": [{"finishReason": "STOP"}]})
    assert not GeminiClient._cut_off({})


@pytest.mark.parametrize(
    "result, cut_off",
    [
        (
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
            },
            True,
        ),
        (
            {
                "status": "incomplete",
                "incomplete_details": {"reason": "content_filter"},
            },
            False,
        ),
        ({"status": "completed"}, False),
        ({"choices": [{"finish_reason": "length"}]}, True),
        ({"choices": [{"finish_reason": "stop"}]}, False),
    ],
)
def test_byteplus_reports_both_response_shapes(result, cut_off):
    assert byteplus_responses._byteplus_cut_off(result) is cut_off


@pytest.mark.parametrize("cut_off", [True, False])
def test_the_interface_hands_the_flag_on_with_the_reply(cut_off):
    llm = LLMInterface(provider="openai", model="m", deferred=True)
    reply = llm._finalize_session_response(
        {"content": '{"a": 1}', "cut_off": cut_off}, log_response=False
    )
    assert isinstance(reply, LLMReply)
    assert reply == '{"a": 1}' and reply.cut_off is cut_off


# ── thinking took the whole limit ────────────────────────────────────────────


class _Thinker:
    """A Claude that writes a reply only at a low thinking level, or never."""

    def __init__(self, replies=True):
        self.messages = self
        self.replies = replies
        self.efforts = []

    def create(self, **kwargs):
        effort = kwargs.get("output_config", {}).get("effort")
        self.efforts.append(effort)
        answered = self.replies and effort == "low"
        block = SimpleNamespace(type="text", text='{"a": 1}')
        return SimpleNamespace(
            content=[block] if answered else [SimpleNamespace(type="thinking")],
            stop_reason="end_turn" if answered else "max_tokens",
            usage=SimpleNamespace(
                input_tokens=5,
                output_tokens=5,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=0,
            ),
        )


def _ask(iface, sessions):
    if not sessions:
        return iface.generate_response("SYSTEM", "u", log_response=False)
    iface.create_session_cache("s1", "action_selection", "SYSTEM")
    return iface.generate_response_with_session(
        "s1", "action_selection", "u", log_response=False
    )


@pytest.mark.parametrize("sessions", [True, False])
def test_it_is_asked_for_once_more_with_less_thinking(sessions):
    claude = _Thinker()
    iface = budget._make("anthropic", "claude-sonnet-5-5", claude)
    assert _ask(iface, sessions) == '{"a": 1}'
    assert claude.efforts == ["high", "low"]
    if sessions:  # one exchange joined the history, not two
        assert len(iface._session_histories["s1:action_selection"]) == 2
    # Only this reply: the next one thinks as before.
    _ask(iface, sessions)
    assert claude.efforts[2] == "high"


@pytest.mark.parametrize("sessions", [True, False])
def test_when_that_does_not_help_the_run_stops_and_says_why(sessions):
    claude = _Thinker(replies=False)
    iface = budget._make("anthropic", "claude-sonnet-5-5", claude)
    with pytest.raises(LLMConsecutiveFailureError) as stopped:
        _ask(iface, sessions)
    assert claude.efforts == ["high", "low"]
    message = stopped.value.last_error_info.message
    assert "used its whole output limit on thinking" in message
    assert "API key" not in message
    assert iface._consecutive_failures == 0


def test_a_model_whose_thinking_we_do_not_control_is_asked_once():
    claude = _Thinker(replies=False)
    iface = budget._make("anthropic", "claude-unknown", claude)
    with pytest.raises(LLMConsecutiveFailureError):
        _ask(iface, sessions=False)
    assert len(claude.efforts) == 1
