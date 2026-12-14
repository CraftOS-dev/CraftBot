# -*- coding: utf-8 -*-
"""
ActionExecutor for executing actions in sandboxed or internal modes.

This module provides the ActionExecutor class that handles both sandboxed
(isolated virtual environment) and internal (in-process) action execution.

Features:
- Sandboxed execution in ephemeral virtual environments
- Internal execution via ThreadPoolExecutor
- Support for PyInstaller frozen executables
- GUI mode execution via optional hooks
- Automatic requirement installation
"""

import asyncio
import contextvars
import importlib
import importlib.metadata
import json
import os
import subprocess
import sys
import tempfile
import threading
import uuid
import venv
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Set, Tuple

from agent_core.utils.logger import logger
from agent_core.utils.windows_process import hidden_console_kwargs

# ============================================
# Global process pool (shared safely)
# ============================================

PROCESS_POOL = ProcessPoolExecutor()
THREAD_POOL = ThreadPoolExecutor(max_workers=16)
os.environ["TOKENIZERS_PARALLELISM"] = "false"

# Default timeout for action execution (500 minutes, GUI mode might need more time)
DEFAULT_ACTION_TIMEOUT = 30000

# Persistent venv for sandboxed actions (reused across calls)
_PERSISTENT_VENV_DIR: Optional[Path] = None

# Base packages that must be installed in the sandbox venv (empty - venv isolation is the sandbox)
_SANDBOX_BASE_PACKAGES = []

# Requirements settled in this process, as (python_bin, entry): confirmed
# installed, or not a pip package at all. Installed packages stay installed,
# so each is checked once instead of on every call (a ``pip show`` costs
# ~1.5 s). The lock makes concurrent first calls wait for one check.
_SETTLED_REQUIREMENTS: Set[Tuple[Optional[str], str]] = set()
_REQUIREMENTS_LOCK = threading.Lock()


class _HiddenEnvBuilder(venv.EnvBuilder):
    """Keep ensurepip's interpreter and installer children hidden too."""

    def _call_new_python(self, context, *args, **kwargs):
        return super()._call_new_python(
            context, *args, **kwargs, **hidden_console_kwargs()
        )


def _get_persistent_venv_dir() -> Path:
    """Get the persistent venv directory path."""
    # Store venv in user's home directory under .craftbot
    return Path.home() / ".craftbot" / "sandbox_venv"


def _ensure_persistent_venv() -> Path:
    """
    Ensure the persistent venv exists and return the path to its Python binary.
    Creates the venv lazily on first use. Subsequent calls reuse the existing venv.
    Ensures base packages (like RestrictedPython) are installed.
    """
    global _PERSISTENT_VENV_DIR

    venv_dir = _get_persistent_venv_dir()
    python_bin = (
        venv_dir / "Scripts" / "python.exe"
        if os.name == "nt"
        else venv_dir / "bin" / "python"
    )

    venv_existed = venv_dir.exists() and python_bin.exists()

    if not venv_existed:
        # Create parent directory if needed
        venv_dir.parent.mkdir(parents=True, exist_ok=True)

        # Create the venv (only happens once)
        logger.info(f"[VENV] Creating persistent sandbox venv at {venv_dir}")
        _HiddenEnvBuilder(with_pip=True).create(venv_dir)
        logger.info("[VENV] Persistent sandbox venv created successfully")

    _PERSISTENT_VENV_DIR = venv_dir

    # Ensure base packages are installed (check even for existing venvs)
    # Use a marker file to avoid checking pip on every call
    marker_file = venv_dir / ".base_packages_installed"
    if not marker_file.exists() and _SANDBOX_BASE_PACKAGES:
        logger.info(f"[VENV] Installing base packages: {_SANDBOX_BASE_PACKAGES}")
        try:
            result = subprocess.run(
                [str(python_bin), "-m", "pip", "install", "--quiet"]
                + _SANDBOX_BASE_PACKAGES,
                capture_output=True,
                timeout=120,
                **hidden_console_kwargs(),
            )
            if result.returncode == 0:
                # Create marker file to skip this check on future calls
                marker_file.write_text("installed")
                logger.info("[VENV] Base packages installed successfully")
            else:
                logger.warning(f"[VENV] pip install returned non-zero: {result.stderr}")
        except Exception as e:
            logger.warning(f"[VENV] Failed to install base packages: {e}")

    return python_bin


