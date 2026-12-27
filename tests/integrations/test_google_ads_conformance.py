"""Google Ads provider conformance + client tests.

No network: httpx runs against a mock transport, so the requests checked here
are the real encoded ones. What is real: finding accounts behind managers,
names turned into ids, figures worked out from counts, texts checked against
Google's limits, whole campaigns in one step, partial changes, and the errors
Google hides inside its answers.
"""

from __future__ import annotations

import base64
import inspect
import json
from datetime import date, timedelta
from typing import Any, Dict, List

import httpx
import pytest

import craftos_integrations.providers._google_api as api_mod
from craftos_integrations.contracts import provider_metadata
from craftos_integrations.providers.google_ads import GoogleAdsProvider
from craftos_integrations.providers.google_ads import _shapes as shape
from craftos_integrations.providers.google_ads.client import GoogleAdsClient

from .conformance import ProviderConformance

CRED = {
    "access_token": "tok",
    "refresh_token": "ref",
    "token_expiry": 9999999999.0,
    "client_id": "cid",
    "client_secret": "sec",
    "email": "ann@acme.com",
}
SHOP, BLOG, BOSS = "1111111111", "2222222222", "9999999999"
SEARCH = "/v26/customers/{}/googleAds:search"
MUTATE = f"/v26/customers/{SHOP}/googleAds:mutate"
HEADLINES = ["Running Shoes", "Free Shipping", "Shop the Sale"]
DESCRIPTIONS = ["Light shoes for every road.", "Order today, wear tomorrow."]


def client_row(ident: str, name: str, manager: bool = False) -> Dict[str, Any]:
    return {
        "customerClient": {
            "id": ident,
            "descriptiveName": name,
            "currencyCode": "MYR",
            "manager": manager,
        }
    }


class Api:
    """Scripted Google Ads. ``tables`` answers queries by the resource after
    FROM: a list of rows, or a function of the query."""

    def __init__(self) -> None:
        self.routes: Dict[Any, Any] = {
            ("GET", "/v26/customers:listAccessibleCustomers"): {
                "resourceNames": [f"customers/{SHOP}"]
            }
        }
        self.tables: Dict[str, Any] = {"customer_client": [client_row(SHOP, "Shop")]}
        self.queries: List[str] = []
        self.calls: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        path = request.url.path
        answer = self.routes.get((request.method, path))
        if answer is None and path.endswith("googleAds:search"):
            query = json.loads(request.content)["query"]
            self.queries.append(query)
            table = self.tables.get(query.split(" FROM ")[1].split()[0], [])
            answer = {"results": table(query, request) if callable(table) else table}
        if callable(answer):
            answer = answer(request)
        if answer is None:
            return failure("NOT_FOUND", f"no route {path}")
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def operations(self) -> List[Dict[str, Any]]:
        sent = [json.loads(c.content) for c in self.calls if c.url.path == MUTATE]
        return [o for body in sent for o in body["mutateOperations"]]


def failure(code: str, message: str = "No", status: int = 400, **more: Any) -> Any:
    error = {"errorCode": {"someError": code}, "message": message, **more}
    body = {
        "error": {
            "message": "Request contains an invalid argument.",
            "details": [{"@type": "GoogleAdsFailure", "errors": [error]}],
        }
    }
    return httpx.Response(status, json=body)


def made(*names: str) -> Dict[str, Any]:
    return {
        "mutateOperationResponses": [
            {"result": {"resourceName": f"customers/{SHOP}/{n}"}} if n else {}
            for n in names
        ]
    }


@pytest.fixture
def api(monkeypatch):
    fake = Api()
    real = httpx.Client

    def request(method, url, **kwargs):
        timeout = kwargs.pop("timeout", None)
        with real(transport=httpx.MockTransport(fake), timeout=timeout) as http:
            return http.request(method, url, **kwargs)

    monkeypatch.setattr(api_mod.httpx, "request", request)
    monkeypatch.setattr(api_mod.time, "sleep", lambda s: None)
    return fake


@pytest.fixture
def client():
    return GoogleAdsProvider().build_client(dict(CRED), lambda c: None)


class TestGoogleAdsConformance(ProviderConformance):
    provider = GoogleAdsProvider()
    credential_fixtures = [CRED, {"email": " A@B.co "}, {}]


