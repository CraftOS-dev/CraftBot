"""Shows what an import would bring, and brings what the user chose.

The persona and what the agent knows about the user become a section of their
own in SOUL.md and USER.md. Memory goes through CraftBot's own memory
processing. Skills are installed like any other, with the security scan.
Schedules and tools arrive switched off, so that two agents never do the same
job, and nothing runs that the user did not turn on.

A small record keeps what was brought from each agent, so a second import
brings only what is new.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple

from app.agent_import import harnesses, sources
from app.agent_import.sources import AgentContent, FoundAgent, Schedule
from app.agent_import.uploads import TooLarge, Uploads
from app.i18n import tui
from app.logger import logger

#: Queues notes for memory processing: (day or None, text) pairs. False when
#: memory is off.
Remember = Callable[[List[Tuple[Optional[str], str]]], bool]

# Files that get a section, by the part of the agent it holds.
_FILES = {"persona": "SOUL.md", "about": "USER.md"}
_PERSONA_NOTE = (
    "The user brought this personality over from their previous agent. Where "
    "it differs from the text above it, follow this section."
)


_MAX_DOCUMENT_BYTES = 20 * 1024 * 1024


class ImportRefused(ValueError):
    """The import cannot go on; the message is for the user."""


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


@dataclass
class Choice:
    """What the user kept ticked."""

    persona: bool = False
    about: bool = False
    name: bool = False
    memory: bool = False
    notes: bool = False
    skills: List[str] = field(default_factory=list)
    schedules: List[str] = field(default_factory=list)
    tools: List[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Any) -> "Choice":
        data = data if isinstance(data, dict) else {}
        flags = ("persona", "about", "name", "memory", "notes")
        lists = ("skills", "schedules", "tools")
        return cls(
            **{name: data.get(name) is True for name in flags},
            **{
                name: [str(item) for item in data[name]]
                for name in lists
                if isinstance(data.get(name), list)
            },
        )


class AgentImport:
    """Every method blocks on the disk: call them in a thread."""

    def __init__(
        self,
        *,
        files: Path,
        record: Path,
        remember: Remember,
        proactive_manager: Any,
        memory_enabled: Callable[[], bool],
        find: Callable[[], List[FoundAgent]] = harnesses.find_agents,
    ) -> None:
        self._files = files
        self._record_path = record
        self.uploads = Uploads(record.parent / "agent_import_files")
        self._remember = remember
        self._manager = proactive_manager
        self._memory_enabled = memory_enabled
        self._find = find
        # One at a time: two windows may ask at once.
        self._lock = threading.Lock()
        self._known: Dict[str, FoundAgent] = {}
        self._shown: Set[Tuple[Path, float]] = set()

    # ── What was imported before ────────────────────────────────────────

    def _load(self) -> Dict[str, Any]:
        try:
            data = json.loads(self._record_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, record: Mapping[str, Any]) -> None:
        self._record_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._record_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, indent=2), encoding="utf-8")
        temporary.replace(self._record_path)

    def forget_memory(self) -> None:
        """The user reset CraftBot's memory: an import may bring it again."""
        with self._lock:
            record = self._load()
            for entry in record.get("agents", {}).values():
                entry["notes"] = []
            if record:
                self._save(record)

    def first_offer(self) -> List[FoundAgent]:
        """The agents to tell the user about, once per installation: [] when
        there is none, or when they were told or imported one already."""
        with self._lock:
            record = self._load()
            if record.get("offered") or record.get("agents"):
                return []
            found = self._find()
            if found:
                self._save({**record, "offered": True})
            return found

    # ── Choosing ────────────────────────────────────────────────────────

    def _listed(self, found: List[FoundAgent]) -> List[Dict[str, Any]]:
        imported = self._load().get("agents", {})
        self._known.update({agent.path: agent for agent in found})
        return [
            {
                "app": agent.app,
                "name": agent.name,
                "path": agent.path,
                "importedAt": imported.get(agent.path, {}).get("at"),
            }
            for agent in found
        ]

    def find(self) -> List[Dict[str, Any]]:
        """Where an agent can come from, each with what is on this computer."""
        found = self._find()
        return [
            {
                "id": source.id,
                "name": source.name,
                "cloud": source.cloud,
                "url": source.url or None,
                "request": source.request,
                "agents": self._listed([a for a in found if a.app == source.name]),
            }
            for source in harnesses.SOURCES
        ]

    def look(self, source_id: str) -> List[Dict[str, Any]]:
        """The file that the agent of ``source_id`` wrote, when it has arrived
        in the user's Downloads folder. Once: a user who goes back wants
        something else, and one who imported it is done with it."""
        file = harnesses.newest_export(source_id)
        if file is None:
            return []
        changed = file.stat().st_mtime
        if (file, changed) in self._shown:
            return []
        try:
            found = self.take_file(source_id, file)
        except ImportRefused:
            return []  # still being written, or not what it is called
        self._shown.add((file, changed))
        return [agent for agent in found if (agent["importedAt"] or 0) < changed]

    def close(self) -> None:
        """The window is closed."""
        self.uploads.clear()
        self._shown.clear()

    def _in(self, source_id: str, folder: Path) -> List[Dict[str, Any]]:
        found = harnesses.agents_in(source_id, folder)
        if not found:
            raise ImportRefused(tui("agent_import_folder_empty"))
        return self._listed(found)

    def take_file(
        self, source_id: str, file: Path, name: str = ""
    ) -> List[Dict[str, Any]]:
        """The agents in one file: an archive of a folder, or what an agent
        wrote about itself."""
        folder = self.uploads.folder(name or file.stem)
        try:
            if zipfile.is_zipfile(file):
                self.uploads.unzip(file, folder)
            elif file.stat().st_size <= _MAX_DOCUMENT_BYTES:
                text = file.read_text(encoding="utf-8-sig", errors="replace")
                self.uploads.document(text, folder)
        except TooLarge:
            raise ImportRefused(tui("agent_import_too_large")) from None
        except (OSError, zipfile.BadZipFile) as exc:
            logger.warning(f"[AGENT IMPORT] {file.name} not read: {exc}")
        return self._in(source_id, folder)

    def take_path(self, source_id: str, path: str) -> List[Dict[str, Any]]:
        """The agents in a folder or a file on this computer."""
        place = Path(path.strip().strip("\"'")).expanduser()
        if place.is_file():
            return self.take_file(source_id, place)
        return self._in(source_id, place)

    def _agent(self, path: str) -> FoundAgent:
        agent = self._known.get(path)
        if agent is None or not Path(agent.path).is_dir():
            raise ImportRefused(tui("agent_import_gone"))
        return agent

    def _title(self, agent: FoundAgent) -> str:
        source = agent.name if agent.app == sources.FOLDER else agent.app
        name = "" if source == agent.name else f" ({agent.name})"
        return f"Imported from {source}{name}"

    def _section_state(
        self, part: str, agent: FoundAgent, text: str, before: Mapping[str, Any]
    ) -> str:
        """ "none", "new", "same", "changed" (there is something newer) or
        "edited" (the user changed the section here since)."""
        if not text:
            return "none"
        current = _section(self._files / _FILES[part], self._title(agent))
        if current is None:
            return "new"
        known = before.get(part) or {}
        if known.get("written") != _hash(current):
            return "edited"
        return "same" if known.get("source") == _hash(text) else "changed"

    def plan(self, path: str) -> Dict[str, Any]:
        """What of an agent would come over, is here already, or stays."""
        agent = self._agent(path)
        content = sources.read_agent(agent)
        before = self._load().get("agents", {}).get(agent.path, {})
        known_notes = set(before.get("notes") or [])
        installed, servers = _installed_skills(), _server_names()
        is_here = self._is_here(before)
        return {
            "app": agent.app,
            "name": agent.name,
            "named": agent.name != agent.app,
            "path": agent.path,
            "persona": self._section_state("persona", agent, content.persona, before),
            "about": self._section_state("about", agent, content.about, before),
            "instructions": content.about_is_instructions,
            "memoryEnabled": self._memory_enabled(),
            "memory": _new_and_known(content.memory, known_notes),
            "notes": _new_and_known([note for _d, note in content.notes], known_notes),
            "skills": [
                {"id": name, "name": name, "known": name in installed}
                for name in map(_skill_name, content.skills)
            ],
            "schedules": [
                {
                    "id": _job_id(job),
                    "name": job.name,
                    "slots": job.slots,
                    "enabled": job.enabled,
                    "known": all(map(is_here, _job_keys(job))),
                }
                for job in content.schedules
            ],
            "tools": [
                {
                    "id": tool.name,
                    "name": tool.name,
                    "needs": tool.needs,
                    "known": tool.name in servers,
                }
                for tool in content.tools
            ],
            "stays": {
                "schedules": [
                    {"name": name, "reason": reason}
                    for name, reason in content.other_schedules
                ],
                "schedulesUnread": content.schedules_unread,
                "tools": content.other_tools,
                "channels": content.channels,
                "bundledSkills": content.bundled_skills,
                "secretLines": content.secret_lines,
            },
        }

    # ── Importing ───────────────────────────────────────────────────────

    def _is_here(self, before: Mapping[str, Any]) -> Callable[[Tuple[str, str]], bool]:
        """Whether a recurring task (name and instruction) is here already. One
        that was brought before is, also when the agent words it anew."""
        jobs = self._manager.get_jobs(enabled_only=False)
        same = {(job.name, job.instruction) for job in jobs}
        names = {job.name for job in jobs}
        brought = before.get("schedules") or {}
        return lambda key: key in same or brought.get(key[0]) in names

    def apply(self, path: str, choice: Choice) -> Dict[str, Any]:
        """Bring the chosen parts over. A part that fails does not stop the
        others; the result names it."""
        with self._lock:
            agent = self._agent(path)
            content = sources.read_agent(agent)
            record = self._load()
            entry = record.setdefault("agents", {}).setdefault(agent.path, {})
            result: Dict[str, Any] = {"errors": []}

            def attempt(part: str, wanted: Any, work: Callable[[], Any]) -> None:
                if not wanted:
                    return
                try:
                    result[part] = work()
                except Exception as exc:
                    logger.warning(
                        f"[AGENT IMPORT] {part} failed: {exc}", exc_info=True
                    )
                    result["errors"].append(part)

            attempt(
                "persona",
                choice.persona and content.persona,
                lambda: self._write_section("persona", agent, content.persona, entry),
            )
            attempt(
                "about",
                choice.about and content.about,
                lambda: self._write_section("about", agent, content.about, entry),
            )
            notes: List[Tuple[Optional[str], str]] = []
            if choice.memory:
                notes += [(None, note) for note in content.memory]
            if choice.notes:
                notes += content.notes
            attempt("memory", notes, lambda: self._import_notes(agent, notes, entry))
            attempt(
                "skills",
                choice.skills,
                lambda: _import_skills(content, choice.skills, agent),
            )
            attempt(
                "schedules",
                choice.schedules,
                lambda: self._import_schedules(
                    agent, content.schedules, choice.schedules, entry
                ),
            )
            attempt("tools", choice.tools, lambda: _import_tools(content, choice.tools))
            if choice.name:
                result["name"] = agent.name
            entry.update(app=agent.app, name=agent.name, at=time.time())
            self._save(record)
            logger.info(f"[AGENT IMPORT] {agent.app}: {sorted(result)}")
            if self.uploads.holds(agent.path):
                self.uploads.clear()
            return result

    def _write_section(
        self, part: str, agent: FoundAgent, text: str, entry: Dict[str, Any]
    ) -> bool:
        path, title = self._files / _FILES[part], self._title(agent)
        body = f"{_PERSONA_NOTE}\n\n{text}" if part == "persona" else text
        _put_section(path, title, body)
        entry[part] = {
            "source": _hash(text),
            "written": _hash(_section(path, title) or ""),
        }
        return True

    def _import_notes(
        self,
        agent: FoundAgent,
        notes: List[Tuple[Optional[str], str]],
        entry: Dict[str, Any],
    ) -> int:
        known = list(entry.get("notes") or [])
        seen = set(known)
        new = []
        for day, note in notes:
            key = _hash(note)
            if key not in seen:
                seen.add(key)
                known.append(key)
                new.append((day, f"(From my previous agent {agent.name}) {note}"))
        if new and not self._remember(new):
            raise ImportRefused(tui("memory_disabled"))
        entry["notes"] = known
        return len(new)

    def _import_schedules(
        self,
        agent: FoundAgent,
        schedules: List[Schedule],
        chosen: List[str],
        entry: Dict[str, Any],
    ) -> Dict[str, List[Any]]:
        from app.ui_layer.settings.proactive_settings import add_cron_job

        is_here = self._is_here(entry)
        brought = entry.setdefault("schedules", {})
        names = {job.name for job in self._manager.get_jobs(enabled_only=False)}
        added, failed = [], []
        for job in schedules:
            if _job_id(job) not in chosen:
                continue
            for slot, key in zip(job.slots, _job_keys(job)):
                if is_here(key):
                    continue
                # Another task has this name: both stay, told apart by the agent.
                name = f"{key[0]} ({agent.name})" if key[0] in names else key[0]
                result = add_cron_job(
                    self._manager,
                    name=name,
                    instruction=job.instruction,
                    enabled=False,
                    **slot,
                )
                if result["success"]:
                    added.append(name)
                    names.add(name)
                    brought[key[0]] = name
                else:
                    failed.append(_not_imported(name, result["error"]))
        return {"added": added, "failed": failed}


