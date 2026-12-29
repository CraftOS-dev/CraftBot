# -*- coding: utf-8 -*-
"""A ChatGPT subscription's rejections must not read as a bad API key (#553).

A subscription has no API key, but every 401/403 from the ChatGPT backend
was shown as "Invalid API key. ... Check your API key in Settings." Each
rejection now names its cause and its fix. The backend is a fake HTTP
server, so the OpenAI SDK raises its real exceptions.
"""

from __future__ import annotations

import httpx
import openai
import pytest

from agent_core.core.errors import ErrorCategory
from agent_core.core.impl.llm.errors import (
    LLMConsecutiveFailureError,
    classify_llm_error,
)
from agent_core.core.impl.llm.interface import LLMInterface
from agent_core.core.models import connection_tester, factory
from agent_core.core.models.chatgpt_subscription_client import (
    ChatGPTSubscriptionClient,
)
from agent_core.core.models.provider_config import PROVIDER_CONFIG
from craftos_integrations.llm_oauth import chatgpt, tokens

BACKEND = "https://chatgpt.com/backend-api/codex"
DEFAULT = PROVIDER_CONFIG["openai"].subscription_default_model
MESSAGES = [
    {"role": "system", "content": "Reply with OK."},
    {"role": "user", "content": "OK?"},
]


def _sdk(status, body):
    """An OpenAI SDK client whose every request gets this reply."""

    def reply(request):
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    return openai.OpenAI(
        api_key="token",
        base_url=BACKEND,
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(reply)),
    )


def _classify(status, body, model="gpt-5.6-luna"):
    client = ChatGPTSubscriptionClient(_sdk(status, body))
    with pytest.raises(Exception) as caught:
        client.chat.completions.create(model=model, messages=MESSAGES)
    return classify_llm_error(caught.value, provider="openai", model=model)


@pytest.fixture
def signed_in(monkeypatch):
    """A ChatGPT sign-in whose backend gives the reply set on the result."""
    reply = {}
    monkeypatch.setattr(tokens, "has_credential", lambda name: name == "openai")
    monkeypatch.setattr(
        tokens,
        "get_bearer",
        lambda name: ("token", BACKEND, {}) if name == "openai" else None,
    )
    monkeypatch.setattr(
        factory,
        "_create_openai_client",
        lambda **kwargs: _sdk(reply["status"], reply["body"]),
    )
    return reply


@pytest.mark.parametrize(
    "body",
    [
        {"detail": "This model is not available on your plan."},
        {"detail": {"code": "access_program_not_enabled", "message": "Not enabled."}},
        {"error": {"message": "No access to this model.", "code": "forbidden"}},
        "Forbidden",
    ],
)
def test_a_rejected_model_says_to_pick_another(body):
    info = _classify(403, body)
    assert info.category is ErrorCategory.MODEL
    assert "API key" not in info.message
    assert "gpt-5.6-luna" in info.message
    assert f"such as {DEFAULT}" in info.message


def test_the_backend_reason_is_shown_without_the_sdk_dump():
    info = _classify(403, {"detail": "This model is not available on your plan."})
    assert info.message == (
        "ChatGPT can't run gpt-5.6-luna on this account: This model is not "
        f"available on your plan. Pick another model in Settings, such as {DEFAULT}."
    )
    assert "Error code" not in info.message


def test_the_default_model_is_not_suggested_for_itself():
    info = _classify(403, {"detail": "No."}, model=DEFAULT)
    assert info.category is ErrorCategory.MODEL
    assert "such as" not in info.message


def test_a_rejected_sign_in_says_to_sign_in_again():
    info = _classify(401, {"detail": "Your authentication token has expired."})
    assert info.category is ErrorCategory.AUTH
    assert "API key" not in info.message
    assert "Sign in with ChatGPT again in Settings" in info.message
    assert "token has expired" in info.message


@pytest.mark.parametrize(
    "code", ["codex_workspace_access_denied", "invalid_workspace_selected"]
)
def test_a_denied_workspace_says_so(code):
    info = _classify(403, {"detail": {"code": code, "message": "Denied."}})
    assert info.category is ErrorCategory.CONFIG
    assert "API key" not in info.message
    assert "workspace" in info.message


def test_each_rejection_offers_the_settings_button():
    info = _classify(403, {"detail": "No."})
    assert [a.action for a in info.actions] == ["open_settings_model"]


def test_a_not_supported_reply_keeps_its_category(monkeypatch):
    monkeypatch.setattr(
        chatgpt,
        "load",
        lambda: chatgpt.ChatGPTOAuthCredential(
            access_token="a", refresh_token="r", expires_at=0, plan="plus"
        ),
    )
    detail = "The 'gpt-5.6-luna' model is not supported when using Codex with a ChatGPT account."
    info = _classify(400, {"detail": detail})
    assert info.category is ErrorCategory.CONFIG
    assert "gpt-5.6-luna" in info.message


@pytest.mark.parametrize(
    "status, category",
    [(429, ErrorCategory.RATE_LIMIT), (500, ErrorCategory.SERVER)],
)
def test_other_errors_keep_the_generic_classification(status, category):
    assert _classify(status, {"detail": "busy"}).category is category


def test_with_an_api_key_a_401_still_means_the_key():
    with pytest.raises(openai.AuthenticationError) as caught:
        _sdk(
            401, {"error": {"message": "Incorrect API key provided."}}
        ).chat.completions.create(model="gpt-6.2-sol", messages=MESSAGES)
    info = classify_llm_error(caught.value, provider="openai")
    assert info.category is ErrorCategory.AUTH
    assert info.title == "Invalid API key"


def test_the_chat_stops_at_once_with_the_real_cause(signed_in, monkeypatch):
    signed_in.update(status=403, body={"detail": "Not on your plan."})
    monkeypatch.setattr(LLMInterface, "_fallback_chain", lambda self: [])
    llm = LLMInterface(provider="openai", model="gpt-5.6-luna")
    with pytest.raises(LLMConsecutiveFailureError) as caught:
        llm.generate_response(system_prompt="Reply with OK.", user_prompt="OK?")
    info = caught.value.last_error_info
    assert info.category is ErrorCategory.MODEL
    assert "API key" not in info.message
    assert "gpt-5.6-luna" in info.message
    assert caught.value.failure_count == 1


def test_test_connection_reports_the_real_cause(signed_in):
    signed_in.update(status=401, body={"detail": "Token revoked."})
    result = connection_tester.test_provider_connection("openai", model="gpt-5.6-luna")
    assert not result["success"]
    assert "API key" not in result["message"]
    assert "Sign in with ChatGPT again" in result["message"]
