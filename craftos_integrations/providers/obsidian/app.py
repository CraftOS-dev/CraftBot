"""The Obsidian app: its official command line interface and obsidian:// links.

Some things only the running app can do: query a Base (Obsidian evaluates
its filters and formulas), run any command from the command palette
(including community plugins'), read and restore File recovery and Sync
versions, Sync status, Publish, and bookmarks (the app owns that file
while it runs). Those go through the Obsidian CLI that ships with
Obsidian 1.12.7+ (Settings > General > Command line interface).

CLI facts (help.obsidian.md/cli, obsidianmd/obsidian-skills):

- ``obsidian vault=<name> <command> key=value ... flag`` with ``vault=``
  first; a working directory inside the vault also selects it.
- It needs the app running and starts it when it is not.
- It exits 0 even when a command fails; failures print ``Error: ...``.
- ``content=`` turns every ``\\n``/``\\t`` into a newline/tab with no
  escape, so note text is never sent through it (notes are written as
  files instead).
- Windows: ``Obsidian.com`` (a console redirector next to Obsidian.exe)
  prints the output; ``Obsidian.exe`` prints nothing. macOS:
  ``/usr/local/bin/obsidian``. Linux: ``~/.local/bin/obsidian``.

Opening a note uses the ``obsidian://open?path=<absolute path>`` link,
which works whenever Obsidian is installed (no CLI needed).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import quote

CLI_TIMEOUT = 60.0

ENABLE_CLI_HELP = (
    "This needs the Obsidian app's command line interface. In Obsidian "
    "1.12.7 or later, turn on Settings > General > Command line interface "
    "and accept the prompt to register it, then try again (CraftBot finds "
    "it without a restart)."
)


def _windows_candidates() -> List[Path]:
    out = []
    for base in (
        os.environ.get("LOCALAPPDATA"),
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
    ):
        if base:
            out.append(Path(base) / "Programs" / "Obsidian" / "Obsidian.com")
            out.append(Path(base) / "Obsidian" / "Obsidian.com")
    return out


def find_cli() -> Optional[str]:
    """Path of the Obsidian CLI, or None when it is not set up."""
    found = shutil.which("obsidian")
    if found:
        if sys.platform == "win32" and found.lower().endswith(".exe"):
            com = found[:-4] + ".com"
            found = com if os.path.isfile(com) else None
        if found:
            return found
    if sys.platform == "win32":
        candidates = _windows_candidates()
    elif sys.platform == "darwin":
        candidates = [
            Path("/usr/local/bin/obsidian"),
            Path("/Applications/Obsidian.app/Contents/MacOS/obsidian-cli"),
        ]
    else:
        candidates = [Path.home() / ".local" / "bin" / "obsidian"]
    for path in candidates:
        if path.is_file():
            return str(path)
    return None


def _arg(key: str, value: Any) -> str:
    if isinstance(value, bool):
        value = "true" if value else "false"
    return f"{key}={value}"


def run_cli(
    command: str,
    *,
    vault_name: str = "",
    vault_root: Optional[Path] = None,
    params: Optional[Dict[str, Any]] = None,
    flags: Iterable[str] = (),
    timeout: float = CLI_TIMEOUT,
) -> Dict[str, Any]:
    """Run one CLI command. {ok, result: output text} or {error}."""
    cli = find_cli()
    if not cli:
        return {"error": ENABLE_CLI_HELP, "details": {"cli": "not found"}}
    args: List[str] = [cli]
    if vault_name:
        args.append(_arg("vault", vault_name))
    args.append(command)
    for key, value in (params or {}).items():
        if value is None or value == "":
            continue
        args.append(_arg(key, value))
    args.extend(flags)
    kwargs: Dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=str(vault_root) if vault_root and vault_root.is_dir() else None,
            stdin=subprocess.DEVNULL,
            **kwargs,
        )
    except subprocess.TimeoutExpired:
        return {
            "error": (
                f"Obsidian did not answer within {int(timeout)} seconds. If a "
                "dialog is open in Obsidian (for example asking whether to "
                "update links), answer it and try again."
            )
        }
    except OSError as exc:
        return {"error": f"Could not run the Obsidian CLI: {exc}"}
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if out.startswith("Error:"):
        return {
            "error": f"Obsidian: {out[6:].strip()}",
            "details": {"command": command},
        }
    if proc.returncode != 0 or (not out and err):
        message = err or out or f"exit code {proc.returncode}"
        return {
            "error": (
                f"The Obsidian CLI failed: {message}. Make sure the Obsidian "
                "app can start on this computer."
            ),
            "details": {"command": command, "exit_code": proc.returncode},
        }
    return {"ok": True, "result": out}


def open_uri(uri: str) -> Optional[str]:
    """Hand an obsidian:// link to the OS. Returns an error or None."""
    try:
        if sys.platform == "win32":
            os.startfile(uri)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", uri])
        else:
            subprocess.Popen(
                ["xdg-open", uri],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except (OSError, FileNotFoundError) as exc:
        return (
            f"Could not open Obsidian ({exc}). Obsidian needs to be installed on "
            "the computer CraftBot runs on."
        )
    return None


def open_note_uri(absolute_path: str, pane: str = "") -> str:
    uri = f"obsidian://open?path={quote(absolute_path, safe='')}"
    if pane in ("tab", "split", "window"):
        uri += f"&paneType={pane}"
    return uri
