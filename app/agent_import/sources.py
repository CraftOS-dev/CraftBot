"""Finds agents of other apps on this computer, and reads one.

Known are OpenClaw, Hermes, and a folder with the same files (an export). The
other app is only read. Files that hold keys, logins or chats are never
opened; of a settings file only the named fields are used; and a line that
looks like it holds a secret is left out and counted.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from app.agent_import.schedules import NotRecurring, Slot, job_slots
from app.logger import logger

OPENCLAW, HERMES, FOLDER = "OpenClaw", "Hermes", "folder"

_MAX_AGENTS = 24
_MAX_FILE_BYTES = 512 * 1024
# As much of a persona or user file as OpenClaw itself reads.
_MAX_TEXT_CHARS = 20_000
_MAX_NOTE_DAYS = 30  # daily notes, newest first
_MAX_SKILLS = 200
_MAX_JOBS = 200
_MAX_DATABASE_BYTES = 1024**3
# One note: long enough for a paragraph, short enough to be judged alone.
_NOTE_CHARS = 1500

# Never opened and never copied, whatever folder they are in.
PRIVATE_FILE = re.compile(
    r"^\.env|secret|token|credential|password|^auth|^id_(rsa|ed25519)"
    r"|\.(pem|key|p12|pfx|kdbx|sqlite3?|db)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FoundAgent:
    app: str
    name: str
    path: str  # its own folder; identifies it
    root: str  # the app's folder
    agent_id: str = "main"
    is_default: bool = True  # jobs without an agent are this one's


@dataclass
class Schedule:
    name: str
    instruction: str
    slots: List[Slot]
    enabled: bool = True


@dataclass
class Tool:
    """An MCP server, without the values of its keys."""

    name: str
    entry: Dict[str, Any]
    needs: List[str]


@dataclass
class AgentContent:
    persona: str = ""
    about: str = ""
    memory: List[str] = field(default_factory=list)
    # (day, note) from the daily notes.
    notes: List[Tuple[str, str]] = field(default_factory=list)
    skills: List[Path] = field(default_factory=list)
    schedules: List[Schedule] = field(default_factory=list)
    tools: List[Tool] = field(default_factory=list)
    # What stays behind.
    other_schedules: List[Tuple[str, str]] = field(default_factory=list)  # name, reason
    other_tools: List[str] = field(default_factory=list)
    channels: List[str] = field(default_factory=list)
    bundled_skills: int = 0
    secret_lines: int = 0
    schedules_unread: bool = False

    def is_empty(self) -> bool:
        return not (
            self.persona
            or self.about
            or self.memory
            or self.notes
            or self.skills
            or self.schedules
            or self.tools
        )


# ── Files ───────────────────────────────────────────────────────────────


def _folders(path: Path) -> List[Path]:
    try:
        return sorted(
            entry
            for entry in path.iterdir()
            if entry.is_dir() and not entry.name.startswith(".")
        )
    except OSError:
        return []


def _raw(path: Path) -> str:
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def _without_secrets(text: str) -> Tuple[str, int]:
    """``text`` without the lines that look like they hold a secret."""
    from app.security.output_redact import redact_secrets

    lines = redact_secrets(text).splitlines()
    kept = [line for line in lines if "[REDACTED" not in line]
    return "\n".join(kept).strip(), len(lines) - len(kept)


# Lines of OpenClaw's own templates: a field nobody filled in, and what the
# file says about itself.
_TEMPLATE_LINE = re.compile(
    r"^\s*[-*]\s*\**[^*:]+:\**[ \t]*(?:_?\([^)]*\)_?)?[ \t]*$"
    r"|^\s*_\([^)]*\)_\s*$"
    r"|^Stable preferences and profile facts, one directive per line\b"
    r"|^_?(?:Learn about the person you're helping|Fill this in during your first)\b"
    r"|^The more you know, the better you can help\b"
    r"|^_?This file is yours to evolve\b"
)


def _document(text: str) -> str:
    """A persona or user file without its front matter and without the lines
    of a template that nobody filled in; "" when only headings are left."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)
    lines = [line for line in text.splitlines() if not _TEMPLATE_LINE.match(line)]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    written = any(line.strip() and not line.startswith("#") for line in lines)
    return text[:_MAX_TEXT_CHARS] if written else ""