# ============================================
# Worker: runs in a separate PROCESS
# ============================================


def _find_system_python() -> Optional[str]:
    """
    Locate a usable system Python interpreter.

    When running inside a PyInstaller frozen exe, ``sys.executable``
    points to the bundled exe - not a real Python - so ``pip install``
    would fail. This helper finds the real interpreter.

    On Windows the search order is ``python`` then ``python3`` because
    real CPython installers register ``python.exe`` while the
    WindowsApps ``python3.exe`` is only a Microsoft Store redirect
    stub (exit-code 9009). Every candidate is validated with a quick
    ``--version`` call before being accepted.
    """
    import shutil

    # Not frozen -> sys.executable is fine
    if not getattr(sys, "frozen", False):
        return sys.executable

    # On Windows real CPython is "python"; "python3" is often the Store stub.
    # On Unix "python3" is the canonical name.
    if os.name == "nt":
        candidates = ("python", "python3")
    else:
        candidates = ("python3", "python")

    # Frozen -> search PATH for a real Python
    for name in candidates:
        found = shutil.which(name)
        if not found:
            continue

        # Skip the WindowsApps Store stubs explicitly
        if os.name == "nt" and "WindowsApps" in found:
            logger.debug(f"[PYTHON] Skipping Windows Store stub: {found}")
            continue

        # Validate the interpreter actually works
        try:
            subprocess.check_call(
                [found, "--version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                **hidden_console_kwargs(),
            )
            return found
        except Exception:
            logger.debug(
                f"[PYTHON] Candidate '{found}' failed --version check, skipping."
            )
            continue

    return None


def _requirements_satisfied(requirements: List[str]) -> bool:
    """True when every declared requirement was already settled this process
    for the system Python, so the caller can skip the worker thread."""
    return all(
        not pkg.strip() or (None, pkg.strip()) in _SETTLED_REQUIREMENTS
        for pkg in requirements
    )


def _ensure_requirements(
    requirements: List[str], python_bin: Optional[str] = None
) -> None:
    """
    Install pip packages that are not yet available.

    Blocking (imports, pip subprocesses): callers on the event loop run it
    in a worker thread.

    *requirements* may contain a mix of importable module names (e.g.
    ``"DDGS"``) and pip package names (e.g. ``"duckduckgo-search"``).
    Only entries that look like valid pip package names (lowercase, may
    contain hyphens) are attempted. The rest are silently skipped -
    they are likely class/symbol names listed for documentation only.

    Packages are always installed into the *system* Python's
    site-packages. When running from a frozen exe, the action code
    itself will also run via the system Python (subprocess), so the
    packages are available where they're needed.

    Args:
        requirements: List from the action's ``requirement`` field.
        python_bin: Python interpreter to use for pip. When *None*
                    the system Python is auto-detected (handles
                    PyInstaller frozen exe). Pass the venv python
                    path for sandboxed actions.
    """
    if not requirements:
        return

    with _REQUIREMENTS_LOCK:
        pending = [
            pkg
            for pkg in (entry.strip() for entry in requirements)
            if pkg and (python_bin, pkg) not in _SETTLED_REQUIREMENTS
        ]
        if not pending:
            return

        pip_python = python_bin or _find_system_python()
        if not pip_python:
            logger.warning(
                "[REQUIREMENTS] No Python interpreter found on PATH; cannot install packages."
            )
            return

        installed_any = False
        for pkg in pending:
            # Heuristic: skip entries that look like class names
            # (e.g. "DDGS", "ClientSession", "build") rather than pip
            # packages. Pip packages are lowercase and may contain
            # hyphens/underscores/dots.
            if not pkg[0].islower() and "-" not in pkg:
                _SETTLED_REQUIREMENTS.add((python_bin, pkg))
                continue

            # Derive the importable module name for the quick check.
            # Only useful when NOT frozen (in-process imports work).
            import_name = pkg.replace("-", "_").split("[")[0]

            # First try fast in-process checks. Distribution metadata covers
            # pip names that differ from the import name (beautifulsoup4 ->
            # bs4, Pillow -> PIL) without spawning pip; the import covers
            # entries that name a module rather than a distribution (docx).
            if not getattr(sys, "frozen", False):
                try:
                    importlib.metadata.distribution(pkg.split("[")[0])
                    _SETTLED_REQUIREMENTS.add((python_bin, pkg))
                    continue  # already installed
                except importlib.metadata.PackageNotFoundError:
                    pass
                try:
                    importlib.import_module(import_name)
                    _SETTLED_REQUIREMENTS.add((python_bin, pkg))
                    continue  # already installed
                except ImportError:
                    pass

            # If import failed (or frozen), use pip show to check.
            # This handles packages where pip name != import name
            # (e.g., beautifulsoup4 -> bs4, Pillow -> PIL)
            try:
                subprocess.check_call(
                    [str(pip_python), "-m", "pip", "show", "--quiet", pkg],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                    **hidden_console_kwargs(),
                )
                _SETTLED_REQUIREMENTS.add((python_bin, pkg))
                continue  # already installed
            except Exception:
                pass

            try:
                subprocess.check_call(
                    [str(pip_python), "-m", "pip", "install", "--quiet", pkg],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=120,
                    **hidden_console_kwargs(),
                )
                installed_any = True
                _SETTLED_REQUIREMENTS.add((python_bin, pkg))
                logger.info(f"[REQUIREMENTS] Installed '{pkg}'")
            except Exception as e:
                logger.warning(f"[REQUIREMENTS] Failed to install '{pkg}': {e}")

        # Refresh import caches so in-process exec() can find new packages.
        if installed_any:
            importlib.invalidate_caches()


def _suppress_worker_stdio():
    """
    Redirect OS-level stdout/stderr to devnull in the worker process.

    This prevents venv.EnvBuilder, ensurepip, and other subprocess calls
    from writing to the inherited terminal.

    Returns (saved_stdout_fd, saved_stderr_fd) for later restoration.
    """
    if sys.stdout is not None:
        sys.stdout.flush()
    if sys.stderr is not None:
        sys.stderr.flush()
    devnull_fd = os.open(os.devnull, os.O_WRONLY)
    saved_stdout = os.dup(1)
    saved_stderr = os.dup(2)
    os.dup2(devnull_fd, 1)
    os.dup2(devnull_fd, 2)
    os.close(devnull_fd)
    return saved_stdout, saved_stderr


def _restore_worker_stdio(saved_stdout, saved_stderr):
    """Restore stdout/stderr from saved file descriptors."""
    os.dup2(saved_stdout, 1)
    os.dup2(saved_stderr, 2)
    os.close(saved_stdout)
    os.close(saved_stderr)


def _atomic_action_venv_process(
    action_code: str,
    input_data: dict,
    timeout: Optional[int],
    mode: str,
    requirements: Optional[List[str]] = None,
) -> dict:
    """
    Executes an action inside a persistent virtual environment.
    Runs in a SEPARATE PROCESS via ProcessPoolExecutor.

    The venv is created once and reused across all calls. Packages installed
    via pip persist in the venv, eliminating redundant installations.

    stdout/stderr are suppressed at the OS level so that venv creation
    and other subprocess calls do not corrupt the parent's terminal.
    """
    # Suppress worker stdout/stderr to prevent terminal corruption
    saved_stdout, saved_stderr = _suppress_worker_stdio()

    try:
        # Get or create persistent venv (reused across calls)
        python_bin = _ensure_persistent_venv()

        # Install requirements only if not already installed
        if requirements:
            for pkg in requirements:
                pkg = pkg.strip()
                if not pkg:
                    continue
                # Check if package is already installed before attempting install
                check_result = subprocess.run(
                    [str(python_bin), "-m", "pip", "show", "--quiet", pkg],
                    capture_output=True,
                    timeout=15,
                    **hidden_console_kwargs(),
                )
                if check_result.returncode == 0:
                    continue  # Already installed, skip

                try:
                    pip_result = subprocess.run(
                        [str(python_bin), "-m", "pip", "install", "--quiet", pkg],
                        capture_output=True,
                        text=True,
                        timeout=120,
                        **hidden_console_kwargs(),
                    )
                    if pip_result.returncode != 0:
                        stderr_lower = pip_result.stderr.lower()
                        if (
                            "no matching distribution" not in stderr_lower
                            and "could not find" not in stderr_lower
                        ):
                            print(
                                f"Warning: Could not install '{pkg}': {pip_result.stderr.strip()[:100]}",
                                file=sys.stderr,
                            )
                except subprocess.TimeoutExpired:
                    print(
                        f"Warning: Installation timed out for '{pkg}'", file=sys.stderr
                    )
                except Exception as e:
                    print(f"Warning: Error installing '{pkg}': {e}", file=sys.stderr)

        # Write action script to temp file (only the script is temporary, not the venv)
        with tempfile.TemporaryDirectory(prefix="action_script_") as tmpdir:
            tmp = Path(tmpdir)
            action_file = tmp / "action.py"
            action_file.write_text(
                f"""
import json
import sys

input_data = json.loads({json.dumps(json.dumps(input_data))})

# USER CODE
{action_code}

# Find and call the function
func = None
local_vars = dict(locals())
for name, obj in local_vars.items():
    if callable(obj) and not name.startswith('_') and name not in ('input_data', 'json', 'sys'):
        func = obj
        break

if func is None:
    if 'output' in local_vars:
        print(local_vars['output'])
        sys.exit(0)
    else:
        sys.exit(1)

try:
    result = func(input_data)
    if isinstance(result, dict):
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(str(result))
except Exception as e:
    import traceback
    print("Execution failed: " + str(e) + "\\n" + traceback.format_exc(), file=sys.stderr)
    sys.exit(1)
""",
                encoding="utf-8",
            )

            # Popen (not subprocess.run) so the child's pid can be marked in
            # the cross-process cancel registry: this function runs in a pool
            # WORKER process, and a user force-stop issued in the main
            # process kills marked pids by scanning the marker files.
            from agent_core.core.impl.action.cancellation import (
                mark_subprocess,
                unmark_subprocess,
            )

            cancel_session_id = (input_data or {}).get("_session_id") or ""
            proc = subprocess.Popen(
                [str(python_bin), str(action_file)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                **hidden_console_kwargs(),
            )
            mark_subprocess(cancel_session_id, proc.pid)
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            finally:
                unmark_subprocess(cancel_session_id, proc.pid)

            return {
                "stdout": (stdout or "").strip(),
                "stderr": (stderr or "").strip(),
                "returncode": proc.returncode,
            }

    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": "Execution timed out", "returncode": -1}
    except Exception as e:
        return {"stdout": "", "stderr": f"Execution failed: {e}", "returncode": -1}
    finally:
        _restore_worker_stdio(saved_stdout, saved_stderr)


def _atomic_action_internal_subprocess(
    action_code: str,
    input_data: dict,
    python_bin: str,
    timeout: int = 300,
) -> dict:
    """
    Run an 'internal' action via the system Python as a subprocess.

    Used when running from a PyInstaller frozen exe: C-extension packages
    (like lxml) installed for the system Python cannot be loaded into
    the frozen runtime. Running the action in the system Python avoids
    this incompatibility.
    """
    with tempfile.TemporaryDirectory(prefix="action_internal_") as tmpdir:
        tmp = Path(tmpdir)
        action_file = tmp / "action.py"
        action_file.write_text(
            f"""
import json
import sys

input_data = json.loads({json.dumps(json.dumps(input_data))})

# USER CODE
{action_code}

# Find and call the function
func = None
local_vars = dict(locals())
for name, obj in local_vars.items():
    if callable(obj) and not name.startswith('_') and name not in ('input_data', 'json', 'sys'):
        func = obj
        break

if func is None:
    if 'output' in local_vars:
        out = local_vars['output']
        print(json.dumps(out, ensure_ascii=False) if isinstance(out, dict) else str(out))
        sys.exit(0)
    else:
        print(json.dumps({{"status": "error", "message": "No callable function found in action code"}}))
        sys.exit(1)

try:
    result = func(input_data)
    if isinstance(result, dict):
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(str(result))
except Exception as e:
    import traceback
    print(json.dumps({{"status": "error", "message": str(e)}}))
    sys.exit(1)
""",
            encoding="utf-8",
        )

        try:
            from agent_core.core.impl.action.cancellation import (
                mark_subprocess,
                unmark_subprocess,
            )

            cancel_session_id = (input_data or {}).get("_session_id") or ""
            popen = subprocess.Popen(
                [python_bin, str(action_file)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                **hidden_console_kwargs(),
            )
            mark_subprocess(cancel_session_id, popen.pid)
            try:
                proc_stdout, proc_stderr = popen.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                popen.kill()
                popen.communicate()
                raise
            finally:
                unmark_subprocess(cancel_session_id, popen.pid)

            if popen.returncode != 0:
                err = (proc_stderr or "").strip() or (
                    f"Action exited with code {popen.returncode}"
                )
                return {"status": "error", "message": err}

            stdout = (proc_stdout or "").strip()
            if not stdout:
                return {"status": "success", "output": ""}

            try:
                return json.loads(stdout)
            except json.JSONDecodeError:
                return {"status": "success", "output": stdout}

        except subprocess.TimeoutExpired:
            return {"status": "error", "message": "Execution timed out"}
        except Exception as e:
            return {"status": "error", "message": str(e)}


def _atomic_action_internal(
    action_name: str,
    action_code: str,
    input_data: dict,
    mode: str,
) -> dict:
    """
    Executes an internal action in-process (sync version).
    Requirements are ensured before the call (ActionExecutor.execute_atomic_action).
    """
    try:
        import inspect

        local_ns = {
            "input_data": input_data,
            "json": json,
            "asyncio": asyncio,
        }
        pre_exec_keys = set(local_ns.keys())

        exec(action_code, local_ns, local_ns)

        function_to_call = None
        for key, value in local_ns.items():
            if (
                key not in pre_exec_keys
                and key != "__builtins__"
                and inspect.isfunction(value)
            ):
                function_to_call = value
                logger.debug(f"Found action function: '{key}'")
                break

        if function_to_call is None:
            raise ValueError(
                "The action_code string did not define a callable Python function."
            )

        from agent_core.core.impl.action.context import run_with_input_context

        execution_result = run_with_input_context(function_to_call, input_data)
        return execution_result

    except Exception as e:
        return {"status": "error", "message": str(e)}


async def _atomic_action_internal_async(
    action_name: str,
    action_code: str,
    input_data: dict,
    mode: str,
    pool: Optional[ThreadPoolExecutor] = None,
) -> dict:
    """
    Executes an internal action in-process (async version).
    Supports both sync and async action functions.
    For async functions, awaits them directly in the event loop.
    For sync functions, runs them in a thread pool to avoid blocking
    (``pool``; THREAD_POOL when None).
    """
    try:
        import inspect

        local_ns = {
            "input_data": input_data,
            "json": json,
            "asyncio": asyncio,
        }
        pre_exec_keys = set(local_ns.keys())

        exec(action_code, local_ns, local_ns)

        function_to_call = None
        for key, value in local_ns.items():
            if (
                key not in pre_exec_keys
                and key != "__builtins__"
                and inspect.isfunction(value)
            ):
                function_to_call = value
                logger.debug(f"Found action function: '{key}'")
                break

        if function_to_call is None:
            raise ValueError(
                "The action_code string did not define a callable Python function."
            )

        from agent_core.core.impl.action.context import (
            current_input_data,
            run_with_input_context,
        )

        # Check if the function is async (coroutine function)
        if inspect.iscoroutinefunction(function_to_call):
            logger.debug(f"[ASYNC] Action '{action_name}' is async, awaiting directly")
            ctx_token = current_input_data.set(input_data)
            try:
                execution_result = await function_to_call(input_data)
            finally:
                current_input_data.reset(ctx_token)
        else:
            # Sync function - run in thread pool to avoid blocking. A pool
            # thread does not inherit the caller's context, so the action
            # runs inside a copy of it (as asyncio.to_thread does): the bound
            # session, log context, and other context-scoped state follow the
            # action into the thread, and the wrapper sets current_input_data
            # there.
            logger.debug(
                f"[SYNC] Action '{action_name}' is sync, running in thread pool"
            )
            thread_future = (pool or THREAD_POOL).submit(
                contextvars.copy_context().run,
                run_with_input_context,
                function_to_call,
                input_data,
            )
            try:
                execution_result = await asyncio.wrap_future(thread_future)
            except asyncio.CancelledError:
                # A user force-stop cancelled this turn, but a thread cannot
                # be interrupted mid-body — and the stop contract (PR #410)
                # is that settlement WAITS for in-flight work: the spinner
                # runs until the last real action finishes, and only then
                # "Run stopped." shows. Without this wait the thread became
                # an orphan whose message/file output landed after the stop.
                while not thread_future.done():
                    await asyncio.sleep(0.05)
                raise

        return execution_result

    except Exception as e:
        return {"status": "error", "message": str(e)}


# ============================================
# Async executor (awaitable, non-blocking)
# ============================================


class ActionExecutor:
    """
    Executes actions in sandboxed or internal modes.

    Supports:
    - Sandboxed execution in ephemeral virtual environments
    - Internal execution via ThreadPoolExecutor
    - GUI mode execution via optional hooks
    - Automatic requirement installation
    """

    def __init__(self):
        self._inflight: Dict[str, Any] = {}

    async def execute_atomic_action(
        self,
        action: Any,
        input_data: dict,
        *,
        timeout: Optional[int] = None,
        pool: Optional[ThreadPoolExecutor] = None,
        no_timeout: bool = False,
    ) -> dict:
        """
        Execute an atomic action.

        Args:
            action: The Action object to execute.
            input_data: Input data to pass to the action.
            timeout: Optional timeout in seconds.
            pool: Thread pool for a sync action body (THREAD_POOL when None).
            no_timeout: Run with no timeout (a background task, which runs
                until it ends or is stopped).

        Returns:
            Result dictionary from the action execution.
        """
        execution_mode = getattr(action, "execution_mode", "sandboxed")
        mode = getattr(action, "mode", "CLI")
        # None when no_timeout, else the action's timeout, then parameter, then default
        effective_timeout = (
            None
            if no_timeout
            else (getattr(action, "timeout", None) or timeout or DEFAULT_ACTION_TIMEOUT)
        )
        logger.debug(f"[EXECUTION CODE] {action.code}")

        # Pre-install declared pip requirements, off the event loop: a first
        # check runs pip (seconds; an install, up to minutes).
        requirements = getattr(action, "requirements", [])
        if (
            requirements
            and execution_mode == "internal"
            and not _requirements_satisfied(requirements)
        ):
            await asyncio.to_thread(_ensure_requirements, requirements)

        if execution_mode == "internal":
            # Use async executor which handles both sync and async action functions
            # Async functions are awaited directly; sync functions run in thread pool
            try:
                result = await asyncio.wait_for(
                    _atomic_action_internal_async(
                        action.name,
                        action.code,
                        input_data,
                        mode,
                        pool,
                    ),
                    timeout=effective_timeout,
                )
            except asyncio.TimeoutError:
                return {
                    "status": "error",
                    "message": f"Execution timed out after {effective_timeout}s while running internal action.",
                }

        elif execution_mode == "sandboxed":
            requirements = getattr(action, "requirements", [])
            loop = asyncio.get_running_loop()
            try:
                result = await asyncio.wait_for(
                    loop.run_in_executor(
                        PROCESS_POOL,
                        _atomic_action_venv_process,
                        action.code,
                        input_data,
                        effective_timeout,
                        mode,
                        requirements,
                    ),
                    timeout=None
                    if effective_timeout is None
                    else effective_timeout + 5,
                )
            except asyncio.TimeoutError:
                return {
                    "status": "error",
                    "message": f"Execution timed out after {effective_timeout}s while running sandboxed action.",
                }
        else:
            raise ValueError(f"Unknown execution_mode: {execution_mode}")

        return result

    async def execute_action(
        self,
        action: Any,
        input_data: dict,
        *,
        pool: Optional[ThreadPoolExecutor] = None,
        no_timeout: bool = False,
    ) -> dict:
        """
        Execute an action with tracking.

        Args:
            action: The Action object to execute.
            input_data: Input data to pass to the action.
            pool: Thread pool for a sync action body (THREAD_POOL when None).
            no_timeout: Run with no timeout.

        Returns:
            Result dictionary from the action execution.
        """
        run_id = str(uuid.uuid4())
        self._inflight[run_id] = action

        try:
            if getattr(action, "action_type", "atomic") != "atomic":
                raise ValueError("Only atomic actions supported")

            return await self.execute_atomic_action(
                action, input_data, pool=pool, no_timeout=no_timeout
            )

        finally:
            self._inflight.pop(run_id, None)
