"""The mascot on the desktop: its settings, its program, and on and off."""

import asyncio
import hashlib
import json
import sys
import urllib.error

import pytest

from app import desktop_mascot as mascot
from app import paths


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    from app import config

    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"api_keys": {"openai": "k"}}), encoding="utf-8")
    monkeypatch.setattr(config, "SETTINGS_CONFIG_PATH", path)
    monkeypatch.setattr(config, "_settings_cache", None)
    return path


# ── Settings ──────────────────────────────────────────────────────────


def test_it_is_off_until_the_user_turns_it_on(settings_file):
    from app.config import get_desktop_mascot_settings

    assert get_desktop_mascot_settings() == mascot.DEFAULTS
    assert mascot.DEFAULTS["on"] is False


def test_a_change_keeps_every_other_setting(settings_file):
    from app.config import get_desktop_mascot_settings, set_desktop_mascot_settings

    set_desktop_mascot_settings({"on": True, "size": "large"})
    set_desktop_mascot_settings({"shortcut": ""})
    saved = json.loads(settings_file.read_text(encoding="utf-8"))
    assert saved["api_keys"] == {"openai": "k"}
    assert saved["desktop_mascot"] == {"on": True, "size": "large", "shortcut": ""}
    assert get_desktop_mascot_settings()["speaks"] == "news"


@pytest.mark.parametrize(
    "change",
    [
        {"on": "yes"},
        {"size": "huge"},
        {"speaks": True},
        {"shortcut": "K"},
        {"shortcut": "Ctrl+Shift+<script>"},
        {"unknown": 1},
    ],
)
def test_an_unusable_value_changes_nothing(settings_file, change):
    from app.config import set_desktop_mascot_settings

    before = settings_file.read_text(encoding="utf-8")
    with pytest.raises(ValueError):
        set_desktop_mascot_settings({"on": True, **change})
    assert settings_file.read_text(encoding="utf-8") == before


def test_a_damaged_settings_file_is_not_replaced(settings_file):
    from app.config import set_desktop_mascot_settings

    settings_file.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ValueError):
        set_desktop_mascot_settings({"on": True})
    assert settings_file.read_text(encoding="utf-8") == "{ not json"


def test_hand_edited_values_fall_back_one_by_one():
    read = mascot.read_settings({"on": True, "size": 3, "shortcut": "Alt+F4"})
    assert (read["on"], read["size"], read["shortcut"]) == (True, "medium", "Alt+F4")
    assert mascot.read_settings("nonsense") == mascot.DEFAULTS


# ── The program ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "system, env, reason",
    [
        ("win32", {}, None),
        ("darwin", {}, None),
        ("linux", {}, "no_screen"),
        ("linux", {"DISPLAY": ":0"}, None),
        (
            "linux",
            {
                "DISPLAY": ":0",
                "WAYLAND_DISPLAY": "wayland-0",
                "XDG_SESSION_TYPE": "wayland",
            },
            "wayland",
        ),
    ],
)
def test_where_a_mascot_can_stand(system, env, reason):
    assert mascot.no_desktop(system, env) == reason


def test_each_computer_has_its_own_file():
    names = {
        (system, machine): mascot.asset_name(system, machine)
        for system, machine in [
            ("win32", "AMD64"),
            ("darwin", "arm64"),
            ("linux", "x86_64"),
            ("linux", "aarch64"),
            ("linux", "riscv64"),
        ]
    }
    assert list(names.values()) == [
        "CraftBotMascot-windows.exe",
        "CraftBotMascot-macos",
        "CraftBotMascot-linux-x86_64",
        "CraftBotMascot-linux-aarch64",
        None,
    ]


def test_a_download_is_checked_and_kept(tmp_path, monkeypatch):
    program = b"the program"
    fetched = []

    def fetch(url):
        fetched.append(url)
        if url.endswith(".sha256"):
            return (hashlib.sha256(program).hexdigest() + "  name\n").encode()
        return program

    monkeypatch.setattr(mascot, "_fetch", fetch)
    monkeypatch.setattr(paths, "RUNTIME_DIR", tmp_path)
    path = mascot.download_program("9.9.9", "CraftBotMascot-windows.exe")
    assert path.read_bytes() == program
    assert fetched[1].endswith("/v9.9.9/CraftBotMascot-windows.exe")
    assert mascot.download_program("9.9.9", "CraftBotMascot-windows.exe") == path
    assert len(fetched) == 2

    monkeypatch.setattr(
        mascot, "_fetch", lambda url: b"0" * 64 if url.endswith("256") else program
    )
    with pytest.raises(ValueError):
        mascot.download_program("9.9.8", "CraftBotMascot-windows.exe")
    assert not (tmp_path / "mascot" / "9.9.8").exists()


# ── On and off ────────────────────────────────────────────────────────


