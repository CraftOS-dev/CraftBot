"""The agents a user can come from: where each one is, and what to ask it.

An agent with files on this computer is read there. One in its maker's cloud,
or on another computer, writes itself down when the user sends it a request
(exports.py). The request uses the words of that agent's own app, because an
agent finds "Routines" when they are called that, and not "schedules".

The id of a source is also the name of its logo in the interface
(frontend/src/components/agents/icons).
"""

from __future__ import annotations

import os
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Mapping, Optional, Tuple

from app.agent_import import exports, sources
from app.agent_import.sources import FoundAgent, Layout

_EXPORT_AGE_S = 24 * 3600


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    #: For the request: where the agent finds each of its parts.
    where: str
    #: Its folder in the user's home, by platform when it differs.
    folders: Tuple[str, ...] = ()
    windows: Tuple[str, ...] = ()
    mac: Tuple[str, ...] = ()
    #: The environment variable that moves the folder, and what is below it.
    variable: str = ""
    layout: Optional[Layout] = None
    #: In its maker's cloud, at this address.
    url: str = ""

    @property
    def cloud(self) -> bool:
        return bool(self.url)

    @property
    def request(self) -> str:
        return exports.request_for(self.id, self.where, self.cloud)

    def places(self, home: Path, env: Mapping[str, str], platform: str) -> List[Path]:
        variable, _, below = self.variable.partition("/")
        moved = env.get(variable) if variable else ""
        own = {"win32": self.windows, "darwin": self.mac}.get(platform) or self.folders
        known = {"%APPDATA%": env.get("APPDATA") or str(home / "AppData/Roaming")}
        found = [Path(moved) / below] if moved else []
        for folder in own:
            for name, value in known.items():
                folder = folder.replace(name, value)
            found.append(home / folder)  # an absolute one stays as it is
        return found


# Skills of every agent that follows the shared folder, which is most of them.
_SHARED_SKILLS = "~/.agents/skills"