def _notes(text: str, separator: Optional[str] = None) -> List[str]:
    """A memory file as single notes: its bullets and paragraphs, each with
    the heading it stands under."""
    if separator is not None and separator in text:
        blocks = [("", block) for block in text.split(separator)]
    else:
        blocks, heading = [], ""
        for block in re.split(r"\n\s*\n|\n(?=[-*] )|\n(?=#)", text):
            match = re.match(r"#+\s*(.+)", block)
            if match:
                heading = match.group(1).strip()
                block = block[match.end() :]
            blocks.append((heading, block))
    notes = []
    for heading, block in blocks:
        block = re.sub(r"\s+", " ", re.sub(r"^\s*[-*]\s+", "", block)).strip()
        if not block or re.fullmatch(r"[-=_*\s]+|<!--.*-->", block):
            continue
        note = f"{heading}: {block}" if heading else block
        notes += [
            note[start : start + _NOTE_CHARS]
            for start in range(0, len(note), _NOTE_CHARS)
        ]
    return notes


# ── Settings files ──────────────────────────────────────────────────────


def _loose_json(text: str) -> Any:
    """JSON with comments, trailing commas and plain keys. Without the
    comments that is what YAML reads between braces."""
    import yaml

    strings = r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''
    text = re.sub(
        rf"({strings})|//[^\n]*|/\*.*?\*/|\t",
        lambda match: match.group(1) or " ",
        text,
        flags=re.DOTALL,
    )
    return yaml.safe_load(text)


def _settings(path: Path) -> Dict[str, Any]:
    """An app's settings file. Callers take single fields out of it."""
    import yaml

    text = _raw(path)
    if not text.strip():
        return {}
    try:
        if path.suffix == ".json":
            try:
                data = json.loads(text)
            except ValueError:
                data = _loose_json(text)
        else:
            data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError):
        # The message could quote a line of the file.
        logger.warning(f"[AGENT IMPORT] {path.name} could not be read")
        return {}
    return data if isinstance(data, dict) else {}


def _part(data: Any, *names: str) -> Dict[str, Any]:
    """A nested section, or {} where there is none."""
    for name in names:
        data = data.get(name) if isinstance(data, dict) else None
    return data if isinstance(data, dict) else {}


# ── Finding agents ──────────────────────────────────────────────────────


def _title(identifier: str) -> str:
    words = re.sub(r"[-_]+", " ", identifier).strip()
    return words[:1].upper() + words[1:] or identifier


def _identity_name(workspace: Path) -> str:
    """The name line of an IDENTITY.md ("- **Name:** Molty"), or ""."""
    match = re.search(
        r"^[ \t*-]*\**name\**[ \t]*:[ \t]*\**[ \t]*(.+?)[ \t]*$",
        _raw(workspace / "IDENTITY.md"),
        re.IGNORECASE | re.MULTILINE,
    )
    name = match.group(1).strip("*_ ") if match else ""
    return name if len(name) <= 80 and not name.startswith("(") else ""


