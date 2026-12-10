"""Requests to the models added in the December 2026 list refresh: Gemini 4
(levels, no temperature, no explicit cache, a long client timeout) and
Mistral Large 4 (replies as a list of thinking and text chunks)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent_core.core.impl.llm.cache import supports_explicit_cache
from agent_core.core.impl.llm.transports.chat_completions import (
    _stream_completion,
    message_text,
)
from agent_core.core.llm.google_gemini_client import (
    DEFAULT_TIMEOUT_SECONDS,
    GeminiClient,
)
from agent_core.core.models.reasoning import ReasoningChoice as C

from .golden.conftest import GOLDEN_SYSTEM_PROMPT, build_interface
from .test_reasoning_rules import APP_MAX_TOKENS, bound_session  # noqa: F401

MISTRAL_REPLY = [
    {"type": "thinking", "thinking": [{"type": "text", "text": "Let me think."}]},
    {"type": "text", "text": '{"answer": '},
    {"type": "text", "text": "42}"},
]


# ─────────────────────────── chunked content ───────────────────────────


@pytest.mark.parametrize(
    "content, text",
    [
        ("plain", "plain"),
        (None, ""),
        ([], ""),
        (MISTRAL_REPLY, '{"answer": 42}'),
        (
            [
                SimpleNamespace(type="thinking", thinking=[]),
                SimpleNamespace(type="text", text="ok"),
            ],
            "ok",
        ),
        (["a", {"type": "text", "text": "b"}], "ab"),
    ],
)
def test_message_text_keeps_only_the_answer(content, text):
    assert message_text(content) == text


def test_a_chunked_mistral_reply_reaches_the_caller_as_its_text(monkeypatch):
    iface, rec = build_interface(monkeypatch, "mistral", "mistral-large-4")
    monkeypatch.setattr(rec, "next_content", lambda: MISTRAL_REPLY)
    reply = iface.generate_response(
        system_prompt=GOLDEN_SYSTEM_PROMPT, user_prompt="hi"
    )
    assert reply == '{"answer": 42}'


def test_a_streamed_chunked_reply_emits_only_text(monkeypatch):
    from agent_core.core.impl.llm.transports import chat_completions

    emitted = []
    monkeypatch.setattr(chat_completions, "begin", lambda sink: None)
    monkeypatch.setattr(chat_completions, "check_cancelled", lambda sink: None)
    monkeypatch.setattr(chat_completions, "emit", lambda sink, t: emitted.append(t))

    def delta(content):
        return SimpleNamespace(
            usage=None,
            choices=[
                SimpleNamespace(
                    index=0,
                    delta=SimpleNamespace(content=content),
                    finish_reason=None,
                )
            ],
        )

    chunks = [
        delta([{"type": "thinking", "thinking": [{"type": "text", "text": "hm"}]}]),
        delta([{"type": "text", "text": "Hel"}]),
        delta("lo"),
    ]
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **k: chunks))
    )
    response = _stream_completion(client, {"model": "mistral-large-4"}, sink=object())
    assert emitted == ["Hel", "lo"]
    assert response.choices[0].message.content == "Hello"


# ─────────────────────────── Gemini 4 ───────────────────────────


@pytest.mark.parametrize(
    "model, level",
    [
        ("gemini-4-carbon", "medium"),
        ("gemini-4-neon", "high"),
        ("gemini-4-hydrogen", "high"),
    ],
)
def test_gemini_4_sends_its_level_and_no_temperature(monkeypatch, model, level):
    iface, rec = build_interface(monkeypatch, "gemini", model)
    iface.max_tokens = APP_MAX_TOKENS
    iface.generate_response(system_prompt=GOLDEN_SYSTEM_PROMPT, user_prompt="hi")
    config = rec.calls[0]["payload"]["body"]["generationConfig"]
    assert config["thinkingConfig"] == {"thinkingLevel": level}
    assert config["maxOutputTokens"] == 32_768
    assert "temperature" not in config


def test_gemini_4_xhigh_gets_the_64k_cap(monkeypatch, bound_session):  # noqa: F811
    iface, rec = build_interface(monkeypatch, "gemini", "gemini-4-hydrogen")
    iface.max_tokens = APP_MAX_TOKENS
    with bound_session(C.XHIGH):
        iface.generate_response(system_prompt=GOLDEN_SYSTEM_PROMPT, user_prompt="hi")
    config = rec.calls[0]["payload"]["body"]["generationConfig"]
    assert config["thinkingConfig"] == {"thinkingLevel": "xhigh"}
    assert config["maxOutputTokens"] == 65_536


@pytest.mark.parametrize(
    "model, supported",
    [
        ("gemini-4-carbon", False),
        ("gemini-4-neon", False),
        ("models/gemini-4-hydrogen", False),
        ("gemini-4-argon", False),
        ("gemini-3.8-flash", True),
        (None, True),
    ],
)
def test_gemini_4_takes_no_explicit_cache(model, supported):
    assert supports_explicit_cache(model) is supported


def test_a_gemini_4_interface_builds_no_cache_manager(monkeypatch):
    iface, _ = build_interface(monkeypatch, "gemini", "gemini-4-neon")
    assert iface._gemini_cache_manager is None
    iface, _ = build_interface(monkeypatch, "gemini", "gemini-3.8-flash")
    assert iface._gemini_cache_manager is not None


def test_the_gemini_client_waits_fifteen_minutes():
    assert DEFAULT_TIMEOUT_SECONDS == 900
    assert GeminiClient("key")._timeout == 900
