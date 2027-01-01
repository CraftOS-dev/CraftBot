"""ClickUp provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: names and
links to ids, dates, custom fields, the two meanings of 401, rate limits and
paging.
"""

from __future__ import annotations

import time

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.clickup import ClickUpProvider
from craftos_integrations.providers.clickup.client import (
    field_value,
    from_ms,
    lean_task,
    to_ms,
)

from ._fake_api import FakeApi, Seq, check_inputs, error
from .conformance import ProviderConformance

CRED = {
    "access_token": "pk_1",
    "user_id": "7",
    "email": "ada@acme.com",
    "workspace_id": "900",
    "workspace": "Acme",
}
ADA = {"id": 7, "username": "Ada Lovelace", "email": "ada@acme.com"}
BOB = {"id": 8, "username": "Bob Stone", "email": "bob@acme.com"}
TEAMS = {
    "teams": [
        {"id": "900", "name": "Acme", "members": [{"user": ADA}, {"user": BOB}]},
        {"id": "901", "name": "Side", "members": [{"user": ADA}]},
    ]
}
FIELDS = [
    {
        "id": "f1",
        "name": "Channel",
        "type": "drop_down",
        "type_config": {
            "options": [{"id": "o1", "name": "Newsletter", "orderindex": 0}]
        },
    },
    {
        "id": "f2",
        "name": "Topics",
        "type": "labels",
        "type_config": {"options": [{"id": "l1", "label": "AI"}]},
    },
    {"id": "f3", "name": "Go live", "type": "date"},
    {"id": "f4", "name": "Budget", "type": "currency"},
    {"id": "f5", "name": "Reviewer", "type": "users"},
]
TASK = {
    "id": "86b4x2k9m",
    "name": "Write",
    "list": {"id": "11", "name": "Blog"},
    "custom_fields": FIELDS,
}


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    fake.on("GET", "/api/v2/team", TEAMS)
    fake.on("GET", "/api/v2/user", {"user": ADA})
    fake.on(
        "GET",
        "/api/v2/team/900/space",
        {"spaces": [{"id": "1", "name": "Marketing"}, {"id": "2", "name": "Sales"}]},
    )
    fake.on(
        "GET",
        "/api/v2/space/1/folder",
        {
            "folders": [
                {"id": "5", "name": "2027", "lists": [{"id": "11", "name": "Blog"}]}
            ]
        },
    )
    fake.on("GET", "/api/v2/space/1/list", {"lists": [{"id": "12", "name": "Ideas"}]})
    fake.on("GET", "/api/v2/space/2/folder", {"folders": []})
    fake.on("GET", "/api/v2/space/2/list", {"lists": [{"id": "13", "name": "Ideas"}]})
    fake.on("GET", "/api/v2/list/11/field", {"fields": FIELDS})
    fake.on("GET", "/api/v2/task/86b4x2k9m", TASK)
    return fake


@pytest.fixture
def clickup(api):
    return ClickUpProvider().build_client(dict(CRED), lambda _c: None)