# ── Sections of the profile files ───────────────────────────────────────


def _pattern(title: str) -> "re.Pattern[str]":
    return re.compile(
        rf"^## {re.escape(title)}[ \t]*\n(.*?)(?=^#{{1,2}} |\Z)",
        re.MULTILINE | re.DOTALL,
    )


def _section(path: Path, title: str) -> Optional[str]:
    """The text of a section, or None when the file has no such section."""
    try:
        match = _pattern(title).search(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    return match.group(1).strip() if match else None


def _put_section(path: Path, title: str, text: str) -> None:
    """Write a section; one with the same title is replaced, the rest of the
    file stays."""
    from app.security.memory_guard import record_owner_write

    # The section ends at the next heading of its level, so its own headings
    # go below that.
    text = re.sub(r"^(#+)(?= )", r"##\1", text, flags=re.MULTILINE)
    text = re.sub(r"^#{7,}(?= )", "######", text, flags=re.MULTILINE)
    section = f"## {title}\n\n{text.strip()}\n"
    try:
        current = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = ""
    pattern = _pattern(title)
    if pattern.search(current):
        updated = pattern.sub(lambda _match: section + "\n", current, count=1)
    else:
        updated = f"{current.rstrip()}\n\n{section}".lstrip()
    path.write_text(updated.rstrip() + "\n", encoding="utf-8")
    record_owner_write(path, whole_file=False)


# ── Skills, schedules and tools ─────────────────────────────────────────


def _not_imported(name: str, reason: Any) -> str:
    """The user reads the name; the reason is for the log."""
    logger.warning(f"[AGENT IMPORT] {name} was not imported: {reason}")
    return name


def _new_and_known(notes: List[str], known: set) -> Dict[str, int]:
    keys = {_hash(note) for note in notes}
    return {"new": len(keys - known), "known": len(keys & known)}


def _installed_skills() -> set:
    from app.ui_layer.settings import skill_settings

    try:
        return {path.name for path in skill_settings.SKILLS_DIR.iterdir()}
    except OSError:
        return set()


def _server_names() -> set:
    from app.ui_layer.settings.mcp_settings import load_mcp_config

    return {server.name for server in load_mcp_config().mcp_servers}


def _job_id(job: Schedule) -> str:
    return _hash(json.dumps([job.name, job.instruction, job.slots]))


def _job_keys(job: Schedule) -> List[Tuple[str, str]]:
    """Name and instruction of the recurring tasks a schedule becomes."""
    if len(job.slots) == 1:
        return [(job.name, job.instruction)]
    details = (
        " ".join(filter(None, ((slot["day"] or "").capitalize(), slot["time"])))
        for slot in job.slots
    )
    return [(f"{job.name} ({detail})", job.instruction) for detail in details]


def _skill_name(folder: Path) -> str:
    """A skill's name as CraftBot writes them: "My_Skill" is "my-skill"."""
    from app.ui_layer.settings.skill_settings import _parse_skill_name_from_file

    name = _parse_skill_name_from_file(folder / "SKILL.md") or folder.name
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or folder.name


def _copy_skill(source: Path, target: Path) -> None:
    """A skill folder without key files, links and dependencies."""

    def left_out(folder: str, names: List[str]) -> List[str]:
        return [
            name
            for name in names
            if name in sources.SKIPPED_FOLDERS
            or sources.PRIVATE_FILE.search(name)
            or (Path(folder) / name).is_symlink()
        ]

    shutil.copytree(source, target, ignore=left_out)
    text = (target / "SKILL.md").read_text(encoding="utf-8-sig", errors="replace")
    text = re.sub(
        r"\A(---\n(?:.*\n)*?name:)[^\n]*", rf"\1 {target.name}", text, count=1
    )
    (target / "SKILL.md").write_text(text, encoding="utf-8")


def _import_skills(
    content: AgentContent, chosen: List[str], agent: FoundAgent
) -> Dict[str, List[Any]]:
    from app.ui_layer.settings.skill_settings import install_skill_from_path

    added, failed = [], []
    with tempfile.TemporaryDirectory(prefix="craftbot-import-") as folder:
        for source in content.skills:
            name = _skill_name(source)
            if name not in chosen:
                continue
            copy = Path(folder) / name
            try:
                _copy_skill(source, copy)
                done, message = install_skill_from_path(
                    str(copy), reload=False, origin=f"{agent.app}: {source}"
                )
            except (OSError, shutil.Error) as exc:
                done, message = False, str(exc)
            if done:
                added.append(name)
            else:
                failed.append(_not_imported(name, message))
    return {"added": added, "failed": failed}


def _import_tools(content: AgentContent, chosen: List[str]) -> Dict[str, List[Any]]:
    from app.ui_layer.settings.mcp_settings import add_mcp_server

    added, failed = [], []
    for tool in content.tools:
        if tool.name not in chosen:
            continue
        done, message = add_mcp_server(**tool.entry, enabled=False)
        if done:
            added.append({"name": tool.name, "needs": tool.needs})
        else:
            failed.append(_not_imported(tool.name, message))
    return {"added": added, "failed": failed}