def _openclaw_agents(root: Path, home: Path) -> List[FoundAgent]:
    settings = _part(_settings(root / "openclaw.json"), "agents")
    entries = dict(_part(settings, "entries"))
    listed = settings.get("list")
    for entry in listed if isinstance(listed, list) else []:  # the older shape
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            entries.setdefault(entry["id"], entry)
    ids = list(entries)
    ids += [path.name for path in _folders(root / "agents") if path.name not in ids]
    ids = ids or ["main"]

    def folder(value: Any) -> Optional[Path]:
        if not isinstance(value, str) or not value:
            return None
        return Path(re.sub(r"^~(?=$|[\\/])", lambda _m: str(home), value))

    shared = folder(_part(settings, "defaults").get("workspace"))
    default_id = "main" if "main" in ids else ids[0]
    found = []
    for agent_id in ids[:_MAX_AGENTS]:
        entry = entries.get(agent_id)
        entry = entry if isinstance(entry, dict) else {}
        places = [folder(entry.get("workspace"))]
        if agent_id == default_id:
            places += [shared, root / "workspace"]
        places += [
            shared / agent_id if shared else None,
            root / f"workspace-{agent_id}",
            root / "workspace" / agent_id,
        ]
        workspace = next((path for path in places if path and path.is_dir()), None)
        if workspace is None:
            continue
        named = entry.get("name") or _part(entry, "identity").get("name")
        name = named if isinstance(named, str) else ""
        found.append(
            FoundAgent(
                OPENCLAW,
                name or _identity_name(workspace) or _title(agent_id),
                str(workspace),
                str(root),
                agent_id,
                agent_id == default_id,
            )
        )
    return found


def _is_openclaw(root: Path) -> bool:
    return (root / "openclaw.json").is_file() or (root / "workspace").is_dir()


def _is_hermes(folder: Path) -> bool:
    return (folder / "config.yaml").is_file() or (
        (folder / "SOUL.md").is_file() and (folder / "memories").is_dir()
    )


def _hermes_agents(root: Path) -> List[FoundAgent]:
    profiles = [(root, "Hermes")]
    profiles += [(path, _title(path.name)) for path in _folders(root / "profiles")]
    return [
        FoundAgent(HERMES, name, str(path), str(path))
        for path, name in profiles[:_MAX_AGENTS]
        if _is_hermes(path)
    ]


def find_agents(
    home: Optional[Path] = None,
    env: Mapping[str, str] = os.environ,
    platform: str = sys.platform,
) -> List[FoundAgent]:
    """The agents of other apps on this computer."""
    home = home or Path.home()
    # OpenClaw had other names before; the first folder that exists is in use.
    named = [Path(env["OPENCLAW_STATE_DIR"])] if env.get("OPENCLAW_STATE_DIR") else []
    named += [home / name for name in (".openclaw", ".clawdbot", ".moltbot")]
    openclaw = [path for path in named if path.is_dir()][:1]
    openclaw += sorted(path for path in home.glob(".openclaw-*") if path.is_dir())

    hermes = []
    if env.get("HERMES_HOME"):
        path = Path(env["HERMES_HOME"])
        hermes.append(path.parent.parent if path.parent.name == "profiles" else path)
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        hermes.append((Path(local) if local else home / "AppData/Local") / "hermes")
    hermes.append(home / ".hermes")

    found: Dict[str, FoundAgent] = {}
    for root in openclaw:
        for agent in _openclaw_agents(root, home):
            found.setdefault(os.path.normcase(agent.path), agent)
    for root in hermes:
        for agent in _hermes_agents(root):
            found.setdefault(os.path.normcase(agent.path), agent)
    return list(found.values())


def agents_in(folder: str) -> List[FoundAgent]:
    """The agents in a folder the user names: an app's folder on another
    disk, or the copy an agent made of itself. [] when nothing can be read."""
    path = Path(folder.strip().strip('"')).expanduser()
    if not path.is_dir():
        return []
    if _is_openclaw(path):
        agents = _openclaw_agents(path, Path.home())
    elif _is_hermes(path):
        agents = _hermes_agents(path)
    else:
        inner = _folders(path)
        if len(inner) == 1 and not any(entry.is_file() for entry in path.iterdir()):
            path = inner[0]  # an archive unpacked into a folder of its own
        name = re.sub(r"[-_ ]export$", "", path.name, flags=re.IGNORECASE)
        agents = [
            FoundAgent(
                FOLDER, _identity_name(path) or _title(name), str(path), str(path)
            )
        ]
    return [agent for agent in agents if not read_agent(agent).is_empty()]


