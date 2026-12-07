# -*- coding: utf-8 -*-
"""
app.startup_diagnostics

The runtime summary logged once at startup (issue #224, Phase 0): the facts
needed to diagnose an environment mismatch, such as the effective Python
version and which asyncio shims are in place.

It reads no environment variables, paths, user names or host names, and it
imports nothing: the shim state is read from modules already loaded.
"""

from __future__ import annotations

import asyncio
import platform
import sys
from typing import Any, Dict

# Installs the two asyncio shims (wait_for, current_task) and records each
# in a flag. Read from sys.modules only, never imported here.
_SHIM_MODULE = "agent_core.core.impl.action.manager"


def _shim_state(manager: Any, flag: str) -> str:
    return "installed" if getattr(manager, flag, False) else "not installed"


def describe_runtime() -> Dict[str, str]:
    """Return the facts needed to diagnose an environment mismatch.

    Read-only: it inspects state that is already set and never imports,
    installs or applies anything.
    """
    manager = sys.modules.get(_SHIM_MODULE)
    if manager is None:
        wait_for_shim = current_task_shim = "not loaded"
    else:
        wait_for_shim = _shim_state(manager, "WAIT_FOR_SHIM_INSTALLED")
        current_task_shim = _shim_state(manager, "CURRENT_TASK_SHIM_INSTALLED")
        # The flag says it was installed; this says it is still in place.
        routed = asyncio.current_task is getattr(
            asyncio.tasks, "_py_current_task", None
        )
        if current_task_shim == "installed" and not routed:
            current_task_shim = "installed, since replaced"
    # Set on the asyncio module by nest_asyncio.apply().
    nest_applied = bool(getattr(asyncio, "_nest_patched", False))
    return {
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "os": f"{platform.system()} {platform.release()}".strip(),
        "arch": platform.machine() or "unknown",
        "frozen": "yes" if getattr(sys, "frozen", False) else "no",
        "wait_for_shim": wait_for_shim,
        "current_task_shim": current_task_shim,
        "nest_asyncio": "applied" if nest_applied else "not applied",
    }


def log_runtime_info(log: Any) -> Dict[str, str]:
    """Log the runtime summary as one line and return it."""
    info = describe_runtime()
    log.info("[STARTUP] Runtime: " + ", ".join(f"{k}={v}" for k, v in info.items()))
    return info
