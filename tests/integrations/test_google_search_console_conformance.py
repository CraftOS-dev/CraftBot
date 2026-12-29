"""Google Search Console conformance + client tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones. What is real: finding the property of a site,
periods, filters, joining and comparing rows, opportunities, reading
sitemaps, inspecting pages, and proving ownership.
"""

from __future__ import annotations

import gzip
import inspect
import json
from datetime import date, timedelta
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers._google_api as api_mod
import craftos_integrations.providers.google_search_console.client as client_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.google_search_console import (
    GoogleSearchConsoleProvider,
)
from craftos_integrations.providers.google_search_console.client import (
    GoogleSearchConsoleClient,
    before,
    change,
    day,
    level_of,
    merged,
    period,
)

from .conformance import ProviderConformance

CRED = {
    "access_token": "tok",
    "refresh_token": "ref",
    "token_expiry": 9999999999.0,
    "client_id": "cid",
    "client_secret": "sec",
    "email": "Ann@Acme.com",
}
TODAY = date(2026, 12, 25)
DOMAIN = "sc-domain:acme.com"
QUERY = "/webmasters/v3/sites/sc-domain:acme.com/searchAnalytics/query"
MAPS = "/webmasters/v3/sites/sc-domain:acme.com/sitemaps"
INSPECT = "/v1/urlInspection/index:inspect"


class Seq(list):
    """One answer per call; the last one repeats."""


class Api:
    """Scripted Google: ``routes[(method, path)]`` (path decoded) is a body, a
    Response, a Seq of them, or a function of the request."""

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
            message = f"no route {request.method} {request.url.path}"
            return httpx.Response(404, json={"error": {"message": message}})
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def bodies(self, path: str) -> List[Any]:
        return [json.loads(c.content) for c in self.calls if c.url.path == path]


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    fake.routes[("GET", "/webmasters/v3/sites")] = {
        "siteEntry": [
            {"siteUrl": DOMAIN, "permissionLevel": "siteOwner"},
            {"siteUrl": "https://shop.acme.com/", "permissionLevel": "siteFullUser"},
            {"siteUrl": "https://acme.com/blog/", "permissionLevel": "SITE_OWNER"},
            {"siteUrl": "https://old.dev/", "permissionLevel": "siteUnverifiedUser"},
        ]
    }
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    def stream(method, url, **kwargs):
        kwargs.pop("timeout", None)
        return real(transport=httpx.MockTransport(fake)).stream(method, url, **kwargs)

    monkeypatch.setattr(api_mod.httpx, "request", request)
    monkeypatch.setattr(client_mod.httpx, "stream", stream)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(client_mod, "today", lambda: TODAY)
    return fake


@pytest.fixture
def client():
    return GoogleSearchConsoleProvider().build_client(dict(CRED), lambda c: None)


def row(*keys: str, clicks=0, impressions=0, position=1.0) -> Dict[str, Any]:
    return {
        "keys": list(keys),
        "clicks": clicks,
        "impressions": impressions,
        "ctr": clicks / impressions if impressions else 0,
        "position": position,
    }


class TestGoogleSearchConsoleConformance(ProviderConformance):
    provider = GoogleSearchConsoleProvider()
    credential_fixtures = [CRED, {"email": " A@B.co "}, {}]


# ── surface ─────────────────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = GoogleSearchConsoleClient()
    for op in GoogleSearchConsoleProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_sign_in_asks_for_both_permissions():
    provider = GoogleSearchConsoleProvider()
    assert provider_metadata(provider)["auth_type"] == "oauth"
    scopes = provider.oauth_spec().scopes
    assert "https://www.googleapis.com/auth/webmasters" in scopes
    assert "https://www.googleapis.com/auth/siteverification" in scopes


