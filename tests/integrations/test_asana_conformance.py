"""Asana provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: names and
links to ids, Markdown to Asana's own HTML, custom fields, dates, plans and
file transfer.
"""

from __future__ import annotations

from xml.etree import ElementTree

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.asana import AsanaProvider
from craftos_integrations.providers.asana._rich import to_html
from craftos_integrations.providers.asana.client import when

from ._fake_api import FakeApi, check_inputs, error
from .conformance import ProviderConformance

V = "/api/1.0"
SPACE = "900000"
CRED = {
    "access_token": "2/1",
    "user_id": "700001",
    "email": "ada@acme.com",
    "workspace_id": SPACE,
    "workspace": "Acme",
}
ME = {
    "gid": "700001",
    "name": "Ada",
    "email": "ada@acme.com",
    "workspaces": [{"gid": SPACE, "name": "Acme"}, {"gid": "900001", "name": "Side"}],
}
PRIORITY = {
    "gid": "110001",
    "name": "Priority",
    "resource_subtype": "enum",
    "enum_options": [
        {"gid": "220001", "name": "High", "enabled": True},
        {"gid": "220002", "name": "Old", "enabled": False},
    ],
}
FIELDS = [
    PRIORITY,
    {"gid": "110002", "name": "Budget", "resource_subtype": "number"},
    {"gid": "110003", "name": "Go live", "resource_subtype": "date"},
    {"gid": "110004", "name": "Reviewers", "resource_subtype": "people"},
]
T = "120001"


def d(value, **more):
    return {"data": value, **more}


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    fake.on("GET", f"{V}/users/me", d(ME))
    fake.on(
        "GET", f"{V}/tasks/{T}", d({"gid": T, "name": "T", "custom_fields": FIELDS})
    )
    fake.on(
        "GET",
        f"{V}/projects/130001/custom_field_settings",
        d([{"custom_field": f} for f in FIELDS]),
    )
    fake.on(
        "GET",
        f"{V}/projects/130001/sections",
        d([{"gid": "140001", "name": "To do"}, {"gid": "140002", "name": "Doing"}]),
    )
    fake.names = {
        ("project", "site"): [{"gid": "130001", "name": "Site"}],
        ("user", "Bob"): [{"gid": "700002", "name": "Bob", "email": "bob@acme.com"}],
    }

    def typeahead(request):
        ask = request.url.params
        return d(fake.names.get((ask["resource_type"], ask["query"]), []))

    fake.on("GET", f"{V}/workspaces/{SPACE}/typeahead", typeahead)
    return fake


@pytest.fixture
def asana(api):
    return AsanaProvider().build_client(dict(CRED), lambda _c: None)


