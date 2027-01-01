"""The settings model fields' dropdown: the hand-picked suggestions each
provider ships, and the live model lists discovery fetches."""

import json
from pathlib import Path

import pytest

from agent_core.core.models.provider_config import ProviderProfile
from agent_core.core.models.registry import get_registry
from agent_core.core.models.types import InterfaceType
from app.ui_layer.settings import model_settings

ROOT = Path(__file__).resolve().parent.parent
CATALOG = json.loads(
    (ROOT / "agent_core/core/models/model_catalog.json").read_text(encoding="utf-8")
)["models"]
SOURCES = json.loads(
    (ROOT / "scripts/model_catalog_sources.json").read_text(encoding="utf-8")
)
CATALOGUED = {
    key
    for source in SOURCES["sources"]
    if source.get("format") == "models.dev"
    for key in source["providers"]
}


@pytest.mark.parametrize("key", sorted(get_registry()))
def test_suggestions_are_models_this_version_knows(key):
    """Every suggested id is in the shipped catalog (a provider models.dev
    maps) or is one of the profile's own model ids, so a typo or a guessed id
    can't reach the dropdown."""
    profile = get_registry()[key]
    own = {m for m in profile.default_models.values() if m} | set(
        profile.subscription_models
    )
    for interface, ids in profile.suggested_models.items():
        assert len(ids) == len(set(ids)), f"{key} {interface.value}: duplicates"
        assert profile.default_models.get(interface), (
            f"{key} suggests {interface.value} models but has no default for it"
        )
        if key not in CATALOGUED:
            continue
        unknown = [m for m in ids if f"{key}/{m}" not in CATALOG and m not in own]
        assert not unknown, (
            f"{key} {interface.value}: not in model_catalog.json: {unknown}"
        )


def test_payload_puts_the_default_first_when_unlisted():
    profile = ProviderProfile(
        key="x",
        suggested_models={InterfaceType.LLM: ("b", "a"), InterfaceType.VLM: ("v",)},
    )
    defaults = {
        InterfaceType.LLM: "a",
        InterfaceType.VLM: "w",
        InterfaceType.IMAGE_GEN: "img",
        InterfaceType.VIDEO_GEN: None,
    }
    assert model_settings._suggested_models(profile, defaults) == {
        "llm": ["b", "a"],
        "vlm": ["w", "v"],
        "image_gen": ["img"],
    }


def test_every_provider_payload_carries_suggestions():
    result = model_settings.get_available_providers()
    assert result["success"], result
    by_id = {p["id"]: p for p in result["providers"]}
    assert by_id["anthropic"]["suggested_models"]["llm"][0] == "claude-sonnet-5-5"
    assert by_id["gemini"]["suggested_models"]["image_gen"][0] == "gemini-3-pro-image"
    for p in result["providers"]:
        if p["llm_model"]:
            assert p["suggested_models"]["llm"][0] == p["llm_model"] or (
                p["llm_model"] in p["suggested_models"]["llm"]
            ), p["id"]


@pytest.mark.parametrize(
    "model_id",
    [
        "text-embedding-3-small",
        "nomic-embed-text",
        "gpt-4o-mini-tts",
        "tts-1-hd",
        "whisper-1",
        "gpt-4o-transcribe",
        "gpt-4o-audio-preview",
        "gpt-realtime",
        "omni-moderation-latest",
        "dall-e-3",
        "gpt-image-2",
        "sora-2",
        "veo-3.0-generate-001",
        "imagen-4.0-generate-001",
        "gemini-3.1-flash-lite-image",
        "gemini-live-2.5-flash",
        "meta-llama/llama-prompt-guard-2-86m",
        "babbage-002",
        "mistral-embed",
        "black-forest-labs/flux.1-dev",
        "rerank-v3.5",
    ],
)
def test_non_chat_ids_are_dropped(model_id):
    assert not model_settings._is_chat_model(model_id)


@pytest.mark.parametrize(
    "model_id",
    [
        "gpt-6.1-sol",
        "claude-sonnet-5-5",
        "gpt-oss-safeguard-20b",
        "qwen3-vl-plus",
        "glm-4.6v",
        "computer-use-preview",
        "accounts/fireworks/models/kimi-k3",
        "us.amazon.nova-2-lite-v1:0",
        "gemini-flash-latest",
        "pixtral-large-latest",
    ],
)
def test_chat_ids_are_kept(model_id):
    assert model_settings._is_chat_model(model_id)


class _Response:
    def __init__(self, body, status=200):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


@pytest.fixture
def http(monkeypatch):
    """Record GETs and answer them with ``http.body``; no saved settings, and
    every provider has the key "sk-test"."""

    class Client:
        calls = []
        body = {}

        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, url, headers=None, params=None):
            Client.calls.append({"url": url, "headers": headers, "params": params})
            return _Response(Client.body)

    Client.calls = []
    monkeypatch.setattr(model_settings.httpx, "Client", Client)
    monkeypatch.setattr(model_settings, "_load_settings", lambda: {})
    import app.config

    monkeypatch.setattr(app.config, "get_api_key", lambda provider: "sk-test")
    return Client


