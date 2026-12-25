"""Google Analytics client: GA4 reports, realtime, and property setup.

Two Google APIs: the Data API answers questions about traffic, the Admin API
manages properties, streams, key events and definitions. A few parts exist
only in their alpha versions (funnels, tag snippet, enhanced measurement,
audiences).

Every method takes the property as a number (``properties/`` in front is
fine). Without one, the account's only property is used.
"""

from __future__ import annotations

import re
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from .._google_api import GoogleApi, clean, compact, fail, ok
from .._google_common import GoogleApiClientMixin, GoogleCredential

logger = get_logger(__name__)

DATA = "https://analyticsdata.googleapis.com/v1beta"
DATA_ALPHA = "https://analyticsdata.googleapis.com/v1alpha"
ADMIN = "https://analyticsadmin.googleapis.com/v1beta"
ADMIN_ALPHA = "https://analyticsadmin.googleapis.com/v1alpha"
COLLECT = "https://www.google-analytics.com/mp/collect"
COLLECT_CHECK = "https://www.google-analytics.com/debug/mp/collect"

OVERVIEW = (
    "activeUsers",
    "newUsers",
    "sessions",
    "screenPageViews",
    "engagementRate",
    "averageSessionDuration",
    "keyEvents",
    "totalRevenue",
)

GOOGLE_ANALYTICS = IntegrationSpec(
    name="google_analytics",
    platform_id="google_analytics",
    cred_class=GoogleCredential,
    cred_file="google_analytics.json",
)


# ── filters ─────────────────────────────────────────────────────────────

_TEXT = {
    "equals": "EXACT",
    "contains": "CONTAINS",
    "starts_with": "BEGINS_WITH",
    "ends_with": "ENDS_WITH",
    "regex": "PARTIAL_REGEXP",
}
_NUMBER = {
    "=": "EQUAL",
    "<": "LESS_THAN",
    "<=": "LESS_THAN_OR_EQUAL",
    ">": "GREATER_THAN",
    ">=": "GREATER_THAN_OR_EQUAL",
}


def _number(value: Any) -> Dict[str, Any]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{value!r} is not a number.")
    if number.is_integer():
        return {"int64Value": str(int(number))}
    return {"doubleValue": number}


def filter_expression(filters: Optional[List[Dict[str, Any]]]) -> Optional[Dict]:
    """``[{field, op, value}]``, all of which must hold, as Google's filter.

    Text ops: equals, contains, starts_with, ends_with, regex, in, empty.
    Number ops: = < <= > >= between. ``not_`` in front of an op inverts it.
    ``{any: [...]}`` holds when one of its filters does."""
    parts = []
    for entry in filters or []:
        if entry.get("any"):
            inner = [filter_expression([e]) for e in entry["any"]]
            parts.append({"orGroup": {"expressions": inner}})
            continue
        name = str(entry.get("field") or "").strip()
        op = str(entry.get("op") or "equals").strip().lower()
        value = entry.get("value")
        if not name:
            raise ValueError("Each filter needs field, op and value.")
        negate = op.startswith("not_")
        op = op[4:] if negate else op
        body: Dict[str, Any] = {"fieldName": name}
        if op in _TEXT:
            body["stringFilter"] = {"matchType": _TEXT[op], "value": str(value)}
        elif op == "in":
            values = value if isinstance(value, list) else str(value).split(",")
            body["inListFilter"] = {"values": [str(v).strip() for v in values]}
        elif op == "empty":
            body["emptyFilter"] = {}
        elif op in _NUMBER:
            body["numericFilter"] = {"operation": _NUMBER[op], "value": _number(value)}
        elif op == "between":
            if not isinstance(value, list) or len(value) != 2:
                raise ValueError("between needs a value of [from, to].")
            body["betweenFilter"] = {
                "fromValue": _number(value[0]),
                "toValue": _number(value[1]),
            }
        else:
            known = ", ".join([*_TEXT, "in", "empty", *_NUMBER, "between"])
            raise ValueError(f"Unknown filter op {op!r}. Use one of: {known}.")
        part: Dict[str, Any] = {"filter": body}
        parts.append({"notExpression": part} if negate else part)
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else {"andGroup": {"expressions": parts}}


def order_bys(order_by: Optional[List[str]], metrics: List[str]) -> Optional[List]:
    """``["-sessions", "date"]``: a minus sorts from high to low."""
    out = []
    for item in order_by or []:
        desc = str(item).startswith("-")
        name = str(item).lstrip("-+").strip()
        if name in metrics:
            out.append({"metric": {"metricName": name}, "desc": desc})
        else:
            out.append({"dimension": {"dimensionName": name}, "desc": desc})
    return out or None


def _value(text: Any, kind: str) -> Any:
    if kind == "TYPE_INTEGER":
        try:
            return int(text)
        except (TypeError, ValueError):
            return text
    try:
        number = float(text)
    except (TypeError, ValueError):
        return text
    return round(number, 4)


def report_rows(report: Dict[str, Any], rows_key: str = "rows") -> List[Dict]:
    """Rows as ``{field: value}``; Google sends names and values apart."""
    names = [h.get("name") for h in report.get("dimensionHeaders") or []]
    metrics = [
        (h.get("name"), h.get("type") or "") for h in report.get("metricHeaders") or []
    ]
    out = []
    for row in report.get(rows_key) or []:
        entry: Dict[str, Any] = {}
        for name, cell in zip(names, row.get("dimensionValues") or []):
            entry[name] = cell.get("value")
        for (name, kind), cell in zip(metrics, row.get("metricValues") or []):
            entry[name] = _value(cell.get("value"), kind)
        out.append(entry)
    return out