# ── the property of a site ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "asked, found",
    [
        ("acme.com", DOMAIN),
        ("Acme.com/", DOMAIN),
        ("www.acme.com", DOMAIN),
        ("sc-domain:acme.com", DOMAIN),
        ("https://acme.com/pricing", DOMAIN),
        ("shop.acme.com", "https://shop.acme.com/"),
        ("https://shop.acme.com", "https://shop.acme.com/"),
        ("https://acme.com/blog/post", "https://acme.com/blog/"),
    ],
)
def test_a_site_is_found_by_any_name(api, client, asked, found):
    assert client._site(asked) == found


def test_unknown_or_missing_sites_list_the_known_ones(api, client):
    with pytest.raises(ValueError, match="Say which site: sc-domain:acme.com"):
        client._site()
    with pytest.raises(ValueError, match="not in this Search Console"):
        client._site("notacme.com")
    client._sites = [{"siteUrl": DOMAIN, "permissionLevel": "siteOwner"}]
    assert client._site() == DOMAIN
    client._sites = []
    with pytest.raises(ValueError, match="no verified site"):
        client._site()


def test_new_properties_get_the_right_name(client):
    assert client._property("Acme.com") == DOMAIN
    assert client._property("https://acme.com") == "https://acme.com/"
    assert client._property("acme.com/blog") == "https://acme.com/blog/"
    with pytest.raises(ValueError):
        client._property("acme")


# ── dates and numbers ───────────────────────────────────────────────────


def test_periods(monkeypatch):
    monkeypatch.setattr(client_mod, "today", lambda: TODAY)
    assert period(None, None) == (date(2026, 11, 25), date(2026, 12, 22))
    assert period("7daysAgo", "yesterday") == (date(2026, 12, 18), date(2026, 12, 24))
    assert before(date(2026, 12, 8), date(2026, 12, 14)) == (
        date(2026, 12, 1),
        date(2026, 12, 7),
    )
    with pytest.raises(ValueError, match="after the end"):
        period("2026-12-10", "2026-12-01")
    with pytest.raises(ValueError, match="not a date"):
        day("last week", TODAY)


def test_position_weighs_by_impressions():
    both = merged(
        [
            {"clicks": 1, "impressions": 10, "position": 1},
            {"clicks": 1, "impressions": 90, "position": 11},
        ]
    )
    assert both == {"clicks": 2, "impressions": 100, "ctr": 0.02, "position": 10}
    assert merged([])["position"] == 0


def test_change_is_positive_when_the_position_improves():
    now = {"clicks": 12, "impressions": 50, "ctr_percent": 24.0, "position": 3.0}
    then = {"clicks": 10, "impressions": 0, "ctr_percent": 0.0, "position": 5.5}
    assert change(now, then) == {
        "clicks_percent": 20.0,
        "ctr_points": 24.0,
        "position_gain": 2.5,
    }


def test_access_levels_in_both_spellings():
    assert level_of({"permissionLevel": "siteOwner"}) == "owner"
    assert level_of({"permissionLevel": "SITE_UNVERIFIED_USER"}) == "unverified"


# ── reports ─────────────────────────────────────────────────────────────


def test_filters(client):
    group = client._filters(
        [{"field": "query", "op": "regex", "value": "^a"}],
        page="https://acme.com/x",
        country=["USA", "jpn"],
        device="mobile",
    )[0]
    assert group == {
        "groupType": "and",
        "filters": [
            {"dimension": "query", "operator": "includingRegex", "expression": "^a"},
            {
                "dimension": "page",
                "operator": "equals",
                "expression": "https://acme.com/x",
            },
            {"dimension": "device", "operator": "equals", "expression": "MOBILE"},
        ],
        "filterLists": [{"dimension": "country", "expressions": ["usa", "jpn"]}],
    }
    assert client._filters() == []
    for bad, words in (
        ({"field": "country", "value": "Japan"}, "3-letter"),
        ({"field": "query", "value": ["a", "b"]}, "regex"),
        ({"field": "date", "value": "x"}, "start_date"),
        ({"field": "city", "value": "x"}, "Unknown field"),
    ):
        with pytest.raises(ValueError, match=words):
            client._filters([bad])


