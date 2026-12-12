"""The benchmark's tasks: what a careful browsing model would do on each page.

Each task is a generator over turns (see ``driver``). A turn groups the steps
a model could take without looking at the page again, e.g. filling the
fields of a form. Run one step per reply, a turn costs one request per step;
run as a chain, it costs one request.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable, Iterator, List

from tests.bench import site as bench_site
from tests.bench.driver import (
    Page,
    Task,
    click,
    end,
    nav,
    read,
    script,
    select,
    tabs_new,
    typ,
    wait,
)

PRICE = r"Price: (\$\d+\.\d\d)"
# BENCH_SCRIPT=1: tasks that fit mini_browser_script / extract use them.
USE_SCRIPT = os.environ.get("BENCH_SCRIPT", "").strip() == "1"
Url = Callable[[str], str]


def search_and_open(url: Url) -> Task:
    page: Page = yield [nav(url("/shop"))]
    page = yield [typ("Search products", "lamp", submit=True)]
    page = yield [click("Lamp Model 3", kind="link")]
    yield [end(page.search(PRICE))]


def fill_form(url: Url) -> Task:
    page: Page = yield [nav(url("/form"))]
    page = yield [
        typ("Full name", "Ada Lovelace"),
        typ("Email", "ada@example.com"),
        select("Country", "Norway"),
    ]
    page = yield [
        click("Pro plan"),
        typ("Comments", "Please call after 5pm."),
        click("I agree to the terms"),
    ]
    page = yield [click("Submit request")]
    yield [end(page.search(r"(REF-\d+)"))]


def collect_table(url: Url) -> Task:
    page: Page = yield [nav(url("/table"))]
    orders = set()
    for page_no in range(1, bench_site.TABLE_PAGES + 1):
        page = yield [read()]
        orders |= set(re.findall(r"Order #(\d+)", page.text))
        if page_no < bench_site.TABLE_PAGES:
            page = yield [click("Next page")]
    yield [end(f"{len(orders)} orders")]


def compare_in_tabs(url: Url) -> Task:
    page: Page = yield [nav(url("/shop/p/1"))]
    first = page.search(PRICE)
    page = yield [tabs_new(url("/shop/p/2"))]
    second = page.search(PRICE)
    if not second:
        page = yield [read()]
        second = page.search(PRICE)
    yield [end(f"{first} vs {second}")]


def find_in_article(url: Url) -> Task:
    page: Page = yield [nav(url("/article"))]
    offset = 0
    year = None
    for _ in range(12):
        page = yield [read(offset)]
        year = page.search(r"founded in (\d{4})")
        if year:
            break
        following = page.next_offset()
        if following is None or following <= offset:
            break
        offset = following
    yield [end(year)]


def dialog_and_popup(url: Url) -> Task:
    page: Page = yield [nav(url("/dialogs"))]
    page = yield [click("Delete draft")]
    deleted = "Draft deleted" in page.text
    page = yield [click("Open help")]
    helped = "How can we help" in page.text
    yield [end(f"deleted={deleted} help={helped}")]


def collect_prices(url: Url) -> Task:
    """Open the first three results one by one and note their prices.

    With BENCH_SCRIPT=1 the model knows the pattern up front and runs it as
    one mini_browser_script for_each step; otherwise it clicks through."""
    page: Page = yield [nav(url("/shop/search"))]
    prices = []
    if USE_SCRIPT:
        page = yield [
            script(
                [
                    {
                        "op": "for_each",
                        "links": ".card h2 a",
                        "max": 3,
                        "fields": {"price": {"selector": ".price"}},
                    }
                ]
            )
        ]
        prices = re.findall(r"Price: (\$\d+\.\d\d)", page.text)[:3]
    else:
        for n in (1, 2, 3):
            page = yield [click(f"Lamp Model {n}", kind="link")]
            prices.append(page.search(PRICE))
            page = yield [nav("back")]
    yield [end(", ".join(p or "?" for p in prices))]


def type_ahead(url: Url) -> Task:
    page: Page = yield [nav(url("/suggest"))]
    page = yield [typ("City", "ber")]
    if not page.has("Berlin", kind="button"):
        page = yield [wait("Berlin")]
    page = yield [click("Berlin", kind="button")]
    yield [end(page.search(r"(Selected: \w+)"))]


@dataclass(frozen=True)
class BenchTask:
    name: str
    query: str
    script: Callable[[Url], Task]
    expected: str


TASKS: List[BenchTask] = [
    BenchTask(
        "search_and_open",
        "Search the Bench Shop for lamps, open Lamp Model 3 and report its price.",
        search_and_open,
        "$39.00",
    ),
    BenchTask(
        "fill_form",
        "Fill in the quote form (Ada Lovelace, ada@example.com, Norway, Pro plan, "
        "comment 'Please call after 5pm.', agree to the terms), submit it and "
        "report the reference.",
        fill_form,
        bench_site.REFERENCE,
    ),
    BenchTask(
        "collect_table",
        "Count every order across all pages of the orders table.",
        collect_table,
        f"{bench_site.ORDERS_PER_PAGE * bench_site.TABLE_PAGES} orders",
    ),
    BenchTask(
        "compare_in_tabs",
        "Compare the prices of Lamp Model 1 and Lamp Model 2, each in its own tab.",
        compare_in_tabs,
        "$19.00 vs $29.00",
    ),
    BenchTask(
        "find_in_article",
        "In the Kestrel Ridge history article, find the year the observatory "
        "was founded.",
        find_in_article,
        "1897",
    ),
    BenchTask(
        "dialog_and_popup",
        "Delete the saved draft, then open the help page.",
        dialog_and_popup,
        "deleted=True help=True",
    ),
    BenchTask(
        "collect_prices",
        "Report the prices of Lamp Model 1, 2 and 3 from the search results.",
        collect_prices,
        "$19.00, $29.00, $39.00",
    ),
    BenchTask(
        "type_ahead",
        "Choose Berlin as the delivery city using the type-ahead box.",
        type_ahead,
        "Selected: Berlin",
    ),
]


def by_name(names: Iterator[str]) -> List[BenchTask]:
    wanted = set(names)
    return [t for t in TASKS if t.name in wanted]
