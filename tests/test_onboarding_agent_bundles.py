"""Setup wizard: the optional "Personalize" steps and the agent bundle they install.

No test touches the network or the real agent: downloads and the profile
importer are replaced with fakes, and the controller's completion (which
writes settings and USER.md) is stubbed.
"""

import re

import pytest

from app.onboarding import agent_bundles
from app.onboarding.interfaces.steps import (
    AgentNameStep,
    BundleStep,
    GoalStep,
    PriorityStep,
)
from app.ui_layer.onboarding.controller import OnboardingFlowController


# ── The catalog ─────────────────────────────────────────────────────────────


def test_every_bundle_the_questions_lead_to_is_pinned():
    data = agent_bundles.catalog()
    assert re.fullmatch(r"[0-9a-f]{40}", data["source"]["ref"])
    assert data["source"]["url_template"].startswith("https://")
    used = {
        p["bundle"]
        for g in agent_bundles.goals()
        for p in g["priorities"]
        if p["bundle"]
    }
    assert used == set(data["bundles"])
    for slug, pin in data["bundles"].items():
        assert re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]), slug
        assert pin["bytes"] > 0, slug
        assert pin["name"] and pin["summary"], slug
        assert agent_bundles.bundle_url(slug).endswith(
            f"/{data['source']['ref']}/bundles/{slug}.craftbot"
        )
    assert agent_bundles.DEFAULT_ROLE not in data["bundles"]


def test_ids_are_unique_and_something_else_ends_every_list():
    goal_ids = [g["id"] for g in agent_bundles.goals()]
    assert len(goal_ids) == len(set(goal_ids))
    assert goal_ids[-1] == agent_bundles.OTHER
    for goal in agent_bundles.goals():
        ids = [p["id"] for p in goal["priorities"]]
        assert len(ids) == len(set(ids)), goal["id"]
        assert ids[-1] == agent_bundles.OTHER, goal["id"]
        other = goal["priorities"][-1]
        assert other["bundle"] is None, goal["id"]


def test_answers_recommend_a_bundle_or_the_default_agent():
    assert agent_bundles.bundle_for("marketing", "content") == "content-creator"
    assert agent_bundles.bundle_for("marketing", "other") is None
    # "Something else" asks no second question and recommends no bundle.
    assert not agent_bundles.needs_priority(agent_bundles.find_goal("other"))
    assert agent_bundles.bundle_for("other", None) is None
    assert agent_bundles.bundle_for("marketing", None) is None
    assert agent_bundles.bundle_for("unknown", "content") is None


# ── The wizard ──────────────────────────────────────────────────────────────


@pytest.fixture
def controller(monkeypatch):
    """A controller placed on the agent-name step, completion stubbed."""
    flow = OnboardingFlowController(None)
    completed = []
    monkeypatch.setattr(flow, "_complete", lambda: completed.append(True))
    flow._state.current_step = OnboardingFlowController.BASE_STEPS.index(AgentNameStep)
    flow.completed = completed
    return flow


def test_finishing_from_the_agent_name_ends_the_setup(controller):
    assert controller.total_steps == 5
    controller.submit_step_value({"agent_name": "Buddy"})
    assert controller.next_step() is False
    assert controller.completed == [True]


def test_skipping_the_agent_name_still_finishes(controller):
    assert controller.skip_step() is False
    assert controller.completed == [True]


def answer(controller, *values):
    """Submit each value on the current step and move on."""
    for value in values:
        assert controller.submit_step_value(value), value
        controller.next_step()


def test_personalize_asks_the_goal_the_priority_then_shows_the_role(controller):
    controller.submit_step_value({"agent_name": "Buddy", "setup_more": True})
    assert controller.next_step() is True

    assert isinstance(controller.get_current_step(), GoalStep)
    assert (controller.current_step_index, controller.total_steps) == (5, 8)
    options = controller.get_step_options()
    assert [o.value for o in options] == [g["id"] for g in agent_bundles.goals()]
    assert not any(o.default for o in options)

    answer(controller, "research_product")
    assert isinstance(controller.get_current_step(), PriorityStep)
    assert [o.value for o in controller.get_step_options()][-1] == "other"

    assert controller.submit_step_value("competitors")
    assert controller.next_step() is True

    # The role: every bundle after the General Assistant, the recommended
    # one preselected and flagged.
    assert isinstance(controller.get_current_step(), BundleStep)
    assert (controller.current_step_index, controller.total_steps) == (7, 8)
    options = controller.get_step_options()
    assert [o.value for o in options] == [
        agent_bundles.DEFAULT_ROLE,
        *agent_bundles.bundles(),
    ]
    assert all(o.label and o.description for o in options)
    assert [o.value for o in options if o.default] == ["competitive-intelligence"]
    assert [o.value for o in options if o.recommended] == ["competitive-intelligence"]
    assert controller.get_step_default() == "competitive-intelligence"

    assert controller.submit_step_value("competitive-intelligence")
    assert controller.next_step() is False
    assert controller.completed == [True]


