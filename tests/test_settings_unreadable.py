"""A settings.json that cannot be read is never overwritten: it holds the
user's API keys. Defaults are used until it can be read again."""

import json

import pytest

from agent_core.core.impl.settings.manager import SettingsManager
from app import config, settings_store
from app.settings_store import SettingsUnreadableError, read_settings, write_settings
from app.ui_layer.settings import (
    general_settings,
    memory_settings,
    model_settings,
    proactive_settings,
    provider_settings,
)

GOOD = {
    "model": {"llm_provider": "openai"},
    "api_keys": {"openai": "sk-user-key"},
    "general": {"ui_language": "ja"},
}
BROKEN = json.dumps(GOOD, indent=2).replace('"sk-user-key"', '"sk-user-key",,')


@pytest.fixture
def settings_path(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    for module in (
        config,
        model_settings,
        provider_settings,
        memory_settings,
        proactive_settings,
    ):
        monkeypatch.setattr(module, "SETTINGS_CONFIG_PATH", path)
    monkeypatch.setattr(config, "_settings_cache", None)
    monkeypatch.setattr(settings_store, "_unreadable", {})
    return path


def _every_way_to_save():
    return {
        "provider key": lambda: provider_settings.save_settings_to_json(
            "anthropic", "new"
        ),
        "endpoint": lambda: provider_settings.save_remote_endpoint("http://x"),
        "auth mode": lambda: provider_settings._persist_auth_mode("anthropic", "x"),
        "custom provider": lambda: provider_settings.save_custom_provider(
            "mine", {"base_url": "https://example.com/v1"}
        ),
        "model": lambda: model_settings.update_model_settings(
            llm_model="m", include_subscription_status=False
        ),
        "slow mode": lambda: model_settings.set_slow_mode(True),
        "step reasoning": lambda: model_settings.set_decision_reasoning(
            "anthropic", True
        ),
        "memory": lambda: memory_settings.set_memory_mode(False),
        "memory threshold": lambda: memory_settings.set_memory_processing_threshold(5),
        "proactive": lambda: proactive_settings.set_proactive_mode(False),
        "language": lambda: general_settings.update_general_settings(
            {"language": "fr"}
        ),
        "os language": config.detect_and_save_os_language,
        "mini browser": lambda: config.set_mini_browser_setting("max_fps", 10),
    }


@pytest.mark.parametrize("name", sorted(_every_way_to_save()))
def test_no_save_overwrites_an_unreadable_file(settings_path, name):
    settings_path.write_text(BROKEN, encoding="utf-8")
    try:
        result = _every_way_to_save()[name]()
    except SettingsUnreadableError as exc:
        result = {"success": False, "error": str(exc)}
    assert settings_path.read_text(encoding="utf-8") == BROKEN
    if isinstance(result, dict):
        assert result["success"] is False
        assert result["error"].endswith("CraftBot could not read its settings.")


def test_defaults_are_used_until_the_file_is_corrected(settings_path):
    settings_path.write_text(BROKEN, encoding="utf-8")
    assert config.get_llm_provider() == "anthropic"
    assert config.get_api_key("openai") == ""
    assert settings_store.unreadable_reason(settings_path).startswith("line ")

    settings_path.write_text(json.dumps(GOOD), encoding="utf-8")
    assert config.get_llm_provider() == "openai"
    assert config.get_api_key("openai") == "sk-user-key"
    assert settings_store.unreadable_reason(settings_path) is None
    assert memory_settings.set_memory_mode(False)["success"]
    saved = json.loads(settings_path.read_text(encoding="utf-8"))
    assert saved["api_keys"] == GOOD["api_keys"]
    assert saved["memory"]["enabled"] is False


def test_a_read_that_failed_for_a_moment_does_not_save_defaults(
    settings_path, monkeypatch
):
    """The snapshot in hand is defaults even if the file is fine by the time
    it is written."""
    settings_path.write_text(json.dumps(GOOD), encoding="utf-8")
    real = settings_store._read_text
    failing = [True]

    def flaky(path):
        if failing.pop() if failing else False:
            raise OSError("The device is not ready")
        return real(path)

    monkeypatch.setattr(settings_store, "_read_text", flaky)
    result = memory_settings.set_memory_mode(False)
    assert not result["success"]
    assert json.loads(settings_path.read_text(encoding="utf-8")) == GOOD
    assert memory_settings.set_memory_mode(False)["success"]


@pytest.mark.parametrize("content", ["", "\r\n", "\0" * 64])
def test_a_file_with_nothing_in_it_can_be_written(settings_path, content):
    settings_path.write_text(content, encoding="utf-8")
    assert read_settings(settings_path) is None
    assert provider_settings.save_settings_to_json("openai", "sk-new")
    assert json.loads(settings_path.read_text())["api_keys"]["openai"] == "sk-new"


def test_a_byte_order_mark_is_not_damage(settings_path):
    settings_path.write_text(json.dumps(GOOD), encoding="utf-8-sig")
    assert config.get_api_key("openai") == "sk-user-key"


@pytest.mark.parametrize("content", ["[1, 2]", '"text"', "3"])
def test_json_that_is_not_an_object_is_unreadable(settings_path, content):
    settings_path.write_text(content, encoding="utf-8")
    with pytest.raises(SettingsUnreadableError):
        read_settings(settings_path)
    with pytest.raises(SettingsUnreadableError):
        write_settings(settings_path, GOOD)
    assert settings_path.read_text(encoding="utf-8") == content


def test_hot_reload_keeps_the_settings_in_use_during_a_broken_edit(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(GOOD), encoding="utf-8")
    manager = object.__new__(SettingsManager)
    manager._initialized = False
    manager.__init__()
    manager.initialize(path)
    changes = []
    manager.register_reload_callback(lambda new, old: changes.append(new))

    path.write_text(BROKEN, encoding="utf-8")
    assert manager.reload()["success"] is False
    assert manager.llm_provider == "openai" and not changes
    assert manager.save() is False
    assert path.read_text(encoding="utf-8") == BROKEN

    path.write_text(json.dumps(GOOD), encoding="utf-8")
    assert manager.reload()["success"] is True and changes


def test_the_user_reads_one_plain_message(settings_path, monkeypatch):
    """No path, no line numbers, no error box: the reason is in the log."""
    import asyncio
    from types import SimpleNamespace

    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    shown = []

    async def display(*message):
        shown.append(message)

    named = SimpleNamespace(state=SimpleNamespace(agent_name="Sage"))
    monkeypatch.setattr("app.onboarding.onboarding_manager", named)
    adapter = SimpleNamespace(_display_chat_message=display)
    settings_path.write_text(BROKEN, encoding="utf-8")
    config.get_llm_provider()
    asyncio.run(BrowserAdapter._report_unreadable_settings(adapter))
    ((sender, message, style),) = shown
    assert (sender, style) == ("Sage", "agent")
    assert "settings.json" not in message and "\n" not in message