def test_report_names_its_columns(api, client):
    api.routes[("POST", QUERY)] = {
        "rows": [row("shoes", "MOBILE", clicks=3, impressions=100, position=4.26)],
        "metadata": {"first_incomplete_date": "2026-12-23"},
    }
    result = client.run_report(["query", "device"], "acme.com", fresh=True)["result"]
    assert result["rows"] == [
        {
            "query": "shoes",
            "device": "MOBILE",
            "clicks": 3,
            "impressions": 100,
            "ctr_percent": 3.0,
            "position": 4.3,
        }
    ]
    assert result["still_counting_from"] == "2026-12-23"
    assert api.bodies(QUERY) == [
        {
            "startDate": "2026-11-25",
            "endDate": "2026-12-22",
            "dimensions": ["query", "device"],
            "type": "web",
            "dataState": "all",
            "rowLimit": 100,
            "startRow": 0,
        }
    ]
    # The property goes into the path as one encoded part.
    assert b"/sites/sc-domain%3Aacme.com/" in api.calls[-1].url.raw_path


def test_long_reports_are_read_in_pages(api, client, monkeypatch):
    monkeypatch.setattr(client_mod, "_BATCH", 2)
    api.routes[("POST", QUERY)] = Seq(
        [{"rows": [row("a"), row("b")]}, {"rows": [row("c")]}]
    )
    found = client._rows(DOMAIN, TODAY, TODAY, ["query"], most=10)
    assert [r["keys"][0] for r in found["result"]["rows"]] == ["a", "b", "c"]
    assert [b["startRow"] for b in api.bodies(QUERY)] == [0, 2]


def test_discover_has_no_position_and_ai_has_its_scope(api, client):
    api.routes[("POST", QUERY)] = {"rows": [row("/a", clicks=1, impressions=2)]}
    rows = client.get_top_pages("acme.com", surface="discover")["result"]["pages"]
    assert "position" not in rows[0]
    client.get_top_pages("acme.com", ai_only=True)
    assert api.bodies(QUERY)[-1]["scope"] == "generativeAi"
    with pytest.raises(ValueError, match="ai_only"):
        client.get_top_pages("acme.com", surface="image", ai_only=True)


def test_overview_compares_with_the_days_before(api, client):
    def answer(request):
        body = json.loads(request.content)
        if body.get("dimensions"):
            return {"rows": [row("x", clicks=1, impressions=1)]}
        now = body["startDate"] == "2026-11-25"
        return {"rows": [row(clicks=30 if now else 20, impressions=100, position=2)]}

    api.routes[("POST", QUERY)] = answer
    result = client.get_overview("acme.com")["result"]
    assert result["change"]["clicks_percent"] == 50.0
    assert result["top_queries"][0]["query"] == "x"
    assert result["top_pages"][0]["page"] == "x"
    assert api.bodies(QUERY)[1]["startDate"] == "2026-10-28"
    assert api.bodies(QUERY)[1]["endDate"] == "2026-11-24"


def test_trend_groups_days_into_weeks_and_months(api, client):
    api.routes[("POST", QUERY)] = {
        "rows": [
            row("2026-11-30", clicks=1, impressions=10, position=1),
            row("2026-12-01", clicks=2, impressions=30, position=5),
            row("2026-12-07", clicks=4, impressions=10, position=1),
        ]
    }
    weeks = client.get_trend("week", "acme.com")["result"]["rows"]
    assert [(r["week"], r["clicks"], r["position"]) for r in weeks] == [
        ("2026-11-30", 3, 4.0),
        ("2026-12-07", 4, 1.0),
    ]
    months = client.get_trend("month", "acme.com")["result"]["rows"]
    assert [(r["month"], r["clicks"]) for r in months] == [
        ("2026-11", 1),
        ("2026-12", 6),
    ]
    client.get_trend("hour", "acme.com")
    last = api.bodies(QUERY)[-1]
    assert (last["dataState"], last["dimensions"]) == ("hourly_all", ["hour"])
    assert (last["startDate"], last["endDate"]) == ("2026-12-24", "2026-12-25")