# ── surface ─────────────────────────────────────────────────────────────


def test_every_operation_input_is_a_client_argument():
    client = GoogleAdsClient()
    for op in GoogleAdsProvider().operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) <= set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name


def test_users_enter_nothing_but_their_google_account():
    provider = GoogleAdsProvider()
    meta = provider_metadata(provider)
    assert meta["auth_type"] == "oauth" and not meta.get("fields")
    assert "https://www.googleapis.com/auth/adwords" in provider.oauth_spec().scopes


# ── pure pieces ─────────────────────────────────────────────────────────


def test_money_in_and_out():
    assert [shape.micros(x) for x in (25, 1.005, "0.3")] == [
        "25000000",
        "1000000",
        "300000",
    ]
    assert shape.money("12345678") == 12.35 and shape.money(None) is None
    for bad in ("ten", -1):
        with pytest.raises(ValueError):
            shape.micros(bad)


def test_figures_come_from_the_counts():
    out = shape.numbers(
        {
            "impressions": "1000",
            "clicks": "50",
            "costMicros": "100000000",
            "conversions": 4.0,
            "conversionsValue": 400,
        }
    )
    assert out == {
        "cost": 100.0,
        "impressions": 1000,
        "clicks": 50,
        "ctr_percent": 5.0,
        "average_cpc": 2.0,
        "conversions": 4.0,
        "cost_per_conversion": 25.0,
        "conversion_rate_percent": 8.0,
        "conversion_value": 400.0,
        "roas": 4.0,
    }
    assert shape.numbers({})["average_cpc"] is None


@pytest.mark.parametrize(
    "written, text, match",
    [
        ("[running shoes]", "running shoes", "EXACT"),
        ('"trail shoes"', "trail shoes", "PHRASE"),
        ("shoes", "shoes", "BROAD"),
        ({"text": "shoes", "match": "exact"}, "shoes", "EXACT"),
    ],
)
def test_keywords_as_written_in_google_ads(written, text, match):
    info = shape.keyword(written)
    assert info == {"text": text, "matchType": match}
    assert shape.keyword(shape.shown_keyword(info)) == info


def test_ad_texts_are_checked_before_google_sees_them():
    ad = shape.search_ad(HEADLINES, DESCRIPTIONS, "shoes", None)
    assert ad["headlines"][0] == {"text": "Running Shoes"} and ad["path1"] == "shoes"
    pinned = shape.ad_texts([{"text": "A", "pin": 1}, "B", "C"], "headline", 3, 15, 30)
    assert pinned[0]["pinnedField"] == "HEADLINE_1"
    with pytest.raises(ValueError, match="at most 30"):
        shape.search_ad([*HEADLINES, "x" * 31], DESCRIPTIONS, None, None)
    # Wide letters count twice, so 16 of them are too many.
    with pytest.raises(ValueError, match=r"\(32\)"):
        shape.search_ad([*HEADLINES, "靴" * 16], DESCRIPTIONS, None, None)
    with pytest.raises(ValueError, match="needs 3 to 15 headlines, not 2"):
        shape.search_ad(HEADLINES[:2], DESCRIPTIONS, None, None)
    with pytest.raises(ValueError, match="different"):
        shape.search_ad(["A", "a", "B"], DESCRIPTIONS, None, None)


def test_bidding_names_the_fields_it_sets():
    assert shape.bidding("maximize_clicks") == (
        {"targetSpend": {}},
        ["targetSpend.cpcBidCeilingMicros"],
    )
    assert shape.bidding("maximize conversions", target_cpa=20)[0] == {
        "maximizeConversions": {"targetCpaMicros": "20000000"}
    }
    share, fields = shape.bidding(
        "impression_share", max_cpc=2, share_percent=80, place="top"
    )
    assert share["targetImpressionShare"]["locationFractionMicros"] == "800000"
    assert len(fields) == 3
    with pytest.raises(ValueError, match="goes with maximize_conversions"):
        shape.bidding("manual_cpc", target_cpa=5)


