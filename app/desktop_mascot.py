"""The mascot on the desktop.

The user turns it on in Settings > General. CraftBot then starts one small
program, ``craftbot-mascot`` (desktop/mascot), which shows the page
``/desktop.html`` of this CraftBot in a see-through window. Everything the
mascot shows and does is in that page, over the same connection as the
browser UI; this module only keeps the settings, finds the program, and
starts and ends it.

The program is, in this order: ``CRAFTBOT_MASCOT_PROGRAM``, one built in this
checkout (desktop/target/release), or the one of this version's release,
downloaded the first time the user turns the mascot on and checked against
the release's digest. Nothing is downloaded before that.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import platform
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional

from app import paths
from app.logger import logger

PROGRAM_ENV = "CRAFTBOT_MASCOT_PROGRAM"
RELEASES = "https://github.com/CraftOS-dev/CraftBot/releases/download"
_DOWNLOAD_LIMIT = 80 * 1024 * 1024

DEFAULTS: Dict[str, Any] = {
    "on": False,
    "size": "medium",
    # What it says by itself: "need" (what needs the user), "done" (also
    # results of what they asked for), "news" (also reminders and planned jobs).
    "speaks": "news",
    "walks": False,
    "hide_in_full_screen": True,
    # Not in screen recordings and shared screens.
    "private": False,
    # Opens its box to ask, from any program; "" for none.
    "shortcut": "Ctrl+Shift+Space",
}
_CHOICES = {
    "size": ("small", "medium", "large"),
    "speaks": ("need", "done", "news"),
}
_SHORTCUT = re.compile(
    r"(?:(?:Ctrl|Alt|Shift|Super)\+){1,4}(?:[A-Z0-9]|F(?:[1-9]|1[0-2])|Space)"
)


def clean_setting(key: str, value: Any) -> Any:
    """``value`` when it is usable for the setting ``key``; raises ValueError."""
    default = DEFAULTS.get(key)
    if isinstance(default, bool):
        ok = isinstance(value, bool)
    elif key in _CHOICES:
        ok = value in _CHOICES[key]
    elif key == "shortcut":
        ok = isinstance(value, str) and (not value or bool(_SHORTCUT.fullmatch(value)))
    else:
        ok = False
    if not ok:
        raise ValueError(f"desktop_mascot.{key} cannot be {value!r}.")
    return value


def read_settings(section: Any) -> Dict[str, Any]:
    """The settings as saved; an unusable value is its default. Never raises."""
    saved = section if isinstance(section, dict) else {}
    result = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in saved:
            try:
                result[key] = clean_setting(key, saved[key])
            except ValueError:
                pass
    return result


# ── The program ───────────────────────────────────────────────────────


def no_desktop(
    system: str = sys.platform, env: Mapping[str, str] = os.environ
) -> Optional[str]:
    """Why no mascot can stand on this computer's desktop, or None."""
    if system in ("win32", "darwin"):
        return None
    if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        return "no_screen"
    if env.get("XDG_SESSION_TYPE", "").lower() == "wayland":
        # An app cannot place its window there, or keep it above others.
        return "wayland"
    return None


def asset_name(
    system: str = sys.platform, machine: Optional[str] = None
) -> Optional[str]:
    """The release's file for this computer, or None when there is none."""
    machine = (machine or platform.machine()).lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64"}.get(
        machine, machine
    )
    if system == "win32":
        return "CraftBotMascot-windows.exe" if arch in ("x86_64", "aarch64") else None
    if system == "darwin":
        return "CraftBotMascot-macos"
    if system.startswith("linux") and arch in ("x86_64", "aarch64"):
        return f"CraftBotMascot-linux-{arch}"
    return None


def _local_program() -> Optional[Path]:
    name = "craftbot-mascot.exe" if sys.platform == "win32" else "craftbot-mascot"
    named = os.environ.get(PROGRAM_ENV, "").strip()
    built = paths.CODE_ROOT / "desktop" / "target" / "release" / name
    for path in ([Path(named)] if named else []) + [built]:
        if path.is_file():
            return path
    return None