# In the order they are shown. File locations as each app documents them.
SOURCES: Tuple[Source, ...] = (
    Source(
        "openclaw",
        "OpenClaw",
        "You are an OpenClaw agent. Your persona is in SOUL.md and IDENTITY.md, "
        "what you know about me in USER.md, your memory in MEMORY.md and memory/, "
        "all in your workspace. Your skills are in skills/. List your schedules "
        "with `openclaw cron list --json`, and your MCP servers from openclaw.json.",
    ),
    Source(
        "hermes",
        "Hermes",
        "You are a Hermes agent. Your persona is in SOUL.md, your memory in "
        "memories/MEMORY.md, what you know about me in memories/USER.md, and your "
        "skills in skills/, all in your Hermes home. List your schedules with "
        "`hermes cron list`, and your MCP servers from config.yaml.",
    ),
    Source(
        "chatgpt",
        "ChatGPT",
        "Take what you know about me from your Memory (the memory summary and my "
        "saved memories) and from my Custom Instructions; my chosen style and tone "
        "are your persona. List my skills and plugins, my Scheduled tasks, and the "
        "apps with a custom MCP address.",
        url="https://chatgpt.com/",
    ),
    Source(
        "claude",
        "Claude",
        "Write out your memories of me word for word, exactly as they are in your "
        "Memory, and my Instructions for Claude. List my Skills, my Scheduled tasks "
        "and my custom Connectors with their addresses.",
        url="https://claude.ai/",
    ),
    Source(
        "claude-code",
        "Claude Code",
        "You are Claude Code. My instructions are in ~/.claude/CLAUDE.md "
        "and ~/.claude/rules: put them in about_me, one rule per string. "
        "Your memory is in the memory folders under ~/.claude/projects, "
        "your skills in ~/.claude/skills, and your MCP servers in "
        "~/.claude.json. You have no persona and no name of your own.",
        folders=(".claude",),
        variable="CLAUDE_CONFIG_DIR",
        layout=Layout(
            instructions=("CLAUDE.md", "rules/**/*.md"),
            memory=("projects/*/memory/*.md",),
            one_per_file=True,
            servers=(
                ("../.claude.json", ("mcpServers",)),
                ("settings.json", ("mcpServers",)),
            ),
        ),
    ),
    Source(
        "codex",
        "Codex",
        "You are Codex. My instructions are in ~/.codex/AGENTS.md: put them"
        " in about_me, one rule per string. Your memory is in "
        "~/.codex/memories_v2 or ~/.codex/memories, your skills in "
        "~/.agents/skills and ~/.codex/skills, your automations in "
        "~/.codex/automations, and your MCP servers in "
        "~/.codex/config.toml. You have no persona and no name of your own.",
        folders=(".codex",),
        variable="CODEX_HOME",
        layout=Layout(
            instructions=("AGENTS.override.md", "AGENTS.md"),
            memory=("memories_v2/MEMORY.md", "memories/MEMORY.md"),
            skills=("skills", _SHARED_SKILLS),
            servers=(("config.toml", ("mcp_servers",)),),
            automations="automations/*/automation.toml",
        ),
    ),
    Source(
        "gemini",
        "Gemini",
        "Take what you know about me from your Memory summary and my Instructions "
        "for Gemini. List my Skills and my Gems, each with its full instructions, my "
        "Schedules, and my custom Connected Apps with their addresses.",
        url="https://gemini.google.com/app",
    ),
    Source(
        "grok-bot",
        "Grok Bot",
        "You are one of my Bots in Grok Bot. Your role, your lasting rules and how "
        "you speak are your persona. Write down everything you remember about me and "
        "about our work, your Skills, all of your Routines with their times (paused "
        "ones too), and the connected apps with an MCP address. Leave the Vault out.",
        url="https://grok.com/product/bot",
    ),
    Source(
        "manus",
        "Manus",
        "Take what you know about me from my knowledge base and my project "
        "instructions. List my Skills with their full SKILL.md, my Automations with "
        "their schedule, and my Custom MCP connectors with their addresses.",
        url="https://manus.im/app",
    ),
    Source(
        "cursor",
        "Cursor",
        "You are the agent of Cursor. My User Rules are in Cursor's "
        "settings and in ~/.cursor/rules: put them in about_me, one rule "
        "per string. Your skills are in ~/.cursor/skills and your MCP "
        "servers in ~/.cursor/mcp.json. You have no persona and no name of "
        "your own.",
        folders=(".cursor",),
        layout=Layout(
            instructions=("AGENTS.md", "rules/*.md", "rules/*.mdc"),
            skills=("skills", _SHARED_SKILLS),
            servers=(("mcp.json", ("mcpServers",)),),
        ),
    ),
    Source(
        "antigravity",
        "Antigravity",
        "You are the agent of Antigravity. My rules are in "
        "~/.gemini/AGENTS.md, ~/.gemini/GEMINI.md and "
        "~/.gemini/config/rules: put them in about_me, one rule per string."
        " Your skills are in ~/.gemini/config/skills, your scheduled "
        "sidecars in ~/.gemini/config/sidecars, and your MCP servers in "
        "~/.gemini/config/mcp_config.json. You have no persona and no name "
        "of your own.",
        folders=(".gemini/config",),
        layout=Layout(
            instructions=(
                "../AGENTS.md",
                "../GEMINI.md",
                "AGENTS.md",
                "GEMINI.md",
                "rules/*.md",
            ),
            skills=("skills", _SHARED_SKILLS),
            servers=(("mcp_config.json", ("mcpServers",)),),
        ),
    ),
    Source(
        "perplexity",
        "Perplexity",
        "Take what you know about me from your Memory and from my custom "
        "instructions under Personalization. List my Skills, my Automations with "
        "their times, and my custom remote Connectors with their addresses.",
        url="https://www.perplexity.ai/computer",
    ),
    Source(
        "kimi",
        "Kimi",
        "Take what you know about me from your Memory and from my Instructions for "
        "Kimi. List my Skills and plugins, my Scheduled tasks, and the plugins with "
        "an MCP address. If you are Kimi Claw, your Soul and Identity are your "
        "persona, and your Memory and User files hold what you know.",
        url="https://www.kimi.com/",
    ),
    Source(
        "opencode",
        "OpenCode",
        "You are OpenCode. My instructions are in "
        "~/.config/opencode/AGENTS.md: put them in about_me, one rule per "
        "string. Your skills are in ~/.config/opencode/skills and "
        "~/.agents/skills, and your MCP servers in "
        "~/.config/opencode/opencode.json. You have no persona and no name "
        "of your own.",
        folders=(".config/opencode",),
        variable="OPENCODE_CONFIG_DIR",
        layout=Layout(
            instructions=("AGENTS.md",),
            skills=("skills", "skill", _SHARED_SKILLS),
            servers=tuple(
                (name, keys)
                for name in ("opencode.jsonc", "opencode.json")
                for keys in (("mcp", "servers"), ("mcp",))
            ),
        ),
    ),
    Source(
        "copilot-cli",
        "GitHub Copilot",
        "You are GitHub Copilot. My instructions are in ~/.copilot/copilot-"
        "instructions.md and ~/.copilot/instructions: put them in about_me,"
        " one rule per string. Your skills are in ~/.copilot/skills and "
        "~/.agents/skills, and your MCP servers in ~/.copilot/mcp-"
        "config.json. You have no persona and no name of your own.",
        folders=(".copilot",),
        variable="COPILOT_HOME",
        layout=Layout(
            instructions=(
                "copilot-instructions.md",
                "instructions/**/*.instructions.md",
            ),
            skills=("skills", _SHARED_SKILLS),
            servers=(("mcp-config.json", ("mcpServers",)),),
        ),
    ),
    Source(
        "gemini-cli",
        "Gemini CLI",
        "You are Gemini CLI. My instructions and your memories are in "
        "~/.gemini/GEMINI.md: put them in about_me, one rule per string. "
        "Your skills are in ~/.gemini/skills and ~/.agents/skills, and your"
        " MCP servers in ~/.gemini/settings.json. You have no persona and "
        "no name of your own.",
        folders=(".gemini",),
        variable="GEMINI_CLI_HOME/.gemini",
        layout=Layout(
            instructions=("GEMINI.md",),
            memory=("tmp/*/memory/*.md",),
            one_per_file=True,
            skills=("skills", _SHARED_SKILLS),
            servers=(("settings.json", ("mcpServers",)),),
        ),
    ),
    Source(
        "goose",
        "Goose",
        "You are goose. My hints are in .goosehints and AGENTS.md in your "
        "config folder: put them in about_me, one rule per string. Your "
        "memories are in memory/ there, your skills in ~/.agents/skills, "
        "your scheduled recipes in `goose schedule list`, and your MCP "
        "extensions in config.yaml. You have no persona and no name of your"
        " own.",
        folders=(".config/goose",),
        windows=("%APPDATA%/Block/goose/config",),
        layout=Layout(
            instructions=(".goosehints", "AGENTS.md"),
            memory=("memory/*.txt",),
            skills=("skills", _SHARED_SKILLS),
            servers=(("config.yaml", ("extensions",)),),
        ),
    ),
    Source(
        "cline",
        "Cline",
        "You are Cline. My global rules are in ~/.cline/rules and "
        "~/Documents/Cline/Rules: put them in about_me, one rule per "
        "string. Your skills are in ~/.cline/skills and ~/.agents/skills, "
        "your scheduled tasks in ~/.cline/cron, and your MCP servers in "
        "cline_mcp_settings.json. You have no persona and no name of your "
        "own.",
        folders=(".cline",),
        variable="CLINE_DIR",
        layout=Layout(
            instructions=("rules/*.md", "~/Documents/Cline/Rules/*.md"),
            skills=("skills", _SHARED_SKILLS),
            servers=(("data/settings/cline_mcp_settings.json", ("mcpServers",)),),
        ),
    ),
    Source(
        "windsurf",
        "Windsurf",
        "You are the agent of Windsurf, now Devin Desktop. My global rules "
        "are in AGENTS.md of your config folder or in "
        "~/.codeium/windsurf/memories/global_rules.md: put them in "
        "about_me, one rule per string. Write down your saved memories too."
        " Your skills are in the skills folder there, and your MCP servers "
        "in mcp_config.json. You have no persona and no name of your own.",
        folders=(".config/devin", ".codeium/windsurf"),
        windows=("%APPDATA%/devin", ".codeium/windsurf"),
        layout=Layout(
            instructions=("AGENTS.md", "memories/global_rules.md"),
            skills=("skills", _SHARED_SKILLS),
            servers=(
                ("mcp_config.json", ("mcpServers",)),
                ("../mcp_config.json", ("mcpServers",)),
            ),
        ),
    ),
    Source(
        "kiro",
        "Kiro",
        "You are Kiro. My steering files are in ~/.kiro/steering: put them "
        "in about_me, one rule per string. Write down your memories. Your "
        "skills are in ~/.kiro/skills and ~/.agents/skills, your scheduled "
        "jobs in Kiro Crew, and your MCP servers in "
        "~/.kiro/settings/mcp.json. You have no persona and no name of your"
        " own.",
        folders=(".kiro",),
        variable="KIRO_HOME",
        layout=Layout(
            instructions=("steering/*.md",),
            memory=("crew/workspace/memory/*.md",),
            skills=("skills", _SHARED_SKILLS),
            servers=(("settings/mcp.json", ("mcpServers",)),),
        ),
    ),
    Source(
        "pi",
        "Pi",
        "You are pi. My instructions are in ~/.pi/agent/AGENTS.md and "
        "APPEND_SYSTEM.md: put them in about_me, one rule per string. Your "
        "skills are in ~/.pi/agent/skills and ~/.agents/skills, and your "
        "MCP servers in ~/.pi/agent/mcp.json. You have no persona and no "
        "name of your own.",
        folders=(".pi/agent",),
        variable="PI_CODING_AGENT_DIR",
        layout=Layout(
            instructions=(
                "AGENTS.override.md",
                "AGENTS.md",
                "CLAUDE.md",
                "APPEND_SYSTEM.md",
            ),
            skills=("skills", _SHARED_SKILLS),
            servers=(("mcp.json", ("mcpServers",)),),
        ),
    ),
    Source(
        "amp",
        "Amp",
        "You are Amp. My instructions are in ~/.config/amp/AGENTS.md and "
        "~/.config/AGENTS.md: put them in about_me, one rule per string. "
        "Your skills are in ~/.config/agents/skills and ~/.agents/skills, "
        "and your MCP servers under amp.mcpServers in "
        "~/.config/amp/settings.json. You have no persona and no name of "
        "your own.",
        folders=(".config/amp",),
        layout=Layout(
            instructions=("AGENTS.md", "../AGENTS.md"),
            skills=("skills", "~/.config/agents/skills", _SHARED_SKILLS),
            servers=(
                ("settings.json", ("amp.mcpServers",)),
                ("settings.jsonc", ("amp.mcpServers",)),
            ),
        ),
    ),
    Source(
        "kilo-code",
        "Kilo Code",
        "You are Kilo Code. My instructions are in ~/.config/kilo/AGENTS.md"
        " and ~/.kilocode/rules: put them in about_me, one rule per string."
        " Your skills are in ~/.kilo/skills and ~/.agents/skills, and your "
        "MCP servers in ~/.config/kilo/kilo.jsonc. You have no persona and "
        "no name of your own.",
        folders=(".config/kilo",),
        variable="KILO_CONFIG_DIR",
        layout=Layout(
            instructions=("AGENTS.md", "~/.kilocode/rules/*.md"),
            skills=("skills", "~/.kilo/skills", "~/.kilocode/skills", _SHARED_SKILLS),
            servers=tuple(
                (name, keys)
                for name in ("kilo.jsonc", "kilo.json")
                for keys in (("mcp", "servers"), ("mcp",))
            ),
        ),
    ),
    Source(
        "other",
        "",
        "Look in your instructions, your memory, your skills and your scheduled "
        "tasks, wherever you keep them.",
    ),
)

