from agent_core import action


@action(
    name="run_shell",
    effects=["execute"], path_params=["cwd"], folder_param="cwd",
    description="Executes a shell command using the appropriate OS shell, capturing stdout, stderr, and exit code. Stdin is closed (EOF): a command that prompts for input gets no answer, so pass its input as arguments or flags (e.g. -y). For a long command, set run_in_background=true: it returns a task_id at once and you are notified with its output when it ends. For a process that does not terminate (e.g., 'npm run dev', 'npm start', 'python -m http.server', 'flask run', watch processes, dev servers), set run_in_background=true and wait_for_result=false. A command still running after 60 seconds goes on as a background task by itself. Never start a server on port 8765: CraftBot needs it free to sign in to integrations.",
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
            "description": "Optional limit (seconds), none by default: the process is terminated when it runs longer. Leave it out unless the command must not run longer. Ignored with run_in_background=true.",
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
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "stdout": {"type": "string", "example": "Command output text"},
        "stderr": {"type": "string", "example": ""},
        "return_code": {"type": "integer", "example": 0},
        "message": {"type": "string", "example": "Timed out after 30s."},
    },
    test_payload={
        "command": "dir C:\\\\Windows\\\\System32",
        "shell": "auto",
        "timeout": 600,
        "cwd": "/home/user",
        "env": {"MY_VAR": "123"},
        "simulated_mode": True,
    },
    background="optional",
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
        }

    if simulated_mode:
        # Return mock result for testing
        return {
            "status": "success",
            "stdout": "Simulated command output",
            "stderr": "",
            "return_code": 0,
            "message": "",
        }

    timeout_seconds = float(timeout_val) if timeout_val is not None else 600.0

    if not command:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "command is required.",
        }

    if cwd and not os.path.isdir(cwd):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "Working directory does not exist.",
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

    # A task: in its turn, then in the background once it outlasts it (at once
    # with run_in_background). Its output is streamed to the task (task_output
    # reads it), a prompt reads end-of-file, and a stop kills its tree.
    from agent_core.core.impl.action.background import current_task, run_process

    task = current_task()
    if task is not None:
        try:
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
                start_new_session=True,
            )
        except Exception as e:
            return {
                "status": "error",
                "stdout": "",
                "stderr": str(e),
                "return_code": -1,
                "message": str(e),
            }
        asked = input_data.get("run_in_background") is True
        outcome = run_process(
            task,
            process,
            timeout=None if asked or timeout_val is None else timeout_seconds,
        )
        message = "Stopped before the command finished." if outcome["stopped"] else ""
        return_code = outcome["return_code"]
        if outcome["timed_out"] is not None:
            return_code, message = -1, f"Timed out after {outcome['timed_out']}s."
        if not message and return_code != 0:
            message = withheld_note(node_runtime.child_env(), env_input)
        return {
            "status": "success" if return_code == 0 and not message else "error",
            "stdout": outcome["stdout"],
            "stderr": outcome["stderr"],
            "return_code": return_code if return_code is not None else -1,
            "message": message,
        }

    # A call made for no session cannot become a task: it blocks until it ends
    # or times out.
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
                }
            return {
                "status": "success" if process.returncode == 0 else "error",
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "return_code": process.returncode,
                "message": "" if process.returncode == 0 else withheld_note(node_runtime.child_env(), env_input),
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
        }


@action(
    name="run_shell",
    effects=["execute"], path_params=["cwd"], folder_param="cwd",
    description="Executes a command line with cmd.exe, capturing stdout, stderr, and exit code. Stdin is closed (EOF): a command that prompts for input gets no answer, so pass its input as arguments or flags (e.g. -y). For PowerShell, use run_powershell. For a long command, set run_in_background=true: it returns a task_id at once and you are notified with its output when it ends. For a process that does not terminate (e.g., 'npm run dev', 'npm start', 'python -m http.server', 'flask run', watch processes, dev servers), set run_in_background=true and wait_for_result=false. A command still running after 60 seconds goes on as a background task by itself. Never start a server on port 8765: CraftBot needs it free to sign in to integrations. Keep helper processes hidden; use run_in_background=true with wait_for_result=false instead of opening a terminal with start, cmd /k, or PowerShell -NoExit. Open a visible interactive window only when the user explicitly requests it.",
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
            "description": "Optional limit (seconds), none by default: the process is terminated when it runs longer. Leave it out unless the command must not run longer. Ignored with run_in_background=true.",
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
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "stdout": {"type": "string", "example": "Command output text"},
        "stderr": {"type": "string", "example": ""},
        "return_code": {"type": "integer", "example": 0},
        "message": {"type": "string", "example": "Timed out after 30s."},
    },
    test_payload={
        "command": "dir C:\\\\Windows\\\\System32",
        "timeout": 600,
        "cwd": "/home/user",
        "env": {"MY_VAR": "123"},
        "simulated_mode": True,
    },
    background="optional",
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
        }

    command = str(input_data.get("command", "")).strip()
    timeout_val = input_data.get("timeout")
    cwd = input_data.get("cwd")
    env_input = input_data.get("env") or {}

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
        }

    timeout_seconds = float(timeout_val) if timeout_val is not None else 600.0

    if not command:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "command is required.",
        }

    if cwd and not os.path.isdir(cwd):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "Working directory does not exist.",
        }

    # cmd.exe starts in the Windows folder instead, and says so only in its
    # error output: the command would work on the wrong files.
    if cwd and os.path.splitdrive(cwd)[0][:2] in ("\\\\", "//"):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": (
                f"Not run: cmd.exe cannot work in a network folder ({cwd}). Use "
                "run_powershell with the same cwd. A program that starts through a "
                ".cmd file (npm, npx) cannot work there either: for those, ask the "
                "user to connect the folder to a drive letter."
            ),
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

    # A task: in its turn, then in the background once it outlasts it (at once
    # with run_in_background). Its output is streamed to the task (task_output
    # reads it), a prompt reads end-of-file, and a stop kills its tree.
    from agent_core.core.impl.action.background import current_task, run_process

    task = current_task()
    if task is not None:
        try:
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
        except Exception as e:
            return {
                "status": "error",
                "stdout": "",
                "stderr": str(e),
                "return_code": -1,
                "message": str(e),
            }
        asked = input_data.get("run_in_background") is True
        outcome = run_process(
            task,
            process,
            timeout=None if asked or timeout_val is None else timeout_seconds,
        )
        message = "Stopped before the command finished." if outcome["stopped"] else ""
        return_code = outcome["return_code"]
        if outcome["timed_out"] is not None:
            return_code, message = -1, f"Timed out after {outcome['timed_out']}s."
        if not message and return_code != 0:
            message = withheld_note(node_runtime.child_env(), env_input)
        return {
            "status": "success" if return_code == 0 and not message else "error",
            "stdout": outcome["stdout"],
            "stderr": outcome["stderr"],
            "return_code": return_code if return_code is not None else -1,
            "message": message,
        }

    # A call made for no session cannot become a task: it blocks until it ends
    # or times out.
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
                }
            return {
                "status": "success" if process.returncode == 0 else "error",
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "return_code": process.returncode,
                "message": "" if process.returncode == 0 else withheld_note(node_runtime.child_env(), env_input),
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
        }