def _downloaded_program(version: str, asset: str) -> Path:
    return paths.RUNTIME_DIR / "mascot" / version / asset


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        data = response.read(_DOWNLOAD_LIMIT + 1)
    if len(data) > _DOWNLOAD_LIMIT:
        raise OSError("the file is larger than expected")
    return data


def download_program(version: str, asset: str) -> Path:
    """This release's program, checked against its published digest."""
    target = _downloaded_program(version, asset)
    if target.is_file():
        return target
    base = f"{RELEASES}/v{version}/{asset}"
    digest = _fetch(base + ".sha256").decode("ascii", "replace").split()
    data = _fetch(base)
    if not digest or hashlib.sha256(data).hexdigest() != digest[0].lower():
        raise ValueError("the downloaded program does not match its digest")
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(f"{target.name}.{os.getpid()}.part")
    part.write_bytes(data)
    part.chmod(0o755)
    os.replace(part, target)
    return target


def _start(command: List[str]) -> subprocess.Popen:
    """Its own process, without a console window; it logs to launcher.log."""
    env = {k: v for k, v in os.environ.items() if k.upper() != "CRAFTBOT_HOME"}
    flags = (
        {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000}
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    return subprocess.Popen(
        command,
        env=env,
        cwd=str(paths.STATE_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **flags,
    )


# ── Keeping it on or off ──────────────────────────────────────────────


class DesktopMascot:
    """Starts and ends the program as the settings say, and knows how it is."""

    #: The page says hello within this, on a slow computer too.
    PAGE_WAIT_S = 40.0
    #: After "off" the page plays its exit and ends the program itself.
    EXIT_WAIT_S = 4.0
    #: One program takes over from another within this.
    TAKE_OVER_WAIT_S = 10.0

    def __init__(
        self,
        url: Callable[[bool], Optional[str]],
        changed: Callable[[Dict[str, Any]], Awaitable[None]],
    ) -> None:
        # The UI's address; None until it is served, unless waited for enough.
        self._url = url
        self._changed = changed
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = asyncio.Lock()
        self._process: Optional[subprocess.Popen] = None
        self._watch: Optional[asyncio.Task] = None
        self._here = asyncio.Event()
        self._pages = 0
        self._tasks: set = set()
        self.status = "off"  # off | starting | on | failed
        self.reason: Optional[str] = None
        self.shortcut_free = True

    # -- what the UI shows ----------------------------------------------

    def state(self) -> Dict[str, Any]:
        """The settings and how the mascot is, as the UI reads them."""
        from app.config import get_desktop_mascot_settings

        settings = get_desktop_mascot_settings()
        return {
            "on": settings["on"],
            "size": settings["size"],
            "speaks": settings["speaks"],
            "walks": settings["walks"],
            "hideInFullScreen": settings["hide_in_full_screen"],
            "private": settings["private"],
            "shortcut": settings["shortcut"],
            "status": self.status,
            "reason": self.reason,
            "shortcutFree": self.shortcut_free,
        }

    async def _say(self, status: str, reason: Optional[str] = None) -> None:
        self.status, self.reason = status, reason
        if reason:
            logger.warning(f"[MASCOT] {status}: {reason}")
        await self._changed(self.state())

    # -- the page ---------------------------------------------------------

    def page_came(self) -> None:
        self._pages += 1
        self._here.set()
        if self.status != "on":
            self._spawn(self._say("on"))

    def page_went(self) -> None:
        self._pages = max(0, self._pages - 1)
        if not self._pages:
            self._here.clear()

    def shortcut_result(self, free: bool) -> None:
        if free != self.shortcut_free:
            self.shortcut_free = free
            self._spawn(self._changed(self.state()))

    # -- on and off -------------------------------------------------------

    def start(self) -> None:
        """Called once, on the event loop: a mascot left on comes back."""
        self._loop = asyncio.get_running_loop()
        self.apply()

    def apply(self) -> None:
        """Make it so, after the settings changed. Safe from any thread."""
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(lambda: self._spawn(self._apply()))

    def _spawn(self, coroutine) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _apply(self) -> None:
        async with self._lock:
            from app.config import get_desktop_mascot_settings

            wanted = get_desktop_mascot_settings()["on"]
            if wanted and self.status not in ("on", "starting"):
                try:
                    await self._turn_on()
                except Exception as error:
                    logger.warning(f"[MASCOT] could not start: {error}")
                    await self._say("failed", "start")
            elif not wanted and self.status != "off":
                await self._turn_off()
            else:
                await self._changed(self.state())

    async def _turn_on(self) -> None:
        reason = no_desktop()
        if reason:
            await self._say("failed", reason)
            return
        await self._say("starting")
        program = _local_program()
        if program is None:
            program = await self._download()
            if program is None:
                return
        url = await self._ui_url()
        if url is None:
            await self._say("failed", "start")
            return
        self._here.clear()
        self._process = await asyncio.to_thread(
            _start, [str(program), f"--url={url}", f"--state-root={paths.STATE_ROOT}"]
        )
        deadline = asyncio.get_running_loop().time() + self.PAGE_WAIT_S
        while not self._here.is_set():
            code = self._process.poll()
            if code not in (None, 0):  # 0: it handed over to the one running
                logger.warning(f"[MASCOT] the program ended with code {code}")
                await self._say("failed", "start")
                return
            if asyncio.get_running_loop().time() > deadline:
                await self._end()
                await self._say("failed", "start")
                return
            await asyncio.sleep(0.2)
        self._watch = asyncio.ensure_future(self._watch_process(self._process))

    async def _download(self) -> Optional[Path]:
        from app.config import get_app_version

        asset, version = asset_name(), get_app_version()
        if asset is None:
            await self._say("failed", "no_program")
            return None
        try:
            return await asyncio.to_thread(download_program, version, asset)
        except urllib.error.HTTPError as error:
            missing = error.code == 404
            await self._say("failed", "no_program" if missing else "download")
        except (OSError, ValueError) as error:
            logger.warning(f"[MASCOT] download failed: {error}")
            await self._say("failed", "download")
        return None

    async def _ui_url(self) -> Optional[str]:
        """This CraftBot's address; at its start the UI comes a little later."""
        for _ in range(240):
            url = await asyncio.to_thread(self._url, False)
            if url:
                return url
            await asyncio.sleep(0.5)
        return self._url(True)

    async def _watch_process(self, process: subprocess.Popen) -> None:
        while process.poll() is None:
            await asyncio.sleep(2)
        # Ended by the user; or (0) handed over to the program that already
        # ran. That one is known by its page only, which is away for a while
        # when it is older and gives way to this one.
        wait = self.TAKE_OVER_WAIT_S if process.poll() == 0 else 1
        clock = asyncio.get_running_loop().time
        seen = clock()
        while self.status == "on":
            if self._pages:
                seen = clock()
            elif clock() - seen >= wait:
                await self._say("failed", "ended")
            await asyncio.sleep(min(wait, 1))

    async def _turn_off(self) -> None:
        await self._say("off")
        if self._watch is not None:
            self._watch.cancel()
            self._watch = None
        process = self._process
        for _ in range(int(self.EXIT_WAIT_S / 0.2)):
            if not self._pages and (process is None or process.poll() is not None):
                break
            await asyncio.sleep(0.2)
        await self._end()

    async def _end(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                await asyncio.to_thread(process.wait, 3)
            except subprocess.TimeoutExpired:
                process.kill()

    async def close(self) -> None:
        """CraftBot stops: the mascot goes with it."""
        for task in [*self._tasks, *([self._watch] if self._watch else [])]:
            task.cancel()
        self._loop = None
        await self._end()
