"""Google Ads client: reports, campaigns, ads, keywords, assets, advice.

``customer`` chooses the Ads account by id or name; without one, the only
account of the Google user is used. Accounts behind a manager account are
found too, and every request names the manager it goes through.

Lists give each thing a ``ref`` (``adGroupAds/12~34``). Pausing and removing
take these refs, so one action works for campaigns, ads, keywords and assets.
"""

from __future__ import annotations

import base64
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from .._google_api import GoogleApi, clean, compact, fail, ok
from .._google_common import GoogleApiClientMixin, GoogleCredential
from . import _shapes as shape
from ._shapes import METRICS, choice, gaql, listed, micros, money, numbers, quoted

logger = get_logger(__name__)

# Google retires a version after about a year: raise this number then, and
# check every request against the new discovery document.
API = "https://googleads.googleapis.com/v26"
_ROWS = 10_000  # rows per page, fixed by Google
_FINE = "Set the campaign's status with set_google_ads_status when it is ready."

_BREAKDOWNS = {
    # by: (resource, field, is a geo target)
    "device": ("campaign", "segments.device", False),
    "weekday": ("campaign", "segments.day_of_week", False),
    "hour": ("campaign", "segments.hour", False),
    "network": ("campaign", "segments.ad_network_type", False),
    "country": ("user_location_view", "user_location_view.country_criterion_id", True),
    "region": ("user_location_view", "segments.geo_target_region", True),
    "city": ("user_location_view", "segments.geo_target_city", True),
    "age": ("age_range_view", "ad_group_criterion.age_range.type", False),
    "gender": ("gender_view", "ad_group_criterion.gender.type", False),
    "landing_page": (
        "landing_page_view",
        "landing_page_view.unexpanded_final_url",
        False,
    ),
    "conversion": ("campaign", "segments.conversion_action_name", False),
}
_DEVICES = {
    "mobile": "MOBILE",
    "desktop": "DESKTOP",
    "tablet": "TABLET",
    "tv": "CONNECTED_TV",
}
_ASSET_FIELDS = (
    "asset.id",
    "asset.type",
    "asset.name",
    "asset.final_urls",
    "asset.sitelink_asset.link_text",
    "asset.sitelink_asset.description1",
    "asset.sitelink_asset.description2",
    "asset.callout_asset.callout_text",
    "asset.structured_snippet_asset.header",
    "asset.structured_snippet_asset.values",
    "asset.call_asset.country_code",
    "asset.call_asset.phone_number",
    "asset.text_asset.text",
)
_CATEGORIES = {
    "purchase": "PURCHASE",
    "sign_up": "SIGNUP",
    "lead_form": "SUBMIT_LEAD_FORM",
    "contact": "CONTACT",
    "appointment": "BOOK_APPOINTMENT",
    "quote": "REQUEST_QUOTE",
    "add_to_cart": "ADD_TO_CART",
    "checkout": "BEGIN_CHECKOUT",
    "subscribe": "SUBSCRIBE_PAID",
    "page_view": "PAGE_VIEW",
    "download": "DOWNLOAD",
    "other": "DEFAULT",
}

GOOGLE_ADS = IntegrationSpec(
    name="google_ads",
    platform_id="google_ads",
    cred_class=GoogleCredential,
    cred_file="google_ads.json",
)


def describe_failure(fallback: str, body: Any) -> str:
    """Google Ads puts the real reason inside the error's details."""
    codes = set(shape.error_codes(body))
    if codes & {"CLOUD_PROJECT_NOT_APPROVED_FOR_PRODUCTION", "ACTION_NOT_PERMITTED"}:
        return (
            "The Google Cloud project behind CraftBot's Google sign-in may only use "
            "test accounts so far. Its owner asks for Explorer access on the Google "
            "Ads API Overview page in the Google Cloud console."
        )
    if "DEVELOPER_TOKEN_NOT_APPROVED" in codes:
        return (
            "This needs Basic access to the Google Ads API. The owner of the Google "
            "Cloud project behind CraftBot's sign-in asks for it on the Google Ads "
            "API Overview page."
        )
    if "NOT_ADS_USER" in codes:
        return (
            "This Google account has no Google Ads account. Connect the Google "
            "account that opens the user's Google Ads."
        )
    if "TWO_STEP_VERIFICATION_NOT_ENROLLED" in codes:
        return (
            "Google Ads asks this Google account to turn on 2-Step Verification "
            "first: myaccount.google.com/security."
        )
    if "CUSTOMER_NOT_ENABLED" in codes:
        return "This Google Ads account is closed or not set up yet."
    texts = list(dict.fromkeys(shape.error_text(e) for e in shape.failures(body)))
    if not texts:
        return fallback
    more = f" And {len(texts) - 5} more problems." if len(texts) > 5 else ""
    return " ".join(t if t.endswith(".") else f"{t}." for t in texts[:5]) + more