class Host:
    """A DesktopMascot whose program is a Python script."""

    def __init__(self, tmp_path, monkeypatch, script="import time; time.sleep(60)"):
        self.on = True
        self.states = []
        self.started = []
        monkeypatch.setattr(
            "app.config.get_desktop_mascot_settings",
            lambda: {**mascot.DEFAULTS, "on": self.on},
        )
        monkeypatch.setattr(mascot, "no_desktop", lambda: None)
        monkeypatch.setattr(mascot, "_local_program", lambda: tmp_path / "program")
        monkeypatch.setattr(paths, "STATE_ROOT", tmp_path)
        real = mascot._start

        def start(command):
            self.started.append(command)
            return real([sys.executable, "-c", script])

        monkeypatch.setattr(mascot, "_start", start)
        self.mascot = mascot.DesktopMascot(
            lambda waited: "http://localhost:1", self.say
        )
        self.mascot.EXIT_WAIT_S = 0.4

    async def say(self, state):
        self.states.append((state["status"], state["reason"]))

    async def until(self, status, seconds=10):
        for _ in range(int(seconds / 0.05)):
            if self.mascot.status == status:
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"{status} never came: {self.states}")


def test_on_starts_the_program_and_off_ends_it(tmp_path, monkeypatch):
    async def run():
        host = Host(tmp_path, monkeypatch)
        host.mascot.start()
        await host.until("starting")
        while not host.started:
            await asyncio.sleep(0.05)
        assert host.started[0][1:] == [
            "--url=http://localhost:1",
            f"--state-root={tmp_path}",
        ]
        # It is on once its page is there, not once the program runs.
        assert host.mascot.status == "starting"
        host.mascot.page_came()
        await host.until("on")
        host.mascot.apply()
        await asyncio.sleep(0.3)
        assert len(host.started) == 1
        process = host.mascot._process
        host.on = False
        host.mascot.apply()
        await host.until("off")
        for _ in range(100):
            if process.poll() is not None:
                break
            await asyncio.sleep(0.05)
        assert process.poll() is not None
        await host.mascot.close()

    asyncio.run(run())


def test_a_program_that_fails_says_so_and_can_be_tried_again(tmp_path, monkeypatch):
    async def run():
        host = Host(tmp_path, monkeypatch, "raise SystemExit(1)")
        host.mascot.start()
        await host.until("failed")
        assert host.mascot.reason == "start"
        host.mascot.apply()
        await asyncio.sleep(0.5)
        await host.until("failed")
        assert len(host.started) == 2
        await host.mascot.close()

    asyncio.run(run())


def test_a_program_that_takes_over_has_time_to_come(tmp_path, monkeypatch):
    async def run():
        # It ends with 0: a program already ran and got its CraftBot.
        host = Host(tmp_path, monkeypatch, "pass")
        host.mascot.TAKE_OVER_WAIT_S = 3
        host.mascot.start()
        while not host.started:
            await asyncio.sleep(0.05)
        host.mascot.page_came()
        await host.until("on")
        await asyncio.sleep(0.4)
        # That one was older and gives way: no page for a while.
        host.mascot.page_went()
        await asyncio.sleep(1.5)
        host.mascot.page_came()
        await asyncio.sleep(2.5)
        assert "failed" not in [status for status, _ in host.states]
        await host.mascot.close()

    asyncio.run(run())


def test_a_program_that_never_comes_back_is_not_called_on(tmp_path, monkeypatch):
    async def run():
        host = Host(tmp_path, monkeypatch, "pass")
        host.mascot.TAKE_OVER_WAIT_S = 0.3
        host.mascot.start()
        while not host.started:
            await asyncio.sleep(0.05)
        host.mascot.page_came()
        await host.until("on")
        await asyncio.sleep(0.4)
        host.mascot.page_went()
        await host.until("failed")
        assert host.mascot.reason == "ended"
        await host.mascot.close()

    asyncio.run(run())


def test_no_file_for_this_version_is_not_called_a_failed_download(
    tmp_path, monkeypatch
):
    async def run():
        host = Host(tmp_path, monkeypatch)
        monkeypatch.setattr(mascot, "_local_program", lambda: None)

        def missing(version, asset):
            raise urllib.error.HTTPError("url", 404, "Not Found", {}, None)

        monkeypatch.setattr(mascot, "download_program", missing)
        host.mascot.start()
        await host.until("failed")
        assert host.mascot.reason == "no_program" and not host.started
        await host.mascot.close()

    asyncio.run(run())


# ── Opening CraftBot from it ──────────────────────────────────────────


def test_it_opens_pages_of_craftbot_and_nothing_else(monkeypatch):
    from app.ui_layer.adapters import browser_adapter as adapter_module

    opened = []
    monkeypatch.setattr(adapter_module, "_show_craftbot", opened.append)

    class Channel:
        def __init__(self, client):
            self.client, self.got = client, []

        def send_json(self, message):
            self.got.append(message)

    adapter = object.__new__(adapter_module.BrowserAdapter)
    browser, window = Channel(""), Channel("desktop-app")
    adapter._channels = {1: browser}
    ask = adapter._handle_desktop_open
    for path in ("/session/abc", "//evil.example", "/\\evil", "https://x", None):
        asyncio.run(ask(path))
    assert opened == ["/session/abc"]
    # The desktop app's window goes there itself and is brought forward.
    adapter._channels = {1: browser, 2: window}
    asyncio.run(ask("/settings?tab=general"))
    assert opened[1:] == [None] and browser.got == []
    assert window.got == [
        {"type": "navigate", "data": {"path": "/settings?tab=general"}}
    ]