def test_another_role_or_the_general_assistant_can_be_picked(controller):
    answer(
        controller, {"agent_name": "Buddy", "setup_more": True}, "marketing", "content"
    )
    assert controller.get_step_default() == "content-creator"
    assert controller.submit_step_value("data-analyst")
    assert controller.get_collected_data()[BundleStep.name] == "data-analyst"
    assert controller.submit_step_value(agent_bundles.DEFAULT_ROLE)
    assert (
        controller.get_collected_data()[BundleStep.name] == agent_bundles.DEFAULT_ROLE
    )
    assert controller.next_step() is False
    assert controller.completed == [True]


def test_something_else_goes_to_the_role_with_the_general_assistant_preselected(
    controller,
):
    answer(controller, {"agent_name": "", "setup_more": True}, "other")
    assert isinstance(controller.get_current_step(), BundleStep)
    assert (controller.current_step_index, controller.total_steps) == (6, 7)
    options = controller.get_step_options()
    assert [o.value for o in options if o.default] == [agent_bundles.DEFAULT_ROLE]
    assert [o.value for o in options if o.recommended] == [agent_bundles.DEFAULT_ROLE]
    # Any role can still be picked.
    assert controller.submit_step_value("seo-specialist")
    assert controller.get_collected_data()[BundleStep.name] == "seo-specialist"
    # Back skips the priority this goal never asked.
    assert controller.previous_step()
    assert isinstance(controller.get_current_step(), GoalStep)


def test_going_back_keeps_the_answers_and_a_changed_answer_recommends_afresh(
    controller,
):
    answer(
        controller, {"agent_name": "Buddy", "setup_more": True}, "marketing", "content"
    )
    assert controller.submit_step_value("video-creator")

    # The same priority again keeps the role picked.
    assert controller.previous_step()
    assert controller.get_step_default() == "content"
    answer(controller, "content")
    assert controller.get_step_default() == "video-creator"

    # Another priority drops it: the role step recommends afresh.
    assert controller.previous_step()
    answer(controller, "seo")
    assert controller.get_step_default() == "seo-specialist"

    # Another goal drops the priority too.
    assert controller.previous_step() and controller.previous_step()
    assert controller.get_step_default() == "marketing"
    answer(controller, "sales")
    assert controller.get_step_default() == ""


def test_going_back_to_the_agent_name_and_finishing_ends_the_setup(controller):
    answer(controller, {"agent_name": "Buddy", "setup_more": True}, "marketing")

    assert controller.previous_step()
    goal_options = controller.get_step_options()
    assert [o.value for o in goal_options if o.default] == ["marketing"]

    assert controller.previous_step()
    assert isinstance(controller.get_current_step(), AgentNameStep)
    assert controller.total_steps == 5
    # Finish this time, without "Personalize": the role step never comes.
    controller.submit_step_value({"agent_name": "Buddy"})
    assert controller.next_step() is False
    assert controller.completed == [True]


def test_skip_after_coming_back_from_the_optional_setup_finishes(controller):
    controller.submit_step_value({"agent_name": "Buddy", "setup_more": True})
    controller.next_step()
    controller.submit_step_value("marketing")
    assert controller.previous_step()
    assert controller.skip_step() is False
    assert controller.completed == [True]


def test_a_choice_outside_the_catalog_is_refused(controller):
    controller.submit_step_value({"agent_name": "Buddy", "setup_more": True})
    controller.next_step()
    assert not controller.submit_step_value("not-a-goal")
    answer(controller, "sales")
    assert not controller.submit_step_value("content")  # a marketing priority
    answer(controller, "support")
    assert not controller.submit_step_value("not-a-bundle")
    assert not controller.submit_step_value("other")


# ── Installing a bundle ─────────────────────────────────────────────────────


def test_install_downloads_the_pinned_file_and_imports_it_in_add_mode(
    monkeypatch, tmp_path
):
    calls = {}

    def fake_download(url, dest, **kwargs):
        calls["download"] = (url, kwargs["expected_sha256"])
        calls["deadline"] = kwargs["deadline_seconds"]
        open(dest, "wb").close()
        return dest

    def fake_import(path, mode):
        calls["import"] = mode
        return {"success": True, "summary": {}, "framework_packages": []}

    monkeypatch.setattr("app.downloads.download", fake_download)
    monkeypatch.setattr(
        "app.ui_layer.settings.profile_bundle.import_profile", fake_import
    )

    result = agent_bundles.install_bundle("research-analyst")

    pin = agent_bundles.catalog()["bundles"]["research-analyst"]
    assert calls["download"] == (
        agent_bundles.bundle_url("research-analyst"),
        pin["sha256"],
    )
    assert calls["deadline"] == agent_bundles.DOWNLOAD_DEADLINE_SECONDS
    assert calls["import"] == "add"
    assert result["success"] and result["slug"] == "research-analyst"


