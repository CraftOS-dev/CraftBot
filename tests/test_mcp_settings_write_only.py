"""Write-only MCP secrets for the settings editors (#185): env values and
stdio arguments are never sent to a client, and the form editor keeps a
stored value when its field is left empty.

They all write through ``mcp_settings`` and the runtime's validation, and
none of them may hand an env or header value to the browser, the chat, or an
exported bundle.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

import app.ui_layer.settings.mcp_settings as mcp_settings
import app.ui_layer.settings.profile_bundle as profile_bundle

SECRET = "sk-settings-SENTINEL-7777"
OTHER_SECRET = "sk-other-SENTINEL-8888"


@pytest.fixture
def config_path(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "mcp_config.json"
    monkeypatch.setattr(mcp_settings, "MCP_CONFIG_PATH", path)
    monkeypatch.setattr(profile_bundle, "MCP_CONFIG_PATH", path)
    return path


def write(path: Path, servers: List[Dict[str, Any]], **top) -> None:
    path.write_text(json.dumps({"mcp_servers": servers, **top}), encoding="utf-8")


def read(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def stitch(**overrides) -> Dict[str, Any]:
    entry = {
        "name": "stitch",
        "transport": "http",
        "url": "https://mcp.example.com/mcp",
        "headers": {"X-Api-Key": "${STITCH_KEY}", "X-Literal": SECRET},
        "env": {"STITCH_KEY": SECRET},
        "enabled": True,
    }
    entry.update(overrides)
    return entry


# ───────────────────────── Listing never carries secrets ────────────────────


def test_list_reports_env_and_headers_without_values(config_path):
    write(config_path, [stitch(), {"name": "local", "command": "x", "env": {"T": ""}}])
    servers = {s["name"]: s for s in mcp_settings.list_mcp_servers()}
    assert SECRET not in json.dumps(servers)
    http = servers["stitch"]
    assert http["transport"] == "http"
    assert http["env"] == {"STITCH_KEY": True}
    assert http["headers"] == [
        {"name": "X-Api-Key", "uses": ["STITCH_KEY"]},
        {"name": "X-Literal", "uses": []},
    ]
    assert http["needs_config"] is False
    assert servers["local"]["missing_env"] == ["T"]
    assert servers["local"]["needs_config"] is True


def test_the_mcp_get_env_path_is_gone():
    # Nothing sends mcp_get_env any more (the list says which env keys are
    # set), and get_server_env_vars returned raw secrets with no caller.
    import app.ui_layer.settings as settings
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter
    from app.ui_layer.events.resource_changes import _RESOURCE_BY_MESSAGE_TYPE

    for name in ("get_server_env_vars", "get_server_env_status"):
        assert not hasattr(mcp_settings, name), name
        assert not hasattr(settings, name), name
        assert name not in settings.__all__, name
    assert not hasattr(BrowserAdapter, "_handle_mcp_get_env")
    assert "mcp_get_env" not in _RESOURCE_BY_MESSAGE_TYPE


# ───────────────────────── Editing from the form (write-only) ───────────────


def test_saving_the_form_keeps_unchanged_secrets_without_seeing_them(config_path):
    write(config_path, [stitch(custom="kept")])
    ok, message = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "description": "Design tool",
            "url": None,  # keep
            "timeout": 60,
            "headers": [
                {"name": "x-api-key", "value": None},  # keep (case-insensitive)
                {"name": "X-Team", "value": "design"},  # new
            ],  # X-Literal omitted: removed
            "env": [{"key": "STITCH_KEY", "value": None}],
        },
        create=False,
    )
    assert ok, message
    (saved,) = read(config_path)["mcp_servers"]
    assert saved["headers"] == {"x-api-key": "${STITCH_KEY}", "X-Team": "design"}
    assert saved["env"] == {"STITCH_KEY": SECRET}
    assert saved["url"] == "https://mcp.example.com/mcp"
    assert saved["description"] == "Design tool"
    assert saved["timeout"] == 60
    assert saved["custom"] == "kept"


def test_keeping_a_value_that_does_not_exist_is_an_error(config_path):
    write(config_path, [stitch()])
    before = config_path.read_bytes()
    ok, message = mcp_settings.save_mcp_server(
        {"name": "stitch", "headers": [{"name": "X-New", "value": None}]}, create=False
    )
    assert ok is False and "Enter a value for header 'X-New'" in message
    assert config_path.read_bytes() == before


def test_an_invalid_form_is_not_saved_and_the_error_has_no_secret(config_path):
    write(config_path, [stitch()])
    before = config_path.read_bytes()
    ok, message = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "headers": [{"name": "X-Api-Key", "value": f"{SECRET}\r\nInjected: 1"}],
        },
        create=False,
    )
    assert ok is False and "control character" in message
    assert SECRET not in message
    assert config_path.read_bytes() == before


def test_creating_from_the_form_and_refusing_duplicates(config_path):
    write(config_path, [])
    form = {
        "name": "new",
        "transport": "http",
        "url": "https://new.example.com/mcp",
        "headers": [{"name": "Authorization", "value": "Bearer ${T}"}],
        "env": [{"key": "T", "value": SECRET}],
        "enabled": True,
    }
    assert mcp_settings.save_mcp_server(form, create=True)[0]
    ok, message = mcp_settings.save_mcp_server(form, create=True)
    assert ok is False and "already exists" in message
    (saved,) = read(config_path)["mcp_servers"]
    assert saved["env"] == {"T": SECRET}


def test_editing_a_missing_or_invalid_server(config_path):
    write(config_path, [stitch(url="ftp://x")])
    assert (
        "not found" in mcp_settings.save_mcp_server({"name": "nope"}, create=False)[1]
    )
    assert (
        "invalid entry"
        in mcp_settings.save_mcp_server({"name": "stitch"}, create=False)[1]
    )


# ───────────────────────── Browser handlers ─────────────────────────────────


@pytest.fixture
def adapter(monkeypatch):
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    sent: List[Dict[str, Any]] = []
    instance = object.__new__(BrowserAdapter)

    async def broadcast(message):
        sent.append(message)

    instance._broadcast = broadcast
    # MCP is not running in these tests: no live reload is scheduled.
    from app.mcp import mcp_client

    monkeypatch.setattr(type(mcp_client), "config", property(lambda self: None))
    return instance, sent


def test_browser_list_carries_no_values(config_path, adapter):
    instance, sent = adapter
    write(config_path, [stitch()])
    asyncio.run(instance._handle_mcp_list())
    assert sent[0]["type"] == "mcp_list" and sent[0]["data"]["success"]
    (server,) = sent[0]["data"]["servers"]
    assert server["env"] == {"STITCH_KEY": True}
    assert SECRET not in json.dumps(sent)


def test_browser_save_server_validates_and_refreshes(config_path, adapter):
    instance, sent = adapter
    write(config_path, [stitch()])
    asyncio.run(
        instance._handle_mcp_save_server(
            {"name": "stitch", "headers": [{"name": "X-Api-Key", "value": None}]}, False
        )
    )
    asyncio.run(
        instance._handle_mcp_save_server({"name": "stitch", "url": "ftp://x"}, False)
    )
    assert sent[0]["type"] == "mcp_save_server" and sent[0]["data"]["success"] is True
    assert sent[1]["type"] == "mcp_list"
    assert sent[2]["data"]["success"] is False
    assert "http:// or https://" in sent[2]["data"]["message"]
    assert SECRET not in json.dumps(sent)
    assert read(config_path)["mcp_servers"][0]["url"] == "https://mcp.example.com/mcp"


def test_stdio_arguments_are_never_listed_and_kept_on_edit(config_path):
    # Arguments often carry tokens (--api-key ...): write-only like env.
    write(
        config_path,
        [{"name": "local", "command": "srv", "args": ["--api-key", SECRET]}],
    )
    (server,) = mcp_settings.list_mcp_servers()
    assert "args" not in server and server["args_count"] == 2
    assert SECRET not in json.dumps(server)
    assert mcp_settings.save_mcp_server(
        {"name": "local", "description": "d", "args": None}, create=False
    )[0]
    assert read(config_path)["mcp_servers"][0]["args"] == ["--api-key", SECRET]
    assert mcp_settings.save_mcp_server(
        {"name": "local", "description": "d"}, create=False
    )[0]
    assert read(config_path)["mcp_servers"][0]["args"] == ["--api-key", SECRET]
    assert mcp_settings.save_mcp_server(
        {"name": "local", "args": ["--port", "1"]}, create=False
    )[0]
    assert read(config_path)["mcp_servers"][0]["args"] == ["--port", "1"]


# ── Review fixes (#542) ──


def test_the_form_never_replaces_an_unreadable_config(config_path):
    broken = '{"mcp_servers": [%s,]}' % json.dumps(stitch())
    config_path.write_text(broken, encoding="utf-8")
    ok, message = mcp_settings.save_mcp_server(
        {"name": "new", "transport": "http", "url": "https://h/mcp", "env": []},
        create=True,
    )
    assert ok is False and "nothing was saved" in message
    assert SECRET not in message
    assert config_path.read_text(encoding="utf-8") == broken


def test_a_duplicate_env_key_is_refused_and_the_stored_value_kept(config_path):
    write(config_path, [stitch()])
    ok, message = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "http",
            "env": [
                {"key": "STITCH_KEY", "value": None},
                {"key": "STITCH_KEY", "value": ""},
            ],
        },
        create=False,
    )
    assert ok is False and "listed twice" in message
    assert read(config_path)["mcp_servers"][0]["env"]["STITCH_KEY"] == SECRET


def test_a_header_listed_twice_in_any_case_is_refused(config_path):
    write(config_path, [stitch()])
    ok, message = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "http",
            "headers": [
                {"name": "X-Literal", "value": None},
                {"name": "x-literal", "value": "other"},
            ],
        },
        create=False,
    )
    assert ok is False and "listed twice" in message
    assert read(config_path)["mcp_servers"][0]["headers"]["X-Literal"] == SECRET


def test_switching_away_from_http_keeps_the_saved_headers(config_path):
    write(config_path, [stitch()])
    ok, _ = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "sse",
            "url": None,
            "env": [{"key": "STITCH_KEY", "value": None}],
        },
        create=False,
    )
    assert ok
    saved = read(config_path)["mcp_servers"][0]
    assert saved["transport"] == "sse"
    assert saved["headers"] == stitch()["headers"]  # kept, not applied
    (listed,) = mcp_settings.list_mcp_servers()
    assert [h["name"] for h in listed["headers"]] == ["X-Api-Key", "X-Literal"]
    assert SECRET not in json.dumps(listed)
    # Switching back with the rows left as they are restores them.
    ok, _ = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "http",
            "url": None,
            "headers": [
                {"name": "X-Api-Key", "value": None},
                {"name": "X-Literal", "value": None},
            ],
            "env": [{"key": "STITCH_KEY", "value": None}],
        },
        create=False,
    )
    assert ok
    assert read(config_path)["mcp_servers"][0]["headers"] == stitch()["headers"]


# ───────────────────────── Field types (enabled, args, description) ──────────

BAD_FIELDS = [
    ({"enabled": "false"}, "'enabled' must be true or false"),
    ({"args": "abc"}, "'args' must be a list of strings"),
    ({"args": [1, None]}, "'args' must be a list of strings"),
    ({"description": 123}, "'description' must be a string"),
]
BAD_IDS = ["enabled-string", "args-string", "args-non-strings", "description-number"]


def local(**overrides) -> Dict[str, Any]:
    entry = {"name": "local", "command": "srv", "args": ["--port", "1"]}
    entry.update(overrides)
    return entry


@pytest.mark.parametrize("bad, message", BAD_FIELDS, ids=BAD_IDS)
def test_a_wrongly_typed_field_in_the_file_is_an_invalid_entry(
    config_path, bad, message
):
    # "enabled": "false" used to load as enabled (a non-empty string is
    # truthy), and "args": "abc" as three arguments.
    write(config_path, [local(**bad), stitch()])
    config = mcp_settings.load_mcp_config()
    assert [s.name for s in config.mcp_servers] == ["stitch"]
    listed = {s["name"]: s for s in mcp_settings.list_mcp_servers()}
    assert listed["local"]["invalid"] is True
    assert message in listed["local"]["error"]


@pytest.mark.parametrize("bad, message", BAD_FIELDS, ids=BAD_IDS)
def test_a_wrongly_typed_field_from_the_form_is_refused(config_path, bad, message):
    write(config_path, [local()])
    before = config_path.read_bytes()
    ok, error = mcp_settings.save_mcp_server({"name": "local", **bad}, create=False)
    assert ok is False and message in error
    assert config_path.read_bytes() == before
    ok, error = mcp_settings.save_mcp_server(
        {"name": "new", "transport": "stdio", "command": "srv", **bad}, create=True
    )
    assert ok is False and message in error
    assert config_path.read_bytes() == before


def test_null_args_and_description_still_load(config_path):
    write(
        config_path,
        [local(args=None, description=None), {"name": "bare", "command": "x"}],
    )
    config = mcp_settings.load_mcp_config()
    assert config.invalid_servers == []
    by_name = {s.name: s for s in config.mcp_servers}
    assert by_name["local"].args == [] and by_name["local"].description is None
    assert by_name["bare"].args == [] and by_name["bare"].description == ""


# ───────────────────────── Headers across a transport switch ────────────────


def test_a_header_deleted_before_a_switch_to_stdio_stays_deleted(config_path):
    # The editor now sends headers on every transport; the backend keeps the
    # rows it is sent aside on stdio, and only those.
    write(config_path, [stitch()])
    ok, _ = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "stdio",
            "command": "srv",
            "args": [],
            "headers": [{"name": "X-Api-Key", "value": None}],  # X-Literal deleted
        },
        create=False,
    )
    assert ok
    ok, _ = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "http",
            "url": "https://mcp.example.com/mcp",
            "headers": [{"name": "X-Api-Key", "value": None}],
        },
        create=False,
    )
    assert ok
    (saved,) = read(config_path)["mcp_servers"]
    assert saved["headers"] == {"X-Api-Key": "${STITCH_KEY}"}


def test_a_round_trip_through_stdio_keeps_the_timeout_like_the_headers(config_path):
    # The editor only sends timeout for http and starts it from the list, so
    # the list must report the timeout kept aside while the server is stdio.
    write(config_path, [stitch(timeout=60)])
    ok, _ = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "stdio",
            "command": "srv",
            "args": [],
            "headers": [
                {"name": "X-Api-Key", "value": None},
                {"name": "X-Literal", "value": None},
            ],
        },
        create=False,
    )
    assert ok
    (listed,) = mcp_settings.list_mcp_servers()
    assert listed["timeout"] == 60
    ok, _ = mcp_settings.save_mcp_server(
        {
            "name": "stitch",
            "transport": "http",
            "url": None,
            "timeout": listed["timeout"],
            "headers": [
                {"name": "X-Api-Key", "value": None},
                {"name": "X-Literal", "value": None},
            ],
        },
        create=False,
    )
    assert ok
    (saved,) = read(config_path)["mcp_servers"]
    assert saved["timeout"] == 60
    assert saved["headers"] == stitch()["headers"]


def test_a_kept_timeout_that_is_not_a_number_is_not_listed(config_path):
    write(config_path, [local(timeout="soon")])
    (listed,) = mcp_settings.list_mcp_servers()
    assert listed["invalid"] is False
    assert listed["timeout"] is None


# ───────────────────────── List payload ─────────────────────────────────────


def test_list_flags_a_redacted_url_and_sends_no_args_key(config_path):
    write(
        config_path,
        [
            stitch(),
            stitch(name="keyed", url="https://mcp.example.com/mcp?key=1"),
            local(),
            stitch(name="broken", url="ftp://x"),
        ],
    )
    listed = {s["name"]: s for s in mcp_settings.list_mcp_servers()}
    assert listed["stitch"]["url_redacted"] is False
    assert listed["stitch"]["url"] == "https://mcp.example.com/mcp"
    assert listed["keyed"]["url_redacted"] is True
    assert "key=1" not in listed["keyed"]["url"]
    assert listed["local"]["url_redacted"] is False
    assert listed["broken"]["url_redacted"] is False
    for server in listed.values():
        assert "args" not in server  # always None before; args_count says it
    assert listed["local"]["args_count"] == 2


# ───────────────────────── Status refresh after every change ────────────────


@pytest.mark.parametrize(
    "call",
    [
        lambda a: a._handle_mcp_enable("local"),
        lambda a: a._handle_mcp_disable("local"),
        lambda a: a._handle_mcp_remove("local"),
        lambda a: a._handle_mcp_add_json("other", '{"command": "srv"}'),
        lambda a: a._handle_mcp_save_server(
            {"name": "local", "description": "d"}, False
        ),
    ],
    ids=["enable", "disable", "remove", "add-json", "save"],
)
def test_every_settings_change_refreshes_the_status_after_reconnecting(
    config_path, adapter, call
):
    instance, sent = adapter
    write(config_path, [local()])
    refreshes: List[int] = []
    instance._schedule_mcp_refresh = lambda: refreshes.append(1)
    asyncio.run(call(instance))
    assert sent[0]["data"]["success"] is True, sent[0]
    assert sent[1]["type"] == "mcp_list"
    assert refreshes == [1]


def test_a_failed_change_schedules_no_refresh(config_path, adapter):
    instance, sent = adapter
    write(config_path, [local()])
    refreshes: List[int] = []
    instance._schedule_mcp_refresh = lambda: refreshes.append(1)
    asyncio.run(instance._handle_mcp_enable("missing"))
    assert sent[0]["data"]["success"] is False
    assert refreshes == []


def _run_refresh(monkeypatch, config_path, mcp_loop_for):
    """Run _schedule_mcp_refresh with MCP "running" on the loop that
    mcp_loop_for(adapter loop) returns; give back the loop the reload ran
    on and what the adapter sent."""
    from app.mcp import mcp_client
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    write(config_path, [local()])
    client_type = type(mcp_client)
    loops: Dict[str, Any] = {}
    monkeypatch.setattr(client_type, "config", property(lambda self: object()))
    monkeypatch.setattr(client_type, "event_loop", property(lambda self: loops["mcp"]))
    reloaded_on: List[Any] = []

    async def reload(self) -> None:
        await asyncio.sleep(0.01)
        reloaded_on.append(asyncio.get_running_loop())

    monkeypatch.setattr(client_type, "reload", reload)
    sent: List[Dict[str, Any]] = []
    instance = object.__new__(BrowserAdapter)
    instance._mcp_refresh_tasks = set()

    async def broadcast(message):
        sent.append(message)

    instance._broadcast = broadcast

    async def main() -> Any:
        loops["mcp"] = mcp_loop_for(asyncio.get_running_loop())
        instance._schedule_mcp_refresh()
        tasks = list(instance._mcp_refresh_tasks)
        assert tasks, "no refresh was scheduled on the adapter's loop"
        await asyncio.wait_for(asyncio.gather(*tasks), 5)
        assert instance._mcp_refresh_tasks == set()  # released when done
        return asyncio.get_running_loop()

    return asyncio.run(main()), reloaded_on, sent


def test_refresh_sends_the_list_after_a_reload_on_another_loop(
    config_path, monkeypatch
):
    # MCP runs its own loop in another thread: the reload must run there,
    # and the list must still be sent (from the adapter's loop) once it is
    # done, as on the same loop.
    import threading

    other = asyncio.new_event_loop()
    thread = threading.Thread(target=other.run_forever, daemon=True)
    thread.start()
    try:
        adapter_loop, reloaded_on, sent = _run_refresh(
            monkeypatch, config_path, lambda _: other
        )
    finally:
        other.call_soon_threadsafe(other.stop)
        thread.join(5)
        other.close()
    assert reloaded_on == [other] and other is not adapter_loop
    assert [m["type"] for m in sent] == ["mcp_list"]
    assert sent[0]["data"]["success"] is True


def test_refresh_on_the_same_loop_reloads_then_sends_the_list(config_path, monkeypatch):
    adapter_loop, reloaded_on, sent = _run_refresh(
        monkeypatch, config_path, lambda loop: loop
    )
    assert reloaded_on == [adapter_loop]
    assert [m["type"] for m in sent] == ["mcp_list"]


def test_refresh_tasks_are_a_plain_attribute_set_up_by_init(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    import app.agent_app.framework_store as framework_store
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    # The adapter opens its Agent App receipts store: keep it out of the repo.
    monkeypatch.setattr(framework_store, "STATE_ROOT", tmp_path)
    instance = BrowserAdapter(MagicMock(), port=7999)
    assert instance.__dict__.get("_mcp_refresh_tasks") == set()