def test_schedule():
    slots = shape.schedule([{"days": ["Mon", "friday"], "from": "9:00", "to": "17:30"}])
    assert slots[1] == {
        "dayOfWeek": "FRIDAY",
        "startHour": 9,
        "startMinute": "ZERO",
        "endHour": 17,
        "endMinute": "THIRTY",
    }
    assert len(shape.schedule([{"from": "8"}])) == 7
    for bad in ({"from": "9:10"}, {"days": ["x"]}, {"to": "25"}):
        with pytest.raises(ValueError):
            shape.schedule([bad])


def test_queries_are_escaped():
    assert shape.quoted("O'Neil\\") == "'O\\'Neil\\\\'"
    assert shape.holding("50%_[a]") == "'%50[%][_][[]a[]]%'"
    assert (
        shape.gaql(["a", "a", "b"], "t", ["x = 1", None], "a", 5)
        == "SELECT a, b FROM t WHERE x = 1 ORDER BY a LIMIT 5"
    )


def test_rows_become_flat():
    row = {
        "campaign": {"resourceName": "customers/1/campaigns/2", "name": "A"},
        "metrics": {"costMicros": "2500000", "ctr": 0.051, "averageCpc": 1500000},
    }
    assert shape.flat(row) == {
        "campaign.name": "A",
        "metrics.cost": 2.5,
        "metrics.ctr_percent": 5.1,
        "metrics.average_cpc": 1.5,
    }


# ── accounts ────────────────────────────────────────────────────────────


def test_accounts_behind_a_manager_go_through_it(api, client):
    api.routes[("GET", "/v26/customers:listAccessibleCustomers")] = {
        "resourceNames": [f"customers/{BOSS}", f"customers/{SHOP}", "customers/3"]
    }

    def tree(query, request):
        if BOSS in request.url.path:
            return [
                client_row(BOSS, "Boss", manager=True),
                client_row(SHOP, "Shop"),
                client_row(BLOG, "Blog"),
            ]
        return [client_row(SHOP, "Shop")] if SHOP in request.url.path else []

    api.tables["customer_client"] = tree
    api.routes[("POST", SEARCH.format("3"))] = failure("CUSTOMER_NOT_ENABLED")
    rows = client.list_accounts()["result"]["accounts"]
    assert {r["name"]: r.get("through") for r in rows} == {
        "Boss": None,
        "Shop": None,  # opened directly, although the manager has it too
        "Blog": "999-999-9999",
    }
    client.get_account("blog")
    assert api.calls[-1].headers["login-customer-id"] == BOSS
    client.get_account("111-111-1111")
    assert api.calls[-1].headers["login-customer-id"] == SHOP
    with pytest.raises(ValueError, match=r"Say which Ads account: .*Shop \(111-111"):
        client.get_account()
    with pytest.raises(ValueError, match="no account 'Nope'"):
        client.get_account("Nope")


def test_the_only_account_needs_no_name(api, client):
    api.tables["customer"] = [{"customer": {"optimizationScore": 0.817}}]
    assert client.get_account()["result"]["optimization_score_percent"] == 81.7


@pytest.mark.parametrize(
    "code, words",
    [
        ("CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION", "Explorer access"),
        ("DEVELOPER_TOKEN_NOT_APPROVED", "Basic access"),
        ("NOT_ADS_USER", "no Google Ads account"),
        ("TWO_STEP_VERIFICATION_NOT_ENROLLED", "2-Step Verification"),
    ],
)
def test_refusals_say_who_can_fix_them(api, client, code, words):
    api.routes[("GET", "/v26/customers:listAccessibleCustomers")] = failure(
        code, status=403
    )
    with pytest.raises(ValueError, match=words):
        client.list_accounts()


def test_the_reason_inside_an_error_is_shown(api, client):
    api.tables["campaign"] = [{"campaign": {"id": "5", "name": "Brand"}}]
    api.routes[("POST", MUTATE)] = failure(
        "POLICY_FINDING",
        "The resource has been disapproved.",
        trigger={"stringValue": "cheap!!!"},
        details={"policyFindingDetails": {"policyTopicEntries": [{"topic": "PUNC"}]}},
    )
    with pytest.raises(ValueError) as e:
        client.update_campaign("brand", name="N")
    assert str(e.value) == (
        "The resource has been disapproved: cheap!!! (policy: PUNC)."
    )


