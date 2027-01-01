"""Calendly provider conformance + client tests.

No network: httpx runs against a mock transport. What is real: the two ways
to the API, names and links to addresses, time zones, opening hours, and
walking through free times week by week.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.calendly import CalendlyProvider
from craftos_integrations.providers.calendly._hosted import _TOOLS, lay_out, tool_for
from craftos_integrations.providers.calendly.client import (
    hours_of,
    places_of,
    rules_of,
    zone_of,
)

from ._fake_api import FakeApi, check_inputs, error
from .conformance import ProviderConformance

A = "https://api.calendly.com"
CRED = {
    "access_token": "t1",
    "user_id": "U1",
    "email": "ada@acme.com",
    "user_uri": f"{A}/users/U1",
    "organization": f"{A}/organizations/O1",
    "timezone": "UTC",
}
ME = {
    "uri": f"{A}/users/U1",
    "name": "Ada",
    "email": "ada@acme.com",
    "timezone": "UTC",
    "current_organization": f"{A}/organizations/O1",
    "scheduling_url": "https://calendly.com/ada",
}
TYPES = [
    {
        "uri": f"{A}/event_types/T1",
        "name": "30 minute meeting",
        "slug": "30min",
        "scheduling_url": "https://calendly.com/ada/30min",
    },
    {
        "uri": f"{A}/event_types/T2",
        "name": "Demo",
        "slug": "demo",
        "scheduling_url": "https://calendly.com/ada/demo",
    },
]


def rows(*items, more=None):
    return {"collection": list(items), "pagination": {"next_page_token": more}}


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi(monkeypatch)
    fake.on("GET", "/users/me", {"resource": ME})
    fake.on("GET", "/event_types", rows(*TYPES))
    return fake


@pytest.fixture
def calendly(api):
    return CalendlyProvider().build_client(dict(CRED), lambda _c: None)


class TestCalendlyConformance(ProviderConformance):
    provider = CalendlyProvider()
    credential_fixtures = [CRED, {"user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    check_inputs(CalendlyProvider())


def test_both_ways_to_connect_are_offered():
    meta = provider_metadata(CalendlyProvider())
    assert (
        meta["auth_type"] == "both" and "Use OAuth Instead" in meta["connect_help"][0]
    )


def test_connect_with_a_token(api):
    provider = CalendlyProvider()
    good, message, credential = provider.verify_token({"access_token": "t1"})
    assert good and message == "Calendly connected: ada@acme.com"
    assert provider.identity_of(credential) == "u1"
    assert credential["organization"].endswith("/O1")
    api.on("GET", "/users/me", error(401, {"message": "The access token is invalid"}))
    assert "did not accept" in provider.verify_token({"access_token": "x"})[1]


# ── the way through the hosted server ───────────────────────────────────


class Hosted:
    """Calendly's hosted server with tools that take their inputs in
    different places."""

    def __init__(self, api) -> None:
        self.calls = []
        nested = {"uuid": {}, "body": {}}
        self.tools = {
            "users-get_current_user": ({}, {"resource": ME}),
            "meetings-list_events": ({"user": {}, "count": {}}, rows()),
            "meetings-cancel_event": (nested, {"resource": {}}),
            "event_types-list_event_types": ({"user": {}}, rows(*TYPES)),
            "event_types-list_event_type_available_times": (
                {"event_type": {}, "start_time": {}, "end_time": {}},
                rows(),
            ),
        }
        api.on("POST", "https://mcp.calendly.com/", self)

    def __call__(self, request):
        body = json.loads(request.content)
        method, params = body["method"], body.get("params") or {}
        if method == "notifications/initialized":
            return httpx.Response(202)
        result = {}
        if method == "tools/list":
            result["tools"] = [
                {"name": n, "inputSchema": {"properties": s}}
                for n, (s, _answer) in self.tools.items()
            ]
        if method == "tools/call":
            self.calls.append((params["name"], params["arguments"]))
            answer = self.tools[params["name"]][1]
            result["content"] = [{"type": "text", "text": json.dumps(answer)}]
        return {"jsonrpc": "2.0", "id": body["id"], "result": result}


@pytest.fixture
def signed_in(api):
    hosted = Hosted(api)
    credential = {**CRED, "kind": "oauth"}
    client = CalendlyProvider().build_client(credential, lambda _c: None)
    return client, hosted


def test_a_sign_in_uses_the_hosted_tools(api, signed_in):
    client, hosted = signed_in
    client.list_meetings(limit=5)
    name, sent = hosted.calls[-1]
    assert name == "meetings-list_events"
    assert sent["user"] == f"{A}/users/U1" and sent["count"] == 5
    client.cancel_meeting("M1", "Ill")
    assert hosted.calls[-1] == (
        "meetings-cancel_event",
        {"uuid": "M1", "body": {"reason": "Ill"}},
    )
    assert {c.url.host for c in api.calls} == {"mcp.calendly.com"}


def test_what_the_hosted_server_lacks_asks_for_a_token(signed_in):
    client, _hosted = signed_in
    with pytest.raises(ValueError, match="only with an access token"):
        client.list_holidays()


def test_connect_by_sign_in_asks_the_hosted_server_who_it_is(signed_in):
    client, _hosted = signed_in
    credential = {}
    CalendlyProvider()._who(client, credential)
    assert credential["user_id"] == "U1" and credential["timezone"] == "UTC"


def test_laying_out_inputs():
    # A link where the tool wants an id, and body fields without a wrapper.
    schema = {"properties": {"event_type_uuid": {}, "availability_rule": {}}}
    made = lay_out(
        schema, {}, {"event_type": f"{A}/event_types/T1"}, {"availability_rule": 1}
    )
    assert made == {"event_type_uuid": "T1", "availability_rule": 1}
    two = {"properties": {"organization_uuid": {}, "uuid": {}}}
    made = lay_out(two, {"org_uuid": "O1", "uuid": "I1"}, {}, None)
    assert made == {"organization_uuid": "O1", "uuid": "I1"}
    assert lay_out({}, {"uuid": "X"}, {"count": 1}, {"a": 2}) == {
        "uuid": "X",
        "count": 1,
        "a": 2,
    }


def test_every_route_finds_its_own_tool():
    for call, tool in _TOOLS.items():
        method, path = call.split(" ")
        filled = path.replace("{org_uuid}", "O1").replace("{uuid}", "X1")
        assert tool_for(method, filled)[0] == tool, call
    assert tool_for("GET", "/user_holidays") is None


# ── values ──────────────────────────────────────────────────────────────


def test_hours_become_rules_and_back():
    made = rules_of({"Mon": ["9:00-12:00", "13:00-17:00"], "2027-01-15": []})
    assert made == [
        {
            "type": "wday",
            "wday": "monday",
            "intervals": [
                {"from": "09:00", "to": "12:00"},
                {"from": "13:00", "to": "17:00"},
            ],
        },
        {"type": "date", "date": "2027-01-15", "intervals": []},
    ]
    assert hours_of(made)["monday"] == ["09:00-12:00", "13:00-17:00"]
    with pytest.raises(ValueError, match="no weekday or date"):
        rules_of({"someday": []})
    with pytest.raises(ValueError, match="Use 09:00-17:00"):
        rules_of({"mon": ["9 to 5"]})


def test_places():
    made = places_of(["zoom", {"kind": "in_person", "location": "Tokyo"}])
    assert made == [
        {"kind": "zoom_conference"},
        {"kind": "physical", "location": "Tokyo"},
    ]
    with pytest.raises(ValueError, match="'moon' is no place. There are: google_meet"):
        places_of(["moon"])


@pytest.mark.skipif(zone_of("Asia/Tokyo") is None, reason="no time zone data here")
def test_times_are_the_users(api, calendly):
    calendly._cred.timezone = "Asia/Tokyo"
    assert calendly._utc("2027-01-15T14:00") == "2027-01-15T05:00:00Z"
    assert calendly._utc("2027-01-15") == "2027-01-14T15:00:00Z"
    assert calendly._utc("2027-01-15", end=True) == "2027-01-15T15:00:00Z"
    assert calendly._utc("2027-01-15T14:00:00+00:00") == "2027-01-15T14:00:00Z"
    assert calendly._local("2027-01-15T05:00:00.000000Z") == "2027-01-15T14:00+09:00"


# ── names ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "given",
    [
        "30 Minute Meeting",
        "T1",
        "https://calendly.com/ada/30min/",
        "30min",
        f"{A}/event_types/T1",
    ],
)
def test_event_types_by_name_link_or_id(calendly, given):
    assert calendly._event_type(given) == f"{A}/event_types/T1"


def test_an_unknown_event_type_shows_the_known_ones(calendly):
    with pytest.raises(
        ValueError, match=r"There are: 30 minute meeting \(id T1\), Demo"
    ):
        calendly.create_single_link("Lunch")


# ── meetings ────────────────────────────────────────────────────────────


def test_coming_meetings_unless_days_are_given(api, calendly):
    meeting = {
        "uri": f"{A}/scheduled_events/M1",
        "name": "Demo",
        "start_time": "2027-01-15T05:00:00Z",
        "location": {"type": "zoom", "join_url": "https://zoom.us/1"},
        "event_memberships": [{"user_name": "Ada"}],
    }
    api.on("GET", "/scheduled_events", rows(meeting, more="p2"))
    result = calendly.list_meetings()["result"]
    assert (
        result["next"] == "p2" and result["meetings"][0]["place"] == "https://zoom.us/1"
    )
    now = datetime.now(timezone.utc)
    sent = datetime.fromisoformat(api.query()["min_start_time"].replace("Z", "+00:00"))
    assert abs(sent - now) < timedelta(minutes=2)
    calendly.list_meetings(end="2026-12-31", everyone=True, status="all")
    asked = api.query()
    assert "min_start_time" not in asked and "status" not in asked
    assert asked["max_start_time"] == "2027-01-01T00:00:00Z"
    assert asked["organization"].endswith("/O1") and "user" not in asked


def test_book_with_answers(api, calendly):
    detail = {**TYPES[1], "custom_questions": [{"name": "Topic?", "position": 2}]}
    api.on("GET", "/event_types/T2", {"resource": detail})
    made = {
        "uri": f"{A}/scheduled_events/M1/invitees/I1",
        "event": f"{A}/scheduled_events/M1",
    }
    api.on("POST", "/invitees", {"resource": made})
    result = calendly.book_meeting(
        "Demo", "2027-01-15T14:00", "Bob", "bob@acme.com", answers={"topic?": "Price"}
    )["result"]
    assert result["meeting_id"] == "M1" and result["id"] == "I1"
    assert api.json() == {
        "event_type": f"{A}/event_types/T2",
        "start_time": "2027-01-15T14:00:00Z",
        "invitee": {"name": "Bob", "email": "bob@acme.com", "timezone": "UTC"},
        "questions_and_answers": [
            {"question": "Topic?", "answer": "Price", "position": 2}
        ],
    }
    with pytest.raises(ValueError, match="does not ask 'Size'. It asks: Topic?"):
        calendly.book_meeting(
            "Demo", "2027-01-15T14:00", "B", "b@a.co", answers={"Size": "1"}
        )


def test_free_times_are_read_week_by_week(api, calendly):
    def times(request):
        begin = request.url.params["start_time"]
        return rows(
            {"start_time": begin, "status": "available"},
            {"start_time": begin, "status": "unavailable"},
        )

    api.on("GET", "/event_type_available_times", times)
    start = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%d")
    end = (datetime.now(timezone.utc) + timedelta(days=80)).strftime("%Y-%m-%d")
    result = calendly.list_free_times("Demo", start, end)["result"]
    # 31 days at most: five calls of up to a week.
    assert len(result["free_times"]) == 5
    for call in [c for c in api.calls if c.url.path == "/event_type_available_times"]:
        a, b = (
            datetime.fromisoformat(call.url.params[k].replace("Z", "+00:00"))
            for k in ("start_time", "end_time")
        )
        assert timedelta(0) < b - a <= timedelta(days=7)
    with pytest.raises(ValueError, match="in the future"):
        calendly.list_free_times("Demo", "2020-01-01", "2020-01-05")


# ── availability, links, contacts ───────────────────────────────────────


def test_a_day_off_keeps_the_other_days(api, calendly):
    monday = {
        "type": "wday",
        "wday": "monday",
        "intervals": [{"from": "09:00", "to": "17:00"}],
    }
    schedule = {
        "uri": f"{A}/user_availability_schedules/S1",
        "name": "Working hours",
        "rules": [monday],
    }
    api.on("GET", "/user_availability_schedules", rows(schedule))
    api.on("PATCH", "/user_availability_schedules/S1", {"resource": schedule})
    calendly.update_schedule("working hours", {"2027-01-15": []})
    assert api.json()["rules"] == [
        monday,
        {"type": "date", "date": "2027-01-15", "intervals": []},
    ]
    with pytest.raises(ValueError, match="no schedule 'x'. There are: Working hours"):
        calendly.update_schedule("x", name="y")


def test_a_custom_link(api, calendly):
    share = {
        "uri": f"{A}/shares/S1",
        "scheduling_links": [{"booking_url": "https://calendly.com/d/x"}],
    }
    api.on("POST", "/shares", {"resource": share})
    made = calendly.create_custom_link(
        "Demo",
        minutes=45,
        start_date="2027-01-11",
        end_date="2027-01-15",
        places=["zoom"],
    )
    assert made["result"] == {"id": "S1", "link": "https://calendly.com/d/x"}
    assert api.json() == {
        "duration": 45,
        "period_type": "fixed",
        "start_date": "2027-01-11",
        "end_date": "2027-01-15",
        "location_configurations": [{"kind": "zoom_conference", "position": 0}],
        "event_type": f"{A}/event_types/T2",
    }
    with pytest.raises(ValueError, match="together"):
        calendly.create_custom_link("Demo", start_date="2027-01-11")


def test_limits_and_their_removal(api, calendly):
    api.on("PATCH", "/user_meeting_limits", {})
    calendly.set_meeting_limits(per_day=4, per_week=0)
    assert api.json() == {"daily_limit": 4, "weekly_limit": None}
    with pytest.raises(ValueError, match="at least one limit"):
        calendly.set_meeting_limits()


def test_contacts_with_fields_by_name(api, calendly):
    field = {"uri": f"{A}/contacts/custom_field_definitions/F1", "label": "Plan"}
    api.on("GET", "/contacts/custom_field_definitions", rows(field))
    api.on(
        "POST", "/contacts", {"resource": {"uri": f"{A}/contacts/C1", "name": "Bob"}}
    )
    calendly.create_contact("Bob", ["b@a.co", "b2@a.co"], fields={"plan": "Pro"})
    assert api.json() == {
        "name": "Bob",
        "emails": [
            {"email": "b@a.co", "is_primary": True},
            {"email": "b2@a.co", "is_primary": False},
        ],
        "custom_fields": [{"uuid": "F1", "value": "Pro"}],
    }
    with pytest.raises(ValueError, match="no field 'Size'. There are: Plan"):
        calendly.create_contact("Bob", ["b@a.co"], fields={"Size": 1})


def test_a_minute_limit_counts_in_seconds(api, calendly):
    limited = error(429, x_ratelimit_reset="42")
    answers = [limited, {"resource": {}}]
    api.on("POST", "/scheduled_events/M1/cancellation", lambda r: answers.pop(0))
    assert calendly.cancel_meeting("M1")["ok"] and api.pauses == [42.0]


def test_a_plan_without_the_feature(api, calendly):
    api.on(
        "GET",
        "/routing_forms",
        error(403, {"title": "Permission Denied", "message": "No"}),
    )
    with pytest.raises(ValueError, match="role or Calendly plan"):
        calendly.list_forms()
