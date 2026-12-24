"""The script CraftBot's relay adds to an app's page, in a real browser.

It reports what the person has open to the frame's parent, and keeps each
app's cookies to that app: a browser shares them between every port of this
machine, so the relay stores them under a name of the app's own. What the
person does in the page is marked with the session beside it.
"""

import asyncio

import pytest
from aiohttp import web

from app.agent_app.framework_origins import RequestOrigins
from app.agent_app.framework_view_relay import BESIDE_HEADER, ViewRelay
from tests.mini_browser_fixtures import launch_browser_or_skip

PAGES = {
    "/tabs": """<head><title>App</title></head>
        <section id=a hidden><h1>Portfolio</h1></section>
        <section id=b><h1>Settings</h1></section>""",
    "/record": "<head><title>Record</title></head><h1>Record</h1>",
    "/work": """<head><title>Work</title></head><h1>Work</h1>
        <button id=init>1</button><button id=request>2</button>
        <button id=xhr>3</button><button id=read>4</button>
        <script>
          const json = { method: 'POST', body: '{"a":1}', headers: { 'X-Own': '1' } };
          const save = {
            init: () => fetch('/save', json),
            request: () => fetch(new Request('/save', json)),
            xhr: () => new Promise(done => {
              const ask = new XMLHttpRequest();
              ask.open('POST', '/save');
              ask.setRequestHeader('X-Own', '1');
              ask.onload = done;
              ask.send('{"a":1}');
            }),
            read: () => fetch('/record'),
          };
          addEventListener('message', event => { if (event.data === 'timer') save.init(); });
          for (const name in save) document.getElementById(name).onclick = save[name];
        </script>""",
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

    async def save(request):
        calls.append((request.headers.copy(), await request.text()))
        return web.Response()

    app = web.Application()
    app.router.add_post("/save", save)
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


def _in_browser(browser, check, origins=None):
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
                relay = ViewRelay(address, (0,), name, origins or RequestOrigins())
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


def test_what_the_person_does_is_marked_with_the_session_beside_the_app(browser):
    origins = RequestOrigins()

    async def check(page, relayed, calls, host):
        saved = calls[0]

        async def beside(session):
            await page.evaluate(
                "beside => app.contentWindow.postMessage({ type: 'craftbot-beside', beside }, '*')",
                f"w1 {session}",
            )

        async def noted():
            await asyncio.sleep(0.2)
            return [act.session_id for act in origins._acts.get("notes", ())]

        await page.goto(host)
        await page.evaluate(
            "url => { document.all.app.src = url }", relayed[0] + "/work"
        )
        await _last(page, route="/work")
        await beside("chat")
        frame = page.frames[1]
        # The page works by itself: nothing the person did.
        await page.evaluate("app.contentWindow.postMessage('timer', '*')")
        assert await noted() == []

        for button in ("init", "request", "xhr", "read"):
            await frame.click(f"#{button}")
        assert await noted() == ["chat"] * 3
        await beside("")  # the app's own page
        await frame.click("#init")
        assert await noted() == ["chat"] * 3 + [None]

        # The app got each call as its page made it.
        posts = [call for call in saved if not isinstance(call[0], str)]
        assert [body for _, body in posts] == ['{"a":1}'] * 5
        assert all(headers.get("X-Own") == "1" for headers, _ in posts)
        assert not any(BESIDE_HEADER in headers for headers, _ in posts)

    _in_browser(browser, check, origins)