_BY_ID: Dict[str, Source] = {source.id: source for source in SOURCES}
_LAYOUTS: Tuple[Layout, ...] = tuple(s.layout for s in SOURCES if s.layout)


def is_read(path: str) -> bool:
    """Whether the import of any of them reads this file of a folder."""
    return sources.is_read(path, _LAYOUTS)


def _with_content(agents: List[FoundAgent]) -> List[FoundAgent]:
    return [agent for agent in agents if not sources.read_agent(agent).is_empty()]


def _files_agent(
    source: Source, folder: Path, home: Optional[Path] = None
) -> FoundAgent:
    """``home``: the folder is where the app has it, so what lies elsewhere in
    the user's home is its own too."""
    return FoundAgent(
        source.name,
        source.name,
        str(folder),
        str(home or folder),
        layout=source.layout,
    )


def _is_used(source: Source, folder: Path) -> bool:
    """Whether the app has something of its own, beside the shared skills."""
    assert source.layout is not None
    own = tuple(s for s in source.layout.skills if not s.startswith("~/"))
    alone = replace(source, layout=replace(source.layout, skills=own))
    return bool(_with_content([_files_agent(alone, folder)]))


def find_agents(
    home: Optional[Path] = None,
    env: Mapping[str, str] = os.environ,
    platform: str = sys.platform,
) -> List[FoundAgent]:
    """The agents of other apps on this computer that have something to bring."""
    home = home or Path.home()
    found = _with_content(
        [
            *sources.openclaw_agents(home, env),
            *sources.hermes_agents(home, env, platform),
        ]
    )
    for source in SOURCES:
        if source.layout is None:
            continue
        places = source.places(home, env, platform)
        folder = next((path for path in places if path.is_dir()), None)
        if folder is not None and _is_used(source, folder):
            found.append(_files_agent(source, folder, home))
    unique: Dict[str, FoundAgent] = {}
    for agent in found:
        unique.setdefault(os.path.normcase(agent.path), agent)
    return list(unique.values())


