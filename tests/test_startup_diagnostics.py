"""Startup diagnostics (issue #224, Phase 0): the runtime summary logged
once at startup, and the boot success/failure brackets.

The session loop's regressions are in test_session_runtime.py.
"""

from __future__ import annotations

import asyncio
import platform
import sys
from types import SimpleNamespace

import pytest
from loguru import logger

from app.startup_diagnostics import describe_runtime, log_runtime_info

SECRET = "sk-test-SENTINEL-0123456789"
SHIM_MODULE = "agent_core.core.impl.action.manager"


@pytest.fixture
def log_lines():
    """Capture loguru output synchronously (no enqueue) as plain text.

    diagnose/backtrace are on, as in the app's own sinks, so a test proves
    that nothing reaching the log can expand local variable values.
    """
    lines: list[str] = []
    sink = logger.add(
        lambda m: lines.append(str(m)),
        level="DEBUG",
        format="{level}|{message}\n{exception}",
        backtrace=True,
        diagnose=True,
    )
    try:
        yield lines
    finally:
        logger.remove(sink)


def _joined(lines: list[str]) -> str:
    return "\n".join(lines)


# ───────────────────────── Runtime summary ──────────────────────────────────


def test_runtime_summary_reports_the_effective_python_version():
    info = describe_runtime()
    assert info["python"] == platform.python_version()
    assert info["implementation"] == platform.python_implementation()
    for key in ("wait_for_shim", "current_task_shim", "nest_asyncio"):
        assert key in info


def test_runtime_info_is_logged_once_as_one_line(log_lines):
    log_runtime_info(logger)
    startup = [line for line in log_lines if "[STARTUP] Runtime:" in line]
    assert len(startup) == 1
    assert f"python={platform.python_version()}" in startup[0]
    assert startup[0].startswith("INFO|")


def test_both_asyncio_shims_are_reported_from_the_managers_flags():
    import agent_core.core.impl.action.manager as manager

    def state(installed: bool) -> str:
        return "installed" if installed else "not installed"

    info = describe_runtime()
    # The values differ between Python versions: compare with the flags.
    assert info["wait_for_shim"] == state(manager.WAIT_FOR_SHIM_INSTALLED)
    assert info["current_task_shim"] == state(manager.CURRENT_TASK_SHIM_INSTALLED)
    # The flags match what is actually in place.
    if manager.CURRENT_TASK_SHIM_INSTALLED:
        assert asyncio.current_task is asyncio.tasks._py_current_task
    log_line = f"current_task_shim={info['current_task_shim']}"
    assert log_line in ", ".join(f"{k}={v}" for k, v in info.items())


def test_shims_are_not_loaded_until_the_manager_is_imported(monkeypatch):
    monkeypatch.delitem(sys.modules, SHIM_MODULE, raising=False)
    info = describe_runtime()
    assert info["wait_for_shim"] == "not loaded"
    assert info["current_task_shim"] == "not loaded"
    # Reading the state never imports the module.
    assert SHIM_MODULE not in sys.modules


def test_shim_state_follows_the_flags_and_the_current_task_binding(monkeypatch):
    # A stand-in for the pure-Python current_task (3.10 has none).
    def py_current_task(loop=None):
        return None

    monkeypatch.setattr(
        asyncio.tasks, "_py_current_task", py_current_task, raising=False
    )
    fake = SimpleNamespace(
        WAIT_FOR_SHIM_INSTALLED=True, CURRENT_TASK_SHIM_INSTALLED=True
    )
    monkeypatch.setitem(sys.modules, SHIM_MODULE, fake)
    monkeypatch.setattr(asyncio, "current_task", py_current_task)
    monkeypatch.setattr(asyncio, "_nest_patched", True, raising=False)
    info = describe_runtime()
    assert info["wait_for_shim"] == "installed"
    assert info["current_task_shim"] == "installed"
    assert info["nest_asyncio"] == "applied"

    # Installed, but something rebound current_task afterwards.
    monkeypatch.setattr(asyncio, "current_task", lambda loop=None: None)
    assert describe_runtime()["current_task_shim"] == "installed, since replaced"

    fake.WAIT_FOR_SHIM_INSTALLED = fake.CURRENT_TASK_SHIM_INSTALLED = False
    monkeypatch.delattr(asyncio, "_nest_patched", raising=False)
    info = describe_runtime()
    assert info["wait_for_shim"] == "not installed"
    assert info["current_task_shim"] == "not installed"
    assert info["nest_asyncio"] == "not applied"


# ───────────────────────── Boot brackets ────────────────────────────────────


def _boot_stub(sequence):
    from app.agent_base import AgentBase

    stub = SimpleNamespace(_boot_sequence=sequence)
    return lambda **kw: AgentBase.boot(stub, **kw)


def test_boot_logs_start_and_finish_on_success(log_lines):
    calls = []

    async def sequence(*, verbose):
        calls.append(verbose)

    asyncio.run(_boot_stub(sequence)(verbose=False))
    text = _joined(log_lines)
    assert calls == [False]
    assert "[BOOT] Boot sequence started" in text
    assert "[BOOT] Boot sequence finished in" in text
    assert "[BOOT] Boot failed" not in text


def test_boot_failure_names_the_failing_component_and_propagates(log_lines):
    """Runs the real _boot_sequence (only the components are stubbed), so its
    step markers must feed the phase boot() reports. The component raises
    from a frame holding a secret, with braces in its message."""
    from unittest.mock import AsyncMock

    from app.agent_base import AgentBase

    error = RuntimeError("mcp config unreadable {'path': 1}")

    async def failing_mcp():
        api_key = SECRET  # noqa: F841 — must not reach the log
        raise error

    stub = SimpleNamespace(
        _initialize_config_watcher=AsyncMock(),
        _initialize_mcp=AsyncMock(side_effect=failing_mcp),
    )
    stub._boot_sequence = lambda **kw: AgentBase._boot_sequence(stub, **kw)

    with pytest.raises(RuntimeError) as excinfo:
        asyncio.run(AgentBase.boot(stub, verbose=False))
    assert excinfo.value is error
    stub._initialize_config_watcher.assert_awaited_once()

    text = _joined(log_lines)
    failed = [line for line in log_lines if "[BOOT] Boot failed" in line]
    assert len(failed) == 1
    assert failed[0].startswith("ERROR|")
    assert "during 'Connecting to MCP servers'" in failed[0]
    assert "RuntimeError: mcp config unreadable {'path': 1}" in failed[0]
    assert "Traceback (most recent call last)" in failed[0]
    assert "failing_mcp" in failed[0]
    assert "[BOOT] Boot sequence finished" not in text
    assert SECRET not in text


def test_boot_cancellation_propagates_without_a_failure_log(log_lines):
    async def sequence(*, verbose):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(_boot_stub(sequence)(verbose=False))
    text = _joined(log_lines)
    assert "[BOOT] Boot failed" not in text
    assert "[BOOT] Boot sequence finished" not in text