def test_comparison_finds_winners_and_losers(api, client):
    api.routes[("POST", QUERY)] = Seq(
        [
            {
                "rows": [
                    row("up", clicks=9, impressions=90, position=2),
                    row("new", clicks=3, impressions=9, position=8),
                    row("same", clicks=1, impressions=9),
                ]
            },
            {
                "rows": [
                    row("up", clicks=2, impressions=80, position=4),
                    row("gone", clicks=5, impressions=50, position=3),
                    row("same", clicks=1, impressions=9),
                ]
            },
        ]
    )
    result = client.compare("query", "acme.com")["result"]
    assert (result["clicks"], result["clicks_before"]) == (13, 8)
    assert [r["query"] for r in result["gained_most"]] == ["up", "new"]
    assert result["lost_most"] == [
        {
            "query": "gone",
            "clicks": 0,
            "clicks_before": 5,
            "clicks_change": -5,
            "impressions": 0,
            "impressions_before": 50,
            "position_before": 3,
        }
    ]


def test_opportunities_use_the_sites_own_click_rates(api, client):
    api.routes[("POST", QUERY)] = {
        "rows": [
            row("brand", "/", clicks=300, impressions=1000, position=1),
            row("near", "/a", clicks=10, impressions=1000, position=6),
            row("dull", "/b", clicks=1, impressions=1000, position=1.2),
            row("rare", "/c", clicks=0, impressions=20, position=5),
        ]
    }
    result = client.find_opportunities("acme.com")["result"]
    assert [r["query"] for r in result["nearly_on_top"]] == ["near"]
    assert [r["query"] for r in result["shown_but_rarely_clicked"]] == ["dull"]
    assert result["shown_but_rarely_clicked"][0]["typical_ctr_percent"] == 15.05
    assert result["nearly_on_top"][0]["clicks_if_top_3"] == 140


def test_rival_pages(api, client):
    api.routes[("POST", QUERY)] = {
        "rows": [
            row("shoes", "/a", clicks=2, impressions=60),
            row("shoes", "/b", clicks=5, impressions=40),
            row("shoes", "/c", impressions=2),
            row("alone", "/a", impressions=500),
        ]
    }
    found = client.find_cannibalization("acme.com")["result"]["queries"]
    assert [q["query"] for q in found] == ["shoes"]
    assert [p["page"] for p in found[0]["pages"]] == ["/b", "/a"]


def test_one_search_in_detail(api, client):
    api.routes[("POST", QUERY)] = {"rows": [row("x", clicks=1, impressions=2)]}
    result = client.get_query_report(" Invoice  Template ", "acme.com")["result"]
    assert result["query"] == "invoice template"
    assert result["pages"][0]["page"] == result["countries"][0]["country"] == "x"
    assert all(
        b["dimensionFilterGroups"][0]["filters"]
        == [
            {
                "dimension": "query",
                "operator": "equals",
                "expression": "invoice template",
            }
        ]
        for b in api.bodies(QUERY)
    )


def test_rankings_count_searches_per_place(api, client):
    api.routes[("POST", QUERY)] = Seq(
        [
            {
                "rows": [
                    row("a", clicks=9, position=1.2),
                    row("b", clicks=1, position=3.04),
                    row("c", position=3.4),
                    row("d", position=48),
                ]
            },
            {"rows": [row("a", clicks=4, position=10)]},
        ]
    )
    places = client.get_rankings("acme.com")["result"]["positions"]
    assert places["1_to_3"] == {
        "searches_now": 2,
        "clicks_now": 10,
        "searches_before": 0,
        "clicks_before": 0,
    }
    assert places["4_to_10"]["searches_now"] == 1
    assert places["4_to_10"]["clicks_before"] == 4
    assert places["21_and_lower"]["searches_now"] == 1