@pytest.fixture
def agent_dirs(monkeypatch, tmp_path):
    """The importer's write targets, moved into a temp folder."""
    from app.ui_layer.settings import profile_bundle

    skills = tmp_path / "skills"
    config = tmp_path / "config"
    skills.mkdir()
    config.mkdir()
    monkeypatch.setattr(profile_bundle, "SKILLS_DIR", skills)
    monkeypatch.setattr(
        profile_bundle, "SKILLS_CONFIG_PATH", config / "skills_config.json"
    )
    monkeypatch.setattr(profile_bundle, "MCP_CONFIG_PATH", config / "mcp_config.json")
    return profile_bundle, skills, config


def _skill(folder, name, body):
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {body}\n---\n\n# {name}\n\n{body}\n",
        encoding="utf-8",
    )


def test_add_mode_keeps_skills_the_agent_already_has(agent_dirs, tmp_path):
    import json

    profile_bundle, skills, config = agent_dirs
    _skill(skills / "gmail", "gmail", "CraftBot's current gmail skill")
    (config / "skills_config.json").write_text(
        json.dumps(
            {"auto_load": True, "enabled_skills": [], "disabled_skills": ["gmail"]}
        ),
        encoding="utf-8",
    )
    bundle = tmp_path / "bundle_skills"
    _skill(bundle / "gmail", "gmail", "an older gmail skill from the bundle")
    _skill(bundle / "battlecards", "battlecards", "a role skill CraftBot lacks")
    (bundle / "enabled.json").write_text(
        json.dumps({"enabled_skills": ["gmail", "battlecards"]}), encoding="utf-8"
    )

    added, skipped, missing, invalid, _ = profile_bundle._apply_skills(bundle, "add")

    assert added == ["battlecards"] and skipped == ["gmail"]
    assert not missing and not invalid
    assert "current gmail" in (skills / "gmail" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert (skills / "battlecards" / "SKILL.md").is_file()
    saved = json.loads((config / "skills_config.json").read_text(encoding="utf-8"))
    assert {"gmail", "battlecards"} <= set(saved["enabled_skills"])
    assert "gmail" not in saved["disabled_skills"]


def test_add_mode_switches_no_mcp_server_on(agent_dirs, tmp_path):
    import json

    profile_bundle, _, config = agent_dirs
    mine = [
        {
            "name": "playwright-mcp",
            "enabled": True,
            "transport": "stdio",
            "command": "npx",
            "args": ["@playwright/mcp@0.0.80", "--headless"],
        },
        # Off, as CraftBot ships it or as the user left it.
        {
            "name": "gmail-mcp",
            "enabled": False,
            "transport": "stdio",
            "command": "npx",
            "args": ["gmail-mcp"],
            "env": {"GMAIL_TOKEN": ""},
        },
    ]
    (config / "mcp_config.json").write_text(
        json.dumps({"mcp_servers": mine}), encoding="utf-8"
    )
    bundle = tmp_path / "mcp"
    bundle.mkdir()
    # Bundles mark every server enabled and blank its secrets.
    (bundle / "servers.json").write_text(
        json.dumps(
            {
                "mcp_servers": [
                    {
                        "name": "playwright-mcp",
                        "enabled": True,
                        "transport": "stdio",
                        "command": "npx",
                        "args": ["@playwright/mcp@latest"],
                    },
                    {
                        "name": "gmail-mcp",
                        "enabled": True,
                        "transport": "stdio",
                        "command": "npx",
                        "args": ["gmail-mcp"],
                        "env": {"GMAIL_TOKEN": ""},
                    },
                    {
                        "name": "fetch",
                        "enabled": True,
                        "transport": "stdio",
                        "command": "uvx",
                        "args": ["mcp-server-fetch"],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    added, skipped, _, invalid = profile_bundle._apply_mcp(bundle, "add")

    assert (
        added == ["fetch"]
        and skipped == ["playwright-mcp", "gmail-mcp"]
        and not invalid
    )
    servers = {
        s["name"]: s
        for s in json.loads((config / "mcp_config.json").read_text(encoding="utf-8"))[
            "mcp_servers"
        ]
    }
    # The agent's own servers are left exactly as they were.
    assert servers["playwright-mcp"] == mine[0]
    assert servers["gmail-mcp"] == mine[1]
    # A new server is added, switched off.
    assert servers["fetch"]["args"] == ["mcp-server-fetch"]
    assert servers["fetch"]["enabled"] is False


def test_a_failed_download_imports_nothing(monkeypatch):
    def failing_download(url, dest, **kwargs):
        raise ValueError("SHA-256 verification failed")

    monkeypatch.setattr("app.downloads.download", failing_download)
    monkeypatch.setattr(
        "app.ui_layer.settings.profile_bundle.import_profile",
        lambda *a, **k: pytest.fail("imported an unverified bundle"),
    )

    result = agent_bundles.install_bundle("research-analyst")
    assert result == {
        "success": False,
        "slug": "research-analyst",
        "error": "SHA-256 verification failed",
    }


@pytest.mark.parametrize("mode, agent_md_applied", [("add", False), ("replace", True)])
def test_add_mode_never_touches_the_operations_manual(
    monkeypatch, tmp_path, mode, agent_md_applied
):
    """A bundle's role lives in ROLE.md; AGENT.md stays CraftBot's own.
    Settings → Import (replace) still applies a profile's AGENT.md."""
    from app.ui_layer.settings import profile_bundle

    agent_fs = tmp_path / "agent_file_system"
    agent_fs.mkdir()
    (agent_fs / "AGENT.md").write_text("# AGENT.md\ncurrent", encoding="utf-8")
    (agent_fs / "SOUL.md").write_text("# CraftBot", encoding="utf-8")
    (agent_fs / "ROLE.md").write_text("# Role\ndefault", encoding="utf-8")
    bundle = tmp_path / "profile"
    bundle.mkdir()
    (bundle / "AGENT.md").write_text("# AGENT.md\nfrom bundle", encoding="utf-8")
    (bundle / "SOUL.md").write_text("# Persona", encoding="utf-8")
    (bundle / "ROLE.md").write_text("# Role reference", encoding="utf-8")
    monkeypatch.setattr(profile_bundle, "AGENT_FILE_SYSTEM_PATH", agent_fs)

    result = profile_bundle._apply_md_files(bundle, mode)

    assert ("AGENT.md" in result) is agent_md_applied
    agent_md = (agent_fs / "AGENT.md").read_text(encoding="utf-8")
    assert agent_md.endswith("from bundle" if agent_md_applied else "current")
    assert "SOUL.md" in result and "ROLE.md" in result
    assert (agent_fs / "SOUL.md").read_text(encoding="utf-8") == "# Persona"
    assert (agent_fs / "ROLE.md").read_text(encoding="utf-8") == "# Role reference"


# ── The download deadline ───────────────────────────────────────────────────


@pytest.fixture
def local_server(monkeypatch):
    """Serves a request handler on 127.0.0.1; no network, no download cache."""
    import http.server
    import threading

    from app import downloads

    monkeypatch.setattr(downloads, "cache_dir", lambda: None)
    servers = []

    def serve(handler):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}/bundle.craftbot"

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


def _timed_download(url, tmp_path, **kwargs):
    import time

    from app import downloads

    started = time.monotonic()
    with pytest.raises(OSError):  # TimeoutError and socket timeouts are OSErrors
        downloads.download(url, str(tmp_path / "bundle.craftbot"), **kwargs)
    return time.monotonic() - started


def test_a_trickling_download_stops_at_its_deadline(local_server, tmp_path):
    import http.server
    import time

    class Trickle(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "100000")
            self.end_headers()
            try:
                for _ in range(1000):  # one byte every 0.1 s: never a stall
                    self.wfile.write(b"x")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass

        def log_message(self, *args):
            pass

    elapsed = _timed_download(
        local_server(Trickle), tmp_path, timeout=5, deadline_seconds=1.5
    )
    assert 1.5 <= elapsed < 3


def test_a_server_that_never_answers_is_not_retried_past_the_deadline(
    local_server, tmp_path
):
    import http.server
    import time

    class Silent(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            time.sleep(10)

        def log_message(self, *args):
            pass

    # Without a deadline: 3 attempts of `timeout` each, plus 1 s and 2 s pauses.
    elapsed = _timed_download(
        local_server(Silent), tmp_path, timeout=5, deadline_seconds=1.5
    )
    assert elapsed < 3


def test_an_unpinned_bundle_or_plain_http_source_is_refused(monkeypatch):
    assert agent_bundles.install_bundle("no-such-agent")["success"] is False

    data = dict(agent_bundles.catalog())
    data["source"] = dict(
        data["source"], url_template="http://example.com/{slug}.craftbot"
    )
    monkeypatch.setattr(agent_bundles, "catalog", lambda: data)
    assert agent_bundles.bundle_url("research-analyst") is None
    assert agent_bundles.install_bundle("research-analyst")["success"] is False
