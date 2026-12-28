"""Import from another agent: what is found and read, what stays behind, and
what a second import does."""

import io
import json
import os
import sqlite3
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent_import import AgentImport, ImportRefused, exports, harnesses, service
from app.agent_import.harnesses import SOURCES, agents_in, find_agents
from app.agent_import.schedules import NotRecurring, cron_slots, job_slots, to_local
from app.agent_import.service import Choice
from app.agent_import.sources import read_agent
from app.agent_import.uploads import TooLarge, Uploads
from app.proactive.manager import ProactiveManager

KEY = "sk-ant-api03-" + "a1B2c3D4" * 11
NOW = datetime(2026, 1, 5, 12)

# As OpenClaw writes it: comments, plain keys, trailing commas.
OPENCLAW_SETTINGS = """{
  // written by hand
  agents: {
    defaults: { workspace: "~/.openclaw/workspace", },
    entries: {
      main: {},
      sales: { workspace: "~/work/sales", identity: { name: 'Rex' } },
    },
  },
  channels: {
    defaults: {},
    telegram: { botToken: "123456:AAHsecretsecretsecretsecretsecretsec" },
    slack: { enabled: false },
  },
  mcp: { servers: {
    docs: { url: "https://mcp.example.com/mcp", transport: "streamable-http",
            headers: { Authorization: "Bearer abcdef0123456789abcdef" } },
    files: { command: "npx", args: ["-y", "files-server"], env: { FILES_KEY: "topsecret" } },
    keyed: { url: "https://mcp.example.com/mcp?key=abc" },
  } },
}
"""

JOBS_TABLE = """CREATE TABLE cron_jobs (
  store_key TEXT NOT NULL, job_id TEXT NOT NULL, declaration_key TEXT,
  owner_agent_id TEXT, name TEXT NOT NULL, enabled INTEGER NOT NULL,
  agent_id TEXT, payload_kind TEXT NOT NULL, job_json TEXT NOT NULL,
  updated_at INTEGER NOT NULL, PRIMARY KEY (store_key, job_id)) STRICT"""


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _skill(folder: Path, name: str) -> Path:
    text = f"---\nname: {name}\ndescription: Makes invoices for a client\n---\nSteps"
    return _write(folder / "SKILL.md", text)


def _job(name, schedule, **fields):
    payload = {"kind": "agentTurn", "message": f"do {name}"}
    return {"name": name, "schedule": schedule, "payload": payload, **fields}