def test_all_sites_side_by_side(api, client):
    api.routes[("POST", QUERY)] = {"rows": [row(clicks=2, impressions=9)]}
    shop = "/webmasters/v3/sites/https://shop.acme.com//searchAnalytics/query"
    api.routes[("POST", shop)] = {"rows": [row(clicks=8, impressions=9)]}
    rows = client.compare_sites()["result"]["sites"]
    assert [r["site"] for r in rows] == [
        "https://shop.acme.com/",
        DOMAIN,
        "https://acme.com/blog/",  # no answer, so it comes last with its reason
    ]
    assert rows[0]["clicks_change_percent"] == 0.0 and "error" in rows[2]


def test_new_searches(api, client):
    api.routes[("POST", QUERY)] = Seq(
        [
            {"rows": [row("old", impressions=1)]},
            {
                "rows": [
                    row("old", clicks=9, impressions=90),
                    row("rare", impressions=3),
                    row("fresh", clicks=1, impressions=30),
                ]
            },
        ]
    )
    result = client.find_new_queries("acme.com")["result"]
    assert [q["query"] for q in result["queries"]] == ["fresh"]
    assert api.bodies(QUERY)[0]["startDate"] == "2026-08-27"
    assert api.bodies(QUERY)[0]["endDate"] == "2026-11-24"


def test_fading_pages_fall_step_by_step(api, client):
    def rows(**clicks):
        return {"rows": [row(k, clicks=v) for k, v in clicks.items()]}

    api.routes[("POST", QUERY)] = Seq(
        [
            rows(fading=100, dip=100, steady=100, small=3),
            rows(fading=60, dip=10, steady=95, small=2),
            rows(fading=20, dip=90, steady=90),
        ]
    )
    result = client.find_fading_pages("acme.com")["result"]
    assert result["pages"] == [
        {"page": "fading", "clicks": [100, 60, 20], "lost_percent": 80}
    ]
    assert result["periods"] == [
        "2026-06-26 to 2026-08-24",
        "2026-08-25 to 2026-10-23",
        "2026-10-24 to 2026-12-22",
    ]


def test_export_writes_a_new_csv(api, client, tmp_path):
    api.routes[("POST", QUERY)] = {"rows": [row("a, b", clicks=1, impressions=2)]}
    target = tmp_path / "out" / "q.csv"
    result = client.export_report(str(target), ["query"], "acme.com")["result"]
    assert result["rows"] == 1
    assert target.read_text(encoding="utf-8-sig").splitlines() == [
        "query,clicks,impressions,ctr_percent,position",
        '"a, b",1,2,50.0,1.0',
    ]
    with pytest.raises(ValueError, match="exists already"):
        client.export_report(str(target), ["query"], "acme.com")
    with pytest.raises(ValueError, match=".csv"):
        client.export_report("x.txt", ["query"], "acme.com")


# ── indexing ────────────────────────────────────────────────────────────


def verdict(state: str, coverage: str, **more: Any) -> Dict[str, Any]:
    index = {"verdict": state, "coverageState": coverage, **more}
    return {"inspectionResult": {"indexStatusResult": index}}


