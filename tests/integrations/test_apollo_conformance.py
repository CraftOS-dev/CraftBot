"""Apollo.io provider conformance + client and connect tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones. What is real: names turned into ids, polling for
late phone numbers, deduplication, sequence steps and threading, sending an
email and waiting for its fate, rate limits, and flattening reports.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers.apollo.client as client_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.apollo import ApolloProvider
from craftos_integrations.providers.apollo._shapes import (
    domain_of,
    head_count,
    report_metric,
    report_rows,
    sequence_steps,
    to_html,
    transcript,
)
from craftos_integrations.providers.apollo.client import ApolloClient, describe_error

from .conformance import ProviderConformance

ME = "66302798d03b9601c7934ebf"
AVA = "66e34b81740c50074e3d1bd4"
BEN = "66e34b81740c50074e3d1bd5"
SEQ = "66e9e215ece19801b219997f"
BOX = "6633baaece5fbd01c791d7ca"
CRED = {
    "api_key": "key-1",
    "user_id": ME,
    "team_id": "6095a710bd01d100a506d4ac",
    "name": "Ann Lee",
    "email": "ann@acme.dev",
}


class Seq(list):
    """One answer per call; the last one repeats."""


class Api:
    """Scripted Apollo: ``routes[(method, path)]`` is a body, a Response, a
    Seq of them, or a function of the request."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {}
        self.calls: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        path = request.url.path.removeprefix("/api/v1")
        answer = self.routes.get((request.method, path))
        if isinstance(answer, Seq):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(request)
        if answer is None:
            return error(404, "NOT_FOUND", f"no route {request.method} {path}")
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def sent(self, path: str) -> Any:
        """The JSON body of the last call to ``path``."""
        return json.loads(self.last(path).content)

    def query(self, path: str) -> List[Any]:
        return sorted(self.last(path).url.params.multi_items())

    def last(self, path: str) -> httpx.Request:
        return [c for c in self.calls if c.url.path == f"/api/v1{path}"][-1]

    def count(self, path: str) -> int:
        return sum(c.url.path == f"/api/v1{path}" for c in self.calls)


def error(status: int, code: str, message: str = "No", **more: Any) -> httpx.Response:
    headers = more.pop("headers", None)
    body = {"error_details": {"code": code, "message": message, **more}}
    return httpx.Response(status, json=body, headers=headers)


@pytest.fixture
def naps(monkeypatch) -> List[float]:
    """Every wait, without waiting; the clock moves by the same amount."""
    slept: List[float] = []
    monkeypatch.setattr(client_mod.time, "sleep", slept.append)
    monkeypatch.setattr(client_mod.time, "monotonic", lambda: float(sum(slept)))
    return slept


@pytest.fixture
def api(monkeypatch, naps):
    fake = Api()
    fake.routes[("GET", "/contact_stages")] = {
        "contact_stages": [{"id": "a" * 24, "name": "New"}]
    }
    fake.routes[("GET", "/opportunity_stages")] = {
        "opportunity_stages": [{"id": "b" * 24, "name": "Qualify"}]
    }
    fake.routes[("GET", "/account_stages")] = {
        "account_stages": [{"id": "c" * 24, "name": "Cold"}]
    }
    fake.routes[("POST", "/contacts/search")] = {
        "contacts": [
            {"id": BEN, "email": "ben@acme.com"},
            {"id": AVA, "email": "old@acme.com"}
            | {"contact_emails": [{"email": "Ava@acme.com"}]},
        ],
        "pagination": {"total_entries": 2},
    }
    fake.routes[("GET", "/email_accounts")] = {
        "email_accounts": [
            {"id": "d" * 24, "email": "old@acme.dev", "active": False, "default": True},
            {"id": "e" * 24, "email": "x@acme.dev", "active": True, "user_id": "other"},
            {"id": BOX, "email": "ann@acme.dev", "active": True, "user_id": ME},
        ]
    }
    fake.routes[("POST", "/emailer_campaigns/search")] = {
        "emailer_campaigns": [{"id": SEQ, "name": "Founders outreach"}]
    }
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    monkeypatch.setattr(client_mod.httpx, "request", request)
    return fake


