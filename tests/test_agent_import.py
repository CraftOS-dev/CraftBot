"""Import from another agent: what is found and read, what stays behind, and
what a second import does."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent_import import AgentImport, ImportRefused, service
from app.agent_import.schedules import NotRecurring, cron_slots, job_slots, to_local
from app.agent_import.service import Choice
from app.agent_import.sources import agents_in, find_agents, read_agent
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
    _write(tmp_path / "local" / "hermes" / "config.yaml", "model: x\n")
    _write(
        tmp_path / "local" / "hermes" / "profiles" / "coder" / "config.yaml", "a: 1\n"
    )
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


def test_a_folder_the_user_names(home, tmp_path):
    # "~" in its settings is this computer's home, where Rex is not.
    assert [a.name for a in agents_in(f'"{home / ".openclaw"}"')] == ["Molty"]
    assert agents_in(str(home / ".hermes"))[0].app == "Hermes"
    assert agents_in(str(tmp_path / "missing")) == []
    (tmp_path / "empty").mkdir()
    assert agents_in(str(tmp_path / "empty")) == []


def test_the_copy_an_agent_made_of_itself(tmp_path):
    folder = tmp_path / "unpacked" / "sage-export"
    _write(folder / "SOUL.md", "I am Sage.")
    _write(folder / "MEMORY.md", "- Likes maps")
    jobs = [{"name": "Tea", "prompt": "brew", "schedule": "0 16 * * *"}]
    _write(folder / "cron" / "jobs.json", json.dumps({"jobs": jobs}))
    (agent,) = agents_in(str(tmp_path / "unpacked"))
    content = read_agent(agent, NOW)
    assert (agent.app, agent.name) == ("folder", "Sage")
    assert content.memory == ["Likes maps"]
    assert [job.name for job in content.schedules] == ["Tea"]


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
    assert agents_in(str(folder)) == []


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

    def path(name):
        return next(a["path"] for a in importer.find() if a["name"] == name)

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
    assert craftbot.importer.find()[0]["importedAt"]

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
    assert [error["part"] for error in result["errors"]] == ["memory"]
    assert craftbot.plan("Molty")["memory"]["new"] == 2


def test_one_failing_part_does_not_stop_the_others(craftbot, monkeypatch):
    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(service, "_import_skills", fail)
    result = craftbot.bring("Molty")
    assert result["errors"] == [{"part": "skills", "reason": "disk full"}]
    assert result["about"] and len(result["schedules"]["added"]) == 2


def test_an_agent_that_is_gone_is_refused(craftbot):
    with pytest.raises(ImportRefused):
        craftbot.importer.plan("/nowhere")
    with pytest.raises(ImportRefused):
        craftbot.importer.find("/nowhere")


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
    monkeypatch.setattr(module, "_is_memory_enabled", lambda: False)
    assert not streams.queue_for_memory([(None, "x")])


def test_every_language_has_every_text():
    import app.i18n

    catalogs = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in Path(app.i18n.__file__).parent.glob("ui_messages.*.json")
    ]
    keys = {"agent_import_folder_empty", "agent_import_gone", "agent_import_found"}
    assert len(catalogs) == 7 and all(keys <= catalog.keys() for catalog in catalogs)