def test_inspection_reports_problems_only(api, client):
    answer = verdict(
        "NEUTRAL",
        "Excluded by 'noindex' tag",
        pageFetchState="SUCCESSFUL",
        robotsTxtState="ALLOWED",
        indexingState="BLOCKED_BY_META_TAG",
        userCanonical="https://acme.com/a",
        googleCanonical="https://acme.com/a",
    )
    answer["inspectionResult"]["richResultsResult"] = {
        "detectedItems": [
            {
                "richResultType": "Product snippets",
                "items": [{"issues": [{"issueMessage": "Missing price"}]}] * 2,
            }
        ]
    }
    api.routes[("POST", INSPECT)] = answer
    assert client.inspect_page("/a", "acme.com")["result"] == {
        "page": "https://acme.com/a",
        "indexed": False,
        "status": "Excluded by 'noindex' tag",
        "blocked_by": "BLOCKED_BY_META_TAG",
        "rich_results": ["Product snippets"],
        "rich_result_problems": ["Product snippets: Missing price"],
    }
    assert api.bodies(INSPECT) == [
        {"siteUrl": DOMAIN, "inspectionUrl": "https://acme.com/a"}
    ]


def test_many_pages_keep_their_order_and_errors(api, client):
    def answer(request):
        page = json.loads(request.content)["inspectionUrl"]
        if page.endswith("/bad"):
            return httpx.Response(400, json={"error": {"message": "Bad address"}})
        return verdict("PASS", "Submitted and indexed")

    api.routes[("POST", INSPECT)] = answer
    result = client.inspect_pages(["/a", "/bad", "acme.com/c"], "acme.com")["result"]
    assert result["indexed"] == 2
    assert [p["page"] for p in result["pages"]] == [
        "https://acme.com/a",
        "https://acme.com/bad",
        "https://acme.com/c",
    ]
    assert result["pages"][1]["error"] == "Bad address"


def test_unindexed_pages_come_from_the_sitemaps(api, client):
    api.routes[("GET", MAPS)] = {"sitemap": [{"path": "https://acme.com/index.xml"}]}
    api.routes[("GET", "/index.xml")] = httpx.Response(
        200,
        text="<sitemapindex><sitemap><loc>https://acme.com/a.xml.gz</loc></sitemap>"
        "<sitemap><loc>https://acme.com/gone.xml</loc></sitemap></sitemapindex>",
    )
    pages = "".join(
        f"<url><loc> https://acme.com/{p} </loc></url>"
        for p in ("seen", "one", "two?a=1&amp;b=2", "three")
    )
    api.routes[("GET", "/a.xml.gz")] = httpx.Response(
        200, content=gzip.compress(f"<urlset>{pages}</urlset>".encode())
    )
    api.routes[("POST", QUERY)] = {"rows": [row("https://acme.com/seen")]}

    def answer(request):
        page = json.loads(request.content)["inspectionUrl"]
        if page.endswith("/one"):
            return verdict("PASS", "Submitted and indexed")
        return verdict("NEUTRAL", "Crawled - currently not indexed")

    api.routes[("POST", INSPECT)] = answer
    result = client.find_unindexed("acme.com", limit=2)["result"]
    assert result["pages_in_sitemaps"] == 4
    assert result["shown_in_search_lately"] == 1
    assert (result["inspected"], result["not_indexed"]) == (2, 1)
    assert result["reasons"] == {"Crawled - currently not indexed": 1}
    assert result["pages"][0]["page"] == "https://acme.com/two?a=1&b=2"
    assert (result["next_offset"], result["left_to_inspect"]) == (2, 1)
    assert "HTTP 404" in result["sitemap_problems"][0]
    rest = client.find_unindexed("acme.com", limit=2, offset=2)["result"]
    assert rest["inspected"] == 1 and "next_offset" not in rest


def test_reading_a_sitemap(api, client):
    api.routes[("GET", MAPS)] = {}
    api.routes[("GET", "/sitemap.xml")] = httpx.Response(
        200, text="https://acme.com/a\nhttps://acme.com/blog/b\nhttps://acme.com/blog/c"
    )
    result = client.read_sitemap("acme.com", contains="/blog/", limit=1)["result"]
    assert result == {
        "sitemaps": ["https://acme.com/sitemap.xml"],
        "total": 2,
        "pages": ["https://acme.com/blog/b"],
        "next_offset": 1,
    }


# ── sitemaps, sites and ownership ───────────────────────────────────────


