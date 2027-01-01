"""Keeps the computer from going to sleep (Settings > General).

Modes (settings.json ``general.keep_awake``):

- ``working``  while a session works (the default)
- ``always``   while CraftBot runs
- ``never``    leave it to the system

Only the sleep that comes from an idle computer is held back. The screen may
still turn off and lock, and closing the lid or choosing Sleep still works.

One background thread compares what is wanted with what is held every few
seconds. The hold belongs to this process on every system, so it ends with
CraftBot, also after a crash.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from typing import Callable, List, Optional

from app.logger import logger

MODES = ("working", "always", "never")
DEFAULT_MODE = "working"

_POLL_S = 5
# A turn follows the last one within moments during a run; the hold stays
# through that gap and through a short wait for the user.
_LINGER_POLLS = 12
# A system that refuses this often, or ends the hold, is not asked again.
_MAX_REFUSALS = 3


class _WindowsHold:
    """A power request: PowerRequestSystemRequired keeps the system awake with
    the screen off, PowerRequestExecutionRequired keeps this process running
    in Modern Standby."""

    _SYSTEM, _EXECUTION = 1, 3

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class ReasonContext(ctypes.Structure):
            _fields_ = [
                ("Version", wintypes.ULONG),
                ("Flags", wintypes.DWORD),
                ("SimpleReasonString", wintypes.LPWSTR),
                ("_reserved", ctypes.c_byte * 24),
            ]

        self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel.PowerCreateRequest.restype = wintypes.HANDLE
        self._kernel.PowerSetRequest.argtypes = [wintypes.HANDLE, ctypes.c_int]
        self._kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        # POWER_REQUEST_CONTEXT_VERSION, POWER_REQUEST_CONTEXT_SIMPLE_STRING
        context = ReasonContext(0, 1, "CraftBot is working")
        handle = self._kernel.PowerCreateRequest(ctypes.byref(context))
        if not handle or handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        self._handle = handle
        if not self._kernel.PowerSetRequest(handle, self._SYSTEM):
            error = ctypes.WinError(ctypes.get_last_error())
            self.release()
            raise error
        self._kernel.PowerSetRequest(handle, self._EXECUTION)

    def alive(self) -> bool:
        return True

    def release(self) -> None:
        # Closing the handle ends every request made with it.
        self._kernel.CloseHandle(self._handle)


class _CommandHold:
    """A system tool that holds the sleep back for as long as it runs."""

    def __init__(self, command: List[str]) -> None:
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def alive(self) -> bool:
        return self._process.poll() is None

    def release(self) -> None:
        self._process.terminate()
        try:
            self._process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._process.kill()


def _hold_command() -> Optional[List[str]]:
    """The tool of this system, ending by itself with this process."""
    pid = str(os.getpid())
    if sys.platform == "darwin":
        return ["/usr/bin/caffeinate", "-i", "-w", pid]
    if shutil.which("systemd-inhibit") and shutil.which("tail"):
        return [
            "systemd-inhibit",
            "--what=sleep:idle",
            "--who=CraftBot",
            "--why=CraftBot is working",
            "--mode=block",
            "tail",
            f"--pid={pid}",
            "-f",
            "/dev/null",
        ]
    return None


def _acquire():
    """A hold, or None where the system offers none (a container, WSL)."""
    if sys.platform == "win32":
        return _WindowsHold()
    command = _hold_command()
    return _CommandHold(command) if command else None


class KeepAwake:
    """Holds or releases as the mode and the work in progress demand."""

    def __init__(
        self,
        mode: Callable[[], str],
        is_working: Callable[[], bool],
        acquire: Callable[[], object] = _acquire,
    ) -> None:
        self._mode = mode
        self._is_working = is_working
        self._acquire = acquire
        self._hold = None
        self._idle_polls = _LINGER_POLLS
        self._refusals = 0
        self._stop = threading.Event()

    @property
    def active(self) -> bool:
        return self._hold is not None

    def _wanted(self) -> bool:
        self._idle_polls = 0 if self._is_working() else self._idle_polls + 1
        mode = self._mode()
        return mode == "always" or (
            mode == "working" and self._idle_polls < _LINGER_POLLS
        )

    def update(self) -> None:
        wanted = self._wanted()
        if self._hold is not None:
            alive = self._hold.alive()
            if wanted and alive:
                return
            hold, self._hold = self._hold, None
            hold.release()
            if not alive:
                self._refusals += 1
        if wanted and self._refusals < _MAX_REFUSALS:
            try:
                self._hold = self._acquire()
            except Exception as exc:
                logger.warning(f"[KEEP AWAKE] The system refused: {exc}")
            if self._hold is None:
                self._refusals += 1

    def _loop(self) -> None:
        while not self._stop.wait(_POLL_S):
            try:
                self.update()
            except Exception as exc:
                logger.warning(f"[KEEP AWAKE] {exc}")

    def start(self) -> None:
        threading.Thread(target=self._loop, name="keep-awake", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        hold, self._hold = self._hold, None
        if hold is not None:
            hold.release()
