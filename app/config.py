# -*- coding: utf-8 -*-
"""
Root config for base agent, should be overwrite by specialise agent

All configuration is read from settings.json - no .env file is used.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app import paths
from app.settings_store import (
    SettingsUnreadableError,
    load_settings,
    read_settings,
    settings_transaction,
    settings_write_lock,
    write_settings,
)


def get_project_root() -> Path:
    """Root for runtime STATE — agent_file_system, chroma_db_memory, dbs, logs.

    Dev checkout: the repo, so a developer's data sits beside their code.
    Managed install: the per-user data dir (%LOCALAPPDATA%\\CraftBot on
    Windows, ~/Library/Application Support/CraftBot on macOS,
    ${XDG_DATA_HOME}/craftbot on Linux), so the install directory stays
    replaceable and an upgrade cannot take the user's history with it.

    app/paths.py makes that call; see it for why a marker file rather than
    sniffing for install.py decides which is which.
    """
    root = paths.STATE_ROOT
    root.mkdir(parents=True, exist_ok=True)
    return root


PROJECT_ROOT = get_project_root()
AGENT_WORKSPACE_ROOT = PROJECT_ROOT / "agent_file_system/workspace"
AGENT_FILE_SYSTEM_PATH = PROJECT_ROOT / "agent_file_system"
# Per-session workspace dirs live under here (one folder per session id). Each
# holds that session's EVENT.md / EVENT_UNPROCESSED.md / NOTE.md.
AGENT_SESSIONS_ROOT = AGENT_WORKSPACE_ROOT / "sessions"
# Ephemeral staging area where the memory run assembles every session's
# EVENT_UNPROCESSED.md into one time-ordered file for the memory-processor
# skill. Rebuilt fresh each run and deleted on run-end (see
# app/memory/unprocessed_queue.py).
MEMORY_STAGING_DIR = AGENT_WORKSPACE_ROOT / ".memory_staging"
APP_DATA_PATH = PROJECT_ROOT / "app" / "data"
APP_CONFIG_PATH = PROJECT_ROOT / "app" / "config"
AGENT_FILE_SYSTEM_TEMPLATE_PATH = APP_DATA_PATH / "agent_file_system_template"
AGENT_MEMORY_CHROMA_PATH = PROJECT_ROOT / "chroma_db_memory"
SETTINGS_CONFIG_PATH = APP_CONFIG_PATH / "settings.json"
CONNECTION_TEST_MODELS_CONFIG_PATH = APP_CONFIG_PATH / "connection_test_models.json"

# ─────────────────────────────────────────────────────────────────────────────
# Settings Reader - Single source of truth for all configuration
# ─────────────────────────────────────────────────────────────────────────────

_settings_cache: Optional[Dict[str, Any]] = None


def invalidate_settings_cache() -> None:
    """Invalidate the settings cache so the next get_settings() call re-reads from disk."""
    global _settings_cache
    _settings_cache = None


# Context budget settings. The decision to summarize the event stream is made
# on the WHOLE request against the serving model's own window, from the model
# catalog (see ActionRouter / LLMInterface.fits_context):
#   model.context_window        the window of a model the catalog does not
#                               list (local servers, custom endpoints)
#   context.keep_recent_tokens  most recent events kept verbatim after a fold
#   context.idle_fold_minutes   the main session is folded once it has made no
#                               model call for this long (0: never)...
#   context.idle_fold_percent   ...and the events a fold would collapse are at
#                               least this share of the input budget (0: never)
# A key that is absent takes the shipped value from _get_default_settings();
# a key that is present but invalid is a ConfigurationError.


class ConfigurationError(ValueError):
    """A required setting is missing or invalid in settings.json."""


def _get_default_settings() -> Dict[str, Any]:
    """Return default settings structure.

    The "version" field here is dead data — get_app_version() reads the
    bundled VERSION file instead. Kept in the defaults for backwards-
    compatibility with any downstream code that reads settings["version"]
    directly. Don't rely on it for anything that matters.
    """
    from app.desktop_mascot import DEFAULTS as DESKTOP_MASCOT_DEFAULTS

    return {
        "version": "0.0.0",
        "general": {"agent_name": "CraftBot"},
        "proactive": {"enabled": True},
        "memory": {"enabled": True},
        "context": {
            "keep_recent_tokens": 20000,
            "idle_fold_minutes": 60,
            "idle_fold_percent": 40,
        },
        "model": {
            "llm_provider": "anthropic",
            "vlm_provider": "anthropic",
            "image_gen_provider": "openai",
            "video_gen_provider": "byteplus",
            "llm_model": None,
            "vlm_model": None,
            "context_window": 128000,
            "image_gen_model": None,
            "video_gen_model": None,
            "slow_mode": False,
            "slow_mode_tpm_limit": 30000,
            "decision_reasoning": {},
        },
        "api_keys": {
            "openai": "",
            "anthropic": "",
            "google": "",
            "byteplus": "",
            "openrouter": "",
        },
        "endpoints": {
            "remote_model_url": "",
            "byteplus_base_url": "https://ark.ap-southeast.bytepluses.com/api/v3",
            "google_api_base": "",
            "google_api_version": "",
            "openrouter_base_url": "",
            "aws_region": "us-east-1",
        },
        "aws_credentials": {
            "access_key_id": "",
            "secret_access_key": "",
            "session_token": "",
        },
        "web_search": {
            "google_cse_id": "",
            "google_cse_base_url": "",
        },
        "gui": {
            "enabled": True,
            "use_omniparser": False,
            "omniparser_url": "http://127.0.0.1:7861",
        },
        # False: only the agent workspace is indexed at startup. True also
        # crawls and watches every local drive (slow on a first start, and
        # macOS asks for Desktop/Documents/Downloads access).
        "file_index": {
            "prewarm_all_drives": False,
        },
        # Read through get_mini_browser_settings(), which validates each value.
        "mini_browser": {
            "headless": True,
            "adblock": True,
            # Human-like mouse and typing: slower, for sites with bot checks.
            "humanlike": False,
            "show_cursor": True,
            "sound": True,  # applies at the browser's next start
            "max_fps": 30,
            "jpeg_quality": 90,
            "search_url": "https://duckduckgo.com/?q={query}",
            "allow_file_urls": False,
            "max_agent_tabs": 6,
            # A session's browser closes this long after its panel was closed
            # and its agent's run ended (0 = never).
            "idle_shutdown_minutes": 60,
            "max_running_browsers": 4,  # session browsers running at once
            "locale": "",  # "" = the OS locale
            "channel": "chromium",  # "" = Playwright's bundled headless shell
            # After an action: DOM quiet time that counts as settled, the cap
            # on that wait, and the cap on waiting for the requests it started.
            "settle_quiet_ms": 120,
            "settle_max_ms": 1500,
            "data_wait_ms": 4000,
            # Only the newest page view stays in full in an agent's context.
            "latest_page_view_only": True,
        },
        # Read through get_desktop_mascot_settings().
        "desktop_mascot": dict(DESKTOP_MASCOT_DEFAULTS),
        # Read through get_generative_ui_settings(). Generative UI outputs get
        # their map tiles through CraftBot (app.map_tiles), which fetches them
        # from this server: the sandboxed page cannot identify itself.
        "generative_ui": {
            "map_tiles_url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            "map_attribution": "© OpenStreetMap contributors",
            "map_max_zoom": 19,
        },
    }


@settings_transaction
def get_settings(reload: bool = False) -> Dict[str, Any]:
    """Load and return settings from settings.json.

    Args:
        reload: If True, reload from disk even if cached.

    Returns:
        Dictionary with all settings.
    """
    global _settings_cache

    if _settings_cache is not None and not reload:
        return _settings_cache

    _settings_cache = None
    try:
        _settings_cache = read_settings(SETTINGS_CONFIG_PATH)
    except SettingsUnreadableError:
        # Not cached: the file counts again as soon as it can be read.
        return _get_default_settings()
    if _settings_cache is None:
        _settings_cache = _get_default_settings()
    return _settings_cache


def get_app_version() -> str:
    """Get the application version.

    Lookup order:
      1. <code root>/VERSION — written by the release workflow from the git
         tag and shipped in the install payload
      2. <repo>/VERSION — a dev who wrote one locally
      3. the shipped app/config/settings.default.json["version"], so a
         checkout without a VERSION file reports the version of its code.
         Not the user's settings.json: that is a copy made when it was first
         seeded and keeps the version of that day.
      4. "0.0.0" — final fallback so the updater check fails gracefully
         (no bogus "update available" prompt).
    """
    candidates = [
        paths.CODE_ROOT / "VERSION",
        Path(__file__).resolve().parent.parent / "VERSION",
    ]
    for path in candidates:
        try:
            v = path.read_text(encoding="utf-8").strip()
            if v:
                return v
        except OSError:
            continue
    try:
        shipped = json.loads(
            (paths.CODE_ROOT / "app" / "config" / "settings.default.json").read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError):
        shipped = None
    v = shipped.get("version") if isinstance(shipped, dict) else None
    return v.strip() if isinstance(v, str) and v.strip() else "0.0.0"


def _setting(section: str, key: str) -> Any:
    """``settings.json[section][key]``, or the shipped default when absent."""
    values = get_settings().get(section)
    value = values.get(key) if isinstance(values, dict) else None
    if value is None:
        return _get_default_settings()[section][key]
    return value


def get_context_window() -> int:
    """Context window, in tokens, of a model the model catalog does not list
    (model.context_window). A catalogued model uses its own window."""
    value = _setting("model", "context_window")
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigurationError(
            "settings.json model.context_window must be a positive integer: the "
            "context window, in tokens, of a model the model catalog does not list."
        )
    return value


def _get_positive_int(section: str, key: str) -> int:
    value = _setting(section, key)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigurationError(
            f"settings.json {section}.{key} must be a positive integer."
        )
    return value


def get_keep_recent_tokens() -> int:
    """Most recent event-stream tokens kept verbatim after a fold
    (context.keep_recent_tokens); a fold keeps less when the budget is tight."""
    return _get_positive_int("context", "keep_recent_tokens")


def _get_int_in(section: str, key: str, low: int, high: Optional[int]) -> int:
    value = _setting(section, key)
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < low
        or (high is not None and value > high)
    ):
        bounds = f"from {low} to {high}" if high is not None else f"of {low} or more"
        raise ConfigurationError(
            f"settings.json {section}.{key} must be an integer {bounds}."
        )
    return value


def get_idle_fold_minutes() -> int:
    """Minutes without a model call after which the main session is folded
    (context.idle_fold_minutes); 0 turns the idle fold off."""
    return _get_int_in("context", "idle_fold_minutes", 0, None)


def get_idle_fold_percent() -> int:
    """Share of the model's input budget, in percent, that the events a fold
    would collapse must reach for the idle fold
    (context.idle_fold_percent); 0 turns the idle fold off."""
    return _get_int_in("context", "idle_fold_percent", 0, 100)


def get_llm_provider() -> str:
    """Get configured LLM provider."""
    settings = get_settings()
    return settings.get("model", {}).get("llm_provider", "anthropic")


def get_vlm_provider() -> str:
    """Get configured VLM provider."""
    settings = get_settings()
    model = settings.get("model", {})
    return model.get("vlm_provider") or model.get("llm_provider", "anthropic")


def get_llm_model() -> Optional[str]:
    """Get configured LLM model override (or None for default)."""
    settings = get_settings()
    return settings.get("model", {}).get("llm_model")


def get_vlm_model() -> Optional[str]:
    """Get configured VLM model override (or None for default)."""
    settings = get_settings()
    return settings.get("model", {}).get("vlm_model")


def get_image_gen_provider() -> str:
    """Get configured image generation provider."""
    settings = get_settings()
    model = settings.get("model", {})
    return model.get("image_gen_provider") or model.get("vlm_provider", "openai")


def get_image_gen_model() -> Optional[str]:
    """Get configured image generation model override (or None for default)."""
    settings = get_settings()
    return settings.get("model", {}).get("image_gen_model")


def get_video_gen_provider() -> str:
    """Get configured video generation provider.

    Falls back to 'byteplus', the only built-in provider with a video model
    since Google Veo and OpenAI Sora were retired upstream.
    """
    settings = get_settings()
    model = settings.get("model", {})
    return model.get("video_gen_provider") or "byteplus"


def get_video_gen_model() -> Optional[str]:
    """Get configured video generation model override (or None for default)."""
    settings = get_settings()
    return settings.get("model", {}).get("video_gen_model")


def get_api_key(provider: str) -> str:
    """Get API key for a provider.

    Args:
        provider: Provider name (openai, anthropic, google, byteplus)

    Returns:
        API key string (empty string if not configured)
    """
    settings = get_settings()
    api_keys = settings.get("api_keys", {})

    # Map provider names to settings keys
    key_map = {
        "openai": "openai",
        "anthropic": "anthropic",
        "gemini": "google",
        "google": "google",
        "byteplus": "byteplus",
        "openrouter": "openrouter",
    }

    settings_key = key_map.get(provider, provider)
    return api_keys.get(settings_key, "")


def get_extra_api_keys(provider: str) -> list:
    """Extra pool credentials for a provider (Phase 5, FR-7).

    settings.json: {"extra_api_keys": {"<settings_key>": ["key2", "key3"]}}.
    The primary key stays in api_keys (untouched agent self-config path);
    extras only ever matter when the primary is cooling down.
    """
    settings = get_settings()
    block = settings.get("extra_api_keys", {})
    if not isinstance(block, dict):
        return []
    # Accept both the provider key and its settings_key alias (gemini/google).
    key_map = {"gemini": "google"}
    entries = block.get(provider) or block.get(key_map.get(provider, provider)) or []
    return (
        [k for k in entries if isinstance(k, str) and k]
        if isinstance(entries, list)
        else []
    )


def get_fallback_providers() -> list:
    """Ordered cross-provider fallback chain (Phase 5, FR-9).

    settings.json: {"model": {"fallback_providers": ["openrouter", ...]}}.
    Empty by default — fallback is strictly opt-in.
    """
    settings = get_settings()
    chain = settings.get("model", {}).get("fallback_providers", [])
    return (
        [p for p in chain if isinstance(p, str) and p]
        if isinstance(chain, list)
        else []
    )


def get_custom_providers() -> Dict[str, Any]:
    """Return the user-defined custom_providers block from settings.json.

    Shape (Phase 3, docs/PROVIDER_LAYER_CATCHUP.md section 7.2):
        {"<name>": {"base_url": ..., "wire": ..., "api_key_env": ...,
                    "display_name": ..., "models": [...], "headers": {...},
                    "supports_prompt_cache_key": bool}}

    Inline API keys are NOT stored here — save_custom_provider() routes them
    into the regular api_keys block under the provider's name, so the whole
    existing key plumbing (get_api_key, settings UI, agent self-config)
    works unchanged for custom providers.
    """
    settings = get_settings()
    block = settings.get("custom_providers", {})
    return block if isinstance(block, dict) else {}


def get_base_url(provider: str) -> Optional[str]:
    """Get base URL for a provider.

    Args:
        provider: Provider name (byteplus, remote)

    Returns:
        Base URL string or None if not configured
    """
    settings = get_settings()
    endpoints = settings.get("endpoints", {})

    if provider == "gemini" or provider == "google":
        # Gemini's override lives under the legacy google_api_base key and
        # has no profile-derived slot (native wire, URL not exposed in UI).
        return endpoints.get("google_api_base") or None
    if provider == "bedrock":
        # For Bedrock the "base URL" slot carries the AWS region.
        region = (
            endpoints.get("aws_region")
            or os.environ.get("AWS_DEFAULT_REGION")
            or os.environ.get("AWS_REGION")
        )
        return region or "us-east-1"

    # Every other provider: the saved endpoint under its profile-derived
    # endpoints key, else the profile default. Covers local servers
    # (lmstudio/vllm/llamacpp), the new cloud providers, and custom
    # providers — not just the legacy byteplus/remote/openrouter trio.
    from agent_core.core.models.registry import get_registry

    profile = get_registry().get(provider)
    if profile is None:
        return None
    url = endpoints.get(profile.settings_endpoint_key, "")
    return url if url else profile.default_base_url


def get_aws_credentials() -> Dict[str, str]:
    """Get AWS credentials for the Bedrock provider.

    Returns a dict with access_key_id, secret_access_key, session_token, and
    region. Values fall back from settings.json → env vars → empty string so
    boto3's default credential chain still works when running on an EC2/ECS
    host with an IAM role.
    """
    settings = get_settings()
    aws = settings.get("aws_credentials", {}) or {}
    endpoints = settings.get("endpoints", {}) or {}

    return {
        "access_key_id": aws.get("access_key_id")
        or os.environ.get("AWS_ACCESS_KEY_ID", "")
        or "",
        "secret_access_key": aws.get("secret_access_key")
        or os.environ.get("AWS_SECRET_ACCESS_KEY", "")
        or "",
        "session_token": aws.get("session_token")
        or os.environ.get("AWS_SESSION_TOKEN", "")
        or "",
        "region": endpoints.get("aws_region")
        or os.environ.get("AWS_DEFAULT_REGION")
        or os.environ.get("AWS_REGION")
        or "us-east-1",
    }


def get_connection_test_model(provider: str) -> Optional[str]:
    """Get the model ID used for connection testing for a provider.

    Args:
        provider: Provider name (e.g., "anthropic", "openai", "gemini")

    Returns:
        Model ID string, or None if not configured.
    """
    try:
        with open(CONNECTION_TEST_MODELS_CONFIG_PATH, "r", encoding="utf-8") as f:
            config = json.load(f)
        return config.get(provider, {}).get("model")
    except (FileNotFoundError, json.JSONDecodeError, IOError):
        return None


def get_connection_test_config(provider: str) -> Dict[str, Any]:
    """Get the full connection test config for a provider.

    Args:
        provider: Provider name (e.g., "anthropic", "openai", "gemini")

    Returns:
        Dictionary with provider's test config, or empty dict if not found.
    """
    try:
        with open(CONNECTION_TEST_MODELS_CONFIG_PATH, "r", encoding="utf-8") as f:
            config = json.load(f)
        return config.get(provider, {})
    except (FileNotFoundError, json.JSONDecodeError, IOError):
        return {}


def get_google_api_version() -> Optional[str]:
    """Get Google API version override."""
    settings = get_settings()
    return settings.get("endpoints", {}).get("google_api_version") or None


def get_web_search_cse_id() -> str:
    """Get Google Custom Search Engine ID."""
    settings = get_settings()
    return settings.get("web_search", {}).get("google_cse_id", "")


def get_web_search_cse_base_url() -> str:
    """Get Google Custom Search API root URL override (empty for Google's)."""
    settings = get_settings()
    return settings.get("web_search", {}).get("google_cse_base_url", "")


def is_prewarm_all_drives_enabled() -> bool:
    """Whether to pre-warm the find_files index for every local drive at
    startup. Off by default: then only the agent workspace is pre-warmed."""
    settings = get_settings()
    section = settings.get("file_index")
    if not isinstance(section, dict):
        return False
    return section.get("prewarm_all_drives", False) is True


# ─────────────────────────────────────────────────────────────────────────────
# Mini Browser settings (settings.json "mini_browser"; consumed by app/mini_browser)
# ─────────────────────────────────────────────────────────────────────────────

# Serializes this module's read-modify-write of settings.json between threads
# (the Mini Browser saves from its own thread).
_settings_write_lock = settings_write_lock


def _clean_mini_browser_value(key: str, value: Any) -> Tuple[bool, Any]:
    """``(True, cleaned)`` for a usable value of setting ``key``, else ``(False, None)``.

    The rules are ``app.mini_browser.config.clean_setting``, the same ones
    the Mini Browser applies, so a value means the same however it is read.
    """
    from app.mini_browser.config import clean_setting

    return clean_setting(key, value)


def get_mini_browser_settings() -> Dict[str, Any]:
    """The Mini Browser settings: shipped defaults overlaid with settings.json.

    Every value is validated: a value of the wrong type falls back to its
    default and numbers are clamped to their range, so a hand-edited
    settings.json can never stop the browser from starting. Never raises.
    """
    defaults = _get_default_settings()["mini_browser"]
    try:
        stored = get_settings().get("mini_browser")
    except Exception:
        stored = None
    if not isinstance(stored, dict):
        stored = {}
    result: Dict[str, Any] = {}
    for key, default in defaults.items():
        ok, value = _clean_mini_browser_value(key, stored.get(key, default))
        result[key] = value if ok else default
    return result


def get_desktop_mascot_settings() -> Dict[str, Any]:
    """The mascot on the desktop (app/desktop_mascot.py). Never raises."""
    from app.desktop_mascot import read_settings

    try:
        saved = get_settings().get("desktop_mascot")
    except Exception:
        saved = None
    return read_settings(saved)


@settings_transaction
def set_desktop_mascot_settings(changes: Dict[str, Any]) -> None:
    """Save some of its settings; raises ValueError for an unusable value.

    A settings.json that cannot be read is left as it is.
    """
    from app.desktop_mascot import clean_setting

    cleaned = {key: clean_setting(key, value) for key, value in changes.items()}
    if SETTINGS_CONFIG_PATH.exists():
        settings = json.loads(SETTINGS_CONFIG_PATH.read_text(encoding="utf-8"))
    else:
        settings = _get_default_settings()
    section = settings.get("desktop_mascot")
    settings["desktop_mascot"] = {
        **(section if isinstance(section, dict) else {}),
        **cleaned,
    }
    save_settings(settings)


def get_generative_ui_settings() -> Dict[str, Any]:
    """The Generative UI settings: shipped defaults overlaid with settings.json.

    A value of the wrong shape (a tile URL that is not HTTPS or lacks any of
    {z}, {x}, {y}; a zoom outside 0-22) takes its default. Never raises.
    """
    defaults = _get_default_settings()["generative_ui"]
    try:
        stored = get_settings().get("generative_ui")
    except Exception:
        stored = None
    if not isinstance(stored, dict):
        stored = {}
    url = stored.get("map_tiles_url")
    attribution = stored.get("map_attribution")
    max_zoom = stored.get("map_max_zoom")
    return {
        "map_tiles_url": url
        if isinstance(url, str)
        and url.startswith("https://")
        and all(part in url for part in ("{z}", "{x}", "{y}"))
        else defaults["map_tiles_url"],
        "map_attribution": attribution
        if isinstance(attribution, str)
        else defaults["map_attribution"],
        "map_max_zoom": max_zoom
        if isinstance(max_zoom, int)
        and not isinstance(max_zoom, bool)
        and 0 <= max_zoom <= 22
        else defaults["map_max_zoom"],
    }


def set_mini_browser_setting(key: str, value: Any) -> None:
    """Persist one Mini Browser setting to settings.json (clamped first).

    An unknown key or an unusable value is refused with a warning and nothing
    is written. settings.json is re-read from disk under a lock so concurrent
    writers never lose each other's changes, and a settings.json that cannot
    be parsed is left untouched rather than replaced by defaults. Never
    raises. Blocking file I/O: from an event loop, call it in a worker thread.
    """
    from app.logger import logger

    if not isinstance(key, str) or key not in _get_default_settings()["mini_browser"]:
        logger.warning(f"[SETTINGS] Unknown Mini Browser setting {key!r} not saved")
        return
    ok, cleaned = _clean_mini_browser_value(key, value)
    if not ok:
        logger.warning(
            f"[SETTINGS] Invalid value for mini_browser.{key} not saved "
            f"({type(value).__name__})"
        )
        return
    with _settings_write_lock:
        try:
            settings = load_settings(SETTINGS_CONFIG_PATH, _get_default_settings())
            section = settings.get("mini_browser")
            if not isinstance(section, dict):
                section = settings["mini_browser"] = {}
            section[key] = cleaned
            save_settings(settings)
        except (OSError, ValueError, SettingsUnreadableError) as e:
            logger.warning(f"[SETTINGS] Could not save mini_browser.{key}: {e}")


def get_marketplace_ref() -> Optional[str]:
    """Branch the Agent App marketplace is read from, or None for the default.

    Set agent_app.marketplace_ref in settings.json to use another marketplace
    branch. When unset, the marketplace uses main.
    """
    settings = get_settings()
    ref = settings.get("agent_app", {}).get("marketplace_ref")
    return ref.strip() if isinstance(ref, str) and ref.strip() else None


def get_framework_toolkits_dir() -> Optional[str]:
    """Optional installed toolkit directory passed to the unchanged Agent-App CLI."""
    value = get_settings().get("agent_app", {}).get("framework_toolkits_dir")
    return value.strip() if isinstance(value, str) and value.strip() else None


def reload_settings() -> Dict[str, Any]:
    """Force reload settings from disk."""
    return get_settings(reload=True)


def is_slow_mode_enabled() -> bool:
    """Check if slow mode (rate limiting) is enabled."""
    settings = get_settings()
    return settings.get("model", {}).get("slow_mode", False)


def get_slow_mode_tpm_limit() -> int:
    """Get the tokens-per-minute limit for slow mode."""
    settings = get_settings()
    return settings.get("model", {}).get("slow_mode_tpm_limit", 30000)


def decision_reasoning_enabled(
    model_settings: Dict[str, Any], provider: Optional[str]
) -> bool:
    """Settings > Model > Step reasoning: whether each decision asks the model
    for a short "reasoning" line. Each provider has its own setting
    (``decision_reasoning``: provider id -> bool); a provider without one is
    on, except Anthropic, whose safeguards refuse some requests that ask
    Claude to write out its reasoning ("[reasoning_extraction]")."""
    saved = model_settings.get("decision_reasoning")
    value = saved.get(provider) if isinstance(saved, dict) else None
    if isinstance(value, bool):
        return value
    return provider != "anthropic"


def get_decision_reasoning(provider: Optional[str] = None) -> bool:
    """Step reasoning for ``provider`` (the configured LLM provider when None)."""
    return decision_reasoning_enabled(
        get_settings().get("model", {}), provider or get_llm_provider()
    )


@settings_transaction
def save_settings(settings: Dict[str, Any]) -> None:
    """Save settings to settings.json.

    Args:
        settings: Dictionary with settings to save.
    """
    global _settings_cache
    write_settings(SETTINGS_CONFIG_PATH, settings)
    _settings_cache = settings


def get_os_language() -> str:
    """Get OS language from settings.

    Returns:
        Language code (e.g., "en", "ja", "zh") or "en" if not set.
    """
    settings = get_settings()
    return settings.get("general", {}).get("os_language", "en")


def get_ui_language() -> str:
    """Get the browser UI language from settings.

    This governs the language of the CraftBot web interface chrome and is
    chosen by the user in Settings. It is intentionally distinct from
    ``os_language`` (which governs the language the agent converses in). Before
    the user has picked one, the initial value is derived from ``os_language``;
    the frontend normalizes the raw code to the nearest supported UI language.

    Returns:
        Language code (e.g. "en", "ja", "zh-CN") for the interface.
    """
    settings = get_settings()
    general = settings.get("general", {})
    return general.get("ui_language") or general.get("os_language", "en")


@settings_transaction
def set_ui_language(lang_code: str) -> None:
    """Persist the browser UI language to settings.json ``general.ui_language``."""
    settings = get_settings(reload=True)
    settings.setdefault("general", {})["ui_language"] = lang_code
    save_settings(settings)


def get_keep_awake() -> str:
    """When CraftBot keeps the computer awake (app/keep_awake.py)."""
    from app.keep_awake import DEFAULT_MODE, MODES

    mode = get_settings().get("general", {}).get("keep_awake")
    return mode if mode in MODES else DEFAULT_MODE


@settings_transaction
def set_keep_awake(mode: str) -> None:
    """Persist settings.json ``general.keep_awake``."""
    from app.keep_awake import MODES

    if mode not in MODES:
        raise ValueError(f"Unknown keep-awake mode: {mode}")
    settings = get_settings(reload=True)
    settings.setdefault("general", {})["keep_awake"] = mode
    save_settings(settings)


@settings_transaction
def detect_and_save_os_language() -> str:
    """Detect OS language and save to settings. Called on first launch only.

    Returns:
        Detected language code (e.g., "en", "ja", "zh").
    """
    import locale

    try:
        system_locale = locale.getdefaultlocale()[0] or "en_US"
        lang_code = system_locale.split("_")[0]  # e.g., "en", "ja", "zh"
    except Exception:
        lang_code = "en"

    # Save to settings.json
    settings = get_settings(reload=True)
    settings.setdefault("general", {})["os_language"] = lang_code
    save_settings(settings)
    return lang_code


# Memory processing configuration
PROCESS_MEMORY_AT_STARTUP: bool = (
    False  # Process EVENT_UNPROCESSED.md into MEMORY.md at startup
)
MEMORY_PROCESSING_SCHEDULE_HOUR: int = 3  # Hour (0-23) to run daily memory processing

# Credential storage mode (local-only in CraftBot)
USE_REMOTE_CREDENTIALS: bool = False

# OAuth client credentials
# Uses embedded credentials with environment variable override
# See core/credentials/embedded_credentials.py for credential management
from agent_core import get_credential

# Google (PKCE - only client_id required, secret kept for backwards compatibility)
GOOGLE_CLIENT_ID: str = get_credential("google", "client_id", "GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET: str = get_credential(
    "google", "client_secret", "GOOGLE_CLIENT_SECRET"
)

# LinkedIn (requires both client_id and client_secret)
LINKEDIN_CLIENT_ID: str = get_credential("linkedin", "client_id", "LINKEDIN_CLIENT_ID")
LINKEDIN_CLIENT_SECRET: str = get_credential(
    "linkedin", "client_secret", "LINKEDIN_CLIENT_SECRET"
)

# Outlook / Microsoft (PKCE - only client_id required)
OUTLOOK_CLIENT_ID: str = get_credential("outlook", "client_id", "OUTLOOK_CLIENT_ID")

# Slack (requires both client_id and client_secret - no PKCE support)
SLACK_SHARED_CLIENT_ID: str = get_credential(
    "slack", "client_id", "SLACK_SHARED_CLIENT_ID"
)
SLACK_SHARED_CLIENT_SECRET: str = get_credential(
    "slack", "client_secret", "SLACK_SHARED_CLIENT_SECRET"
)

# Telegram (token-based, not OAuth)
TELEGRAM_SHARED_BOT_TOKEN: str = os.environ.get("TELEGRAM_SHARED_BOT_TOKEN", "")
TELEGRAM_SHARED_BOT_USERNAME: str = os.environ.get("TELEGRAM_SHARED_BOT_USERNAME", "")

# Telegram API credentials for MTProto user login (from https://my.telegram.org)
TELEGRAM_API_ID: str = get_credential("telegram", "api_id", "TELEGRAM_API_ID")
TELEGRAM_API_HASH: str = get_credential("telegram", "api_hash", "TELEGRAM_API_HASH")

# Notion (requires both client_id and client_secret - no PKCE support)
NOTION_SHARED_CLIENT_ID: str = get_credential(
    "notion", "client_id", "NOTION_SHARED_CLIENT_ID"
)
NOTION_SHARED_CLIENT_SECRET: str = get_credential(
    "notion", "client_secret", "NOTION_SHARED_CLIENT_SECRET"
)

# HubSpot (requires both client_id and client_secret - no PKCE support)
HUBSPOT_SHARED_CLIENT_ID: str = get_credential(
    "hubspot", "client_id", "HUBSPOT_SHARED_CLIENT_ID"
)
HUBSPOT_SHARED_CLIENT_SECRET: str = get_credential(
    "hubspot", "client_secret", "HUBSPOT_SHARED_CLIENT_SECRET"
)

# Supabase (confidential OAuth app + PKCE; empty until the app is registered,
# in which case the integration offers only personal-access-token login)
SUPABASE_SHARED_CLIENT_ID: str = get_credential(
    "supabase", "client_id", "SUPABASE_SHARED_CLIENT_ID"
)
SUPABASE_SHARED_CLIENT_SECRET: str = get_credential(
    "supabase", "client_secret", "SUPABASE_SHARED_CLIENT_SECRET"
)

# Dropbox (PKCE public client: the app key is all OAuth needs; empty until
# CraftBot's Dropbox app is registered, in which case users connect with the
# App key of their own Dropbox app)
DROPBOX_SHARED_APP_KEY: str = get_credential(
    "dropbox", "app_key", "DROPBOX_SHARED_APP_KEY"
)

# monday.com (OAuth 2.1 confidential app: one-click sign-in once both are
# set; until then users connect with their personal API token)
MONDAY_SHARED_CLIENT_ID: str = get_credential(
    "monday", "client_id", "MONDAY_SHARED_CLIENT_ID"
)
MONDAY_SHARED_CLIENT_SECRET: str = get_credential(
    "monday", "client_secret", "MONDAY_SHARED_CLIENT_SECRET"
)