def agents_in(source_id: str, folder: Path) -> List[FoundAgent]:
    """The agents in a folder that came from the user: an app's own folder, or
    a copy of an agent. What it is shows in its files; ``source_id`` is where
    the user says it is from."""
    source = _BY_ID.get(source_id, _BY_ID["other"])
    for place in filter(None, (folder, sources.inner_folder(folder))):
        for read in _readers(source, place):
            if found := _with_content(read()):
                return found
    return []


def _readers(source: Source, folder: Path) -> Iterator[Callable[[], List[FoundAgent]]]:
    if sources.is_openclaw(folder):
        yield lambda: sources.agents_of_openclaw(folder, Path.home())
    if sources.is_hermes(folder):
        yield lambda: sources.agents_of_hermes(folder)
    if source.layout is not None and not sources.is_copy(folder):
        yield lambda: [_files_agent(source, folder)]
    # A copy keeps the name the user knows it by.
    yield lambda: [sources.copy_in(folder, source.name or sources.FOLDER)]


def newest_export(source_id: str, home: Optional[Path] = None) -> Optional[Path]:
    """The file the agent of ``source_id`` was asked for, when it came to the
    Downloads folder today."""
    if source_id not in _BY_ID:
        return None
    downloads = (home or Path.home()) / "Downloads"
    found = []
    try:
        for file in downloads.glob(f"{exports.file_name(source_id)}*"):
            if file.suffix.lower() in (".json", ".zip", ".md", ".txt"):
                found.append((file.stat().st_mtime, file))
    except OSError:
        return None
    if not found:
        return None
    changed, newest = max(found)
    return newest if time.time() - changed < _EXPORT_AGE_S else None