# ── Reading one ─────────────────────────────────────────────────────────


def _skills(folders: Iterable[Path], bundled: Iterable[str]) -> Tuple[List[Path], int]:
    """The skill folders in ``folders`` and in their category folders. Of two
    with one name the first counts. Returns them, and how many ``bundled``
    ones came with the app."""
    names, found, skipped = set(bundled), {}, 0
    for folder in folders:
        for path in _folders(folder):
            inner = [path] if (path / "SKILL.md").is_file() else _folders(path)
            for skill in inner:
                if not (skill / "SKILL.md").is_file():
                    continue
                if skill.name in names:
                    skipped += 1
                else:
                    found.setdefault(skill.name, skill)
    return list(found.values())[:_MAX_SKILLS], skipped


def _database_jobs(root: Path) -> List[Dict[str, Any]]:
    """OpenClaw's jobs from its state database, read in a private copy: the
    app may be writing, and nothing may change in its folder."""
    database = root / "state" / "openclaw.sqlite"
    if not database.is_file():
        return []
    log = database.with_name(database.name + "-wal")
    size = sum(path.stat().st_size for path in (database, log) if path.is_file())
    if size > _MAX_DATABASE_BYTES:
        raise OSError("the database is too large")
    with tempfile.TemporaryDirectory(prefix="craftbot-import-") as folder:
        copy = Path(folder) / "state.sqlite"
        shutil.copyfile(database, copy)
        if log.is_file():
            shutil.copyfile(log, copy.with_name(copy.name + "-wal"))
        with closing(sqlite3.connect(copy)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                "SELECT * FROM cron_jobs LIMIT ?", (_MAX_JOBS,)
            ).fetchall()
    jobs = []
    for row in rows:
        columns = dict(row)
        job = json.loads(columns.get("job_json") or "{}")
        if not isinstance(job, dict) or columns.get("declaration_key"):
            continue  # set up by the app or a plugin
        job.setdefault("name", columns.get("name"))
        job["enabled"] = bool(columns.get("enabled", 1))
        job["agentId"] = job.get("agentId") or columns.get("agent_id")
        jobs.append(job)
    return jobs


def _file_jobs(path: Path) -> List[Dict[str, Any]]:
    text = _raw(path)
    if not text.strip():
        return []
    data = json.loads(text)
    jobs = data.get("jobs") if isinstance(data, dict) else data
    jobs = jobs if isinstance(jobs, list) else []
    return [job for job in jobs if isinstance(job, dict)][:_MAX_JOBS]


def _read_schedules(agent: FoundAgent, content: AgentContent, now: datetime) -> None:
    root = Path(agent.root)
    try:
        jobs = _database_jobs(root) if agent.app == OPENCLAW else []
        jobs = jobs or _file_jobs(root / "cron" / "jobs.json")
    except (OSError, ValueError, sqlite3.Error) as exc:
        logger.warning(f"[AGENT IMPORT] Schedules not read: {type(exc).__name__}")
        content.schedules_unread = True
        return
    for job in jobs:
        owner = job.get("agentId")
        if agent.app == OPENCLAW and (
            owner != agent.agent_id if owner else not agent.is_default
        ):
            continue
        payload = _part(job, "payload")
        if payload.get("skipIfScratchEmpty"):
            continue  # OpenClaw's own check of its list
        texts = (job.get("prompt"), payload.get("message"), payload.get("text"))
        instruction = next((t for t in texts if isinstance(t, str) and t.strip()), "")
        instruction, secrets = _without_secrets(instruction)
        name = str(job.get("name") or instruction[:40] or "").strip()
        if not name:
            continue
        content.secret_lines += secrets
        try:
            if job.get("script") or job.get("no_agent") or not instruction:
                raise NotRecurring("script")
            slots = job_slots(job, now)
        except NotRecurring as exc:
            content.other_schedules.append((name, exc.reason))
            continue
        enabled = job.get("enabled") is not False and job.get("state") != "paused"
        content.schedules.append(Schedule(name, instruction, slots, enabled))