def test_sitemaps(api, client):
    api.routes[("GET", MAPS)] = {
        "sitemap": [
            {
                "path": "https://acme.com/s.xml",
                "errors": "1",
                "contents": [{"type": "web", "submitted": "40"}],
            }
        ]
    }
    listed = client.list_sitemaps("acme.com")["result"]["sitemaps"]
    assert listed == [
        {"address": "https://acme.com/s.xml", "pages": 40, "errors": 1, "warnings": 0}
    ]
    path = f"{MAPS}/https://acme.com/s.xml"
    api.routes[("PUT", path)] = httpx.Response(204)
    done = client.submit_sitemap("/s.xml", "acme.com")
    assert done["result"]["submitted"] == "https://acme.com/s.xml"
    assert api.calls[-1].url.raw_path.endswith(
        b"/sitemaps/https%3A%2F%2Facme.com%2Fs.xml"
    )


def test_adding_a_site_says_how_to_verify_it(api, client):
    api.routes[("PUT", "/webmasters/v3/sites/sc-domain:new.dev")] = httpx.Response(204)
    api.routes[("GET", "/webmasters/v3/sites")] = {
        "siteEntry": [
            {"siteUrl": "sc-domain:new.dev", "permissionLevel": "siteUnverifiedUser"}
        ]
    }
    api.routes[("POST", "/siteVerification/v1/token")] = {
        "token": "google-site-verification=abc"
    }
    result = client.add_site("new.dev")["result"]
    assert result["verified"] is False
    assert result["to_verify"]["token"] == "google-site-verification=abc"
    assert "TXT record for new.dev" in result["to_verify"]["do_this"]
    assert api.bodies("/siteVerification/v1/token") == [
        {
            "site": {"type": "INET_DOMAIN", "identifier": "new.dev"},
            "verificationMethod": "DNS_TXT",
        }
    ]
    with pytest.raises(ValueError, match="dns or cname only"):
        client.get_verification_token("new.dev", "meta")


def test_verifying_also_adds_the_site(api, client):
    path = "/siteVerification/v1/webResource"
    api.routes[("POST", path)] = {"id": "x", "owners": ["ann@acme.com"]}
    api.routes[("PUT", "/webmasters/v3/sites/https://new.dev/")] = httpx.Response(204)
    result = client.verify_site("https://new.dev", "meta")["result"]
    assert result == {
        "site": "https://new.dev/",
        "verified": True,
        "owners": ["ann@acme.com"],
    }
    assert api.calls[0].url.params["verificationMethod"] == "META"
    api.routes[("POST", path)] = httpx.Response(
        400, json={"error": {"message": "The necessary token was not found."}}
    )
    assert "up to a day" in client.verify_site("new.dev")["error"]


def test_owners(api, client):
    path = "/siteVerification/v1/webResource"
    api.routes[("GET", path)] = {
        "items": [
            {
                "id": "dns%3A%2F%2Facme.com",
                "site": {"type": "INET_DOMAIN", "identifier": "acme.com"},
                "owners": ["ann@acme.com"],
            }
        ]
    }
    api.routes[("PUT", f"{path}/dns://acme.com")] = lambda r: json.loads(r.content)
    result = client.change_owner("acme.com", "ben@acme.com")["result"]
    assert result["owners"] == ["ann@acme.com", "ben@acme.com"]
    # Google's ids are encoded already and must not be encoded twice.
    assert api.calls[-1].url.raw_path.endswith(b"/webResource/dns%3A%2F%2Facme.com")
    with pytest.raises(ValueError, match="not an owner"):
        client.change_owner("acme.com", "eve@x.co", remove=True)
    with pytest.raises(ValueError, match="Verified: acme.com"):
        client.unverify_site("other.dev")


def test_default_period_ends_at_the_last_final_day():
    first, last = period(None, None)
    assert last - first == timedelta(days=27)
    assert (client_mod.today() - last).days == 3
