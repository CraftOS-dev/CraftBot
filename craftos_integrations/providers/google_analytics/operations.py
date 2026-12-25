"""Google Analytics operations: schemas over GoogleAnalyticsClient.

No operation declares an ``account`` input: the host injects it to choose the
Google account. ``property_id`` chooses the Analytics property.

Left out on purpose:

- User access (who may see a property): it needs a separate Google
  permission, and it is a setting a person changes.
- Firebase, BigQuery, Display & Video 360 and Search Ads 360 links, rollup
  and sub-properties, channel groups, expanded data sets: Analytics 360 or
  app teams, set up once in the Analytics interface.
- Audience exports: lists of single visitors.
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


_PROPERTY = {
    "property_id": _p(
        "string", "Property id (a number). Omit when there is only one.", "123456789"
    )
}
_PROPERTY_ID = _p("string", "Property id (a number).", "123456789", True)
_PERIOD = {
    "start_date": _p(
        "string",
        "YYYY-MM-DD, today, yesterday or NdaysAgo (default 28daysAgo).",
        "28daysAgo",
    ),
    "end_date": _p("string", "Same forms (default yesterday).", "yesterday"),
}
_STREAM = {
    "stream_id": _p(
        "string",
        "Stream id or G-... number. Omit when there is one web stream.",
        "G-1A2BCD345E",
    )
}
_ROWS = _p("integer", "Rows (default 20).", 20)
_FILTERS = _p(
    "array",
    "Conditions on dimensions, all must hold: {field, op, value}. Text ops: "
    "equals, contains, starts_with, ends_with, regex, in, empty; not_ inverts. "
    "{any: [...]} holds when one does.",
    [{"field": "country", "op": "equals", "value": "Japan"}],
)
_EVENT = _p("string", "Event name.", "generate_lead", True)
_VALUE = _p("number", "Value when the event brings none.", 50)
_CURRENCY = _p("string", "Currency code.", "USD")

REPORTS = "google_analytics_reports"
PROPERTIES = "google_analytics_properties"
STREAMS = "google_analytics_streams"
EVENTS = "google_analytics_events"
DEFINITIONS = "google_analytics_definitions"
AUDIENCES = "google_analytics_audiences"
LINKS = "google_analytics_links"
MAIN = "google_analytics"


def _reports() -> List[Operation]:
    return [
        client_op(
            "get_google_analytics_overview",
            "get_overview",
            description=(
                "Get the headline numbers of a site: users, sessions, views, "
                "engagement, key events and revenue, against the period before."
            ),
            tags=(REPORTS, MAIN),
            input_schema={**_PROPERTY, **_PERIOD},
        ),
        client_op(
            "run_google_analytics_report",
            "run_report",
            description=(
                "Answer any traffic question: metrics by dimensions, with filters, "
                "sorting and a second period to compare. Field names come from "
                "list_google_analytics_fields."
            ),
            tags=(REPORTS, MAIN),
            input_schema={
                "metrics": _p(
                    "array", "Metric names (max 10).", ["sessions", "keyEvents"], True
                ),
                "dimensions": _p("array", "Dimension names (max 9).", ["country"]),
                **_PROPERTY,
                **_PERIOD,
                "compare_start_date": _p(
                    "string", "Start of a second period.", "56daysAgo"
                ),
                "compare_end_date": _p(
                    "string", "End of the second period.", "29daysAgo"
                ),
                "filters": _FILTERS,
                "metric_filters": _p(
                    "array",
                    "Conditions on metrics. Ops: = < <= > >= between.",
                    [{"field": "sessions", "op": ">", "value": 100}],
                ),
                "order_by": _p(
                    "array",
                    "Fields to sort by; a minus sorts high to low.",
                    ["-sessions"],
                ),
                "limit": _p("integer", "Rows (default 50, max 100000).", 50),
                "offset": _p("integer", "Rows to skip.", 0),
                "totals": _p("boolean", "Add a total row.", False),
            },
        ),
        client_op(
            "get_google_analytics_top_pages",
            "get_top_pages",
            description="Get the most viewed pages, or the pages visits start on.",
            tags=(REPORTS, MAIN),
            input_schema={
                **_PROPERTY,
                **_PERIOD,
                "landing": _p("boolean", "Pages where visits start.", False),
                "contains": _p("string", "Only paths with this text.", "/blog/"),
                "limit": _ROWS,
            },
        ),
        client_op(
            "get_google_analytics_traffic_sources",
            "get_traffic_sources",
            description="Get where visits come from and what they lead to.",
            tags=(REPORTS, MAIN),
            input_schema={
                **_PROPERTY,
                **_PERIOD,
                "by": _p(
                    "string",
                    "channel (default), source, campaign or referrer.",
                    "channel",
                ),
                "limit": _ROWS,
            },
        ),
        client_op(
            "get_google_analytics_realtime",
            "get_realtime",
            description="See who is on the site now (the last 30 minutes).",
            tags=(REPORTS, MAIN),
            input_schema={
                **_PROPERTY,
                "by": _p(
                    "string", "page, country, city, device, event or minute.", "page"
                ),
                "metrics": _p(
                    "array",
                    "activeUsers, screenPageViews, eventCount or keyEvents.",
                    ["activeUsers"],
                ),
                "limit": _ROWS,
            },
        ),
        client_op(
            "run_google_analytics_funnel",
            "run_funnel",
            description="See how many users go from step to step, and where they leave.",
            tags=(REPORTS, MAIN),
            input_schema={
                "steps": _p(
                    "array",
                    "Steps in order: {name, event, page_contains}. Each needs event, "
                    "page_contains or both.",
                    [
                        {"name": "Pricing", "page_contains": "/pricing"},
                        {"name": "Sign up", "event": "sign_up"},
                    ],
                    True,
                ),
                **_PROPERTY,
                **_PERIOD,
                "open_funnel": _p("boolean", "Users may enter at any step.", False),
                "breakdown": _p("string", "Dimension to split by.", "deviceCategory"),
            },
        ),
        client_op(
            "get_google_analytics_retention",
            "get_retention",
            description="See how many new users come back in the weeks after.",
            tags=(REPORTS,),
            input_schema={
                **_PROPERTY,
                "weeks": _p("integer", "Weeks to look at (2 to 12, default 6).", 6),
            },
        ),
        client_op(
            "list_google_analytics_fields",
            "list_fields",
            description=(
                "Find the dimensions and metrics a report can use, with the "
                "property's custom ones."
            ),
            tags=(REPORTS, MAIN),
            input_schema={
                "search": _p("string", "Words to look for.", "landing page"),
                "kind": _p("string", "dimension or metric. Omit for both.", "metric"),
                **_PROPERTY,
                "limit": _p("integer", "Results of each kind (default 60).", 60),
            },
        ),
        client_op(
            "check_google_analytics_fields",
            "check_fields",
            description="Check which dimensions and metrics cannot be combined.",
            tags=(REPORTS,),
            input_schema={
                "metrics": _p("array", "Metric names.", ["itemRevenue"], True),
                "dimensions": _p("array", "Dimension names.", ["sessionSource"]),
                **_PROPERTY,
            },
        ),
    ]


def _properties() -> List[Operation]:
    name = _p("string", "Name.", "Acme website")
    zone = _p("string", "Time zone for reports.", "Asia/Tokyo")
    industry = _p(
        "string",
        "TECHNOLOGY, SHOPPING, TRAVEL, FINANCE, HEALTHCARE, FOOD_AND_DRINK...",
        "TECHNOLOGY",
    )
    return [
        client_op(
            "list_google_analytics_properties",
            "list_properties",
            description="List the Analytics properties the user can open, with ids.",
            tags=(PROPERTIES, MAIN),
            input_schema={},
        ),
        client_op(
            "get_google_analytics_property",
            "get_property",
            description="Get a property's time zone, currency and data retention.",
            tags=(PROPERTIES, MAIN),
            input_schema={**_PROPERTY},
        ),
        client_op(
            "create_google_analytics_property",
            "create_property",
            description=(
                "Create a property. Add a web stream next to get the tag for the site."
            ),
            tags=(PROPERTIES,),
            parallelizable=False,
            input_schema={
                "account_id": _p("string", "Analytics account id.", "54516992", True),
                "name": {**name, "required": True},
                "time_zone": {**zone, "required": True},
                "currency": _CURRENCY,
                "industry": industry,
            },
        ),
        client_op(
            "update_google_analytics_property",
            "update_property",
            description="Change a property's name, time zone, currency or industry.",
            tags=(PROPERTIES,),
            parallelizable=False,
            input_schema={
                "property_id": _PROPERTY_ID,
                "name": name,
                "time_zone": zone,
                "currency": _CURRENCY,
                "industry": industry,
            },
        ),
        client_op(
            "set_google_analytics_retention",
            "set_retention",
            description="Set how long event data stays usable in explorations.",
            tags=(PROPERTIES,),
            parallelizable=False,
            input_schema={
                "months": _p("integer", "2 or 14.", 14, True),
                **_PROPERTY,
            },
        ),
        client_op(
            "list_google_analytics_changes",
            "list_changes",
            description="See who changed what in a property's setup.",
            tags=(PROPERTIES, MAIN),
            input_schema={
                **_PROPERTY,
                "since": _p("string", "From this date.", "2026-12-01"),
                "limit": _p("integer", "Results (default 50, max 200).", 50),
            },
        ),
        client_op(
            "delete_google_analytics_property",
            "delete_property",
            description=(
                "Move a property to the trash. After 35 days it and its data are gone."
            ),
            tags=(PROPERTIES,),
            parallelizable=False,
            destructive=True,
            input_schema={"property_id": _PROPERTY_ID},
        ),
    ]


def _streams() -> List[Operation]:
    stream = _p("string", "Stream id or G-... number.", "G-1A2BCD345E", True)
    return [
        client_op(
            "list_google_analytics_streams",
            "list_streams",
            description="List a property's websites and apps, with measurement ids.",
            tags=(STREAMS, MAIN),
            input_schema={**_PROPERTY},
        ),
        client_op(
            "create_google_analytics_web_stream",
            "create_web_stream",
            description="Add a website to a property. Returns its measurement id.",
            tags=(STREAMS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Acme website", True),
                "url": _p("string", "Address of the site.", "https://acme.dev", True),
                **_PROPERTY,
            },
        ),
        client_op(
            "update_google_analytics_stream",
            "update_stream",
            description="Rename a stream.",
            tags=(STREAMS,),
            parallelizable=False,
            input_schema={
                "stream_id": stream,
                "name": _p("string", "New name.", "Acme shop", True),
                **_PROPERTY,
            },
        ),
        client_op(
            "delete_google_analytics_stream",
            "delete_stream",
            description="Delete a stream permanently. The site stops being measured.",
            tags=(STREAMS,),
            parallelizable=False,
            destructive=True,
            input_schema={"stream_id": stream, **_PROPERTY},
        ),
        client_op(
            "get_google_analytics_tag",
            "get_tag",
            description="Get the code to put in the head of every page of the site.",
            tags=(STREAMS, MAIN),
            input_schema={**_STREAM, **_PROPERTY},
        ),
        client_op(
            "get_google_analytics_measurement",
            "get_measurement",
            description="See what the tag records by itself on a site.",
            tags=(STREAMS,),
            input_schema={**_STREAM, **_PROPERTY},
        ),
        client_op(
            "set_google_analytics_measurement",
            "set_measurement",
            description="Choose what the tag records by itself on a site.",
            tags=(STREAMS,),
            parallelizable=False,
            input_schema={
                "settings": _p(
                    "object",
                    "enabled, scrolls, outbound_clicks, site_search, video, "
                    "downloads, forms, page_changes (true or false), "
                    "search_parameters (text).",
                    {"scrolls": True, "forms": False},
                    True,
                ),
                **_STREAM,
                **_PROPERTY,
            },
        ),
    ]


def _events() -> List[Operation]:
    once = _p("boolean", "Count it once per visit.", False)
    return [
        client_op(
            "list_google_analytics_key_events",
            "list_key_events",
            description="List the events that count as goals (key events).",
            tags=(EVENTS, MAIN),
            input_schema={**_PROPERTY},
        ),
        client_op(
            "create_google_analytics_key_event",
            "create_key_event",
            description="Count an event as a goal from now on.",
            tags=(EVENTS, MAIN),
            parallelizable=False,
            input_schema={
                "event": _EVENT,
                "once_per_session": once,
                "default_value": _VALUE,
                "currency": _CURRENCY,
                **_PROPERTY,
            },
        ),
        client_op(
            "update_google_analytics_key_event",
            "update_key_event",
            description="Change how a key event is counted or its default value.",
            tags=(EVENTS,),
            parallelizable=False,
            input_schema={
                "event": _EVENT,
                "once_per_session": once,
                "default_value": _VALUE,
                "currency": _CURRENCY,
                **_PROPERTY,
            },
        ),
        client_op(
            "delete_google_analytics_key_event",
            "delete_key_event",
            description="Stop counting an event as a goal. The event itself stays.",
            tags=(EVENTS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"event": _EVENT, **_PROPERTY},
        ),
        client_op(
            "send_google_analytics_event",
            "send_event",
            description=(
                "Record something that happened outside the website, such as a phone "
                "order. Set test to check it without recording."
            ),
            tags=(EVENTS,),
            parallelizable=False,
            input_schema={
                "event": _p("string", "Event name.", "phone_order", True),
                "parameters": _p(
                    "object", "Details.", {"value": 120, "currency": "USD"}
                ),
                "client_id": _p(
                    "string", "The visitor's _ga cookie id, to join their visit.", ""
                ),
                "user_id": _p("string", "Your own id of the user.", ""),
                "test": _p("boolean", "Only check the event.", False),
                **_STREAM,
                **_PROPERTY,
            },
        ),
        client_op(
            "list_google_analytics_secrets",
            "list_secrets",
            description="List the secrets that allow events from outside the site.",
            tags=(EVENTS,),
            input_schema={**_STREAM, **_PROPERTY},
        ),
        client_op(
            "create_google_analytics_secret",
            "create_secret",
            description="Create a secret for sending events from outside the site.",
            tags=(EVENTS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "What it is for.", "CraftBot", True),
                **_STREAM,
                **_PROPERTY,
            },
        ),
        client_op(
            "delete_google_analytics_secret",
            "delete_secret",
            description="Delete a secret. Whatever uses it stops recording.",
            tags=(EVENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "secret_id": _p("string", "Secret id.", "4567", True),
                **_STREAM,
                **_PROPERTY,
            },
        ),
    ]


def _definitions() -> List[Operation]:
    about = _p("string", "What it means.", "Plan the user is on")
    return [
        client_op(
            "list_google_analytics_custom_dimensions",
            "list_custom_dimensions",
            description="List custom dimensions.",
            tags=(DEFINITIONS, MAIN),
            input_schema={**_PROPERTY},
        ),
        client_op(
            "create_google_analytics_custom_dimension",
            "create_custom_dimension",
            description="Make an event or user parameter usable in reports.",
            tags=(DEFINITIONS,),
            parallelizable=False,
            input_schema={
                "parameter": _p("string", "Parameter in the events.", "plan", True),
                "name": _p("string", "Name in reports.", "Plan", True),
                "scope": _p("string", "EVENT (default), USER or ITEM.", "EVENT"),
                "description": about,
                **_PROPERTY,
            },
        ),
        client_op(
            "update_google_analytics_custom_dimension",
            "update_custom_dimension",
            description="Rename or describe a custom dimension.",
            tags=(DEFINITIONS,),
            parallelizable=False,
            input_schema={
                "dimension": _p("string", "Id, parameter or name.", "plan", True),
                "name": _p("string", "New name.", "Customer plan"),
                "description": about,
                **_PROPERTY,
            },
        ),
        client_op(
            "archive_google_analytics_custom_dimension",
            "archive_custom_dimension",
            description="Remove a custom dimension. It cannot be restored.",
            tags=(DEFINITIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "dimension": _p("string", "Id, parameter or name.", "plan", True),
                **_PROPERTY,
            },
        ),
        client_op(
            "list_google_analytics_custom_metrics",
            "list_custom_metrics",
            description="List custom metrics.",
            tags=(DEFINITIONS,),
            input_schema={**_PROPERTY},
        ),
        client_op(
            "create_google_analytics_custom_metric",
            "create_custom_metric",
            description="Make a number in the events usable as a metric.",
            tags=(DEFINITIONS,),
            parallelizable=False,
            input_schema={
                "parameter": _p("string", "Parameter in the events.", "credits", True),
                "name": _p("string", "Name in reports.", "Credits used", True),
                "unit": _p(
                    "string",
                    "STANDARD (default), CURRENCY, SECONDS, MINUTES, METERS...",
                    "STANDARD",
                ),
                "description": about,
                **_PROPERTY,
            },
        ),
        client_op(
            "archive_google_analytics_custom_metric",
            "archive_custom_metric",
            description="Remove a custom metric. It cannot be restored.",
            tags=(DEFINITIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "metric": _p("string", "Id, parameter or name.", "credits", True),
                **_PROPERTY,
            },
        ),
    ]


def _audiences() -> List[Operation]:
    return [
        client_op(
            "list_google_analytics_audiences",
            "list_audiences",
            description="List audiences.",
            tags=(AUDIENCES, MAIN),
            input_schema={**_PROPERTY},
        ),
        client_op(
            "create_google_analytics_audience",
            "create_audience",
            description=(
                "Group users who did certain things, for reports and Google Ads. All "
                "given conditions must hold."
            ),
            tags=(AUDIENCES,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Pricing visitors", True),
                "description": _p(
                    "string", "Who is in it.", "Saw the pricing page", True
                ),
                "events": _p("array", "Events they did.", ["sign_up"]),
                "page_contains": _p("string", "Page they saw.", "/pricing"),
                "country": _p("string", "Country in English.", "Japan"),
                "days": _p("integer", "Days they stay in it (max 540).", 30),
                **_PROPERTY,
            },
        ),
        client_op(
            "archive_google_analytics_audience",
            "archive_audience",
            description="Remove an audience. It cannot be restored.",
            tags=(AUDIENCES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "audience_id": _p("string", "Audience id.", "4567", True),
                **_PROPERTY,
            },
        ),
    ]


def _links() -> List[Operation]:
    return [
        client_op(
            "list_google_analytics_ads_links",
            "list_ads_links",
            description="List the Google Ads accounts linked to a property.",
            tags=(LINKS,),
            input_schema={**_PROPERTY},
        ),
        client_op(
            "create_google_analytics_ads_link",
            "create_ads_link",
            description="Link a Google Ads account, to share goals and audiences.",
            tags=(LINKS,),
            parallelizable=False,
            input_schema={
                "customer_id": _p(
                    "string", "Google Ads customer id.", "123-456-7890", True
                ),
                **_PROPERTY,
            },
        ),
        client_op(
            "delete_google_analytics_ads_link",
            "delete_ads_link",
            description="Unlink a Google Ads account.",
            tags=(LINKS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "link_id": _p("string", "Link id.", "4567", True),
                **_PROPERTY,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_reports(),
        *_properties(),
        *_streams(),
        *_events(),
        *_definitions(),
        *_audiences(),
        *_links(),
    ]