class TestAsanaConformance(ProviderConformance):
    provider = AsanaProvider()
    credential_fixtures = [CRED, {"user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(AsanaProvider())


def test_connect_in_the_first_or_the_named_workspace(api):
    provider = AsanaProvider()
    good, message, credential = provider.verify_token({"access_token": "2/1"})
    assert good and message == "Asana connected: ada@acme.com in Acme"
    assert api.calls[0].headers["authorization"] == "Bearer 2/1"
    assert provider.identity_of(credential) == f"{SPACE}:700001"
    ask = {"access_token": "2/1", "workspace": "side"}
    assert provider.verify_token(ask)[2]["workspace_id"] == "900001"
    ask["workspace"] = "nope"
    assert provider.verify_token(ask)[1].endswith("There are: Acme, Side.")
    api.on(
        "GET", f"{V}/users/me", error(401, {"errors": [{"message": "Not Authorized"}]})
    )
    assert "did not accept the personal access token" in provider.verify_token(ask)[1]


def test_one_click_needs_the_app(monkeypatch):
    provider = AsanaProvider()
    monkeypatch.delenv("ASANA_SHARED_CLIENT_ID", raising=False)
    assert provider_metadata(provider)["auth_type"] == "token"
    monkeypatch.setenv("ASANA_SHARED_CLIENT_ID", "app")
    monkeypatch.setenv("ASANA_SHARED_CLIENT_SECRET", "s")
    assert provider_metadata(provider)["auth_type"] == "both"


# ── Markdown to Asana's HTML ────────────────────────────────────────────


@pytest.mark.parametrize(
    "given, body",
    [
        ("Hi **you** and *me*", "Hi <strong>you</strong> and <em>me</em>"),
        ("a < b & c", "a &lt; b &amp; c"),
        ("2 * 3 * 4 snake_case_name", "2 * 3 * 4 snake_case_name"),
        ("`a*b*c` ~~x~~", "<code>a*b*c</code> <s>x</s>"),
        (
            "[a & b](https://x.y/?a=1&b=2)",
            '<a href="https://x.y/?a=1&amp;b=2">a &amp; b</a>',
        ),
        ("- a\n- b\n\nend", "<ul><li>a</li><li>b</li></ul>\nend"),
        ("1. a\n2. b", "<ol><li>a</li><li>b</li></ol>"),
        ("- a\n  - b\n- c", "<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>"),
        ("```py\na < b\n```", "<pre>a &lt; b</pre>"),
        ("> said", "<blockquote>said</blockquote>"),
        ("# Plan\ntext", "<strong>Plan</strong>\ntext"),
    ],
)
def test_markdown(given, body):
    made = to_html(given)
    assert made == f"<body>{body}</body>"
    ElementTree.fromstring(made)  # Asana refuses anything that is not XML


def test_headings_only_where_asana_takes_them():
    made = to_html("# One\n## Two\n---\nx", headings=True)
    assert made == "<body><h1>One</h1><h2>Two</h2><hr/>x</body>"


def test_hard_markdown_stays_valid_xml():
    text = "**a *b** c* <b> [x](javascript:1)\n- 1\n   1. 2\n* 3\n#no\n**\n```\nopen"
    ElementTree.fromstring(to_html(text))


def test_dates():
    assert when("due", "2027-01-15") == {"due_on": "2027-01-15"}
    assert when("due", "none") == {"due_on": None}
    assert when("due", None) == {}
    timed = when("due", "2027-01-15T14:00:00Z")["due_at"]
    assert timed[:10] in ("2027-01-15", "2027-01-16") and timed[-6] in "+-"
    with pytest.raises(ValueError, match="is not a date"):
        when("due", "Friday")


# ── names, links, errors ────────────────────────────────────────────────


@pytest.mark.parametrize(
    "kind, given, found",
    [
        ("project", "https://app.asana.com/1/900/project/130009/list/5", "130009"),
        ("project", "https://app.asana.com/0/130009/120009", "130009"),
        ("task", "https://app.asana.com/0/130009/120009/f", "120009"),
        ("task", "https://app.asana.com/1/900/project/130009/task/120009", "120009"),
        ("user", "Me", "me"),
        ("user", "Bob@acme.com", "bob@acme.com"),
        ("user", "Bob", "700002"),
    ],
)
def test_ids_from_links_and_names(asana, kind, given, found):
    assert asana._find(kind, given, SPACE) == found


def test_tasks_are_not_named(api, asana):
    api.on("GET", f"{V}/workspaces/{SPACE}/tasks/custom_id/ENG-12", d({"gid": T}))
    assert asana._task("ENG-12", SPACE) == T
    with pytest.raises(ValueError, match="no task id or link"):
        asana._task("Write the post", SPACE)


def test_unclear_names_are_listed(api, asana):
    api.names[("project", "site")] = [
        {"gid": "1", "name": "Site A"},
        {"gid": "2", "name": "Site B"},
    ]
    with pytest.raises(ValueError, match=r"Several match .*Site A \(1\); Site B \(2\)"):
        asana.get_project("site")
    with pytest.raises(ValueError, match="finds no project 'x'"):
        asana.get_project("x")


def test_a_paid_feature_says_so(api, asana):
    path = f"{V}/workspaces/{SPACE}/tasks/search"
    api.on("GET", path, error(402, {"errors": [{"message": "Payment Required"}]}))
    with pytest.raises(ValueError, match="needs a paid Asana plan"):
        asana.search_tasks(text="x")


# ── tasks ───────────────────────────────────────────────────────────────


def test_my_open_tasks(api, asana):
    row = {
        "gid": T,
        "name": "Write",
        "resource_subtype": "default_task",
        "assignee": {"gid": "1", "name": "Ada"},
        "memberships": [
            {"project": {"name": "Site"}, "section": {"name": "Doing"}},
            {"project": {"name": "Blog"}, "section": {"name": "Untitled section"}},
        ],
        "custom_fields": [{"name": "Priority", "display_value": "High"}],
    }
    api.on("GET", f"{V}/tasks", d([row], next_page={"offset": "o2"}))
    result = asana.list_tasks()["result"]
    assert result["next"] == "o2"
    assert result["tasks"][0]["projects"] == ["Site / Doing", "Blog"]
    assert result["tasks"][0]["fields"] == {"Priority": "High"}
    sent = api.query()
    assert sent["assignee"] == "me" and sent["completed_since"] == "now"


def test_a_project_list_for_one_person_is_filtered_here(api, asana):
    rows = [
        {"gid": "1", "name": "a", "assignee": {"gid": "700002"}},
        {"gid": "2", "name": "b", "assignee": None},
    ]
    api.on("GET", f"{V}/projects/130001/tasks", d(rows))
    api.on("GET", f"{V}/users/700002", d({"gid": "700002"}))
    result = asana.list_tasks(project="site", assignee="Bob")["result"]
    assert [t["id"] for t in result["tasks"]] == ["1"]
    with pytest.raises(ValueError, match="Give the project of the section"):
        asana.list_tasks(section="Doing")


def test_a_task_with_everything_around_it(api, asana):
    detail = {
        "gid": T,
        "name": "Write",
        "notes": "Text",
        "dependencies": [{"gid": "5", "name": "Brief"}],
    }
    api.on("GET", f"{V}/tasks/{T}", d(detail))
    api.on("GET", f"{V}/tasks/{T}/subtasks", d([{"gid": "6", "name": "Sub"}]))
    talk = [
        {"gid": "7", "resource_subtype": "comment_added", "text": "Hi"},
        {"gid": "8", "resource_subtype": "assigned", "text": "assigned"},
    ]
    api.on("GET", f"{V}/tasks/{T}/stories", d(talk))
    api.on("GET", f"{V}/attachments", d([{"gid": "9", "name": "a.pdf"}]))
    task = asana.get_task(T)["result"]
    assert task["description"] == "Text" and task["waiting_on"][0]["name"] == "Brief"
    assert [c["text"] for c in task["comments"]] == ["Hi"]
    assert task["files"] == [{"id": "9", "name": "a.pdf"}]


def test_create_in_a_section_with_custom_fields(api, asana):
    api.on("POST", f"{V}/tasks", d({"gid": T, "name": "Write"}))
    api.on("POST", f"{V}/sections/140002/addTask", d({}))
    asana.create_task(
        "Write",
        project="site",
        section="doing",
        description="**Now**",
        assignee="Bob",
        due="2027-01-15",
        fields={
            "priority": "high",
            "Budget": 5,
            "Go live": "2027-02-01",
            "Reviewers": ["me"],
        },
    )
    assert api.json(-2)["data"] == {
        "name": "Write",
        "html_notes": "<body><strong>Now</strong></body>",
        "assignee": "700002",
        "due_on": "2027-01-15",
        "resource_subtype": "default_task",
        "projects": ["130001"],
        "custom_fields": {
            "110001": "220001",
            "110002": 5,
            "110003": {"date": "2027-02-01"},
            "110004": ["me"],
        },
    }
    assert api.json()["data"] == {"task": T}


def test_a_task_without_a_project_is_the_users_own(api, asana):
    api.on("POST", f"{V}/tasks", d({"gid": T}))
    asana.create_task("Write")
    sent = api.json()["data"]
    assert sent["assignee"] == "me" and sent["workspace"] == SPACE
    with pytest.raises(ValueError, match="belong to a project"):
        asana.create_task("Write", fields={"Priority": "High"})


def test_wrong_custom_fields_are_named(asana):
    with pytest.raises(ValueError, match="no custom field 'Size'. There are: Priority"):
        asana.update_task(T, fields={"Size": 1})
    with pytest.raises(
        ValueError, match="'Old' is no option of Priority. There are: high"
    ):
        asana.update_task(T, fields={"Priority": "Old"})


def test_clearing_and_moving_under_a_parent(api, asana):
    api.on("PUT", f"{V}/tasks/{T}", d({"gid": T}))
    api.on("POST", f"{V}/tasks/{T}/setParent", d({}))
    asana.update_task(
        T, due="none", assignee="none", fields={"Priority": None, "Reviewers": "none"}
    )
    assert api.json()["data"] == {
        "assignee": None,
        "due_on": None,
        "custom_fields": {"110001": None, "110004": []},
    }
    asana.update_task(T, parent="120002")
    assert [c for c in api.paths() if c.startswith("POST")] == [
        f"POST {V}/tasks/{T}/setParent"
    ]
    with pytest.raises(ValueError, match="at least one thing"):
        asana.update_task(T)


# ── the rest ────────────────────────────────────────────────────────────


def test_a_mention_goes_first_with_the_persons_id(api, asana):
    api.on("POST", f"{V}/tasks/{T}/stories", d({"gid": "7", "text": "@Ada Hi"}))
    asana.add_comment(T, "Hi", mention=["me"])
    sent = api.json()["data"]
    assert sent == {"html_text": '<body><a data-asana-gid="700001"/> Hi</body>'}


def test_a_project_needs_a_team_only_when_there_are_several(api, asana):
    api.on("POST", f"{V}/projects", d({"gid": "130002", "name": "New"}))
    api.on("POST", f"{V}/projects/130002/sections", d({}))
    api.on("GET", f"{V}/users/me/teams", d([{"gid": "150001", "name": "Marketing"}]))
    asana.create_project("New", sections=["A", "B"], view="board")
    made = next(n for n, c in enumerate(api.calls) if c.url.path == f"{V}/projects")
    assert api.json(made)["data"]["team"] == "150001"
    assert [api.json(n)["data"]["name"] for n in (-2, -1)] == ["A", "B"]
    two = [{"gid": "1", "name": "A"}, {"gid": "2", "name": "B"}]
    api.on("GET", f"{V}/users/me/teams", d(two))
    with pytest.raises(ValueError, match="The user is in: A, B"):
        asana.create_project("New")


def test_a_project_without_custom_fields_on_a_free_plan(api, asana):
    api.on("GET", f"{V}/projects/130001", d({"gid": "130001", "name": "Site"}))
    api.on("GET", f"{V}/projects/130001/task_counts", d({"num_incomplete_tasks": 3}))
    api.on("GET", f"{V}/projects/130001/custom_field_settings", error(402))
    found = asana.get_project("site")["result"]
    assert found["tasks_open"] == 3 and "fields" not in found
    assert [s["name"] for s in found["sections"]] == ["To do", "Doing"]


def test_a_goal_gets_the_current_period_and_its_measure(api, asana):
    periods = [
        {
            "gid": "1",
            "display_name": "FY27",
            "start_on": "2027-01-01",
            "end_on": "2027-12-31",
        },
        {
            "gid": "2",
            "display_name": "Q2 FY27",
            "start_on": "2027-04-01",
            "end_on": "2027-06-30",
        },
    ]
    api.on("GET", f"{V}/time_periods", d(periods))
    api.on("POST", f"{V}/goals", d({"gid": "g1", "name": "G"}))
    api.on("POST", f"{V}/goals/g1/setMetric", d({"gid": "g1", "name": "G"}))
    asana.create_goal("G", due="2027-05-01", target=10000, start_value=5000)
    assert api.json(-2)["data"]["time_period"] == "2"
    assert api.json()["data"]["target_number_value"] == 10000
    with pytest.raises(ValueError, match="no period 'Q9'. There are: FY27, Q2 FY27"):
        asana.create_goal("G", period="Q9")


def test_time_defaults_to_the_user(api, asana):
    rows = [{"gid": "1", "duration_minutes": 30}, {"gid": "2", "duration_minutes": 15}]
    api.on("GET", f"{V}/time_tracking_entries", d(rows))
    assert asana.list_time()["result"]["total_minutes"] == 45
    assert api.query()["user"] == "me"
    asana.list_time(task=T)
    assert "user" not in api.query() and api.query()["task"] == T


def test_files_up_and_down(api, asana, tmp_path):
    brief = tmp_path / "brief.txt"
    brief.write_text("hello")
    api.on("POST", f"{V}/attachments", d({"gid": "9", "name": "brief.txt"}))
    asana.upload_file(str(brief), task=T)
    body = api.calls[-1].content
    assert b'name="parent"\r\n\r\n120001' in body and b'filename="brief.txt"' in body
    signed = {"gid": "9", "name": "brief.txt", "download_url": "https://files.test/x"}
    api.on("GET", f"{V}/attachments/9", d(signed))
    api.on("GET", "https://files.test/x", httpx.Response(200, content=b"hello"))
    saved = asana.download_file("9", str(tmp_path))["result"]["file"]
    assert saved.endswith("brief (1).txt")
    assert "authorization" not in api.calls[-1].headers
    api.on("GET", f"{V}/attachments/9", d({"gid": "9", "host": "gdrive"}))
    with pytest.raises(ValueError, match="kept in gdrive"):
        asana.download_file("9", str(tmp_path))