@pytest.fixture
def client() -> ApolloClient:
    return ApolloProvider().build_client(dict(CRED), lambda c: None)


class TestApolloConformance(ProviderConformance):
    provider = ApolloProvider()
    credential_fixtures = [CRED, {"user_id": " U1 "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = ApolloClient()
    for op in ApolloProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_connect_form():
    meta = provider_metadata(ApolloProvider())
    assert meta["auth_type"] == "token"
    assert [f["key"] for f in meta["fields"]] == ["api_key"]


def test_key_connects(api):
    provider = ApolloProvider()
    api.routes[("GET", "/users/api_profile")] = {
        "id": ME,
        "team_id": "T1",
        "first_name": "Ann",
        "last_name": "Lee",
        "email": "ann@acme.dev",
    }
    ok, message, credential = provider.verify_token({"api_key": " key-1 "})
    assert ok and message == "Apollo.io connected: ann@acme.dev"
    assert provider.identity_of(credential) == f"t1:{ME}"
    assert provider.default_alias(credential) == "ann@acme.dev"
    assert api.calls[0].headers["x-api-key"] == "key-1"


def test_refused_keys_say_what_to_do(api):
    provider = ApolloProvider()
    path = ("GET", "/users/api_profile")
    api.routes[path] = error(401, "AUTH.AUTHENTICATION.API_KEY_INVALID")
    assert "did not accept the key" in provider.verify_token({"api_key": "x"})[1]
    api.routes[path] = error(403, "AUTH.AUTHORIZATION.ENDPOINT_ACCESS_DENIED")
    assert "Set as master key" in provider.verify_token({"api_key": "x"})[1]
    assert provider.verify_token({})[0] is False


# ── transport ───────────────────────────────────────────────────────────


def test_error_wording():
    assert "reconnect Apollo.io" in describe_error(401, {})
    denied = {"error": "api/v1/users/search is not accessible"}
    assert "master key" in describe_error(403, denied)
    bad = {
        "error_details": {
            "message": "Bad range.",
            "suggestions": [{"label": "Use a comma"}],
        }
    }
    assert describe_error(422, bad) == "Bad range. Use a comma"
    assert describe_error(502, "") == "Apollo returned HTTP 502"


def test_short_limits_are_waited_out_and_long_ones_reported(api, client, naps):
    limit = {"context": {"window": {"value": "minute"}}}
    api.routes[("GET", "/tasks/t1")] = Seq(
        [
            error(429, "USAGE", headers={"retry-after": "20"}, **limit),
            {"task": {"id": "t1", "type": "call"}},
        ]
    )
    assert client.get_task("t1")["ok"] and naps == [20.0]
    hour = {"context": {"window": {"value": "hour"}}}
    api.routes[("GET", "/tasks/t1")] = error(
        429, "USAGE", headers={"retry-after": "1500"}, **hour
    )
    failed = client.get_task("t1")
    assert "for this hour is used up" in failed["error"]
    assert "25 minutes" in failed["error"] and naps == [20.0]


def test_a_failed_write_is_not_repeated(api, client):
    api.routes[("POST", "/labels")] = error(500, "SERVER")
    assert "error" in client.create_list("L")
    assert api.count("/labels") == 1
    api.routes[("POST", "/tasks/search")] = Seq(
        [error(500, "SERVER"), {"tasks": [], "pagination": {"total_entries": 0}}]
    )
    assert client.search_tasks()["ok"] and api.count("/tasks/search") == 2


# ── search and enrichment ───────────────────────────────────────────────


def test_people_search_filters_and_hidden_names(api, client):
    api.routes[("POST", "/mixed_people/api_search")] = {
        "total_entries": 60,
        "people": [
            {
                "id": "p1",
                "first_name": "Ava",
                "last_name_obfuscated": "Ru***z",
                "organization": {"name": "Acme"},
                "has_email": True,
            }
        ],
    }
    result = client.search_people(
        titles=["CTO"],
        exact_titles=True,
        seniorities=["C-Suite"],
        employees=["11-50", "1,000+"],
        technologies=["Google Analytics", "WordPress.org"],
        company_domains=["https://www.acme.com/about"],
    )["result"]
    assert result["people"][0]["name"] == "Ava Ru***z"
    assert result["total"] == 60 and result["next_page"] == 2
    assert api.query("/mixed_people/api_search") == [
        ("currently_using_any_of_technology_uids[]", "google_analytics"),
        ("currently_using_any_of_technology_uids[]", "wordpress_org"),
        ("include_similar_titles", "false"),
        ("organization_num_employees_ranges[]", "1000,10000000"),
        ("organization_num_employees_ranges[]", "11,50"),
        ("page", "1"),
        ("per_page", "25"),
        ("person_seniorities[]", "c_suite"),
        ("person_titles[]", "CTO"),
        ("q_organization_domains_list[]", "acme.com"),
    ]
    with pytest.raises(ValueError, match="at least one filter"):
        client.search_people()


def test_company_search_joins_saved_and_new_companies(api, client):
    api.routes[("POST", "/mixed_companies/search")] = {
        "pagination": {"total_entries": 2},
        "accounts": [{"id": "acc1", "organization_id": "org1", "name": "Acme"}],
        "organizations": [{"id": "org2", "name": "Globex"}],
    }
    rows = client.search_companies(keywords=["payroll"])["result"]["companies"]
    assert rows == [
        {"id": "org1", "name": "Acme", "saved_as_account": "acc1"},
        {"id": "org2", "name": "Globex"},
    ]


PENDING = error(
    404,
    "WEBHOOK_RESULT.NOT_FOUND.RESULT_PENDING",
    suggestions=[{"label": "Wait", "retry_after_seconds": 10}],
)


def test_phone_numbers_that_arrive_later_are_joined(api, client, naps):
    api.routes[("POST", "/people/match")] = {
        "person": {"id": "p1", "name": "Ava Ruiz", "email": "ava@acme.com"},
        "request_id": -9045486258674686000,
        "request_id_str": "-9045486258674686251",
        "phone_enrichment": {"status": "pending", "request_id": "wrong"},
    }
    api.routes[("GET", "/webhook_result/-9045486258674686251")] = Seq(
        [
            PENDING,
            {
                "webhook_result": {
                    "people": [
                        {
                            "id": "p1",
                            "phone_numbers": [
                                {
                                    "sanitized_number": "+14155550123",
                                    "type_cd": "mobile",
                                    "dnc_status_cd": "not_found",
                                }
                            ],
                        }
                    ]
                }
            },
        ]
    )
    result = client.enrich_person(person_id="p1", phone=True)["result"]
    assert result["person"]["phone_numbers"] == [
        {"number": "+14155550123", "type": "mobile"}
    ]
    assert naps == [10.0]
    assert api.query("/people/match") == [
        ("id", "p1"),
        ("poll_only", "true"),
        ("reveal_phone_number", "true"),
    ]


def test_slow_enrichment_hands_over_the_request_id(api, client):
    api.routes[("POST", "/people/match")] = {
        "person": {"id": "p1"},
        "request_id_str": "77",
        "waterfall": {"status": "accepted"},
    }
    api.routes[("GET", "/webhook_result/77")] = PENDING
    result = client.enrich_person(email="a@b.co", waterfall=True)["result"]
    assert result["request_ids"] == ["77"] and "costs nothing" in result["note"]
    assert client.get_enrichment("77")["result"]["status"] == "pending"
    api.routes[("GET", "/webhook_result/77")] = error(
        410, "WEBHOOK_RESULT.NOT_FOUND.REQUEST_ID_EXPIRED", "Older than 30 days."
    )
    assert "30 days" in client.get_enrichment("77")["error"]


def test_people_are_enriched_ten_at_a_time(api, client):
    def match(request):
        details = json.loads(request.content)["details"]
        found = [{"id": d["id"]} for d in details[1:]]
        return {"matches": [None, *found], "credits_consumed": len(found)}

    api.routes[("POST", "/people/bulk_match")] = match
    people = [{"id": f"p{i}"} for i in range(12)]
    result = client.enrich_people(people)["result"]
    assert api.count("/people/bulk_match") == 2
    assert len(result["people"]) == 10
    assert result["not_found"] == 2 and result["credits_used"] == 10
    with pytest.raises(ValueError, match="with the company"):
        client.enrich_people([{"name": "Ava Ruiz"}])


# ── names instead of ids ────────────────────────────────────────────────


def test_stage_and_custom_field_names(api, client):
    api.routes[("GET", "/fields")] = {
        "fields": [
            {
                "id": "contact.60c39ed82bd02f01154c470a",
                "label": "Plan",
                "modality": "contact",
                "meta": {"picklist_values": [{"id": "v1", "name": "Team"}]},
            },
            {"id": "account.60c39ed82bd02f01154c470b", "label": "Plan"}
            | {"modality": "account"},
        ]
    }
    api.routes[("PATCH", f"/contacts/{AVA}")] = {
        "contact": {"id": AVA, "contact_stage_id": "a" * 24}
    }
    result = client.update_contact(
        "ava@ACME.com", stage="new", custom_fields={"plan": "team"}
    )
    assert result["result"]["stage"] == "New"
    assert api.sent(f"/contacts/{AVA}") == {
        "contact_stage_id": "a" * 24,
        "typed_custom_fields": {"60c39ed82bd02f01154c470a": "v1"},
    }
    with pytest.raises(ValueError, match="Known: New"):
        client.update_contact(AVA, stage="Nope")
    assert api.count("/contact_stages") == 1  # looked up once


def test_an_unknown_address_asks_to_save_the_person_first(client, api):
    with pytest.raises(ValueError, match="create_apollo_contact"):
        client.get_contact("nobody@acme.com")
    with pytest.raises(ValueError, match="not a contact id"):
        client.get_contact("Ava Ruiz")


def test_a_key_that_cannot_list_stages_still_reads_contacts(api, client):
    api.routes[("GET", "/contact_stages")] = error(403, "AUTH")
    rows = client.search_contacts("acme")["result"]["contacts"]
    assert [r["id"] for r in rows] == [BEN, AVA]


# ── records ─────────────────────────────────────────────────────────────


def test_saving_a_person_twice_updates_the_contact(api, client):
    saved = {"id": AVA, "created_at": "2026-01-01T00:00:00.000Z"}
    api.routes[("POST", "/contacts")] = {
        "contact": {**saved, "updated_at": "2026-12-01T00:00:00.000Z"}
    }
    result = client.create_contact("Ava", "Ruiz", email="ava@acme.com")["result"]
    assert "saved already" in result["note"]
    assert api.sent("/contacts")["run_dedupe"] is True
    api.routes[("POST", "/contacts")] = {
        "contact": {**saved, "updated_at": "2026-01-01T00:00:01.000Z"}
    }
    fresh = client.create_contact("Ava", "Ruiz", allow_duplicate=True)["result"]
    assert "note" not in fresh and api.sent("/contacts")["run_dedupe"] is False


def test_many_contacts_split_names_and_report_the_known_ones(api, client):
    api.routes[("POST", "/contacts/bulk_create")] = {
        "created_contacts": [{"id": AVA, "first_name": "Ava"}],
        "existing_contacts": [{"id": BEN, "first_name": "Ben"}],
    }
    result = client.create_contacts(
        [{"name": "Ava de la Cruz", "company": "Acme"}, {"first_name": "Ben"}],
        lists=["Q1"],
    )["result"]
    assert result["already_saved"] == [{"id": BEN, "first_name": "Ben"}]
    sent = api.sent("/contacts/bulk_create")
    assert sent["contacts"][0] == {
        "first_name": "Ava",
        "last_name": "de la Cruz",
        "organization_name": "Acme",
    }
    assert sent["append_label_names"] == ["Q1"] and sent["run_dedupe"] is True


def test_changing_many_contacts_uses_the_right_endpoints(api, client):
    for path in ("update_stages", "update_owners", "bulk_update"):
        api.routes[("POST", f"/contacts/{path}")] = {"contacts": []}
    result = client.update_contacts([AVA, BEN], stage="New", owner="me", title="CTO")
    assert result == {"ok": True, "result": {"updated": 2}}
    assert ("contact_stage_id", "a" * 24) in api.query("/contacts/update_stages")
    assert ("owner_id", ME) in api.query("/contacts/update_owners")
    assert api.sent("/contacts/bulk_update") == {
        "contact_ids": [AVA, BEN],
        "title": "CTO",
    }


def test_deals(api, client):
    api.routes[("POST", "/accounts/search")] = {
        "accounts": [{"id": BEN, "name": "Acme", "domain": "acme.com"}]
    }
    api.routes[("POST", "/opportunities")] = {
        "opportunity": {"id": "d1", "opportunity_stage_id": "b" * 24}
    }
    result = client.create_deal(
        "Big", saved_account="acme.com", amount=12000.0, stage="Qualify"
    )["result"]
    assert result["stage"] == "Qualify" and result["state"] == "open"
    assert api.sent("/opportunities") == {
        "name": "Big",
        "amount": "12000",
        "opportunity_stage_id": "b" * 24,
        "account_id": BEN,
    }
    api.routes[("GET", "/opportunities/search")] = {"opportunities": []}
    client.search_deals(state="open", amount_min=5, sort="amount")
    assert api.query("/opportunities/search") == [
        ("opportunity_amount_range[min]", "5"),
        ("opportunity_is_closed", "false"),
        ("page", "1"),
        ("per_page", "25"),
        ("sort_ascending", "false"),
        ("sort_by_field", "amount"),
    ]


def test_amounts_keep_their_zeros(client, api):
    def fields(amount):
        return client._deal_fields(None, amount, None, None, None, None)

    assert fields(1500) == {"amount": "1500"}
    assert fields(99.5) == {"amount": "99.5"}
    assert fields(0) == {"amount": "0"}
    assert fields(None) == {}


# ── outreach ────────────────────────────────────────────────────────────


def test_sequence_steps():
    steps = sequence_steps(
        [
            {"subject": "Hi {{first_name}}", "body": "Hello & welcome\n\nAnn"},
            {"type": "call", "body": "Ask about the team", "wait_days": 2},
            {"body": "Any news?"},
            {"subject": "New topic", "body": "<b>Hey</b>", "wait_minutes": 5},
            {"type": "linkedin_message", "body": "Hello", "priority": "high"},
        ]
    )
    assert steps[0] == {
        "type": "auto_email",
        "wait_time": 30,
        "wait_mode": "minute",
        "emailer_touches": [
            {
                "type": "new_thread",
                "status": "approved",
                "include_signature": True,
                "emailer_template": {
                    "subject": "Hi {{first_name}}",
                    "body_html": "<p>Hello &amp; welcome</p><p>Ann</p>",
                },
            }
        ],
    }
    assert steps[1] == {
        "type": "call",
        "wait_time": 2,
        "wait_mode": "day",
        "note": "Ask about the team",
    }
    assert steps[2]["wait_time"] == 3
    assert steps[2]["emailer_touches"][0]["type"] == "reply_to_thread"
    assert steps[3]["emailer_touches"][0]["type"] == "new_thread"
    assert steps[4]["emailer_touches"][0]["emailer_template"] == {"body_html": "Hello"}
    assert steps[4]["priority"] == "high"


@pytest.mark.parametrize(
    "step, words",
    [
        ({"body": "x"}, "needs a subject"),
        ({"subject": "x"}, "needs a body"),
        ({"type": "fax"}, "Unknown step type"),
        ("x", "an object"),
    ],
)
def test_bad_steps_are_named(step, words):
    with pytest.raises(ValueError, match=words):
        sequence_steps([step])


def test_new_sequence_stays_off(api, client):
    api.routes[("POST", "/sequences")] = {
        "emailer_campaign": {"id": SEQ, "active": False, "unique_opened": "loading"},
        "emailer_steps": [{"id": "s1", "type": "auto_email", "position": 1}],
    }
    made = client.create_sequence("New", [{"subject": "S", "body": "B"}])["result"]
    assert api.sent("/sequences")["active"] is False
    assert "people" not in made and made["steps"][0]["id"] == "s1"


def test_adding_to_a_sequence(api, client):
    path = f"/emailer_campaigns/{SEQ}/add_contact_ids"
    api.routes[("POST", path)] = {
        "contacts": [{"id": AVA, "name": "Ava"}],
        "skipped_contact_ids": {BEN: "contacts_unverified_email"},
        "emailer_campaign": {"name": "Founders outreach", "active": False},
    }
    result = client.add_to_sequence(
        "founders outreach", contacts=["ava@acme.com", BEN], start_at="2027-01-04"
    )["result"]
    assert result["added"] == [{"id": AVA, "name": "Ava"}]
    assert result["skipped"] == {BEN: "contacts_unverified_email"}
    assert "activate_apollo_sequence" in result["note"]
    assert api.query(path) == [
        ("auto_unpause_at", "2027-01-04T09:00:00Z"),
        ("contact_ids[]", AVA),
        ("contact_ids[]", BEN),
        ("emailer_campaign_id", SEQ),
        # The user's own active mailbox, not a colleague's or a dead one.
        ("send_email_from_email_account_id", BOX),
        ("status", "paused"),
    ]


def test_sending_an_email_waits_for_its_fate(api, client, naps):
    api.routes[("POST", "/emailer_messages")] = {"emailer_message": {"id": "m1"}}
    api.routes[("POST", "/emailer_messages/m1/send_now")] = {"emailer_message": {}}
    status = ("POST", "/emailer_messages/email_send_status")
    api.routes[status] = Seq(
        [
            {"id": "m1", "status": "scheduled", "retry_after_seconds": 7},
            {"id": "m1", "status": "completed", "message": "Delivered"},
        ]
    )
    sent = client.send_email("ava@acme.com", "Hi", "One\nTwo", cc=["b@acme.com"])
    assert sent["result"]["status"] == "completed" and naps == [7.0]
    assert api.sent("/emailer_messages") == {
        "contact_id": AVA,
        "subject": "Hi",
        "body_html": "<p>One<br>Two</p>",
        "recipients": [{"email": "b@acme.com", "recipient_type_cd": "cc"}],
    }
    api.routes[status] = {"status": "failed", "failure_reason": "No mailbox"}
    assert "No mailbox" in client.send_email(draft_id="m1")["error"]
    api.routes[("POST", "/emailer_messages/m1/send_now")] = error(422, "X", "Blocked")
    assert "saved as draft m1" in client.send_email(draft_id="m1")["error"]


def test_email_search_dates_follow_the_status(api, client):
    path = "/emailer_messages/search"
    api.routes[("GET", path)] = {"emailer_messages": []}
    client.search_emails(status=["scheduled"], start_date="2026-12-01")
    assert ("emailer_message_date_range_mode", "due_at") in api.query(path)
    client.search_emails(status=["opened"], start_date="2026-12-01")
    assert ("emailer_message_date_range_mode", "completed_at") in api.query(path)


def test_tasks(api, client):
    api.routes[("POST", "/tasks")] = {"task": {"id": "t1", "type": "action_item"}}
    api.routes[("POST", "/tasks/bulk_create")] = {"tasks": [{"id": "t2"}]}
    one = client.create_tasks([AVA], "todo", "2027-01-05", title="Ask")["result"]
    assert one["tasks"][0]["type"] == "todo"
    assert api.sent("/tasks") == {
        "contact_id": AVA,
        "user_id": ME,
        "type": "action_item",
        "status": "scheduled",
        "due_at": "2027-01-05T09:00:00Z",
        "title": "Ask",
    }
    client.create_tasks([AVA, BEN], "call", "2027-01-05", note="N", title="Ask")
    assert api.sent("/tasks/bulk_create")["note"] == "Ask\nN"


def test_a_logged_call_gets_its_end_time(api, client):
    api.routes[("POST", "/phone_calls")] = {
        "phone_call": {
            "id": "c1",
            "start_time": "2026-12-20T09:30:00.000+00:00",
            "end_time": "2026-12-20T09:35:20.000+00:00",
        }
    }
    made = client.log_call(AVA, "2026-12-20T09:30:00Z", seconds=320)["result"]
    assert made["seconds"] == 320
    query = dict(api.query("/phone_calls"))
    assert query["end_time"] == "2026-12-20T09:35:20+00:00"
    assert query["user_id[]"] == ME and query["logged"] == "true"


# ── reports and shapes ──────────────────────────────────────────────────


def test_report_request_and_rows(api, client):
    api.routes[("POST", "/reports/sync_report")] = {
        "response": {
            "table_response": {
                "smart_user_id": {
                    "buckets": [
                        {
                            "key": ME,
                            "readable_key": "Ann",
                            "num_emails_sent": 10,
                            "percent_emails_replied": 0.155,
                            "percent_emails_replied_denominator": 10,
                        }
                    ]
                }
            },
            "group_by_total_response": {
                "smart_user_id": {
                    "buckets": [{"key": "total", "readable_key": "Total", "num_won": 3}]
                }
            },
        }
    }
    result = client.run_report(
        ["num_emails_sent", "num_won"], by="user", users=["me"], start_date="2026-10-01"
    )["result"]
    assert result["rows"] == [
        {
            "user": "Ann",
            "user_id": ME,
            "num_emails_sent": 10,
            "percent_emails_replied": 15.5,
        }
    ]
    assert result["total"] == {"user": "Total", "num_won": 3}
    sent = api.sent("/reports/sync_report")
    assert sent["metrics"][1]["smart_user_id_reference"] == "opportunity_owner_id"
    assert sent["group_by"] == [{"name": "smart_user_id", "limit": 50}]
    assert sent["sorts"][0]["metric"]["value"] == "num_emails_sent"
    assert sent["filters"]["smart_user_id"] == [ME]
    assert sent["filters"]["smart_datetime_range"]["min"] == "2026-10-01"
    assert sent["date_ranges"] == [{"modality": "custom_range"}]


def test_report_with_two_dimensions_becomes_flat_rows():
    inner = {"buckets": [{"key": "x", "readable_key": "Bob", "num_won": 1}]}
    table = {
        "contact_stage_id": {
            "buckets": [{"key": "n", "readable_key": "New", "smart_user_id": inner}]
        }
    }
    assert report_rows(table) == [{"contact_stage": "New", "user": "Bob", "num_won": 1}]
    assert report_rows({"num_won": 4}) == [{"num_won": 4}]
    assert report_rows({}) == []


@pytest.mark.parametrize(
    "metric, when, who",
    [
        ("num_emails_sent", "activity_datetime", "user_id"),
        ("num_contacts_added_to_sequence", "activity_datetime", "user_id"),
        ("overdue_tasks", "task_created_at", "user_id"),
        ("num_contacts", "contact_created_at", "owner_id"),
        ("num_accounts", "account_created_at", "account_owner_id"),
        ("won_amount", "opportunity_created_at", "opportunity_owner_id"),
        ("num_conversations_recorded", "start_time", "nested_participant_user_ids"),
    ],
)
def test_metrics_know_their_columns(metric, when, who):
    assert report_metric(metric) == {
        "value": metric,
        "smart_datetime_reference": when,
        "smart_user_id_reference": who,
    }


def test_small_shapes():
    assert domain_of("Ann@Acme.com") == "acme.com"
    assert domain_of(None) == ""
    assert [head_count(v) for v in ("1-10", "250,500", "5000+")] == [
        "1,10",
        "250,500",
        "5000,10000000",
    ]
    assert to_html("a < b") == "<p>a &lt; b</p>"
    assert to_html("<p>x</p>") == "<p>x</p>"
    lines = [
        {"participant_name": "Ann", "spoken_sentence": "Hi."},
        {"participant_name": "Ann", "spoken_sentence": "Ready?"},
        {"participant_name": "Ben", "spoken_sentence": "Yes."},
    ]
    assert transcript(lines) == "Ann: Hi. Ready?\nBen: Yes."


def test_usage_without_a_master_key(api, client):
    api.routes[("GET", "/users/api_profile")] = {
        "email": "ann@acme.dev",
        "num_credits_remaining": 900,
    }
    api.routes[("POST", "/usage_stats/credit_usage_stats")] = error(403, "AUTH")
    assert client.get_usage()["result"] == {"user": "ann@acme.dev", "credits_left": 900}


def test_operation_reports_bad_input_as_an_error(client, api):
    ops = {op.name: op for op in ApolloProvider().operations()}
    answer = asyncio.run(ops["enrich_apollo_person"].fn(client, {"name": "Ava Ruiz"}))
    assert answer["status"] == "error" and "with the company" in answer["message"]
