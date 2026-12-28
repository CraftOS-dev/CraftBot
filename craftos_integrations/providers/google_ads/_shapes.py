"""Queries, money, texts and answers of the Google Ads integration.

Everything here is pure. Google Ads speaks GAQL (its own query language),
counts money in millionths, and answers with nested camelCase rows; the
agent sees amounts in the account's currency and short flat rows.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

STATUSES = {"enabled": "ENABLED", "paused": "PAUSED"}
MATCH = {"exact": "EXACT", "phrase": "PHRASE", "broad": "BROAD"}
DAYS = (
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
)
_QUARTERS = {0: "ZERO", 15: "FIFTEEN", 30: "THIRTY", 45: "FORTY_FIVE"}

METRICS = (
    "metrics.impressions",
    "metrics.clicks",
    "metrics.cost_micros",
    "metrics.conversions",
    "metrics.conversions_value",
)

# What a ``ref`` starts with, and the operation that changes such a thing.
OPERATIONS = {
    "campaigns": "campaignOperation",
    "campaignBudgets": "campaignBudgetOperation",
    "adGroups": "adGroupOperation",
    "adGroupAds": "adGroupAdOperation",
    "adGroupCriteria": "adGroupCriterionOperation",
    "campaignCriteria": "campaignCriterionOperation",
    "campaignAssets": "campaignAssetOperation",
    "customerAssets": "customerAssetOperation",
    "adGroupAssets": "adGroupAssetOperation",
    "sharedSets": "sharedSetOperation",
    "sharedCriteria": "sharedCriterionOperation",
    "campaignSharedSets": "campaignSharedSetOperation",
    "conversionActions": "conversionActionOperation",
}
CAN_PAUSE = (
    "campaigns",
    "adGroups",
    "adGroupAds",
    "adGroupCriteria",
    "campaignAssets",
    "customerAssets",
    "adGroupAssets",
)


def listed(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def choice(value: Any, words: Dict[str, str], what: str) -> str:
    text = str(value or "").strip().lower().replace(" ", "_").replace("-", "_")
    if text not in words:
        raise ValueError(f"{what} is one of: {', '.join(words)}.")
    return words[text]


# ── money and numbers ───────────────────────────────────────────────────


def micros(amount: Any) -> str:
    """12.5 as "12500000", cut to cents, which every currency accepts or
    refuses by itself."""
    try:
        value = float(amount)
    except (TypeError, ValueError):
        raise ValueError(f"'{amount}' is not an amount.") from None
    if value < 0:
        raise ValueError("An amount cannot be negative.")
    return str(int(round(value * 100)) * 10_000)


def money(value: Any) -> Optional[float]:
    return None if value in (None, "") else round(float(value) / 1_000_000, 2)


def numbers(metrics: Dict[str, Any]) -> Dict[str, Any]:
    """The usual figures, worked out from the basic counts."""
    shown = int(metrics.get("impressions") or 0)
    clicks = int(metrics.get("clicks") or 0)
    cost = float(metrics.get("costMicros") or 0) / 1_000_000
    won = float(metrics.get("conversions") or 0)
    value = float(metrics.get("conversionsValue") or 0)
    out: Dict[str, Any] = {
        "cost": round(cost, 2),
        "impressions": shown,
        "clicks": clicks,
        "ctr_percent": round(100 * clicks / shown, 2) if shown else 0,
        "average_cpc": round(cost / clicks, 2) if clicks else None,
        "conversions": round(won, 2),
        "cost_per_conversion": round(cost / won, 2) if won else None,
        "conversion_rate_percent": round(100 * won / clicks, 2) if clicks else None,
    }
    if value:
        out["conversion_value"] = round(value, 2)
        out["roas"] = round(value / cost, 2) if cost else None
    return out


def total(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Metrics of several rows added up."""
    keys = ("impressions", "clicks", "costMicros", "conversions", "conversionsValue")
    out = {k: 0.0 for k in keys}
    for row in rows:
        for key in keys:
            out[key] += float((row.get("metrics") or {}).get(key) or 0)
    return out


