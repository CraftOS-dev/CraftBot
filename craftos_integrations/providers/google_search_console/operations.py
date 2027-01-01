"""Google Search Console operations: schemas over GoogleSearchConsoleClient.

No operation declares an ``account`` input: the host injects it to choose the
Google account. ``site`` chooses the property.

Left out on purpose:

- Asking Google to index a page: the Indexing API accepts job postings and
  live streams only, and Search Console offers no such call.
- The mobile friendly test: Google turned it off.
- Links, manual actions, security issues and Core Web Vitals: shown on the
  website only.
"""

from __future__ import annotations

from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op


def _p(kind: str, description: str, example: Any, required: bool = False) -> Dict:
    schema: Dict[str, Any] = {
        "type": kind,
        "required": required,
        "description": description,
        "example": example,
    }
    if kind == "array":
        item = example[0] if example else ""
        schema["items"] = {"type": "object" if isinstance(item, dict) else "string"}
    return schema


_SITE = {
    "site": _p("string", "acme.com or a property. Omit when there is one.", "acme.com")
}
_PERIOD = {
    "start_date": _p(
        "string", "YYYY-MM-DD, yesterday or NdaysAgo (default: 28 days).", "2026-11-01"
    ),
    "end_date": _p(
        "string", "Same forms. Default: the last day with final numbers.", "2026-11-30"
    ),
}
_SURFACE = _p(
    "string",
    "web (default), image, video, news, discover, google_news or lens.",
    "web",
)
_AI = _p("boolean", "Only AI Overviews and AI Mode.", False)
_PAGE = _p("string", "Full address, or a part of it.", "/pricing")
_QUERY = _p("string", "Only searches with these words.", "invoice")
_COUNTRY = _p("array", "3-letter country codes.", ["usa", "jpn"])
_DEVICE = _p("string", "desktop, mobile or tablet.", "mobile")
_ROWS = _p("integer", "Rows (default 25).", 25)
_FILTERS = _p(
    "array",
    "Conditions that must all hold: {field, op, value}. Fields: query, page, "
    "country, device, appearance, branded. Ops: equals, not_equals, contains, "
    "not_contains, regex, not_regex.",
    [{"field": "query", "op": "contains", "value": "invoice"}],
)
_METHOD = _p(
    "string",
    "dns (default for a domain), cname, meta (default for an address), file, "
    "analytics or tag_manager.",
    "dns",
)
_NEW_SITE = _p(
    "string",
    "acme.com for the whole domain, or https://acme.com/ for one address.",
    "acme.com",
    True,
)

PERFORMANCE = "google_search_console_performance"
INDEXING = "google_search_console_indexing"
SITEMAPS = "google_search_console_sitemaps"
SITES = "google_search_console_sites"
MAIN = "google_search_console"


