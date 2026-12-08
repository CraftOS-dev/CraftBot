from agent_core import action


@action(
    name="run_shell",
    effects=["execute"],
    description="Executes a shell command using the appropriate OS shell, capturing stdout, stderr, and exit code. Stdin is closed (EOF) by default. IMPORTANT: For long-running commands that don't terminate (e.g., 'npm run dev', 'npm start', 'python -m http.server', 'flask run', watch processes, dev servers), you MUST set background=true. Otherwise, the command will block the entire task until timeout and may not capture any output.",
    platforms=["linux"],
    default=True,
    action_sets=["core"],
    input_schema={
        "command": {
            "type": "string",
            "required": True,
            "example": "dir C:\\\\Windows\\\\System32",
            "description": "The shell command to execute.",
        },
        "shell": {
            "type": "string",
            "required": False,
            "example": "auto",
            "description": "Shell to use. Windows: 'cmd' (default), 'powershell', or 'pwsh' — bash/zsh are NOT available, and an unsupported value returns an error. macOS: 'bash' (default) or 'zsh'. Linux: ignored (runs via the system shell).",
        },
        "timeout": {
            "type": "integer",
            "required": False,
            "example": 600,
            "description": "Optional timeout (seconds). If exceeded, the process is terminated.",
        },
        "cwd": {
            "type": "string",
            "required": False,
            "example": "/home/user",
            "description": "Optional working directory for the command.",
        },
        "env": {
            "type": "object",
            "required": False,
            "additionalProperties": {"type": "string"},
            "example": {"MY_VAR": "123"},
            "description": "Optional environment variable overrides.",
        },
        "background": {
            "type": "boolean",
            "required": False,
            "example": False,
            "description": "Set to true for long-running processes (dev servers, watchers, etc.). The command will start in the background and return immediately with the process ID. Required for commands like 'npm run dev', 'npm start', 'python -m http.server'.",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "stdout": {"type": "string", "example": "Command output text"},
        "stderr": {"type": "string", "example": ""},
        "return_code": {"type": "integer", "example": 0},
        "message": {"type": "string", "example": "Timed out after 30s."},
        "pid": {
            "type": "integer",
            "example": 12345,
            "description": "Process ID when running in background mode.",
        },
    },
    test_payload={
        "command": "dir C:\\\\Windows\\\\System32",
        "shell": "auto",
        "timeout": 600,
        "cwd": "/home/user",
        "env": {"MY_VAR": "123"},
        "background": False,
        "simulated_mode": True,
    },
    display_param="command",
    icon="TerminalSquare",
)
def shell_exec(input_data: dict) -> dict:
    import os
    import subprocess
    import signal
    import time

    simulated_mode = input_data.get("simulated_mode", False)

    command = str(input_data.get("command", "")).strip()
    timeout_val = input_data.get("timeout")
    cwd = input_data.get("cwd")
    env_input = input_data.get("env") or {}
    background = input_data.get("background", False)

    from app.security.command_review import env_refusal as _env_refusal
    from app.security.commands import refusal as _command_refusal

    _refused = _command_refusal(command, cwd=cwd) or _env_refusal(env_input)
    if _refused:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": _refused,
            "pid": None,
        }

    if simulated_mode:
        # Return mock result for testing
        return {
            "status": "success",
            "stdout": "Simulated command output",
            "stderr": "",
            "return_code": 0,
            "message": "",
            "pid": None,
        }

    timeout_seconds = float(timeout_val) if timeout_val is not None else 600.0

    if not command:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "command is required.",
            "pid": None,
        }

    if cwd and not os.path.isdir(cwd):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "Working directory does not exist.",
            "pid": None,
        }

    # Resolved Node runtime leads PATH: the agent is instructed to run the
    # agent-app CLI (TypeScript, needs node >= 24) via bare `node` through this
    # action — the system default may be an older major (app/node_runtime.py).
    from app import node_runtime

    from app.security.env import command_environment, withheld_note

    # Settings > Security: CraftBot's own keys stay out of the command.
    env = command_environment(node_runtime.child_env())
    for k, v in env_input.items():
        env[str(k)] = str(v)

    # Background mode: start process and return immediately
    if background:
        try:
            process = subprocess.Popen(
                command,
                shell=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                cwd=cwd if cwd else None,
                env=env,
                start_new_session=True,  # Detach from parent process group
            )
            return {
                "status": "background",
                "stdout": "",
                "stderr": "",
                "return_code": 0,
                "message": f"Process started in background with PID {process.pid}",
                "pid": process.pid,
            }
        except Exception as e:
            return {
                "status": "error",
                "stdout": "",
                "stderr": str(e),
                "return_code": -1,
                "message": str(e),
                "pid": None,
            }

    # Foreground mode with proper timeout handling
    try:
        # Register with the run-cancel registry so a user force-stop can
        # kill this process tree while communicate() blocks the pool thread.
        from agent_core.core.impl.action.cancellation import (
            register_process,
            unregister_process,
            was_killed,
        )

        run_session_id = input_data.get("_session_id") or ""

        process = subprocess.Popen(
            command,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            cwd=cwd if cwd else None,
            env=env,
            text=True,
            errors="replace",
            start_new_session=True,  # Create new process group for proper cleanup
        )
        register_process(run_session_id, process)

        try:
            stdout, stderr = process.communicate(timeout=timeout_seconds)
            if was_killed(process):
                # A user stop killed it; the exit code says nothing about
                # the command itself.
                return {
                    "status": "error",
                    "stdout": stdout.strip() if stdout else "",
                    "stderr": stderr.strip() if stderr else "",
                    "return_code": -1,
                    "message": "Stopped by the user before the command finished.",
                    "pid": None,
                }
            return {
                "status": "success" if process.returncode == 0 else "error",
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "return_code": process.returncode,
                "message": "" if process.returncode == 0 else withheld_note(node_runtime.child_env(), env_input),
                "pid": None,
            }
        except subprocess.TimeoutExpired:
            # Kill the entire process group
            try:
                os.killpg(process.pid, signal.SIGTERM)
                time.sleep(0.5)
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.kill()
            stdout, stderr = process.communicate()
            return {
                "status": "error",
                "stdout": (stdout or "").strip(),
                "stderr": (stderr or "").strip(),
                "return_code": -1,
                "message": f"Timed out after {timeout_seconds}s.",
                "pid": None,
            }
        finally:
            unregister_process(run_session_id, process)
    except Exception as e:
        return {
            "status": "error",
            "stdout": "",
            "stderr": str(e),
            "return_code": -1,
            "message": str(e),
            "pid": None,
        }