def change(now: Dict[str, Any], then: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for key in ("cost", "clicks", "impressions", "conversions", "conversion_value"):
        old = then.get(key) or 0
        if old:
            new = now.get(key) or 0
            out[f"{key}_percent"] = round(100 * (new - old) / old, 1)
    return out


# ── dates ───────────────────────────────────────────────────────────────


def day(value: Any, default: date) -> date:
    """``2026-12-01``, ``today``, ``yesterday`` or ``30daysAgo``."""
    text = str(value or "").strip()
    if not text:
        return default
    ago = re.fullmatch(r"(\d+)\s*daysAgo", text, re.IGNORECASE)
    if ago:
        return date.today() - timedelta(days=int(ago[1]))
    if text.lower() in ("today", "yesterday"):
        return date.today() - timedelta(days=int(text.lower() == "yesterday"))
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(
            f"'{value}' is not a date. Use YYYY-MM-DD, yesterday or 30daysAgo."
        ) from None


def period(start: Any, end: Any, days: int = 30) -> Tuple[date, date]:
    last = day(end, date.today() - timedelta(days=1))
    first = day(start, last - timedelta(days=days - 1))
    if first > last:
        raise ValueError("The start date is after the end date.")
    return first, last


def before(first: date, last: date) -> Tuple[date, date]:
    length = last - first
    return first - length - timedelta(days=1), first - timedelta(days=1)


def moment(value: Any, end: bool = False) -> Optional[str]:
    """A campaign's first or last moment, in the account's own time zone."""
    if not value:
        return None
    text = str(value).strip().replace("T", " ")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return f"{text} {'23:59:59' if end else '00:00:00'}"
    try:
        return datetime.fromisoformat(text).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise ValueError(f"'{value}' is not a date.") from None


# ── GAQL ────────────────────────────────────────────────────────────────


def quoted(text: Any) -> str:
    return "'" + str(text).replace("\\", "\\\\").replace("'", "\\'") + "'"


def holding(text: Any) -> str:
    """A LIKE pattern for "contains"; its signs are taken literally."""
    safe = re.sub(r"([\[\]%_])", r"[\1]", str(text))
    return quoted(f"%{safe}%")


def between(first: date, last: date) -> str:
    return f"segments.date BETWEEN '{first}' AND '{last}'"


def gaql(
    fields: Iterable[str],
    source: str,
    where: Iterable[Optional[str]] = (),
    order: Optional[str] = None,
    limit: Optional[int] = None,
) -> str:
    query = f"SELECT {', '.join(dict.fromkeys(fields))} FROM {source}"
    kept = [w for w in where if w]
    if kept:
        query += f" WHERE {' AND '.join(kept)}"
    if order:
        query += f" ORDER BY {order}"
    if limit:
        query += f" LIMIT {int(limit)}"
    return query


def snake(name: str) -> str:
    return re.sub(r"(?<!^)([A-Z])", r"_\1", name).lower()


def flat(row: Any, path: str = "") -> Dict[str, Any]:
    """A nested row as ``campaign.name: ...``. Millionths become amounts and
    rates become percentages; ``resource_name`` repeats the ids, so it goes."""
    out: Dict[str, Any] = {}
    for key, value in row.items():
        name = f"{path}{snake(key)}"
        if isinstance(value, dict):
            out.update(flat(value, f"{name}."))
        elif name.endswith("_micros"):
            out[name[: -len("_micros")]] = money(value)
        elif name in ("metrics.average_cpc", "metrics.average_cost"):
            out[name] = money(value)
        elif name in ("metrics.ctr", "metrics.conversions_from_interactions_rate"):
            out[f"{name}_percent"] = round(100 * float(value), 2)
        elif key != "resourceName":
            out[name] = value
    return out


def ref_of(resource_name: Any) -> str:
    """``customers/1/adGroupAds/2~3`` without the account."""
    return re.sub(r"^customers/\d+/", "", str(resource_name or ""))


def number_id(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


def dashed(customer_id: Any) -> str:
    text = str(customer_id)
    return f"{text[:3]}-{text[3:6]}-{text[6:]}" if len(text) == 10 else text


# ── keywords and ads ────────────────────────────────────────────────────


def keyword(item: Any, match: Optional[str] = None) -> Dict[str, str]:
    """``[exact]``, ``"phrase"`` or ``broad``, as in Google Ads itself."""
    if isinstance(item, dict):
        text, match = item.get("text"), item.get("match") or match
    else:
        text = item
    text = str(text or "").strip()
    for start, end, kind in (("[", "]", "exact"), ('"', '"', "phrase")):
        if len(text) > 2 and text[0] == start and text[-1] == end:
            text, match = text[1:-1].strip(), kind
    if not text:
        raise ValueError("A keyword is empty.")
    if len(text) > 80 or len(text.split()) > 10:
        raise ValueError(
            f"'{text[:40]}...' is too long: at most 10 words and 80 characters."
        )
    return {"text": text, "matchType": choice(match or "broad", MATCH, "match")}


def shown_keyword(info: Dict[str, Any]) -> str:
    text = info.get("text") or ""
    return {"EXACT": f"[{text}]", "PHRASE": f'"{text}"'}.get(
        str(info.get("matchType")), text
    )


def width(text: str) -> int:
    """Google counts wide letters (Japanese, Chinese, Korean) twice."""
    return sum(2 if ord(c) > 0x10FF else 1 for c in text)


def ad_texts(
    items: Any, what: str, least: int, most: int, limit: int
) -> List[Dict[str, Any]]:
    """Headlines or descriptions, checked against Google's limits."""
    out, long = [], []
    for item in listed(items):
        text = item.get("text") if isinstance(item, dict) else item
        pin = item.get("pin") if isinstance(item, dict) else None
        text = str(text or "").strip()
        if not text:
            continue
        if "{" not in text and width(text) > limit:
            long.append(f"'{text}' ({width(text)})")
        asset: Dict[str, Any] = {"text": text}
        if pin:
            asset["pinnedField"] = f"{what.upper()}_{int(pin)}"
        out.append(asset)
    if long:
        raise ValueError(
            f"A {what} has at most {limit} characters. Too long: {', '.join(long)}."
        )
    if len({a["text"].lower() for a in out}) < len(out):
        raise ValueError(f"Every {what} must be different.")
    if not least <= len(out) <= most:
        raise ValueError(f"An ad needs {least} to {most} {what}s, not {len(out)}.")
    return out


def search_ad(
    headlines: Any, descriptions: Any, path1: Optional[str], path2: Optional[str]
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "headlines": ad_texts(headlines, "headline", 3, 15, 30),
        "descriptions": ad_texts(descriptions, "description", 2, 4, 90),
    }
    for name, value in (("path1", path1), ("path2", path2)):
        if value:
            if width(str(value)) > 15:
                raise ValueError(f"{name} has at most 15 characters.")
            out[name] = str(value)
    if path2 and not path1:
        raise ValueError("path2 needs path1.")
    return out


def web_address(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError("Give the page the ad leads to.")
    return text if "://" in text else f"https://{text}"


# ── bidding and schedule ────────────────────────────────────────────────

BIDDING = {
    "maximize_clicks": "targetSpend",
    "maximize_conversions": "maximizeConversions",
    "maximize_value": "maximizeConversionValue",
    "manual_cpc": "manualCpc",
    "impression_share": "targetImpressionShare",
}
_PLACES = {
    "anywhere": "ANYWHERE_ON_PAGE",
    "top": "TOP_OF_PAGE",
    "first": "ABSOLUTE_TOP_OF_PAGE",
}


def bidding(
    strategy: str,
    max_cpc: Any = None,
    target_cpa: Any = None,
    target_roas: Any = None,
    share_percent: Any = None,
    place: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str]]:
    """The campaign's bid strategy, and the fields an update has to name. A
    strategy without options is still set by naming one of its fields."""
    key = choice(strategy, BIDDING, "bidding")
    if target_cpa is not None and key != "maximizeConversions":
        raise ValueError("target_cpa goes with maximize_conversions.")
    if target_roas is not None and key != "maximizeConversionValue":
        raise ValueError("target_roas goes with maximize_value.")
    if key == "targetSpend":
        body = {"cpcBidCeilingMicros": micros(max_cpc)} if max_cpc else {}
        return {key: body}, [f"{key}.cpcBidCeilingMicros"]
    if key == "maximizeConversions":
        body = {"targetCpaMicros": micros(target_cpa)} if target_cpa else {}
        return {key: body}, [f"{key}.targetCpaMicros"]
    if key == "maximizeConversionValue":
        body = {"targetRoas": float(target_roas)} if target_roas else {}
        return {key: body}, [f"{key}.targetRoas"]
    if key == "manualCpc":
        return {key: {"enhancedCpcEnabled": False}}, [f"{key}.enhancedCpcEnabled"]
    if not max_cpc or not share_percent:
        raise ValueError("impression_share needs share_percent and max_cpc.")
    body = {
        "location": choice(place or "anywhere", _PLACES, "place"),
        "locationFractionMicros": str(int(float(share_percent) * 10_000)),
        "cpcBidCeilingMicros": micros(max_cpc),
    }
    return {key: body}, [f"{key}.{k}" for k in body]


def schedule(items: Any) -> List[Dict[str, Any]]:
    """``{"days": ["monday"], "from": "9:00", "to": "17:30"}`` per weekday."""

    def clock(value: Any, name: str) -> Tuple[int, str]:
        found = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?", str(value or "").strip())
        hour, minute = (int(found[1]), int(found[2] or 0)) if found else (99, 0)
        if hour > 24 or minute not in _QUARTERS or (hour == 24 and minute):
            raise ValueError(f"{name} is a time such as 9:00 or 17:30, by quarters.")
        return hour, _QUARTERS[minute]

    out = []
    for item in listed(items):
        first, first_minute = clock(item.get("from", "0:00"), "from")
        last, last_minute = clock(item.get("to", "24:00"), "to")
        for name in listed(item.get("days")) or DAYS:
            full = [d for d in DAYS if d.startswith(str(name).strip().upper()[:3])]
            if len(str(name).strip()) < 3 or not full:
                raise ValueError(f"'{name}' is not a weekday.")
            out.append(
                {
                    "dayOfWeek": full[0],
                    "startHour": first,
                    "startMinute": first_minute,
                    "endHour": last,
                    "endMinute": last_minute,
                }
            )
    return out


# ── errors ──────────────────────────────────────────────────────────────


def failures(body: Any) -> List[Dict[str, Any]]:
    """The GoogleAdsError objects inside Google's standard error."""
    if isinstance(body, list):
        body = body[0] if body else {}
    error = body.get("error", body) if isinstance(body, dict) else {}
    return [
        e
        for detail in (error.get("details") or [] if isinstance(error, dict) else [])
        if isinstance(detail, dict)
        for e in detail.get("errors") or []
        if isinstance(e, dict)
    ]


def error_codes(body: Any) -> List[str]:
    return [str(v) for e in failures(body) for v in (e.get("errorCode") or {}).values()]


def error_text(error: Dict[str, Any]) -> str:
    """The message, and what it is about when the message does not say."""
    text = str(error.get("message") or "").strip()
    trigger = (error.get("trigger") or {}).get("stringValue")
    topics = (error.get("details") or {}).get("policyFindingDetails") or {}
    named = [str(t.get("topic")) for t in topics.get("policyTopicEntries") or [] if t]
    if trigger and str(trigger) not in text:
        text = f"{text.rstrip('.')}: {trigger}"
    if named:
        text = f"{text.rstrip('.')} (policy: {', '.join(named)})"
    return text


def error_index(error: Dict[str, Any]) -> int:
    """Which operation of the request an error belongs to."""
    for part in (error.get("location") or {}).get("fieldPathElements") or []:
        if part.get("index") is not None:
            return int(part["index"])
    return 0