def _performance() -> List[Operation]:
    return [
        client_op(
            "get_search_console_overview",
            "get_overview",
            description=(
                "See how a site does in Google Search: clicks, impressions, click "
                "rate and position against the period before, with the top searches "
                "and pages."
            ),
            tags=(PERFORMANCE, MAIN),
            input_schema={**_SITE, **_PERIOD, "surface": _SURFACE, "ai_only": _AI},
        ),
        client_op(
            "get_search_console_top_queries",
            "get_top_queries",
            description="Get what people search when they see the site, or one page.",
            tags=(PERFORMANCE, MAIN),
            input_schema={
                **_SITE,
                "page": _PAGE,
                "contains": _QUERY,
                "country": _COUNTRY,
                "device": _DEVICE,
                **_PERIOD,
                "surface": _SURFACE,
                "limit": _ROWS,
            },
        ),
        client_op(
            "get_search_console_top_pages",
            "get_top_pages",
            description="Get the pages with the most clicks, also for one search.",
            tags=(PERFORMANCE, MAIN),
            input_schema={
                **_SITE,
                "query": _QUERY,
                "contains": _p("string", "Only addresses with this text.", "/blog/"),
                "country": _COUNTRY,
                "device": _DEVICE,
                **_PERIOD,
                "surface": _SURFACE,
                "ai_only": _AI,
                "limit": _ROWS,
            },
        ),
        client_op(
            "get_search_console_page_report",
            "get_page_report",
            description=(
                "Check one page: its traffic against before, the searches it shows "
                "for, and whether Google has it indexed."
            ),
            tags=(PERFORMANCE, MAIN),
            input_schema={
                "page": _p(
                    "string", "Address of the page.", "https://acme.com/pricing", True
                ),
                **_SITE,
                **_PERIOD,
            },
        ),
        client_op(
            "get_search_console_query_report",
            "get_query_report",
            description=(
                "Check one search: its traffic against before, and the pages, "
                "countries and devices it brings."
            ),
            tags=(PERFORMANCE, MAIN),
            input_schema={
                "query": _p("string", "The exact search.", "invoice template", True),
                **_SITE,
                **_PERIOD,
            },
        ),
        client_op(
            "get_search_console_rankings",
            "get_rankings",
            description=(
                "Count the searches the site is in the top 3, top 10 or lower for, "
                "against the period before."
            ),
            tags=(PERFORMANCE,),
            input_schema={
                **_SITE,
                "page": _PAGE,
                "country": _COUNTRY,
                "device": _DEVICE,
                **_PERIOD,
            },
        ),
        client_op(
            "compare_search_console_sites",
            "compare_sites",
            description="See the clicks of all the user's sites side by side.",
            tags=(PERFORMANCE, MAIN),
            input_schema={**_PERIOD},
        ),
        client_op(
            "get_search_console_trend",
            "get_trend",
            description="See clicks and position over time.",
            tags=(PERFORMANCE, MAIN),
            input_schema={
                "by": _p("string", "day (default), week, month or hour.", "week"),
                **_SITE,
                "page": _PAGE,
                "query": _QUERY,
                "country": _COUNTRY,
                "device": _DEVICE,
                **_PERIOD,
                "surface": _SURFACE,
                "ai_only": _AI,
            },
        ),
        client_op(
            "get_search_console_breakdown",
            "get_breakdown",
            description=(
                "Split the traffic by country, device, kind of search result, or "
                "searches with and without the brand name."
            ),
            tags=(PERFORMANCE,),
            input_schema={
                "by": _p(
                    "string", "country, device, appearance or branded.", "country", True
                ),
                **_SITE,
                "page": _PAGE,
                "query": _QUERY,
                **_PERIOD,
                "surface": _SURFACE,
                "ai_only": _AI,
                "limit": _ROWS,
            },
        ),
        client_op(
            "compare_search_console_periods",
            "compare",
            description=(
                "Find which searches or pages gained and lost the most clicks between "
                "two periods. Use it to explain a drop."
            ),
            tags=(PERFORMANCE, MAIN),
            input_schema={
                "by": _p(
                    "string",
                    "query (default), page, country, device or appearance.",
                    "page",
                ),
                **_SITE,
                **_PERIOD,
                "compare_start_date": _p(
                    "string", "Default: the period right before.", "2026-10-01"
                ),
                "compare_end_date": _p("string", "Its end.", "2026-10-30"),
                "page": _PAGE,
                "query": _QUERY,
                "country": _COUNTRY,
                "device": _DEVICE,
                "surface": _SURFACE,
                "limit": _p("integer", "Rows each way (default 20).", 20),
            },
        ),
        client_op(
            "find_search_console_opportunities",
            "find_opportunities",
            description=(
                "Find searches that could bring more clicks: the site is nearly on "
                "top, or is shown well and rarely clicked."
            ),
            tags=(PERFORMANCE, MAIN),
            input_schema={
                **_SITE,
                "page": _PAGE,
                "country": _COUNTRY,
                **_PERIOD,
                "min_impressions": _p(
                    "integer", "Leave out rarer searches (default 100).", 100
                ),
                "limit": _ROWS,
            },
        ),
        client_op(
            "find_search_console_new_queries",
            "find_new_queries",
            description=(
                "Find searches the site shows for now and did not in the 90 days "
                "before."
            ),
            tags=(PERFORMANCE,),
            input_schema={
                **_SITE,
                "page": _PAGE,
                **_PERIOD,
                "min_impressions": _p(
                    "integer", "Leave out rarer searches (default 10).", 10
                ),
                "limit": _ROWS,
            },
        ),
        client_op(
            "find_search_console_fading_pages",
            "find_fading_pages",
            description=(
                "Find pages that lose clicks month after month, so they need an update."
            ),
            tags=(PERFORMANCE,),
            input_schema={
                **_SITE,
                "contains": _p("string", "Only addresses with this text.", "/blog/"),
                "days": _p(
                    "integer", "How far to look back (default 180, max 480).", 180
                ),
                "min_clicks": _p(
                    "integer", "Clicks a page had at the start (default 10).", 10
                ),
                "limit": _ROWS,
            },
        ),
        client_op(
            "find_search_console_rival_pages",
            "find_cannibalization",
            description=(
                "Find searches where several pages of the same site compete "
                "(cannibalization)."
            ),
            tags=(PERFORMANCE,),
            input_schema={
                **_SITE,
                "contains": _QUERY,
                **_PERIOD,
                "min_impressions": _p(
                    "integer", "Leave out rarer searches (default 50).", 50
                ),
                "limit": _ROWS,
            },
        ),
        client_op(
            "run_search_console_report",
            "run_report",
            description=(
                "Answer any other question about Google Search traffic: any "
                "dimensions together, with filters."
            ),
            tags=(PERFORMANCE, MAIN),
            input_schema={
                "dimensions": _p(
                    "array",
                    "query, page, country, device, date, hour, appearance, branded. "
                    "None gives the total.",
                    ["query", "device"],
                ),
                **_SITE,
                **_PERIOD,
                "filters": _FILTERS,
                "surface": _SURFACE,
                "ai_only": _AI,
                "fresh": _p(
                    "boolean", "Include the last days, still being counted.", False
                ),
                "limit": _p("integer", "Rows (default 100, max 25000).", 100),
                "offset": _p("integer", "Rows to skip.", 0),
            },
        ),
        client_op(
            "export_search_console_report",
            "export_report",
            description="Save a report with many rows as a CSV file.",
            tags=(PERFORMANCE,),
            parallelizable=False,
            local_paths=("file",),
            input_schema={
                "file": _p("string", "New .csv file.", "C:/reports/searches.csv", True),
                "dimensions": _p("array", "As in a report.", ["query", "page"], True),
                **_SITE,
                **_PERIOD,
                "filters": _FILTERS,
                "surface": _SURFACE,
                "ai_only": _AI,
                "limit": _p("integer", "Rows (default 50000, max 500000).", 50000),
            },
        ),
    ]


