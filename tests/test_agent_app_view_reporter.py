"""The script CraftBot's relay adds to an app's page, in a real browser.

It reports what the person has open to the frame's parent, and keeps each
app's cookies to that app: a browser shares them between every port of this
machine, so the relay stores them under a name of the app's own.
"""

import asyncio

import pytest
from aiohttp import web

from app.agent_app.framework_view_relay import ViewRelay
from tests.mini_browser_fixtures import launch_browser_or_skip

PAGES = {
    "/tabs": """<head><title>App</title></head>
        <section id=a hidden><h1>Portfolio</h1></section>
        <section id=b><h1>Settings</h1></section>""",
    "/record": "<head><title>Record</title></head><h1>Record</h1>",
}
HOST = """<iframe id=app></iframe><script>
  window.reports = []
  addEventListener('message', event => reports.push(event.data))
</script>"""


def _app(calls):
    async def answer(request):
        calls.append((request.path, request.headers.get("Cookie")))
        body = PAGES.get(request.path, "<head></head>")
        response = web.Response(text=body, content_type="text/html")
        if request.path == "/sign-in":
            response.headers["Set-Cookie"] = (
                f"session={request.query['as']}; Path=/; HttpOnly; Secure"
            )
        return response

    app = web.Application()
    app.router.add_get("/{tail:.*}", answer)
    return app


def _host_page():
    async def answer(request):
        return web.Response(text=HOST, content_type="text/html")

    app = web.Application()
    app.router.add_get("/", answer)
    return app


async def _serve(app):
    runner = web.AppRunner(app, shutdown_timeout=1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}"


@pytest.fixture(scope="module")
def browser():
    harness = launch_browser_or_skip()
    yield harness
    harness.close()


def _in_browser(browser, check):
    """Run `check(page, relayed, calls, host)` with two apps, each relayed."""

    async def run():
        runners, relays, relayed, calls = [], [], [], ([], [])
        context = await browser.browser.new_context()
        try:
            runner, host = await _serve(_host_page())
            runners.append(runner)
            for name, seen in zip(("notes", "bank"), calls):
                runner, address = await _serve(_app(seen))
                runners.append(runner)
                relay = ViewRelay(address, (0,), name)
                relays.append(relay)
                relayed.append(f"http://127.0.0.1:{await relay.start()}")
            await check(await context.new_page(), relayed, calls, host)
        finally:
            await context.close()
            for relay in relays:
                await relay.stop()
            for runner in runners:
                await runner.cleanup()

    browser.run(run())


async def _last(page, **expected):
    """Wait for the latest report to have these fields."""
    for _ in range(60):
        reports = await page.evaluate("reports")
        if reports and expected.items() <= reports[-1].items():
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"expected {expected}, last reports: {reports[-3:]}")


def test_the_report_follows_what_the_person_sees(browser):
    async def check(page, relayed, calls, host):
        async def show(url):
            await page.evaluate("url => { document.all.app.src = url }", url)

        async def in_app(script):
            await page.frames[1].evaluate(script)

        await page.goto(host)
        await show(relayed[0] + "/tabs")
        # The first heading of the page is on a tab that is not shown.
        await _last(page, route="/tabs", title="App", heading="Settings")
        await in_app("document.all.a.hidden = false; document.all.b.hidden = true")
        await _last(page, heading="Portfolio")
        # A new address with nothing else changed.
        await in_app("history.pushState(null, '', '?tab=chart')")
        await _last(page, route="/tabs?tab=chart")
        await in_app("history.replaceState(null, '', '#top')")
        await _last(page, route="/tabs?tab=chart#top")

        await in_app("location.href = '/record'")
        await _last(page, route="/record", heading="Record")
        # A page of another address reports nothing, so nothing stays known.
        await in_app(f"location.href = '{host}/'")
        await _last(page, route="", title="", heading="")

    _in_browser(browser, check)


def test_each_app_keeps_its_own_sign_in_and_cookies(browser):
    async def check(page, relayed, calls, host):
        notes, bank = relayed
        await page.goto(notes + "/sign-in?as=me")
        await page.goto(bank + "/sign-in?as=other")

        # The page reads and sets its cookies by their own names.
        await page.goto(notes + "/record")
        assert await page.evaluate("document.cookie") == ""  # HttpOnly
        await page.evaluate("document.cookie = 'csrf=n1; Path=/; Secure'")
        assert await page.evaluate("document.cookie") == "csrf=n1"
        await page.goto(notes + "/record")
        assert sorted(calls[0][-1][1].split("; ")) == ["csrf=n1", "session=me"]

        await page.goto(bank + "/record")
        assert await page.evaluate("document.cookie") == ""
        assert calls[1][-1][1] == "session=other"

        await page.goto(notes + "/record")
        await page.evaluate("document.cookie = 'csrf=; Path=/; Max-Age=0'")
        assert await page.evaluate("document.cookie") == ""

    _in_browser(browser, check)
