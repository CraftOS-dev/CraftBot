"""Linear provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: how names turn
into ids, GraphQL errors, rate limits, clearing fields, grouping by team, and
file transfer.
"""

from __future__ import annotations

import json

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.linear import LinearProvider
from craftos_integrations.providers.linear.client import (
    flat,
    issue_ref,
    name_filter,
    priority_of,
)

from ._fake_api import FakeApi, Seq, check_inputs, error
from .conformance import ProviderConformance

URL = "/graphql"
U1 = "11111111-1111-4111-8111-111111111111"
U2 = "22222222-2222-4222-8222-222222222222"
CRED = {
    "access_token": "lin_api_x",
    "user_id": "U-Ada",
    "email": "ada@acme.com",
    "workspace": "Acme",
}
TEAM = {"id": "team1", "key": "ENG", "name": "Engineering"}


def nodes(*rows):
    return {"nodes": list(rows), "pageInfo": {"hasNextPage": False}}


def data(**body):
    return {"data": body}


def failed(message="No", status=200, **extensions):
    body = {"data": None, "errors": [{"message": message, "extensions": extensions}]}
    return httpx.Response(status, json=body)


@pytest.fixture
def api(monkeypatch):
    return FakeApi(monkeypatch)


@pytest.fixture
def linear(api):
    """A client, and ``say`` to script the answers in order."""
    client = LinearProvider().build_client(dict(CRED), lambda _c: None)
    client.say = lambda *answers: api.on("POST", URL, Seq(answers))
    return client