def _indexing() -> List[Operation]:
    return [
        client_op(
            "inspect_search_console_page",
            "inspect_page",
            description=(
                "Check whether a page is in Google, why not, when it was crawled, and "
                "its rich result problems."
            ),
            tags=(INDEXING, MAIN),
            input_schema={
                "page": _p(
                    "string", "Address of the page.", "https://acme.com/pricing", True
                ),
                **_SITE,
            },
        ),
        client_op(
            "inspect_search_console_pages",
            "inspect_pages",
            description="Check up to 100 pages at once.",
            tags=(INDEXING,),
            input_schema={
                "pages": _p(
                    "array", "Addresses.", ["https://acme.com/", "/pricing"], True
                ),
                **_SITE,
            },
        ),
        client_op(
            "find_search_console_unindexed_pages",
            "find_unindexed",
            description=(
                "Find the pages in the site's sitemaps that Google left out, with the "
                "reason. Checks a part at a time."
            ),
            tags=(INDEXING, MAIN),
            parallelizable=False,
            input_schema={
                **_SITE,
                "sitemap": _p("string", "Only this sitemap.", "/sitemap.xml"),
                "contains": _p("string", "Only addresses with this text.", "/blog/"),
                "limit": _p("integer", "Pages to check (default 50, max 500).", 50),
                "offset": _p("integer", "next_offset of the last answer.", 0),
            },
        ),
    ]


