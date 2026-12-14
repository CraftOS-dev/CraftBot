"""The browser-agent benchmark's website, served by ``LocalServer``.

Pages are deliberately shaped like real sites: a header, a sidebar and a
footer full of links around the content, repeated controls on result cards,
a long article, a form with every common field type, a confirm dialog, a
popup link and a type-ahead box whose suggestions arrive by fetch after a
delay. The noise is what makes page views expensive, so it is part of the
fixture, not decoration.
"""

from __future__ import annotations

import html
from typing import List

from tests.mini_browser_fixtures import LocalServer

PRODUCTS = [
    (
        n,
        f"Lamp Model {n}",
        f"${n}9.00",
        f"A {['brass', 'steel', 'oak', 'glass'][n % 4]} lamp",
    )
    for n in range(1, 13)
]
COUNTRIES = ["Austria", "Belgium", "Canada", "Denmark", "Norway", "Portugal", "Spain"]
CITIES = ["Berlin", "Bern", "Bergen", "Berkeley"]
REFERENCE = "REF-48213"
ARTICLE_FACT = "The Kestrel Ridge observatory was founded in 1897."
ORDERS_PER_PAGE = 20
TABLE_PAGES = 3


def _chrome(title: str, body: str, *, script: str = "") -> str:
    nav = "".join(f'<a href="/section/{i}">Section {i}</a> ' for i in range(1, 26))
    side = "".join(
        f'<li><a href="/category/{i}">Category {i}</a></li>' for i in range(1, 16)
    )
    foot = "".join(f'<a href="/info/{i}">Info page {i}</a> ' for i in range(1, 26))
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title></head><body>"
        f"<header><nav>{nav}</nav><button>Account</button><button>Cart (0)</button>"
        "</header>"
        f"<aside><ul>{side}</ul></aside>"
        f"<main>{body}</main>"
        f"<footer>{foot}<p>© Bench Shop. All rights reserved.</p></footer>"
        f"{script}</body></html>"
    )


def _shop() -> str:
    return _chrome(
        "Bench Shop",
        "<h1>Bench Shop</h1>"
        "<form action='/shop/search' method='get'>"
        "<input name='q' aria-label='Search products' placeholder='Search products'>"
        "<button type='submit'>Search</button></form>"
        "<p>Welcome to the shop. Use the search box to find lamps and more.</p>",
    )


def _results() -> str:
    cards = "".join(
        f"<div class='card'><h2><a href='/shop/p/{n}'>{name}</a></h2>"
        f"<p>{desc}. Price {price}.</p><button>Add to cart</button>"
        f"<button>Save for later</button></div>"
        for n, name, price, desc in PRODUCTS
    )
    return _chrome(
        "Search results — Bench Shop",
        f"<h1>Results for lamp</h1><p>{len(PRODUCTS)} results</p>{cards}",
    )


def _product(n: int, name: str, price: str, desc: str) -> str:
    related = "".join(
        f"<li><a href='/shop/p/{m}'>Lamp Model {m}</a></li>"
        for m in range(1, 13)
        if m != n
    )
    text = " ".join(
        f"{desc} with a hand-finished shade, warm light and a five year warranty."
        for _ in range(6)
    )
    return _chrome(
        f"{name} — Bench Shop",
        f"<h1>{name}</h1><p class='price'>Price: {price}</p><p>{text}</p>"
        "<button>Add to cart</button><h3>Related</h3>"
        f"<ul>{related}</ul>",
    )


def _form() -> str:
    options = "".join(f"<option>{c}</option>" for c in COUNTRIES)
    return _chrome(
        "Contact form — Bench Shop",
        "<h1>Request a quote</h1>"
        "<form action='/form/submit' method='post'>"
        "<label>Full name <input name='name'></label><br>"
        "<label>Email <input name='email' type='email'></label><br>"
        f"<label>Country <select name='country'>{options}</select></label><br>"
        "<label><input type='radio' name='plan' value='basic'> Basic plan</label>"
        "<label><input type='radio' name='plan' value='pro'> Pro plan</label><br>"
        "<label>Comments <textarea name='comments'></textarea></label><br>"
        "<label><input type='checkbox' name='agree'> I agree to the terms</label><br>"
        "<button type='submit'>Submit request</button></form>",
    )