def _read_tools(servers: Dict[str, Any], content: AgentContent) -> None:
    """MCP servers with empty keys. One that has a key in its address or
    command stays: without it, it would be broken in a way nobody sees."""
    from agent_core.core.impl.mcp.config import redact_url
    from app.security.output_redact import redact_secrets
    from app.ui_layer.settings.profile_bundle import (
        _mcp_needs_config,
        _strip_mcp_secrets,
    )

    for name, server in servers.items():
        if not isinstance(server, dict):
            continue
        url, command = server.get("url"), server.get("command")
        args = [str(arg) for arg in server.get("args") or []]
        command_line = " ".join([str(command or ""), *args])
        if (url and redact_url(url).rstrip("/") != str(url).rstrip("/")) or (
            redact_secrets(command_line) != command_line
        ):
            content.other_tools.append(str(name))
            continue
        if not url and not command:
            continue
        transport = str(server.get("transport") or server.get("type") or "")
        entry: Dict[str, Any] = {
            "name": str(name),
            "transport": ("sse" if transport == "sse" else "http") if url else "stdio",
            "env": {str(key): "x" for key in _part(server, "env")},
        }
        if url:
            entry["url"] = str(url)
            entry["headers"] = {
                str(key): str(value) for key, value in _part(server, "headers").items()
            }
        else:
            entry.update(command=str(command), args=args)
        (clean,), _names = _strip_mcp_secrets([entry])
        needs = _mcp_needs_config(clean) or {}
        content.tools.append(
            Tool(
                str(name),
                clean,
                [*needs.get("env_keys", []), *needs.get("header_names", [])],
            )
        )


def read_agent(agent: FoundAgent, now: Optional[datetime] = None) -> AgentContent:
    """Read everything of an agent that can come over."""
    folder, root = Path(agent.path), Path(agent.root)
    content = AgentContent()

    def read(path: Path) -> str:
        text, secrets = _without_secrets(_raw(path))
        content.secret_lines += secrets
        return text

    if agent.app == HERMES:
        memories = folder / "memories"
        content.persona = _document(read(folder / "SOUL.md"))
        content.about = _document(read(memories / "USER.md").replace("\n§\n", "\n\n"))
        content.memory = _notes(read(memories / "MEMORY.md"), "\n§\n")
        manifest = _raw(folder / "skills" / ".bundled_manifest").splitlines()
        content.skills, content.bundled_skills = _skills(
            [folder / "skills"], [line.partition(":")[0].strip() for line in manifest]
        )
        _read_tools(_part(_settings(folder / "config.yaml"), "mcp_servers"), content)
    else:
        parts = (_document(read(folder / name)) for name in ("IDENTITY.md", "SOUL.md"))
        content.persona = "\n\n".join(part for part in parts if part)
        content.about = _document(read(folder / "USER.md"))
        content.memory = _notes(read(folder / "MEMORY.md"))
        days = sorted((folder / "memory").glob("????-??-??*.md"), reverse=True)
        for day in days[:_MAX_NOTE_DAYS]:
            content.notes += [(day.name[:10], note) for note in _notes(read(day))]
        places = [folder / "skills", folder / ".agents" / "skills"]
        if agent.app == OPENCLAW:
            settings = _settings(root / "openclaw.json")
            places.append(root / "skills")
            _read_tools(_part(settings, "mcp", "servers"), content)
            content.channels = [
                _title(name)
                for name, channel in _part(settings, "channels").items()
                if name != "defaults"
                and _part({"c": channel}, "c").get("enabled", True)
            ]
        content.skills, _ = _skills(places, ())
    _read_schedules(agent, content, now or datetime.now())
    return content