@action(
    name="run_shell",
    effects=["execute"],
    description="Executes a command line with cmd.exe, capturing stdout, stderr, and exit code. Stdin is closed (EOF) by default. For PowerShell, use run_powershell. IMPORTANT: For long-running commands that don't terminate (e.g., 'npm run dev', 'npm start', 'python -m http.server', 'flask run', watch processes, dev servers), you MUST set background=true. Otherwise, the command will block the entire task until timeout and may not capture any output. Keep helper processes hidden; use background=true instead of opening a terminal with start, cmd /k, or PowerShell -NoExit. Open a visible interactive window only when the user explicitly requests it.",
    platforms=["windows"],
    default=True,
    action_sets=["core"],
    input_schema={
        "command": {
            "type": "string",
            "required": True,
            "example": "dir C:\\\\Windows\\\\System32",
            "description": "The cmd.exe command line to execute.",
        },
        "timeout": {
            "type": "integer",
            "required": False,
            "example": 600,
            "description": "Optional timeout (seconds). If exceeded, the process is terminated.",
        },
        "cwd": {
            "type": "string",
            "required": False,
            "example": "/home/user",
            "description": "Optional working directory for the command.",
        },
        "env": {
            "type": "object",
            "required": False,
            "additionalProperties": {"type": "string"},
            "example": {"MY_VAR": "123"},
            "description": "Optional environment variable overrides.",
        },
        "background": {
            "type": "boolean",
            "required": False,
            "example": False,
            "description": "Set to true for long-running processes (dev servers, watchers, etc.). The command will start in the background and return immediately with the process ID. Required for commands like 'npm run dev', 'npm start', 'python -m http.server'.",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "stdout": {"type": "string", "example": "Command output text"},
        "stderr": {"type": "string", "example": ""},
        "return_code": {"type": "integer", "example": 0},
        "message": {"type": "string", "example": "Timed out after 30s."},
        "pid": {
            "type": "integer",
            "example": 12345,
            "description": "Process ID when running in background mode.",
        },
    },
    test_payload={
        "command": "dir C:\\\\Windows\\\\System32",
        "timeout": 600,
        "cwd": "/home/user",
        "env": {"MY_VAR": "123"},
        "background": False,
        "simulated_mode": True,
    },
    display_param="command",
    icon="TerminalSquare",
)
def shell_exec_windows(input_data: dict) -> dict:
    import os
    import subprocess

    # Older callers may still send the removed shell parameter. Refuse a
    # different interpreter instead of executing its source under cmd.exe.
    shell_choice = str(input_data.get("shell", "cmd")).strip().lower()
    if shell_choice not in ("cmd", "auto", ""):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": (
                f"Windows run_shell only supports cmd.exe; requested shell '{shell_choice}'. "
                "Use run_powershell with the script parameter for Windows PowerShell, "
                "or explicitly launch the desired executable from a cmd command line."
            ),
            "pid": None,
        }

    simulated_mode = input_data.get("simulated_mode", False)

    if simulated_mode:
        # Return mock result for testing
        return {
            "status": "success",
            "stdout": "Simulated command output",
            "stderr": "",
            "return_code": 0,
            "message": "",
            "pid": None,
        }

    command = str(input_data.get("command", "")).strip()
    timeout_val = input_data.get("timeout")
    cwd = input_data.get("cwd")
    env_input = input_data.get("env") or {}
    background = input_data.get("background", False)

    from app.security.command_review import env_refusal as _env_refusal
    from app.security.commands import refusal as _command_refusal

    _refused = _command_refusal(command, windows=True) or _env_refusal(env_input)
    if _refused:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": _refused,
            "pid": None,
        }

    timeout_seconds = float(timeout_val) if timeout_val is not None else 600.0

    if not command:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "command is required.",
            "pid": None,
        }

    if cwd and not os.path.isdir(cwd):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "Working directory does not exist.",
            "pid": None,
        }

    # Resolved Node runtime leads PATH: the agent is instructed to run the
    # agent-app CLI (TypeScript, needs node >= 24) via bare `node` through this
    # action — the system default may be an older major (app/node_runtime.py).
    from app import node_runtime

    from app.security.env import command_environment, withheld_note

    # Settings > Security: CraftBot's own keys stay out of the command.
    env = command_environment(node_runtime.child_env())
    for k, v in env_input.items():
        env[str(k)] = str(v)

    # Build the command line as a raw string: passing a list makes Popen
    # escape embedded quotes as \" (MSVCRT rules), which cmd.exe does not
    # understand, mangling any command containing a quoted path. With
    # /s /c, cmd strips the outer quotes and runs the command verbatim.
    args = 'cmd.exe /d /s /c "' + command + '"'

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    from agent_core.utils.windows_process import hidden_console_kwargs

    process_options = hidden_console_kwargs(new_process_group=True)

    # Background mode: start process and return immediately
    if background:
        try:
            process = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                cwd=cwd if cwd else None,
                env=env,
                **process_options,
            )
            return {
                "status": "background",
                "stdout": "",
                "stderr": "",
                "return_code": 0,
                "message": f"Process started in background with PID {process.pid}",
                "pid": process.pid,
            }
        except Exception as e:
            return {
                "status": "error",
                "stdout": "",
                "stderr": str(e),
                "return_code": -1,
                "message": str(e),
                "pid": None,
            }

    # Foreground mode with proper timeout handling
    try:
        # Register with the run-cancel registry so a user force-stop can
        # kill this process tree while communicate() blocks the pool thread.
        from agent_core.core.impl.action.cancellation import (
            register_process,
            unregister_process,
            was_killed,
        )

        run_session_id = input_data.get("_session_id") or ""

        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            cwd=cwd if cwd else None,
            env=env,
            text=True,
            errors="replace",
            **process_options,
        )
        register_process(run_session_id, process)

        try:
            stdout, stderr = process.communicate(timeout=timeout_seconds)
            if was_killed(process):
                # A user stop killed it; the exit code says nothing about
                # the command itself.
                return {
                    "status": "error",
                    "stdout": stdout.strip() if stdout else "",
                    "stderr": stderr.strip() if stderr else "",
                    "return_code": -1,
                    "message": "Stopped by the user before the command finished.",
                    "pid": None,
                }
            return {
                "status": "success" if process.returncode == 0 else "error",
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "return_code": process.returncode,
                "message": "" if process.returncode == 0 else withheld_note(node_runtime.child_env(), env_input),
                "pid": None,
            }
        except subprocess.TimeoutExpired:
            # Kill the entire process tree on Windows using taskkill
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                    capture_output=True,
                    creationflags=creation_flags,
                )
            except Exception:
                pass
            process.kill()
            stdout, stderr = process.communicate()
            return {
                "status": "error",
                "stdout": (stdout or "").strip(),
                "stderr": (stderr or "").strip(),
                "return_code": -1,
                "message": f"Timed out after {timeout_seconds}s.",
                "pid": None,
            }
        finally:
            unregister_process(run_session_id, process)
    except Exception as e:
        return {
            "status": "error",
            "stdout": "",
            "stderr": str(e),
            "return_code": -1,
            "message": str(e),
            "pid": None,
        }