def _form_done() -> str:
    return _chrome(
        "Thank you — Bench Shop",
        f"<h1>Thank you!</h1><p>Your request was received. Your reference is "
        f"{REFERENCE}.</p>",
    )


def _table(page: int) -> str:
    rows = "".join(
        f"<tr><td>Order #{1000 + (page - 1) * ORDERS_PER_PAGE + i}</td>"
        f"<td>${(i * 7) % 90 + 10}.00</td><td>{['shipped', 'pending', 'paid'][i % 3]}"
        f"</td><td><a href='/orders/{i}'>Details</a></td></tr>"
        for i in range(1, ORDERS_PER_PAGE + 1)
    )
    nav = (
        f"<a href='/table/{page + 1}'>Next page</a>"
        if page < TABLE_PAGES
        else "<span>Last page</span>"
    )
    return _chrome(
        f"Orders page {page} — Bench Shop",
        f"<h1>Orders (page {page} of {TABLE_PAGES})</h1>"
        f"<table><tr><th>Order</th><th>Total</th><th>Status</th><th></th></tr>"
        f"{rows}</table>{nav}",
    )


def _article() -> str:
    paragraphs: List[str] = []
    for i in range(1, 80):
        paragraphs.append(
            f"<p>Paragraph {i}. The ridge has long drawn walkers, painters and "
            "surveyors, who mapped its slopes, recorded its weather and argued "
            "about the best place to watch the night sky from its upper meadows.</p>"
        )
        if i == 62:
            paragraphs.append(f"<p>{ARTICLE_FACT}</p>")
    return _chrome(
        "A history of Kestrel Ridge — Bench Shop",
        "<h1>A history of Kestrel Ridge</h1>" + "".join(paragraphs),
    )


def _dialogs() -> str:
    return _chrome(
        "Drafts — Bench Shop",
        "<h1>Your drafts</h1><p id='status'>One draft saved.</p>"
        "<button onclick=\"if (confirm('Delete this draft?')) "
        "document.getElementById('status').textContent='Draft deleted.'\">"
        "Delete draft</button>"
        "<a href='/help' target='_blank'>Open help</a>",
    )


def _suggest() -> str:
    script = (
        "<script>"
        "const box = document.getElementById('city');"
        "let timer = null;"
        "box.addEventListener('input', () => {"
        "  clearTimeout(timer);"
        "  timer = setTimeout(async () => {"
        "    const r = await fetch('/api/suggest?q=' + encodeURIComponent(box.value));"
        "    const names = await r.json();"
        "    const ul = document.getElementById('suggestions');"
        "    ul.innerHTML = '';"
        "    for (const n of names) {"
        "      const li = document.createElement('li');"
        "      const b = document.createElement('button');"
        "      b.textContent = n;"
        "      b.onclick = () => { document.getElementById('picked').textContent = "
        "'Selected: ' + n; ul.innerHTML = ''; };"
        "      li.appendChild(b); ul.appendChild(li);"
        "    }"
        "  }, 150);"
        "});"
        "</script>"
    )
    return _chrome(
        "Pick a city — Bench Shop",
        "<h1>Delivery city</h1>"
        "<input id='city' aria-label='City' placeholder='Start typing a city'>"
        "<ul id='suggestions'></ul><p id='picked'>Nothing selected.</p>",
        script=script,
    )


def build_site() -> LocalServer:
    """A running server with every benchmark page."""
    import json

    site = LocalServer()
    site.add("/shop", _shop())
    site.add("/shop/search", _results())
    for n, name, price, desc in PRODUCTS:
        site.add(f"/shop/p/{n}", _product(n, name, price, desc))
    site.add("/form", _form())
    site.add("/form/submit", _form_done())
    site.add("/table", _table(1))
    for page in range(2, TABLE_PAGES + 1):
        site.add(f"/table/{page}", _table(page))
    site.add("/article", _article())
    site.add("/dialogs", _dialogs())
    site.add(
        "/help", _chrome("Help — Bench Shop", "<h1>Help</h1><p>How can we help?</p>")
    )
    site.add("/suggest", _suggest())
    site.add(
        "/api/suggest",
        json.dumps(CITIES),
        ctype="application/json",
        delay=0.4,
    )
    return site