def _database(path: Path, jobs) -> sqlite3.Connection:
    """OpenClaw's state database, still open and with the jobs only in its
    write-ahead log, as while the app runs."""
    path.parent.mkdir(parents=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(JOBS_TABLE)
    for index, job in enumerate(jobs):
        connection.execute(
            "INSERT INTO cron_jobs VALUES ('default', ?, ?, NULL, ?, ?, ?, ?, ?, 0)",
            (
                str(index),
                job.pop("declared", None),
                job["name"],
                int(job.pop("on", True)),
                job.pop("agent", None),
                job["payload"]["kind"],
                json.dumps(job),
            ),
        )
    connection.commit()
    return connection


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    root, work = home / ".openclaw", home / ".openclaw" / "workspace"
    _write(root / "openclaw.json", OPENCLAW_SETTINGS)
    _write(
        work / "IDENTITY.md",
        "# IDENTITY.md - Who Am I?\n\n- **Name:** Molty\n- **Creature:**\n- **Vibe:** calm\n",
    )
    _write(
        work / "SOUL.md",
        "---\nsummary: x\n---\n# Who I am\nI am careful.\n\n## Never\nGuess.\n\n"
        "This file is yours to evolve. If you change it, tell the user.\n",
    )
    _write(
        work / "USER.md", "# USER.md - User Model\n\n## Directives\nLives in Fukuoka."
    )
    _write(
        work / "MEMORY.md",
        f"# Work\n- Uses Linear\n- Key is {KEY}\n\n# Home\nHas a cat\nnamed Tofu.\n\n---\n",
    )
    _write(work / "memory" / "2026-01-02.md", "- met Ana")
    _write(work / "memory" / "2026-01-03.md", "- sent the report")
    _write(work / "memory" / "topics.md", "- no day")
    _skill(work / "skills" / "Invoice_Maker", "Invoice_Maker")
    _write(work / "skills" / "Invoice_Maker" / "make.py", "print(1)")
    _write(work / "skills" / "Invoice_Maker" / ".env", "TOKEN=x")
    _write(work / "skills" / "Invoice_Maker" / "client_secret.json", "{}")
    _write(work / "skills" / "notes" / "README.md", "no skill")
    _skill(root / "skills" / "shared", "shared")
    _write(home / "work" / "sales" / "SOUL.md", "I sell.")
    database = _database(
        root / "state" / "openclaw.sqlite",
        [
            _job("Brief", {"kind": "cron", "expr": "30 8 * * *"}),
            _job("Old", {"kind": "cron", "expr": "0 7 * * *"}, on=False),
            _job("Pipeline", {"kind": "cron", "expr": "0 9 * * *"}, agent="sales"),
            _job("Often", {"kind": "every", "everyMs": 300_000}),
            _job("Later", {"kind": "at", "at": "2027-01-01T00:00:00Z"}),
            _job("Build", {"kind": "on-exit", "command": "make"}),
            _job(
                "Plugin", {"kind": "cron", "expr": "0 1 * * *"}, declared="dreaming:x"
            ),
            {
                "name": "Proactive check (main)",
                "schedule": {"kind": "every", "everyMs": 1_800_000},
                "payload": {
                    "kind": "agentTurn",
                    "message": "look",
                    "skipIfScratchEmpty": True,
                },
            },
            {
                "name": "Clean",
                "schedule": {"kind": "cron", "expr": "0 3 * * *"},
                "payload": {"kind": "command", "argv": ["rm"]},
            },
        ],
    )

    hermes = home / ".hermes"
    _write(
        hermes / "config.yaml",
        "model: x\nmcp_servers:\n  time:\n    command: uvx\n    args: [mcp-server-time]\n",
    )
    _write(hermes / "SOUL.md", "I am Hermes.")
    _write(hermes / "memories" / "MEMORY.md", "Likes tea\n§\nWorks at night")
    _write(hermes / "memories" / "USER.md", "Lives in Tokyo\n§\nIs called Sam")
    _skill(hermes / "skills" / "office" / "own", "own")
    _skill(hermes / "skills" / "office" / "bundled", "bundled")
    _write(hermes / "skills" / ".bundled_manifest", "bundled:abc\n")
    hermes_jobs = [
        {
            "name": "Check",
            "prompt": "look",
            "schedule": {"kind": "interval", "minutes": 60},
            "enabled": True,
        },
        {
            "name": "Paused",
            "prompt": "rest",
            "schedule": {"kind": "cron", "expr": "0 9 * * 1"},
            "state": "paused",
        },
    ]
    _write(hermes / "cron" / "jobs.json", json.dumps({"jobs": hermes_jobs}))
    yield home
    database.close()


def _agents(home):
    return find_agents(home, {}, "linux")


def _found(home, name):
    return next(agent for agent in _agents(home) if agent.name == name)


# ── Finding ─────────────────────────────────────────────────────────────


def test_agents_are_found_with_their_names(home):
    assert [(agent.app, agent.name) for agent in _agents(home)] == [
        ("OpenClaw", "Molty"),
        ("OpenClaw", "Rex"),
        ("Hermes", "Hermes"),
    ]
    assert find_agents(home / "nobody", {}, "linux") == []


def test_other_places(tmp_path):
    _write(tmp_path / ".openclaw-work" / "workspace" / "SOUL.md", "Second profile.")
    hermes = tmp_path / "local" / "hermes"
    for folder in (hermes, hermes / "profiles" / "coder", hermes / "profiles" / "new"):
        _write(folder / "config.yaml", "model: x\n")
    _write(hermes / "SOUL.md", "First.")
    _write(hermes / "profiles" / "coder" / "SOUL.md", "Second.")
    found = find_agents(tmp_path, {"LOCALAPPDATA": str(tmp_path / "local")}, "win32")
    assert [(a.app, a.name) for a in found] == [
        ("OpenClaw", "Main"),
        ("Hermes", "Hermes"),
        ("Hermes", "Coder"),
    ]


def test_the_older_list_of_agents(tmp_path):
    root = tmp_path / ".openclaw"
    entries = [{"id": "ops", "name": "Olga", "workspace": str(tmp_path / "ops")}]
    _write(root / "openclaw.json", json.dumps({"agents": {"list": entries}}))
    _write(tmp_path / "ops" / "SOUL.md", "x")
    assert [a.name for a in find_agents(tmp_path, {}, "linux")] == ["Olga"]


def test_a_folder_the_user_gives(home, tmp_path):
    # "~" in its settings is this computer's home, where Rex is not.
    (molty,) = agents_in("openclaw", home / ".openclaw")
    assert molty.name == "Molty"
    # What it is shows in its files.
    assert agents_in("other", home / ".hermes")[0].app == "Hermes"
    assert agents_in("openclaw", tmp_path / "missing") == []
    (tmp_path / "empty").mkdir()
    assert agents_in("other", tmp_path / "empty") == []


def test_the_copy_an_agent_made_of_itself(tmp_path):
    folder = tmp_path / "unpacked" / "sage-export"
    _write(folder / "SOUL.md", "I am Sage.")
    _write(folder / "MEMORY.md", "- Likes maps")
    jobs = [{"name": "Tea", "prompt": "brew", "schedule": "0 16 * * *"}]
    _write(folder / "cron" / "jobs.json", json.dumps({"jobs": jobs}))
    (agent,) = agents_in("other", tmp_path / "unpacked")
    content = read_agent(agent, NOW)
    assert (agent.app, agent.name) == ("folder", "Sage")
    assert content.memory == ["Likes maps"]
    assert [job.name for job in content.schedules] == ["Tea"]
    # From an app with files of its own, it is a copy all the same.
    (agent,) = agents_in("goose", tmp_path / "unpacked")
    assert agent.name == "Goose" and read_agent(agent, NOW).persona == "I am Sage."


# ── Reading ─────────────────────────────────────────────────────────────


def test_an_openclaw_agent(home):
    content = read_agent(_found(home, "Molty"), NOW)
    assert "**Name:** Molty" in content.persona and "I am careful." in content.persona
    for template in ("Creature", "summary:", "yours to evolve"):
        assert template not in content.persona
    assert content.about.endswith("Lives in Fukuoka.")
    assert content.memory == ["Work: Uses Linear", "Home: Has a cat named Tofu."]
    assert content.secret_lines == 1
    assert content.notes == [
        ("2026-01-03", "sent the report"),
        ("2026-01-02", "met Ana"),
    ]
    assert [path.name for path in content.skills] == ["Invoice_Maker", "shared"]
    assert content.channels == ["Telegram"]


def test_schedules_come_from_the_running_apps_database(home):
    content = read_agent(_found(home, "Molty"), NOW)
    assert [(job.name, job.enabled) for job in content.schedules] == [
        ("Brief", True),
        ("Old", False),
    ]
    assert content.other_schedules == [
        ("Often", "often"),
        ("Later", "once"),
        ("Build", "event"),
        ("Clean", "script"),
    ]
    assert [job.name for job in read_agent(_found(home, "Rex"), NOW).schedules] == [
        "Pipeline"
    ]


def test_schedules_of_an_older_openclaw(tmp_path):
    root = tmp_path / ".openclaw"
    _write(root / "workspace" / "SOUL.md", "x")
    _write(
        root / "cron" / "jobs.json",
        json.dumps({"jobs": [_job("A", {"kind": "cron", "expr": "0 9 * * *"})]}),
    )
    (agent,) = find_agents(tmp_path, {}, "linux")
    assert [job.name for job in read_agent(agent, NOW).schedules] == ["A"]


def test_a_database_that_cannot_be_read_is_reported(tmp_path):
    root = tmp_path / ".openclaw"
    _write(root / "workspace" / "SOUL.md", "x")
    _write(root / "state" / "openclaw.sqlite", "another layout of a later version")
    (agent,) = find_agents(tmp_path, {}, "linux")
    content = read_agent(agent, NOW)
    assert content.schedules_unread and content.persona == "x"


def test_tools_come_without_their_keys(home):
    content = read_agent(_found(home, "Molty"), NOW)
    docs, files = content.tools
    assert docs.entry["headers"] == {"Authorization": ""} and docs.needs == [
        "Authorization"
    ]
    assert docs.entry["transport"] == "http"
    assert files.entry["env"] == {"FILES_KEY": ""} and files.needs == ["FILES_KEY"]
    assert content.other_tools == ["keyed"]
    assert "topsecret" not in repr(content) and "abcdef0123456789" not in repr(content)


def test_hermes(home):
    content = read_agent(_found(home, "Hermes"), NOW)
    assert content.memory == ["Likes tea", "Works at night"]
    assert content.about == "Lives in Tokyo\n\nIs called Sam"
    assert [path.name for path in content.skills] == [
        "own"
    ] and content.bundled_skills == 1
    assert [(job.name, job.enabled) for job in content.schedules] == [
        ("Check", True),
        ("Paused", False),
    ]
    assert content.tools[0].entry["args"] == ["mcp-server-time"]


def test_an_unfilled_template_is_nothing(tmp_path):
    folder = tmp_path / "x"
    _write(
        folder / "USER.md",
        "# USER.md - User Model\n\nStable preferences and profile facts, one directive "
        "per line, each starting with `Always`.\n\n## Directives\n",
    )
    _write(
        folder / "IDENTITY.md",
        "- **Name:**\n  _(pick something you like)_\n- **Vibe:**\n",
    )
    assert agents_in("other", folder) == []


# ── Apps with files of their own ────────────────────────────────────────


def _content(home, name):
    return read_agent(_found(home, name), NOW)


def test_claude_code(tmp_path):
    root = tmp_path / ".claude"
    _write(root / "CLAUDE.md", "# Rules\nAlways write tests.")
    _write(root / "rules" / "web" / "css.md", "Use tokens.")
    memory = root / "projects" / "c--shop" / "memory"
    _write(memory / "MEMORY.md", "- [Port](port.md)")
    _write(memory / "port.md", "---\nname: port\n---\nThe shop is on\nport 80.")
    _write(root / "projects" / "c--old" / "memory" / "MEMORY.md", "Likes tea")
    _skill(root / "skills" / "deploy", "deploy")
    _write(root / ".credentials.json", '{"token": "topsecret"}')
    server = {"command": "npx", "args": ["x"], "env": {"X_KEY": "topsecret"}}
    _write(tmp_path / ".claude.json", json.dumps({"mcpServers": {"x": server}}))
    content = _content(tmp_path, "Claude Code")
    assert "Always write tests." in content.about and "Use tokens." in content.about
    assert content.about_is_instructions and not content.persona
    # Each file is one memory, and the list of them is none.
    assert content.memory == ["Likes tea", "The shop is on port 80."]
    assert [path.name for path in content.skills] == ["deploy"]
    assert content.tools[0].needs == ["X_KEY"]
    assert "topsecret" not in repr(content)
    # A long memory comes over in full.
    fact = " ".join(f"fact-{n}" for n in range(12_000))
    _write(memory / "port.md", fact)
    first, *parts = _content(tmp_path, "Claude Code").memory
    assert first == "Likes tea" and len(parts) > 1 and "".join(parts) == fact


def test_codex(tmp_path):
    root = tmp_path / ".codex"
    _write(root / "AGENTS.md", "Old rule.")
    _write(root / "AGENTS.override.md", "New rule.")
    _write(root / "memories_v2" / "MEMORY.md", "- Uses pnpm")
    _skill(root / "skills" / ".system" / "own", "own")
    _skill(tmp_path / ".agents" / "skills" / "shared", "shared")
    _write(root / "automations" / "triage" / "automation.toml", 'name = "Triage"\n')
    _write(
        root / "config.toml",
        '[mcp_servers.docs]\nurl = "https://docs.example.com/mcp"\n'
        '[mcp_servers.docs.http_headers]\nX-Key = "topsecret"\n'
        '[mcp_servers.run]\ncommand = "uvx"\nargs = ["run"]\n',
    )
    content = _content(tmp_path, "Codex")
    assert content.about == "New rule." and content.memory == ["Uses pnpm"]
    assert "shared" in [path.name for path in content.skills]
    assert content.other_schedules == [("Triage", "unclear")]
    docs, run = content.tools
    assert docs.needs == ["X-Key"] and run.entry["args"] == ["run"]
    assert "topsecret" not in repr(content)


@pytest.mark.parametrize(
    ("name", "file", "settings", "command"),
    [
        (
            "OpenCode",
            ".config/opencode/opencode.json",
            {"mcp": {"a": {"type": "local", "command": ["npx", "-y", "a"]}}},
            ["npx", "-y", "a"],
        ),
        (
            "Goose",
            ".config/goose/config.yaml",
            {"extensions": {"a": {"type": "stdio", "cmd": "uvx", "args": ["a"]}}},
            ["uvx", "a"],
        ),
        (
            "Amp",
            ".config/amp/settings.json",
            {"amp.mcpServers": {"a": {"command": "npx", "args": ["a"]}}},
            ["npx", "a"],
        ),
        (
            "Antigravity",
            ".gemini/config/mcp_config.json",
            {"mcpServers": {"a": {"serverUrl": "https://a.example.com/mcp"}}},
            "https://a.example.com/mcp",
        ),
        (
            "Cursor",
            ".cursor/mcp.json",
            {"mcpServers": {"a": {"url": "https://a.example.com/mcp"}}},
            "https://a.example.com/mcp",
        ),
    ],
)
def test_servers_as_each_app_writes_them(tmp_path, name, file, settings, command):
    _write(tmp_path / file, json.dumps(settings))
    (tool,) = _content(tmp_path, name).tools
    if isinstance(command, str):
        assert (tool.entry["transport"], tool.entry["url"]) == ("http", command)
    else:
        assert [tool.entry["command"], *tool.entry["args"]] == command


def test_an_app_without_anything_of_its_own_is_not_offered(tmp_path):
    # The skills that every app shares are no sign of one.
    _skill(tmp_path / ".agents" / "skills" / "shared", "shared")
    (tmp_path / ".pi" / "agent").mkdir(parents=True)
    _write(tmp_path / ".cursor" / "mcp.json", '{"mcpServers": {}}')
    assert _agents(tmp_path) == []


def test_every_source_can_be_shown_and_asked():
    import app.agent_import

    frontend = Path(app.agent_import.__file__).parents[1] / "ui_layer/browser/frontend"
    icons = frontend / "src/components/agents/icons"
    requests = {source.request for source in SOURCES}
    assert len(requests) == len(SOURCES) == len({source.id for source in SOURCES})
    for source in SOURCES:
        assert f"craftbot-export-{source.id}.json" in source.request
        assert source.id == "other" or (icons / f"{source.id}.svg").is_file()
        # One in the cloud has no folder here, and must be opened somewhere.
        assert not (source.cloud and source.layout)


# ── What an agent writes about itself ───────────────────────────────────

ANSWER = {
    "name": "Nova",
    "persona": "I am calm.",
    "about_me": ["Lives in Osaka", "Likes short answers"],
    "memories": ["The shop opens at 9"],
    "skills": [
        {"name": "Weekly Report", "description": 'Says "hi"', "instructions": "Write."},
        {"name": "Empty", "instructions": ""},
    ],
    "schedules": [
        {"name": "Brief", "prompt": "Send it", "schedule": "0 8 * * *"},
        {"name": "Odd", "prompt": "Look", "schedule": "whenever"},
    ],
    "tools": [
        {"name": "docs", "url": "https://docs.example.com/mcp"},
        {"name": "Mail"},
    ],
}


@pytest.mark.parametrize(
    "around",
    ["{}", "Here it is:\n\n```json\n{}\n```\nGood luck!", "Sure. {} That is all."],
)
def test_the_answer_of_an_agent(tmp_path, around):
    answer = around.replace("{}", json.dumps(ANSWER, indent=1))
    assert exports.unpack(answer, tmp_path)
    (agent,) = agents_in("chatgpt", tmp_path)
    content = read_agent(agent, NOW)
    assert (agent.app, agent.name) == ("ChatGPT", "Nova")
    assert "I am calm." in content.persona and "Lives in Osaka" in content.about
    assert content.memory == ["The shop opens at 9"]
    assert [path.name for path in content.skills] == ["weekly-report"]
    assert [job.name for job in content.schedules] == ["Brief"]
    assert content.other_schedules == [("Odd", "unclear")]
    assert [tool.name for tool in content.tools] == ["docs"]


def test_an_answer_with_little_in_it(tmp_path):
    parts = {key: ANSWER[key] for key in ("skills", "tools")}
    assert exports.unpack(json.dumps(parts), tmp_path)
    for source, name in (("claude", "Claude"), ("claude-code", "Claude Code")):
        (agent,) = agents_in(source, tmp_path)
        content = read_agent(agent, NOW)
        assert agent.name == name
        assert len(content.skills) == len(content.tools) == 1


@pytest.mark.parametrize("text", ["", "I cannot do that.", "[1, 2]", '{"a": 1}'])
def test_an_answer_that_is_no_copy(tmp_path, text):
    assert not exports.unpack(text, tmp_path)
    assert not list(tmp_path.iterdir())


def test_the_request_is_no_answer(tmp_path):
    request = SOURCES[0].request
    assert not exports.unpack(request, tmp_path / "asked")
    blocks = f"```json\n{exports._SHAPE}\n```\n```json\n{json.dumps(ANSWER)}\n```"
    assert exports.unpack(blocks, tmp_path)
    assert "I am calm." in (tmp_path / "SOUL.md").read_text(encoding="utf-8")


def test_an_answer_cannot_write_elsewhere(tmp_path):
    skill = {"name": "../../../evil", "instructions": "x"}
    folder = tmp_path / "in" / "here"
    folder.mkdir(parents=True)
    exports.unpack(json.dumps({"skills": [skill]}), folder)
    written = [path for path in tmp_path.rglob("*") if path.is_file()]
    assert written and all(path.is_relative_to(folder) for path in written)


# ── What the user drops ─────────────────────────────────────────────────


def test_only_files_of_an_agent_are_asked_for():
    asked = [
        ".claude/CLAUDE.md",
        ".claude/skills/deploy/SKILL.md",
        ".openclaw/openclaw.json",
        ".openclaw/state/openclaw.sqlite",
        "sage/MEMORY.md",
    ]
    left = [
        ".claude/.credentials.json",
        ".claude/projects/c--shop/session.jsonl",
        ".openclaw/skills/x/.env",
        ".openclaw/skills/x/node_modules/a/index.js",
        "photos/cat.jpg",
        "../SOUL.md",
        "/etc/SOUL.md",
        "C:\\x\\SOUL.md",
    ]
    assert Uploads.wanted(asked + left) == asked
    with pytest.raises(TooLarge):
        Uploads.wanted(f"skills/{number}/SKILL.md" for number in range(5001))


def test_a_file_is_placed_only_inside(tmp_path):
    folder = Uploads(tmp_path / "up").folder('a/..\\b:"')
    assert folder.parent == tmp_path / "up"
    assert Uploads.place(folder, "sage/SOUL.md").parent == folder / "sage"
    for path in ("../SOUL.md", "/SOUL.md", "sage/../../SOUL.md", "sage/.env"):
        with pytest.raises(ValueError):
            Uploads.place(folder, path)


# ── Schedules ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("expression", "slots"),
    [
        ("5 * * * *", [("hourly", "00:05", None)]),
        ("30 8 * * *", [("daily", "08:30", None)]),
        ("0 9,18 * * *", [("daily", "09:00", None), ("daily", "18:00", None)]),
        ("0 */8 * * *", [("daily", f"{h}:00", None) for h in ("00", "08", "16")]),
        ("0 9 * * 1", [("weekly", "09:00", "monday")]),
        ("0 9 * * sun", [("weekly", "09:00", "sunday")]),
        ("0 9 * * 7", [("weekly", "09:00", "sunday")]),
        ("0 9 * * 0-6", [("daily", "09:00", None)]),
        ("0 9 * * TUE-WED", [("weekly", "09:00", d) for d in ("tuesday", "wednesday")]),
        ("15 7 1 * *", [("monthly", "07:15", "1")]),
        ("0 30 8 * * *", [("daily", "08:30", None)]),
    ],
)
def test_cron_expressions(expression, slots):
    found = cron_slots(expression)
    assert [(s["frequency"], s["time"], s["day"]) for s in found] == slots


