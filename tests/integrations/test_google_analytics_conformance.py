"""Google Analytics provider conformance + client tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones. What is real: choosing the property, filters and
sorting, row shaping, the comparison period, cohorts, lookups by name, token
refresh, retries, and Google's refusals in plain words.
"""

from __future__ import annotations

import asyncio
import inspect
import json
from datetime import date, timedelta
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers._google as google_mod
import craftos_integrations.providers._google_api as api_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers._google_api import describe_google_error
from craftos_integrations.providers.google_analytics import GoogleAnalyticsProvider
from craftos_integrations.providers.google_analytics.client import (
    GoogleAnalyticsClient,
    filter_expression,
    order_bys,
    previous_period,
    report_rows,
)

from .conformance import ProviderConformance

CRED = {
    "access_token": "at-1",
    "refresh_token": "rt-1",
    "token_expiry": 1e12,
    "client_id": "cid",
    "client_secret": "sec",
    "email": "Ada@Example.com",
}
DATA = "/v1beta/properties/1"


def run(coro):
    return asyncio.run(coro)


class Seq(list):
    """One answer per call; the last one repeats."""


class Google:
    """Scripted Google: ``routes[(method, path)]`` is a body, a Response, a
    Seq of them, or a function of the request."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {}
        self.calls: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        answer = self.routes.get((request.method, request.url.path))
        if isinstance(answer, Seq):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(request)
        if answer is None:
            return refusal(404, "NOT_FOUND", "Not found")
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def sent(self, n: int = -1) -> Dict[str, Any]:
        return json.loads(self.calls[n].content)


def refusal(status: int, code: str, message: str, reason: str = "", **meta: str):
    error: Dict[str, Any] = {"code": status, "status": code, "message": message}
    if reason:
        error["details"] = [{"@type": "x", "reason": reason, "metadata": meta}]
    return httpx.Response(status, json={"error": error})


@pytest.fixture
def google(monkeypatch):
    fake = Google()
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    monkeypatch.setattr(api_mod.httpx, "request", request)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def client() -> GoogleAnalyticsClient:
    return GoogleAnalyticsProvider().build_client(dict(CRED), lambda c: None)


class TestGoogleAnalyticsConformance(ProviderConformance):
    provider = GoogleAnalyticsProvider()
    credential_fixtures = [CRED, {"email": " A@B.com "}, {}]


# ── surface and connect ─────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = GoogleAnalyticsClient()
    for op in GoogleAnalyticsProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_sign_in_asks_for_reports_and_setup_with_the_account_chooser():
    provider = GoogleAnalyticsProvider()
    spec = provider.oauth_spec()
    base = "https://www.googleapis.com/auth/"
    assert {f"{base}analytics.readonly", f"{base}analytics.edit"} < set(spec.scopes)
    assert spec.extra_authorize_params["prompt"] == "consent select_account"
    assert provider_metadata(provider)["auth_type"] == "oauth"
    assert provider.identity_of(CRED) == "ada@example.com"


# ── requests ────────────────────────────────────────────────────────────


def test_expired_token_is_renewed_once(google, client, monkeypatch):
    monkeypatch.setattr(
        google_mod,
        "http_request",
        lambda *a, **k: {"result": {"access_token": "at-2", "expires_in": 3600}},
    )
    google.routes[("GET", DATA)] = Seq(
        [refusal(401, "UNAUTHENTICATED", "x"), {"name": "properties/1"}]
    )
    assert client.get_property("1")["ok"]
    tokens = [c.headers["authorization"] for c in google.calls]
    assert tokens[:2] == ["Bearer at-1", "Bearer at-2"]


def test_dead_sign_in_asks_to_reconnect(google, client, monkeypatch):
    monkeypatch.setattr(google_mod, "http_request", lambda *a, **k: {"error": "bad"})
    google.routes[("GET", DATA)] = refusal(401, "UNAUTHENTICATED", "x")
    assert "Reconnect Google Analytics" in client.get_property("1")["error"]


def test_retries_only_what_is_safe(google, client):
    report = ("POST", f"{DATA}:runReport")
    google.routes[report] = Seq([refusal(503, "UNAVAILABLE", "x"), {"rows": []}])
    assert client.run_report(["sessions"], property_id="1")["ok"]
    google.calls.clear()
    google.routes[("POST", f"{DATA}/keyEvents")] = refusal(503, "UNAVAILABLE", "down")
    assert client.create_key_event("a", property_id="1")["error"] == "down"
    assert len(google.calls) == 1
    google.routes[("POST", f"{DATA}/keyEvents")] = Seq(
        [refusal(429, "RESOURCE_EXHAUSTED", "x"), {"name": "properties/1/keyEvents/9"}]
    )
    assert client.create_key_event("a", property_id="1")["result"]["id"] == "9"


def test_refusals_in_plain_words():
    def body(reason, **meta):
        return json.loads(refusal(403, "x", "raw", reason, **meta).content)

    off = describe_google_error(
        403, body("SERVICE_DISABLED", activationUrl="https://g/x"), "The API", "GA"
    )
    assert "not turned on" in off and "https://g/x" in off
    scope = describe_google_error(
        403, body("ACCESS_TOKEN_SCOPE_INSUFFICIENT"), "The API", "GA"
    )
    assert "tick every box" in scope
    assert describe_google_error(400, body(""), "The API", "GA") == "raw"


# ── the property ────────────────────────────────────────────────────────


def summaries(*ids: str) -> Dict[str, Any]:
    return {
        "accountSummaries": [
            {
                "account": "accounts/7",
                "displayName": "Acme",
                "propertySummaries": [
                    {"property": f"properties/{i}", "displayName": f"Site {i}"}
                    for i in ids
                ],
            }
        ]
    }


def test_property_choice(google, client):
    google.routes[("GET", "/v1beta/accountSummaries")] = summaries("5")
    assert client._property(None) == "properties/5"
    assert client._property("properties/6") == "properties/6"
    google.routes[("GET", "/v1beta/accountSummaries")] = summaries("5", "6")
    with pytest.raises(ValueError, match=r"Site 5 \(5\), Site 6 \(6\)"):
        client._property("")
    google.routes[("GET", "/v1beta/accountSummaries")] = {}
    with pytest.raises(ValueError, match="no Analytics properties"):
        client._property(None)
    with pytest.raises(ValueError, match="measurement id"):
        client._property("G-1A2B")


# ── reports ─────────────────────────────────────────────────────────────


def test_filters():
    one = filter_expression([{"field": "country", "op": "equals", "value": "Japan"}])
    assert one == {
        "filter": {
            "fieldName": "country",
            "stringFilter": {"matchType": "EXACT", "value": "Japan"},
        }
    }
    several = filter_expression(
        [
            {"field": "pagePath", "op": "not_contains", "value": "/admin"},
            {"field": "sessions", "op": ">=", "value": 2.5},
            {"field": "sessions", "op": "between", "value": [1, 9]},
            {"any": [{"field": "city", "op": "in", "value": "Kyoto, Osaka"}]},
        ]
    )["andGroup"]["expressions"]
    assert "notExpression" in several[0]
    assert several[1]["filter"]["numericFilter"] == {
        "operation": "GREATER_THAN_OR_EQUAL",
        "value": {"doubleValue": 2.5},
    }
    assert several[2]["filter"]["betweenFilter"]["toValue"] == {"int64Value": "9"}
    inner = several[3]["orGroup"]["expressions"][0]["filter"]
    assert inner["inListFilter"]["values"] == ["Kyoto", "Osaka"]
    assert filter_expression([]) is None
    with pytest.raises(ValueError, match="Unknown filter op 'like'"):
        filter_expression([{"field": "a", "op": "like", "value": "b"}])


def test_sorting():
    assert order_bys(["-sessions", "date"], ["sessions"]) == [
        {"metric": {"metricName": "sessions"}, "desc": True},
        {"dimension": {"dimensionName": "date"}, "desc": False},
    ]


REPORT = {
    "dimensionHeaders": [{"name": "country"}],
    "metricHeaders": [
        {"name": "sessions", "type": "TYPE_INTEGER"},
        {"name": "engagementRate", "type": "TYPE_FLOAT"},
    ],
    "rows": [
        {
            "dimensionValues": [{"value": "Japan"}],
            "metricValues": [{"value": "12"}, {"value": "0.523456"}],
        }
    ],
    "totals": [
        {
            "dimensionValues": [{"value": "RESERVED_TOTAL"}],
            "metricValues": [{"value": "12"}, {"value": "0.5"}],
        }
    ],
    "rowCount": 1,
    "metadata": {"currencyCode": "USD", "subjectToThresholding": True},
}


def test_report_request_and_rows(google, client):
    google.routes[("POST", f"{DATA}:runReport")] = REPORT
    result = client.run_report(
        ["sessions", "engagementRate"],
        ["country"],
        "1",
        compare_start_date="56daysAgo",
        compare_end_date="29daysAgo",
        order_by=["-sessions"],
        limit=5,
        totals=True,
    )["result"]
    assert result["rows"] == [
        {"country": "Japan", "sessions": 12, "engagementRate": 0.5235}
    ]
    assert result["totals"] == [{"sessions": 12, "engagementRate": 0.5}]
    assert "few users" in result["notes"][0]
    body = google.sent()
    assert [r["name"] for r in body["dateRanges"]] == ["current", "compared"]
    assert body["limit"] == "5" and body["metricAggregations"] == ["TOTAL"]
    assert "dimensionFilter" not in body


def test_overview_compares_with_the_period_before(google, client):
    def row(name, users):
        return {
            "dimensionValues": [{"value": name}],
            "metricValues": [{"value": str(users)}],
        }

    google.routes[("POST", f"{DATA}:runReport")] = {
        "dimensionHeaders": [{"name": "dateRange"}],
        "metricHeaders": [{"name": "activeUsers", "type": "TYPE_INTEGER"}],
        "rows": [row("current", 150), row("previous", 100)],
    }
    result = client.get_overview("1", "2026-12-08", "2026-12-14")["result"]
    assert result["previous_period"] == "2026-12-01 to 2026-12-07"
    assert result["metrics"]["activeUsers"] == {
        "value": 150,
        "previous": 100,
        "change_percent": 50.0,
    }
    assert result["metrics"]["sessions"] == {"value": 0, "previous": 0}


def test_periods():
    today = date.today()
    start, end = previous_period("7daysAgo", "yesterday")
    assert end == str(today - timedelta(days=8))
    assert start == str(today - timedelta(days=14))
    with pytest.raises(ValueError, match="before the start"):
        previous_period("today", "yesterday")
    with pytest.raises(ValueError, match="not a date"):
        previous_period("last week", "today")


def test_realtime(google, client):
    path = ("POST", f"{DATA}:runRealtimeReport")
    google.routes[path] = {
        "metricHeaders": [{"name": "activeUsers", "type": "TYPE_INTEGER"}],
        "rows": [{"metricValues": [{"value": "3"}]}],
    }
    assert client.get_realtime("1")["result"] == {"last_30_minutes": {"activeUsers": 3}}
    google.routes[path] = {}
    assert client.get_realtime("1")["result"] == {"last_30_minutes": {"activeUsers": 0}}
    client.get_realtime("1", by="page")
    assert google.sent()["dimensions"] == [{"name": "unifiedScreenName"}]


def test_funnel_steps(google, client):
    google.routes[("POST", "/v1alpha/properties/1:runFunnelReport")] = {
        "funnelTable": {
            "dimensionHeaders": [{"name": "funnelStepName"}],
            "metricHeaders": [{"name": "activeUsers", "type": "TYPE_INTEGER"}],
            "rows": [
                {
                    "dimensionValues": [{"value": "1. Pricing"}],
                    "metricValues": [{"value": "80"}],
                }
            ],
        }
    }
    steps = [
        {"name": "Pricing", "page_contains": "/pricing"},
        {"event": "sign_up", "page_contains": "/join"},
    ]
    result = client.run_funnel(steps, "1")["result"]
    assert result["steps"] == [{"funnelStepName": "1. Pricing", "activeUsers": 80}]
    sent = google.sent()["funnel"]["steps"]
    assert "funnelFieldFilter" in sent[0]["filterExpression"]
    assert len(sent[1]["filterExpression"]["andGroup"]["expressions"]) == 2
    assert sent[1]["name"] == "sign_up"
    assert "two steps" in client.run_funnel(steps[:1], "1")["error"]
    assert "Step 1 needs" in client.run_funnel([{}, {}], "1")["error"]


def test_retention_uses_whole_past_weeks(google, client):
    google.routes[("POST", f"{DATA}:runReport")] = {
        "dimensionHeaders": [{"name": "cohort"}, {"name": "cohortNthWeek"}],
        "metricHeaders": [
            {"name": "cohortActiveUsers", "type": "TYPE_INTEGER"},
            {"name": "retention", "type": "TYPE_FLOAT"},
        ],
        "rows": [
            {
                "dimensionValues": [{"value": "2026-12-06"}, {"value": "0001"}],
                "metricValues": [{"value": "25"}, {"value": "0.25"}],
            }
        ],
    }
    result = client.get_retention("1", weeks=3)["result"]
    assert result["cohorts"][0]["weeks_later"] == 1
    assert result["cohorts"][0]["retention_percent"] == 25.0
    ranges = [c["dateRange"] for c in google.sent()["cohortSpec"]["cohorts"]]
    assert len(ranges) == 3
    for r in ranges:
        first, last = (date.fromisoformat(r[k]) for k in ("startDate", "endDate"))
        assert first.weekday() == 6 and last.weekday() == 5  # Sunday to Saturday
        assert last < date.today()


def test_field_search(google, client):
    google.routes[("GET", f"{DATA}/metadata")] = {
        "dimensions": [
            {
                "apiName": "landingPage",
                "uiName": "Landing page",
                "description": "First",
            },
            {"apiName": "country", "uiName": "Country"},
        ],
        "metrics": [{"apiName": "sessions", "uiName": "Sessions"}],
    }
    found = client.list_fields("landing page", property_id="1")["result"]
    assert [d["name"] for d in found["dimensions"]] == ["landingPage"]
    assert found["metrics"] == []
    assert (
        "dimensions" not in client.list_fields(kind="metric", property_id="1")["result"]
    )


def test_incompatible_fields(google, client):
    def row(name, state):
        return {"metricMetadata": {"apiName": name}, "compatibility": state}

    google.routes[("POST", f"{DATA}:checkCompatibility")] = {
        "metricCompatibilities": [
            row("itemRevenue", "INCOMPATIBLE"),
            row("other", "INCOMPATIBLE"),
        ]
    }
    result = client.check_fields(["itemRevenue"], ["country"], "1")["result"]
    assert result == {"compatible": False, "incompatible": ["itemRevenue"]}


def test_rows_without_headers():
    assert report_rows({}) == []


# ── setup ───────────────────────────────────────────────────────────────


def test_changes_send_only_the_given_fields(google, client):
    google.routes[("PATCH", DATA)] = {"name": "properties/1", "displayName": "New"}
    assert client.update_property("1", name="New")["result"]["id"] == "1"
    assert google.sent() == {"displayName": "New"}
    assert google.calls[-1].url.params["updateMask"] == "displayName"
    assert "at least one" in client.update_property("1")["error"]


STREAMS = {
    "dataStreams": [
        {
            "name": "properties/1/dataStreams/11",
            "displayName": "Site",
            "webStreamData": {"measurementId": "G-AAA", "defaultUri": "https://a.dev"},
        },
        {
            "name": "properties/1/dataStreams/12",
            "displayName": "App",
            "iosAppStreamData": {"bundleId": "dev.a"},
        },
    ]
}


def test_stream_by_measurement_id_or_the_only_website(google, client):
    google.routes[("GET", f"{DATA}/dataStreams")] = STREAMS
    path = "properties/1/dataStreams/11"
    assert client._stream("properties/1", "G-AAA") == path
    assert client._stream("properties/1", None) == path
    assert client._stream("properties/1", "77") == "properties/1/dataStreams/77"
    with pytest.raises(ValueError, match="No web stream G-ZZZ"):
        client._stream("properties/1", "G-ZZZ")


def test_measurement_settings(google, client):
    path = "/v1alpha/properties/1/dataStreams/11/enhancedMeasurementSettings"
    google.routes[("PATCH", path)] = {"scrollsEnabled": False}
    client.set_measurement({"scrolls": False, "forms": True}, "11", "1")
    assert google.sent() == {"scrollsEnabled": False, "formInteractionsEnabled": True}
    assert "Unknown setting clicks" in client.set_measurement({"clicks": 1})["error"]


def test_key_event_by_name(google, client):
    google.routes[("GET", f"{DATA}/keyEvents")] = {
        "keyEvents": [{"name": "properties/1/keyEvents/9", "eventName": "purchase"}]
    }
    google.routes[("DELETE", f"{DATA}/keyEvents/9")] = {}
    assert client.delete_key_event("purchase", "1")["result"] == {"deleted": "purchase"}
    with pytest.raises(ValueError, match="refund is not a key event"):
        client.delete_key_event("refund", "1")


def test_money_metric_gets_its_restriction(google, client):
    google.routes[("POST", f"{DATA}/customMetrics")] = {"name": "x/1"}
    client.create_custom_metric("tip", "Tip", "currency", property_id="1")
    assert google.sent()["restrictedMetricType"] == ["REVENUE_DATA"]


def test_audience_conditions(google, client):
    google.routes[("POST", "/v1alpha/properties/1/audiences")] = {"name": "x/5"}
    result = client.create_audience(
        "Buyers", "d", ["purchase"], "/shop", days=900, property_id="1"
    )
    assert result["result"]["audience_id"] == "5"
    sent = google.sent()
    assert sent["membershipDurationDays"] == 540
    simple = sent["filterClauses"][0]["simpleFilter"]["filterExpression"]
    groups = simple["andGroup"]["filterExpressions"]
    assert groups[0]["orGroup"]["filterExpressions"] == [
        {"eventFilter": {"eventName": "purchase"}}
    ]
    assert "Give events" in client.create_audience("a", "b", property_id="1")["error"]


# ── outside events ──────────────────────────────────────────────────────


def test_outside_event(google, client):
    google.routes[("GET", f"{DATA}/dataStreams")] = STREAMS
    secrets = ("GET", f"{DATA}/dataStreams/11/measurementProtocolSecrets")
    google.routes[secrets] = {}
    missing = client.send_event("phone_order", property_id="1")
    assert "create_google_analytics_secret" in missing["error"]
    google.routes[secrets] = {
        "measurementProtocolSecrets": [{"name": "x/1", "secretValue": "s3"}]
    }
    google.routes[("POST", "/mp/collect")] = httpx.Response(204)
    sent = client.send_event("phone_order", {"value": 5}, "c.1", property_id="1")
    assert sent["result"] == {"sent": "phone_order", "to": "G-AAA"}
    call = google.calls[-1]
    assert dict(call.url.params) == {"measurement_id": "G-AAA", "api_secret": "s3"}
    assert "authorization" not in call.headers
    google.routes[("POST", "/debug/mp/collect")] = {
        "validationMessages": [{"description": "Bad name"}]
    }
    check = client.send_event("1bad", test=True, property_id="1")["result"]
    assert check == {"valid": False, "problems": ["Bad name"]}


def test_operation_errors_reach_the_agent_as_messages(google, client):
    ops = {op.name: op for op in GoogleAnalyticsProvider().operations()}
    result = run(
        ops["get_google_analytics_property"].fn(client, {"property_id": "G-X"})
    )
    assert result["status"] == "error" and "not a property id" in result["message"]