@action(
    name="run_shell",
    effects=["execute"], path_params=["cwd"], folder_param="cwd",
    description="Executes a shell command using the appropriate OS shell, capturing stdout, stderr, and exit code. Stdin is closed (EOF): a command that prompts for input gets no answer, so pass its input as arguments or flags (e.g. -y). For a long command, set run_in_background=true: it returns a task_id at once and you are notified with its output when it ends. For a process that does not terminate (e.g., 'npm run dev', 'npm start', 'python -m http.server', 'flask run', watch processes, dev servers), set run_in_background=true and wait_for_result=false. A command still running after 60 seconds goes on as a background task by itself. Never start a server on port 8765: CraftBot needs it free to sign in to integrations.",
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
            "description": "Optional limit (seconds), none by default: the process is terminated when it runs longer. Leave it out unless the command must not run longer. Ignored with run_in_background=true.",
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
    },
    output_schema={
        "status": {"type": "string", "example": "success"},
        "stdout": {"type": "string", "example": "Command output text"},
        "stderr": {"type": "string", "example": ""},
        "return_code": {"type": "integer", "example": 0},
        "message": {"type": "string", "example": "Timed out after 30s."},
    },
    test_payload={
        "command": "dir C:\\\\Windows\\\\System32",
        "shell": "auto",
        "timeout": 600,
        "cwd": "/home/user",
        "env": {"MY_VAR": "123"},
        "simulated_mode": True,
    },
    background="optional",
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
        }

    command = str(input_data.get("command", "")).strip()
    shell_choice = str(input_data.get("shell", "bash")).strip().lower()
    timeout_val = input_data.get("timeout")
    cwd = input_data.get("cwd")
    env_input = input_data.get("env") or {}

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
        }

    timeout_seconds = float(timeout_val) if timeout_val is not None else 600.0

    if not command:
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "command is required.",
        }

    if cwd and not os.path.isdir(cwd):
        return {
            "status": "error",
            "stdout": "",
            "stderr": "",
            "return_code": -1,
            "message": "Working directory does not exist.",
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

    # A task: in its turn, then in the background once it outlasts it (at once
    # with run_in_background). Its output is streamed to the task (task_output
    # reads it), a prompt reads end-of-file, and a stop kills its tree.
    from agent_core.core.impl.action.background import current_task, run_process

    task = current_task()
    if task is not None:
        try:
            process = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                cwd=cwd if cwd else None,
                env=env,
                text=True,
                errors="replace",
                start_new_session=True,
            )
        except Exception as e:
            return {
                "status": "error",
                "stdout": "",
                "stderr": str(e),
                "return_code": -1,
                "message": str(e),
            }
        asked = input_data.get("run_in_background") is True
        outcome = run_process(
            task,
            process,
            timeout=None if asked or timeout_val is None else timeout_seconds,
        )
        message = "Stopped before the command finished." if outcome["stopped"] else ""
        return_code = outcome["return_code"]
        if outcome["timed_out"] is not None:
            return_code, message = -1, f"Timed out after {outcome['timed_out']}s."
        if not message and return_code != 0:
            message = withheld_note(node_runtime.child_env(), env_input)
        return {
            "status": "success" if return_code == 0 and not message else "error",
            "stdout": outcome["stdout"],
            "stderr": outcome["stderr"],
            "return_code": return_code if return_code is not None else -1,
            "message": message,
        }

    # A call made for no session cannot become a task: it blocks until it ends
    # or times out.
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
                }
            return {
                "status": "success" if process.returncode == 0 else "error",
                "stdout": stdout.strip() if stdout else "",
                "stderr": stderr.strip() if stderr else "",
                "return_code": process.returncode,
                "message": "" if process.returncode == 0 else withheld_note(node_runtime.child_env(), env_input),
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
        }