# ── reports ─────────────────────────────────────────────────────────────


def test_overview_compares_equal_periods(api, client):
    api.tables["customer"] = lambda q, r: [
        {"metrics": {"clicks": "20" if "2026-12-01' AND" in q else "10"}}
    ]
    result = client.get_overview(start_date="2026-12-01", end_date="2026-12-10")
    assert result["result"]["change"] == {"clicks_percent": 100.0}
    assert "BETWEEN '2026-11-21' AND '2026-11-30'" in api.queries[-2]


def test_breakdown_adds_up_and_names_places(api, client):
    def views(clicks, place):
        return {
            "segments": {"geoTargetCity": f"geoTargetConstants/{place}"},
            "metrics": {"clicks": clicks, "costMicros": "1000000"},
        }

    api.tables["user_location_view"] = [views("1", 5), views("2", 7), views("3", 5)]
    api.tables["geo_target_constant"] = [
        {"geoTargetConstant": {"id": "5", "canonicalName": "Ipoh,Perak,Malaysia"}}
    ]
    rows = client.get_breakdown("city")["result"]["rows"]
    assert [(r["city"], r["clicks"], r["cost"]) for r in rows] == [
        ("Ipoh,Perak,Malaysia", 4, 2.0),
        ("geoTargetConstants/7", 2, 1.0),
    ]
    assert "geo_target_constant.id IN (5, 7)" in api.queries[-1]


def test_free_queries_only_read(api, client):
    api.tables["campaign"] = [{"campaign": {"name": "A"}}] * 3
    result = client.run_query("select campaign.name FROM campaign;", limit=2)["result"]
    assert len(result["rows"]) == 2 and "first 2 rows" in result["note"]
    assert api.queries[-1] == "select campaign.name FROM campaign"
    with pytest.raises(ValueError, match="only read"):
        client.run_query("REMOVE campaign")


def test_long_answers_are_read_in_pages(api, client):
    def pages(request):
        token = json.loads(request.content).get("pageToken")
        row = {"campaign": {"name": token or "first"}}
        return {"results": [row], **({} if token else {"nextPageToken": "second"})}

    client._accounts()
    api.routes[("POST", SEARCH.format(SHOP))] = pages
    rows = client._rows({"id": SHOP, "login": SHOP}, "SELECT campaign.name FROM x")
    assert [r["campaign"]["name"] for r in rows] == ["first", "second"]


def test_waste_warns_when_nothing_is_measured(api, client):
    api.tables["customer"] = [{"metrics": {"costMicros": "9000000"}}]
    api.tables["search_term_view"] = [
        {
            "searchTermView": {"searchTerm": "free shoes"},
            "campaign": {"name": "A"},
            "metrics": {"costMicros": "4000000", "clicks": "2"},
        }
    ]
    result = client.find_waste(min_cost=3)["result"]
    assert result["search_terms"] == [
        {"search_term": "free shoes", "campaign": "A", "cost": 4.0, "clicks": 2}
    ]
    assert "conversion tracking" in result["note"]
    assert "metrics.cost_micros > 3000000" in api.queries[-1]


def test_pacing(api, client, monkeypatch):
    class Day(date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 11)

    monkeypatch.setattr("craftos_integrations.providers.google_ads.client.date", Day)
    api.tables["campaign"] = lambda q, r: (
        [{"campaign": {"id": "5"}, "metrics": {"costMicros": "50000000"}}]
        if "metrics.cost_micros" in q
        else [
            {
                "campaign": {
                    "id": "5",
                    "name": "A",
                    "primaryStatusReasons": ["BUDGET_CONSTRAINED"],
                },
                "campaignBudget": {"resourceName": "b", "amountMicros": "10000000"},
            }
        ]
    )
    result = client.get_budget_pacing()["result"]
    assert result["days_passed"] == 10 and result["expected_by_month_end"] == 155.0
    assert result["campaigns"][0]["used_percent"] == 50
    assert result["campaigns"][0]["held_back_by_budget"] is True


# ── campaigns ───────────────────────────────────────────────────────────