class TestLinearConformance(ProviderConformance):
    provider = LinearProvider()
    credential_fixtures = [CRED, {"user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(LinearProvider())


ME = data(
    viewer={
        "id": "U-Ada",
        "name": "Ada",
        "email": "ada@acme.com",
        "teams": nodes(TEAM),
    },
    organization={"id": "O1", "name": "Acme", "urlKey": "acme"},
)


def test_connect_with_a_key(api, linear):
    linear.say(ME)
    provider = LinearProvider()
    good, message, credential = provider.verify_token({"api_key": " lin_api_new "})
    assert good and message == "Linear connected: ada@acme.com in Acme"
    assert api.calls[0].headers["authorization"] == "lin_api_new"
    assert provider.identity_of(credential) == "u-ada"
    assert provider.default_alias(credential) == "Acme"
    linear.say(failed(status=401, code="AUTHENTICATION_ERROR"))
    assert "did not accept the API key" in provider.verify_token({"api_key": "x"})[1]


def test_one_click_needs_the_app(monkeypatch):
    provider = LinearProvider()
    monkeypatch.delenv("LINEAR_SHARED_CLIENT_ID", raising=False)
    assert provider_metadata(provider)["auth_type"] == "token"
    monkeypatch.setenv("LINEAR_SHARED_CLIENT_ID", "app")
    assert provider_metadata(provider)["auth_type"] == "both"
    url = provider.sign_in.flow("app")._build_auth_url()[0]
    assert "scope=read%2Cwrite" in url and "prompt=consent" in url


def test_a_sign_in_token_goes_as_bearer(api):
    api.on("POST", URL, ME)
    client = LinearProvider().build_client({**CRED, "kind": "oauth"}, lambda _c: None)
    client.get_account()
    assert api.calls[0].headers["authorization"] == "Bearer lin_api_x"


# ── values ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "given", ["eng-12", " ENG-12 ", "https://linear.app/acme/issue/ENG-12/fix-it"]
)
def test_issue_references(given):
    assert issue_ref(given) == "ENG-12"


def test_values():
    assert issue_ref(U1) == U1
    with pytest.raises(ValueError, match="Say which issue"):
        issue_ref("")
    assert [priority_of(p) for p in ("High", 1, "none", None)] == [2, 1, 0, None]
    with pytest.raises(ValueError, match="urgent, high"):
        priority_of("soon")
    row = {"status": {"name": "Todo"}, "labels": nodes({"name": "Bug"}), "x": None}
    row["labels"].pop("pageInfo")
    assert flat(row) == {"status": "Todo", "labels": ["Bug"]}


def test_name_filters():
    link = "https://linear.app/acme/project/website-relaunch-1a2b3c4d5e6f/overview"
    assert name_filter("project", link) == {"slugId": {"eq": "1a2b3c4d5e6f"}}
    assert name_filter("user", "Me") == {"isMe": {"eq": True}}
    assert name_filter("cycle", "current") == {"isActive": {"eq": True}}
    assert name_filter("cycle", "12", "t1") == {
        "team": {"id": {"eq": "t1"}},
        "number": {"eq": 12},
    }
    # A label may also belong to the whole workspace.
    assert name_filter("label", "Bug", "t1")["team"]["or"][0] == {"null": True}


# ── names to ids ────────────────────────────────────────────────────────


def test_all_names_of_a_call_are_found_in_one_request(api, linear):
    linear.say(
        data(r0={"nodes": [TEAM]}),
        data(
            r0={"nodes": [{"id": "ada", "name": "Ada"}]},
            r1={"nodes": [{"id": "todo", "name": "Todo"}]},
            r2={"nodes": [{"id": "bug", "name": "Bug"}, {"id": "b2", "name": "Debug"}]},
        ),
        data(done={"success": True, "issue": {"id": "ENG-1", "title": "T"}}),
    )
    result = linear.create_issue(
        "T", team="eng", assignee="Ada", status="todo", labels=["bug"], priority="high"
    )
    assert result["result"] == {"id": "ENG-1", "title": "T"}
    assert len(api.calls) == 3
    assert api.json()["variables"]["input"] == {
        "title": "T",
        "priority": 2,
        "assigneeId": "ada",
        "stateId": "todo",
        "labelIds": ["bug"],
        "teamId": "team1",
    }


def test_an_unknown_name_answers_with_the_names_there_are(linear):
    linear.say(data(r0=nodes()), data(rows=nodes({"key": "ENG"}, {"key": "OPS"})))
    with pytest.raises(ValueError, match=r"no team 'X'. There are: ENG, OPS\."):
        linear.get_team("X")


def test_several_matches_are_listed_and_an_exact_one_wins(linear):
    both = [{"id": "p1", "name": "Site"}, {"id": "p2", "name": "Site shop"}]
    linear.say(data(r0=nodes(*both)))
    assert linear._id("project", "site") == "p1"
    with pytest.raises(ValueError, match=r"Several match .*Site \(id p1\), Site shop"):
        linear._id("project", "sit")
    linear.say(data(r0=nodes(both[1])))
    assert linear._id("project", "sh") == "p2"


def test_ids_need_no_request(api, linear):
    assert linear._ids({"a": ("project", U1), "b": ("user", "")}) == {"a": U1}
    assert api.calls == []


def test_the_team_may_be_left_out_when_there_is_only_one(api, linear):
    done = data(done={"success": True, "issue": {"id": "ENG-1"}})
    linear.say(data(viewer={"id": "u", "teams": nodes(TEAM)}), done)
    linear.create_issue("T")
    assert api.json()["variables"]["input"]["teamId"] == "team1"
    two = nodes(TEAM, {"id": "t2", "key": "OPS", "name": "Operations"})
    linear.say(data(viewer={"id": "u", "teams": two}))
    with pytest.raises(ValueError, match=r"ENG \(Engineering\), OPS \(Operations\)"):
        linear.create_issue("T")


# ── errors and limits ───────────────────────────────────────────────────


def test_errors_use_the_words_for_people(linear):
    linear.say(failed("Entity not found", userPresentableMessage="Could not find it."))
    with pytest.raises(ValueError, match=r"^Could not find it\.$"):
        linear.get_issue("ENG-1")
    linear.say(failed("Bad field", 400))
    with pytest.raises(ValueError, match="^Bad field$"):
        linear.get_issue("ENG-1")
    linear.say(data(done={"success": False}))
    with pytest.raises(ValueError, match="did not make the change"):
        linear.delete_issue("ENG-1")


def test_a_rate_limit_is_waited_for_unless_the_hour_is_used_up(api, linear):
    limited = failed("Too many", 400, code="RATELIMITED")
    linear.say(limited, data(done={"success": True}))
    assert linear.delete_issue("ENG-1")["ok"] and api.pauses == [1.0]
    empty = failed("Too many", 400, code="RATELIMITED")
    empty.headers["x-ratelimit-requests-remaining"] = "0"
    empty.headers["x-ratelimit-requests-reset"] = "99999999999999"
    linear.say(empty)
    with pytest.raises(ValueError, match="allows no more requests now"):
        linear.delete_issue("ENG-1")


def test_a_change_is_not_repeated_after_a_fault(api, linear):
    linear.say(error(502))
    with pytest.raises(ValueError):
        linear.delete_issue("ENG-1")
    assert len(api.calls) == 1
    linear.say(error(502), data(issue={"id": "ENG-1"}))
    assert linear.get_issue("ENG-1")["ok"]


# ── issues ──────────────────────────────────────────────────────────────


def test_listing_open_issues_of_a_person(api, linear):
    page = {
        "nodes": [{"id": "ENG-1"}],
        "pageInfo": {"hasNextPage": True, "endCursor": "c"},
    }
    linear.say(data(r0=nodes({"id": "ada", "name": "Ada"})), data(rows=page))
    result = linear.list_issues(assignee="Ada", label="Bug", due_before="2027-01-01")
    assert result["result"] == {"issues": ["ENG-1"], "next": "c"}
    assert api.json()["variables"]["filter"] == {
        "assignee": {"id": {"eq": "ada"}},
        "state": {"type": {"nin": ["completed", "canceled", "duplicate"]}},
        "labels": {"some": {"name": {"eqIgnoreCase": "Bug"}}},
        "dueDate": {"lte": "2027-01-01"},
    }


@pytest.mark.parametrize(
    "status, state",
    [
        ("started", {"type": {"eq": "started"}}),
        ("In Review", {"name": {"eqIgnoreCase": "In Review"}}),
        ("all", None),
    ],
)
def test_statuses_are_types_or_names(api, linear, status, state):
    linear.say(data(rows=nodes()))
    linear.list_issues(status=status, assignee="nobody")
    filter = api.json()["variables"]["filter"]
    assert filter.get("state") == state and filter["assignee"] == {"null": True}


ROW = {"id": U1, "team": {"id": "team1"}, "project": {"id": "p1"}}


def test_none_clears_a_field_and_a_milestone_is_looked_up_in_the_project(api, linear):
    linear.say(
        data(i0=ROW),
        data(r0=nodes({"id": "m1", "name": "Beta"})),
        data(done={"success": True, "issue": {"id": "ENG-1"}}),
    )
    linear.update_issue(
        "ENG-1", assignee="none", due_date="none", parent="eng-9", milestone="Beta"
    )
    assert api.json(1)["variables"]["f0"]["project"] == {"id": {"eq": "p1"}}
    assert api.json()["variables"] == {
        "id": U1,
        "input": {
            "assigneeId": None,
            "dueDate": None,
            "parentId": "ENG-9",
            "projectMilestoneId": "m1",
        },
    }


def test_labels_replace_or_add(api, linear):
    done = data(done={"success": True, "issue": {"id": "ENG-1"}})
    linear.say(data(i0=ROW), data(r0=nodes({"id": "bug", "name": "Bug"})), done)
    linear.update_issue("ENG-1", add_labels=["Bug"])
    assert api.json()["variables"]["input"] == {"addedLabelIds": ["bug"]}
    linear.say(data(i0=ROW), done)
    linear.update_issue("ENG-1", labels=[])
    assert api.json()["variables"]["input"] == {"labelIds": []}
    linear.say(data(i0=ROW))
    with pytest.raises(ValueError, match="at least one thing"):
        linear.update_issue("ENG-1")


def test_a_move_uses_the_statuses_of_the_new_team(api, linear):
    linear.say(
        data(i0=ROW),
        data(r0=nodes({"id": "t2", "key": "OPS"})),
        data(r0=nodes({"id": "s2", "name": "Todo"})),
        data(done={"success": True, "issue": {"id": "OPS-1"}}),
    )
    linear.update_issue("ENG-1", new_team="OPS", status="Todo")
    assert api.json(2)["variables"]["f0"]["team"] == {"id": {"eq": "t2"}}
    assert api.json()["variables"]["input"] == {"stateId": "s2", "teamId": "t2"}


def test_a_batch_travels_per_team_after_all_names_are_known(api, linear):
    other = {"id": U2, "team": {"id": "t2"}, "project": None}
    done = data(done={"success": True, "issues": [{"id": "X-1"}]})
    linear.say(
        data(i0=ROW, i1=other),
        data(r0=nodes({"id": "s1", "name": "Done"})),
        data(r0=nodes({"id": "s2", "name": "Done"})),
        done,
    )
    result = linear.update_issues(["ENG-1", "OPS-1"], status="Done")
    assert result["result"] == {"issues": ["X-1", "X-1"]}
    sent = [api.json(n)["variables"] for n in (3, 4)]
    assert sent == [
        {"ids": [U1], "input": {"stateId": "s1"}},
        {"ids": [U2], "input": {"stateId": "s2"}},
    ]


def test_creating_many_checks_them_first(api, linear):
    with pytest.raises(ValueError, match="needs a title"):
        linear.create_issues([{"title": "a"}, {"description": "b"}])
    with pytest.raises(ValueError, match="1 to 50"):
        linear.create_issues([])
    assert api.calls == []
    linear.say(
        data(r0=nodes(TEAM)), data(done={"success": True, "issues": [{"id": "ENG-1"}]})
    )
    linear.create_issues([{"title": "a"}, {"title": "b"}], team="ENG")
    assert api.json()["variables"]["input"]["issues"] == [
        {"title": "a", "teamId": "team1"},
        {"title": "b", "teamId": "team1"},
    ]


def test_blocked_by_is_blocks_the_other_way_round(api, linear):
    linear.say(
        data(done={"success": True, "relation": {"relation_id": "r", "type": "blocks"}})
    )
    linear.link_issues("ENG-1", "ENG-2", "blocked_by")
    assert api.json()["variables"]["input"] == {
        "issueId": "ENG-2",
        "relatedIssueId": "ENG-1",
        "type": "blocks",
    }


# ── the rest ────────────────────────────────────────────────────────────


def test_a_comment_has_one_place(api, linear):
    for places in ({}, {"issue": "ENG-1", "project": "Site"}):
        with pytest.raises(ValueError, match="Give one of"):
            linear.add_comment("Hi", **places)
    linear.say(data(done={"success": True, "comment": {"id": "c", "body": "Hi"}}))
    linear.add_comment("Hi", issue="ENG-1", reply_to="c0")
    assert api.json()["variables"]["input"] == {
        "issueId": "ENG-1",
        "body": "Hi",
        "parentId": "c0",
    }
    with pytest.raises(ValueError, match="belongs to one place"):
        linear.create_document("T")


def test_a_project_status_by_name_or_type(api, linear):
    statuses = nodes(
        {"id": "s1", "name": "In Progress", "type": "started"},
        {"id": "s2", "name": "Done", "type": "completed"},
    )
    done = data(done={"success": True, "project": {"id": U1, "name": "Site"}})
    for given, found in (("in progress", "s1"), ("completed", "s2")):
        linear.say(data(rows=statuses), done)
        linear.update_project(U1, status=given)
        assert api.json()["variables"]["input"] == {"statusId": found}
    linear.say(data(rows=statuses))
    with pytest.raises(ValueError, match="There are: In Progress, Done"):
        linear.update_project(U1, status="Later")


def test_taking_a_project_out_of_an_initiative_finds_the_link(api, linear):
    links = nodes({"id": "l1", "initiative": {"id": U1}})
    linear.say(data(project={"id": U2, "rows": links}), data(done={"success": True}))
    linear.set_initiative_project(U1, U2, included=False)
    assert api.json()["variables"] == {"id": "l1"}
    linear.say(data(project={"id": U2, "rows": nodes()}))
    with pytest.raises(ValueError, match="not in this initiative"):
        linear.set_initiative_project(U1, U2, included=False)


def test_the_current_cycle_with_todays_points(linear):
    linear.say(
        data(r0=nodes(TEAM)),
        data(r0=nodes({"id": "cy", "number": 4})),
        data(cycle={"number": 4, "points": [5, 9], "points_done": [0, 3]}),
    )
    found = linear.get_cycle(team="ENG")["result"]
    assert found == {"number": 4, "points": 9, "points_done": 3}


def test_only_unread_notifications(linear):
    rows = nodes({"id": "n1", "read": "2026-12-01"}, {"id": "n2", "type": "x"})
    linear.say(data(rows=rows))
    assert linear.list_notifications()["result"]["notifications"] == [
        {"id": "n2", "type": "x"}
    ]
    assert len(linear.list_notifications(False)["result"]["notifications"]) == 2


def test_upload_sends_the_signed_headers_and_not_the_key(api, linear, tmp_path):
    picture = tmp_path / "error.png"
    picture.write_bytes(b"png")
    slot = {
        "uploadUrl": "https://storage.test/put",
        "assetUrl": "https://uploads.linear.app/a/b",
        "headers": [{"key": "x-goog-acl", "value": "private"}],
    }
    linear.say(
        data(done={"success": True, "file": slot}),
        data(done={"success": True, "attachment": {"id": "a1"}}),
    )
    api.on("PUT", "https://storage.test/put", {})
    result = linear.upload_file(str(picture), issue="ENG-1")["result"]
    assert result["markdown"] == "![error.png](https://uploads.linear.app/a/b)"
    assert result["attachment_id"] == "a1"
    put = api.calls[1]
    assert put.content == b"png" and put.headers["x-goog-acl"] == "private"
    assert "authorization" not in put.headers
    assert json.loads(api.calls[0].content)["variables"]["size"] == 3


def test_download_only_from_linear(api, linear, tmp_path):
    with pytest.raises(ValueError, match="Only files kept in Linear"):
        linear.download_file("https://evil.test/x", str(tmp_path))
    name = {"content-disposition": 'attachment; filename="plan.pdf"'}
    api.on("GET", "/a/b", httpx.Response(200, content=b"%PDF", headers=name))
    saved = linear.download_file("https://uploads.linear.app/a/b", str(tmp_path))
    assert saved["result"]["file"].endswith("plan.pdf")
    assert api.calls[0].headers["authorization"] == "lin_api_x"