def _sitemaps() -> List[Operation]:
    sitemap = _p("string", "Address.", "https://acme.com/sitemap.xml", True)
    return [
        client_op(
            "list_search_console_sitemaps",
            "list_sitemaps",
            description="List the submitted sitemaps with errors and last read date.",
            tags=(SITEMAPS, MAIN),
            input_schema={**_SITE},
        ),
        client_op(
            "read_search_console_sitemap",
            "read_sitemap",
            description=(
                "Read which pages the sitemaps name, and what is wrong with the files."
            ),
            tags=(SITEMAPS,),
            input_schema={
                **_SITE,
                "sitemap": {**sitemap, "required": False},
                "contains": _p("string", "Only addresses with this text.", "/blog/"),
                "limit": _p("integer", "Pages (default 100, max 1000).", 100),
                "offset": _p("integer", "Pages to skip.", 0),
            },
        ),
        client_op(
            "submit_search_console_sitemap",
            "submit_sitemap",
            description="Submit a sitemap, or ask Google to read it again.",
            tags=(SITEMAPS, MAIN),
            parallelizable=False,
            input_schema={"sitemap": sitemap, **_SITE},
        ),
        client_op(
            "delete_search_console_sitemap",
            "delete_sitemap",
            description="Remove a sitemap from Search Console. Its pages stay in Google.",
            tags=(SITEMAPS,),
            parallelizable=False,
            destructive=True,
            input_schema={"sitemap": sitemap, **_SITE},
        ),
    ]


def _sites() -> List[Operation]:
    site = {"site": {**_SITE["site"], "required": True, "description": "The site."}}
    return [
        client_op(
            "list_search_console_sites",
            "list_sites",
            description="List the sites in the user's Search Console with their access.",
            tags=(SITES, MAIN),
            input_schema={},
        ),
        client_op(
            "add_search_console_site",
            "add_site",
            description=(
                "Add a site. When Google does not know the user as its owner yet, the "
                "answer says what to put on the site or in its DNS."
            ),
            tags=(SITES, MAIN),
            parallelizable=False,
            input_schema={"site": _NEW_SITE, "method": _METHOD},
        ),
        client_op(
            "verify_search_console_site",
            "verify_site",
            description="Prove ownership once the DNS record, tag or file is in place.",
            tags=(SITES, MAIN),
            parallelizable=False,
            input_schema={"site": _NEW_SITE, "method": _METHOD},
        ),
        client_op(
            "get_search_console_verification",
            "get_verification_token",
            description="Get the DNS record, tag or file that proves ownership.",
            tags=(SITES,),
            input_schema={"site": _NEW_SITE, "method": _METHOD},
        ),
        client_op(
            "remove_search_console_site",
            "remove_site",
            description="Take a site out of the user's Search Console.",
            tags=(SITES,),
            parallelizable=False,
            destructive=True,
            input_schema=site,
        ),
        client_op(
            "list_search_console_owners",
            "list_verified_sites",
            description="List the sites the user is a verified owner of, with owners.",
            tags=(SITES,),
            input_schema={},
        ),
        client_op(
            "change_search_console_owner",
            "change_owner",
            description="Add an owner to a site, or remove one.",
            tags=(SITES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                **site,
                "email": _p("string", "Google account.", "ben@acme.com", True),
                "remove": _p("boolean", "Remove instead of add.", False),
            },
        ),
        client_op(
            "unverify_search_console_site",
            "unverify_site",
            description="Give up the user's own ownership of a site.",
            tags=(SITES,),
            parallelizable=False,
            destructive=True,
            input_schema=site,
        ),
    ]


def build_operations() -> List[Operation]:
    return [*_performance(), *_indexing(), *_sitemaps(), *_sites()]