@pytest.fixture
def places(api):
    def suggest(request):
        name = json.loads(request.content)["locationNames"]["names"][0]
        found = [("9", "Ipoh Road", "50"), ("5", "Ipoh", "10"), ("6", "Ipoh", "8")]
        return {
            "geoTargetConstantSuggestions": [
                {
                    "searchTerm": name,
                    "reach": reach,
                    "geoTargetConstant": {
                        "id": i,
                        "name": n,
                        "canonicalName": f"{n},MY",
                    },
                }
                for i, n, reach in (found if name == "Ipoh" else [])
            ]
        }

    api.routes[("POST", "/v26/geoTargetConstants:suggest")] = suggest
    return api


def group(**more: Any) -> Dict[str, Any]:
    return {
        "keywords": ["[shoes]", {"text": "boots", "max_cpc": 2}],
        "headlines": HEADLINES,
        "descriptions": DESCRIPTIONS,
        "url": "acme.com/shoes",
        **more,
    }


def test_a_whole_campaign_in_one_paused_step(places, client):
    places.routes[("POST", MUTATE)] = made("campaignBudgets/1", "campaigns/77")
    result = client.create_search_campaign(
        "Shoes",
        25,
        [group(name="G")],
        ["Ipoh", "2458"],
        negative_keywords=['"free"'],
        end_date="2027-02-28",
    )["result"]
    assert result["ref"] == "campaigns/77" and result["status"] == "PAUSED"
    assert result["locations"] == ["Ipoh,MY", "2458"]
    kinds = [next(iter(o)) for o in places.operations()]
    assert kinds == [
        "campaignBudgetOperation",
        "campaignOperation",
        "campaignCriterionOperation",
        "campaignCriterionOperation",
        "campaignCriterionOperation",
        "adGroupOperation",
        "adGroupCriterionOperation",
        "adGroupCriterionOperation",
        "adGroupAdOperation",
    ]
    made_ = [next(iter(o.values()))["create"] for o in places.operations()]
    assert made_[0]["amountMicros"] == "25000000"
    assert made_[0]["explicitlyShared"] is False
    assert made_[1]["status"] == "PAUSED"
    assert made_[1]["campaignBudget"] == made_[0]["resourceName"]
    assert made_[1]["targetSpend"] == {}
    assert made_[1]["endDateTime"] == "2027-02-28 23:59:59"
    assert (
        made_[1]["containsEuPoliticalAdvertising"]
        == "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"
    )
    assert made_[2]["location"] == {"geoTargetConstant": "geoTargetConstants/5"}
    assert made_[4]["negative"] is True
    assert made_[7]["cpcBidMicros"] == "2000000"
    assert made_[8]["adGroup"] == made_[5]["resourceName"]
    assert made_[8]["ad"]["finalUrls"] == ["https://acme.com/shoes"]


def test_a_campaign_can_be_checked_only(places, client):
    places.routes[("POST", MUTATE)] = {}
    result = client.create_search_campaign("S", 5, [group()], ["Ipoh"], check_only=True)
    assert result["result"]["valid"] is True
    assert json.loads(places.calls[-1].content)["validateOnly"] is True


def test_wrong_campaigns_are_refused_before_google(places, client):
    with pytest.raises(ValueError, match="Ad group 1: .*headline"):
        client.create_search_campaign("S", 5, [group(headlines=["A"])], ["Ipoh"])
    with pytest.raises(ValueError, match="no place 'Atlantis'"):
        client.create_search_campaign("S", 5, [group()], ["Atlantis"])
    assert not places.operations()


def test_a_shared_budget_needs_a_yes(api, client):
    budget = {"referenceCount": "3", "amountMicros": "10000000"}
    api.tables["campaign"] = [
        {
            "campaign": {"id": "5", "campaignBudget": f"customers/{SHOP}/x/1"},
            "campaignBudget": budget,
        }
    ]
    api.routes[("POST", MUTATE)] = {}
    with pytest.raises(ValueError, match="3 campaigns share this budget of 10.0"):
        client.update_campaign("5", daily_budget=20)
    result = client.update_campaign("5", daily_budget=20, change_shared_budget=True)
    assert result["result"]["daily_budget_before"] == 10.0
    assert api.operations() == [
        {
            "campaignBudgetOperation": {
                "update": {
                    "resourceName": f"customers/{SHOP}/x/1",
                    "amountMicros": "20000000",
                },
                "updateMask": "amountMicros",
            }
        }
    ]


