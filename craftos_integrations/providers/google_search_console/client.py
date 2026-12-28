"""Google Search Console client: search performance, indexing and sitemaps.

Two Google APIs: Search Console answers questions and manages properties, and
Site Verification proves that the user owns a site.

``site`` may be a property as Search Console names it (``sc-domain:acme.com``,
``https://acme.com/``), or just ``acme.com``. Without one, the account's only
property is used.
"""

from __future__ import annotations

import csv
import gzip
import io
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from .._google_api import GoogleApi, clean, compact, fail, ok
from .._google_common import GoogleApiClientMixin, GoogleCredential

logger = get_logger(__name__)

API = "https://searchconsole.googleapis.com"
SITES = f"{API}/webmasters/v3/sites"
INSPECT = f"{API}/v1/urlInspection/index:inspect"
VERIFY = "https://www.googleapis.com/siteVerification/v1"

_BATCH = 25_000  # rows per request, the API's most
_DAILY_ROWS = 50_000  # rows Google keeps per day and search type
_SETTLE = 3  # days until Google's numbers are final
_INSPECTORS = 6  # inspections at a time
_SITEMAP_BYTES = 50_000_000  # the size limit of the sitemap standard
_SITEMAP_FILES = 50
_SITEMAP_SECONDS = 60.0  # for all the files of one site

_SURFACES = {
    "web": "web",
    "image": "image",
    "video": "video",
    "news": "news",
    "discover": "discover",
    "google_news": "googleNews",
    "lens": "webMultimodal",
}
_NO_POSITION = {"discover", "googleNews"}
_DIMENSIONS = {
    "query": "query",
    "page": "page",
    "country": "country",
    "device": "device",
    "date": "date",
    "hour": "hour",
    "appearance": "searchAppearance",
    "branded": "brandedClassification",
}
_OPERATORS = {
    "equals": "equals",
    "not_equals": "notEquals",
    "contains": "contains",
    "not_contains": "notContains",
    "regex": "includingRegex",
    "not_regex": "excludingRegex",
}
_VERIFY_METHODS = {
    "meta": "META",
    "file": "FILE",
    "dns": "DNS_TXT",
    "cname": "DNS_CNAME",
    "analytics": "ANALYTICS",
    "tag_manager": "TAG_MANAGER",
}

GOOGLE_SEARCH_CONSOLE = IntegrationSpec(
    name="google_search_console",
    platform_id="google_search_console",
    cred_class=GoogleCredential,
    cred_file="google_search_console.json",
)


# ── helpers ─────────────────────────────────────────────────────────────