class TestClickUpConformance(ProviderConformance):
    provider = ClickUpProvider()
    credential_fixtures = [CRED, {"user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(ClickUpProvider())


def test_connect_in_the_first_or_the_named_workspace(api):
    provider = ClickUpProvider()
    good, message, credential = provider.verify_token({"api_token": " pk_1 "})
    assert good and message == "ClickUp connected: ada@acme.com in Acme"
    assert api.calls[0].headers["authorization"] == "pk_1"
    assert provider.identity_of(credential) == "900:7"
    good, _message, credential = provider.verify_token(
        {"api_token": "pk_1", "workspace": "side"}
    )
    assert good and credential["workspace_id"] == "901"
    refused = provider.verify_token({"api_token": "pk_1", "workspace": "Nope"})
    assert refused[1] == "There is no Workspace 'Nope'. There are: Acme, Side."
    api.on(
        "GET",
        "/api/v2/user",
        error(401, {"err": "Token invalid", "ECODE": "OAUTH_025"}),
    )
    assert (
        "did not accept the API token" in provider.verify_token({"api_token": "x"})[1]
    )


def test_one_click_needs_the_app(api, monkeypatch):
    provider = ClickUpProvider()
    monkeypatch.delenv("CLICKUP_SHARED_CLIENT_ID", raising=False)
    assert provider_metadata(provider)["auth_type"] == "token"
    monkeypatch.setenv("CLICKUP_SHARED_CLIENT_ID", "app")
    assert provider_metadata(provider)["auth_type"] == "token"
    monkeypatch.setenv("CLICKUP_SHARED_CLIENT_SECRET", "s")
    assert provider_metadata(provider)["auth_type"] == "both"
    flow = provider.sign_in.flow("app")
    url = flow._build_auth_url()[0]
    assert url.startswith("https://app.clickup.com/api?client_id=app")
    assert "code_challenge" not in url
    api.on("POST", "/api/v2/oauth/token", {"access_token": "t"})
    assert flow._exchange_token_sync("c1", {"client_id": "app"})["access_token"] == "t"
    sent = api.json()  # ClickUp documents JSON only
    assert [sent[k] for k in ("client_id", "client_secret", "code")] == [
        "app",
        "s",
        "c1",
    ]


# ── values ──────────────────────────────────────────────────────────────


def test_dates_go_both_ways():
    day, timed = to_ms("2027-01-15")
    assert not timed and from_ms(day) == "2027-01-15"
    moment, timed = to_ms("2027-01-15T14:00:00Z")
    assert timed and moment == 1800021600000
    assert to_ms("1800021600000") == (1800021600000, True)
    assert from_ms(None) is None and from_ms("x") is None
    with pytest.raises(ValueError, match="is not a date"):
        to_ms("tomorrow")


def test_custom_fields_read_as_people_see_them():
    shown = [
        field_value({**FIELDS[0], "value": 0}),
        field_value({**FIELDS[1], "value": ["l1"]}),
        field_value({**FIELDS[4], "value": [ADA]}),
        field_value({**FIELDS[3], "value": None}),
    ]
    assert shown == ["Newsletter", ["AI"], ["Ada Lovelace"], None]
    task = lean_task({**TASK, "custom_fields": [{**FIELDS[0], "value": 0}]})
    assert task["fields"] == {"Channel": "Newsletter"} and task["list"] == "Blog"
    # ClickUp's own examples also show a bare number and a single field.
    for priority in ({"id": "1", "priority": "urgent"}, 1):
        field = {**FIELDS[0], "value": 0}
        task = lean_task({**TASK, "priority": priority, "custom_fields": field})
        assert (
            task["priority"] == "urgent" and task["fields"]["Channel"] == "Newsletter"
        )
    assert "priority" not in lean_task({**TASK, "priority": None})


# ── errors and limits ───────────────────────────────────────────────────


def test_401_means_a_dead_token_or_no_access(api, clickup):
    api.on(
        "GET",
        "/api/v2/task/x1",
        error(401, {"err": "Team not authorized", "ECODE": "OAUTH_027"}),
    )
    with pytest.raises(ValueError, match="has no access to it"):
        clickup.get_task("x1")
    api.on(
        "GET",
        "/api/v2/task/x1",
        error(401, {"err": "Token invalid", "ECODE": "OAUTH_025"}),
    )
    with pytest.raises(ValueError, match="Reconnect ClickUp"):
        clickup.get_task("x1")


def test_the_minute_limit_is_waited_for(api, clickup):
    soon = str(int(time.time()) + 40)
    limited = error(429, {"err": "Rate limit reached"}, x_ratelimit_reset=soon)
    api.on("DELETE", "/api/v2/comment/9", Seq([limited, {}]))
    assert clickup.delete_comment("9")["ok"]
    assert 35 < api.pauses[0] <= 41


# ── names, links and ids ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "given, found",
    [
        ("blog", "11"),
        ("Marketing/Ideas", "12"),
        ("https://app.clickup.com/900/v/li/77", "77"),
        ("77", "77"),
    ],
)
def test_lists_by_name_path_link_or_id(clickup, given, found):
    assert clickup._find("list", given, "900") == found


def test_equal_and_unknown_names(api, clickup):
    with pytest.raises(
        ValueError, match=r"Several match 'Ideas'.*Sales / Ideas \(id 13\)"
    ):
        clickup._find("list", "Ideas", "900")
    with pytest.raises(ValueError, match=r"no Space 'Legal'. There are: Marketing"):
        clickup._find("space", "Legal", "900")


def test_the_tree_is_kept_until_a_name_is_missing(api, clickup):
    clickup._find("list", "Blog", "900")
    before = len(api.calls)
    clickup._find("space", "Sales", "900")
    assert len(api.calls) == before
    api.on("GET", "/api/v2/space/2/list", {"lists": [{"id": "14", "name": "New"}]})
    assert clickup._find("list", "New", "900") == "14"


def test_people_by_name_email_or_me(clickup):
    given = ["me", "bob", "ada@acme.com", 9]
    assert clickup._people(given, "900") == [7, 8, 7, 9]
    with pytest.raises(ValueError, match=r"Nobody is called 'Eve'. There are: Ada"):
        clickup._person("Eve", "900")


def test_custom_ids_name_the_workspace(api, clickup):
    api.on("GET", "/api/v2/task/ENG-12", {**TASK, "custom_id": "ENG-12"})
    link = "https://app.clickup.com/t/900/ENG-12"
    assert clickup.get_task(link)["result"]["id"] == "ENG-12"
    assert api.query()["custom_task_ids"] == "true" and api.query()["team_id"] == "900"
    # Calls without custom ids get ClickUp's own.
    api.on("POST", "/api/v2/task/86b4x2k9m/merge", {})
    clickup.merge_tasks("ENG-12", ["https://app.clickup.com/t/86b4x2k01"])
    assert api.json() == {"source_task_ids": ["86b4x2k01"]}


# ── tasks ───────────────────────────────────────────────────────────────


def test_my_open_tasks_due_until_a_day(api, clickup):
    api.on("GET", "/api/v2/team/900/task", {"tasks": [TASK]})
    result = clickup.list_tasks(assignee="me", space="Sales", due_before="2027-01-15")
    assert result["result"]["tasks"][0]["id"] == "86b4x2k9m"
    sent = api.query()
    assert sent["assignees[]"] == "7" and sent["space_ids[]"] == "2"
    assert sent["include_closed"] == "false"
    # The whole day counts.
    assert from_ms(sent["due_date_lt"]).startswith("2027-01-16T00:00")


def test_words_read_on_until_enough_fits(api, clickup):
    other = [{"id": str(n), "name": "Other"} for n in range(100)]
    hit = {"id": "a", "name": "New landing page"}
    api.on("GET", "/api/v2/team/900/task", Seq([{"tasks": other}, {"tasks": [hit]}]))
    result = clickup.list_tasks(words="Landing page")["result"]
    assert [t["id"] for t in result["tasks"]] == ["a"] and "next_page" not in result
    assert api.query()["page"] == "1"
    api.on("GET", "/api/v2/team/900/task", {"tasks": other})
    result = clickup.list_tasks(limit=2)["result"]
    assert len(result["tasks"]) == 2 and result["more"].startswith("98 more fit")


def test_create_turns_names_and_fields_into_ids(api, clickup):
    api.on("POST", "/api/v2/list/11/task", TASK)
    clickup.create_task(
        "Write",
        "Blog",
        assignees=["Bob"],
        priority="high",
        due_date="2027-01-15",
        estimate_minutes=90,
        fields={
            "channel": "newsletter",
            "Topics": ["ai"],
            "Go live": "2027-01-20",
            "Budget": 5,
        },
    )
    sent = api.json()
    assert sent["assignees"] == [8] and sent["priority"] == 2
    assert sent["due_date_time"] is False and sent["time_estimate"] == 5400000
    assert sent["custom_fields"] == [
        {"id": "f1", "value": "o1"},
        {"id": "f2", "value": ["l1"]},
        {"id": "f3", "value": to_ms("2027-01-20")[0], "value_options": {"time": False}},
        {"id": "f4", "value": 5},
    ]


def test_wrong_fields_and_options_are_named(clickup):
    with pytest.raises(
        ValueError, match="no field 'Colour'. There are: Channel, Topics"
    ):
        clickup.create_task("x", "Blog", fields={"Colour": 1})
    with pytest.raises(
        ValueError, match="'Radio' is no option of Channel. There are: newsletter"
    ):
        clickup.create_task("x", "Blog", fields={"Channel": "Radio"})


def test_none_empties_dates_and_fields(api, clickup):
    api.on("PUT", "/api/v2/task/86b4x2k9m", TASK)
    clickup.update_task("86b4x2k9m", due_date="none", priority="none")
    assert api.json() == {"priority": None, "due_date": None}
    with pytest.raises(ValueError, match="at least one thing"):
        clickup.update_task("86b4x2k9m")
    api.on("DELETE", "/api/v2/task/86b4x2k9m/field/f4", {})
    api.on("POST", "/api/v2/task/86b4x2k9m/field/f5", {})
    result = clickup.set_task_fields("86b4x2k9m", {"Budget": None, "Reviewer": "Bob"})
    assert result["result"]["cleared"] == ["Budget"]
    assert api.json(-2) == {"value": {"add": [8], "rem": []}}


@pytest.mark.parametrize(
    "relation, key", [("waiting_on", "depends_on"), ("blocking", "dependency_of")]
)
def test_dependencies(api, clickup, relation, key):
    path = "/api/v2/task/a1/dependency"
    api.on("POST", path, {})
    api.on("DELETE", path, {})
    clickup.set_task_relation("a1", "b1", relation)
    assert api.json() == {key: "b1"}
    clickup.set_task_relation("a1", "b1", relation, related=False)
    assert api.query() == {key: "b1"}


# ── the rest ────────────────────────────────────────────────────────────


def test_comments_page_by_date_and_id(api, clickup):
    rows = [{"id": str(n), "date": "1", "comment_text": " Hi\n"} for n in range(25)]
    api.on("GET", "/api/v2/task/a1/comment", {"comments": rows})
    result = clickup.list_comments(task="a1")["result"]
    assert result["next"] == "1:24" and result["comments"][0]["text"] == "Hi"
    clickup.list_comments(task="a1", before="1:24")
    assert api.query() == {"start": "1", "start_id": "24"}
    with pytest.raises(ValueError, match="Give task or list"):
        clickup.list_comments()


def test_comments_are_markdown_except_on_lists(api, clickup):
    for path in ("/api/v2/task/a1/comment", "/api/v2/list/11/comment"):
        api.on("POST", path, {"id": 5})
    clickup.add_comment("**Hi**", task="a1", assignee="Bob")
    assert api.json() == {
        "comment_markdown": "**Hi**",
        "notify_all": False,
        "assignee": 8,
    }
    clickup.add_comment("Hi", list="Blog")
    assert api.json() == {"comment_text": "Hi", "notify_all": False}


def test_a_checklist_with_its_items(api, clickup):
    api.on("POST", "/api/v2/task/a1/checklist", {"checklist": {"id": "c1"}})
    done = {"checklist": {"items": [{"id": "i1", "name": "One", "resolved": False}]}}
    api.on("POST", "/api/v2/checklist/c1/checklist_item", done)
    result = clickup.add_checklist("a1", items=["One", "Two"])["result"]
    assert result["items"] == [{"id": "i1", "name": "One", "done": False}]
    assert len([c for c in api.calls if c.url.path.endswith("checklist_item")]) == 2


def test_time_totals_and_a_changed_length(api, clickup):
    entry = {"id": "1", "start": "1766973600000", "duration": "5400000"}
    api.on("GET", "/api/v2/team/900/time_entries", {"data": [entry, entry]})
    result = clickup.list_time(
        people=["me", "Bob"], start="2026-12-01", end="2026-12-31"
    )
    assert result["result"]["total_minutes"] == 180
    assert api.query()["assignee"] == "7,8"
    assert (
        from_ms(api.query()["start_date"])
        == "2026-12-01T00:00" + from_ms(api.query()["start_date"])[16:]
    )
    one = "/api/v2/team/900/time_entries/1"
    api.on("PUT", one, {})
    for data in (entry, [entry]):  # ClickUp documents both shapes
        api.on("GET", one, {"data": data})
        clickup.update_time("1", minutes=60)
        assert api.json() == {"start": 1766973600000, "end": 1766977200000}
    api.on("GET", one, {"data": {**entry, "duration": "-1766973600000"}})
    with pytest.raises(ValueError, match="still runs"):
        clickup.update_time("1", start="2026-12-29T10:00")


def test_a_running_timer(api, clickup):
    current = "/api/v2/team/900/time_entries/current"
    api.on(
        "GET",
        current,
        {"data": {"id": "1", "duration": "-1766973600000", "start": "1766973600000"}},
    )
    assert clickup.get_timer()["result"]["running"] is True
    api.on("GET", current, {"data": None})
    assert clickup.get_timer()["result"] == {"running": False}


def test_a_goal_keeps_what_was_not_changed(api, clickup):
    goal = {
        "id": "g",
        "name": "G",
        "due_date": "1800000000000",
        "description": "D",
        "color": "#111",
    }
    api.on("GET", "/api/v2/goal/g", {"goal": goal})
    api.on("PUT", "/api/v2/goal/g", {"goal": goal})
    clickup.update_goal("g", name="New", add_owners=["Bob"])
    assert api.json() == {
        "name": "New",
        "due_date": 1800000000000,
        "description": "D",
        "add_owners": [8],
        "rem_owners": [],
        "color": "#111",
    }


def test_a_doc_with_its_text(api, clickup):
    base = "/api/v3/workspaces/900/docs"
    api.on("POST", base, {"id": "d1"})
    api.on("POST", f"{base}/d1/pages", {"id": "p1", "name": "Plan"})
    result = clickup.create_doc("Plan", "# Plan", space="Sales")["result"]
    assert result["page_id"] == "p1" and result["url"].endswith("/900/v/dc/d1")
    made = next(n for n, c in enumerate(api.calls) if c.url.path == base)
    assert api.json(made)["parent"] == {"id": "2", "type": "SPACE"}
    assert api.json(made)["create_page"] is False
    page = {"id": "p1", "name": "Plan", "content": "# Plan", "pages": []}
    api.on("GET", f"{base}/d1/pages/p1", page)
    found = clickup.get_doc("https://app.clickup.com/900/v/dc/d1/p1")["result"]
    assert found == {"page_id": "p1", "name": "Plan", "content": "# Plan"}


def test_a_message_to_a_person_opens_the_direct_message(api, clickup):
    chat = "/api/v3/workspaces/900/chat"
    api.on("POST", f"{chat}/channels/direct_message", {"data": {"id": "dm"}})
    api.on(
        "POST",
        f"{chat}/channels/dm/messages",
        {"id": "m", "content": "Hi", "user_id": "7"},
    )
    sent = clickup.send_chat_message("Hi", people=["Bob"])["result"]
    assert api.json(-2) == {"user_ids": ["8"]}
    assert sent == {"id": "m", "by": "Ada Lovelace", "text": "Hi"}
    api.on("GET", f"{chat}/channels", {"data": [{"id": "c1", "name": "launch"}]})
    with pytest.raises(ValueError, match="no Channel 'x'. There are: launch"):
        clickup.send_chat_message("Hi", channel="x")


def test_a_file_goes_as_a_form(api, clickup, tmp_path):
    brief = tmp_path / "brief.txt"
    brief.write_text("hello")
    path = "/api/v2/task/a1/attachment"
    api.on("POST", path, {"id": "f", "title": "Brief", "url": "https://x/f"})
    assert clickup.attach_file("a1", str(brief), "Brief")["result"]["name"] == "Brief"
    assert b'name="attachment"; filename="Brief"' in api.calls[-1].content
    assert isinstance(api.calls[-1], httpx.Request)
