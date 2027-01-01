# -*- coding: utf-8 -*-
"""Provider profiles: the single source of truth for provider identity.

Phase 1 of docs/PROVIDER_LAYER_CATCHUP.md (FR-1). A ProviderProfile declares
everything about a provider in one place: auth env vars, endpoints, display
names, settings.json mapping, subscription OAuth, default models, and the
OpenRouter proxy fallback. Structures that used to be hand-synced across six
files (PROVIDER_INFO, PROVIDER_TO_SETTINGS_KEY, the /provider CLI list,
MODEL_REGISTRY, the factory's OpenRouter maps, connection-test models) are
now DERIVED from these profiles — see agent_core/core/models/registry.py.

Profiles are declarative data. They do not own client construction, session
state, caching, or error handling; those stay on ModelFactory/LLMInterface.

``ProviderConfig`` is kept as an alias of ``ProviderProfile`` so every
existing import keeps working.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Optional, Tuple

from agent_core.core.models.types import InterfaceType


# Sentinel for ProviderProfile.fixed_temperature meaning "do NOT send the
# temperature field at all" — the model manages it server-side. Adopted from
# Hermes Agent (providers/base.py); required by Moonshot/Kimi thinking models
# (kimi-k2.5+), whose API rejects an explicit temperature
# ("invalid temperature: only 1 is allowed for this model"). Verified against
# the Kimi API docs ("temperature is not modifiable and should not be passed")
# and Hermes' kimi-coding profile (fixed_temperature=OMIT_TEMPERATURE).
OMIT_TEMPERATURE = object()


@dataclass(frozen=True)
class ProviderProfile:
    # ── auth & endpoints (original ProviderConfig fields) ─────────────
    api_key_env: Optional[str] = None
    base_url_env: Optional[str] = None
    default_base_url: Optional[str] = None

    # ── identity / display ────────────────────────────────────────────
    key: str = ""
    display_name: str = ""  # settings-UI name (was PROVIDER_INFO["name"])
    # Short name used in factory error messages (was factory._PROVIDER_DISPLAY).
    # None -> callers fall back to the raw provider key, preserving the old
    # ``_PROVIDER_DISPLAY.get(provider, provider)`` behavior exactly.
    error_display_name: Optional[str] = None
    # Wire protocol / transport key (consumed by Phase 2 transports):
    # chat_completions | anthropic_messages | bedrock_converse |
    # gemini_native | byteplus_responses | ollama
    wire: str = "chat_completions"

    # ── settings.json / self-config mapping ───────────────────────────
    # api_keys key in settings.json (was PROVIDER_TO_SETTINGS_KEY).
    # None -> provider has no single API key (bedrock, remote).
    settings_key: Optional[str] = None
    requires_api_key: bool = True
    # True -> the settings UI renders the AWS credentials block
    # (was PROVIDER_INFO["is_bedrock"]).
    aws_credential_block: bool = False

    # ── subscription OAuth (was scattered across PROVIDER_INFO) ───────
    # Backend name in craftos_integrations/integrations/llm_oauth
    # ("chatgpt" flows live under provider key "openai"; the backend is
    # addressed by the provider key, so this field just marks support).
    oauth_backend: Optional[str] = None
    subscription_label: Optional[str] = None
    subscription_models: Tuple[str, ...] = ()
    subscription_default_model: Optional[str] = None

    # ── UI capabilities ───────────────────────────────────────────────
    # Frontend opts into the catalog-aware model picker (OpenRouter).
    supports_catalog_picker: bool = False

    # ── models ────────────────────────────────────────────────────────
    # {InterfaceType: default model id} (was MODEL_REGISTRY row).
    default_models: Mapping[InterfaceType, Optional[str]] = field(default_factory=dict)
    # Tiny known-good model for auth checks (was connection_test_models.json).
    connection_test_model: Optional[str] = None
    connection_test_max_tokens: Optional[int] = None

    # ── model discovery (Phase U2, docs/PROVIDER_SETTINGS_UX_FIX.md) ───
    # True when the provider exposes an OpenAI-standard GET {base_url}/models
    # that lists usable models, so the settings UI offers a live dropdown +
    # Refresh instead of a blind text box.
    supports_model_discovery: bool = False
    # Where discovery lists models when the profile has no default_base_url
    # to append /models to (OpenAI, Anthropic, Gemini). The request's auth
    # and response shape follow ``wire``.
    model_list_url: Optional[str] = None
    # True when ``model_list_url`` is public: discovery reads it without a
    # key, so the dropdown fills before one is saved and no key is sent.
    model_list_is_public: bool = False
    # Path the connection test reads to check a key when no model is given. A
    # public model list answers any key, so it cannot be the check.
    key_check_path: str = "/models"
    # Model ids the settings model fields suggest, per interface, best first.
    # Hand-picked from what this version knows (model_catalog.json, i.e.
    # models.dev, plus the defaults): current general models, no special
    # variants. The UI puts the interface's default first when it is not
    # listed. The fields stay free text, and discovery adds the provider's
    # live list, so a model released after this version can still be used.
    suggested_models: Mapping[InterfaceType, Tuple[str, ...]] = field(
        default_factory=dict
    )
    # Local-server flavor for richer native handling: "lmstudio" unlocks the
    # native list-all (/api/v1/models) + load (/api/v1/models/load) UI.
    local_kind: Optional[str] = None

    # ── caching / request quirks (consumed by Phase 2/3) ──────────────
    # Whether the endpoint documents ``prompt_cache_key``. True only for
    # providers that already receive it today (NFR-3: golden payloads
    # must not change).
    supports_prompt_cache_key: bool = False
    # HTTP header that routes requests to the server holding their cache,
    # sent with the same value as ``prompt_cache_key``. Set where the
    # provider routes Chat Completions cache by a header, not the body key.
    cache_routing_header: Optional[str] = None
    # Temperature policy for the chat_completions wire (Hermes-style):
    #   None            -> send the caller's temperature (default behavior)
    #   OMIT_TEMPERATURE -> do NOT send temperature (Kimi/Moonshot thinking
    #                       models reject it; the server manages it)
    #   a float          -> always send this fixed value
    fixed_temperature: Any = None
    # Whether the provider accepts response_format={"type":"json_object"} on
    # its chat endpoint. True by default (the major OpenAI-compatible
    # providers do). Set False for endpoints that only accept json_schema
    # (Perplexity hard-400s on json_object; LM Studio ignores/rejects it) —
    # those fall back to prompt-instructed JSON, exactly like Hermes (which
    # never sends response_format at all). Verified against provider docs.
    supports_json_object: bool = True
    # Output-token cap: many providers 400 (not clamp) when the requested
    # max_tokens exceeds the model's output limit. When set, the transport
    # sends min(caller_max_tokens, max_output_tokens). None = no cap.
    # Values are battle-tested (Hermes default_max_tokens) or from docs.
    max_output_tokens: Optional[int] = None
    # True -> always send the OpenAI `max_completion_tokens` field instead of
    # the legacy `max_tokens` (OpenAI deprecated max_tokens; Cerebras/MiniMax
    # require the new field; Groq deprecates max_tokens). False -> legacy
    # `max_tokens`.
    uses_max_completion_tokens: bool = False
    # Whether the chat_completions session path accumulates a growing
    # [user, assistant, ...] history for this provider (the
    # session history). False preserves the
    # historical behavior for minimax/moonshot, whose session turns fall
    # through to stateless generation. Only meaningful on the
    # chat_completions wire.
    session_accumulation: bool = False
    # Whether a streamed Chat Completions reply reports its usage (token
    # counts and cached tokens) when asked with stream_options.include_usage.
    # A call that streams its reply to the UI (agent_core.core.impl.llm.
    # streaming) streams only on these providers; elsewhere it is sent
    # unstreamed, since a reply without usage would read as a cache miss.
    streams_usage: bool = False
    default_headers: Mapping[str, str] = field(default_factory=dict)

    # ── OpenRouter proxy fallback (was factory module maps) ───────────
    # True -> route through OpenRouter when no direct key is configured
    # (geo-restricted direct APIs; was _OPENROUTER_PROXIED membership).
    openrouter_proxy: bool = False
    openrouter_namespace: Optional[str] = None  # was _OR_NAMESPACE
    openrouter_slug_map: Mapping[str, str] = field(default_factory=dict)

    @property
    def settings_endpoint_key(self) -> str:
        """settings.json ``endpoints.<key>`` slot for this provider's base URL.

        Derived so every provider (built-in, local server, custom) has a
        persistence slot without hand-syncing a per-provider branch in the
        save/load/test paths. The derivation reproduces the legacy keys
        exactly: BYTEPLUS_BASE_URL -> byteplus_base_url, REMOTE_MODEL_URL ->
        remote_model_url, OPENROUTER_BASE_URL -> openrouter_base_url,
        AWS_REGION -> aws_region (Bedrock's "base URL" is the region).
        """
        if self.base_url_env:
            return self.base_url_env.lower()
        return f"{self.key}_base_url"


# Legacy alias — every existing `from ... import ProviderConfig` keeps working.
ProviderConfig = ProviderProfile


def resolve_temperature(profile: Optional[ProviderProfile], caller_temperature):
    """Temperature to send on a chat_completions request, per the provider's
    policy. Returns OMIT_TEMPERATURE when the field must be dropped entirely.

    - profile.fixed_temperature is OMIT_TEMPERATURE -> OMIT_TEMPERATURE
    - profile.fixed_temperature is a value          -> that value
    - otherwise                                     -> caller's temperature
    """
    fixed = profile.fixed_temperature if profile is not None else None
    if fixed is OMIT_TEMPERATURE:
        return OMIT_TEMPERATURE
    if fixed is not None:
        return fixed
    return caller_temperature


PROVIDER_CONFIG: Dict[str, ProviderProfile] = {
    "openai": ProviderProfile(
        key="openai",
        session_accumulation=True,
        streams_usage=True,
        api_key_env="OPENAI_API_KEY",
        display_name="OpenAI",
        supports_model_discovery=True,
        model_list_url="https://api.openai.com/v1/models",
        error_display_name="OpenAI",
        settings_key="openai",
        oauth_backend="chatgpt",
        subscription_label="Sign in with ChatGPT",
        # The only models ChatGPT-subscription auth runs: the Codex catalogue's
        # listed models, in its order
        # (https://github.com/openai/codex/blob/main/codex-rs/models-manager/models.json).
        # The factory runs any other model as subscription_default_model.
        # Codex requires a reasoning level on every request, so each of
        # these has a row in agent_core/core/models/reasoning.py
        # (tests/llm/test_reasoning_rules.py checks they agree).
        subscription_models=(
            "gpt-6.1-sol",
            "gpt-6-astra",
            "gpt-6-sol",
            "gpt-6-luna",
            "gpt-5.6-sol",
            "gpt-5.6-terra",
            "gpt-5.6-luna",
            "gpt-5.5",
        ),
        subscription_default_model="gpt-6.1-sol",
        supports_prompt_cache_key=True,
        # OpenAI deprecated `max_tokens` in favor of `max_completion_tokens`;
        # every current chat model accepts the new field, and reasoning
        # models (o-series, gpt-5.x) reject the old one.
        uses_max_completion_tokens=True,
        # Reasoning models reject an explicit temperature ("'temperature'
        # does not support 0.0 with this model. Only the default (1) value
        # is supported."). Omitting the field is valid on every OpenAI
        # model (the server applies its default), so the profile drops it
        # unconditionally — same policy as Kimi/Moonshot.
        fixed_temperature=OMIT_TEMPERATURE,
        # gpt-4o-mini shuts down 2027-01-14; OpenAI names gpt-6-luna as its
        # replacement (https://developers.openai.com/api/docs/deprecations).
        connection_test_model="gpt-6-luna",
        default_models={
            # GPT-6.2 Sol: the tier below GPT-6.2 Astra, $2/$10 per 1M,
            # image input (https://developers.openai.com/api/docs/models/gpt-6.2-sol).
            # Chat Completions serves it without tool calling, which this
            # transport never sends (it uses JSON mode).
            InterfaceType.LLM: "gpt-6.2-sol",
            InterfaceType.VLM: "gpt-6.2-sol",
            InterfaceType.EMBEDDING: "text-embedding-3-small",
            # gpt-image-2 shuts down on 2027-02-10; GPT-Image-2.6 Sunburst is
            # its named replacement and takes the same size/quality fields
            # (https://developers.openai.com/api/docs/deprecations).
            InterfaceType.IMAGE_GEN: "gpt-image-2.6-sunburst",
            # Sora 2 and the whole Videos API were retired on 2026-09-24
            # with no replacement API, so OpenAI has no video model.
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "gpt-6.2-sol",
                "gpt-6.2-astra",
                "gpt-6.1-terra",
                "gpt-6.1-sol",
                "gpt-6-astra",
                "gpt-6-sol",
                "gpt-6-luna",
                "gpt-5.6-sol",
                "gpt-5.6-terra",
                "gpt-5.6-luna",
                "gpt-5.5",
                "gpt-5.4",
                "gpt-5.4-mini",
            ),
            InterfaceType.VLM: (
                "gpt-6.2-sol",
                "gpt-6.2-astra",
                "gpt-6.1-terra",
                "gpt-6.1-sol",
                "gpt-6-astra",
                "gpt-6-sol",
                "gpt-6-luna",
                "gpt-5.6-sol",
                "gpt-5.6-terra",
                "gpt-5.6-luna",
                "gpt-5.5",
                "gpt-5.4",
                "gpt-5.4-mini",
            ),
        },
    ),
    "gemini": ProviderProfile(
        key="gemini",
        api_key_env="GOOGLE_API_KEY",
        display_name="Google Gemini",
        supports_model_discovery=True,
        model_list_url="https://generativelanguage.googleapis.com/v1beta/models",
        wire="gemini_native",
        settings_key="google",
        # gemini-2.0-flash shut down on 2026-06-01.
        connection_test_model="gemini-3.5-flash-lite",
        default_models={
            # Gemini 4 Neon: the tier below Gemini 4 Carbon, $3/$15 per 1M,
            # image input. Paid tier only: a free-tier key needs Gemini 4
            # Hydrogen or Gemini 3.8 Flash
            # (https://ai.google.dev/gemini-api/docs/whats-new-gemini-4-neon).
            InterfaceType.LLM: "gemini-4-neon",
            InterfaceType.VLM: "gemini-4-neon",
            # text-embedding-004 shut down on 2026-01-14.
            InterfaceType.EMBEDDING: "gemini-embedding-2",
            InterfaceType.IMAGE_GEN: "gemini-3-pro-image",
            # Every Veo id on the Gemini API (veo-3.1-*-preview) shuts down
            # on 2026-10-22. Its replacement, gemini-omni-1.1-flash, runs only
            # on the Interactions API (POST /v1beta/interactions), which the
            # video client does not speak
            # (https://ai.google.dev/gemini-api/docs/deprecations).
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "gemini-4-neon",
                "gemini-4-carbon",
                "gemini-4-hydrogen",
                "gemini-3.8-flash",
                "gemini-flash-latest",
                "gemini-3.6-flash",
                "gemini-3.5-flash-lite",
                "gemini-flash-lite-latest",
                "gemini-3.1-pro-preview",
                "gemma-4-31b-it",
            ),
            InterfaceType.VLM: (
                "gemini-4-neon",
                "gemini-4-carbon",
                "gemini-4-hydrogen",
                "gemini-3.8-flash",
                "gemini-flash-latest",
                "gemini-3.6-flash",
                "gemini-3.5-flash-lite",
                "gemini-flash-lite-latest",
                "gemini-3.1-pro-preview",
                "gemma-4-31b-it",
            ),
            InterfaceType.IMAGE_GEN: (
                "gemini-3-pro-image",
                "gemini-nano-banana-3",
                "gemini-nano-banana-2.1",
                "gemini-3.1-flash-lite-image",
            ),
        },
    ),
    "anthropic": ProviderProfile(
        key="anthropic",
        api_key_env="ANTHROPIC_API_KEY",
        display_name="Anthropic",
        supports_model_discovery=True,
        model_list_url="https://api.anthropic.com/v1/models",
        wire="anthropic_messages",
        settings_key="anthropic",
        oauth_backend="claude_code",
        subscription_label="Sign in with Claude",
        connection_test_model="claude-haiku-4-5-20251001",
        connection_test_max_tokens=1,
        default_models={
            # Claude Sonnet 5.5: the price/performance tier below Fable and
            # Opus, $2/$10 per 1M, image input.
            InterfaceType.LLM: "claude-sonnet-5-5",
            InterfaceType.VLM: "claude-sonnet-5-5",
            # Anthropic does not provide native embedding models.
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "claude-sonnet-5-5",
                "claude-haiku-5-5",
                "claude-opus-5-5",
                "claude-fable-5-2",
                "claude-fable-5-1",
                "claude-opus-5",
                "claude-sonnet-5",
                "claude-fable-5",
                "claude-opus-4-8",
            ),
            InterfaceType.VLM: (
                "claude-sonnet-5-5",
                "claude-haiku-5-5",
                "claude-opus-5-5",
                "claude-fable-5-2",
                "claude-fable-5-1",
                "claude-opus-5",
                "claude-sonnet-5",
                "claude-fable-5",
                "claude-opus-4-8",
            ),
        },
    ),
    "byteplus": ProviderProfile(
        key="byteplus",
        api_key_env="BYTEPLUS_API_KEY",
        base_url_env="BYTEPLUS_BASE_URL",
        default_base_url="https://ark.ap-southeast.bytepluses.com/api/v3",
        display_name="BytePlus",
        wire="byteplus_responses",
        settings_key="byteplus",
        # kimi-k2-250905 was deactivated on 2026-05-13; Seed 2.0 Mini is the
        # cheapest current model.
        connection_test_model="seed-2-0-mini-260428",
        default_models={
            # Seed 2.0 Lite: the tier below the Seed 2.1 Turbo / 2.0 Pro
            # flagships, $0.25/$2.00 per 1M, image input
            # (https://docs.byteplus.com/en/docs/ModelArk/1330310).
            InterfaceType.LLM: "seed-2-0-lite-260428",
            InterfaceType.VLM: "seed-2-0-lite-260428",
            # skylark-embedding-vision-250615 is deprecated (deactivation
            # 2026-11-11).
            InterfaceType.EMBEDDING: "skylark-embedding-vision-251215",
            InterfaceType.IMAGE_GEN: None,
            # BytePlus international (ap-southeast.bytepluses.com) model IDs
            # use dated build suffixes, no dots, no `doubao-` prefix
            # (`doubao-*` is the Volcengine China naming). Verified from
            # BytePlus ModelArk docs.
            InterfaceType.VIDEO_GEN: "seedance-1-0-pro-fast-251015",
        },
        suggested_models={
            InterfaceType.LLM: (
                "seed-2-0-lite-260428",
                "dola-seed-2-1-turbo-260628",
                "seed-2-0-pro-260328",
                "seed-2-0-mini-260428",
                "deepseek-v4-1-flash-261017",
                "deepseek-v4-pro-ga-260813",
                "glm-5-3-flash-260828",
                "glm-5-4-261123",
            ),
            InterfaceType.VLM: (
                "seed-2-0-lite-260428",
                "dola-seed-2-1-turbo-260628",
                "seed-2-0-pro-260328",
                "seed-2-0-mini-260428",
                "deepseek-v4-1-flash-261017",
                "glm-5-3-flash-260828",
                "glm-5-4-261123",
            ),
        },
    ),
    "remote": ProviderProfile(
        key="remote",
        base_url_env="REMOTE_MODEL_URL",
        default_base_url="http://localhost:11434",
        display_name="Local (Ollama)",
        wire="ollama",
        requires_api_key=False,
        connection_test_model="llama3",
        default_models={
            InterfaceType.LLM: "llama3.2:3b",
            InterfaceType.VLM: "llava:7b",
            InterfaceType.EMBEDDING: "nomic-embed-text",
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
    ),
    "minimax": ProviderProfile(
        key="minimax",
        api_key_env="MINIMAX_API_KEY",
        # International OpenAI-compatible endpoint (verified 2026-08-17:
        # platform.minimax.io). The old api.minimax.chat domain is RETIRED.
        base_url_env="MINIMAX_BASE_URL",
        default_base_url="https://api.minimax.io/v1",
        display_name="MiniMax",
        supports_model_discovery=True,
        error_display_name="MiniMax",
        settings_key="minimax",
        # MiniMax caches passively (no request key) and reports hits in
        # usage.prompt_tokens_details.cached_tokens (which the reader counts).
        # Sending prompt_cache_key is undocumented for MiniMax -> don't.
        supports_prompt_cache_key=False,
        # MiniMax's OpenAI-compat /v1 endpoint uses max_completion_tokens
        # (not max_tokens); M2.x also inlines <think>...</think> reasoning in
        # content, which the transport strips.
        uses_max_completion_tokens=True,
        # MiniMax has no /v1/models endpoint — the connection tester must do
        # a real (tiny) chat call against this model.
        connection_test_model="MiniMax-M3.1-Flash",
        openrouter_proxy=True,
        openrouter_namespace="minimax",
        openrouter_slug_map={
            # Slugs follow OpenRouter's lowercase convention; verify against
            # openrouter.ai/models when bumping the MiniMax model family.
            # As of 2026-10-21 OpenRouter lists M3.1 Flash only as the
            # ":free" variant, so the paid slug below starts working once
            # OpenRouter publishes it.
            "MiniMax-M3.1-Flash": "minimax/minimax-m3.1-flash",
            "MiniMax-M3": "minimax/minimax-m3",
            "MiniMax-M2.1": "minimax/minimax-m2.1",
            "MiniMax-M2": "minimax/minimax-m2",
        },
        default_models={
            # M2.x is retired; the lineup is M3 (flagship) and M3.1 Flash,
            # $0.15/$0.60 per 1M with image input
            # (https://platform.minimax.io/docs/faq/models).
            InterfaceType.LLM: "MiniMax-M3.1-Flash",
            InterfaceType.VLM: "MiniMax-M3.1-Flash",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "MiniMax-M3.1-Flash",
                "MiniMax-M4",
                "MiniMax-M3",
            ),
            InterfaceType.VLM: (
                "MiniMax-M3.1-Flash",
                "MiniMax-M4",
                "MiniMax-M3",
            ),
        },
    ),
    "deepseek": ProviderProfile(
        key="deepseek",
        session_accumulation=True,
        streams_usage=True,
        api_key_env="DEEPSEEK_API_KEY",
        default_base_url="https://api.deepseek.com",
        display_name="DeepSeek",
        supports_model_discovery=True,
        error_display_name="DeepSeek",
        settings_key="deepseek",
        supports_prompt_cache_key=True,
        connection_test_model="deepseek-flash",
        default_models={
            # deepseek-chat / deepseek-reasoner were retired on 2026-07-24.
            # deepseek-flash (V4.1 Flash) is the tier below V4 Pro, $0.30/$1.20
            # per 1M at peak, image input (https://api-docs.deepseek.com/quick_start/pricing).
            InterfaceType.LLM: "deepseek-flash",
            InterfaceType.VLM: "deepseek-flash",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "deepseek-flash",
                "deepseek-v4-pro",
            ),
            InterfaceType.VLM: ("deepseek-flash",),
        },
    ),
    "moonshot": ProviderProfile(
        key="moonshot",
        api_key_env="MOONSHOT_API_KEY",
        # International endpoint (verified 2026-08-17: platform.kimi.ai).
        base_url_env="MOONSHOT_BASE_URL",
        default_base_url="https://api.moonshot.ai/v1",
        display_name="Moonshot",
        supports_model_discovery=True,
        error_display_name="Moonshot",
        settings_key="moonshot",
        # Kimi/Moonshot is a strict provider (rejects unknown request fields);
        # prompt_cache_key acceptance is undocumented, so don't send it. Kimi
        # caches context automatically; the reader counts cached_tokens.
        supports_prompt_cache_key=False,
        # Kimi thinking models (k2.5+) reject an explicit temperature — omit
        # it (verified: Kimi API docs + Hermes kimi-coding profile).
        fixed_temperature=OMIT_TEMPERATURE,
        connection_test_model="kimi-k3.1-pro",
        openrouter_proxy=True,
        openrouter_namespace="moonshotai",
        openrouter_slug_map={
            "kimi-k3": "moonshotai/kimi-k3",
            "kimi-k2.6": "moonshotai/kimi-k2.6",
            "kimi-k2.5": "moonshotai/kimi-k2.5",
        },
        default_models={
            # The K2 series is deprecated (closed to accounts registered from
            # 2026-10-31, retiring by the end of 2026). Kimi K3.1 Pro:
            # $2/$10 per 1M, below Kimi K3's $3/$15, image input (base64
            # only) (https://platform.kimi.ai/docs/models).
            InterfaceType.LLM: "kimi-k3.1-pro",
            InterfaceType.VLM: "kimi-k3.1-pro",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "kimi-k3.1-pro",
                "kimi-k3.1-pro-highspeed",
                "kimi-k3",
            ),
            InterfaceType.VLM: (
                "kimi-k3.1-pro",
                "kimi-k3",
            ),
        },
    ),
    "grok": ProviderProfile(
        key="grok",
        session_accumulation=True,
        streams_usage=True,
        api_key_env="XAI_API_KEY",
        default_base_url="https://api.x.ai/v1",
        display_name="Grok (xAI)",
        supports_model_discovery=True,
        error_display_name="Grok",
        settings_key="grok",
        # Subscription OAuth (SuperGrok / X Premium+). xAI publicly endorsed
        # this path in May 2026.
        oauth_backend="grok",
        subscription_label="Sign in with Grok",
        subscription_models=("grok-4.3", "grok-4.7"),
        supports_prompt_cache_key=True,
        # xAI routes Chat Completions cache by this header; prompt_cache_key
        # is its Responses API equivalent.
        cache_routing_header="x-grok-conv-id",
        connection_test_model="grok-4.3",
        default_models={
            # grok-3 and grok-4-0709 were retired on 2026-05-15 and now
            # redirect to grok-4.3 (https://docs.x.ai/developers/migration/may-15-retirement).
            # Grok 4.3 is the tier below Grok 4.7, $1.25/$2.50 per 1M, image
            # input.
            InterfaceType.LLM: "grok-4.3",
            InterfaceType.VLM: "grok-4.3",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "grok-4.3",
                "grok-4.7",
                "grok-4.6",
                "grok-4.5",
            ),
            InterfaceType.VLM: (
                "grok-4.3",
                "grok-4.7",
                "grok-4.6",
                "grok-4.5",
            ),
        },
    ),
    "glm": ProviderProfile(
        key="glm",
        session_accumulation=True,
        # Z.ai (Zhipu AI) GLM models -- OpenAI-compatible API.
        api_key_env="ZAI_API_KEY",
        default_base_url="https://api.z.ai/api/paas/v4",
        display_name="Z.ai (GLM)",
        supports_model_discovery=True,
        settings_key="glm",
        supports_prompt_cache_key=True,
        connection_test_model="glm-5.3-flash",
        default_models={
            # GLM-5.3 FlashX: the tier below GLM-5.4 (GLM-5.3 is the previous
            # flagship at the same price, text only), $0.37/$1.25 per 1M,
            # image input (https://docs.z.ai/guides/overview/pricing).
            InterfaceType.LLM: "glm-5.3-flashx",
            InterfaceType.VLM: "glm-5.3-flashx",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "glm-5.3-flashx",
                "glm-5.4",
                "glm-5.3-flash",
                "glm-5.3",
                "glm-5.2",
                "glm-5.1",
            ),
            InterfaceType.VLM: (
                "glm-5.3-flashx",
                "glm-5.4",
                "glm-5.3-flash",
            ),
        },
    ),
    "fugu": ProviderProfile(
        key="fugu",
        session_accumulation=True,
        # Sakana AI Fugu -- OpenAI-compatible API.
        api_key_env="SAKANA_API_KEY",
        default_base_url="https://api.sakana.ai/v1",
        display_name="Sakana (Fugu)",
        supports_model_discovery=True,
        settings_key="fugu",
        # prompt_cache_key is not in Sakana's Chat Completions field table
        # (https://console.sakana.ai/models), and Sakana rejects some fields
        # outright, so don't send it. Caching is automatic server-side; hits
        # are reported in usage cached_tokens.
        supports_prompt_cache_key=False,
        # Sakana documents temperature as "accepted but ignored", but fugu
        # has been seen answering 400 "Only the default (1) value is
        # supported" for a non-default value. It has no effect, so omit it.
        fixed_temperature=OMIT_TEMPERATURE,
        connection_test_model="fugu",
        default_models={
            # Sakana AI Fugu -- OpenAI-compatible orchestration model.
            # Text/LLM only; no native vision/embedding/image/video models.
            InterfaceType.LLM: "fugu",
            InterfaceType.VLM: None,
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "fugu",
                "fugu-ultra",
                "sakana-namazu",
            ),
        },
    ),
    "openrouter": ProviderProfile(
        key="openrouter",
        session_accumulation=True,
        streams_usage=True,
        api_key_env="OPENROUTER_API_KEY",
        base_url_env="OPENROUTER_BASE_URL",
        default_base_url="https://openrouter.ai/api/v1",
        display_name="OpenRouter",
        error_display_name="OpenRouter",
        settings_key="openrouter",
        supports_prompt_cache_key=True,
        supports_catalog_picker=True,
        default_models={
            # OpenRouter slugs follow `<provider>/<model>` format. Default to
            # a Claude model so KV caching exercises the cache_control path on
            # first use.
            InterfaceType.LLM: "anthropic/claude-sonnet-5.5",
            InterfaceType.VLM: "anthropic/claude-sonnet-5.5",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
    ),
    "trustedrouter": ProviderProfile(
        key="trustedrouter",
        session_accumulation=True,
        streams_usage=True,
        api_key_env="TRUSTEDROUTER_API_KEY",
        base_url_env="TRUSTEDROUTER_BASE_URL",
        default_base_url="https://api.trustedrouter.com/v1",
        display_name="TrustedRouter",
        error_display_name="TrustedRouter",
        settings_key="trustedrouter",
        connection_test_model="deepseek/deepseek-v4-flash",
        supports_model_discovery=True,
        # The full list also holds embedding, image and speech models. The
        # compact view keeps every model's id at under half the size.
        model_list_url=(
            "https://api.trustedrouter.com/v1/models"
            "?output_modalities=text&view=compact"
        ),
        model_list_is_public=True,
        key_check_path="/key",
        supports_prompt_cache_key=True,
        # TrustedRouter refuses a field the chosen model does not take, and
        # many listed models take neither temperature nor json_object: the
        # server's temperature and prompt-instructed JSON work on all of them.
        fixed_temperature=OMIT_TEMPERATURE,
        supports_json_object=False,
        default_headers={"X-Title": "CraftBot"},
        default_models={
            InterfaceType.LLM: "deepseek/deepseek-v4-flash",
            # DeepSeek V4 Flash takes text only.
            InterfaceType.VLM: "google/gemini-3.8-flash",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "deepseek/deepseek-v4-flash",
                "anthropic/claude-sonnet-5.5",
                "openai/gpt-6.1-sol",
                "google/gemini-3.8-flash",
                "z-ai/glm-5.4",
                "moonshotai/kimi-k3.1-pro",
                "trustedrouter/auto",
            ),
            InterfaceType.VLM: (
                "google/gemini-3.8-flash",
                "anthropic/claude-sonnet-5.5",
                "openai/gpt-6.1-sol",
                "moonshotai/kimi-k3.1-pro",
            ),
        },
    ),
    "bedrock": ProviderProfile(
        key="bedrock",
        # Bedrock uses the boto3 credential chain (access_key / secret_key /
        # session_token) read from settings.json by the factory. There is no
        # single API key, so api_key_env stays None. base_url_env carries the
        # AWS region (e.g. "us-east-1") through the factory plumbing.
        base_url_env="AWS_REGION",
        default_base_url="us-east-1",
        display_name="AWS Bedrock",
        wire="bedrock_converse",
        requires_api_key=False,
        aws_credential_block=True,
        connection_test_model="us.anthropic.claude-haiku-4-5-20251001-v1:0",
        default_models={
            # Default to Claude Sonnet 5.5, the same tier as the Anthropic
            # default, with cachePoint support. The `us.` prefix is the
            # cross-region inference profile, required because Sonnet 5.5
            # has no in-Region (bare `anthropic.*`) invocation. The
            # `us.anthropic.` prefix still matches `_BEDROCK_CACHE_PREFIXES`,
            # so cachePoint is exercised. Users in EU / Australia regions
            # should change `us.` to `eu.` / `au.` (AWS model card:
            # model-card-anthropic-claude-sonnet-5-5). Sonnet 5.5 also
            # accepts image content blocks via Converse, so it doubles as
            # the VLM default. Embedding stays on Titan.
            InterfaceType.LLM: "us.anthropic.claude-sonnet-5-5",
            InterfaceType.VLM: "us.anthropic.claude-sonnet-5-5",
            InterfaceType.EMBEDDING: "amazon.titan-embed-text-v2:0",
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "us.anthropic.claude-sonnet-5-5",
                "us.anthropic.claude-opus-5-5",
                "us.anthropic.claude-haiku-5-5",
                "us.anthropic.claude-fable-5-2",
                "global.anthropic.claude-sonnet-5-5",
                "global.anthropic.claude-opus-5-5",
                "us.openai.gpt-6.1-sol",
                "us.xai.grok-4.7",
                "us.amazon.nova-2-lite-v1:0",
            ),
            InterfaceType.VLM: (
                "us.anthropic.claude-sonnet-5-5",
                "us.anthropic.claude-opus-5-5",
                "us.anthropic.claude-haiku-5-5",
                "us.anthropic.claude-fable-5-2",
                "global.anthropic.claude-sonnet-5-5",
                "global.anthropic.claude-opus-5-5",
                "us.openai.gpt-6.1-sol",
                "us.xai.grok-4.7",
                "us.amazon.nova-2-lite-v1:0",
            ),
        },
    ),
    # ── Phase 3 additions (endpoints verified 2026-08-17, see
    # docs/PROVIDER_LAYER_CATCHUP.md section 8.3/8.4) ──────────────────
    "groq": ProviderProfile(
        key="groq",
        session_accumulation=True,
        api_key_env="GROQ_API_KEY",
        base_url_env="GROQ_BASE_URL",
        default_base_url="https://api.groq.com/openai/v1",
        display_name="Groq",
        settings_key="groq",
        # The llama-3.x / llama-4-scout ids were decommissioned (Groq
        # deprecations page, Aug 2026); gpt-oss are Groq's current
        # general models. Groq deprecates `max_tokens` -> use
        # max_completion_tokens; cap output to the model's limit.
        connection_test_model="openai/gpt-oss-20b",
        supports_model_discovery=True,
        uses_max_completion_tokens=True,
        max_output_tokens=32768,
        default_models={
            InterfaceType.LLM: "openai/gpt-oss-120b",
            # Groq's vision lineup churned (llama-4-scout gone); its current
            # VLM id could not be confirmed against docs, so leave VLM off and
            # let the model dropdown (discovery) surface it. Better no default
            # than a dead/guessed id.
            InterfaceType.VLM: None,
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
                "qwen/qwen3.8-27b",
            ),
        },
    ),
    "mistral": ProviderProfile(
        key="mistral",
        session_accumulation=True,
        api_key_env="MISTRAL_API_KEY",
        base_url_env="MISTRAL_BASE_URL",
        default_base_url="https://api.mistral.ai/v1",
        display_name="Mistral",
        settings_key="mistral",
        # Pinned ids, not "-latest" aliases, for the defaults: an alias
        # moves across generations
        # (https://docs.mistral.ai/inference/model-lifecycle).
        connection_test_model="mistral-small-2603",
        supports_model_discovery=True,
        # Mistral La Plateforme has prompt caching and honors the
        # `prompt_cache_key` field (cached tokens billed at 10%, reported in
        # usage.prompt_tokens_details.cached_tokens — the field we read).
        # Without this we send no cache key and get 0% hits on repeated
        # prefixes (observed in a live session at slow_mode's TPM ceiling).
        supports_prompt_cache_key=True,
        default_models={
            # Mistral Small 4: the tier below Large 4 now that Medium 3.5 is
            # deprecated (retires 2027-04-30), $0.15/$0.60 per 1M, image
            # input. With reasoning_effort omitted it does not reason, so
            # content stays a string.
            InterfaceType.LLM: "mistral-small-2603",
            # pixtral-large-latest was retired (2026-05-31). Mistral Small 4
            # is multimodal and current, so it doubles as the VLM default.
            InterfaceType.VLM: "mistral-small-2603",
            InterfaceType.EMBEDDING: "mistral-embed",
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "mistral-small-2603",
                "mistral-large-4",
                "mistral-large-latest",
                "mistral-small-latest",
                "ministral-14b-2512",
                "zai-glm-5-4",
            ),
            InterfaceType.VLM: (
                "mistral-small-2603",
                "mistral-large-4",
                "mistral-large-latest",
                "mistral-small-latest",
                "ministral-14b-2512",
            ),
        },
    ),
    "together": ProviderProfile(
        key="together",
        session_accumulation=True,
        api_key_env="TOGETHER_API_KEY",
        base_url_env="TOGETHER_BASE_URL",
        # api.together.ai is the current docs domain; the legacy
        # api.together.xyz still resolves.
        default_base_url="https://api.together.ai/v1",
        display_name="Together AI",
        settings_key="together",
        connection_test_model="deepseek-ai/DeepSeek-V4.1-Flash",
        supports_model_discovery=True,
        # Together's serverless models cap output well below our default;
        # Llama-3.3-70B ~16k. Exceeding it 4xxes.
        max_output_tokens=16384,
        default_models={
            # The Llama 3.x / 4 Scout serverless models are removed
            # (https://docs.together.ai/docs/deprecations). DeepSeek V4.1
            # Flash: $0.30/$1.20 per 1M, strong at multi-step tool use. Together
            # serves it without image input, so the VLM default is a model
            # in Together's vision table
            # (https://docs.together.ai/docs/serverless-models).
            InterfaceType.LLM: "deepseek-ai/DeepSeek-V4.1-Flash",
            InterfaceType.VLM: "nvidia/NVIDIA-Nemotron-3.5-Super-VL",
            # Together no longer serves any serverless embedding model.
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "deepseek-ai/DeepSeek-V4.1-Flash",
                "moonshotai/Kimi-K3.1-Pro",
                "nvidia/NVIDIA-Nemotron-3.5-Super-VL",
                "zai-org/GLM-5.3-Flash",
                "zai-org/GLM-5.3",
                "moonshotai/Kimi-K3",
            ),
            InterfaceType.VLM: (
                "nvidia/NVIDIA-Nemotron-3.5-Super-VL",
                "moonshotai/Kimi-K3.1-Pro",
                "moonshotai/Kimi-K3",
            ),
        },
    ),
    "fireworks": ProviderProfile(
        key="fireworks",
        session_accumulation=True,
        api_key_env="FIREWORKS_API_KEY",
        base_url_env="FIREWORKS_BASE_URL",
        default_base_url="https://api.fireworks.ai/inference/v1",
        display_name="Fireworks",
        settings_key="fireworks",
        connection_test_model="accounts/fireworks/models/deepseek-v4p1-flash",
        supports_model_discovery=True,
        default_models={
            # `p`-for-dot version naming: v4p1 = 4.1. glm-5p2 lost serverless
            # on 2026-09-25, and qwen2p5-vl-32b / llama-v3p1-8b are not
            # serverless. DeepSeek V4.1 Flash is serverless, $0.30/$1.20 per
            # 1M, image input (fireworks.ai/models/deepseek-ai/deepseek-v4p1-flash).
            InterfaceType.LLM: "accounts/fireworks/models/deepseek-v4p1-flash",
            InterfaceType.VLM: "accounts/fireworks/models/deepseek-v4p1-flash",
            # Legacy embedding models are addressed by their Hugging Face id
            # (https://docs.fireworks.ai/guides/querying-embeddings-models).
            InterfaceType.EMBEDDING: "nomic-ai/nomic-embed-text-v1.5",
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "accounts/fireworks/models/deepseek-v4p1-flash",
                "accounts/fireworks/models/kimi-k3p1-pro",
                "accounts/fireworks/models/qwen4-max",
                "accounts/fireworks/models/minimax-m3p1-flash",
                "accounts/fireworks/models/glm-5p3-flash",
                "accounts/fireworks/models/glm-5p3",
                "accounts/fireworks/models/qwen3p8-max",
                "accounts/fireworks/models/kimi-k3",
            ),
            InterfaceType.VLM: (
                "accounts/fireworks/models/deepseek-v4p1-flash",
                "accounts/fireworks/models/kimi-k3p1-pro",
                "accounts/fireworks/models/qwen4-max",
                "accounts/fireworks/models/minimax-m3p1-flash",
                "accounts/fireworks/models/glm-5p3-flash",
                "accounts/fireworks/models/qwen3p8-max",
                "accounts/fireworks/models/kimi-k3",
            ),
        },
    ),
    "cerebras": ProviderProfile(
        key="cerebras",
        session_accumulation=True,
        api_key_env="CEREBRAS_API_KEY",
        base_url_env="CEREBRAS_BASE_URL",
        default_base_url="https://api.cerebras.ai/v1",
        display_name="Cerebras",
        settings_key="cerebras",
        # Cerebras' catalog is small and churns; gpt-oss-120b is their
        # long-lived production model (stable pick for the auth test too).
        connection_test_model="gpt-oss-120b",
        supports_model_discovery=True,
        # Cerebras' OpenAI-compat endpoint documents max_completion_tokens;
        # gpt-oss-120b output cap is 32k (free) — exceeding it errors.
        uses_max_completion_tokens=True,
        max_output_tokens=32000,
        # Cerebras documents prompt_cache_key as a routing hint (max 1024
        # chars) and reports hits in prompt_tokens_details.cached_tokens.
        supports_prompt_cache_key=True,
        default_models={
            InterfaceType.LLM: "gpt-oss-120b",
            # Cerebras is a speed-focused, text-only inference stack — no
            # vision model on the chat endpoint (VLM field stays hidden).
            InterfaceType.VLM: None,
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "gpt-oss-120b",
                "qwen-3.8-27b",
            ),
        },
    ),
    "qwen": ProviderProfile(
        key="qwen",
        session_accumulation=True,
        api_key_env="DASHSCOPE_API_KEY",
        base_url_env="DASHSCOPE_BASE_URL",
        # International (Singapore) endpoint; keys are region-scoped.
        # Alibaba is migrating to workspace-scoped maas.aliyuncs.com
        # domains, but this legacy intl domain needs no WorkspaceId.
        default_base_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        display_name="Qwen (Alibaba)",
        settings_key="qwen",
        # qwen-flash goes offline on 2027-03-01.
        connection_test_model="qwen3.8-flash",
        supports_model_discovery=True,
        # DashScope documents temperature range [0, 2) and "do not set to 0"
        # — send a small positive value instead of the caller's 0.0.
        # (json_object works because our prompts contain the word "json".)
        fixed_temperature=0.01,
        # Qwen output caps are well under our default; 8k is a safe ceiling.
        max_output_tokens=8192,
        default_models={
            # Qwen3.7 Plus: the Plus tier below Qwen3.8 Max, $0.40/$1.60 per
            # 1M up to 256K input, image input. qwen-max is legacy and
            # qwen-vl-max was retired on 2026-10-10
            # (https://www.alibabacloud.com/help/en/model-studio/models).
            InterfaceType.LLM: "qwen3.7-plus",
            InterfaceType.VLM: "qwen3.7-plus",
            InterfaceType.EMBEDDING: "text-embedding-v4",
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "qwen3.7-plus",
                "qwen4-max",
                "qwen3.8-flash",
                "qwen4-35b-a3b",
            ),
            InterfaceType.VLM: (
                "qwen3.7-plus",
                "qwen4-max",
                "qwen3.8-flash",
                "qwen4-35b-a3b",
            ),
        },
    ),
    "huggingface": ProviderProfile(
        key="huggingface",
        session_accumulation=True,
        api_key_env="HF_TOKEN",
        base_url_env="HF_ROUTER_BASE_URL",
        default_base_url="https://router.huggingface.co/v1",
        display_name="Hugging Face",
        settings_key="huggingface",
        # Hub ids, optionally suffixed with a provider (":groq") or policy
        # (":fastest" default, ":cheapest"). Gated repos (Llama) fail for
        # users who have not accepted the license, so test an ungated one.
        connection_test_model="deepseek-ai/DeepSeek-V4.1-Flash",
        supports_model_discovery=True,
        default_models={
            # DeepSeek V4.1 Flash: routable through several providers,
            # $0.20-0.30/$0.60-1.20 per 1M, image input. Qwen2.5-VL-7B is no
            # longer listed by the router.
            InterfaceType.LLM: "deepseek-ai/DeepSeek-V4.1-Flash",
            InterfaceType.VLM: "deepseek-ai/DeepSeek-V4.1-Flash",
            # The router's OpenAI-compatible /v1 surface is chat-only; no
            # /v1/embeddings, so no embedding default here.
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "deepseek-ai/DeepSeek-V4.1-Flash",
                "moonshotai/Kimi-K3.1-Pro",
                "Qwen/Qwen4-35B-A3B",
                "MiniMaxAI/MiniMax-M3.1-Flash",
                "zai-org/GLM-5.3-Flash",
                "zai-org/GLM-5.3",
                "Qwen/Qwen3.8-27B",
                "moonshotai/Kimi-K3",
            ),
            InterfaceType.VLM: (
                "deepseek-ai/DeepSeek-V4.1-Flash",
                "moonshotai/Kimi-K3.1-Pro",
                "Qwen/Qwen4-35B-A3B",
                "MiniMaxAI/MiniMax-M3.1-Flash",
                "zai-org/GLM-5.3-Flash",
                "Qwen/Qwen3.8-27B",
                "moonshotai/Kimi-K3",
            ),
        },
    ),
    "nvidia": ProviderProfile(
        key="nvidia",
        session_accumulation=True,
        api_key_env="NVIDIA_API_KEY",
        base_url_env="NVIDIA_BASE_URL",
        default_base_url="https://integrate.api.nvidia.com/v1",
        display_name="NVIDIA NIM",
        settings_key="nvidia",
        connection_test_model="z-ai/glm-5.3-flash",
        supports_model_discovery=True,
        # NIM caps output low; Hermes ships 16384 as its battle-tested value.
        max_output_tokens=16384,
        default_models={
            # meta/llama-3.3-70b-instruct, meta/llama-3.1-8b-instruct and
            # nvidia/nv-embedqa-e5-v5 reached end of life in August 2026 (the
            # API answers 410). NIM retires hosted models quickly; re-check
            # GET /v1/models when bumping these. DeepSeek V4.1 Flash left on
            # 2026-11-16 and Kimi K3 on 2026-10-15; GLM-5.3 Flash is served
            # and takes images.
            InterfaceType.LLM: "z-ai/glm-5.3-flash",
            InterfaceType.VLM: "z-ai/glm-5.3-flash",
            InterfaceType.EMBEDDING: "nvidia/nemotron-3.5-embed-1b",
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "z-ai/glm-5.3-flash",
                "moonshotai/kimi-k3.1-pro",
                "minimaxai/minimax-m3.1-flash",
                "mistralai/mistral-large-4-1t-a52b",
                "nvidia/nemotron-3.5-super-vl-120b-a12b",
                "nvidia/nemotron-3-ultra-550b-a55b",
                "nvidia/nemotron-3.5-bolt-e4b",
            ),
            InterfaceType.VLM: (
                "z-ai/glm-5.3-flash",
                "nvidia/nemotron-3.5-super-vl-120b-a12b",
                "moonshotai/kimi-k3.1-pro",
                "minimaxai/minimax-m3.1-flash",
                "mistralai/mistral-large-4-1t-a52b",
            ),
        },
    ),
    "perplexity": ProviderProfile(
        key="perplexity",
        session_accumulation=True,
        api_key_env="PERPLEXITY_API_KEY",
        base_url_env="PERPLEXITY_BASE_URL",
        # Legacy Sonar chat-completions surface. Perplexity ended it on
        # 2026-09-27: POST /chat/completions now answers 403
        # "chat_completions_not_available" for every model, so this
        # provider fails until it moves to the Agent API (POST /v1/agent,
        # Responses-style input/output; model "perplexity/sonar" or a
        # preset; https://docs.perplexity.ai/docs/agent-api/).
        default_base_url="https://api.perplexity.ai",
        display_name="Perplexity",
        settings_key="perplexity",
        connection_test_model="sonar",
        # Perplexity's chat API hard-400s on response_format json_object (it
        # only accepts text/json_schema); fall back to prompt-instructed JSON.
        supports_json_object=False,
        # Perplexity does NOT expose GET /v1/models, so the settings list is
        # the suggestions below. Sonar Chat Completions support ended on
        # 2026-09-27: synchronous requests still answer, reformulated as
        # Agent API requests
        # (https://docs.perplexity.ai/docs/agent-api/migrate-from-sonar/overview.md).
        default_models={
            InterfaceType.LLM: "sonar-pro",
            # Sonar accepts image input but is search-grounded, not a general
            # describe-image VLM — intentionally no VLM default.
            InterfaceType.VLM: None,
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
        suggested_models={
            InterfaceType.LLM: (
                "sonar-pro",
                "sonar",
                "sonar-reasoning-pro",
            ),
        },
    ),
    # GitHub Copilot is temporarily disabled (commented out, not removed).
    # The OAuth backend (craftos_integrations/.../llm_oauth/copilot.py) and its
    # tests remain intact; re-enable by uncommenting this profile.
    # "copilot": ProviderProfile(
    #     key="copilot",
    #     session_accumulation=True,
    #     # Subscription-only provider: no API-key mode exists. Without a
    #     # connected GitHub Copilot seat, calls fail with a classified auth
    #     # error pointing at Settings.
    #     default_base_url="https://api.githubcopilot.com",
    #     display_name="GitHub Copilot",
    #     requires_api_key=False,
    #     oauth_backend="copilot",
    #     subscription_label="Sign in with GitHub",
    #     subscription_models=("gpt-4o", "gpt-5.2"),
    #     subscription_default_model="gpt-4o",
    #     connection_test_model="gpt-4o",
    #     default_models={
    #         InterfaceType.LLM: "gpt-4o",
    #         InterfaceType.VLM: None,
    #         InterfaceType.EMBEDDING: None,
    #         InterfaceType.IMAGE_GEN: None,
    #         InterfaceType.VIDEO_GEN: None,
    #     },
    # ),
    "lmstudio": ProviderProfile(
        key="lmstudio",
        session_accumulation=True,
        base_url_env="LMSTUDIO_BASE_URL",
        default_base_url="http://localhost:1234/v1",
        display_name="LM Studio (Local)",
        requires_api_key=False,
        # LM Studio's OpenAI-compat endpoint supports json_schema, not
        # json_object — omit response_format and rely on prompt-instructed
        # JSON (vLLM and llama.cpp DO accept json_object, so they keep it).
        supports_json_object=False,
        # /v1/models discovery stays available for tooling, but the settings
        # UI keeps the model id free-text for local servers (local_kind set):
        # the user types whatever they loaded. The default below is a common
        # LM Studio download so the field is never blank.
        supports_model_discovery=True,
        local_kind="lmstudio",
        connection_test_model="openai/gpt-oss-20b",
        default_models={
            InterfaceType.LLM: "openai/gpt-oss-20b",
            # Vision runs if the user has a VLM loaded; Qwen2.5-VL is a common
            # LM Studio vision download.
            InterfaceType.VLM: "qwen2.5-vl-7b-instruct",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
    ),
    "vllm": ProviderProfile(
        key="vllm",
        session_accumulation=True,
        base_url_env="VLLM_BASE_URL",
        default_base_url="http://localhost:8000/v1",
        display_name="vLLM (Local)",
        requires_api_key=False,
        # vLLM serves exactly one model. Discovery stays available for
        # tooling; the settings UI model field is free-text (local_kind).
        supports_model_discovery=True,
        local_kind="vllm",
        connection_test_model="meta-llama/Llama-3.1-8B-Instruct",
        default_models={
            InterfaceType.LLM: "meta-llama/Llama-3.1-8B-Instruct",
            InterfaceType.VLM: "Qwen/Qwen2.5-VL-7B-Instruct",
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
    ),
    "llamacpp": ProviderProfile(
        key="llamacpp",
        session_accumulation=True,
        base_url_env="LLAMACPP_BASE_URL",
        default_base_url="http://localhost:8080/v1",
        display_name="llama.cpp (Local)",
        requires_api_key=False,
        # llama-server serves one loaded model. Discovery stays available for
        # tooling; the settings UI model field is free-text (local_kind).
        supports_model_discovery=True,
        local_kind="llamacpp",
        connection_test_model="llama-3.1-8b-instruct",
        default_models={
            InterfaceType.LLM: "llama-3.1-8b-instruct",
            InterfaceType.VLM: None,
            InterfaceType.EMBEDDING: None,
            InterfaceType.IMAGE_GEN: None,
            InterfaceType.VIDEO_GEN: None,
        },
    ),
}


def get_profile(provider: str) -> ProviderProfile:
    """Return the profile for ``provider``.

    Raises the same ``ValueError`` the factory has always raised for unknown
    providers, so the error contract is unchanged.
    """
    try:
        return PROVIDER_CONFIG[provider]
    except KeyError:
        raise ValueError(f"Unsupported provider: {provider}") from None


def _sanity_check_profiles() -> None:
    """Registry invariants (Phase 0/1 gate; cheap, import-time)."""
    seen_settings_keys: Dict[str, str] = {}
    for key, profile in PROVIDER_CONFIG.items():
        assert profile.key == key, f"profile.key mismatch for {key!r}"
        assert profile.display_name, f"missing display_name for {key!r}"
        if profile.requires_api_key:
            assert profile.api_key_env, f"missing api_key_env for {key!r}"
            assert profile.settings_key, f"missing settings_key for {key!r}"
        if profile.settings_key:
            prior = seen_settings_keys.setdefault(profile.settings_key, key)
            assert prior == key, (
                f"settings_key {profile.settings_key!r} shared by {prior!r} and {key!r}"
            )


_sanity_check_profiles()