@register_client
class GoogleAdsClient(GoogleApi, GoogleApiClientMixin, BasePlatformClient):
    spec = GOOGLE_ADS
    PLATFORM_ID = GOOGLE_ADS.platform_id
    API_NAME = "Google Ads API"
    DISPLAY_NAME = "Google Ads"

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[GoogleCredential] = None
        self._known: Optional[Dict[str, Dict[str, Any]]] = None
        self._languages: Dict[str, str] = {}

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Google Ads has no messages.")

    # ── transport ────────────────────────────────────────────────────

    def _ads(
        self,
        method: str,
        path: str,
        *,
        login: Optional[str] = None,
        json: Any = None,
        read: bool = False,
    ) -> Dict[str, Any]:
        """One call; an error becomes the action's message."""
        done = self._google(
            method,
            f"{API}{path}",
            json=json,
            headers={"login-customer-id": login} if login else None,
            read=read or method == "GET",
        )
        if "error" in done:
            details = done.get("details")
            body = details.get("body") if isinstance(details, dict) else None
            raise ValueError(describe_failure(done["error"], body))
        return done["result"]

    def _rows(
        self, customer: Dict[str, Any], query: str, most: int = 2000
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        token = None
        while True:
            page = self._ads(
                "POST",
                f"/customers/{customer['id']}/googleAds:search",
                login=customer["login"],
                json=clean({"query": query, "pageToken": token}),
                read=True,
            )
            out += page.get("results") or []
            token = page.get("nextPageToken")
            if not token or len(out) >= most:
                return out[:most]

    def _mutate(
        self,
        customer: Dict[str, Any],
        operations: List[Dict[str, Any]],
        check_only: bool = False,
        partial: bool = False,
    ) -> Dict[str, Any]:
        """Changes of any kind in one step. All or nothing, unless ``partial``."""
        return self._ads(
            "POST",
            f"/customers/{customer['id']}/googleAds:mutate",
            login=customer["login"],
            json=clean(
                {
                    "mutateOperations": operations,
                    "validateOnly": check_only or None,
                    "partialFailure": partial or None,
                }
            ),
        )

    @staticmethod
    def _made(done: Dict[str, Any]) -> List[str]:
        """The refs of what a change created, in order; "" for a failed one."""
        return [
            shape.ref_of(next(iter(r.values()), {}).get("resourceName")) if r else ""
            for r in done.get("mutateOperationResponses") or []
        ]

    @staticmethod
    def _refused(done: Dict[str, Any], names: List[str]) -> List[str]:
        """What a partial change left out, and why."""
        problem = done.get("partialFailureError")
        out: Dict[int, List[str]] = {}
        for error in shape.failures(problem) if problem else []:
            out.setdefault(shape.error_index(error), []).append(shape.error_text(error))
        return [
            f"{names[i] if i < len(names) else i}: {' '.join(dict.fromkeys(texts))}"
            for i, texts in sorted(out.items())
        ]

    # ── accounts ─────────────────────────────────────────────────────

    def _accounts(self) -> Dict[str, Dict[str, Any]]:
        """Every account of the user by id, with the account to go through."""
        if self._known is not None:
            return self._known
        roots = [
            n.split("/")[-1]
            for n in self._ads("GET", "/customers:listAccessibleCustomers").get(
                "resourceNames"
            )
            or []
        ]
        query = gaql(
            [
                "customer_client.id",
                "customer_client.descriptive_name",
                "customer_client.currency_code",
                "customer_client.time_zone",
                "customer_client.manager",
                "customer_client.level",
                "customer_client.test_account",
            ],
            "customer_client",
            ["customer_client.status = 'ENABLED'"],
        )

        def look(root: str) -> Tuple[str, List[Dict[str, Any]], str]:
            try:
                return root, self._rows({"id": root, "login": root}, query), ""
            except ValueError as e:
                return root, [], str(e)

        with ThreadPoolExecutor(5) as pool:
            found = list(pool.map(look, roots[:50]))
        known: Dict[str, Dict[str, Any]] = {}
        for root, rows, _problem in found:
            for row in rows:
                about = row.get("customerClient") or {}
                ident = str(about.get("id") or "")
                direct = ident == root
                if ident and (direct or ident not in known):
                    known[ident] = {
                        "id": ident,
                        "name": about.get("descriptiveName") or "",
                        "currency": about.get("currencyCode"),
                        "time_zone": about.get("timeZone"),
                        "manager": bool(about.get("manager")),
                        "test": bool(about.get("testAccount")),
                        "login": root,
                    }
        if not known:
            problems = [p for _r, _rows, p in found if p]
            raise ValueError(
                problems[0] if problems else "This Google user has no Ads account."
            )
        self._known = known
        return known

    def _customer(self, value: Any = None) -> Dict[str, Any]:
        """The account to work in; managers hold accounts and run no ads."""
        known = self._accounts()
        running = [c for c in known.values() if not c["manager"]]
        text = str(value or "").strip()
        if text:
            ident = shape.number_id(text) if len(shape.number_id(text)) == 10 else ""
            for account in known.values():
                if account["id"] == ident or account["name"].lower() == text.lower():
                    return account
        elif len(running) == 1:
            return running[0]
        names = ", ".join(
            f"{c['name'] or 'unnamed'} ({shape.dashed(c['id'])})" for c in running[:30]
        )
        raise ValueError(
            f"There is no account '{text}'. Accounts: {names or 'none'}."
            if text
            else f"Say which Ads account: {names or 'only manager accounts found'}."
        )

    def list_accounts(self) -> Result:
        self._known = None
        return ok(
            {
                "accounts": [
                    compact(
                        {
                            "id": shape.dashed(c["id"]),
                            "name": c["name"],
                            "currency": c["currency"],
                            "time_zone": c["time_zone"],
                            "manager": c["manager"] or None,
                            "test": c["test"] or None,
                            "through": shape.dashed(c["login"])
                            if c["login"] != c["id"]
                            else None,
                        }
                    )
                    for c in self._accounts().values()
                ]
            }
        )

    def get_account(self, customer: Optional[str] = None) -> Result:
        account = self._customer(customer)
        rows = self._rows(
            account,
            gaql(
                [
                    "customer.id",
                    "customer.descriptive_name",
                    "customer.currency_code",
                    "customer.time_zone",
                    "customer.status",
                    "customer.auto_tagging_enabled",
                    "customer.optimization_score",
                    "customer.conversion_tracking_setting.conversion_tracking_status",
                    "customer.test_account",
                ],
                "customer",
            ),
        )
        about = (rows[0] if rows else {}).get("customer") or {}
        score = about.get("optimizationScore")
        tracking = about.get("conversionTrackingSetting") or {}
        return ok(
            compact(
                {
                    "id": shape.dashed(account["id"]),
                    "name": about.get("descriptiveName"),
                    "currency": about.get("currencyCode"),
                    "time_zone": about.get("timeZone"),
                    "status": about.get("status"),
                    "auto_tagging": about.get("autoTaggingEnabled", False),
                    "optimization_score_percent": None
                    if score is None
                    else round(100 * float(score), 1),
                    "conversion_tracking": tracking.get("conversionTrackingStatus"),
                    "test": about.get("testAccount") or None,
                }
            )
        )

    def list_changes(
        self,
        customer: Optional[str] = None,
        days: int = 14,
        user: Optional[str] = None,
        limit: int = 50,
    ) -> Result:
        """Who changed what; Google keeps this for 30 days."""
        account = self._customer(customer)
        first = date.today() - timedelta(days=min(max(int(days), 1), 29))
        rows = self._rows(
            account,
            gaql(
                [
                    "change_event.change_date_time",
                    "change_event.user_email",
                    "change_event.client_type",
                    "change_event.change_resource_type",
                    "change_event.resource_change_operation",
                    "change_event.changed_fields",
                    "change_event.change_resource_name",
                    "campaign.name",
                    "ad_group.name",
                ],
                "change_event",
                [
                    f"change_event.change_date_time >= '{first}'",
                    f"change_event.change_date_time <= '{date.today()} 23:59:59'",
                    f"change_event.user_email = {quoted(user)}" if user else None,
                ],
                "change_event.change_date_time DESC",
                self._limit(limit, 1000),
            ),
        )
        out = []
        for row in rows:
            event = row.get("changeEvent") or {}
            out.append(
                compact(
                    {
                        "at": event.get("changeDateTime"),
                        "by": event.get("userEmail"),
                        "with": event.get("clientType"),
                        "what": event.get("changeResourceType"),
                        "action": event.get("resourceChangeOperation"),
                        "fields": event.get("changedFields"),
                        "campaign": (row.get("campaign") or {}).get("name"),
                        "ad_group": (row.get("adGroup") or {}).get("name"),
                        "ref": shape.ref_of(event.get("changeResourceName")),
                    }
                )
            )
        return ok({"changes": out})

    @staticmethod
    def _limit(limit: Any, most: int = 1000) -> int:
        return min(max(int(limit), 1), most)

    # ── names to ids ─────────────────────────────────────────────────

    def _campaign(self, account: Dict[str, Any], value: Any) -> str:
        """A campaign's id from its id, ref or name."""
        text = str(value or "").strip()
        if text.startswith("campaigns/"):
            text = text.split("/")[1]
        if text.isdigit():
            return text
        if not text:
            raise ValueError("Say which campaign.")
        rows = self._rows(
            account,
            gaql(
                ["campaign.id", "campaign.name"],
                "campaign",
                ["campaign.status != 'REMOVED'"],
                "campaign.name",
            ),
        )
        names = {str(r["campaign"]["name"]): str(r["campaign"]["id"]) for r in rows}
        for name, ident in names.items():
            if name.lower() == text.lower():
                return ident
        raise ValueError(
            f"There is no campaign '{text}'. Campaigns: "
            f"{', '.join(list(names)[:30]) or 'none'}."
        )

    def _ad_group(
        self, account: Dict[str, Any], value: Any, campaign: Optional[str] = None
    ) -> str:
        """An ad group's id. The same name may exist in several campaigns."""
        text = str(value or "").strip()
        if text.startswith("adGroups/"):
            text = text.split("/")[1]
        if text.isdigit():
            return text
        if not text:
            raise ValueError("Say which ad group.")
        rows = self._rows(
            account,
            gaql(
                ["ad_group.id", "ad_group.name", "campaign.name"],
                "ad_group",
                [
                    "ad_group.status != 'REMOVED'",
                    "campaign.status != 'REMOVED'",
                    f"campaign.id = {self._campaign(account, campaign)}"
                    if campaign
                    else None,
                ],
                "ad_group.name",
            ),
        )
        same = [r for r in rows if r["adGroup"]["name"].lower() == text.lower()]
        if len(same) == 1:
            return str(same[0]["adGroup"]["id"])
        if same:
            places = ", ".join(str(r["campaign"]["name"]) for r in same)
            raise ValueError(
                f"Several campaigns have an ad group '{text}': {places}. Name the "
                "campaign too."
            )
        names = ", ".join(str(r["adGroup"]["name"]) for r in rows[:30])
        raise ValueError(
            f"There is no ad group '{text}'. Ad groups: {names or 'none'}."
        )

    def _scope(
        self,
        account: Dict[str, Any],
        campaign: Optional[str],
        ad_group: Optional[str] = None,
    ) -> List[str]:
        """WHERE parts for a report inside a campaign or an ad group."""
        out = []
        if ad_group:
            out.append(f"ad_group.id = {self._ad_group(account, ad_group, campaign)}")
        elif campaign:
            out.append(f"campaign.id = {self._campaign(account, campaign)}")
        return out

    # ── reports ──────────────────────────────────────────────────────

    def get_overview(
        self,
        customer: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Result:
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)

        def totals(start: date, end: date) -> Dict[str, Any]:
            rows = self._rows(
                account, gaql(METRICS, "customer", [shape.between(start, end)])
            )
            return numbers(shape.total(rows))

        now, then = totals(first, last), totals(*shape.before(first, last))
        top = self._rows(
            account,
            gaql(
                ["campaign.id", "campaign.name", "campaign.status", *METRICS],
                "campaign",
                [shape.between(first, last), "metrics.impressions > 0"],
                "metrics.cost_micros DESC",
                10,
            ),
        )
        return ok(
            compact(
                {
                    "account": account["name"] or shape.dashed(account["id"]),
                    "currency": account["currency"],
                    "from": first.isoformat(),
                    "to": last.isoformat(),
                    "totals": now,
                    "before": then,
                    "change": shape.change(now, then),
                    "top_campaigns": [
                        {
                            "campaign": r["campaign"].get("name"),
                            "status": r["campaign"].get("status"),
                            **numbers(r.get("metrics") or {}),
                        }
                        for r in top
                    ],
                }
            )
        )

    def get_trend(
        self,
        customer: Optional[str] = None,
        by: str = "day",
        campaign: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Result:
        parts = {
            "day": "segments.date",
            "week": "segments.week",
            "month": "segments.month",
        }
        field = choice(by, parts, "by")
        account = self._customer(customer)
        days = {"day": 30, "week": 84, "month": 365}[by.strip().lower()]
        first, last = shape.period(start_date, end_date, days)
        rows = self._rows(
            account,
            gaql(
                [field, *METRICS],
                "campaign" if campaign else "customer",
                [shape.between(first, last), *self._scope(account, campaign)],
                field,
            ),
        )
        key = field.split(".")[1]
        return ok(
            {
                "currency": account["currency"],
                "rows": [
                    compact(
                        {
                            key: r["segments"].get(key),
                            **numbers(r.get("metrics") or {}),
                        }
                    )
                    for r in rows
                ],
            }
        )

    def get_breakdown(
        self,
        by: str,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 50,
    ) -> Result:
        if by not in _BREAKDOWNS:
            raise ValueError(f"by is one of: {', '.join(_BREAKDOWNS)}.")
        source, field, geo = _BREAKDOWNS[by]
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        metrics = METRICS
        if by == "conversion":  # Google has no clicks or cost per conversion kind
            metrics = ("metrics.conversions", "metrics.conversions_value")
        rows = self._rows(
            account,
            gaql(
                [field, *metrics],
                source,
                [shape.between(first, last), *self._scope(account, campaign)],
            ),
            most=20_000,
        )
        # One row per campaign or ad group comes back; add up per value.
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for row in rows:
            groups.setdefault(str(shape.flat(row).get(field, "unknown")), []).append(
                row
            )
        if geo:
            names = self._place_names(account, list(groups))
            groups = {names.get(k, k): v for k, v in groups.items()}
        out = []
        for name, members in groups.items():
            figures = numbers(shape.total(members))
            if by == "conversion":
                figures = {
                    k: figures[k]
                    for k in ("conversions", "conversion_value")
                    if k in figures
                }
            out.append(compact({by: name, **figures}))
        out.sort(key=lambda r: (-(r.get("cost") or 0), -(r.get("conversions") or 0)))
        return ok(
            {
                "currency": account["currency"],
                "from": first.isoformat(),
                "to": last.isoformat(),
                "rows": out[: self._limit(limit)],
            }
        )

    def _place_names(
        self, account: Dict[str, Any], values: List[str]
    ) -> Dict[str, str]:
        """Names of places given as ids or ``geoTargetConstants/123``."""
        ids = {v: shape.number_id(v) for v in values if shape.number_id(v)}
        if not ids:
            return {}
        out: Dict[str, str] = {}
        wanted = sorted(set(ids.values()))
        for start in range(0, len(wanted), 500):
            part = wanted[start : start + 500]
            rows = self._rows(
                account,
                gaql(
                    ["geo_target_constant.id", "geo_target_constant.canonical_name"],
                    "geo_target_constant",
                    [f"geo_target_constant.id IN ({', '.join(part)})"],
                ),
            )
            for row in rows:
                about = row["geoTargetConstant"]
                out[str(about["id"])] = about.get("canonicalName") or ""
        return {v: out[i] for v, i in ids.items() if out.get(i)}

    def run_query(
        self, query: str, customer: Optional[str] = None, limit: int = 200
    ) -> Result:
        text = " ".join(str(query).split()).rstrip(";")
        if not text.lower().startswith("select "):
            raise ValueError("The query starts with SELECT. It can only read.")
        account = self._customer(customer)
        most = self._limit(limit, 10_000)
        rows = self._rows(account, text, most + 1)
        out: Dict[str, Any] = {
            "currency": account["currency"],
            "rows": [shape.flat(r) for r in rows[:most]],
        }
        if len(rows) > most:
            out["note"] = f"Only the first {most} rows. Add conditions, or raise limit."
        return ok(out)

    def find_fields(self, search: str, limit: int = 60) -> Result:
        """Names for run_query: fields, metrics and segments."""
        text = str(search or "").strip().lower().replace(" ", "_")
        if not text:
            raise ValueError("Say what to look for.")
        found = self._ads(
            "POST",
            "/googleAdsFields:search",
            json={
                "query": "SELECT name, category, data_type, selectable, filterable, "
                "sortable, enum_values, selectable_with WHERE name LIKE "
                + quoted(f"%{text}%"),
                "pageSize": self._limit(limit, 200),
            },
            read=True,
        )
        rows = found.get("results") or []
        out = []
        for row in rows:
            item = {
                "name": row.get("name"),
                "kind": row.get("category"),
                "type": row.get("dataType"),
                "filter": row.get("filterable") or None,
                "sort": row.get("sortable") or None,
                "values": (row.get("enumValues") or [])[:30],
            }
            if len(rows) <= 5:
                item["goes_with"] = (row.get("selectableWith") or [])[:150]
            out.append(compact(item))
        return ok({"fields": out, "total": int(found.get("totalResultsCount") or 0)})

    def find_waste(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        min_cost: Optional[float] = None,
        limit: int = 25,
    ) -> Result:
        """Search terms and keywords that cost money and brought nothing."""
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date, 60)
        scope = self._scope(account, campaign)
        floor = micros(min_cost or 0)
        shared = [
            shape.between(first, last),
            "metrics.conversions = 0",
            f"metrics.cost_micros > {floor}",
            *scope,
        ]
        totals = self._rows(
            account,
            gaql(
                METRICS,
                "campaign" if scope else "customer",
                [shape.between(first, last), *scope],
            ),
        )
        terms = self._rows(
            account,
            gaql(
                ["search_term_view.search_term", "campaign.name", *METRICS],
                "search_term_view",
                [*shared, "search_term_view.status = 'NONE'"],
                "metrics.cost_micros DESC",
                500,
            ),
        )
        words = self._rows(
            account,
            gaql(
                [
                    "ad_group_criterion.resource_name",
                    "ad_group_criterion.keyword.text",
                    "ad_group_criterion.keyword.match_type",
                    "ad_group_criterion.quality_info.quality_score",
                    "campaign.name",
                    "ad_group.name",
                    *METRICS,
                ],
                "keyword_view",
                [*shared, "ad_group_criterion.status = 'ENABLED'"],
                "metrics.cost_micros DESC",
                500,
            ),
        )
        most = self._limit(limit, 200)
        overall = numbers(shape.total(totals))
        lost = numbers(shape.total(terms))["cost"]
        out: Dict[str, Any] = {
            "currency": account["currency"],
            "from": first.isoformat(),
            "to": last.isoformat(),
            "cost_of_all_ads": overall["cost"],
            "conversions_of_all_ads": overall["conversions"],
            "cost_of_these_search_terms": lost,
            "search_terms": [
                {
                    "search_term": r["searchTermView"]["searchTerm"],
                    "campaign": r["campaign"].get("name"),
                    "cost": money(r["metrics"].get("costMicros")),
                    "clicks": int(r["metrics"].get("clicks") or 0),
                }
                for r in terms[:most]
            ],
            "keywords": [
                compact(
                    {
                        "keyword": shape.shown_keyword(
                            r["adGroupCriterion"].get("keyword") or {}
                        ),
                        "campaign": r["campaign"].get("name"),
                        "ad_group": r["adGroup"].get("name"),
                        "cost": money(r["metrics"].get("costMicros")),
                        "clicks": int(r["metrics"].get("clicks") or 0),
                        "quality_score": (
                            r["adGroupCriterion"].get("qualityInfo") or {}
                        ).get("qualityScore"),
                        "ref": shape.ref_of(r["adGroupCriterion"].get("resourceName")),
                    }
                )
                for r in words[:most]
            ],
        }
        if not overall["conversions"]:
            out["note"] = (
                "The account measured no conversion at all in this time, so this list "
                "says nothing yet. Check the conversion tracking first."
            )
        return ok(out)

    # ── campaigns ────────────────────────────────────────────────────

    def list_campaigns(
        self,
        customer: Optional[str] = None,
        status: Optional[str] = None,
        contains: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 50,
    ) -> Result:
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        wanted = (
            f"campaign.status = '{choice(status, shape.STATUSES, 'status')}'"
            if status
            else "campaign.status != 'REMOVED'"
        )
        where = [
            wanted,
            f"campaign.name LIKE {shape.holding(contains)}" if contains else None,
        ]
        # Without a date column, rows without traffic stay in the answer.
        rows = self._rows(
            account,
            gaql(
                [
                    "campaign.id",
                    "campaign.name",
                    "campaign.status",
                    "campaign.advertising_channel_type",
                    "campaign.bidding_strategy_type",
                    "campaign.primary_status",
                    "campaign.primary_status_reasons",
                    "campaign_budget.amount_micros",
                    "campaign_budget.explicitly_shared",
                    *METRICS,
                ],
                "campaign",
                [*where, shape.between(first, last)],
                "metrics.cost_micros DESC",
            ),
        )
        out = []
        for row in rows:
            about = row["campaign"]
            budget = row.get("campaignBudget") or {}
            out.append(
                compact(
                    {
                        "id": str(about.get("id")),
                        "name": about.get("name"),
                        "status": about.get("status"),
                        "kind": about.get("advertisingChannelType"),
                        "bidding": about.get("biddingStrategyType"),
                        "daily_budget": money(budget.get("amountMicros")),
                        "shared_budget": budget.get("explicitlyShared") or None,
                        "state": about.get("primaryStatus"),
                        "reasons": about.get("primaryStatusReasons"),
                        **numbers(row.get("metrics") or {}),
                        "ref": f"campaigns/{about.get('id')}",
                    }
                )
            )
        return ok(
            {
                "currency": account["currency"],
                "from": first.isoformat(),
                "to": last.isoformat(),
                "total": len(out),
                "campaigns": out[: self._limit(limit, 500)],
            }
        )

    def get_campaign(self, campaign: str, customer: Optional[str] = None) -> Result:
        """Settings, budget, bidding, and everything that limits who sees it."""
        account = self._customer(customer)
        ident = self._campaign(account, campaign)
        rows = self._rows(
            account,
            gaql(
                [
                    "campaign.id",
                    "campaign.name",
                    "campaign.status",
                    "campaign.advertising_channel_type",
                    "campaign.bidding_strategy_type",
                    "campaign.target_spend.cpc_bid_ceiling_micros",
                    "campaign.maximize_conversions.target_cpa_micros",
                    "campaign.maximize_conversion_value.target_roas",
                    "campaign.target_cpa.target_cpa_micros",
                    "campaign.target_roas.target_roas",
                    "campaign.start_date_time",
                    "campaign.end_date_time",
                    "campaign.primary_status",
                    "campaign.primary_status_reasons",
                    "campaign.optimization_score",
                    "campaign.network_settings.target_google_search",
                    "campaign.network_settings.target_search_network",
                    "campaign.network_settings.target_content_network",
                    "campaign.geo_target_type_setting.positive_geo_target_type",
                    "campaign.contains_eu_political_advertising",
                    "campaign_budget.amount_micros",
                    "campaign_budget.explicitly_shared",
                    "campaign_budget.reference_count",
                    "campaign_budget.recommended_budget_amount_micros",
                ],
                "campaign",
                [f"campaign.id = {ident}"],
            ),
        )
        if not rows:
            raise ValueError(f"There is no campaign '{campaign}'.")
        about, budget = rows[0]["campaign"], rows[0].get("campaignBudget") or {}
        limits = self._rows(
            account,
            gaql(
                [
                    "campaign_criterion.resource_name",
                    "campaign_criterion.type",
                    "campaign_criterion.negative",
                    "campaign_criterion.bid_modifier",
                    "campaign_criterion.keyword.text",
                    "campaign_criterion.keyword.match_type",
                    "campaign_criterion.location.geo_target_constant",
                    "campaign_criterion.language.language_constant",
                    "campaign_criterion.ad_schedule.day_of_week",
                    "campaign_criterion.ad_schedule.start_hour",
                    "campaign_criterion.ad_schedule.start_minute",
                    "campaign_criterion.ad_schedule.end_hour",
                    "campaign_criterion.ad_schedule.end_minute",
                    "campaign_criterion.device.type",
                    "campaign_criterion.display_name",
                ],
                "campaign_criterion",
                [f"campaign.id = {ident}", "campaign_criterion.status != 'REMOVED'"],
            ),
            most=5000,
        )
        criteria = [r["campaignCriterion"] for r in limits]
        places = self._place_names(
            account,
            [
                c["location"]["geoTargetConstant"]
                for c in criteria
                if c.get("location", {}).get("geoTargetConstant")
            ],
        )
        groups: Dict[str, List[Any]] = {}
        for item in criteria:
            ref = shape.ref_of(item.get("resourceName"))
            kind = item.get("type")
            if kind == "LOCATION":
                target = (item.get("location") or {}).get("geoTargetConstant", "")
                name = "excluded_locations" if item.get("negative") else "locations"
                groups.setdefault(name, []).append(
                    {"name": places.get(target, target), "ref": ref}
                )
            elif kind == "LANGUAGE":
                groups.setdefault("languages", []).append(
                    {"name": item.get("displayName"), "ref": ref}
                )
            elif kind == "AD_SCHEDULE":
                groups.setdefault("schedule", []).append(
                    {"when": _hours(item.get("adSchedule") or {}), "ref": ref}
                )
            elif kind == "DEVICE" and item.get("bidModifier") not in (None, 1):
                groups.setdefault("device_bids", []).append(
                    {
                        "device": (item.get("device") or {}).get("type"),
                        "change_percent": round(100 * (item["bidModifier"] - 1)),
                    }
                )
            elif kind == "KEYWORD" and item.get("negative"):
                groups.setdefault("negative_keywords", []).append(
                    {
                        "keyword": shape.shown_keyword(item.get("keyword") or {}),
                        "ref": ref,
                    }
                )
        network = about.get("networkSettings") or {}
        score = about.get("optimizationScore")
        negatives = groups.get("negative_keywords") or []
        return ok(
            compact(
                {
                    "id": ident,
                    "name": about.get("name"),
                    "status": about.get("status"),
                    "kind": about.get("advertisingChannelType"),
                    "state": about.get("primaryStatus"),
                    "reasons": about.get("primaryStatusReasons"),
                    "currency": account["currency"],
                    "daily_budget": money(budget.get("amountMicros")),
                    "budget_shared_by": int(budget.get("referenceCount") or 0)
                    if budget.get("explicitlyShared")
                    else None,
                    "budget_google_advises": money(
                        budget.get("recommendedBudgetAmountMicros")
                    ),
                    "bidding": about.get("biddingStrategyType"),
                    "max_cpc": money(
                        (about.get("targetSpend") or {}).get("cpcBidCeilingMicros")
                    ),
                    "target_cpa": money(
                        (about.get("maximizeConversions") or {}).get("targetCpaMicros")
                        or (about.get("targetCpa") or {}).get("targetCpaMicros")
                    ),
                    "target_roas": (about.get("maximizeConversionValue") or {}).get(
                        "targetRoas"
                    )
                    or (about.get("targetRoas") or {}).get("targetRoas"),
                    "starts": about.get("startDateTime"),
                    "ends": about.get("endDateTime"),
                    "search_partners": network.get("targetSearchNetwork"),
                    "display_network": network.get("targetContentNetwork"),
                    "location_rule": (about.get("geoTargetTypeSetting") or {}).get(
                        "positiveGeoTargetType"
                    ),
                    "optimization_score_percent": None
                    if score is None
                    else round(100 * float(score), 1),
                    **{k: v[:200] for k, v in groups.items()},
                    "negative_keyword_count": len(negatives) or None,
                }
            )
        )

    def _locations(
        self, names: Any, country: Optional[str] = None
    ) -> List[Tuple[str, str]]:
        """Places as (id, full name). A name goes to its best known place."""
        out: List[Tuple[str, str]] = []
        for name in listed(names):
            text = str(name).strip()
            if shape.number_id(text) and not text.strip("0123456789").strip():
                out.append((text, text))
                continue
            best = self._suggest_places([text], country)[:1]
            if not best:
                raise ValueError(
                    f"Google knows no place '{text}'. Try find_google_ads_locations."
                )
            out.append((best[0]["id"], best[0]["name"]))
        return out

    def _suggest_places(
        self, names: List[str], country: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        found = self._ads(
            "POST",
            "/geoTargetConstants:suggest",
            json=clean(
                {
                    "locale": "en",
                    "countryCode": country.upper() if country else None,
                    "locationNames": {"names": names},
                }
            ),
            read=True,
        )
        out = []
        for item in found.get("geoTargetConstantSuggestions") or []:
            place = item.get("geoTargetConstant") or {}
            if place.get("status", "ENABLED") != "ENABLED":
                continue
            out.append(
                {
                    "id": str(
                        place.get("id") or shape.number_id(place.get("resourceName"))
                    ),
                    "name": place.get("canonicalName") or place.get("name"),
                    "kind": place.get("targetType"),
                    "people": int(item.get("reach") or 0),
                    "_exact": str(place.get("name")).lower()
                    == str(item.get("searchTerm") or names[0]).lower(),
                }
            )
        out.sort(key=lambda p: (not p["_exact"], -p["people"]))
        return out

    def find_locations(self, names: List[str], country: Optional[str] = None) -> Result:
        wanted = [str(n) for n in listed(names)]
        if not 1 <= len(wanted) <= 25:
            raise ValueError("Give 1 to 25 names.")
        return ok(
            {
                "locations": [
                    {k: v for k, v in p.items() if k != "_exact"}
                    for p in self._suggest_places(wanted, country)
                ]
            }
        )

    def _language_ids(self, account: Dict[str, Any], names: Any) -> List[str]:
        """Languages by name (``Japanese``) or code (``ja``)."""
        if listed(names) and not self._languages:
            rows = self._rows(
                account,
                gaql(
                    [
                        "language_constant.id",
                        "language_constant.name",
                        "language_constant.code",
                    ],
                    "language_constant",
                    ["language_constant.targetable = TRUE"],
                ),
            )
            for row in rows:
                about = row["languageConstant"]
                for key in (about.get("name"), about.get("code"), about.get("id")):
                    self._languages[str(key).lower()] = str(about["id"])
        out = []
        for name in listed(names):
            ident = self._languages.get(str(name).strip().lower())
            if not ident:
                raise ValueError(f"Google Ads has no language '{name}'.")
            out.append(ident)
        return out

    def create_search_campaign(
        self,
        name: str,
        daily_budget: float,
        ad_groups: List[Dict[str, Any]],
        locations: List[str],
        customer: Optional[str] = None,
        languages: Optional[List[str]] = None,
        country: Optional[str] = None,
        bidding: str = "maximize_clicks",
        max_cpc: Optional[float] = None,
        target_cpa: Optional[float] = None,
        target_roas: Optional[float] = None,
        negative_keywords: Optional[List[str]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        search_partners: bool = False,
        interested_people_too: bool = False,
        eu_political_ads: bool = False,
        check_only: bool = False,
    ) -> Result:
        """A whole Search campaign in one step, paused until it is switched on."""
        account = self._customer(customer)
        if account["manager"]:
            raise ValueError("A manager account cannot run ads. Choose another one.")
        groups = listed(ad_groups)
        if not groups:
            raise ValueError("Give at least one ad group with keywords and an ad.")
        base = f"customers/{account['id']}"
        campaign = f"{base}/campaigns/-2"
        strategy, _fields = shape.bidding(bidding, max_cpc, target_cpa, target_roas)
        places = self._locations(locations, country)
        if not places:
            raise ValueError("Say where the ads should show.")
        operations: List[Dict[str, Any]] = [
            {
                "campaignBudgetOperation": {
                    "create": {
                        "resourceName": f"{base}/campaignBudgets/-1",
                        "amountMicros": micros(daily_budget),
                        "deliveryMethod": "STANDARD",
                        "explicitlyShared": False,
                    }
                }
            },
            {
                "campaignOperation": {
                    "create": {
                        "resourceName": campaign,
                        "name": name,
                        "status": "PAUSED",
                        "advertisingChannelType": "SEARCH",
                        "campaignBudget": f"{base}/campaignBudgets/-1",
                        "networkSettings": {
                            "targetGoogleSearch": True,
                            "targetSearchNetwork": bool(search_partners),
                            "targetContentNetwork": False,
                            "targetPartnerSearchNetwork": False,
                        },
                        "geoTargetTypeSetting": {
                            "positiveGeoTargetType": "PRESENCE_OR_INTEREST"
                            if interested_people_too
                            else "PRESENCE"
                        },
                        "containsEuPoliticalAdvertising": _political(eu_political_ads),
                        **strategy,
                        **clean(
                            {
                                "startDateTime": shape.moment(start_date),
                                "endDateTime": shape.moment(end_date, end=True),
                            }
                        ),
                    }
                }
            },
        ]

        def limit(**what: Any) -> Dict[str, Any]:
            created = {"campaign": campaign, **what}
            return {"campaignCriterionOperation": {"create": created}}

        operations += [
            limit(location={"geoTargetConstant": f"geoTargetConstants/{i}"})
            for i, _name in places
        ]
        operations += [
            limit(language={"languageConstant": f"languageConstants/{i}"})
            for i in self._language_ids(account, languages)
        ]
        operations += [
            limit(keyword=shape.keyword(k), negative=True)
            for k in listed(negative_keywords)
        ]
        for number, group in enumerate(groups, 1):
            target = f"{base}/adGroups/-{number + 2}"
            words = listed(group.get("keywords"))
            if not words:
                raise ValueError(f"Ad group {number} has no keywords.")
            operations.append(
                {
                    "adGroupOperation": {
                        "create": clean(
                            {
                                "resourceName": target,
                                "name": group.get("name") or f"Ad group {number}",
                                "campaign": campaign,
                                "status": "ENABLED",
                                "type": "SEARCH_STANDARD",
                                "cpcBidMicros": micros(group["max_cpc"])
                                if group.get("max_cpc")
                                else None,
                            }
                        )
                    }
                }
            )
            operations += [self._keyword_operation(target, w) for w in words]
            try:
                operations.append(self._ad_operation(target, group))
            except ValueError as e:
                raise ValueError(f"Ad group {number}: {e}") from None
        done = self._mutate(account, operations, check_only)
        out: Dict[str, Any] = {
            "locations": [n for _i, n in places],
            "daily_budget": float(daily_budget),
            "currency": account["currency"],
        }
        if check_only:
            return ok({"valid": True, **out})
        refs = [r for r in self._made(done) if r.startswith("campaigns/")]
        return ok(
            {
                "campaign": name,
                "ref": refs[0] if refs else None,
                "status": "PAUSED",
                **out,
                "note": _FINE,
            }
        )

    @staticmethod
    def _keyword_operation(target: str, word: Any) -> Dict[str, Any]:
        create: Dict[str, Any] = {
            "adGroup": target,
            "status": "ENABLED",
            "keyword": shape.keyword(word),
        }
        if isinstance(word, dict) and word.get("max_cpc"):
            create["cpcBidMicros"] = micros(word["max_cpc"])
        return {"adGroupCriterionOperation": {"create": create}}

    @staticmethod
    def _ad_operation(
        target: str, ad: Dict[str, Any], status: str = "ENABLED"
    ) -> Dict[str, Any]:
        return {
            "adGroupAdOperation": {
                "create": {
                    "adGroup": target,
                    "status": status,
                    "ad": {
                        "finalUrls": [shape.web_address(ad.get("url"))],
                        "responsiveSearchAd": shape.search_ad(
                            ad.get("headlines"),
                            ad.get("descriptions"),
                            ad.get("path1"),
                            ad.get("path2"),
                        ),
                    },
                }
            }
        }

    def update_campaign(
        self,
        campaign: str,
        customer: Optional[str] = None,
        name: Optional[str] = None,
        daily_budget: Optional[float] = None,
        bidding: Optional[str] = None,
        max_cpc: Optional[float] = None,
        target_cpa: Optional[float] = None,
        target_roas: Optional[float] = None,
        share_percent: Optional[float] = None,
        place: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        search_partners: Optional[bool] = None,
        display_network: Optional[bool] = None,
        change_shared_budget: bool = False,
    ) -> Result:
        account = self._customer(customer)
        ident = self._campaign(account, campaign)
        base = f"customers/{account['id']}"
        fields = clean(
            {
                "name": name,
                "startDateTime": shape.moment(start_date),
                "endDateTime": shape.moment(end_date, end=True),
            }
        )
        mask = list(fields)
        network = clean(
            {
                "targetSearchNetwork": search_partners,
                "targetContentNetwork": display_network,
            }
        )
        if network:
            fields["networkSettings"] = network
            mask += [f"networkSettings.{k}" for k in network]
        if bidding:
            strategy, named = shape.bidding(
                bidding, max_cpc, target_cpa, target_roas, share_percent, place
            )
            fields.update(strategy)
            mask += named
        elif max_cpc or target_cpa or target_roas or share_percent:
            raise ValueError("Name the bidding strategy this limit belongs to.")
        operations: List[Dict[str, Any]] = []
        if fields:
            operations.append(
                {
                    "campaignOperation": {
                        "update": {
                            "resourceName": f"{base}/campaigns/{ident}",
                            **fields,
                        },
                        "updateMask": ",".join(mask),
                    }
                }
            )
        out: Dict[str, Any] = {"ref": f"campaigns/{ident}", "changed": mask}
        if daily_budget is not None:
            rows = self._rows(
                account,
                gaql(
                    [
                        "campaign.campaign_budget",
                        "campaign_budget.amount_micros",
                        "campaign_budget.explicitly_shared",
                        "campaign_budget.reference_count",
                    ],
                    "campaign",
                    [f"campaign.id = {ident}"],
                ),
            )
            if not rows:
                raise ValueError(f"There is no campaign '{campaign}'.")
            old = rows[0].get("campaignBudget") or {}
            users = int(old.get("referenceCount") or 1)
            if users > 1 and not change_shared_budget:
                raise ValueError(
                    f"{users} campaigns share this budget of "
                    f"{money(old.get('amountMicros'))}. Set change_shared_budget to "
                    "change it for all of them."
                )
            operations.append(
                {
                    "campaignBudgetOperation": {
                        "update": {
                            "resourceName": rows[0]["campaign"]["campaignBudget"],
                            "amountMicros": micros(daily_budget),
                        },
                        "updateMask": "amountMicros",
                    }
                }
            )
            out["daily_budget"] = float(daily_budget)
            out["daily_budget_before"] = money(old.get("amountMicros"))
        if not operations:
            raise ValueError("Give at least one setting to change.")
        self._mutate(account, operations)
        return ok(out)

    def get_budget_pacing(self, customer: Optional[str] = None) -> Result:
        """This month's spending against what the daily budgets allow."""
        account = self._customer(customer)
        today = date.today()
        first = today.replace(day=1)
        following = (first + timedelta(days=32)).replace(day=1)
        days, passed = (following - first).days, today.day - 1
        budgets = self._rows(
            account,
            gaql(
                [
                    "campaign.id",
                    "campaign.name",
                    "campaign.primary_status_reasons",
                    "campaign_budget.resource_name",
                    "campaign_budget.amount_micros",
                    "campaign_budget.recommended_budget_amount_micros",
                ],
                "campaign",
                ["campaign.status = 'ENABLED'"],
            ),
        )
        spent: Dict[str, float] = {}
        if passed:
            for row in self._rows(
                account,
                gaql(
                    ["campaign.id", "metrics.cost_micros"],
                    "campaign",
                    [shape.between(first, today - timedelta(days=1))],
                ),
            ):
                spent[str(row["campaign"]["id"])] = float(
                    (row.get("metrics") or {}).get("costMicros") or 0
                )
        out = []
        for row in budgets:
            budget = row.get("campaignBudget") or {}
            daily = float(budget.get("amountMicros") or 0)
            cost = spent.get(str(row["campaign"]["id"]), 0.0)
            reasons = row["campaign"].get("primaryStatusReasons") or []
            out.append(
                compact(
                    {
                        "campaign": row["campaign"].get("name"),
                        "daily_budget": money(daily),
                        "spent_this_month": money(cost),
                        "used_percent": round(100 * cost / (daily * passed))
                        if daily and passed
                        else None,
                        "expected_by_month_end": money(cost / passed * days)
                        if passed
                        else None,
                        "held_back_by_budget": True
                        if "BUDGET_CONSTRAINED" in reasons
                        else None,
                        "budget_google_advises": money(
                            budget.get("recommendedBudgetAmountMicros")
                        ),
                    }
                )
            )
        out.sort(key=lambda r: -(r.get("spent_this_month") or 0))
        daily_total = sum(
            {
                (r.get("campaignBudget") or {}).get("resourceName"): float(
                    (r.get("campaignBudget") or {}).get("amountMicros") or 0
                )
                for r in budgets
            }.values()
        )
        cost_total = sum(spent.values())
        return ok(
            {
                "currency": account["currency"],
                "days_passed": passed,
                "days_in_month": days,
                "spent_this_month": money(cost_total),
                "expected_by_month_end": money(cost_total / passed * days)
                if passed
                else None,
                "all_daily_budgets": money(daily_total),
                "campaigns": out,
            }
        )

    # ── status and removal of anything with a ref ────────────────────

    def _refs(self, values: Any, allowed: Any) -> List[Tuple[str, str]]:
        out = []
        for value in listed(values):
            ref = shape.ref_of(str(value).strip())
            kind = ref.split("/")[0]
            if "/" not in ref or kind not in allowed:
                raise ValueError(
                    f"'{value}' is not a ref for this. Refs come from the lists and "
                    f"look like campaigns/123. Kinds: {', '.join(allowed)}."
                )
            out.append((kind, ref))
        if not out:
            raise ValueError("Give at least one ref.")
        return out

    def set_status(
        self, refs: List[str], status: str, customer: Optional[str] = None
    ) -> Result:
        wanted = choice(status, shape.STATUSES, "status")
        account = self._customer(customer)
        found = self._refs(refs, shape.CAN_PAUSE)
        self._mutate(
            account,
            [
                {
                    shape.OPERATIONS[kind]: {
                        "update": {
                            "resourceName": f"customers/{account['id']}/{ref}",
                            "status": wanted,
                        },
                        "updateMask": "status",
                    }
                }
                for kind, ref in found
            ],
        )
        return ok({"status": wanted, "refs": [r for _k, r in found]})

    def remove(self, refs: List[str], customer: Optional[str] = None) -> Result:
        account = self._customer(customer)
        found = self._refs(refs, tuple(shape.OPERATIONS))
        self._mutate(
            account,
            [
                {shape.OPERATIONS[kind]: {"remove": f"customers/{account['id']}/{ref}"}}
                for kind, ref in found
            ],
        )
        return ok({"removed": [r for _k, r in found]})

    # ── who sees the ads ─────────────────────────────────────────────

    def _criteria(
        self, account: Dict[str, Any], ident: str, kind: str, extra: str = ""
    ) -> List[Dict[str, Any]]:
        rows = self._rows(
            account,
            gaql(
                [
                    "campaign_criterion.resource_name",
                    "campaign_criterion.negative",
                    "campaign_criterion.location.geo_target_constant",
                    "campaign_criterion.device.type",
                ],
                "campaign_criterion",
                [
                    f"campaign.id = {ident}",
                    f"campaign_criterion.type = '{kind}'",
                    "campaign_criterion.status != 'REMOVED'",
                    extra or None,
                ],
            ),
        )
        return [r["campaignCriterion"] for r in rows]

    def set_locations(
        self,
        campaign: str,
        locations: Optional[List[str]] = None,
        exclude: Optional[List[str]] = None,
        customer: Optional[str] = None,
        country: Optional[str] = None,
        replace: bool = False,
    ) -> Result:
        """Add places, or make them the only ones (``replace``)."""
        account = self._customer(customer)
        ident = self._campaign(account, campaign)
        wanted = [(i, n, False) for i, n in self._locations(locations, country)]
        wanted += [(i, n, True) for i, n in self._locations(exclude, country)]
        if not wanted:
            raise ValueError("Give at least one place.")
        old = {
            (
                shape.number_id((c.get("location") or {}).get("geoTargetConstant", "")),
                bool(c.get("negative")),
            ): c["resourceName"]
            for c in self._criteria(account, ident, "LOCATION")
        }
        keep = {(i, negative) for i, _n, negative in wanted}
        operations = [
            {
                "campaignCriterionOperation": {
                    "create": {
                        "campaign": f"customers/{account['id']}/campaigns/{ident}",
                        "location": {"geoTargetConstant": f"geoTargetConstants/{i}"},
                        "negative": negative,
                    }
                }
            }
            for i, _n, negative in wanted
            if (i, negative) not in old
        ]
        gone = [n for key, n in old.items() if replace and key not in keep]
        operations += [{"campaignCriterionOperation": {"remove": n}} for n in gone]
        if operations:
            self._mutate(account, operations)
        return ok(
            {
                "shown_in": [n for _i, n, negative in wanted if not negative],
                "not_shown_in": [n for _i, n, negative in wanted if negative],
                "removed": len(gone),
            }
        )

    def set_languages(
        self, campaign: str, languages: List[str], customer: Optional[str] = None
    ) -> Result:
        account = self._customer(customer)
        ident = self._campaign(account, campaign)
        wanted = self._language_ids(account, languages)
        if not wanted:
            raise ValueError("Give at least one language.")
        operations = [
            {"campaignCriterionOperation": {"remove": c["resourceName"]}}
            for c in self._criteria(account, ident, "LANGUAGE")
        ]
        operations += [
            {
                "campaignCriterionOperation": {
                    "create": {
                        "campaign": f"customers/{account['id']}/campaigns/{ident}",
                        "language": {"languageConstant": f"languageConstants/{i}"},
                    }
                }
            }
            for i in dict.fromkeys(wanted)
        ]
        self._mutate(account, operations)
        return ok({"languages": listed(languages)})

    def set_schedule(
        self, campaign: str, hours: List[Dict[str, Any]], customer: Optional[str] = None
    ) -> Result:
        """Replace the hours; an empty list means around the clock."""
        account = self._customer(customer)
        ident = self._campaign(account, campaign)
        wanted = shape.schedule(hours)
        per_day = Counter(w["dayOfWeek"] for w in wanted)
        if per_day and max(per_day.values()) > 6:
            raise ValueError("Google allows six stretches per day.")
        operations = [
            {"campaignCriterionOperation": {"remove": c["resourceName"]}}
            for c in self._criteria(account, ident, "AD_SCHEDULE")
        ]
        operations += [
            {
                "campaignCriterionOperation": {
                    "create": {
                        "campaign": f"customers/{account['id']}/campaigns/{ident}",
                        "adSchedule": w,
                    }
                }
            }
            for w in wanted
        ]
        if operations:
            self._mutate(account, operations)
        return ok({"hours": [_hours(w) for w in wanted] or "around the clock"})

    def set_device_bid(
        self,
        campaign: str,
        device: str,
        change_percent: float,
        customer: Optional[str] = None,
    ) -> Result:
        """Bid more or less on a device; -100 shows no ads there."""
        kind = choice(device, _DEVICES, "device")
        change = float(change_percent)
        if change != -100 and not -90 <= change <= 900:
            raise ValueError("change_percent is -100, or between -90 and 900.")
        account = self._customer(customer)
        ident = self._campaign(account, campaign)
        factor = round(1 + change / 100, 4)
        old = [
            c
            for c in self._criteria(account, ident, "DEVICE")
            if (c.get("device") or {}).get("type") == kind
        ]
        if old:
            operation: Dict[str, Any] = {
                "update": {
                    "resourceName": old[0]["resourceName"],
                    "bidModifier": factor,
                },
                "updateMask": "bidModifier",
            }
        else:
            operation = {
                "create": {
                    "campaign": f"customers/{account['id']}/campaigns/{ident}",
                    "device": {"type": kind},
                    "bidModifier": factor,
                }
            }
        self._mutate(account, [{"campaignCriterionOperation": operation}])
        return ok({"device": kind, "change_percent": change})

    # ── ad groups ────────────────────────────────────────────────────

    def list_ad_groups(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 100,
    ) -> Result:
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        rows = self._rows(
            account,
            gaql(
                [
                    "ad_group.id",
                    "ad_group.name",
                    "ad_group.status",
                    "ad_group.cpc_bid_micros",
                    "campaign.name",
                    *METRICS,
                ],
                "ad_group",
                [
                    "ad_group.status != 'REMOVED'",
                    "campaign.status != 'REMOVED'",
                    *self._scope(account, campaign),
                    shape.between(first, last),
                ],
                "metrics.cost_micros DESC",
            ),
        )
        out = [
            compact(
                {
                    "id": str(r["adGroup"]["id"]),
                    "name": r["adGroup"].get("name"),
                    "campaign": r["campaign"].get("name"),
                    "status": r["adGroup"].get("status"),
                    "max_cpc": money(r["adGroup"].get("cpcBidMicros")),
                    **numbers(r.get("metrics") or {}),
                    "ref": f"adGroups/{r['adGroup']['id']}",
                }
            )
            for r in rows
        ]
        return ok(
            {
                "currency": account["currency"],
                "total": len(out),
                "ad_groups": out[: self._limit(limit)],
            }
        )

    def create_ad_group(
        self,
        campaign: str,
        name: str,
        keywords: List[Any],
        headlines: List[Any],
        descriptions: List[Any],
        url: str,
        customer: Optional[str] = None,
        max_cpc: Optional[float] = None,
        path1: Optional[str] = None,
        path2: Optional[str] = None,
        paused: bool = False,
        check_only: bool = False,
    ) -> Result:
        """An ad group with its keywords and its ad, together or not at all."""
        account = self._customer(customer)
        ident = self._campaign(account, campaign)
        base = f"customers/{account['id']}"
        target = f"{base}/adGroups/-1"
        words = listed(keywords)
        if not words:
            raise ValueError("Give at least one keyword.")
        operations = [
            {
                "adGroupOperation": {
                    "create": clean(
                        {
                            "resourceName": target,
                            "campaign": f"{base}/campaigns/{ident}",
                            "name": name,
                            "status": "PAUSED" if paused else "ENABLED",
                            "type": "SEARCH_STANDARD",
                            "cpcBidMicros": micros(max_cpc) if max_cpc else None,
                        }
                    )
                }
            },
            *(self._keyword_operation(target, w) for w in words),
            self._ad_operation(
                target,
                {
                    "url": url,
                    "headlines": headlines,
                    "descriptions": descriptions,
                    "path1": path1,
                    "path2": path2,
                },
            ),
        ]
        done = self._mutate(account, operations, check_only)
        if check_only:
            return ok({"valid": True})
        return ok({"ad_group": name, "ref": (self._made(done) or [None])[0]})

    def update_ad_group(
        self,
        ad_group: str,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        name: Optional[str] = None,
        max_cpc: Optional[float] = None,
        target_cpa: Optional[float] = None,
    ) -> Result:
        fields = clean(
            {
                "name": name,
                "cpcBidMicros": micros(max_cpc) if max_cpc else None,
                "targetCpaMicros": micros(target_cpa) if target_cpa else None,
            }
        )
        if not fields:
            raise ValueError("Give at least one setting to change.")
        account = self._customer(customer)
        ref = f"adGroups/{self._ad_group(account, ad_group, campaign)}"
        self._mutate(
            account,
            [
                {
                    "adGroupOperation": {
                        "update": {
                            "resourceName": f"customers/{account['id']}/{ref}",
                            **fields,
                        },
                        "updateMask": ",".join(fields),
                    }
                }
            ],
        )
        return ok({"ref": ref, "changed": list(fields)})

    # ── ads ──────────────────────────────────────────────────────────

    def list_ads(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        ad_group: Optional[str] = None,
        only_problems: bool = False,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 50,
    ) -> Result:
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        rows = self._rows(
            account,
            gaql(
                [
                    "ad_group_ad.resource_name",
                    "ad_group_ad.ad.id",
                    "ad_group_ad.ad.type",
                    "ad_group_ad.ad.final_urls",
                    "ad_group_ad.ad.responsive_search_ad.headlines",
                    "ad_group_ad.ad.responsive_search_ad.descriptions",
                    "ad_group_ad.ad.responsive_search_ad.path1",
                    "ad_group_ad.ad.responsive_search_ad.path2",
                    "ad_group_ad.ad_strength",
                    "ad_group_ad.status",
                    "ad_group_ad.policy_summary.approval_status",
                    "ad_group_ad.policy_summary.policy_topic_entries",
                    "campaign.name",
                    "ad_group.name",
                    *METRICS,
                ],
                "ad_group_ad",
                [
                    "ad_group_ad.status != 'REMOVED'",
                    "ad_group.status != 'REMOVED'",
                    "campaign.status != 'REMOVED'",
                    *self._scope(account, campaign, ad_group),
                    "ad_group_ad.policy_summary.approval_status IN "
                    "('DISAPPROVED', 'APPROVED_LIMITED', 'AREA_OF_INTEREST_ONLY')"
                    if only_problems
                    else None,
                    shape.between(first, last),
                ],
                "metrics.cost_micros DESC",
            ),
        )
        out = []
        for row in rows:
            holder = row["adGroupAd"]
            ad = holder.get("ad") or {}
            texts = ad.get("responsiveSearchAd") or {}
            policy = holder.get("policySummary") or {}
            out.append(
                compact(
                    {
                        "ref": shape.ref_of(holder.get("resourceName")),
                        "campaign": row["campaign"].get("name"),
                        "ad_group": row["adGroup"].get("name"),
                        "kind": ad.get("type"),
                        "status": holder.get("status"),
                        "strength": holder.get("adStrength"),
                        "approval": policy.get("approvalStatus"),
                        "policy_problems": [
                            t.get("topic")
                            for t in policy.get("policyTopicEntries") or []
                        ],
                        "url": (ad.get("finalUrls") or [None])[0],
                        "headlines": [_pinned(t) for t in texts.get("headlines") or []],
                        "descriptions": [
                            _pinned(t) for t in texts.get("descriptions") or []
                        ],
                        "path": "/".join(
                            p for p in (texts.get("path1"), texts.get("path2")) if p
                        )
                        or None,
                        **numbers(row.get("metrics") or {}),
                    }
                )
            )
        return ok(
            {
                "currency": account["currency"],
                "total": len(out),
                "ads": out[: self._limit(limit, 500)],
            }
        )

    def create_ad(
        self,
        ad_group: str,
        headlines: List[Any],
        descriptions: List[Any],
        url: str,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        path1: Optional[str] = None,
        path2: Optional[str] = None,
        paused: bool = False,
        check_only: bool = False,
    ) -> Result:
        ad = {
            "url": url,
            "headlines": headlines,
            "descriptions": descriptions,
            "path1": path1,
            "path2": path2,
        }
        status = "PAUSED" if paused else "ENABLED"
        self._ad_operation("x", ad, status)  # wrong texts fail before any call
        account = self._customer(customer)
        ident = self._ad_group(account, ad_group, campaign)
        target = f"customers/{account['id']}/adGroups/{ident}"
        done = self._mutate(
            account, [self._ad_operation(target, ad, status)], check_only
        )
        if check_only:
            return ok({"valid": True})
        return ok({"ref": (self._made(done) or [None])[0], "status": status})

    def update_ad(
        self,
        ref: str,
        customer: Optional[str] = None,
        headlines: Optional[List[Any]] = None,
        descriptions: Optional[List[Any]] = None,
        url: Optional[str] = None,
        path1: Optional[str] = None,
        path2: Optional[str] = None,
    ) -> Result:
        """New texts for a responsive search ad; Google reviews it again."""
        found = self._refs(ref, ("adGroupAds",))[0][1]
        texts: Dict[str, Any] = {}
        if listed(headlines):
            texts["headlines"] = shape.ad_texts(headlines, "headline", 3, 15, 30)
        if listed(descriptions):
            texts["descriptions"] = shape.ad_texts(
                descriptions, "description", 2, 4, 90
            )
        texts.update(clean({"path1": path1, "path2": path2}))
        fields: Dict[str, Any] = {}
        mask = []
        if texts:
            fields["responsiveSearchAd"] = texts
            mask += [f"responsiveSearchAd.{k}" for k in texts]
        if url:
            fields["finalUrls"] = [shape.web_address(url)]
            mask.append("finalUrls")
        if not mask:
            raise ValueError("Give at least one text or the address.")
        account = self._customer(customer)
        self._mutate(
            account,
            [
                {
                    "adOperation": {
                        "update": {
                            "resourceName": f"customers/{account['id']}/ads/"
                            f"{found.split('~')[-1]}",
                            **fields,
                        },
                        "updateMask": ",".join(mask),
                    }
                }
            ],
        )
        return ok({"ref": found, "changed": mask})

    # ── keywords ─────────────────────────────────────────────────────

    def list_keywords(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        ad_group: Optional[str] = None,
        contains: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 100,
    ) -> Result:
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        where = [
            "ad_group_criterion.status != 'REMOVED'",
            "ad_group.status != 'REMOVED'",
            "campaign.status != 'REMOVED'",
            f"ad_group_criterion.keyword.text LIKE {shape.holding(contains)}"
            if contains
            else None,
            *self._scope(account, campaign, ad_group),
        ]
        most = self._limit(limit)
        rows = self._rows(
            account,
            gaql(
                [
                    "ad_group_criterion.resource_name",
                    "ad_group_criterion.keyword.text",
                    "ad_group_criterion.keyword.match_type",
                    "ad_group_criterion.status",
                    "ad_group_criterion.effective_cpc_bid_micros",
                    "ad_group_criterion.quality_info.quality_score",
                    "ad_group_criterion.quality_info.creative_quality_score",
                    "ad_group_criterion.quality_info.post_click_quality_score",
                    "ad_group_criterion.quality_info.search_predicted_ctr",
                    "ad_group_criterion.system_serving_status",
                    "campaign.name",
                    "ad_group.name",
                    "metrics.search_impression_share",
                    *METRICS,
                ],
                "keyword_view",
                [*where, shape.between(first, last)],
                "metrics.cost_micros DESC",
                most,
            ),
        )
        out = []
        for row in rows:
            item = row["adGroupCriterion"]
            quality = item.get("qualityInfo") or {}
            share = (row.get("metrics") or {}).get("searchImpressionShare")
            out.append(
                compact(
                    {
                        "keyword": shape.shown_keyword(item.get("keyword") or {}),
                        "campaign": row["campaign"].get("name"),
                        "ad_group": row["adGroup"].get("name"),
                        "status": item.get("status"),
                        "serving": item.get("systemServingStatus")
                        if item.get("systemServingStatus") != "ELIGIBLE"
                        else None,
                        "bid": money(item.get("effectiveCpcBidMicros")),
                        "quality_score": quality.get("qualityScore"),
                        "ad_relevance": quality.get("creativeQualityScore"),
                        "landing_page": quality.get("postClickQualityScore"),
                        "expected_ctr": quality.get("searchPredictedCtr"),
                        "impression_share_percent": round(100 * float(share), 1)
                        if share is not None
                        else None,
                        **numbers(row.get("metrics") or {}),
                        "ref": shape.ref_of(item.get("resourceName")),
                    }
                )
            )
        return ok({"currency": account["currency"], "keywords": out})

    def add_keywords(
        self,
        ad_group: str,
        keywords: List[Any],
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        match: Optional[str] = None,
        max_cpc: Optional[float] = None,
    ) -> Result:
        """Adds what Google accepts and says why the others were refused."""
        words = []
        for item in listed(keywords):
            info = shape.keyword(item, match)
            bid = (item.get("max_cpc") if isinstance(item, dict) else None) or max_cpc
            words.append((info, bid))
        if not words:
            raise ValueError("Give at least one keyword.")
        account = self._customer(customer)
        ident = self._ad_group(account, ad_group, campaign)
        done = self._mutate(
            account,
            [
                {
                    "adGroupCriterionOperation": {
                        "create": clean(
                            {
                                "adGroup": f"customers/{account['id']}/adGroups/{ident}",
                                "status": "ENABLED",
                                "keyword": info,
                                "cpcBidMicros": micros(bid) if bid else None,
                            }
                        )
                    }
                }
                for info, bid in words
            ],
            partial=True,
        )
        names = [shape.shown_keyword(i) for i, _b in words]
        refs = self._made(done)
        return ok(
            compact(
                {
                    "added": [
                        {"keyword": n, "ref": r} for n, r in zip(names, refs) if r
                    ],
                    "refused": self._refused(done, names),
                }
            )
        )

    def update_keywords(
        self,
        refs: List[str],
        max_cpc: float,
        customer: Optional[str] = None,
    ) -> Result:
        found = self._refs(refs, ("adGroupCriteria",))
        account = self._customer(customer)
        self._mutate(
            account,
            [
                {
                    "adGroupCriterionOperation": {
                        "update": {
                            "resourceName": f"customers/{account['id']}/{ref}",
                            "cpcBidMicros": micros(max_cpc),
                        },
                        "updateMask": "cpcBidMicros",
                    }
                }
                for _kind, ref in found
            ],
        )
        return ok({"max_cpc": float(max_cpc), "refs": [r for _k, r in found]})

    def list_search_terms(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        ad_group: Optional[str] = None,
        contains: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 100,
    ) -> Result:
        """What people really typed before they saw an ad."""
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        rows = self._rows(
            account,
            gaql(
                [
                    "search_term_view.search_term",
                    "search_term_view.status",
                    "campaign.name",
                    "ad_group.name",
                    *METRICS,
                ],
                "search_term_view",
                [
                    shape.between(first, last),
                    f"search_term_view.search_term LIKE {shape.holding(contains)}"
                    if contains
                    else None,
                    *self._scope(account, campaign, ad_group),
                ],
                "metrics.cost_micros DESC",
                self._limit(limit),
            ),
        )
        return ok(
            {
                "currency": account["currency"],
                "search_terms": [
                    compact(
                        {
                            "search_term": r["searchTermView"].get("searchTerm"),
                            "handled": None
                            if r["searchTermView"].get("status") == "NONE"
                            else r["searchTermView"].get("status"),
                            "campaign": r["campaign"].get("name"),
                            "ad_group": r["adGroup"].get("name"),
                            **numbers(r.get("metrics") or {}),
                        }
                    )
                    for r in rows
                ],
            }
        )

    def add_negative_keywords(
        self,
        keywords: List[Any],
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        ad_group: Optional[str] = None,
        negative_list: Optional[str] = None,
        match: Optional[str] = None,
    ) -> Result:
        """Keep ads away from searches: in an ad group, a campaign or a list."""
        words = [shape.keyword(k, match or "phrase") for k in listed(keywords)]
        if not words:
            raise ValueError("Give at least one keyword.")
        if not (campaign or ad_group or negative_list):
            raise ValueError("Give a campaign, an ad group or a negative list.")
        account = self._customer(customer)
        base = f"customers/{account['id']}"
        if negative_list:
            place = {"sharedSet": f"{base}/{self._list_ref(account, negative_list)}"}
            kind, extra = "sharedCriterionOperation", {}
        elif ad_group:
            ident = self._ad_group(account, ad_group, campaign)
            place = {"adGroup": f"{base}/adGroups/{ident}"}
            kind, extra = "adGroupCriterionOperation", {"negative": True}
        else:
            ident = self._campaign(account, campaign)
            place = {"campaign": f"{base}/campaigns/{ident}"}
            kind, extra = "campaignCriterionOperation", {"negative": True}
        done = self._mutate(
            account,
            [{kind: {"create": {**place, "keyword": w, **extra}}} for w in words],
            partial=True,
        )
        names = [shape.shown_keyword(w) for w in words]
        refs = self._made(done)
        return ok(
            compact(
                {
                    "added": [
                        {"keyword": n, "ref": r} for n, r in zip(names, refs) if r
                    ],
                    "refused": self._refused(done, names),
                }
            )
        )

    def list_negative_keywords(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        limit: int = 500,
    ) -> Result:
        """Negative keywords of campaigns, ad groups and lists."""
        account = self._customer(customer)
        scope = self._scope(account, campaign)
        most = self._limit(limit, 5000)
        out = []
        for source, holder, place in (
            ("campaign_criterion", "campaignCriterion", None),
            ("ad_group_criterion", "adGroupCriterion", "adGroup"),
        ):
            rows = self._rows(
                account,
                gaql(
                    [
                        f"{source}.resource_name",
                        f"{source}.keyword.text",
                        f"{source}.keyword.match_type",
                        "campaign.name",
                        *(["ad_group.name"] if place else []),
                    ],
                    source,
                    [
                        f"{source}.type = 'KEYWORD'",
                        f"{source}.negative = TRUE",
                        f"{source}.status != 'REMOVED'",
                        "campaign.status != 'REMOVED'",
                        *scope,
                    ],
                ),
                most=most,
            )
            for row in rows:
                out.append(
                    compact(
                        {
                            "keyword": shape.shown_keyword(
                                row[holder].get("keyword") or {}
                            ),
                            "campaign": row["campaign"].get("name"),
                            "ad_group": (row.get("adGroup") or {}).get("name"),
                            "ref": shape.ref_of(row[holder].get("resourceName")),
                        }
                    )
                )
        if not campaign:
            for row in self._rows(
                account,
                gaql(
                    [
                        "shared_criterion.resource_name",
                        "shared_criterion.keyword.text",
                        "shared_criterion.keyword.match_type",
                        "shared_set.name",
                    ],
                    "shared_criterion",
                    [
                        "shared_criterion.type = 'KEYWORD'",
                        "shared_set.status = 'ENABLED'",
                    ],
                ),
                most=most,
            ):
                out.append(
                    compact(
                        {
                            "keyword": shape.shown_keyword(
                                row["sharedCriterion"].get("keyword") or {}
                            ),
                            "list": row["sharedSet"].get("name"),
                            "ref": shape.ref_of(row["sharedCriterion"]["resourceName"]),
                        }
                    )
                )
        return ok({"total": len(out), "negative_keywords": out[:most]})

    def _lists(self, account: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows = self._rows(
            account,
            gaql(
                [
                    "shared_set.resource_name",
                    "shared_set.name",
                    "shared_set.member_count",
                    "shared_set.reference_count",
                ],
                "shared_set",
                [
                    "shared_set.type = 'NEGATIVE_KEYWORDS'",
                    "shared_set.status = 'ENABLED'",
                ],
                "shared_set.name",
            ),
        )
        return [r["sharedSet"] for r in rows]

    def _list_ref(self, account: Dict[str, Any], value: str) -> str:
        text = str(value).strip()
        if text.startswith("sharedSets/"):
            return text
        found = self._lists(account)
        for item in found:
            if str(item.get("name")).lower() == text.lower():
                return shape.ref_of(item["resourceName"])
        names = ", ".join(str(i.get("name")) for i in found) or "none"
        raise ValueError(f"There is no negative list '{text}'. Lists: {names}.")

    def list_negative_lists(self, customer: Optional[str] = None) -> Result:
        account = self._customer(customer)
        return ok(
            {
                "lists": [
                    {
                        "name": i.get("name"),
                        "keywords": int(i.get("memberCount") or 0),
                        "campaigns": int(i.get("referenceCount") or 0),
                        "ref": shape.ref_of(i.get("resourceName")),
                    }
                    for i in self._lists(account)
                ]
            }
        )

    def set_negative_list(
        self,
        name: str,
        customer: Optional[str] = None,
        keywords: Optional[List[Any]] = None,
        campaigns: Optional[List[str]] = None,
        match: Optional[str] = None,
    ) -> Result:
        """Make a list of negative keywords, or use one in more campaigns."""
        account = self._customer(customer)
        base = f"customers/{account['id']}"
        words = [shape.keyword(k, match or "phrase") for k in listed(keywords)]
        users = [self._campaign(account, c) for c in listed(campaigns)]
        old = next(
            (
                i["resourceName"]
                for i in self._lists(account)
                if str(i.get("name")).lower() == name.strip().lower()
            ),
            None,
        )
        target = old or f"{base}/sharedSets/-1"
        operations: List[Dict[str, Any]] = []
        if not old:
            created = {
                "resourceName": target,
                "name": name,
                "type": "NEGATIVE_KEYWORDS",
            }
            operations.append({"sharedSetOperation": {"create": created}})
        operations += [
            {
                "sharedCriterionOperation": {
                    "create": {"sharedSet": target, "keyword": w}
                }
            }
            for w in words
        ]
        operations += [
            {
                "campaignSharedSetOperation": {
                    "create": {
                        "sharedSet": target,
                        "campaign": f"{base}/campaigns/{c}",
                    }
                }
            }
            for c in users
        ]
        if not operations:
            raise ValueError("The list exists. Give keywords or campaigns to add.")
        done = self._mutate(account, operations)
        made = [r for r in self._made(done) if r.startswith("sharedSets/")]
        return ok(
            {
                "list": name,
                "ref": shape.ref_of(old) if old else (made or [None])[0],
                "added_keywords": len(words),
                "added_campaigns": len(users),
            }
        )

    # ── keyword planning ─────────────────────────────────────────────

    def _market(
        self,
        account: Dict[str, Any],
        locations: Any,
        language: Optional[str],
        country: Optional[str],
    ) -> Dict[str, Any]:
        return clean(
            {
                "geoTargetConstants": [
                    f"geoTargetConstants/{i}"
                    for i, _n in self._locations(locations, country)
                ]
                or None,
                "language": f"languageConstants/"
                f"{self._language_ids(account, language)[0]}"
                if language
                else None,
                "keywordPlanNetwork": "GOOGLE_SEARCH",
            }
        )

    @staticmethod
    def _idea(text: Any, metrics: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "keyword": text,
                "monthly_searches": int(metrics.get("avgMonthlySearches") or 0),
                "competition": metrics.get("competition"),
                "top_of_page_bid_low": money(metrics.get("lowTopOfPageBidMicros")),
                "top_of_page_bid_high": money(metrics.get("highTopOfPageBidMicros")),
            }
        )

    def get_keyword_ideas(
        self,
        keywords: Optional[List[str]] = None,
        url: Optional[str] = None,
        customer: Optional[str] = None,
        locations: Optional[List[str]] = None,
        language: Optional[str] = None,
        country: Optional[str] = None,
        whole_site: bool = False,
        min_searches: int = 10,
        limit: int = 50,
    ) -> Result:
        words = [str(k) for k in listed(keywords)][:20]
        if words and url:
            seed: Dict[str, Any] = {
                "keywordAndUrlSeed": {"url": url, "keywords": words}
            }
        elif words:
            seed = {"keywordSeed": {"keywords": words}}
        elif url:
            host = str(url).split("://")[-1].split("/")[0]
            seed = (
                {"siteSeed": {"site": host}}
                if whole_site
                else {"urlSeed": {"url": url}}
            )
        else:
            raise ValueError("Give keywords or the address of a page.")
        account = self._customer(customer)
        found = self._ads(
            "POST",
            f"/customers/{account['id']}:generateKeywordIdeas",
            login=account["login"],
            json={
                **self._market(account, locations, language, country),
                **seed,
                "includeAdultKeywords": False,
                "pageSize": 1000,
            },
            read=True,
        )
        rows = [
            self._idea(r.get("text"), r.get("keywordIdeaMetrics") or {})
            for r in found.get("results") or []
        ]
        rows = [r for r in rows if r.get("monthly_searches", 0) >= min_searches]
        rows.sort(key=lambda r: -r.get("monthly_searches", 0))
        return ok(
            {
                "currency": account["currency"],
                "found": len(rows),
                "keywords": rows[: self._limit(limit)],
            }
        )

    def get_keyword_volumes(
        self,
        keywords: List[str],
        customer: Optional[str] = None,
        locations: Optional[List[str]] = None,
        language: Optional[str] = None,
        country: Optional[str] = None,
        by_month: bool = False,
    ) -> Result:
        """How often these exact words are searched."""
        words = [str(k) for k in listed(keywords)]
        if not 1 <= len(words) <= 1000:
            raise ValueError("Give 1 to 1000 keywords.")
        account = self._customer(customer)
        found = self._ads(
            "POST",
            f"/customers/{account['id']}:generateKeywordHistoricalMetrics",
            login=account["login"],
            json={
                **self._market(account, locations, language, country),
                "keywords": words,
            },
            read=True,
        )
        out = []
        for row in found.get("results") or []:
            metrics = row.get("keywordMetrics") or {}
            item = self._idea(row.get("text"), metrics)
            if by_month:
                item["by_month"] = {
                    f"{m.get('year')} {m.get('month')}": int(
                        m.get("monthlySearches") or 0
                    )
                    for m in metrics.get("monthlySearchVolumes") or []
                }
            out.append(item)
        return ok({"currency": account["currency"], "keywords": out})

    def forecast_keywords(
        self,
        keywords: List[Any],
        daily_budget: float,
        locations: List[str],
        customer: Optional[str] = None,
        language: Optional[str] = None,
        country: Optional[str] = None,
        goal: str = "clicks",
        max_cpc: Optional[float] = None,
        days: int = 30,
    ) -> Result:
        """What a budget would bring with these keywords."""
        words = [shape.keyword(k) for k in listed(keywords)]
        if not words:
            raise ValueError("Give at least one keyword.")
        spend = micros(daily_budget)
        plans = {
            "clicks": {
                "maximizeClicksBiddingStrategy": clean(
                    {
                        "dailyTargetSpendMicros": spend,
                        "maxCpcBidCeilingMicros": micros(max_cpc) if max_cpc else None,
                    }
                )
            },
            "conversions": {
                "maximizeConversionsBiddingStrategy": {"dailyTargetSpendMicros": spend}
            },
        }
        if goal not in plans:
            raise ValueError("goal is clicks or conversions.")
        account = self._customer(customer)
        market = self._market(account, locations, language, country)
        start = date.today() + timedelta(days=1)
        length = min(max(int(days), 1), 365)
        found = self._ads(
            "POST",
            f"/customers/{account['id']}:generateKeywordForecastMetrics",
            login=account["login"],
            json={
                "campaign": clean(
                    {
                        "biddingStrategy": plans[goal],
                        "geoTargetConstants": market.get("geoTargetConstants"),
                        "languageConstants": [market["language"]]
                        if market.get("language")
                        else None,
                        "adGroups": [{"keywords": words}],
                    }
                ),
                "forecastPeriod": {
                    "startDate": start.isoformat(),
                    "endDate": (start + timedelta(days=length - 1)).isoformat(),
                },
            },
            read=True,
        )
        metrics = found.get("campaignForecastMetrics") or {}
        return ok(
            compact(
                {
                    "currency": account["currency"],
                    "days": length,
                    "cost": money(metrics.get("costMicros")),
                    "clicks": _rounded(metrics.get("clicks")),
                    "conversions": _rounded(metrics.get("conversions")),
                    "average_cpc": money(metrics.get("averageCpcMicros")),
                    "cost_per_conversion": money(metrics.get("averageCpaMicros")),
                }
            )
        )

    # ── assets (extra lines under the ads) ───────────────────────────

    def list_assets(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        limit: int = 100,
    ) -> Result:
        account = self._customer(customer)
        scope = self._scope(account, campaign)
        out = []
        sources = [("campaign_asset", "campaignAsset", scope)]
        if not campaign:
            sources.append(("customer_asset", "customerAsset", []))
        for source, holder, where in sources:
            rows = self._rows(
                account,
                gaql(
                    [
                        f"{source}.resource_name",
                        f"{source}.field_type",
                        f"{source}.status",
                        *(["campaign.name"] if source == "campaign_asset" else []),
                        *_ASSET_FIELDS,
                    ],
                    source,
                    [f"{source}.status != 'REMOVED'", *where],
                ),
            )
            for row in rows:
                link, asset = row[holder], row.get("asset") or {}
                out.append(
                    compact(
                        {
                            "kind": link.get("fieldType"),
                            "text": _asset_text(asset),
                            "url": (asset.get("finalUrls") or [None])[0],
                            "for": (row.get("campaign") or {}).get("name")
                            or "the whole account",
                            "status": link.get("status"),
                            "ref": shape.ref_of(link.get("resourceName")),
                        }
                    )
                )
        return ok({"total": len(out), "assets": out[: self._limit(limit)]})

    def _add_assets(
        self,
        customer: Optional[str],
        campaigns: Any,
        kind: str,
        assets: List[Dict[str, Any]],
    ) -> Result:
        """New assets, linked to campaigns or to the whole account."""
        if not assets:
            raise ValueError("Give at least one.")
        account = self._customer(customer)
        base = f"customers/{account['id']}"
        users = [self._campaign(account, c) for c in listed(campaigns)]
        operations = []
        for number, asset in enumerate(assets, 1):
            name = f"{base}/assets/-{number}"
            operations.append(
                {"assetOperation": {"create": {"resourceName": name, **asset}}}
            )
            if users:
                operations += [
                    {
                        "campaignAssetOperation": {
                            "create": {
                                "campaign": f"{base}/campaigns/{c}",
                                "asset": name,
                                "fieldType": kind,
                            }
                        }
                    }
                    for c in users
                ]
            else:
                operations.append(
                    {
                        "customerAssetOperation": {
                            "create": {"asset": name, "fieldType": kind}
                        }
                    }
                )
        done = self._mutate(account, operations)
        refs = [r for r in self._made(done) if r and not r.startswith("assets/")]
        where = listed(campaigns) or "the whole account"
        return ok({"added": len(assets), "for": where, "refs": refs})

    def add_sitelinks(
        self,
        links: List[Dict[str, Any]],
        customer: Optional[str] = None,
        campaigns: Optional[List[str]] = None,
    ) -> Result:
        assets = []
        for link in listed(links):
            text = str(link.get("text") or "").strip()
            lines = [link.get("description1"), link.get("description2")]
            if not text or shape.width(text) > 25:
                raise ValueError(
                    f"The text of a link has 1 to 25 characters: '{text}'."
                )
            if any(lines) and not all(lines):
                raise ValueError("A link has both description lines or none.")
            if any(shape.width(str(line)) > 35 for line in lines if line):
                raise ValueError("A description line has at most 35 characters.")
            assets.append(
                {
                    "finalUrls": [shape.web_address(link.get("url"))],
                    "sitelinkAsset": clean(
                        {
                            "linkText": text,
                            "description1": lines[0],
                            "description2": lines[1],
                        }
                    ),
                }
            )
        return self._add_assets(customer, campaigns, "SITELINK", assets)

    def add_callouts(
        self,
        texts: List[str],
        customer: Optional[str] = None,
        campaigns: Optional[List[str]] = None,
    ) -> Result:
        words = [str(t).strip() for t in listed(texts)]
        long = [w for w in words if not w or shape.width(w) > 25]
        if long:
            raise ValueError(f"A callout has 1 to 25 characters. Not so: {long}.")
        return self._add_assets(
            customer,
            campaigns,
            "CALLOUT",
            [{"calloutAsset": {"calloutText": w}} for w in words],
        )

    def add_snippet(
        self,
        header: str,
        values: List[str],
        customer: Optional[str] = None,
        campaigns: Optional[List[str]] = None,
    ) -> Result:
        words = [str(v).strip() for v in listed(values)]
        if not 3 <= len(words) <= 10 or any(shape.width(w) > 25 for w in words):
            raise ValueError("Give 3 to 10 values with at most 25 characters each.")
        asset = {"structuredSnippetAsset": {"header": header, "values": words}}
        return self._add_assets(customer, campaigns, "STRUCTURED_SNIPPET", [asset])

    def add_phone(
        self,
        phone_number: str,
        country: str,
        customer: Optional[str] = None,
        campaigns: Optional[List[str]] = None,
    ) -> Result:
        asset = {
            "callAsset": {"countryCode": country.upper(), "phoneNumber": phone_number}
        }
        return self._add_assets(customer, campaigns, "CALL", [asset])

    def add_images(
        self,
        files: List[str],
        customer: Optional[str] = None,
        campaigns: Optional[List[str]] = None,
    ) -> Result:
        """Square and wide pictures beside search ads."""
        assets = []
        for file in listed(files):
            source = Path(file).expanduser()
            try:
                data = source.read_bytes()
            except OSError as e:
                raise ValueError(
                    f"Could not read {source}: {e.strerror or e}"
                ) from None
            if len(data) > 5 * 1024 * 1024:
                raise ValueError(f"{source} is larger than 5 MB.")
            assets.append(
                {
                    "name": source.stem[:120],
                    "type": "IMAGE",
                    "imageAsset": {"data": base64.b64encode(data).decode("ascii")},
                }
            )
        return self._add_assets(customer, campaigns, "AD_IMAGE", assets)

    # ── conversions ──────────────────────────────────────────────────

    def list_conversions(
        self,
        customer: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Result:
        """What counts as a result, and how often it happened."""
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        rows = self._rows(
            account,
            gaql(
                [
                    "conversion_action.resource_name",
                    "conversion_action.id",
                    "conversion_action.name",
                    "conversion_action.type",
                    "conversion_action.category",
                    "conversion_action.status",
                    "conversion_action.primary_for_goal",
                    "conversion_action.counting_type",
                    "conversion_action.value_settings.default_value",
                    "conversion_action.value_settings.default_currency_code",
                ],
                "conversion_action",
                ["conversion_action.status != 'REMOVED'"],
                "conversion_action.name",
            ),
        )
        counts: Dict[str, float] = {}
        for row in self._rows(
            account,
            gaql(
                ["segments.conversion_action", "metrics.all_conversions"],
                "customer",
                [shape.between(first, last)],
            ),
        ):
            name = (row.get("segments") or {}).get("conversionAction")
            value = (row.get("metrics") or {}).get("allConversions") or 0
            counts[name] = counts.get(name, 0) + float(value)
        out = []
        for row in rows:
            item = row["conversionAction"]
            value = item.get("valueSettings") or {}
            out.append(
                compact(
                    {
                        "name": item.get("name"),
                        "kind": item.get("type"),
                        "category": item.get("category"),
                        "status": item.get("status"),
                        "used_for_bidding": bool(item.get("primaryForGoal")),
                        "counts": item.get("countingType"),
                        "default_value": value.get("defaultValue"),
                        "happened": round(counts.get(item.get("resourceName"), 0), 2),
                        "ref": shape.ref_of(item.get("resourceName")),
                    }
                )
            )
        return ok(
            {
                "from": first.isoformat(),
                "to": last.isoformat(),
                "conversions": out,
            }
        )

    def create_conversion(
        self,
        name: str,
        category: str,
        customer: Optional[str] = None,
        value: Optional[float] = None,
        every_time: Optional[bool] = None,
        used_for_bidding: bool = True,
    ) -> Result:
        """Count something on the website; returns the code for the page."""
        kind = choice(category, _CATEGORIES, "category")
        account = self._customer(customer)
        many = kind == "PURCHASE" if every_time is None else every_time
        done = self._mutate(
            account,
            [
                {
                    "conversionActionOperation": {
                        "create": clean(
                            {
                                "name": name,
                                "type": "WEBPAGE",
                                "category": kind,
                                "status": "ENABLED",
                                "primaryForGoal": bool(used_for_bidding),
                                "countingType": "MANY_PER_CLICK"
                                if many
                                else "ONE_PER_CLICK",
                                "valueSettings": {
                                    "defaultValue": float(value),
                                    "defaultCurrencyCode": account["currency"],
                                    "alwaysUseDefaultValue": False,
                                }
                                if value is not None
                                else None,
                            }
                        )
                    }
                }
            ],
        )
        ref = (self._made(done) or [""])[0]
        out: Dict[str, Any] = {"conversion": name, "ref": ref}
        rows = self._rows(
            account,
            gaql(
                ["conversion_action.tag_snippets"],
                "conversion_action",
                [f"conversion_action.id = {shape.number_id(ref)}"],
            ),
        )
        for snippet in (
            rows[0]["conversionAction"].get("tagSnippets") if rows else []
        ) or []:
            if (
                snippet.get("type") == "WEBPAGE"
                and snippet.get("pageFormat", "HTML") == "HTML"
            ):
                out["code_for_every_page"] = snippet.get("globalSiteTag")
                out["code_for_the_thank_you_page"] = snippet.get("eventSnippet")
                break
        return ok(compact(out))

    # ── advice from Google ───────────────────────────────────────────

    def list_recommendations(
        self,
        customer: Optional[str] = None,
        campaign: Optional[str] = None,
        kind: Optional[str] = None,
        limit: int = 30,
    ) -> Result:
        account = self._customer(customer)
        rows = self._rows(
            account,
            gaql(
                [
                    "recommendation.resource_name",
                    "recommendation.type",
                    "recommendation.impact",
                    "recommendation.campaign",
                    "recommendation.campaign_budget_recommendation",
                    "recommendation.keyword_recommendation",
                    "recommendation.sitelink_asset_recommendation",
                    "recommendation.callout_asset_recommendation",
                    "recommendation.responsive_search_ad_asset_recommendation",
                    "recommendation.set_target_cpa_recommendation",
                    "recommendation.set_target_roas_recommendation",
                    "recommendation.use_broad_match_keyword_recommendation",
                    "campaign.name",
                ],
                "recommendation",
                [
                    f"recommendation.type = '{str(kind).strip().upper()}'"
                    if kind
                    else None,
                    *self._scope(account, campaign),
                ],
            ),
            most=500,
        )
        out = []
        for row in rows:
            item = row["recommendation"]
            impact = item.get("impact") or {}
            base, then = impact.get("baseMetrics") or {}, impact.get("potentialMetrics")
            gain = {}
            for key, name in (
                ("clicks", "clicks"),
                ("conversions", "conversions"),
                ("costMicros", "cost"),
            ):
                more = float((then or {}).get(key) or 0) - float(base.get(key) or 0)
                more = more / 1_000_000 if key == "costMicros" else more
                if round(more, 1):
                    gain[f"{name}_per_week"] = round(more, 1)
            details = {
                k: v
                for k, v in item.items()
                if k.endswith("Recommendation") and isinstance(v, dict)
            }
            out.append(
                compact(
                    {
                        "kind": item.get("type"),
                        "campaign": (row.get("campaign") or {}).get("name"),
                        "expected": gain,
                        "details": shape.flat(next(iter(details.values()), {})),
                        "ref": shape.ref_of(item.get("resourceName")),
                    }
                )
            )
        return ok(
            {
                "total": len(out),
                "kinds": dict(Counter(r.get("kind") for r in out).most_common()),
                "recommendations": out[: self._limit(limit, 200)],
            }
        )

    def _advice(self, action: str, refs: List[str], customer: Optional[str]) -> Result:
        found = self._refs(refs, ("recommendations",))
        account = self._customer(customer)
        self._ads(
            "POST",
            f"/customers/{account['id']}/recommendations:{action}",
            login=account["login"],
            json={
                "operations": [
                    {"resourceName": f"customers/{account['id']}/{ref}"}
                    for _kind, ref in found
                ]
            },
        )
        return ok({"done": action, "refs": [r for _k, r in found]})

    def apply_recommendations(
        self, refs: List[str], customer: Optional[str] = None
    ) -> Result:
        return self._advice("apply", refs, customer)

    def dismiss_recommendations(
        self, refs: List[str], customer: Optional[str] = None
    ) -> Result:
        return self._advice("dismiss", refs, customer)

    # ── what changed ─────────────────────────────────────────────────

    def compare_periods(
        self,
        customer: Optional[str] = None,
        level: str = "campaign",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        campaign: Optional[str] = None,
        limit: int = 20,
    ) -> Result:
        """What cost or brought more or less than in the days before."""
        sources = {
            "campaign": ("campaign", "campaign.name"),
            "ad_group": ("ad_group", "ad_group.name"),
            "keyword": ("keyword_view", "ad_group_criterion.keyword.text"),
            "search_term": ("search_term_view", "search_term_view.search_term"),
        }
        if level not in sources:
            raise ValueError(f"level is one of: {', '.join(sources)}.")
        source, field = sources[level]
        account = self._customer(customer)
        first, last = shape.period(start_date, end_date)
        old_first, old_last = shape.before(first, last)
        scope = self._scope(account, campaign)
        sides = []
        for start, end in ((first, last), (old_first, old_last)):
            groups: Dict[str, List[Dict[str, Any]]] = {}
            for row in self._rows(
                account,
                gaql(
                    [field, *METRICS],
                    source,
                    [shape.between(start, end), "metrics.impressions > 0", *scope],
                ),
                most=20_000,
            ):
                groups.setdefault(str(shape.flat(row).get(field)), []).append(row)
            sides.append({k: numbers(shape.total(v)) for k, v in groups.items()})
        now, then = sides
        out = []
        for name in now.keys() | then.keys():
            new, old = now.get(name, numbers({})), then.get(name, numbers({}))
            out.append(
                {
                    level: name,
                    "cost": new["cost"],
                    "cost_before": old["cost"],
                    "conversions": new["conversions"],
                    "conversions_before": old["conversions"],
                    "clicks": new["clicks"],
                    "clicks_before": old["clicks"],
                }
            )
        out.sort(
            key=lambda r: (
                -abs(r["conversions"] - r["conversions_before"]),
                -abs(r["cost"] - r["cost_before"]),
                r[level],
            )
        )
        return ok(
            {
                "currency": account["currency"],
                "period": f"{first} to {last}",
                "compared_with": f"{old_first} to {old_last}",
                "rows": out[: self._limit(limit, 500)],
            }
        )


# ── small helpers ───────────────────────────────────────────────────────


def _political(yes: bool) -> str:
    """The advertiser's declaration that Google asks for with every campaign."""
    return (
        "CONTAINS_EU_POLITICAL_ADVERTISING"
        if yes
        else "DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING"
    )


def _hours(slot: Dict[str, Any]) -> str:
    minutes = {"ZERO": "00", "FIFTEEN": "15", "THIRTY": "30", "FORTY_FIVE": "45"}
    start, end = (
        f"{slot.get(f'{side}Hour') or 0}:{minutes.get(slot.get(f'{side}Minute'), '00')}"
        for side in ("start", "end")
    )
    return f"{str(slot.get('dayOfWeek')).title()} {start} to {end}"


def _pinned(text: Dict[str, Any]) -> str:
    pin = text.get("pinnedField")
    return f"{text.get('text')} (pinned {pin[-1]})" if pin else str(text.get("text"))


def _rounded(value: Any) -> Optional[float]:
    return None if value is None else round(float(value), 1)


def _asset_text(asset: Dict[str, Any]) -> Optional[str]:
    link = asset.get("sitelinkAsset") or {}
    snippet = asset.get("structuredSnippetAsset") or {}
    phone = asset.get("callAsset") or {}
    if link:
        lines = (
            link.get("linkText"),
            link.get("description1"),
            link.get("description2"),
        )
        return " | ".join(str(x) for x in lines if x)
    if snippet:
        return f"{snippet.get('header')}: {', '.join(snippet.get('values') or [])}"
    if phone:
        return f"{phone.get('countryCode')} {phone.get('phoneNumber')}"
    return (
        (asset.get("calloutAsset") or {}).get("calloutText")
        or (asset.get("textAsset") or {}).get("text")
        or asset.get("name")
    )
