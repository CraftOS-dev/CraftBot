"""Reads an agent of another app.

OpenClaw and Hermes have a persona, memory and schedules of their own; a coding
agent keeps the user's instructions, skills and tools in files (a ``Layout``,
harnesses.py); a folder with an agent's files is a copy of one. The other app
is only read. Files that hold keys, logins or chats are never
opened; of a settings file only the named fields are used; and a line that
looks like it holds a secret is left out and counted.
"""

from __future__ import annotations

import fnmatch
import json
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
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

SKIPPED_FOLDERS = {".git", "node_modules", "__pycache__", ".venv", "venv"}

# Never opened and never copied, whatever folder they are in.
PRIVATE_FILE = re.compile(
    r"^\.env|secret|token|credential|password|^auth|^id_(rsa|ed25519)"
    r"|\.(pem|key|p12|pfx|kdbx|sqlite3?|db)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Layout:
    """Where an app keeps an agent's parts, from its folder. ``../`` is beside
    it and ``~/`` in the user's home."""

    #: Patterns of files with what the user told every agent of the app.
    instructions: Tuple[str, ...] = ()
    #: Patterns of files with what the agent wrote down.
    memory: Tuple[str, ...] = ()
    #: Each of those files is one memory, and MEMORY.md is their index.
    one_per_file: bool = False
    skills: Tuple[str, ...] = ("skills",)
    #: Settings files with MCP servers, and the way to them in the file.
    servers: Tuple[Tuple[str, Tuple[str, ...]], ...] = ()
    #: Schedules in a form that is not documented: only their names are read.
    automations: str = ""


@dataclass(frozen=True)
class FoundAgent:
    app: str
    name: str
    path: str  # its own folder; identifies it
    root: str  # the app's folder; with a layout: the user's home, or the copy
    agent_id: str = "main"
    is_default: bool = True  # jobs without an agent are this one's
    layout: Optional[Layout] = None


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
    # ``about`` is what the user told the agent, not what it learned.
    about_is_instructions: bool = False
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


def _toml(text: str) -> Any:
    try:
        import tomllib
    except ImportError:  # Python 3.10
        import tomli as tomllib
    return tomllib.loads(text)


def _settings(path: Path) -> Dict[str, Any]:
    """An app's settings file. Callers take single fields out of it."""
    import yaml

    text = _raw(path)
    if not text.strip():
        return {}
    try:
        if path.suffix == ".toml":
            data = _toml(text)
        elif path.suffix in (".json", ".jsonc"):
            try:
                data = json.loads(text)
            except ValueError:
                data = _loose_json(text)
        else:
            data = yaml.safe_load(text)
    except (yaml.YAMLError, ValueError, RecursionError, ImportError):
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


def agents_of_openclaw(root: Path, home: Path) -> List[FoundAgent]:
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


def is_openclaw(root: Path) -> bool:
    return (root / "openclaw.json").is_file() or (root / "workspace").is_dir()


def is_hermes(folder: Path) -> bool:
    return (folder / "config.yaml").is_file() or (
        (folder / "SOUL.md").is_file() and (folder / "memories").is_dir()
    )


def agents_of_hermes(root: Path) -> List[FoundAgent]:
    profiles = [(root, "Hermes")]
    profiles += [(path, _title(path.name)) for path in _folders(root / "profiles")]
    return [
        FoundAgent(HERMES, name, str(path), str(path))
        for path, name in profiles[:_MAX_AGENTS]
        if is_hermes(path)
    ]


def openclaw_agents(home: Path, env: Mapping[str, str]) -> List[FoundAgent]:
    # It had other names before; the first folder that exists is in use.
    named = [Path(env["OPENCLAW_STATE_DIR"])] if env.get("OPENCLAW_STATE_DIR") else []
    named += [home / name for name in (".openclaw", ".clawdbot", ".moltbot")]
    roots = [path for path in named if path.is_dir()][:1]
    roots += sorted(path for path in home.glob(".openclaw-*") if path.is_dir())
    return [agent for root in roots for agent in agents_of_openclaw(root, home)]


def hermes_agents(
    home: Path, env: Mapping[str, str], platform: str
) -> List[FoundAgent]:
    roots = []
    if env.get("HERMES_HOME"):
        path = Path(env["HERMES_HOME"])
        roots.append(path.parent.parent if path.parent.name == "profiles" else path)
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        roots.append((Path(local) if local else home / "AppData/Local") / "hermes")
    roots.append(home / ".hermes")
    return [agent for root in roots for agent in agents_of_hermes(root)]


def content_is_loose(folder: Path) -> bool:
    """A folder of notes: none of the files that an agent's folder has."""
    names = ("SOUL.md", "IDENTITY.md", "USER.md", "MEMORY.md", "memory", "skills")
    return not any((folder / name).exists() for name in names)


def inner_folder(path: Path) -> Optional[Path]:
    """The one folder that ``path`` holds: an archive unpacked into a folder of
    its own."""
    try:
        entries = list(path.iterdir())
    except OSError:
        return None
    return entries[0] if len(entries) == 1 and entries[0].is_dir() else None


def is_copy(folder: Path) -> bool:
    """Whether an agent wrote itself down here, in the files of the format."""
    return any((folder / name).is_file() for name in _COPY_FILES)


def copy_in(path: Path, app: str) -> FoundAgent:
    """A folder with an agent's own files: the copy one made of itself."""
    name = _identity_name(path)
    if not name:
        named = re.sub(r"[-_ ]export$", "", path.name, flags=re.IGNORECASE)
        name = _title(named) if app == FOLDER else app
    return FoundAgent(app, name, str(path), str(path))


# ── Files of an upload ──────────────────────────────────────────────────

_COPY_FILES = ("SOUL.md", "IDENTITY.md", "USER.md", "MEMORY.md")
_READ_NAMES = {name.lower() for name in _COPY_FILES} | {"openclaw.json"}
_READ_NAMES |= {"config.yaml", "mcp.json"}


def is_read(path: str, layouts: Iterable[Layout] = ()) -> bool:
    """Whether an import reads this file of an agent's folder; ``path`` is
    relative, with slashes."""
    parts = PurePosixPath(path).parts
    folders, name = {part.lower() for part in parts[:-1]}, parts[-1]
    if folders & SKIPPED_FOLDERS:
        return False
    if parts[-2:-1] == ("state",) and re.fullmatch(r"openclaw\.sqlite(-wal)?", name):
        return True
    if PRIVATE_FILE.search(name):
        return False
    if "skills" in folders or name.lower() in _READ_NAMES:
        return True
    if parts[-2:] == ("cron", "jobs.json"):
        return True
    if name.lower().endswith(".md") and (
        folders & {"memory", "memories"} or len(parts) <= 2
    ):
        return True
    for layout in layouts:
        files = [*layout.instructions, *layout.memory]
        files += [file for file, _keys in layout.servers]
        for pattern in files:
            # The folder's own name can come first.
            tail = pattern.removeprefix("../").removeprefix("~/")
            for start in range(min(2, len(parts))):
                if fnmatch.fnmatch("/".join(parts[start:]), tail):
                    return True
    return False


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
        jobs = _database_jobs(root) if is_openclaw(root) else []
        jobs = jobs or _file_jobs(root / "cron" / "jobs.json")
    except (OSError, ValueError, sqlite3.Error) as exc:
        logger.warning(f"[AGENT IMPORT] Schedules not read: {type(exc).__name__}")
        content.schedules_unread = True
        return
    for job in jobs:
        owner = job.get("agentId")
        if is_openclaw(root) and (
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

    def first(server: Dict[str, Any], *names: str) -> Any:
        """A field that each app calls by another name."""
        return next((server[name] for name in names if server.get(name)), None)

    known = {tool.name for tool in content.tools}
    for name, server in servers.items():
        if not isinstance(server, dict) or str(name) in known:
            continue
        server = {**server, **_part(server, "transport")}
        url = first(server, "url", "httpUrl", "serverUrl", "uri")
        command = first(server, "command", "cmd")
        args = [str(arg) for arg in server.get("args") or []]
        if isinstance(command, list):  # the arguments with it
            command, args = command[0], [str(arg) for arg in command[1:]] + args
        command_line = " ".join([str(command or ""), *args])
        if (url and redact_url(url).rstrip("/") != str(url).rstrip("/")) or (
            redact_secrets(command_line) != command_line
        ):
            content.other_tools.append(str(name))
            continue
        if not url and not command:
            continue
        kind = server.get("transport")
        transport = str(kind if isinstance(kind, str) else server.get("type") or "")
        entry: Dict[str, Any] = {
            "name": str(name),
            "transport": ("sse" if transport == "sse" else "http") if url else "stdio",
            "env": {
                str(key): "x"
                for key in first(server, "env", "environment", "envs", "env_keys") or ()
            },
        }
        if url:
            entry["url"] = str(url)
            entry["headers"] = {
                str(key): str(value)
                for key, value in (
                    _part(server, "headers") or _part(server, "http_headers")
                ).items()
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


def _read_layout(agent: FoundAgent, layout: Layout, content: AgentContent) -> None:
    """An app that keeps what an agent knows in files of its own."""
    folder, home = Path(agent.path), Path(agent.root)

    def places(*patterns: str) -> List[Path]:
        """Their files on this computer, or in a copy of the folder, where what
        was beside it lies in it."""
        found: List[Path] = []
        for pattern in patterns:
            if pattern.startswith("~/"):
                found += sorted(home.glob(pattern[2:]))
            elif pattern.startswith("../"):
                found += [folder.parent / pattern[3:], folder / pattern[3:]]
            else:
                found += sorted(folder.glob(pattern))
        return [path for path in dict.fromkeys(found) if path.exists()]

    def read(path: Path) -> str:
        text, secrets = _without_secrets(_raw(path))
        content.secret_lines += secrets
        return text

    files = places(*layout.instructions)
    if any(path.name == "AGENTS.override.md" for path in files):
        files = [path for path in files if path.name != "AGENTS.md"]
    parts = (_document(read(path)) for path in files)
    content.about = "\n\n".join(part for part in parts if part)[:_MAX_TEXT_CHARS]
    content.about_is_instructions = True

    files = places(*layout.memory)
    for path in files:
        if not layout.one_per_file:
            content.memory += _notes(read(path))
        elif path.name != "MEMORY.md" or not any(
            other.parent == path.parent for other in files if other != path
        ):
            text = re.sub(r"\A---\n.*?\n---\n", "", read(path), flags=re.DOTALL)
            if text := re.sub(r"\s+", " ", text).strip():
                content.memory.append(text[:_NOTE_CHARS])

    content.skills, _ = _skills(places(*layout.skills), ())
    for file, keys in layout.servers:
        for path in places(file)[:1]:
            _read_tools(_part(_settings(path), *keys), content)
    for path in places(layout.automations) if layout.automations else ():
        settings = _settings(path)
        name = str(settings.get("name") or path.parent.name)
        content.other_schedules.append((name, "unclear"))


def read_agent(agent: FoundAgent, now: Optional[datetime] = None) -> AgentContent:
    """Read everything of an agent that can come over."""
    folder, root = Path(agent.path), Path(agent.root)
    content = AgentContent()

    def read(path: Path) -> str:
        text, secrets = _without_secrets(_raw(path))
        content.secret_lines += secrets
        return text

    if agent.layout is not None:
        _read_layout(agent, agent.layout, content)
        return content
    if agent.app == HERMES and is_hermes(folder):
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
        # A cloud agent's own export is a few files of memory, each with a
        # name of its own.
        for file in sorted(folder.glob("*.md")) if content_is_loose(folder) else ():
            content.memory += _notes(read(file))
        places = [folder / "skills", folder / ".agents" / "skills"]
        if (folder / "mcp.json").is_file():
            _read_tools(_part(_settings(folder / "mcp.json"), "mcpServers"), content)
        if agent.app == OPENCLAW and is_openclaw(root):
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