@action(
    name="run_shell",
    effects=["execute"],
    description="Executes a shell command using the appropriate OS shell, capturing stdout, stderr, and exit code. Stdin is closed (EOF) by default. IMPORTANT: For long-running commands that don't terminate (e.g., 'npm run dev', 'npm start', 'python -m http.server', 'flask run', watch processes, dev servers), you MUST set background=true. Otherwise, the command will block the entire task until timeout and may not capture any output.",
    platforms=["darwin"],
    default=True,
    action_sets=["core"],
    input_schema={
        "command": {
            "type": "string",
            "required": True,
            "example": "dir C:\\\\Windows\\\\System32",
            "description": "The shell command to execute.",
        },
        "shell": {
            "type": "string",
            "required": False,
            "example": "auto",
            "description": "Shell to use. Windows: 'cmd' (default), 'powershell', or 'pwsh' — bash/zsh are NOT available, and an unsupported value returns an error. macOS: 'bash' (default) or 'zsh'. Linux: ignored (runs via the system shell).",
        },
        "timeout": {
            "type": "integer",
            "required": False,
            "example": 600,
            "description": "Optional timeout (seconds). If exceeded, the process is terminated.",
        },
        "cwd": {
            "type": "string",
            "required": False,
            "example": "/home/user",
            "description": "Optional working directory for the command.",
        },
        "env": {
            "type": "object",
            "required": False,
            "additionalProperties": {"type": "string"},
            "example": {"MY_VAR": "123"},
            "description": "Optional environment variable overrides.",
        },
        "background": {
            "type": "boolean",
            "required": False,
            "example": False,
            "description": "Set to true for long-running processes (dev servers, watchers, etc.). The command will start in the background and return immediately with the process ID. Required for commands like 'npm run dev', 'npm start', 'python -m http.server'.",
        },
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "stdout": {"type": "string", "example": "Command output text"},
        "stderr": {"type": "string", "example": ""},
        "return_code": {"type": "integer", "example": 0},
        "message": {"type": "string", "example": "Timed out after 30s."},
        "pid": {
            "type": "integer",
            "example": 12345,
            "description": "Process ID when running in background mode.",
        },
    },
    test_payload={
        "command": "dir C:\\\\Windows\\\\System32",
        "shell": "auto",
        "timeout": 600,
        "cwd": "/home/user",
        "env": {"MY_VAR": "123"},
        "background": False,
        "simulated_mode": True,
    },
    display_param="command",
    icon="TerminalSquare",
)
def shell_exec_darwin(input_data: dict) -> dict:
    import os
    import subprocess
    import signal
    import time

    simulated_mode = input_data.get("simulated_mode", False)

    if simulated_mode:
        # Return mock result for testing
        return {
            "status": "success",
            "stdout": "Simulated command output",
            "stderr": "",
            "return_code": 0,
            "message": "",
            "pid": None,
        }

    command = str(input_data.get("command", "")).strip()
    shell_choice = str(input_data.get("shell", "bash")).strip().lower()
    timeout_val = input_data.get("timeout")
    cwd = input_data.get("cwd")
    env_input = input_data.get("env") or {}
    background = input_data.get("background", False)

    from app.security.command_review import env_refusal as _env_refusal
    from app.security.commands import refusal as _command_refusal

    _refused = _command_refusal(command, cwd=cwd) or _env_refusal(env_input)
    if _refused:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": _refused,
            "pid": None,
        }

    timeout_seconds = float(timeout_val) if timeout_val is not None else 600.0

    if not command:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "command is required.",
            "pid": None,
        }

    if cwd and not os.path.isdir(cwd):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "Working directory does not exist.",
            "pid": None,
        }

    # Resolved Node runtime leads PATH: the agent is instructed to run the
    # agent-app CLI (TypeScript, needs node >= 24) via bare `node` through this
    # action — the system default may be an older major (app/node_runtime.py).
    from app import node_runtime

    from app.security.env import command_environment, withheld_note

    # Settings > Security: CraftBot's own keys stay out of the command.
    env = command_environment(node_runtime.child_env())
    for k, v in env_input.items():
        env[str(k)] = str(v)

    args = (
        ["/bin/zsh", "-c", command]
        if shell_choice == "zsh"
        else ["/bin/bash", "-c", command]
    )

    # Background mode: start process and return immediately
    if background:
        try:
            process = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                cwd=cwd if cwd else None,
                env=env,
                start_new_session=True,  # Detach from parent process group
            )
            return {
                "status": "background",
                "stdout": "",
                "stderr": "",
                "return_code": 0,
                "message": f"Process started in background with PID {process.pid}",
                "pid": process.pid,
            }
        except Exception as e:
            return {
                "status": "error",
                "stdout": "",
                "stderr": str(e),
                "return_code": -1,
                "message": str(e),
                "pid": None,
            }

    # Foreground mode with proper timeout handling
    try:
        # Register with the run-cancel registry so a user force-stop can
        # kill this process tree while communicate() blocks the pool thread.
        from agent_core.core.impl.action.cancellation import (
            register_process,
            unregister_process,
            was_killed,
        )

        run_session_id = input_data.get("_session_id") or ""

        process = subprocess.Popen(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            cwd=cwd if cwd else None,
            env=env,
            text=True,
            errors="replace",
            start_new_session=True,  # Create new process group for proper cleanup
        )
        register_process(run_session_id, process)

        try:
            stdout, stderr = process.communicate(timeout=timeout_seconds)
            if was_killed(process):
                # A user stop killed it; the exit code says nothing about
                # the command itself.
                return {
                    "status": "error",
                    "stdout": stdout.strip() if stdout else "",
                    "stderr": stderr.strip() if stderr else "",
                    "return_code": -1,
                    "message": "Stopped by the user before the command finished.",
                    "pid": None,
                }
            return {
                "status": "success" if process.returncode == 0 else "error",
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "return_code": process.returncode,
                "message": "" if process.returncode == 0 else withheld_note(node_runtime.child_env(), env_input),
                "pid": None,
            }
        except subprocess.TimeoutExpired:
            # Kill the entire process group
            try:
                os.killpg(process.pid, signal.SIGTERM)
                time.sleep(0.5)
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.kill()
            stdout, stderr = process.communicate()
            return {
                "status": "error",
                "stdout": (stdout or "").strip(),
                "stderr": (stderr or "").strip(),
                "return_code": -1,
                "message": f"Timed out after {timeout_seconds}s.",
                "pid": None,
            }
        finally:
            unregister_process(run_session_id, process)
    except Exception as e:
        return {
            "status": "error",
            "stdout": "",
            "stderr": str(e),
            "return_code": -1,
            "message": str(e),
            "pid": None,
        }