def test_changing_the_bidding(api, client):
    api.routes[("POST", MUTATE)] = {}
    client.update_campaign("5", bidding="maximize_clicks", search_partners=False)
    operation = api.operations()[0]["campaignOperation"]
    assert operation["updateMask"] == (
        "networkSettings.targetSearchNetwork,targetSpend.cpcBidCeilingMicros"
    )
    assert operation["update"]["targetSpend"] == {}
    with pytest.raises(ValueError, match="Name the bidding"):
        client.update_campaign("5", target_cpa=5)


def test_refs_choose_the_right_operation(api, client):
    api.routes[("POST", MUTATE)] = {}
    client.set_status(["campaigns/1", f"customers/{SHOP}/adGroupAds/2~3"], "paused")
    first, second = api.operations()
    assert first["campaignOperation"]["update"]["status"] == "PAUSED"
    assert (
        second["adGroupAdOperation"]["update"]["resourceName"]
        == f"customers/{SHOP}/adGroupAds/2~3"
    )
    client.remove(["campaignCriteria/1~9"])
    assert api.operations()[-1] == {
        "campaignCriterionOperation": {
            "remove": f"customers/{SHOP}/campaignCriteria/1~9"
        }
    }
    for bad in ("Brand", "campaignCriteria/1~9"):
        with pytest.raises(ValueError, match="not a ref for this"):
            client.set_status([bad], "enabled")


def test_locations_can_be_added_or_replaced(places, client):
    base = f"customers/{SHOP}/campaignCriteria"
    places.tables["campaign_criterion"] = [
        {
            "campaignCriterion": {
                "resourceName": f"{base}/5~{i}",
                "location": {"geoTargetConstant": f"geoTargetConstants/{i}"},
            }
        }
        for i in ("5", "8")
    ]
    places.routes[("POST", MUTATE)] = {}
    client.set_locations("5", ["Ipoh"])
    assert not places.operations()  # it is there already
    result = client.set_locations("5", ["Ipoh"], exclude=["99"], replace=True)
    assert result["result"]["removed"] == 1
    created, removed = places.operations()
    assert created["campaignCriterionOperation"]["create"]["negative"] is True
    assert removed == {"campaignCriterionOperation": {"remove": f"{base}/5~8"}}


# ── keywords and ads ────────────────────────────────────────────────────


def test_an_ad_group_name_may_exist_twice(api, client):
    api.tables["ad_group"] = [
        {"adGroup": {"id": i, "name": "Shoes"}, "campaign": {"name": c}}
        for i, c in (("1", "Brand"), ("2", "Generic"))
    ]
    with pytest.raises(ValueError, match="Brand, Generic"):
        client.add_keywords("shoes", ["x"])


def test_good_keywords_are_added_and_bad_ones_explained(api, client):
    refused = {
        "code": 3,
        "details": [
            {
                "errors": [
                    {
                        "message": "Not allowed",
                        "location": {
                            "fieldPathElements": [
                                {"fieldName": "mutate_operations", "index": 1}
                            ]
                        },
                    }
                ]
            }
        ],
    }
    api.routes[("POST", MUTATE)] = {
        **made("adGroupCriteria/7~1", ""),
        "partialFailureError": refused,
    }
    result = client.add_keywords("7", ["[shoes]", "boots!"], match="phrase")["result"]
    assert result == {
        "added": [{"keyword": "[shoes]", "ref": "adGroupCriteria/7~1"}],
        "refused": ['"boots!": Not allowed'],
    }
    assert json.loads(api.calls[-1].content)["partialFailure"] is True


def test_negative_keywords_go_where_they_belong(api, client):
    api.routes[("POST", MUTATE)] = made("campaignCriteria/5~1")
    client.add_negative_keywords(["free"], campaign="5")
    created = api.operations()[-1]["campaignCriterionOperation"]["create"]
    assert created["negative"] is True
    assert created["keyword"] == {"text": "free", "matchType": "PHRASE"}
    api.tables["shared_set"] = [
        {
            "sharedSet": {
                "name": "Never",
                "resourceName": f"customers/{SHOP}/sharedSets/4",
            }
        }
    ]
    client.add_negative_keywords(["free"], negative_list="never")
    created = api.operations()[-1]["sharedCriterionOperation"]["create"]
    assert created["sharedSet"].endswith("sharedSets/4") and "negative" not in created
    with pytest.raises(ValueError, match="Give a campaign"):
        client.add_negative_keywords(["free"])