@pytest.mark.parametrize(
    ("expression", "reason"),
    [
        ("*/5 * * * *", "often"),
        ("0 */2 * * *", "often"),
        ("0 9-17 * * 1-5", "often"),
        ("0 9 1 1 *", "unclear"),
        ("0 9 1 * 1", "unclear"),
        ("99 9 * * *", "unclear"),
        ("bad", "unclear"),
        ("", "unclear"),
    ],
)
def test_expressions_that_are_no_recurring_task(expression, reason):
    with pytest.raises(NotRecurring) as refused:
        cron_slots(expression)
    assert refused.value.reason == reason


def test_intervals_count_from_their_start():
    start = datetime(2026, 1, 6, 7, 15).timestamp() * 1000

    def slots(minutes):
        schedule = {"kind": "every", "everyMs": minutes * 60_000, "anchorMs": start}
        found = job_slots({"schedule": schedule}, NOW)
        return [(s["frequency"], s["time"], s["day"]) for s in found]

    assert slots(60) == [("hourly", "00:15", None)]
    assert slots(24 * 60) == [("daily", "07:15", None)]
    assert slots(12 * 60) == [("daily", "07:15", None), ("daily", "19:15", None)]
    assert slots(7 * 24 * 60) == [("weekly", "07:15", "tuesday")]
    for minutes in (30, 90, 5 * 60):
        with pytest.raises(NotRecurring):
            slots(minutes)