def previous_period(start: str, end: str) -> Tuple[str, str]:
    """The period of the same length right before this one."""

    def parse(text: str) -> date:
        text = str(text).strip()
        today = date.today()
        if text == "today":
            return today
        if text == "yesterday":
            return today - timedelta(days=1)
        found = re.fullmatch(r"(\d+)daysAgo", text)
        if found:
            return today - timedelta(days=int(found.group(1)))
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise ValueError(f"{text!r} is not a date like 2026-12-01 or 28daysAgo.")

    first, last = parse(start), parse(end)
    if last < first:
        raise ValueError("The end date is before the start date.")
    length = (last - first).days + 1
    before = first - timedelta(days=1)
    return str(before - timedelta(days=length - 1)), str(before)


def lean_name(resource: Dict[str, Any]) -> Dict[str, Any]:
    """A resource with its short id instead of the resource path."""
    out = compact(resource)
    path = str(out.pop("name", "") or "")
    return {"id": path.rsplit("/", 1)[-1], **out} if path else out


@register_client
class GoogleAnalyticsClient(GoogleApi, GoogleApiClientMixin, BasePlatformClient):
    spec = GOOGLE_ANALYTICS
    PLATFORM_ID = GOOGLE_ANALYTICS.platform_id
    API_NAME = "Google Analytics Data API and Google Analytics Admin API"
    DISPLAY_NAME = "Google Analytics"

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[GoogleCredential] = None

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Google Analytics has no messages.")

    # ── shared ───────────────────────────────────────────────────────

    def _get(self, url: str, params: Optional[Dict[str, Any]] = None) -> Result:
        return self._google("GET", url, params=params)

    def _pages(self, url: str, key: str, params: Dict[str, Any]) -> Result:
        """All rows of a short list (property setup is small)."""
        rows: List[Dict[str, Any]] = []
        token = None
        for _ in range(20):
            result = self._get(url, {**params, "pageSize": 200, "pageToken": token})
            if "error" in result:
                return result
            rows.extend(result["result"].get(key) or [])
            token = result["result"].get("nextPageToken")
            if not token:
                break
        return ok(rows)

    def _property(self, property_id: Optional[str]) -> str:
        """``properties/123`` from an id, or the only property there is."""
        text = str(property_id or "").strip().removeprefix("properties/")
        if text:
            if not text.isdigit():
                raise ValueError(
                    f"{property_id} is not a property id. Ids are numbers; "
                    "list_google_analytics_properties shows them. G-... is a stream's "
                    "measurement id."
                )
            return f"properties/{text}"
        found = self.list_properties()
        if "error" in found:
            raise ValueError(found["error"])
        rows = found["result"]["properties"]
        if len(rows) == 1:
            return f"properties/{rows[0]['property_id']}"
        if not rows:
            raise ValueError("This Google account has no Analytics properties.")
        names = ", ".join(f"{r['name']} ({r['property_id']})" for r in rows[:20])
        raise ValueError(f"Choose the property with property_id: {names}")

    # ── reports ──────────────────────────────────────────────────────

    def _report(self, prop: str, body: Dict[str, Any]) -> Result:
        return self._google(
            "POST", f"{DATA}/{prop}:runReport", json=clean(body), read=True
        )

    def _shape(self, report: Dict[str, Any], start: str, end: str) -> Dict[str, Any]:
        meta = report.get("metadata") or {}
        notes = []
        if meta.get("subjectToThresholding"):
            notes.append("Google hid rows with very few users.")
        if meta.get("dataLossFromOtherRow"):
            notes.append("Some values were grouped into (other).")
        if meta.get("samplingMetadatas"):
            notes.append("The report is based on a sample of the data.")
        totals = report_rows(report, "totals")
        return compact(
            {
                "period": f"{start} to {end}",
                "rows": report_rows(report),
                "row_count": report.get("rowCount"),
                "totals": [
                    {k: v for k, v in t.items() if v != "RESERVED_TOTAL"}
                    for t in totals
                ],
                "currency": meta.get("currencyCode"),
                "time_zone": meta.get("timeZone"),
                "notes": notes,
            }
        )

    def run_report(
        self,
        metrics: List[str],
        dimensions: Optional[List[str]] = None,
        property_id: Optional[str] = None,
        start_date: str = "28daysAgo",
        end_date: str = "yesterday",
        compare_start_date: Optional[str] = None,
        compare_end_date: Optional[str] = None,
        filters: Optional[List[Dict[str, Any]]] = None,
        metric_filters: Optional[List[Dict[str, Any]]] = None,
        order_by: Optional[List[str]] = None,
        limit: int = 50,
        offset: int = 0,
        totals: bool = False,
    ) -> Result:
        if not metrics:
            return fail("metrics is required, for example ['activeUsers'].")
        ranges = [{"startDate": start_date, "endDate": end_date}]
        if compare_start_date:
            ranges[0]["name"] = "current"
            ranges.append(
                {
                    "startDate": compare_start_date,
                    "endDate": compare_end_date or end_date,
                    "name": "compared",
                }
            )
        result = self._report(
            self._property(property_id),
            {
                "dateRanges": ranges,
                "metrics": [{"name": m} for m in metrics],
                "dimensions": [{"name": d} for d in dimensions or []] or None,
                "dimensionFilter": filter_expression(filters),
                "metricFilter": filter_expression(metric_filters),
                "orderBys": order_bys(order_by, list(metrics)),
                "limit": str(min(max(int(limit), 1), 100000)),
                "offset": str(max(int(offset), 0)) if offset else None,
                "metricAggregations": ["TOTAL"] if totals else None,
            },
        )
        if "error" in result:
            return result
        return ok(self._shape(result["result"], start_date, end_date))

    def get_overview(
        self,
        property_id: Optional[str] = None,
        start_date: str = "28daysAgo",
        end_date: str = "yesterday",
    ) -> Result:
        """The headline numbers, next to the period before."""
        before = previous_period(start_date, end_date)
        result = self._report(
            self._property(property_id),
            {
                "dateRanges": [
                    {"startDate": start_date, "endDate": end_date, "name": "current"},
                    {"startDate": before[0], "endDate": before[1], "name": "previous"},
                ],
                "metrics": [{"name": m} for m in OVERVIEW],
                "keepEmptyRows": True,
            },
        )
        if "error" in result:
            return result
        rows = {r.pop("dateRange", ""): r for r in report_rows(result["result"])}
        now, then = rows.get("current") or {}, rows.get("previous") or {}
        out = {}
        for name in OVERVIEW:
            value, old = now.get(name, 0), then.get(name, 0)
            entry = {"value": value, "previous": old}
            if old:
                entry["change_percent"] = round((value - old) / old * 100, 1)
            out[name] = entry
        return ok(
            {
                "period": f"{start_date} to {end_date}",
                "previous_period": f"{before[0]} to {before[1]}",
                "metrics": out,
                "currency": (result["result"].get("metadata") or {}).get(
                    "currencyCode"
                ),
            }
        )

    def get_top_pages(
        self,
        property_id: Optional[str] = None,
        start_date: str = "28daysAgo",
        end_date: str = "yesterday",
        landing: bool = False,
        contains: Optional[str] = None,
        limit: int = 20,
    ) -> Result:
        page = "landingPagePlusQueryString" if landing else "pagePath"
        metrics = (
            ["sessions", "activeUsers", "engagementRate", "keyEvents"]
            if landing
            else [
                "screenPageViews",
                "activeUsers",
                "userEngagementDuration",
                "keyEvents",
            ]
        )
        given = [{"field": page, "op": "contains", "value": contains}]
        return self.run_report(
            metrics,
            [page] if landing else [page, "pageTitle"],
            property_id,
            start_date,
            end_date,
            filters=given if contains else None,
            order_by=[f"-{metrics[0]}"],
            limit=limit,
        )

    def get_traffic_sources(
        self,
        property_id: Optional[str] = None,
        start_date: str = "28daysAgo",
        end_date: str = "yesterday",
        by: str = "channel",
        limit: int = 20,
    ) -> Result:
        fields = {
            "channel": "sessionDefaultChannelGroup",
            "source": "sessionSourceMedium",
            "campaign": "sessionCampaignName",
            "referrer": "pageReferrer",
        }
        if by not in fields:
            return fail(f"by must be one of {', '.join(fields)}.")
        return self.run_report(
            ["sessions", "activeUsers", "engagementRate", "keyEvents", "totalRevenue"],
            [fields[by]],
            property_id,
            start_date,
            end_date,
            order_by=["-sessions"],
            limit=limit,
            totals=True,
        )

    def get_realtime(
        self,
        property_id: Optional[str] = None,
        by: Optional[str] = None,
        metrics: Optional[List[str]] = None,
        limit: int = 20,
    ) -> Result:
        """Who is on the site now (the last 30 minutes)."""
        fields = {
            "page": "unifiedScreenName",
            "country": "country",
            "city": "city",
            "device": "deviceCategory",
            "event": "eventName",
            "minute": "minutesAgo",
        }
        chosen = fields.get(str(by), by) if by else None
        default = ["eventCount"] if chosen == "eventName" else ["activeUsers"]
        names = metrics or default
        result = self._google(
            "POST",
            f"{DATA}/{self._property(property_id)}:runRealtimeReport",
            json=clean(
                {
                    "metrics": [{"name": m} for m in names],
                    "dimensions": [{"name": chosen}] if chosen else None,
                    "orderBys": order_bys([f"-{names[0]}"], names) if chosen else None,
                    "limit": str(min(max(int(limit), 1), 10000)),
                }
            ),
            read=True,
        )
        if "error" in result:
            return result
        rows = report_rows(result["result"])
        if not chosen:
            return ok({"last_30_minutes": rows[0] if rows else {names[0]: 0}})
        return ok({"last_30_minutes": rows})

    def run_funnel(
        self,
        steps: List[Dict[str, Any]],
        property_id: Optional[str] = None,
        start_date: str = "28daysAgo",
        end_date: str = "yesterday",
        open_funnel: bool = False,
        breakdown: Optional[str] = None,
    ) -> Result:
        """How many users go from step to step. A step is an event, a page,
        or both: ``{name, event, page_contains}``."""
        built = []
        for n, step in enumerate(steps or [], 1):
            conditions = []
            if step.get("event"):
                conditions.append({"funnelEventFilter": {"eventName": step["event"]}})
            if step.get("page_contains"):
                conditions.append(
                    {
                        "funnelFieldFilter": {
                            "fieldName": "pagePath",
                            "stringFilter": {
                                "matchType": "CONTAINS",
                                "value": step["page_contains"],
                            },
                        }
                    }
                )
            if not conditions:
                return fail(f"Step {n} needs event or page_contains.")
            expression = (
                conditions[0]
                if len(conditions) == 1
                else {"andGroup": {"expressions": conditions}}
            )
            name = step.get("name") or step.get("event") or step.get("page_contains")
            built.append({"name": str(name), "filterExpression": expression})
        if len(built) < 2:
            return fail("A funnel needs at least two steps.")
        result = self._google(
            "POST",
            f"{DATA_ALPHA}/{self._property(property_id)}:runFunnelReport",
            json=clean(
                {
                    "dateRanges": [{"startDate": start_date, "endDate": end_date}],
                    "funnel": {"steps": built, "isOpenFunnel": bool(open_funnel)},
                    "funnelBreakdown": {"breakdownDimension": {"name": breakdown}}
                    if breakdown
                    else None,
                }
            ),
            read=True,
        )
        if "error" in result:
            return result
        table = result["result"].get("funnelTable") or {}
        return ok(
            {"period": f"{start_date} to {end_date}", "steps": report_rows(table)}
        )

    def get_retention(
        self,
        property_id: Optional[str] = None,
        weeks: int = 6,
    ) -> Result:
        """Of the users who first came in a week, how many return later."""
        span = min(max(int(weeks), 2), 12)
        today = date.today()
        # Whole weeks, Sunday to Saturday, as Google counts them.
        last_saturday = today - timedelta(days=(today.weekday() + 2) % 7 or 7)
        first_sunday = last_saturday - timedelta(days=7 * span - 1)
        cohorts = []
        for n in range(span):
            start = first_sunday + timedelta(days=7 * n)
            cohorts.append(
                {
                    "name": str(start),
                    "dimension": "firstSessionDate",
                    "dateRange": {
                        "startDate": str(start),
                        "endDate": str(start + timedelta(days=6)),
                    },
                }
            )
        result = self._report(
            self._property(property_id),
            {
                "dimensions": [{"name": "cohort"}, {"name": "cohortNthWeek"}],
                "metrics": [
                    {"name": "cohortActiveUsers"},
                    {
                        "name": "retention",
                        "expression": "cohortActiveUsers/cohortTotalUsers",
                    },
                ],
                "cohortSpec": {
                    "cohorts": cohorts,
                    "cohortsRange": {
                        "granularity": "WEEKLY",
                        "startOffset": 0,
                        "endOffset": span - 1,
                    },
                },
                "orderBys": order_bys(["cohort", "cohortNthWeek"], []),
            },
        )
        if "error" in result:
            return result
        rows = [
            {
                "week_of": r.get("cohort"),
                "weeks_later": int(r.get("cohortNthWeek") or 0),
                "users": r.get("cohortActiveUsers"),
                "retention_percent": round(float(r.get("retention") or 0) * 100, 1),
            }
            for r in report_rows(result["result"])
        ]
        return ok({"cohorts": rows})

    def list_fields(
        self,
        search: Optional[str] = None,
        kind: Optional[str] = None,
        property_id: Optional[str] = None,
        limit: int = 60,
    ) -> Result:
        """Dimensions and metrics a report can use, custom ones included."""
        result = self._get(f"{DATA}/{self._property(property_id)}/metadata")
        if "error" in result:
            return result
        words = str(search or "").lower().split()

        def rows(key: str) -> List[Dict[str, Any]]:
            out = []
            for item in result["result"].get(key) or []:
                text = " ".join(
                    str(item.get(k) or "")
                    for k in ("apiName", "uiName", "description", "category")
                ).lower()
                if all(w in text for w in words):
                    out.append(
                        compact(
                            {
                                "name": item.get("apiName"),
                                "title": item.get("uiName"),
                                "about": str(item.get("description") or "")[:160],
                                "custom": item.get("customDefinition") or None,
                            }
                        )
                    )
            return out[: max(int(limit), 1)]

        out = {}
        if kind in (None, "", "dimension", "dimensions"):
            out["dimensions"] = rows("dimensions")
        if kind in (None, "", "metric", "metrics"):
            out["metrics"] = rows("metrics")
        return ok(out) if out else fail("kind is dimension or metric.")

    def check_fields(
        self,
        metrics: List[str],
        dimensions: Optional[List[str]] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        """Which of these fields cannot be used together."""
        result = self._google(
            "POST",
            f"{DATA}/{self._property(property_id)}:checkCompatibility",
            json=clean(
                {
                    "metrics": [{"name": m} for m in metrics or []],
                    "dimensions": [{"name": d} for d in dimensions or []] or None,
                }
            ),
            read=True,
        )
        if "error" in result:
            return result
        asked = {*(metrics or []), *(dimensions or [])}
        clash = []
        for key, inner in (
            ("dimensionCompatibilities", "dimensionMetadata"),
            ("metricCompatibilities", "metricMetadata"),
        ):
            for row in result["result"].get(key) or []:
                name = (row.get(inner) or {}).get("apiName")
                if name in asked and row.get("compatibility") == "INCOMPATIBLE":
                    clash.append(name)
        return ok({"compatible": not clash, "incompatible": clash})

    # ── accounts and properties ──────────────────────────────────────

    def list_properties(self) -> Result:
        result = self._pages(f"{ADMIN}/accountSummaries", "accountSummaries", {})
        if "error" in result:
            return result
        rows = []
        for account in result["result"]:
            for prop in account.get("propertySummaries") or []:
                rows.append(
                    {
                        "property_id": str(prop.get("property") or "").split("/")[-1],
                        "name": prop.get("displayName"),
                        "account": account.get("displayName"),
                        "account_id": str(account.get("account") or "").split("/")[-1],
                    }
                )
        return ok({"properties": rows})

    def get_property(self, property_id: Optional[str] = None) -> Result:
        prop = self._property(property_id)
        result = self._get(f"{ADMIN}/{prop}")
        if "error" in result:
            return result
        out = lean_name(result["result"])
        keep = self._get(f"{ADMIN}/{prop}/dataRetentionSettings")
        if "error" not in keep:
            out["event_data_retention"] = keep["result"].get("eventDataRetention")
            out["user_data_retention"] = keep["result"].get("userDataRetention")
        return ok(compact(out))

    def create_property(
        self,
        account_id: str,
        name: str,
        time_zone: str,
        currency: str = "USD",
        industry: Optional[str] = None,
    ) -> Result:
        account = str(account_id).strip().removeprefix("accounts/")
        result = self._google(
            "POST",
            f"{ADMIN}/properties",
            json=clean(
                {
                    "parent": f"accounts/{account}",
                    "displayName": name,
                    "timeZone": time_zone,
                    "currencyCode": currency,
                    "industryCategory": industry.upper() if industry else None,
                }
            ),
        )
        return result if "error" in result else ok(lean_name(result["result"]))

    def _patch(self, url: str, body: Dict[str, Any]) -> Result:
        changes = clean(body)
        if not changes:
            return fail("Give at least one field to change.")
        result = self._google(
            "PATCH", url, params={"updateMask": ",".join(changes)}, json=changes
        )
        return result if "error" in result else ok(lean_name(result["result"]))

    def update_property(
        self,
        property_id: str,
        name: Optional[str] = None,
        time_zone: Optional[str] = None,
        currency: Optional[str] = None,
        industry: Optional[str] = None,
    ) -> Result:
        return self._patch(
            f"{ADMIN}/{self._property(property_id)}",
            {
                "displayName": name,
                "timeZone": time_zone,
                "currencyCode": currency,
                "industryCategory": industry.upper() if industry else None,
            },
        )

    def delete_property(self, property_id: str) -> Result:
        """Moves it to the trash, where it stays 35 days."""
        if not str(property_id or "").strip():
            return fail("property_id is required.")
        prop = self._property(property_id)
        result = self._google("DELETE", f"{ADMIN}/{prop}")
        if "error" in result:
            return result
        return ok(
            {
                "in_trash": property_id,
                "deleted_for_good_at": result["result"].get("expireTime"),
            }
        )

    def set_retention(self, months: int, property_id: Optional[str] = None) -> Result:
        names = {
            2: "TWO_MONTHS",
            14: "FOURTEEN_MONTHS",
            26: "TWENTY_SIX_MONTHS",
            38: "THIRTY_EIGHT_MONTHS",
            50: "FIFTY_MONTHS",
        }
        if int(months) not in names:
            return fail("months is 2 or 14 (26, 38 and 50 need Analytics 360).")
        return self._patch(
            f"{ADMIN}/{self._property(property_id)}/dataRetentionSettings",
            {"eventDataRetention": names[int(months)]},
        )

    def list_changes(
        self,
        property_id: Optional[str] = None,
        since: Optional[str] = None,
        limit: int = 50,
    ) -> Result:
        """Who changed what in the property's setup."""
        prop = self._property(property_id)
        found = self._get(f"{ADMIN}/{prop}")
        if "error" in found:
            return found
        account = found["result"].get("account")
        after = f"{since}T00:00:00Z" if since and "T" not in since else since
        result = self._google(
            "POST",
            f"{ADMIN}/{account}:searchChangeHistoryEvents",
            json=clean(
                {
                    "property": prop,
                    "earliestChangeTime": after,
                    "pageSize": min(max(int(limit), 1), 200),
                }
            ),
            read=True,
        )
        if "error" in result:
            return result
        rows = [
            compact(
                {
                    "at": e.get("changeTime"),
                    "by": e.get("userActorEmail") or e.get("actorType"),
                    "changes": [
                        f"{c.get('action')} {c.get('resource')}"
                        for c in e.get("changes") or []
                    ],
                }
            )
            for e in result["result"].get("changeHistoryEvents") or []
        ]
        return ok({"events": rows})

    # ── data streams ─────────────────────────────────────────────────

    @staticmethod
    def _lean_stream(stream: Dict[str, Any]) -> Dict[str, Any]:
        web = stream.get("webStreamData") or {}
        android = stream.get("androidAppStreamData") or {}
        ios = stream.get("iosAppStreamData") or {}
        return compact(
            {
                "stream_id": str(stream.get("name") or "").split("/")[-1],
                "name": stream.get("displayName"),
                "type": stream.get("type"),
                "url": web.get("defaultUri"),
                "measurement_id": web.get("measurementId"),
                "app": android.get("packageName") or ios.get("bundleId"),
            }
        )

    def list_streams(self, property_id: Optional[str] = None) -> Result:
        prop = self._property(property_id)
        result = self._pages(f"{ADMIN}/{prop}/dataStreams", "dataStreams", {})
        if "error" in result:
            return result
        return ok({"streams": [self._lean_stream(s) for s in result["result"]]})

    def create_web_stream(
        self, name: str, url: str, property_id: Optional[str] = None
    ) -> Result:
        prop = self._property(property_id)
        result = self._google(
            "POST",
            f"{ADMIN}/{prop}/dataStreams",
            json={
                "type": "WEB_DATA_STREAM",
                "displayName": name,
                "webStreamData": {
                    "defaultUri": url if "://" in url else f"https://{url}"
                },
            },
        )
        return result if "error" in result else ok(self._lean_stream(result["result"]))

    def _stream(self, prop: str, stream_id: Optional[str]) -> str:
        """Path of a stream by id or G- number, or the only web stream."""
        text = str(stream_id or "").strip().rsplit("/", 1)[-1]
        if text.isdigit():
            return f"{prop}/dataStreams/{text}"
        found = self.list_streams(prop)
        if "error" in found:
            raise ValueError(found["error"])
        rows = found["result"]["streams"]
        if text:
            rows = [r for r in rows if text == r.get("measurement_id")]
        else:
            rows = [r for r in rows if r.get("measurement_id")]
        if len(rows) == 1:
            return f"{prop}/dataStreams/{rows[0]['stream_id']}"
        if not rows:
            raise ValueError(
                f"No web stream {text} in this property.".replace("  ", " ")
            )
        names = ", ".join(f"{r.get('name')} ({r['stream_id']})" for r in rows)
        raise ValueError(f"Choose the stream with stream_id: {names}")

    def update_stream(
        self, stream_id: str, name: str, property_id: Optional[str] = None
    ) -> Result:
        path = self._stream(self._property(property_id), stream_id)
        return self._patch(f"{ADMIN}/{path}", {"displayName": name})

    def delete_stream(
        self, stream_id: str, property_id: Optional[str] = None
    ) -> Result:
        if not str(stream_id or "").strip():
            return fail("stream_id is required.")
        path = self._stream(self._property(property_id), stream_id)
        result = self._google("DELETE", f"{ADMIN}/{path}")
        return result if "error" in result else ok({"deleted": stream_id})

    def get_tag(
        self, stream_id: Optional[str] = None, property_id: Optional[str] = None
    ) -> Result:
        """The snippet that goes in the head of every page."""
        path = self._stream(self._property(property_id), stream_id)
        result = self._get(f"{ADMIN_ALPHA}/{path}/globalSiteTag")
        if "error" in result:
            return result
        return ok({"snippet": result["result"].get("snippet")})

    def get_measurement(
        self, stream_id: Optional[str] = None, property_id: Optional[str] = None
    ) -> Result:
        path = self._stream(self._property(property_id), stream_id)
        result = self._get(f"{ADMIN_ALPHA}/{path}/enhancedMeasurementSettings")
        if "error" in result:
            return result
        body = dict(result["result"])
        body.pop("name", None)
        return ok(body)

    def set_measurement(
        self,
        settings: Dict[str, Any],
        stream_id: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        """What the tag records by itself: scrolls, outbound clicks, site
        search, video, downloads, forms."""
        names = {
            "enabled": "streamEnabled",
            "scrolls": "scrollsEnabled",
            "outbound_clicks": "outboundClicksEnabled",
            "site_search": "siteSearchEnabled",
            "video": "videoEngagementEnabled",
            "downloads": "fileDownloadsEnabled",
            "forms": "formInteractionsEnabled",
            "page_changes": "pageChangesEnabled",
            "search_parameters": "searchQueryParameter",
        }
        unknown = [k for k in settings or {} if k not in names]
        if unknown:
            return fail(f"Unknown setting {unknown[0]}. Use: {', '.join(names)}.")
        path = self._stream(self._property(property_id), stream_id)
        return self._patch(
            f"{ADMIN_ALPHA}/{path}/enhancedMeasurementSettings",
            {names[k]: v for k, v in (settings or {}).items()},
        )

    # ── key events ───────────────────────────────────────────────────

    def list_key_events(self, property_id: Optional[str] = None) -> Result:
        prop = self._property(property_id)
        result = self._pages(f"{ADMIN}/{prop}/keyEvents", "keyEvents", {})
        if "error" in result:
            return result
        return ok({"key_events": [lean_name(e) for e in result["result"]]})

    @staticmethod
    def _default_value(
        value: Optional[float], currency: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        if value is None:
            return None
        return {"numericValue": float(value), "currencyCode": currency or "USD"}

    @staticmethod
    def _counting(once_per_session: Optional[bool]) -> Optional[str]:
        if once_per_session is None:
            return None
        return "ONCE_PER_SESSION" if once_per_session else "ONCE_PER_EVENT"

    def create_key_event(
        self,
        event: str,
        once_per_session: bool = False,
        default_value: Optional[float] = None,
        currency: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        result = self._google(
            "POST",
            f"{ADMIN}/{self._property(property_id)}/keyEvents",
            json=clean(
                {
                    "eventName": event,
                    "countingMethod": self._counting(bool(once_per_session)),
                    "defaultValue": self._default_value(default_value, currency),
                }
            ),
        )
        return result if "error" in result else ok(lean_name(result["result"]))

    def _key_event(self, prop: str, event: str) -> str:
        """Path of a key event by its event name or id."""
        if not str(event or "").strip():
            raise ValueError("Name the event.")
        found = self.list_key_events(prop)
        if "error" in found:
            raise ValueError(found["error"])
        for row in found["result"]["key_events"]:
            if event in (row.get("eventName"), row.get("id")):
                return f"{prop}/keyEvents/{row['id']}"
        raise ValueError(f"{event} is not a key event of this property.")

    def update_key_event(
        self,
        event: str,
        once_per_session: Optional[bool] = None,
        default_value: Optional[float] = None,
        currency: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        path = self._key_event(self._property(property_id), event)
        return self._patch(
            f"{ADMIN}/{path}",
            {
                "countingMethod": self._counting(once_per_session),
                "defaultValue": self._default_value(default_value, currency),
            },
        )

    def delete_key_event(self, event: str, property_id: Optional[str] = None) -> Result:
        path = self._key_event(self._property(property_id), event)
        result = self._google("DELETE", f"{ADMIN}/{path}")
        return result if "error" in result else ok({"deleted": event})

    # ── custom dimensions and metrics ────────────────────────────────

    def _definitions(self, prop: str, kind: str) -> Result:
        result = self._pages(f"{ADMIN}/{prop}/{kind}", kind, {})
        if "error" in result:
            return result
        return ok([lean_name(d) for d in result["result"]])

    def list_custom_dimensions(self, property_id: Optional[str] = None) -> Result:
        found = self._definitions(self._property(property_id), "customDimensions")
        return found if "error" in found else ok({"custom_dimensions": found["result"]})

    def create_custom_dimension(
        self,
        parameter: str,
        name: str,
        scope: str = "EVENT",
        description: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        result = self._google(
            "POST",
            f"{ADMIN}/{self._property(property_id)}/customDimensions",
            json=clean(
                {
                    "parameterName": parameter,
                    "displayName": name,
                    "scope": scope.upper(),
                    "description": description,
                }
            ),
        )
        return result if "error" in result else ok(lean_name(result["result"]))

    def _definition(self, prop: str, kind: str, wanted: str) -> str:
        found = self._definitions(prop, kind)
        if "error" in found:
            raise ValueError(found["error"])
        for row in found["result"]:
            if wanted and wanted in (
                row.get("id"),
                row.get("parameterName"),
                row.get("displayName"),
            ):
                return f"{prop}/{kind}/{row['id']}"
        raise ValueError(f"This property has no custom definition named {wanted}.")

    def update_custom_dimension(
        self,
        dimension: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        prop = self._property(property_id)
        path = self._definition(prop, "customDimensions", dimension)
        return self._patch(
            f"{ADMIN}/{path}", {"displayName": name, "description": description}
        )

    def archive_custom_dimension(
        self, dimension: str, property_id: Optional[str] = None
    ) -> Result:
        prop = self._property(property_id)
        path = self._definition(prop, "customDimensions", dimension)
        result = self._google("POST", f"{ADMIN}/{path}:archive", json={})
        return result if "error" in result else ok({"archived": dimension})

    def list_custom_metrics(self, property_id: Optional[str] = None) -> Result:
        found = self._definitions(self._property(property_id), "customMetrics")
        return found if "error" in found else ok({"custom_metrics": found["result"]})

    def create_custom_metric(
        self,
        parameter: str,
        name: str,
        unit: str = "STANDARD",
        description: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        measure = unit.upper()
        result = self._google(
            "POST",
            f"{ADMIN}/{self._property(property_id)}/customMetrics",
            json=clean(
                {
                    "parameterName": parameter,
                    "displayName": name,
                    "scope": "EVENT",
                    "measurementUnit": measure,
                    "description": description,
                    # Google requires a restriction on money metrics.
                    "restrictedMetricType": ["REVENUE_DATA"]
                    if measure == "CURRENCY"
                    else None,
                }
            ),
        )
        return result if "error" in result else ok(lean_name(result["result"]))

    def archive_custom_metric(
        self, metric: str, property_id: Optional[str] = None
    ) -> Result:
        prop = self._property(property_id)
        path = self._definition(prop, "customMetrics", metric)
        result = self._google("POST", f"{ADMIN}/{path}:archive", json={})
        return result if "error" in result else ok({"archived": metric})

    # ── audiences ────────────────────────────────────────────────────

    def list_audiences(self, property_id: Optional[str] = None) -> Result:
        prop = self._property(property_id)
        result = self._pages(f"{ADMIN_ALPHA}/{prop}/audiences", "audiences", {})
        if "error" in result:
            return result
        rows = [
            compact(
                {
                    "audience_id": str(a.get("name") or "").split("/")[-1],
                    "name": a.get("displayName"),
                    "description": a.get("description"),
                    "days": a.get("membershipDurationDays"),
                }
            )
            for a in result["result"]
        ]
        return ok({"audiences": rows})

    def create_audience(
        self,
        name: str,
        description: str,
        events: Optional[List[str]] = None,
        page_contains: Optional[str] = None,
        country: Optional[str] = None,
        days: int = 30,
        property_id: Optional[str] = None,
    ) -> Result:
        """Users who did all of what is given: each event, a visit to a page,
        being in a country."""
        filters: List[Dict[str, Any]] = [
            {"eventFilter": {"eventName": e}} for e in events or []
        ]
        for field, match, value in (
            ("pagePath", "CONTAINS", page_contains),
            ("country", "EXACT", country),
        ):
            if value:
                filters.append(
                    {
                        "dimensionOrMetricFilter": {
                            "fieldName": field,
                            "atAnyPointInTime": True,
                            "stringFilter": {"matchType": match, "value": value},
                        }
                    }
                )
        if not filters:
            return fail("Give events, page_contains or country.")
        expression = {
            "andGroup": {
                "filterExpressions": [
                    {"orGroup": {"filterExpressions": [f]}} for f in filters
                ]
            }
        }
        result = self._google(
            "POST",
            f"{ADMIN_ALPHA}/{self._property(property_id)}/audiences",
            json={
                "displayName": name,
                "description": description,
                "membershipDurationDays": min(max(int(days), 1), 540),
                "filterClauses": [
                    {
                        "clauseType": "INCLUDE",
                        "simpleFilter": {
                            "scope": "AUDIENCE_FILTER_SCOPE_ACROSS_ALL_SESSIONS",
                            "filterExpression": expression,
                        },
                    }
                ],
            },
        )
        if "error" in result:
            return result
        out = {
            "audience_id": str(result["result"].get("name") or "").split("/")[-1],
            "name": name,
            "note": "It fills from now on; Google needs a day or two.",
        }
        return ok(out)

    def archive_audience(
        self, audience_id: str, property_id: Optional[str] = None
    ) -> Result:
        prop = self._property(property_id)
        number = str(audience_id).rsplit("/", 1)[-1]
        result = self._google(
            "POST", f"{ADMIN_ALPHA}/{prop}/audiences/{number}:archive", json={}
        )
        return result if "error" in result else ok({"archived": audience_id})

    # ── Google Ads links ─────────────────────────────────────────────

    def list_ads_links(self, property_id: Optional[str] = None) -> Result:
        prop = self._property(property_id)
        result = self._pages(f"{ADMIN}/{prop}/googleAdsLinks", "googleAdsLinks", {})
        if "error" in result:
            return result
        return ok({"links": [lean_name(link) for link in result["result"]]})

    def create_ads_link(
        self, customer_id: str, property_id: Optional[str] = None
    ) -> Result:
        result = self._google(
            "POST",
            f"{ADMIN}/{self._property(property_id)}/googleAdsLinks",
            json={"customerId": re.sub(r"\D", "", str(customer_id))},
        )
        return result if "error" in result else ok(lean_name(result["result"]))

    def delete_ads_link(
        self, link_id: str, property_id: Optional[str] = None
    ) -> Result:
        prop = self._property(property_id)
        number = str(link_id).rsplit("/", 1)[-1]
        result = self._google("DELETE", f"{ADMIN}/{prop}/googleAdsLinks/{number}")
        return result if "error" in result else ok({"deleted": link_id})

    # ── sending events from outside the website ──────────────────────

    def list_secrets(
        self, stream_id: Optional[str] = None, property_id: Optional[str] = None
    ) -> Result:
        path = self._stream(self._property(property_id), stream_id)
        result = self._pages(
            f"{ADMIN}/{path}/measurementProtocolSecrets",
            "measurementProtocolSecrets",
            {},
        )
        if "error" in result:
            return result
        return ok({"secrets": [lean_name(s) for s in result["result"]]})

    def create_secret(
        self,
        name: str,
        stream_id: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        path = self._stream(self._property(property_id), stream_id)
        result = self._google(
            "POST",
            f"{ADMIN}/{path}/measurementProtocolSecrets",
            json={"displayName": name},
        )
        return result if "error" in result else ok(lean_name(result["result"]))

    def delete_secret(
        self,
        secret_id: str,
        stream_id: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        path = self._stream(self._property(property_id), stream_id)
        number = str(secret_id).rsplit("/", 1)[-1]
        result = self._google(
            "DELETE", f"{ADMIN}/{path}/measurementProtocolSecrets/{number}"
        )
        return result if "error" in result else ok({"deleted": secret_id})

    def send_event(
        self,
        event: str,
        parameters: Optional[Dict[str, Any]] = None,
        client_id: Optional[str] = None,
        user_id: Optional[str] = None,
        test: bool = False,
        stream_id: Optional[str] = None,
        property_id: Optional[str] = None,
    ) -> Result:
        """Record something that did not happen on the website. ``test`` only
        checks it. The stream's first secret signs it."""
        prop = self._property(property_id)
        path = self._stream(prop, stream_id)
        streams = self.list_streams(prop)
        if "error" in streams:
            return streams
        number = path.rsplit("/", 1)[-1]
        stream = next(
            s for s in streams["result"]["streams"] if s["stream_id"] == number
        )
        if not stream.get("measurement_id"):
            return fail("Events can be sent to a web stream only.")
        secrets = self.list_secrets(number, prop)
        if "error" in secrets:
            return secrets
        if not secrets["result"]["secrets"]:
            return fail(
                "This stream has no secret for outside events yet. Create one with "
                "create_google_analytics_secret."
            )
        body = clean(
            {
                "client_id": client_id or f"craftbot.{int(time.time())}",
                "user_id": user_id,
                "events": [{"name": event, "params": parameters or {}}],
            }
        )
        try:
            response = httpx.request(
                "POST",
                COLLECT_CHECK if test else COLLECT,
                params={
                    "measurement_id": stream["measurement_id"],
                    "api_secret": secrets["result"]["secrets"][0]["secretValue"],
                },
                json=body,
                timeout=30.0,
            )
        except httpx.HTTPError as e:
            return fail(f"Could not reach Google: {e}")
        if response.status_code >= 400:
            return fail(f"Google returned HTTP {response.status_code}.")
        if not test:
            return ok({"sent": event, "to": stream["measurement_id"]})
        messages = [
            m.get("description")
            for m in response.json().get("validationMessages") or []
        ]
        return ok({"valid": not messages, "problems": messages})