def test_changing_an_ad(api, client):
    api.routes[("POST", MUTATE)] = {}
    client.update_ad("adGroupAds/2~3", headlines=HEADLINES, url="acme.com")
    operation = api.operations()[0]["adOperation"]
    assert operation["update"]["resourceName"] == f"customers/{SHOP}/ads/3"
    assert operation["updateMask"] == "responsiveSearchAd.headlines,finalUrls"


def test_keyword_ideas_seed(api, client):
    path = f"/v26/customers/{SHOP}:generateKeywordIdeas"
    api.routes[("POST", path)] = {
        "results": [
            {"text": "a", "keywordIdeaMetrics": {"avgMonthlySearches": "5"}},
            {
                "text": "b",
                "keywordIdeaMetrics": {
                    "avgMonthlySearches": "900",
                    "highTopOfPageBidMicros": "2100000",
                },
            },
        ]
    }
    result = client.get_keyword_ideas(url="https://acme.com/x", whole_site=True)
    assert result["result"]["keywords"] == [
        {"keyword": "b", "monthly_searches": 900, "top_of_page_bid_high": 2.1}
    ]
    assert json.loads(api.calls[-1].content)["siteSeed"] == {"site": "acme.com"}
    with pytest.raises(ValueError):
        client.get_keyword_ideas()


# ── assets and advice ───────────────────────────────────────────────────


def test_assets_are_made_and_linked_together(api, client, tmp_path):
    api.routes[("POST", MUTATE)] = made("assets/1", "customerAssets/1~CALLOUT")
    result = client.add_callouts(["Free shipping"])["result"]
    assert result["refs"] == ["customerAssets/1~CALLOUT"]
    asset, link = api.operations()
    name = asset["assetOperation"]["create"]["resourceName"]
    assert link["customerAssetOperation"]["create"] == {
        "asset": name,
        "fieldType": "CALLOUT",
    }
    picture = tmp_path / "shoe.png"
    picture.write_bytes(b"\x89PNG")
    client.add_images([str(picture)], campaigns=["5"])
    image = api.operations()[2]["assetOperation"]["create"]
    assert base64.b64decode(image["imageAsset"]["data"]) == b"\x89PNG"
    with pytest.raises(ValueError, match="both description lines"):
        client.add_sitelinks([{"text": "A", "url": "a.co", "description1": "x"}])


def test_recommendations_show_the_expected_gain(api, client):
    api.tables["recommendation"] = [
        {
            "recommendation": {
                "resourceName": f"customers/{SHOP}/recommendations/X",
                "type": "CAMPAIGN_BUDGET",
                "impact": {
                    "baseMetrics": {"clicks": 10, "costMicros": "5000000"},
                    "potentialMetrics": {"clicks": 25, "costMicros": "9000000"},
                },
                "campaignBudgetRecommendation": {
                    "recommendedBudgetAmountMicros": "30000000"
                },
            }
        }
    ]
    rows = client.list_recommendations()["result"]["recommendations"]
    assert rows == [
        {
            "kind": "CAMPAIGN_BUDGET",
            "expected": {"clicks_per_week": 15.0, "cost_per_week": 4.0},
            "details": {"recommended_budget_amount": 30.0},
            "ref": "recommendations/X",
        }
    ]
    path = f"/v26/customers/{SHOP}/recommendations:apply"
    api.routes[("POST", path)] = {}
    assert client.apply_recommendations(["recommendations/X"])["ok"]
    assert json.loads(api.calls[-1].content) == {
        "operations": [{"resourceName": f"customers/{SHOP}/recommendations/X"}]
    }


def test_default_period_is_the_last_30_full_days():
    first, last = shape.period(None, None)
    assert last == date.today() - timedelta(days=1)
    assert last - first == timedelta(days=29)