def test_openai_lists_chat_models_newest_first(http):
    http.body = {
        "data": [
            {"id": "gpt-5.5", "created": 100},
            {"id": "text-embedding-3-small", "created": 300},
            {"id": "gpt-6.1-sol", "created": 200},
            {"id": "tts-1", "created": 400},
        ]
    }
    result = model_settings.get_provider_models("openai")
    assert result == {"success": True, "models": ["gpt-6.1-sol", "gpt-5.5"]}
    (call,) = http.calls
    assert call["url"] == "https://api.openai.com/v1/models"
    assert call["headers"] == {"Authorization": "Bearer sk-test"}


def test_anthropic_uses_its_key_header_and_created_at(http):
    http.body = {
        "data": [
            {"id": "claude-opus-5-5", "created_at": "2026-09-22T00:00:00Z"},
            {"id": "claude-haiku-5-5", "created_at": "2026-10-07T00:00:00Z"},
        ],
        "has_more": False,
    }
    result = model_settings.get_provider_models("anthropic")
    assert result["models"] == ["claude-haiku-5-5", "claude-opus-5-5"]
    (call,) = http.calls
    assert call["url"] == "https://api.anthropic.com/v1/models"
    assert call["headers"] == {
        "x-api-key": "sk-test",
        "anthropic-version": "2023-06-01",
    }
    assert call["params"] == {"limit": 1000}


def test_gemini_lists_generate_content_models(http):
    http.body = {
        "models": [
            {
                "name": "models/gemini-3.8-flash",
                "supportedGenerationMethods": ["generateContent", "countTokens"],
            },
            {
                "name": "models/gemini-embedding-2",
                "supportedGenerationMethods": ["embedContent"],
            },
            {
                "name": "models/gemini-3.1-flash-lite-image",
                "supportedGenerationMethods": ["generateContent"],
            },
            {
                "name": "models/gemini-3.6-flash",
                "supportedGenerationMethods": ["generateContent"],
            },
        ]
    }
    result = model_settings.get_provider_models("gemini")
    assert result["models"] == ["gemini-3.6-flash", "gemini-3.8-flash"]
    (call,) = http.calls
    assert call["url"] == "https://generativelanguage.googleapis.com/v1beta/models"
    assert call["headers"] == {"x-goog-api-key": "sk-test"}


def test_openai_compatible_provider_appends_models_to_base_url(http):
    http.body = {"data": [{"id": "kimi-k3", "created": 0}]}
    assert model_settings.get_provider_models("moonshot")["models"] == ["kimi-k3"]
    assert http.calls[0]["url"] == "https://api.moonshot.ai/v1/models"
    model_settings.get_provider_models("openai", base_url="https://proxy.example/v1/")
    assert http.calls[1]["url"] == "https://proxy.example/v1/models"


def test_no_request_without_a_key(http, monkeypatch):
    import app.config

    monkeypatch.setattr(app.config, "get_api_key", lambda provider: "")
    result = model_settings.get_provider_models("anthropic")
    assert result["success"] is False and result["models"] == []
    assert http.calls == []


def test_public_list_is_read_without_the_key(http, monkeypatch):
    """TrustedRouter's list is public: it fills the dropdown before a key is
    saved, and a saved or typed key is not sent for it."""
    http.body = {
        "data": [
            {"id": "z-ai/glm-5.4", "created": 100},
            {"id": "openai/gpt-6.1-sol", "created": 200},
            {"name": "no id"},
        ]
    }
    expected = {"success": True, "models": ["openai/gpt-6.1-sol", "z-ai/glm-5.4"]}
    assert model_settings.get_provider_models("trustedrouter") == expected
    typed = model_settings.get_provider_models("trustedrouter", api_key="sk-typed")
    assert typed == expected
    for call in http.calls:
        assert call["url"].startswith("https://api.trustedrouter.com/v1/models?")
        assert call["headers"] == {}

    import app.config

    monkeypatch.setattr(app.config, "get_api_key", lambda provider: "")
    assert model_settings.get_provider_models("trustedrouter") == expected


def test_public_list_rule_stops_at_a_changed_base_url(http):
    http.body = {"data": [{"id": "z-ai/glm-5.4"}]}
    model_settings.get_provider_models(
        "trustedrouter", base_url="https://proxy.example/v1"
    )
    (call,) = http.calls
    assert call["url"] == "https://proxy.example/v1/models"
    assert call["headers"] == {"Authorization": "Bearer sk-test"}


@pytest.mark.parametrize(
    "provider, url",
    [
        ("trustedrouter", "https://api.trustedrouter.com/v1/key"),
        ("deepseek", "https://api.deepseek.com/models"),
    ],
)
def test_connection_test_reads_an_endpoint_that_checks_the_key(http, provider, url):
    """A public model list answers any key, so it can't prove one."""
    from agent_core.core.models import connection_tester

    result = connection_tester.test_provider_connection(provider, api_key="sk-typed")
    assert result["success"], result
    (call,) = http.calls
    assert call["url"] == url
    assert call["headers"] == {"Authorization": "Bearer sk-typed"}