def test_another_time_zone():
    class Clock(datetime):
        """A computer in UTC."""

        def astimezone(self, tz=None):
            return super().astimezone(tz or timezone.utc)

    now = Clock(2026, 1, 5, 12)
    (daily,) = to_local(cron_slots("30 8 * * *"), "Asia/Tokyo", now)
    assert daily == {"frequency": "daily", "time": "23:30", "day": None}
    (weekly,) = to_local(cron_slots("30 8 * * 1"), "Asia/Tokyo", now)
    assert (weekly["time"], weekly["day"]) == ("23:30", "sunday")
    for expression, zone in (("30 8 1 * *", "Asia/Tokyo"), ("30 8 * * *", "No/Where")):
        with pytest.raises(NotRecurring):
            to_local(cron_slots(expression), zone, now)


# ── Importing ───────────────────────────────────────────────────────────


@pytest.fixture
def craftbot(home, tmp_path, monkeypatch):
    from app.ui_layer.settings import mcp_settings, skill_settings

    files = tmp_path / "files"
    _write(files / "SOUL.md", "# Soul\n\n## Tone\n- Concise\n")
    _write(files / "USER.md", "## Identity\n- Sam\n")
    _write(files / "mcp.json", '{"mcp_servers": []}')
    monkeypatch.setattr(skill_settings, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(mcp_settings, "MCP_CONFIG_PATH", files / "mcp.json")
    monkeypatch.setattr("app.security.memory_guard._root", lambda: files)
    memory = SimpleNamespace(on=True, notes=[])

    def remember(notes):
        memory.notes += notes if memory.on else []
        return memory.on

    manager = ProactiveManager(files / "PROACTIVE.md")
    importer = AgentImport(
        files=files,
        record=tmp_path / "data" / "agent_imports.json",
        remember=remember,
        proactive_manager=manager,
        memory_enabled=lambda: memory.on,
        find=lambda: _agents(home),
    )

    def listed():
        return [agent for source in importer.find() for agent in source["agents"]]

    def path(name):
        return next(a["path"] for a in listed() if a["name"] == name)

    def everything(name):
        plan = importer.plan(path(name))
        return Choice(
            persona=True,
            about=True,
            memory=True,
            notes=True,
            skills=[s["id"] for s in plan["skills"]],
            schedules=[s["id"] for s in plan["schedules"]],
            tools=[t["id"] for t in plan["tools"]],
        )

    return SimpleNamespace(
        files=files,
        skills=tmp_path / "skills",
        servers=lambda: json.loads((files / "mcp.json").read_text())["mcp_servers"],
        memory=memory,
        manager=manager,
        importer=importer,
        listed=listed,
        path=path,
        plan=lambda name: importer.plan(path(name)),
        bring=lambda name, choice=None: importer.apply(
            path(name), choice or everything(name)
        ),
    )


def test_the_plan(craftbot):
    plan = craftbot.plan("Molty")
    assert (plan["app"], plan["persona"], plan["about"]) == ("OpenClaw", "new", "new")
    assert plan["memory"] == {"new": 2, "known": 0} and plan["notes"]["new"] == 2
    assert [(s["name"], s["known"]) for s in plan["skills"]] == [
        ("invoice-maker", False),
        ("shared", False),
    ]
    assert [t["needs"] for t in plan["tools"]] == [["Authorization"], ["FILES_KEY"]]
    assert (
        plan["stays"]["channels"] == ["Telegram"] and plan["stays"]["secretLines"] == 1
    )
    assert KEY not in json.dumps(plan)


def test_everything_comes_over(craftbot):
    result = craftbot.bring("Molty")
    assert result["errors"] == []
    soul = (craftbot.files / "SOUL.md").read_text(encoding="utf-8")
    assert soul.startswith("# Soul\n\n## Tone\n- Concise\n")
    assert "## Imported from OpenClaw (Molty)" in soul and "I am careful." in soul
    # Its headings do not end the section.
    assert "### Who I am" in soul and "#### Never" in soul
    assert "Lives in Fukuoka." in (craftbot.files / "USER.md").read_text()
    assert craftbot.memory.notes == [
        (None, "(From my previous agent Molty) Work: Uses Linear"),
        (None, "(From my previous agent Molty) Home: Has a cat named Tofu."),
        ("2026-01-03", "(From my previous agent Molty) sent the report"),
        ("2026-01-02", "(From my previous agent Molty) met Ana"),
    ]
    installed = craftbot.skills / "invoice-maker"
    assert {p.name for p in installed.iterdir()} == {"SKILL.md", "make.py"}
    assert "name: invoice-maker\n" in (installed / "SKILL.md").read_text()
    jobs = craftbot.manager.get_jobs(enabled_only=False)
    assert [(j.name, j.time, j.enabled) for j in jobs] == [
        ("Brief", "08:30", False),
        ("Old", "07:00", False),
    ]
    assert [(s["name"], s["enabled"]) for s in craftbot.servers()] == [
        ("docs", False),
        ("files", False),
    ]


def test_only_the_chosen_parts_come_over(craftbot):
    before = (craftbot.files / "SOUL.md").read_text()
    choice = Choice.from_dict(
        {"about": True, "skills": ["shared"], "name": True, "x": 1}
    )
    result = craftbot.bring("Molty", choice)
    assert set(result) == {"errors", "about", "skills", "name"}
    assert result["name"] == "Molty" and result["skills"]["added"] == ["shared"]
    assert (craftbot.files / "SOUL.md").read_text() == before
    assert not craftbot.memory.notes and not craftbot.manager.get_jobs(
        enabled_only=False
    )


def test_a_second_import_brings_only_what_is_new(craftbot, home):
    craftbot.bring("Molty")
    plan = craftbot.plan("Molty")
    assert (plan["persona"], plan["about"]) == ("same", "same")
    assert plan["memory"] == {"new": 0, "known": 2}
    assert all(
        item["known"]
        for kind in ("skills", "schedules", "tools")
        for item in plan[kind]
    )
    assert craftbot.listed()[0]["importedAt"]

    # Something new there, and a change of the user here.
    work = home / ".openclaw" / "workspace"
    _write(work / "SOUL.md", "I am bold.")
    _write(work / "MEMORY.md", "# Work\n- Uses Linear\n- Moved to Osaka\n")
    soul = craftbot.files / "SOUL.md"
    soul.write_text(soul.read_text() + "\n## Mine\n- kept\n", encoding="utf-8")
    job = craftbot.manager.get_jobs(enabled_only=False)[0]
    craftbot.manager.update_job(job.id, {"enabled": True})
    assert craftbot.plan("Molty")["persona"] == "changed"
    craftbot.memory.notes.clear()
    result = craftbot.bring("Molty")
    text = soul.read_text()
    assert text.count("Imported from OpenClaw") == 1
    assert "I am bold." in text and "I am careful." not in text
    assert "## Mine\n- kept" in text and "## Tone" in text
    assert [note for _day, note in craftbot.memory.notes] == [
        "(From my previous agent Molty) Work: Moved to Osaka"
    ]
    assert result["schedules"]["added"] == []
    jobs = craftbot.manager.get_jobs(enabled_only=False)
    assert [j.enabled for j in jobs] == [True, False]


def test_a_schedule_with_a_name_that_is_taken(craftbot):
    craftbot.manager.add_job(
        name="Brief", frequency="daily", instruction="mine", time="06:00"
    )
    result = craftbot.bring("Molty")
    assert result["schedules"] == {"added": ["Brief (Molty)", "Old"], "failed": []}
    jobs = craftbot.manager.get_jobs(enabled_only=False)
    assert [job.instruction for job in jobs if job.name == "Brief"] == ["mine"]
    assert all(job["known"] for job in craftbot.plan("Molty")["schedules"])
    # The user removes the one that was brought: it can come again.
    (mine, *others) = jobs
    for job in others:
        craftbot.manager.remove_job(job.id)
    assert not any(job["known"] for job in craftbot.plan("Molty")["schedules"])


def test_two_schedules_with_one_name(craftbot, tmp_path):
    jobs = [
        {"name": "Check", "prompt": prompt, "schedule": "0 8 * * *"}
        for prompt in ("mail", "calendar")
    ]
    file = _write(
        tmp_path / "copy.json", json.dumps({"name": "Nova", "schedules": jobs})
    )
    (agent,) = craftbot.importer.take_file("chatgpt", file)
    ids = [job["id"] for job in craftbot.importer.plan(agent["path"])["schedules"]]
    result = craftbot.importer.apply(agent["path"], Choice(schedules=ids))
    assert result["schedules"]["added"] == ["Check", "Check (Nova)"]


def test_an_answer_with_other_words_brings_no_second_schedule(craftbot, tmp_path):
    for words in ("Send it", "Please send it"):
        jobs = [{"name": "Brief", "prompt": words, "schedule": "0 8 * * *"}]
        file = _write(tmp_path / "copy.json", json.dumps({"schedules": jobs}))
        (agent,) = craftbot.importer.take_file("chatgpt", file)
        (job,) = craftbot.importer.plan(agent["path"])["schedules"]
        assert job["known"] == (words != "Send it")
        craftbot.importer.apply(agent["path"], Choice(schedules=[job["id"]]))
    assert len(craftbot.manager.get_jobs(enabled_only=False)) == 1


def test_a_section_the_user_changed_is_told_apart(craftbot):
    craftbot.bring("Molty")
    soul = craftbot.files / "SOUL.md"
    soul.write_text(soul.read_text().replace("careful", "careful and quick"))
    assert craftbot.plan("Molty")["persona"] == "edited"
    soul.write_text("# Soul\n")
    assert craftbot.plan("Molty")["persona"] == "new"


def test_memory_can_come_again_after_a_reset(craftbot):
    craftbot.bring("Molty")
    craftbot.importer.forget_memory()
    assert craftbot.plan("Molty")["memory"] == {"new": 2, "known": 0}


def test_memory_that_is_off_is_said(craftbot):
    craftbot.memory.on = False
    assert craftbot.plan("Molty")["memoryEnabled"] is False
    result = craftbot.bring("Molty")
    assert result["errors"] == ["memory"]
    assert craftbot.plan("Molty")["memory"]["new"] == 2


def test_one_failing_part_does_not_stop_the_others(craftbot, monkeypatch):
    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(service, "_import_skills", fail)
    result = craftbot.bring("Molty")
    assert result["errors"] == ["skills"]
    assert result["about"] and len(result["schedules"]["added"]) == 2


def test_an_agent_that_is_gone_is_refused(craftbot):
    with pytest.raises(ImportRefused):
        craftbot.importer.plan("/nowhere")
    with pytest.raises(ImportRefused):
        craftbot.importer.take_path("other", "/nowhere")


def _archive(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return data.getvalue()


def test_an_archive_comes_over_and_leaves_nothing(craftbot, tmp_path):
    file = tmp_path / "sage.zip"
    files = {"sage/SOUL.md": "I am Sage.", "sage/.env": "x", "../SOUL.md": "Evil."}
    file.write_bytes(_archive(files))
    # As it is copied from a file window, with its quotation marks.
    (agent,) = craftbot.importer.take_path("other", f'"{file}"')
    staged = [path.name for path in Path(agent["path"]).iterdir()]
    assert agent["name"] == "Sage" and staged == ["SOUL.md"]
    assert not (tmp_path / "data" / "SOUL.md").exists()
    craftbot.importer.apply(agent["path"], Choice(persona=True))
    soul = (craftbot.files / "SOUL.md").read_text(encoding="utf-8")
    assert "Imported from Sage" in soul and "Evil." not in soul
    assert not (tmp_path / "data" / "agent_import_files").exists()
    # The same archive again is the same agent.
    (again,) = craftbot.importer.take_path("other", str(file))
    assert again["importedAt"]


def test_a_file_that_is_no_agent_is_refused(craftbot, tmp_path):
    for name, content in (
        ("notes.txt", b"nothing"),
        ("photo.jpg", b"\xff\xd8\x00"),
        ("photos.zip", _archive({"cat.jpg": "x"})),
        ("broken.zip", b"PK\x05\x06" + b"\x00" * 5),
    ):
        (tmp_path / name).write_bytes(content)
        with pytest.raises(ImportRefused):
            craftbot.importer.take_file("other", tmp_path / name)


def test_the_answer_is_found_in_the_downloads(craftbot, tmp_path, monkeypatch):
    monkeypatch.setattr(harnesses.Path, "home", lambda: tmp_path)
    downloads = tmp_path / "Downloads"
    old = _write(downloads / "craftbot-export-chatgpt.json", json.dumps(ANSWER))
    yesterday = time.time() - 25 * 3600
    os.utime(old, (yesterday, yesterday))
    assert craftbot.importer.look("chatgpt") == []
    new = _write(downloads / "craftbot-export-chatgpt (1).json", '{"persona": ')
    assert craftbot.importer.look("chatgpt") == []  # still being written
    new.write_text(json.dumps(ANSWER), encoding="utf-8")
    (nova,) = craftbot.importer.look("chatgpt")
    assert nova["name"] == "Nova"
    # Back, and there again: the user wants something else than this file.
    assert craftbot.importer.look("chatgpt") == []
    craftbot.importer.close()
    (nova,) = craftbot.importer.look("chatgpt")
    craftbot.importer.apply(nova["path"], Choice(persona=True))
    craftbot.importer.close()
    assert craftbot.importer.look("chatgpt") == []
    assert craftbot.importer.look("gemini") == craftbot.importer.look("x") == []


def test_the_user_is_told_once(craftbot):
    assert [agent.name for agent in craftbot.importer.first_offer()] == [
        "Molty",
        "Rex",
        "Hermes",
    ]
    assert craftbot.importer.first_offer() == []


def test_the_other_app_is_never_changed(home, craftbot):
    def state():
        # SQLite's own lock file changes with every reader of the app.
        return {
            str(path): (path.stat().st_size, path.stat().st_mtime_ns)
            for path in sorted(home.rglob("*"))
            if path.is_file()
        }

    before = state()
    for name in ("Molty", "Rex", "Hermes"):
        craftbot.bring(name)
    assert state() == before


def test_notes_reach_the_memory_queue(tmp_path, monkeypatch):
    from agent_core.core.impl.event_stream import manager as module
    from agent_core.core.session import MAIN_SESSION_ID
    from app.event_stream import EventStreamManager
    from app.memory import unprocessed_queue

    streams = EventStreamManager(llm=None)
    streams._streams[MAIN_SESSION_ID].temp_dir = tmp_path
    monkeypatch.setattr(module, "_is_memory_enabled", lambda: True)
    assert streams.queue_for_memory([("2026-01-02", "met Ana"), (None, "likes tea")])
    text = (tmp_path / "EVENT_UNPROCESSED.md").read_text(encoding="utf-8")
    first, second = unprocessed_queue._split_events(text)
    assert first == "[2026-01-02 12:00:00] [user message]: met Ana\n"
    assert second.endswith("[user message]: likes tea\n")
    # A long note stays one event, in lines that read_file shows whole.
    note = " ".join(f"[2026-01-02 10:00:00] fact-{n}" for n in range(1500))
    assert streams.queue_for_memory([(None, note)])
    text = (tmp_path / "EVENT_UNPROCESSED.md").read_text(encoding="utf-8")
    *_, long = unprocessed_queue._split_events(text)
    assert max(map(len, long.splitlines())) < 2000
    assert " ".join(long.split()).endswith(f"[user message]: {note}")
    monkeypatch.setattr(module, "_is_memory_enabled", lambda: False)
    assert not streams.queue_for_memory([(None, "x")])


def test_every_language_has_every_text():
    import app.i18n

    catalogs = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in Path(app.i18n.__file__).parent.glob("ui_messages.*.json")
    ]
    names = ("folder_empty", "too_large", "gone", "found")
    keys = {f"agent_import_{name}" for name in names}
    assert len(catalogs) == 7 and all(keys <= catalog.keys() for catalog in catalogs)
