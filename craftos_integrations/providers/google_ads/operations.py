"""Google Ads operations: schemas over GoogleAdsClient.

No operation declares an ``account`` input: the host injects it to choose the
Google user. ``customer`` chooses the Ads account of that user.

Left out on purpose:

- Creating Performance Max, Shopping, Video, Demand Gen and App campaigns:
  they need pictures, videos or a product feed and a person's eye. The agent
  reports on them, pauses them and changes their budgets like any other.
- Offline conversions and customer lists: Google moved uploads to another
  API (Data Manager) in 2026.
- Billing, user access, linking accounts and experiments: settings a person
  changes on the website.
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


_CUSTOMER = {
    "customer": _p(
        "string", "Ads account: id or name. Omit when there is one.", "123-456-7890"
    )
}
_PERIOD = {
    "start_date": _p(
        "string", "YYYY-MM-DD, yesterday or NdaysAgo (default: 30 days).", "30daysAgo"
    ),
    "end_date": _p("string", "Same forms (default yesterday).", "yesterday"),
}
_CAMPAIGN = _p("string", "Campaign: name or id.", "Brand search")
_CAMPAIGN_ID = {**_CAMPAIGN, "required": True}
_CAMPAIGNS = _p(
    "array", "Campaigns: names or ids. Omit for the whole account.", ["Brand search"]
)
_AD_GROUP = _p("string", "Ad group: name or id.", "Shoes")
_AD_GROUP_ID = {**_AD_GROUP, "required": True}
_LIMIT = _p("integer", "Rows.", 50)
_CHECK = _p("boolean", "Only let Google check it; create nothing.", False)
_COUNTRY = _p("string", "Two-letter country that holds the places.", "MY")
_LOCATIONS = _p("array", "Places: names or ids.", ["Kuala Lumpur", "Singapore"])
_LANGUAGE = _p("string", "Language: name or code.", "en")
_KEYWORDS = _p(
    "array",
    'Broad: running shoes. Phrase: "running shoes". Exact: [running shoes].',
    ["[running shoes]", '"trail shoes"'],
    True,
)
_MATCH = _p("string", "Match of plain keywords: exact, phrase or broad.", "phrase")
_HEADLINES = _p(
    "array",
    "3 to 15 headlines, at most 30 characters each. {text, pin: 1} fixes a place.",
    ["Running Shoes", "Free Shipping", "Shop the Sale"],
    True,
)
_DESCRIPTIONS = _p(
    "array",
    "2 to 4 descriptions, at most 90 characters each.",
    ["Light shoes for every road.", "Order today, wear tomorrow."],
    True,
)
_URL = _p("string", "Page the ad leads to.", "https://acme.com/shoes", True)
_PATHS = {
    "path1": _p("string", "Shown after the address (15 characters).", "shoes"),
    "path2": _p("string", "Second part.", "running"),
}
_BID = {
    "max_cpc": _p("number", "Most per click, in the account's currency.", 1.5),
    "target_cpa": _p("number", "Wanted cost per conversion.", 20),
    "target_roas": _p("number", "Wanted return: 4 means 400 percent.", 4),
}

ACCOUNTS = "google_ads_accounts"
REPORTS = "google_ads_reports"
CAMPAIGNS = "google_ads_campaigns"
TARGETING = "google_ads_targeting"
ADS = "google_ads_ads"
KEYWORDS = "google_ads_keywords"
PLANNING = "google_ads_planning"
ASSETS = "google_ads_assets"
CONVERSIONS = "google_ads_conversions"
ADVICE = "google_ads_recommendations"
MAIN = "google_ads"


def _accounts() -> List[Operation]:
    return [
        client_op(
            "list_google_ads_accounts",
            "list_accounts",
            description="List the Google Ads accounts the user can open.",
            tags=(ACCOUNTS, MAIN),
            input_schema={},
        ),
        client_op(
            "get_google_ads_account",
            "get_account",
            description=(
                "Get an account's currency, time zone, optimization score and whether "
                "conversions are tracked."
            ),
            tags=(ACCOUNTS,),
            input_schema={**_CUSTOMER},
        ),
        client_op(
            "list_google_ads_changes",
            "list_changes",
            description="See who changed what in the last days (30 at most).",
            tags=(ACCOUNTS,),
            input_schema={
                **_CUSTOMER,
                "days": _p("integer", "Days back (default 14).", 14),
                "user": _p("string", "Only this person's changes.", "ben@acme.com"),
                "limit": _LIMIT,
            },
        ),
    ]


def _reports() -> List[Operation]:
    return [
        client_op(
            "get_google_ads_overview",
            "get_overview",
            description=(
                "See what the ads cost and brought against the period before, with "
                "the largest campaigns."
            ),
            tags=(REPORTS, MAIN),
            input_schema={**_CUSTOMER, **_PERIOD},
        ),
        client_op(
            "get_google_ads_trend",
            "get_trend",
            description="See cost, clicks and conversions over time.",
            tags=(REPORTS, MAIN),
            input_schema={
                **_CUSTOMER,
                "by": _p("string", "day (default), week or month.", "week"),
                "campaign": _CAMPAIGN,
                **_PERIOD,
            },
        ),
        client_op(
            "get_google_ads_breakdown",
            "get_breakdown",
            description="Split the results by device, place, time, age, page or goal.",
            tags=(REPORTS, MAIN),
            input_schema={
                "by": _p(
                    "string",
                    "device, weekday, hour, network, country, region, city, age, "
                    "gender, landing_page or conversion.",
                    "device",
                    True,
                ),
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                **_PERIOD,
                "limit": _LIMIT,
            },
        ),
        client_op(
            "compare_google_ads_periods",
            "compare_periods",
            description=(
                "Find what cost or brought more or less than in the days before. Use "
                "it to explain a change."
            ),
            tags=(REPORTS,),
            input_schema={
                **_CUSTOMER,
                "level": _p(
                    "string",
                    "campaign (default), ad_group, keyword or search_term.",
                    "campaign",
                ),
                **_PERIOD,
                "campaign": _CAMPAIGN,
                "limit": _p("integer", "Rows (default 20).", 20),
            },
        ),
        client_op(
            "find_google_ads_waste",
            "find_waste",
            description=(
                "Find search terms and keywords that cost money and brought no "
                "conversion."
            ),
            tags=(REPORTS, MAIN),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                **_PERIOD,
                "min_cost": _p("number", "Leave out cheaper ones.", 5),
                "limit": _p("integer", "Rows of each (default 25).", 25),
            },
        ),
        client_op(
            "get_google_ads_budget_pacing",
            "get_budget_pacing",
            description=(
                "See this month's spending against the budgets, and what the month "
                "will cost."
            ),
            tags=(REPORTS, CAMPAIGNS, MAIN),
            input_schema={**_CUSTOMER},
        ),
        client_op(
            "run_google_ads_query",
            "run_query",
            description=(
                "Answer any other question with a GAQL query. It only reads. Amounts "
                "come back in the account's currency."
            ),
            tags=(REPORTS, MAIN),
            input_schema={
                "query": _p(
                    "string",
                    "GAQL.",
                    "SELECT campaign.name, metrics.clicks FROM campaign WHERE "
                    "segments.date DURING LAST_7_DAYS",
                    True,
                ),
                **_CUSTOMER,
                "limit": _p("integer", "Rows (default 200, max 10000).", 200),
            },
        ),
        client_op(
            "find_google_ads_fields",
            "find_fields",
            description="Find the names of fields and metrics for a GAQL query.",
            tags=(REPORTS,),
            input_schema={
                "search": _p("string", "Part of the name.", "impression_share", True),
                "limit": _p("integer", "Results (default 60).", 60),
            },
        ),
    ]


def _campaigns() -> List[Operation]:
    bidding = "maximize_clicks, maximize_conversions, maximize_value, manual_cpc"
    return [
        client_op(
            "list_google_ads_campaigns",
            "list_campaigns",
            description=(
                "List campaigns with budget, results and what holds them back."
            ),
            tags=(CAMPAIGNS, MAIN),
            input_schema={
                **_CUSTOMER,
                "status": _p("string", "enabled or paused.", "enabled"),
                "contains": _p("string", "Words in the name.", "brand"),
                **_PERIOD,
                "limit": _LIMIT,
            },
        ),
        client_op(
            "get_google_ads_campaign",
            "get_campaign",
            description=(
                "Get a campaign's settings: budget, bidding, places, languages, hours "
                "and negative keywords."
            ),
            tags=(CAMPAIGNS, MAIN),
            input_schema={"campaign": _CAMPAIGN_ID, **_CUSTOMER},
        ),
        client_op(
            "create_google_ads_search_campaign",
            "create_search_campaign",
            description=(
                "Create a whole Search campaign: budget, places, keywords and ads. It "
                "stays paused until it is switched on."
            ),
            tags=(CAMPAIGNS, MAIN),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Running shoes", True),
                "daily_budget": _p(
                    "number", "Per day, in the account's currency.", 25, True
                ),
                "ad_groups": _p(
                    "array",
                    "Each: {name, keywords, headlines, descriptions, url, path1, "
                    "path2, max_cpc}.",
                    [
                        {
                            "name": "Running shoes",
                            "keywords": ["[running shoes]", '"trail shoes"'],
                            "headlines": ["Running Shoes", "Free Shipping", "Shop Now"],
                            "descriptions": ["Light shoes.", "Order today."],
                            "url": "https://acme.com/shoes",
                        }
                    ],
                    True,
                ),
                "locations": {**_LOCATIONS, "required": True},
                **_CUSTOMER,
                "languages": _p("array", "Languages (default: all).", ["en", "ms"]),
                "country": _COUNTRY,
                "bidding": _p(
                    "string", f"{bidding}. Default maximize_clicks.", "maximize_clicks"
                ),
                **_BID,
                "negative_keywords": _p(
                    "array", "Searches to stay away from.", ['"free"']
                ),
                "start_date": _p(
                    "string", "First day (default: at once).", "2027-01-04"
                ),
                "end_date": _p("string", "Last day.", "2027-02-28"),
                "search_partners": _p("boolean", "Also partner sites.", False),
                "interested_people_too": _p(
                    "boolean", "Also people elsewhere who search for the place.", False
                ),
                "eu_political_ads": _p(
                    "boolean", "The ads are political ads for the EU.", False
                ),
                "check_only": _CHECK,
            },
        ),
        client_op(
            "update_google_ads_campaign",
            "update_campaign",
            description="Change a campaign's budget, bidding, dates, name or networks.",
            tags=(CAMPAIGNS, MAIN),
            parallelizable=False,
            input_schema={
                "campaign": _CAMPAIGN_ID,
                **_CUSTOMER,
                "name": _p("string", "New name.", "Running shoes 2027"),
                "daily_budget": _p("number", "Per day.", 30),
                "bidding": _p(
                    "string", f"{bidding} or impression_share.", "maximize_conversions"
                ),
                **_BID,
                "share_percent": _p("number", "Wanted share, for that one.", 80),
                "place": _p(
                    "string", "anywhere, top or first, for impression_share.", "top"
                ),
                "start_date": _p("string", "First day.", "2027-01-04"),
                "end_date": _p("string", "Last day.", "2027-02-28"),
                "search_partners": _p("boolean", "Show on partner sites.", False),
                "display_network": _p("boolean", "Show on other websites.", False),
                "change_shared_budget": _p(
                    "boolean", "Agree when other campaigns use the budget too.", False
                ),
            },
        ),
        client_op(
            "set_google_ads_status",
            "set_status",
            description=(
                "Switch campaigns, ad groups, ads, keywords or assets on or off. An "
                "enabled campaign spends money."
            ),
            tags=(CAMPAIGNS, ADS, KEYWORDS, MAIN),
            parallelizable=False,
            input_schema={
                "refs": _p(
                    "array", "Refs from the lists.", ["campaigns/12345678"], True
                ),
                "status": _p("string", "enabled or paused.", "paused", True),
                **_CUSTOMER,
            },
        ),
        client_op(
            "remove_google_ads_items",
            "remove",
            description=(
                "Remove campaigns, ad groups, ads, keywords, negative keywords, "
                "lists, assets or conversions for good."
            ),
            tags=(CAMPAIGNS, ADS, KEYWORDS, ASSETS, CONVERSIONS),
            parallelizable=False,
            destructive=True,
            input_schema={
                "refs": _p(
                    "array", "Refs from the lists.", ["adGroupCriteria/12~34"], True
                ),
                **_CUSTOMER,
            },
        ),
    ]


def _targeting() -> List[Operation]:
    return [
        client_op(
            "find_google_ads_locations",
            "find_locations",
            description="Find places to show ads in, with how many people they reach.",
            tags=(TARGETING,),
            input_schema={
                "names": _p("array", "Names (max 25).", ["Petaling Jaya"], True),
                "country": _COUNTRY,
            },
        ),
        client_op(
            "set_google_ads_locations",
            "set_locations",
            description="Choose where a campaign shows, and where it does not.",
            tags=(TARGETING,),
            parallelizable=False,
            input_schema={
                "campaign": _CAMPAIGN_ID,
                "locations": _LOCATIONS,
                "exclude": _p("array", "Places to leave out.", ["Penang"]),
                **_CUSTOMER,
                "country": _COUNTRY,
                "replace": _p("boolean", "Drop all other places.", False),
            },
        ),
        client_op(
            "set_google_ads_languages",
            "set_languages",
            description="Choose the languages of the people a campaign reaches.",
            tags=(TARGETING,),
            parallelizable=False,
            input_schema={
                "campaign": _CAMPAIGN_ID,
                "languages": _p("array", "Names or codes.", ["en", "ja"], True),
                **_CUSTOMER,
            },
        ),
        client_op(
            "set_google_ads_schedule",
            "set_schedule",
            description="Choose the days and hours a campaign runs.",
            tags=(TARGETING,),
            parallelizable=False,
            input_schema={
                "campaign": _CAMPAIGN_ID,
                "hours": _p(
                    "array",
                    "Each: {days, from, to}. Empty means around the clock.",
                    [{"days": ["monday", "friday"], "from": "9:00", "to": "18:00"}],
                    True,
                ),
                **_CUSTOMER,
            },
        ),
        client_op(
            "set_google_ads_device_bid",
            "set_device_bid",
            description="Bid more or less on phones, computers, tablets or TVs.",
            tags=(TARGETING,),
            parallelizable=False,
            input_schema={
                "campaign": _CAMPAIGN_ID,
                "device": _p(
                    "string", "mobile, desktop, tablet or tv.", "mobile", True
                ),
                "change_percent": _p(
                    "number", "-90 to 900; -100 shows no ads there.", -20, True
                ),
                **_CUSTOMER,
            },
        ),
    ]


def _ads() -> List[Operation]:
    text = {"headlines": _HEADLINES, "descriptions": _DESCRIPTIONS}
    paused = _p("boolean", "Create it switched off.", False)
    return [
        client_op(
            "list_google_ads_ad_groups",
            "list_ad_groups",
            description="List ad groups with their results.",
            tags=(ADS,),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                **_PERIOD,
                "limit": _LIMIT,
            },
        ),
        client_op(
            "create_google_ads_ad_group",
            "create_ad_group",
            description="Add an ad group with its keywords and its ad to a campaign.",
            tags=(ADS,),
            parallelizable=False,
            input_schema={
                "campaign": _CAMPAIGN_ID,
                "name": _p("string", "Name.", "Trail shoes", True),
                "keywords": _KEYWORDS,
                **text,
                "url": _URL,
                **_CUSTOMER,
                "max_cpc": _BID["max_cpc"],
                **_PATHS,
                "paused": paused,
                "check_only": _CHECK,
            },
        ),
        client_op(
            "update_google_ads_ad_group",
            "update_ad_group",
            description="Change an ad group's name or bid.",
            tags=(ADS,),
            parallelizable=False,
            input_schema={
                "ad_group": _AD_GROUP_ID,
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "name": _p("string", "New name.", "Trail shoes men"),
                "max_cpc": _BID["max_cpc"],
                "target_cpa": _BID["target_cpa"],
            },
        ),
        client_op(
            "list_google_ads_ads",
            "list_ads",
            description="List ads with texts, strength, approval and results.",
            tags=(ADS, MAIN),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "ad_group": _AD_GROUP,
                "only_problems": _p("boolean", "Only refused or limited ads.", False),
                **_PERIOD,
                "limit": _LIMIT,
            },
        ),
        client_op(
            "create_google_ads_ad",
            "create_ad",
            description="Add a responsive search ad to an ad group.",
            tags=(ADS, MAIN),
            parallelizable=False,
            input_schema={
                "ad_group": _AD_GROUP_ID,
                **text,
                "url": _URL,
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                **_PATHS,
                "paused": paused,
                "check_only": _CHECK,
            },
        ),
        client_op(
            "update_google_ads_ad",
            "update_ad",
            description=(
                "Change the texts or the page of a responsive search ad. New texts "
                "replace all old ones of that kind."
            ),
            tags=(ADS,),
            parallelizable=False,
            input_schema={
                "ref": _p("string", "Ref from the list.", "adGroupAds/12~34", True),
                **_CUSTOMER,
                "headlines": {**_HEADLINES, "required": False},
                "descriptions": {**_DESCRIPTIONS, "required": False},
                "url": {**_URL, "required": False},
                **_PATHS,
            },
        ),
    ]


def _keywords() -> List[Operation]:
    return [
        client_op(
            "list_google_ads_keywords",
            "list_keywords",
            description="List keywords with bids, quality score and results.",
            tags=(KEYWORDS, MAIN),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "ad_group": _AD_GROUP,
                "contains": _p("string", "Words in the keyword.", "shoes"),
                **_PERIOD,
                "limit": _LIMIT,
            },
        ),
        client_op(
            "add_google_ads_keywords",
            "add_keywords",
            description="Add keywords to an ad group.",
            tags=(KEYWORDS, MAIN),
            parallelizable=False,
            input_schema={
                "ad_group": _AD_GROUP_ID,
                "keywords": _KEYWORDS,
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "match": _MATCH,
                "max_cpc": _BID["max_cpc"],
            },
        ),
        client_op(
            "set_google_ads_keyword_bid",
            "update_keywords",
            description="Set the highest price per click of keywords.",
            tags=(KEYWORDS,),
            parallelizable=False,
            input_schema={
                "refs": _p(
                    "array", "Refs from the list.", ["adGroupCriteria/12~34"], True
                ),
                "max_cpc": {**_BID["max_cpc"], "required": True},
                **_CUSTOMER,
            },
        ),
        client_op(
            "list_google_ads_search_terms",
            "list_search_terms",
            description="See what people typed before an ad appeared.",
            tags=(KEYWORDS, MAIN),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "ad_group": _AD_GROUP,
                "contains": _p("string", "Words in the search.", "cheap"),
                **_PERIOD,
                "limit": _LIMIT,
            },
        ),
        client_op(
            "add_google_ads_negative_keywords",
            "add_negative_keywords",
            description=(
                "Keep ads away from searches, in a campaign, an ad group or a shared "
                "list."
            ),
            tags=(KEYWORDS, MAIN),
            parallelizable=False,
            input_schema={
                "keywords": _KEYWORDS,
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "ad_group": _AD_GROUP,
                "negative_list": _p("string", "Or a list by name.", "Never show"),
                "match": _p(
                    "string", "Match of plain keywords (default phrase).", "phrase"
                ),
            },
        ),
        client_op(
            "list_google_ads_negative_keywords",
            "list_negative_keywords",
            description="List the searches the ads stay away from.",
            tags=(KEYWORDS,),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "limit": _p("integer", "Rows (default 500).", 500),
            },
        ),
        client_op(
            "list_google_ads_negative_lists",
            "list_negative_lists",
            description="List the shared lists of negative keywords.",
            tags=(KEYWORDS,),
            input_schema={**_CUSTOMER},
        ),
        client_op(
            "set_google_ads_negative_list",
            "set_negative_list",
            description=(
                "Create a shared list of negative keywords, or add keywords and "
                "campaigns to one."
            ),
            tags=(KEYWORDS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name of the list.", "Never show", True),
                **_CUSTOMER,
                "keywords": {**_KEYWORDS, "required": False},
                "campaigns": _p("array", "Campaigns that use it.", ["Brand search"]),
                "match": _p(
                    "string", "Match of plain keywords (default phrase).", "phrase"
                ),
            },
        ),
    ]


def _planning() -> List[Operation]:
    market = {
        "locations": _LOCATIONS,
        "language": _LANGUAGE,
        "country": _COUNTRY,
    }
    return [
        client_op(
            "get_google_ads_keyword_ideas",
            "get_keyword_ideas",
            description=(
                "Get keyword ideas with monthly searches, competition and prices, "
                "from words or a web page."
            ),
            tags=(PLANNING, KEYWORDS, MAIN),
            input_schema={
                "keywords": _p("array", "Starting words.", ["running shoes"]),
                "url": _p("string", "Or a page.", "https://acme.com/shoes"),
                **_CUSTOMER,
                **market,
                "whole_site": _p("boolean", "Use the whole website.", False),
                "min_searches": _p("integer", "Per month (default 10).", 10),
                "limit": _LIMIT,
            },
        ),
        client_op(
            "get_google_ads_keyword_volumes",
            "get_keyword_volumes",
            description="See how often given keywords are searched and what they cost.",
            tags=(PLANNING,),
            input_schema={
                "keywords": _p("array", "Keywords.", ["running shoes"], True),
                **_CUSTOMER,
                **market,
                "by_month": _p("boolean", "Show the last 12 months.", False),
            },
        ),
        client_op(
            "forecast_google_ads_keywords",
            "forecast_keywords",
            description="Estimate the clicks and cost of keywords with a budget.",
            tags=(PLANNING,),
            input_schema={
                "keywords": _KEYWORDS,
                "daily_budget": _p("number", "Per day.", 25, True),
                "locations": {**_LOCATIONS, "required": True},
                **_CUSTOMER,
                "language": _LANGUAGE,
                "country": _COUNTRY,
                "goal": _p("string", "clicks (default) or conversions.", "clicks"),
                "max_cpc": _BID["max_cpc"],
                "days": _p("integer", "Days from tomorrow (default 30).", 30),
            },
        ),
    ]


def _assets() -> List[Operation]:
    return [
        client_op(
            "list_google_ads_assets",
            "list_assets",
            description="List the extra links, phrases and phones under the ads.",
            tags=(ASSETS,),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "limit": _LIMIT,
            },
        ),
        client_op(
            "add_google_ads_sitelinks",
            "add_sitelinks",
            description="Add extra links under the ads.",
            tags=(ASSETS,),
            parallelizable=False,
            input_schema={
                "links": _p(
                    "array",
                    "Each: {text (25), url, description1 (35), description2 (35)}.",
                    [{"text": "Sale", "url": "https://acme.com/sale"}],
                    True,
                ),
                **_CUSTOMER,
                "campaigns": _CAMPAIGNS,
            },
        ),
        client_op(
            "add_google_ads_callouts",
            "add_callouts",
            description="Add short selling points under the ads.",
            tags=(ASSETS,),
            parallelizable=False,
            input_schema={
                "texts": _p(
                    "array", "At most 25 characters each.", ["Free shipping"], True
                ),
                **_CUSTOMER,
                "campaigns": _CAMPAIGNS,
            },
        ),
        client_op(
            "add_google_ads_snippet",
            "add_snippet",
            description="Add a list under the ads, such as brands or services.",
            tags=(ASSETS,),
            parallelizable=False,
            input_schema={
                "header": _p(
                    "string",
                    "Google's word: Brands, Services, Types, Styles, Models, Courses, "
                    "Destinations, Amenities...",
                    "Brands",
                    True,
                ),
                "values": _p("array", "3 to 10 values.", ["Asics", "Hoka", "On"], True),
                **_CUSTOMER,
                "campaigns": _CAMPAIGNS,
            },
        ),
        client_op(
            "add_google_ads_phone",
            "add_phone",
            description="Add a phone number people can tap.",
            tags=(ASSETS,),
            parallelizable=False,
            input_schema={
                "phone_number": _p("string", "Number.", "03-1234 5678", True),
                "country": {**_COUNTRY, "required": True},
                **_CUSTOMER,
                "campaigns": _CAMPAIGNS,
            },
        ),
        client_op(
            "add_google_ads_images",
            "add_images",
            description="Add local pictures beside search ads (square or wide).",
            tags=(ASSETS,),
            parallelizable=False,
            local_paths=("files",),
            input_schema={
                "files": _p("array", "PNG or JPG files.", ["C:/ads/shoe.jpg"], True),
                **_CUSTOMER,
                "campaigns": _CAMPAIGNS,
            },
        ),
    ]


def _conversions() -> List[Operation]:
    return [
        client_op(
            "list_google_ads_conversions",
            "list_conversions",
            description="List what counts as a result, and how often it happened.",
            tags=(CONVERSIONS, MAIN),
            input_schema={**_CUSTOMER, **_PERIOD},
        ),
        client_op(
            "create_google_ads_conversion",
            "create_conversion",
            description=(
                "Count something on the website as a result. Returns the code for the "
                "page."
            ),
            tags=(CONVERSIONS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Order", True),
                "category": _p(
                    "string",
                    "purchase, sign_up, lead_form, contact, appointment, quote, "
                    "add_to_cart, checkout, subscribe, page_view, download or other.",
                    "purchase",
                    True,
                ),
                **_CUSTOMER,
                "value": _p("number", "Value when the page sends none.", 50),
                "every_time": _p(
                    "boolean", "Count each one (default: only purchases).", True
                ),
                "used_for_bidding": _p("boolean", "Default true.", True),
            },
        ),
    ]


def _advice() -> List[Operation]:
    refs = _p("array", "Refs from the list.", ["recommendations/MTIzNDU2"], True)
    return [
        client_op(
            "list_google_ads_recommendations",
            "list_recommendations",
            description="See what Google advises, with the expected effect.",
            tags=(ADVICE, MAIN),
            input_schema={
                **_CUSTOMER,
                "campaign": _CAMPAIGN,
                "kind": _p("string", "Only this kind.", "KEYWORD"),
                "limit": _p("integer", "Rows (default 30).", 30),
            },
        ),
        client_op(
            "apply_google_ads_recommendations",
            "apply_recommendations",
            description=(
                "Follow recommendations as they are. Many raise budgets or widen "
                "keywords: check with the user."
            ),
            tags=(ADVICE,),
            parallelizable=False,
            input_schema={"refs": refs, **_CUSTOMER},
        ),
        client_op(
            "dismiss_google_ads_recommendations",
            "dismiss_recommendations",
            description="Hide recommendations that do not fit.",
            tags=(ADVICE,),
            parallelizable=False,
            input_schema={"refs": refs, **_CUSTOMER},
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_accounts(),
        *_reports(),
        *_campaigns(),
        *_targeting(),
        *_ads(),
        *_keywords(),
        *_planning(),
        *_assets(),
        *_conversions(),
        *_advice(),
    ]