def listed(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def choice(value: Any, words: Dict[str, str], what: str) -> str:
    text = str(value or "").strip()
    if text.lower() in words:
        return words[text.lower()]
    if text in words.values():
        return text
    raise ValueError(f"Unknown {what} '{value}'. Use one of: {', '.join(words)}.")


def today() -> date:
    """Google counts days in Pacific time."""
    return (datetime.now(timezone.utc) - timedelta(hours=8)).date()


def day(value: Any, default: date) -> date:
    """``2026-12-01``, ``today``, ``yesterday`` or ``28daysAgo``."""
    text = str(value or "").strip()
    if not text:
        return default
    ago = re.fullmatch(r"(\d+)\s*daysAgo", text, re.IGNORECASE)
    if ago:
        return today() - timedelta(days=int(ago[1]))
    if text.lower() in ("today", "yesterday"):
        return today() - timedelta(days=int(text.lower() == "yesterday"))
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError(
            f"'{value}' is not a date. Use YYYY-MM-DD, yesterday or 28daysAgo."
        ) from None


def period(start: Any, end: Any, days: int = 28) -> Tuple[date, date]:
    """The asked period, or the last ``days`` days with final numbers."""
    last = day(end, today() - timedelta(days=_SETTLE))
    first = day(start, last - timedelta(days=days - 1))
    if first > last:
        raise ValueError("The start date is after the end date.")
    return first, last


def before(first: date, last: date) -> Tuple[date, date]:
    """The period of the same length right before."""
    length = last - first
    return first - length - timedelta(days=1), first - timedelta(days=1)


def numbers(row: Dict[str, Any], position: bool = True) -> Dict[str, Any]:
    out = {
        "clicks": int(row.get("clicks") or 0),
        "impressions": int(row.get("impressions") or 0),
        "ctr_percent": round(100 * float(row.get("ctr") or 0), 2),
    }
    if position:
        out["position"] = round(float(row.get("position") or 0), 1)
    return out


def merged(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Several rows as one: the position weighs by impressions."""
    rows = list(rows)
    clicks = sum(r.get("clicks") or 0 for r in rows)
    shown = sum(r.get("impressions") or 0 for r in rows)
    placed = sum((r.get("position") or 0) * (r.get("impressions") or 0) for r in rows)
    return {
        "clicks": clicks,
        "impressions": shown,
        "ctr": clicks / shown if shown else 0,
        "position": placed / shown if shown else 0,
    }


def change(now: Dict[str, Any], then: Dict[str, Any]) -> Dict[str, Any]:
    out = {}
    for key in ("clicks", "impressions"):
        old = then.get(key) or 0
        out[f"{key}_percent"] = round(100 * (now[key] - old) / old, 1) if old else None
    out["ctr_points"] = round(now["ctr_percent"] - then["ctr_percent"], 2)
    if "position" in now and then.get("position"):
        # Smaller is better, so a gain is a positive number.
        out["position_gain"] = round(then["position"] - now["position"], 1)
    return compact(out)


def host_of(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sc-domain:"):
        return text.split(":", 1)[1]
    return urlsplit(text if "://" in text else f"//{text}").hostname or ""


def level_of(site: Dict[str, Any]) -> str:
    """``siteOwner`` or ``SITE_OWNER`` as ``owner``."""
    text = str(site.get("permissionLevel") or "").replace("_", "").lower()
    return {
        "siteowner": "owner",
        "sitefulluser": "full",
        "siterestricteduser": "restricted",
        "siteunverifieduser": "unverified",
    }.get(text, text)


@register_client
class GoogleSearchConsoleClient(GoogleApi, GoogleApiClientMixin, BasePlatformClient):
    spec = GOOGLE_SEARCH_CONSOLE
    PLATFORM_ID = GOOGLE_SEARCH_CONSOLE.platform_id
    API_NAME = "Google Search Console API"
    DISPLAY_NAME = "Google Search Console"

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[GoogleCredential] = None
        self._sites: Optional[List[Dict[str, Any]]] = None

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Google Search Console has no messages.")

    # ── properties ───────────────────────────────────────────────────

    def _site_rows(self) -> List[Dict[str, Any]]:
        if self._sites is None:
            result = self._google("GET", SITES)
            if "error" in result:
                raise ValueError(result["error"])
            self._sites = result["result"].get("siteEntry") or []
        return self._sites

    def _site(self, site: Optional[str] = None) -> str:
        """The property a site belongs to, as Search Console names it."""
        rows = self._site_rows()
        names = [r["siteUrl"] for r in rows if level_of(r) != "unverified"]
        text = str(site or "").strip()
        if not text:
            if len(names) == 1:
                return names[0]
            if not names:
                raise ValueError(
                    "This Google account has no verified site in Search Console. "
                    "add_search_console_site adds one."
                )
            raise ValueError(f"Say which site: {', '.join(names[:30])}.")
        every = [r["siteUrl"] for r in rows]
        for name in every:
            if name.lower().rstrip("/") == text.lower().rstrip("/"):
                return name
        host = host_of(text)
        prefixes = [
            n
            for n in names
            if not n.startswith("sc-")
            and (
                text.lower().startswith(n.lower())
                or ("://" not in text and host_of(n) in (host, f"www.{host}"))
            )
        ]
        domains = [
            n
            for n in names
            if n.startswith("sc-domain:")
            and (host == host_of(n) or host.endswith(f".{host_of(n)}"))
        ]
        if "://" in text:
            found = prefixes or domains
        else:  # a bare name: its own domain, else its address, else a parent
            found = [n for n in domains if host_of(n) == host] or prefixes or domains
        if not found:
            raise ValueError(
                f"'{site}' is not in this Search Console. It has: "
                f"{', '.join(names[:30]) or 'no verified site'}."
            )
        return max(found, key=len)

    @staticmethod
    def _path(site: str) -> str:
        return f"{SITES}/{quote(site, safe='')}"

    @staticmethod
    def _property(site: str) -> str:
        """A new property's name: a bare domain covers every subdomain."""
        text = str(site or "").strip()
        if text.startswith("sc-"):
            return text.lower()
        if "://" in text:
            return text if urlsplit(text).path else f"{text}/"
        if "/" in text.rstrip("/"):
            return f"https://{text.rstrip('/')}/"
        host = host_of(text)
        if "." not in host:
            raise ValueError("Give a domain (acme.com) or a full address.")
        return f"sc-domain:{host}"

    def list_sites(self) -> Result:
        self._sites = None
        return ok(
            {
                "sites": [
                    compact(
                        {
                            "site": r.get("siteUrl"),
                            "access": level_of(r),
                            "platform": (r.get("platformProperty") or {}).get(
                                "platform"
                            ),
                            "handle": (r.get("platformProperty") or {}).get("handle"),
                        }
                    )
                    for r in self._site_rows()
                ]
            }
        )

    def add_site(self, site: str, method: Optional[str] = None) -> Result:
        name = self._property(site)
        added = self._google("PUT", self._path(name))
        if "error" in added:
            return added
        self._sites = None
        level = next(
            (level_of(r) for r in self._site_rows() if r.get("siteUrl") == name), ""
        )
        out: Dict[str, Any] = {
            "site": name,
            "verified": level not in ("", "unverified"),
        }
        if not out["verified"]:
            token = self.get_verification_token(name, method)
            if "error" in token:
                out["note"] = token["error"]
            else:
                out["to_verify"] = token["result"]
        return ok(out)

    def remove_site(self, site: str) -> Result:
        name = self._site(site)
        done = self._google("DELETE", self._path(name))
        if "error" in done:
            return done
        self._sites = None
        return ok({"removed": name})

    # ── verification ─────────────────────────────────────────────────

    @staticmethod
    def _to_verify(site: str, method: Optional[str]) -> Tuple[Dict[str, str], str]:
        """What Site Verification calls the site, and the method that fits."""
        domain = site.startswith("sc-domain:")
        wanted = choice(
            method or ("dns" if domain else "meta"), _VERIFY_METHODS, "method"
        )
        if domain and not wanted.startswith("DNS"):
            raise ValueError("A whole domain is verified with dns or cname only.")
        if domain or wanted.startswith("DNS"):
            return {"type": "INET_DOMAIN", "identifier": host_of(site)}, wanted
        return {"type": "SITE", "identifier": site}, wanted

    def get_verification_token(self, site: str, method: Optional[str] = None) -> Result:
        name = self._property(site)
        target, wanted = self._to_verify(name, method)
        found = self._google(
            "POST",
            f"{VERIFY}/token",
            json={"site": target, "verificationMethod": wanted},
            read=True,
        )
        if "error" in found:
            return found
        token = str(found["result"].get("token") or "")
        host = target["identifier"]
        steps = {
            "META": "Put this tag in the head of the home page.",
            "FILE": (
                f"Put a file named {token} at the top of the site. Its only line: "
                f"google-site-verification: {token}"
            ),
            "DNS_TXT": f"Add a TXT record for {host} with this value.",
            "DNS_CNAME": f"Add this CNAME record to {host}: name, then target.",
        }.get(wanted, "The site needs the Google tag of this same Google account.")
        return ok({"site": name, "method": wanted, "token": token, "do_this": steps})

    def verify_site(self, site: str, method: Optional[str] = None) -> Result:
        name = self._property(site)
        target, wanted = self._to_verify(name, method)
        done = self._google(
            "POST",
            f"{VERIFY}/webResource",
            params={"verificationMethod": wanted},
            json={"site": target},
        )
        if "error" in done:
            return fail(
                f"Google could not verify {name}: {done['error']} A DNS record can "
                "take up to a day to show.",
                done.get("details"),
            )
        self._sites = None
        # Adding it again turns the property into an owned one.
        added = self._google("PUT", self._path(name))
        out = {"site": name, "verified": True, "owners": done["result"].get("owners")}
        if "error" in added:
            out["note"] = f"Verified, but not added to Search Console: {added['error']}"
        return ok(compact(out))

    def _resources(self) -> Result:
        found = self._google("GET", f"{VERIFY}/webResource")
        if "error" in found:
            return found
        return ok(found["result"].get("items") or [])

    def list_verified_sites(self) -> Result:
        found = self._resources()
        if "error" in found:
            return found
        return ok(
            {
                "sites": [
                    {
                        "site": (r.get("site") or {}).get("identifier"),
                        "kind": "domain"
                        if (r.get("site") or {}).get("type") == "INET_DOMAIN"
                        else "address",
                        "owners": r.get("owners") or [],
                    }
                    for r in found["result"]
                ]
            }
        )

    def _resource(self, site: str) -> Dict[str, Any]:
        found = self._resources()
        if "error" in found:
            raise ValueError(found["error"])
        text = str(site).strip().lower().rstrip("/")
        rows = found["result"]
        for row in rows:
            name = str((row.get("site") or {}).get("identifier") or "").lower()
            if name.rstrip("/") in (text, host_of(text) if "://" not in text else text):
                return row
        known = [str((r.get("site") or {}).get("identifier")) for r in rows]
        raise ValueError(
            f"The user is not a verified owner of '{site}'. Verified: "
            f"{', '.join(known) or 'none'}."
        )

    @staticmethod
    def _resource_url(resource: Dict[str, Any]) -> str:
        """Google hands out ids that are percent-encoded already."""
        ident = str(resource.get("id") or "")
        return (
            f"{VERIFY}/webResource/{ident if '%' in ident else quote(ident, safe='')}"
        )

    def change_owner(self, site: str, email: str, remove: bool = False) -> Result:
        resource = self._resource(site)
        owners = [str(o) for o in resource.get("owners") or []]
        kept = [o for o in owners if o.lower() != email.strip().lower()]
        if remove and len(kept) == len(owners):
            raise ValueError(f"{email} is not an owner. Owners: {', '.join(owners)}.")
        done = self._google(
            "PUT",
            self._resource_url(resource),
            json={
                "id": resource.get("id"),
                "site": resource.get("site"),
                "owners": kept if remove else [*kept, email.strip()],
            },
        )
        if "error" in done:
            return done
        return ok(
            {
                "site": (resource.get("site") or {}).get("identifier"),
                "owners": done["result"].get("owners") or [],
            }
        )

    def unverify_site(self, site: str) -> Result:
        resource = self._resource(site)
        done = self._google("DELETE", self._resource_url(resource))
        if "error" in done:
            return fail(
                f"{done['error']} Google asks to remove the tag, file or DNS record "
                "from the site first.",
                done.get("details"),
            )
        self._sites = None
        return ok({"unverified": (resource.get("site") or {}).get("identifier")})

    # ── performance ──────────────────────────────────────────────────

    @staticmethod
    def _filters(
        filters: Any = None,
        page: Optional[str] = None,
        query: Optional[str] = None,
        country: Any = None,
        device: Any = None,
    ) -> List[Dict[str, Any]]:
        """One group that must hold as a whole."""
        rows = [dict(f) for f in listed(filters)]
        if page:
            exact = str(page).startswith(("http://", "https://"))
            rows.append(
                {
                    "field": "page",
                    "op": "equals" if exact else "contains",
                    "value": page,
                }
            )
        if query:
            rows.append({"field": "query", "op": "contains", "value": query})
        for field, value in (("country", country), ("device", device)):
            if listed(value):
                rows.append({"field": field, "op": "equals", "value": value})
        single, several = [], []
        for row in rows:
            field = choice(row.get("field"), _DIMENSIONS, "field")
            operator = choice(row.get("op") or "equals", _OPERATORS, "op")
            value = row.get("value")
            if field in ("date", "hour"):
                raise ValueError("Use start_date and end_date for dates.")
            if field == "device":
                value = [str(v).upper() for v in listed(value)]
            if field == "country":
                value = [str(v).lower() for v in listed(value)]
                if any(len(v) != 3 for v in value):
                    raise ValueError("Countries are 3-letter codes: usa, jpn, mys.")
            if isinstance(value, (list, tuple)):
                if len(value) > 1:
                    if field not in ("country", "device") or operator != "equals":
                        raise ValueError(
                            "Only country and device take several values, with equals. "
                            "Use regex for the others: ^(a|b)$"
                        )
                    several.append({"dimension": field, "expressions": list(value)})
                    continue
                value = value[0] if value else ""
            single.append(
                {"dimension": field, "operator": operator, "expression": str(value)}
            )
        group = clean({"filters": single or None, "filterLists": several or None})
        return [{"groupType": "and", **group}] if group else []

    def _rows(
        self,
        site: str,
        first: date,
        last: date,
        dimensions: Iterable[str] = (),
        filters: Optional[List[Dict[str, Any]]] = None,
        surface: str = "web",
        ai_only: bool = False,
        most: int = 1000,
        skip: int = 0,
        state: Optional[str] = None,
        group: Optional[str] = None,
    ) -> Result:
        """Rows as Google returns them, with ``keys``; pages as needed."""
        kind = choice(surface, _SURFACES, "surface")
        if ai_only and kind not in ("web", "webMultimodal", "discover"):
            raise ValueError("ai_only works for web, lens and discover.")
        asked = [choice(d, _DIMENSIONS, "dimension") for d in dimensions]
        body = clean(
            {
                "startDate": first.isoformat(),
                "endDate": last.isoformat(),
                "dimensions": asked or None,
                "type": kind,
                "scope": "generativeAi" if ai_only else None,
                "dimensionFilterGroups": filters or None,
                "aggregationType": group,
                "dataState": "hourly_all" if "hour" in asked else state,
            }
        )
        out: List[Dict[str, Any]] = []
        meta: Dict[str, Any] = {}
        while len(out) < most:
            size = min(_BATCH, most - len(out))
            found = self._google(
                "POST",
                f"{self._path(site)}/searchAnalytics/query",
                json={**body, "rowLimit": size, "startRow": skip + len(out)},
                read=True,
            )
            if "error" in found:
                return found
            rows = found["result"].get("rows") or []
            meta = found["result"].get("metadata") or meta
            out += rows
            if len(rows) < size:
                break
        return ok({"rows": out, "meta": meta})

    @staticmethod
    def _named(
        rows: List[Dict[str, Any]], names: List[str], position: bool = True
    ) -> List[Dict[str, Any]]:
        return [
            {**dict(zip(names, r.get("keys") or [])), **numbers(r, position)}
            for r in rows
        ]

    def run_report(
        self,
        dimensions: Optional[List[str]] = None,
        site: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        filters: Optional[List[Dict[str, Any]]] = None,
        surface: str = "web",
        ai_only: bool = False,
        fresh: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> Result:
        name = self._site(site)
        first, last = period(start_date, end_date)
        wanted = [str(d).strip().lower() for d in listed(dimensions)]
        found = self._rows(
            name,
            first,
            last,
            wanted,
            self._filters(filters),
            surface,
            ai_only,
            min(max(int(limit), 1), _BATCH),
            max(int(offset), 0),
            "all" if fresh else None,
        )
        if "error" in found:
            return found
        placed = choice(surface, _SURFACES, "surface") not in _NO_POSITION
        out = {
            "site": name,
            "from": first.isoformat(),
            "to": last.isoformat(),
            "rows": self._named(found["result"]["rows"], wanted, placed),
        }
        meta = found["result"]["meta"]
        partial = meta.get("first_incomplete_date") or meta.get("firstIncompleteDate")
        hour = meta.get("first_incomplete_hour") or meta.get("firstIncompleteHour")
        if partial or hour:
            out["still_counting_from"] = partial or hour
        return ok(out)

    def _totals(
        self,
        site: str,
        first: date,
        last: date,
        filters: List[Dict[str, Any]],
        surface: str,
        ai_only: bool = False,
    ) -> Result:
        found = self._rows(site, first, last, (), filters, surface, ai_only, 1)
        if "error" in found:
            return found
        rows = found["result"]["rows"]
        placed = choice(surface, _SURFACES, "surface") not in _NO_POSITION
        return ok(numbers(rows[0] if rows else {}, placed))

    def _versus(
        self,
        site: str,
        first: date,
        last: date,
        filters: List[Dict[str, Any]],
        surface: str,
        ai_only: bool = False,
    ) -> Result:
        """Totals of a period next to the same number of days before."""
        now = self._totals(site, first, last, filters, surface, ai_only)
        if "error" in now:
            return now
        then = self._totals(site, *before(first, last), filters, surface, ai_only)
        if "error" in then:
            return then
        return ok(
            {
                "site": site,
                "from": first.isoformat(),
                "to": last.isoformat(),
                "totals": now["result"],
                "before": then["result"],
                "change": change(now["result"], then["result"]),
            }
        )

    def get_overview(
        self,
        site: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        surface: str = "web",
        ai_only: bool = False,
    ) -> Result:
        name = self._site(site)
        first, last = period(start_date, end_date)
        out = self._versus(name, first, last, [], surface, ai_only)
        if "error" in out:
            return out
        kind = choice(surface, _SURFACES, "surface")
        parts = ["page"] if kind in _NO_POSITION or ai_only else ["query", "page"]
        for part in parts:
            top = self._rows(name, first, last, [part], None, surface, ai_only, 5)
            if "error" in top:
                return top
            out["result"][f"top_{'queries' if part == 'query' else 'pages'}"] = (
                self._named(top["result"]["rows"], [part], kind not in _NO_POSITION)
            )
        return out

    def _top(
        self,
        dimension: str,
        site: Optional[str],
        start_date: Optional[str],
        end_date: Optional[str],
        filters: List[Dict[str, Any]],
        surface: str,
        ai_only: bool,
        limit: int,
        name: str,
    ) -> Result:
        found = self._site(site)
        first, last = period(start_date, end_date)
        top = self._rows(
            found,
            first,
            last,
            [dimension],
            filters,
            surface,
            ai_only,
            min(max(int(limit), 1), 5000),
        )
        if "error" in top:
            return top
        placed = choice(surface, _SURFACES, "surface") not in _NO_POSITION
        return ok(
            {
                "site": found,
                "from": first.isoformat(),
                "to": last.isoformat(),
                name: self._named(top["result"]["rows"], [dimension], placed),
            }
        )

    def get_top_queries(
        self,
        site: Optional[str] = None,
        page: Optional[str] = None,
        contains: Optional[str] = None,
        country: Optional[List[str]] = None,
        device: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        surface: str = "web",
        limit: int = 25,
    ) -> Result:
        filters = self._filters(None, page, contains, country, device)
        return self._top(
            "query",
            site,
            start_date,
            end_date,
            filters,
            surface,
            False,
            limit,
            "queries",
        )

    def get_top_pages(
        self,
        site: Optional[str] = None,
        query: Optional[str] = None,
        contains: Optional[str] = None,
        country: Optional[List[str]] = None,
        device: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        surface: str = "web",
        ai_only: bool = False,
        limit: int = 25,
    ) -> Result:
        filters = self._filters(None, contains, query, country, device)
        return self._top(
            "page",
            site,
            start_date,
            end_date,
            filters,
            surface,
            ai_only,
            limit,
            "pages",
        )

    def get_breakdown(
        self,
        by: str,
        site: Optional[str] = None,
        page: Optional[str] = None,
        query: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        surface: str = "web",
        ai_only: bool = False,
        limit: int = 50,
    ) -> Result:
        allowed = ("country", "device", "appearance", "branded")
        if by not in allowed:
            raise ValueError(f"by is one of: {', '.join(allowed)}.")
        filters = self._filters(None, page, query)
        return self._top(
            by, site, start_date, end_date, filters, surface, ai_only, limit, "rows"
        )

    def get_trend(
        self,
        by: str = "day",
        site: Optional[str] = None,
        page: Optional[str] = None,
        query: Optional[str] = None,
        country: Optional[List[str]] = None,
        device: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        surface: str = "web",
        ai_only: bool = False,
    ) -> Result:
        keys: Dict[str, Callable[[str], str]] = {
            "hour": lambda k: k,
            "day": lambda k: k,
            "week": lambda k: (
                date.fromisoformat(k) - timedelta(days=date.fromisoformat(k).weekday())
            ).isoformat(),
            "month": lambda k: k[:7],
        }
        if by not in keys:
            raise ValueError(f"by is one of: {', '.join(keys)}.")
        name = self._site(site)
        days = {"hour": 2, "day": 28, "week": 84, "month": 365}[by]
        if by == "hour":  # hours exist for the last ten days, still counting
            first, last = period(start_date, end_date or "today", days)
        else:
            first, last = period(start_date, end_date, days)
        found = self._rows(
            name,
            first,
            last,
            ["hour" if by == "hour" else "date"],
            self._filters(None, page, query, country, device),
            surface,
            ai_only,
            5000,
        )
        if "error" in found:
            return found
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for row in found["result"]["rows"]:
            groups.setdefault(keys[by](row["keys"][0]), []).append(row)
        placed = choice(surface, _SURFACES, "surface") not in _NO_POSITION
        return ok(
            {
                "site": name,
                "from": first.isoformat(),
                "to": last.isoformat(),
                "rows": [
                    {by: key, **numbers(merged(rows), placed)}
                    for key, rows in sorted(groups.items())
                ],
            }
        )

    def compare(
        self,
        by: str = "query",
        site: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        compare_start_date: Optional[str] = None,
        compare_end_date: Optional[str] = None,
        page: Optional[str] = None,
        query: Optional[str] = None,
        country: Optional[List[str]] = None,
        device: Optional[str] = None,
        surface: str = "web",
        limit: int = 20,
    ) -> Result:
        """What gained and lost clicks between two periods."""
        if by not in ("query", "page", "country", "device", "appearance"):
            raise ValueError("by is query, page, country, device or appearance.")
        name = self._site(site)
        first, last = period(start_date, end_date)
        old_first, old_last = before(first, last)
        if compare_start_date or compare_end_date:
            old_last = day(compare_end_date, old_last)
            old_first = day(compare_start_date, old_last - (last - first))
        filters = self._filters(None, page, query, country, device)
        sides = []
        for start, end in ((first, last), (old_first, old_last)):
            found = self._rows(name, start, end, [by], filters, surface, False, _BATCH)
            if "error" in found:
                return found
            sides.append({r["keys"][0]: r for r in found["result"]["rows"]})
        now, then = sides
        placed = choice(surface, _SURFACES, "surface") not in _NO_POSITION
        rows = []
        for key in now.keys() | then.keys():
            fresh, old = (numbers(side.get(key) or {}, placed) for side in sides)
            rows.append(
                {
                    by: key,
                    "clicks": fresh["clicks"],
                    "clicks_before": old["clicks"],
                    "clicks_change": fresh["clicks"] - old["clicks"],
                    "impressions": fresh["impressions"],
                    "impressions_before": old["impressions"],
                    **(
                        {
                            "position": fresh["position"] if key in now else None,
                            "position_before": old["position"] if key in then else None,
                        }
                        if placed
                        else {}
                    ),
                }
            )
        limit = min(max(int(limit), 1), 500)
        # Impressions break ties, so rows without clicks still have an order.
        rows.sort(
            key=lambda r: (
                r["clicks_change"],
                r["impressions"] - r["impressions_before"],
                str(r[by]),
            )
        )
        lost = [r for r in rows if r["clicks_change"] < 0]
        won = [r for r in reversed(rows) if r["clicks_change"] > 0]
        return ok(
            {
                "site": name,
                "period": f"{first} to {last}",
                "compared_with": f"{old_first} to {old_last}",
                "clicks": sum(r["clicks"] for r in rows),
                "clicks_before": sum(r["clicks_before"] for r in rows),
                "lost_most": compact(lost[:limit]),
                "gained_most": compact(won[:limit]),
            }
        )

    def find_opportunities(
        self,
        site: Optional[str] = None,
        page: Optional[str] = None,
        country: Optional[List[str]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        min_impressions: int = 100,
        limit: int = 25,
    ) -> Result:
        """Queries that could bring more clicks: nearly on top, or shown well and
        rarely clicked. "Typical" is this site's own click rate per position."""
        name = self._site(site)
        first, last = period(start_date, end_date)
        found = self._rows(
            name,
            first,
            last,
            ["query", "page"],
            self._filters(None, page, None, country),
            most=_BATCH,
        )
        if "error" in found:
            return found
        rows = found["result"]["rows"]
        by_place: Dict[int, List[Dict[str, Any]]] = {}
        for row in rows:
            by_place.setdefault(min(round(row["position"]), 20), []).append(row)
        typical = {k: merged(v)["ctr"] for k, v in by_place.items()}
        near, unclicked = [], []
        goal = max((typical.get(p, 0) for p in (1, 2, 3)), default=0)
        for row in rows:
            if row["impressions"] < min_impressions:
                continue
            item = {
                "query": row["keys"][0],
                "page": row["keys"][1],
                **numbers(row),
            }
            place = min(round(row["position"]), 20)
            if 4 <= row["position"] <= 20 and goal > row["ctr"]:
                gain = (goal - row["ctr"]) * row["impressions"]
                near.append({**item, "clicks_if_top_3": round(gain)})
            usual = typical.get(place, 0)
            if row["position"] <= 10 and row["ctr"] < usual / 2:
                gain = (usual - row["ctr"]) * row["impressions"]
                unclicked.append(
                    {
                        **item,
                        "typical_ctr_percent": round(100 * usual, 2),
                        "clicks_if_typical": round(gain),
                    }
                )
        near.sort(key=lambda r: -r["clicks_if_top_3"])
        unclicked.sort(key=lambda r: -r["clicks_if_typical"])
        limit = min(max(int(limit), 1), 200)
        return ok(
            {
                "site": name,
                "from": first.isoformat(),
                "to": last.isoformat(),
                "nearly_on_top": near[:limit],
                "shown_but_rarely_clicked": unclicked[:limit],
            }
        )

    def find_cannibalization(
        self,
        site: Optional[str] = None,
        contains: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        min_impressions: int = 50,
        limit: int = 25,
    ) -> Result:
        """Queries where several pages of the site share the impressions."""
        name = self._site(site)
        first, last = period(start_date, end_date)
        found = self._rows(
            name,
            first,
            last,
            ["query", "page"],
            self._filters(None, None, contains),
            most=_BATCH,
        )
        if "error" in found:
            return found
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for row in found["result"]["rows"]:
            groups.setdefault(row["keys"][0], []).append(row)
        out = []
        for query, rows in groups.items():
            total = sum(r["impressions"] for r in rows)
            rivals = [r for r in rows if r["impressions"] >= total / 10]
            if total < min_impressions or len(rivals) < 2:
                continue
            rivals.sort(key=lambda r: (-r["clicks"], -r["impressions"]))
            out.append(
                {
                    "query": query,
                    "impressions": int(total),
                    "pages": [{"page": r["keys"][1], **numbers(r)} for r in rivals[:8]],
                }
            )
        out.sort(key=lambda r: -r["impressions"])
        return ok(
            {
                "site": name,
                "from": first.isoformat(),
                "to": last.isoformat(),
                "queries": out[: min(max(int(limit), 1), 200)],
            }
        )

    def get_page_report(
        self,
        page: str,
        site: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Result:
        """One page: traffic against before, its queries, its index status."""
        name = self._site(site or page)
        address = self._address(name, page)
        first, last = period(start_date, end_date)
        filters = self._filters(None, address)
        out = self._versus(name, first, last, filters, "web")
        if "error" in out:
            return out
        top = self._rows(name, first, last, ["query"], filters, most=15)
        if "error" in top:
            return top
        out["result"]["page"] = address
        out["result"]["top_queries"] = self._named(top["result"]["rows"], ["query"])
        status = self._inspect(name, address)
        out["result"]["index"] = (
            {"note": status["error"]} if "error" in status else status["result"]
        )
        return out

    def get_query_report(
        self,
        query: str,
        site: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Result:
        """One search: traffic against before, its pages, countries, devices."""
        name = self._site(site)
        first, last = period(start_date, end_date)
        text = " ".join(str(query).lower().split())  # as Google writes them
        filters = self._filters([{"field": "query", "op": "equals", "value": text}])
        out = self._versus(name, first, last, filters, "web")
        if "error" in out:
            return out
        out["result"]["query"] = text
        for part, key in (
            ("page", "pages"),
            ("country", "countries"),
            ("device", "devices"),
        ):
            found = self._rows(name, first, last, [part], filters, most=5)
            if "error" in found:
                return found
            out["result"][key] = self._named(found["result"]["rows"], [part])
        return out

    def get_rankings(
        self,
        site: Optional[str] = None,
        page: Optional[str] = None,
        country: Optional[List[str]] = None,
        device: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Result:
        """How many searches the site is on top for, against before."""
        name = self._site(site)
        first, last = period(start_date, end_date)
        filters = self._filters(None, page, None, country, device)
        groups = {"1_to_3": 3, "4_to_10": 10, "11_to_20": 20, "21_and_lower": 1e9}
        out: Dict[str, Any] = {key: {} for key in groups}
        for label, (start, end) in (
            ("now", (first, last)),
            ("before", before(first, last)),
        ):
            found = self._rows(name, start, end, ["query"], filters, most=_BATCH)
            if "error" in found:
                return found
            for key in groups:
                out[key][f"searches_{label}"] = out[key][f"clicks_{label}"] = 0
            for row in found["result"]["rows"]:
                place = round(row["position"], 1)
                key = next(k for k, edge in groups.items() if place <= edge)
                out[key][f"searches_{label}"] += 1
                out[key][f"clicks_{label}"] += int(row["clicks"])
        return ok(
            {
                "site": name,
                "from": first.isoformat(),
                "to": last.isoformat(),
                "positions": out,
            }
        )

    def compare_sites(
        self, start_date: Optional[str] = None, end_date: Optional[str] = None
    ) -> Result:
        """The totals of every site in the account."""
        first, last = period(start_date, end_date)
        names = [r["siteUrl"] for r in self._site_rows() if level_of(r) != "unverified"]
        with ThreadPoolExecutor(_INSPECTORS) as pool:
            found = list(
                pool.map(lambda n: self._versus(n, first, last, [], "web"), names[:100])
            )
        rows = [
            {
                "site": n,
                **r["result"]["totals"],
                "clicks_before": r["result"]["before"]["clicks"],
                "clicks_change_percent": r["result"]["change"].get("clicks_percent"),
            }
            if "error" not in r
            else {"site": n, "error": r["error"]}
            for n, r in zip(names, found)
        ]
        rows.sort(key=lambda r: -r.get("clicks", -1))
        return ok(
            {
                "from": first.isoformat(),
                "to": last.isoformat(),
                "sites": compact(rows),
            }
        )

    def find_new_queries(
        self,
        site: Optional[str] = None,
        page: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        min_impressions: int = 10,
        limit: int = 25,
    ) -> Result:
        """Searches the site shows for now and did not in the 90 days before."""
        name = self._site(site)
        first, last = period(start_date, end_date)
        filters = self._filters(None, page)
        old = self._rows(
            name,
            first - timedelta(days=90),
            first - timedelta(days=1),
            ["query"],
            filters,
            most=_DAILY_ROWS,
        )
        if "error" in old:
            return old
        now = self._rows(name, first, last, ["query"], filters, most=_BATCH)
        if "error" in now:
            return now
        known = {r["keys"][0] for r in old["result"]["rows"]}
        fresh = [
            r
            for r in now["result"]["rows"]
            if r["keys"][0] not in known and r["impressions"] >= min_impressions
        ]
        fresh.sort(key=lambda r: (-r["clicks"], -r["impressions"]))
        return ok(
            {
                "site": name,
                "from": first.isoformat(),
                "to": last.isoformat(),
                "new_searches": len(fresh),
                "queries": self._named(
                    fresh[: min(max(int(limit), 1), 500)], ["query"]
                ),
            }
        )

    def find_fading_pages(
        self,
        site: Optional[str] = None,
        contains: Optional[str] = None,
        days: int = 180,
        min_clicks: int = 10,
        limit: int = 25,
    ) -> Result:
        """Pages that lose clicks step by step, over three equal stretches."""
        name = self._site(site)
        length = max(min(int(days), 480), 21) // 3
        end = today() - timedelta(days=_SETTLE)
        spans = []
        for step in (2, 1, 0):
            last = end - timedelta(days=length * step)
            spans.append((last - timedelta(days=length - 1), last))
        filters = self._filters(None, contains)
        clicks: List[Dict[str, int]] = []
        for first, last in spans:
            found = self._rows(name, first, last, ["page"], filters, most=_BATCH)
            if "error" in found:
                return found
            clicks.append(
                {r["keys"][0]: int(r["clicks"]) for r in found["result"]["rows"]}
            )
        rows = []
        for page, start in clicks[0].items():
            middle, now = clicks[1].get(page, 0), clicks[2].get(page, 0)
            if start >= min_clicks and start > middle > now and now <= 0.7 * start:
                rows.append(
                    {
                        "page": page,
                        "clicks": [start, middle, now],
                        "lost_percent": round(100 * (start - now) / start),
                    }
                )
        rows.sort(key=lambda r: r["clicks"][2] - r["clicks"][0])
        return ok(
            {
                "site": name,
                "periods": [f"{a} to {b}" for a, b in spans],
                "pages": rows[: min(max(int(limit), 1), 500)],
            }
        )

    def export_report(
        self,
        file: str,
        dimensions: List[str],
        site: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        filters: Optional[List[Dict[str, Any]]] = None,
        surface: str = "web",
        ai_only: bool = False,
        limit: int = _DAILY_ROWS,
    ) -> Result:
        name = self._site(site)
        first, last = period(start_date, end_date)
        wanted = [str(d).strip().lower() for d in listed(dimensions)]
        if not wanted:
            raise ValueError("Give at least one dimension, such as query.")
        target = Path(file).expanduser()
        if target.suffix.lower() != ".csv":
            raise ValueError("The file name must end in .csv.")
        if target.exists():
            raise ValueError(f"{target} exists already. Choose another name.")
        found = self._rows(
            name,
            first,
            last,
            wanted,
            self._filters(filters),
            surface,
            ai_only,
            min(max(int(limit), 1), 500_000),
        )
        if "error" in found:
            return found
        placed = choice(surface, _SURFACES, "surface") not in _NO_POSITION
        rows = self._named(found["result"]["rows"], wanted, placed)
        columns = [*wanted, *numbers({}, placed)]
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, columns)
                writer.writeheader()
                writer.writerows(rows)
        except OSError as e:
            return fail(f"Could not write {target}: {e.strerror or e}")
        return ok(
            {
                "file": str(target.resolve()),
                "rows": len(rows),
                "from": first.isoformat(),
                "to": last.isoformat(),
            }
        )

    # ── indexing ─────────────────────────────────────────────────────

    @staticmethod
    def _address(site: str, page: str) -> str:
        """A page's full address; ``/pricing`` is joined to the property."""
        text = str(page or "").strip()
        if "://" in text:
            return text
        base = f"https://{host_of(site)}/" if site.startswith("sc-") else site
        if not text.startswith("/") and host_of(text) and "." in text.split("/")[0]:
            return f"https://{text}"
        return urljoin(base, text)

    def _inspect(self, site: str, address: str) -> Result:
        found = self._google(
            "POST",
            INSPECT,
            json={"siteUrl": site, "inspectionUrl": address},
            read=True,
        )
        if "error" in found:
            return found
        result = found["result"].get("inspectionResult") or {}
        index = result.get("indexStatusResult") or {}
        rich = result.get("richResultsResult") or {}
        verdict = index.get("verdict")
        own, picked = index.get("userCanonical"), index.get("googleCanonical")
        problems = [
            f"{item.get('richResultType')}: {issue.get('issueMessage')}"
            for item in rich.get("detectedItems") or []
            for part in item.get("items") or []
            for issue in part.get("issues") or []
        ]

        def state(key: str, fine: str) -> Optional[str]:
            value = index.get(key)
            return None if value in (fine, None) or "UNSPEC" in value else value

        return ok(
            compact(
                {
                    "page": address,
                    "indexed": verdict == "PASS",
                    "status": index.get("coverageState"),
                    "last_crawl": index.get("lastCrawlTime"),
                    "fetch_problem": state("pageFetchState", "SUCCESSFUL"),
                    "robots_txt": state("robotsTxtState", "ALLOWED"),
                    "blocked_by": state("indexingState", "INDEXING_ALLOWED"),
                    "canonical_chosen_by_google": picked if picked != own else None,
                    "canonical_on_page": own if picked != own else None,
                    "sitemaps": index.get("sitemap"),
                    "linked_from": (index.get("referringUrls") or [])[:5],
                    "rich_results": [
                        i.get("richResultType") for i in rich.get("detectedItems") or []
                    ],
                    "rich_result_problems": list(dict.fromkeys(problems))[:10],
                    "open_in_search_console": result.get("inspectionResultLink"),
                }
            )
        )

    def inspect_page(self, page: str, site: Optional[str] = None) -> Result:
        name = self._site(site or page)
        return self._inspect(name, self._address(name, page))

    def _inspect_many(self, site: str, pages: List[str]) -> List[Dict[str, Any]]:
        with ThreadPoolExecutor(_INSPECTORS) as pool:
            found = pool.map(lambda p: self._inspect(site, p), pages)
            return [
                r["result"] if "error" not in r else {"page": p, "error": r["error"]}
                for p, r in zip(pages, found)
            ]

    def inspect_pages(self, pages: List[str], site: Optional[str] = None) -> Result:
        wanted = listed(pages)
        if not 1 <= len(wanted) <= 100:
            raise ValueError("Give 1 to 100 pages.")
        name = self._site(site or (wanted[0] if "://" in str(wanted[0]) else None))
        rows = self._inspect_many(name, [self._address(name, p) for p in wanted])
        keep = (
            "page",
            "indexed",
            "status",
            "last_crawl",
            "fetch_problem",
            "robots_txt",
            "blocked_by",
            "canonical_chosen_by_google",
            "error",
        )
        return ok(
            {
                "site": name,
                "indexed": sum(bool(r.get("indexed")) for r in rows),
                "pages": [{k: r[k] for k in keep if k in r} for r in rows],
            }
        )

    @staticmethod
    def _read_sitemap(address: str) -> str:
        """A public sitemap as text, gzip or not, up to the standard's limit."""
        chunks, size = [], 0
        with httpx.stream(
            "GET", address, follow_redirects=True, timeout=30.0
        ) as response:
            if response.status_code >= 400:
                raise ValueError(f"{address} answered HTTP {response.status_code}.")
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > _SITEMAP_BYTES:
                    raise ValueError(f"{address} is too large to read.")
                chunks.append(chunk)
        data = b"".join(chunks)
        if data[:2] == b"\x1f\x8b":
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as packed:
                data = packed.read(_SITEMAP_BYTES + 1)
            if len(data) > _SITEMAP_BYTES:
                raise ValueError(f"{address} is too large to read.")
        return data.decode("utf-8", errors="replace")

    def _sitemap_pages(self, addresses: List[str]) -> Tuple[List[str], List[str]]:
        """Every page the sitemaps name, following sitemap indexes."""
        queue, seen = list(addresses), set()
        pages: Dict[str, None] = {}
        problems: List[str] = []
        deadline = time.monotonic() + _SITEMAP_SECONDS
        while queue:
            if len(seen) == _SITEMAP_FILES or time.monotonic() > deadline:
                problems.append(
                    f"Read {len(seen)} sitemap files and left {len(queue)}. Name one "
                    "sitemap to read the others."
                )
                break
            address = queue.pop(0)
            if address in seen or not address.startswith(("http://", "https://")):
                continue
            seen.add(address)
            try:
                text = self._read_sitemap(address)
            except (ValueError, OSError, httpx.HTTPError) as e:
                problems.append(str(e) or f"Could not read {address}.")
                continue
            found = [
                u.strip().replace("&amp;", "&")
                for u in re.findall(
                    r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", text, re.S
                )
            ]
            if "<sitemapindex" in text[:2000]:
                queue += found
            elif found:
                pages.update(dict.fromkeys(found))
            else:  # a plain text sitemap: one address per line
                pages.update(
                    dict.fromkeys(
                        x.strip() for x in text.splitlines() if x.startswith("http")
                    )
                )
        return list(pages), problems

    def read_sitemap(
        self,
        site: Optional[str] = None,
        sitemap: Optional[str] = None,
        contains: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> Result:
        """The pages a sitemap names, read from the website itself."""
        name = self._site(site or (sitemap if "://" in str(sitemap) else None))
        addresses = self._sitemaps_of(name, sitemap)
        if isinstance(addresses, dict):
            return addresses
        pages, problems = self._sitemap_pages(addresses)
        if contains:
            pages = [p for p in pages if contains in p]
        limit, offset = min(max(int(limit), 1), 1000), max(int(offset), 0)
        out: Dict[str, Any] = {
            "sitemaps": addresses,
            "total": len(pages),
            "pages": pages[offset : offset + limit],
        }
        if offset + limit < len(pages):
            out["next_offset"] = offset + limit
        if problems:
            out["problems"] = problems[:10]
        return ok(out)

    def _sitemaps_of(self, name: str, sitemap: Optional[str]) -> Any:
        """The one asked for, the submitted ones, or the usual address."""
        if sitemap:
            return [self._address(name, sitemap)]
        found = self._google("GET", f"{self._path(name)}/sitemaps")
        if "error" in found:
            return found
        submitted = [s["path"] for s in found["result"].get("sitemap") or []]
        return submitted or [self._address(name, "/sitemap.xml")]

    def find_unindexed(
        self,
        site: Optional[str] = None,
        sitemap: Optional[str] = None,
        contains: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Result:
        """Pages of the sitemaps that Google does not show, with the reason.

        A page that had impressions lately is indexed, so only the others are
        inspected (Google allows 2,000 inspections per site and day)."""
        name = self._site(site)
        addresses = self._sitemaps_of(name, sitemap)
        if isinstance(addresses, dict):
            return addresses
        pages, problems = self._sitemap_pages(addresses)
        if contains:
            pages = [p for p in pages if contains in p]
        if not pages:
            return fail(
                "The sitemaps name no pages. " + " ".join(problems[:3]),
                {"sitemaps": addresses},
            )
        first, last = period(None, None)
        seen = self._rows(name, first, last, ["page"], most=_DAILY_ROWS)
        if "error" in seen:
            return seen
        shown = {r["keys"][0] for r in seen["result"]["rows"]}
        doubtful = [p for p in pages if p not in shown]
        limit = min(max(int(limit), 1), 500)
        offset = max(int(offset), 0)
        batch = doubtful[offset : offset + limit]
        rows = self._inspect_many(name, batch)
        missing = [r for r in rows if not r.get("indexed") and "error" not in r]
        failed = [r for r in rows if "error" in r]
        out: Dict[str, Any] = {
            "site": name,
            "pages_in_sitemaps": len(pages),
            "shown_in_search_lately": len(pages) - len(doubtful),
            "inspected": len(rows) - len(failed),
            "not_indexed": len(missing),
            "reasons": dict(Counter(r.get("status") for r in missing).most_common()),
            "pages": [
                {
                    k: r[k]
                    for k in ("page", "status", "last_crawl", "fetch_problem")
                    if k in r
                }
                for r in missing
            ],
        }
        if offset + limit < len(doubtful):
            out["next_offset"] = offset + limit
            out["left_to_inspect"] = len(doubtful) - offset - limit
        if failed:
            out["note"] = f"{len(failed)} not inspected: {failed[0]['error']}"
        if problems:
            out["sitemap_problems"] = problems[:5]
        return ok(out)

    # ── sitemaps ─────────────────────────────────────────────────────

    def list_sitemaps(self, site: Optional[str] = None) -> Result:
        name = self._site(site)
        found = self._google("GET", f"{self._path(name)}/sitemaps")
        if "error" in found:
            return found
        return ok(
            {
                "site": name,
                "sitemaps": [
                    compact(
                        {
                            "address": s.get("path"),
                            "kind": s.get("type"),
                            "is_index": s.get("isSitemapsIndex") or None,
                            "pages": sum(
                                int(c.get("submitted") or 0)
                                for c in s.get("contents") or []
                            ),
                            "submitted": s.get("lastSubmitted"),
                            "read_by_google": s.get("lastDownloaded"),
                            "waiting": s.get("isPending") or None,
                            "errors": int(s.get("errors") or 0),
                            "warnings": int(s.get("warnings") or 0),
                        }
                    )
                    for s in found["result"].get("sitemap") or []
                ],
            }
        )

    def _sitemap_url(self, site: str, sitemap: str) -> str:
        address = self._address(site, sitemap)
        return f"{self._path(site)}/sitemaps/{quote(address, safe='')}"

    def submit_sitemap(self, sitemap: str, site: Optional[str] = None) -> Result:
        name = self._site(site or (sitemap if "://" in sitemap else None))
        done = self._google("PUT", self._sitemap_url(name, sitemap))
        if "error" in done:
            return done
        return ok({"site": name, "submitted": self._address(name, sitemap)})

    def delete_sitemap(self, sitemap: str, site: Optional[str] = None) -> Result:
        name = self._site(site or (sitemap if "://" in sitemap else None))
        done = self._google("DELETE", self._sitemap_url(name, sitemap))
        if "error" in done:
            return done
        return ok({"site": name, "removed": self._address(name, sitemap)})
