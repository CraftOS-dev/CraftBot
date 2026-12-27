"""CraftBot frames every app through its own relay.

The relay presents an unchanged app with its own page calling it at its own
address, adds CraftBot's view reporter to the app's page, and keeps the app's
own rule that only its page may call it. A real relay in front of a small
app on this machine; no Agent App, browser or model is involved.
"""

import asyncio
import gzip
import json
import socket
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web

from app.agent_app import framework_view_relay
from app.agent_app.framework_origins import RequestOrigins
from app.agent_app.framework_view_relay import (
    BESIDE_HEADER,
    REPORTER_PATH,
    FrameworkViews,
    ViewRelay,
    app_address,
    relay_ports,
    with_reporter,
)

PAGE = b"<!doctype html><html><head><title>App</title></head><body><h1>Hi</h1></body></html>"
SCRIPT = gzip.compress(b"console.log('the app')" * 50)
TAG = f'<script src="{REPORTER_PATH}"></script>'.encode()
MINE = ViewRelay("http://127.0.0.1:1", (0,), "notes", None).prefix
BROWSER = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


def _app(seen: list):
    """A stand-in app that records how it was called."""

    async def page(request):
        seen.append(request)
        return web.Response(
            body=PAGE,
            content_type="text/html",
            headers={
                "Content-Security-Policy": "script-src 'self'; frame-ancestors 'self' https://only.example",
                "X-Frame-Options": "DENY",
            },
        )

    async def echo(request):
        seen.append(request)
        return web.json_response(
            {
                "host": request.headers.get("Host"),
                "origin": request.headers.get("Origin"),
                "cookie": request.headers.get("Cookie"),
                "forwarded": request.headers.get("X-Forwarded-For"),
                "site": request.headers.get("Sec-Fetch-Site"),
                "referer": request.headers.get("Referer"),
            }
        )

    async def sign_in(request):
        seen.append(request)
        response = web.json_response({"ok": True})
        response.headers.add(
            "Set-Cookie",
            "session=abc; Path=/; HttpOnly; SameSite=None; Secure; Partitioned; Domain=app.example; Max-Age=60",
        )
        return response

    async def go(request):
        seen.append(request)
        raise web.HTTPFound(location=f"http://{request.host}/next")

    async def script(request):
        seen.append(request)
        return web.Response(
            body=SCRIPT,
            headers={"Content-Type": "text/javascript", "Content-Encoding": "gzip"},
        )

    app = web.Application()
    app.router.add_get("/", page)
    app.router.add_route("*", "/echo", echo)
    app.router.add_get("/sign-in", sign_in)
    app.router.add_get("/go", go)
    app.router.add_get("/app.js", script)
    return app


def _through_relay(check, app=None, origins=None):
    """Run `check(get, relay, upstream, seen)` against a relay in front of the app."""

    async def run():
        seen = []
        runner = web.AppRunner(app or _app(seen), shutdown_timeout=1)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        upstream = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        relay = ViewRelay(upstream, (0,), "notes", origins or RequestOrigins())
        await relay.start()
        address = f"http://127.0.0.1:{relay.bound}"
        try:
            async with aiohttp.ClientSession(auto_decompress=False) as session:

                async def get(path, method="GET", **headers):
                    async with session.request(
                        method, address + path, headers=headers, allow_redirects=False
                    ) as response:
                        return response, await response.read()

                await check(get, address, upstream, seen)
        finally:
            await relay.stop()
            await runner.cleanup()

    asyncio.run(run())


# --- The app's page, with CraftBot's reporter --------------------------------


def test_the_apps_page_gets_craftbots_reporter_and_nothing_else_changes():
    async def check(get, address, upstream, seen):
        response, body = await get("/", **BROWSER)
        assert response.status == 200
        assert response.headers["Content-Type"].startswith("text/html")
        assert body == PAGE.replace(b"<head>", b"<head>" + TAG)

        response, script = await get(REPORTER_PATH)
        assert response.status == 200
        assert response.headers["Content-Type"].startswith("text/javascript")
        assert b"craftbot-view" in script and len(seen) == 1  # never asked of the app

    _through_relay(check)


def test_everything_but_the_page_passes_through_as_the_app_sent_it():
    async def check(get, address, upstream, seen):
        response, body = await get("/app.js", **{"Accept-Encoding": "gzip"})
        assert response.headers["Content-Encoding"] == "gzip"
        assert body == SCRIPT
        # A page fetched by the app's own code (not a navigation) is left alone.
        response, body = await get("/", Accept="*/*")
        assert body == PAGE

    _through_relay(check)


def test_the_reporter_goes_first_on_a_page_of_any_shape():
    assert (
        with_reporter(b"<HEAD lang='en'><title>x</title>")
        == b"<HEAD lang='en'>" + TAG + b"<title>x</title>"
    )
    assert (
        with_reporter(b"<!doctype html><html lang='en'><body>x")
        == b"<!doctype html><html lang='en'>" + TAG + b"<body>x"
    )
    assert with_reporter(b"<p>bare</p>") == TAG + b"<p>bare</p>"
    assert b'nonce="n0nce"' in with_reporter(PAGE, "n0nce")


# --- What the app sees ---------------------------------------------------------


def test_the_app_sees_its_own_page_calling_it_at_its_own_address():
    async def check(get, address, upstream, seen):
        _, body = await get(
            "/echo",
            **{
                "Sec-Fetch-Site": "same-origin",
                "Referer": address + "/",
                "X-Forwarded-For": "203.0.113.9",
            },
        )
        assert json.loads(body) == {
            "host": upstream.removeprefix("http://"),
            "origin": upstream,
            "cookie": None,
            "forwarded": None,
            "site": None,
            "referer": None,
        }

    _through_relay(check)


def test_what_the_person_does_beside_a_session_is_noted_and_kept_from_the_app():
    origins = RequestOrigins()

    async def check(get, address, upstream, seen):
        await get("/echo", "POST", Origin=address, **{BESIDE_HEADER: "w1 chat"})
        await get("/echo", "POST", Origin=address, **{BESIDE_HEADER: "w2 "})
        await get("/echo", "POST", Origin=address)
        assert not any(BESIDE_HEADER in request.headers for request in seen)
        acts = origins._acts["notes"]
        assert [(act.window, act.session_id) for act in acts] == [
            ("w1", "chat"),
            ("w2", None),
        ]
        assert all(act.start <= act.end for act in acts)

    _through_relay(check, origins=origins)


def test_a_redirect_stays_at_the_relays_address():
    async def check(get, address, upstream, seen):
        response, _ = await get("/go")
        assert response.status == 302
        assert response.headers["Location"] == address + "/next"

    _through_relay(check)


# --- Only the relay's own page may call it ---------------------------------------


def test_another_page_cannot_reach_the_app_through_the_relay():
    async def check(get, address, upstream, seen):
        refused = [
            await get("/echo", "POST", Origin="https://evil.example"),
            await get("/echo", "POST", Origin=upstream),
            await get("/echo", "POST"),  # a change with no origin
            await get(
                "/echo", **{"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"}
            ),
            await get(
                "/echo", **{"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors"}
            ),
            await get("/echo", Host="evil.example"),
        ]
        assert [response.status for response, _ in refused] == [403] * 6
        assert seen == []  # none of them reached the app

        # Its own page's change, and CraftBot's frame loading the page.
        response, _ = await get("/echo", "POST", Origin=address)
        assert response.status == 200
        response, _ = await get(
            "/",
            **BROWSER,
            **{"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate"},
        )
        assert response.status == 200 and len(seen) == 2

    _through_relay(check)


# --- Framing and sign-in ---------------------------------------------------------


def test_the_relayed_page_is_framed_by_craftbot_whatever_the_app_allows():
    async def check(get, address, upstream, seen):
        response, _ = await get("/", **BROWSER)
        assert response.headers["Content-Security-Policy"] == (
            "script-src 'self'; frame-ancestors 'self' http://127.0.0.1:* http://localhost:*"
        )
        assert "X-Frame-Options" not in response.headers

    _through_relay(check)


def test_a_sign_in_cookie_is_kept_at_the_relays_address():
    async def check(get, address, upstream, seen):
        response, _ = await get("/sign-in")
        assert response.headers["Set-Cookie"] == (
            MINE + "session=abc; Path=/; HttpOnly; SameSite=Lax; Max-Age=60"
        )

    _through_relay(check)


def test_an_app_gets_its_own_cookies_and_no_other_apps():
    other = ViewRelay("http://127.0.0.1:1", (0,), "bank", None).prefix
    assert other != MINE

    async def check(get, address, upstream, seen):
        # A browser sends every cookie of this machine to every port of it.
        _, body = await get(
            "/echo",
            Cookie=f'{other}session=theirs; {MINE}session=abc; pref=1; {MINE}t={{"a":1}}',
        )
        assert json.loads(body)["cookie"] == 'session=abc; t={"a":1}'
        _, body = await get("/echo", Cookie=f"{other}session=theirs; pref=1")
        assert json.loads(body)["cookie"] is None

    _through_relay(check)


# --- Pages, and what is not one ----------------------------------------------------


def _pages():
    """An app whose answers each differ in one way from a plain page."""

    def page(body=PAGE, **headers):
        async def answer(request):
            return web.Response(
                body=body,
                headers={
                    "Content-Type": "text/html",
                    **{k.replace("_", "-"): v for k, v in headers.items()},
                },
            )

        return answer

    async def away(request):
        # Written as is: the longer port may be past the highest one.
        return web.Response(
            status=302, headers={"Location": f"http://{request.host}9/x"}
        )

    async def cut(request):
        response = web.StreamResponse(headers={"Content-Length": "1000"})
        await response.prepare(request)
        await response.write(b"start")
        request.transport.close()
        return response

    app = web.Application()
    app.router.add_get("/plain", page())
    app.router.add_get("/file", page(Content_Disposition="attachment; filename=r.html"))
    app.router.add_get("/gzip", page(gzip.compress(PAGE), Content_Encoding="gzip"))
    app.router.add_get(
        "/policies",
        page(Content_Security_Policy="default-src 'self', Frame-Ancestors 'none'"),
    )
    app.router.add_get("/away", away)
    app.router.add_get("/cut", cut)
    app.router.add_post("/form", page(b"saved"))
    return app


def test_only_a_page_being_opened_gets_the_reporter():
    async def check(get, address, upstream, seen):
        async def has_reporter(path, **headers):
            return TAG in (await get(path, **BROWSER, **headers))[1]

        assert await has_reporter("/plain", **{"Sec-Fetch-Dest": "iframe"})
        assert await has_reporter("/gzip")
        assert not await has_reporter("/plain", **{"Sec-Fetch-Dest": "empty"})
        assert not await has_reporter("/file")

    _through_relay(check, _pages())


def test_every_policy_of_a_page_lets_craftbot_frame_it():
    async def check(get, address, upstream, seen):
        response, _ = await get("/policies", **BROWSER)
        allowed = framework_view_relay.FRAME_ANCESTORS
        assert response.headers["Content-Security-Policy"] == (
            f"default-src 'self'; {allowed}, {allowed}"
        )

    _through_relay(check, _pages())


def test_a_redirect_to_another_port_is_left_alone():
    async def check(get, address, upstream, seen):
        response, _ = await get("/away")
        assert response.headers["Location"] == f"{upstream}9/x"

    _through_relay(check, _pages())


def test_a_form_of_a_page_without_referrer_is_the_pages_own():
    async def check(get, address, upstream, seen):
        async def post(site):
            headers = {"Origin": "null", "Sec-Fetch-Site": site}
            return (await get("/form", "POST", **headers))[0].status

        assert await post("same-origin") == 200
        assert await post("cross-site") == 403

    _through_relay(check, _pages())


def test_an_answer_that_breaks_off_is_cut_not_finished_with_an_error_page():
    async def check(get, address, upstream, seen):
        with pytest.raises(aiohttp.ClientError):
            await get("/cut")

    _through_relay(check, _pages())


# --- Streams and WebSockets ----------------------------------------------------------


def _streams(live: list):
    """An app with a stream it never writes to again, and a WebSocket."""

    async def events(request):
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        await response.write(b"data: hi\n\n")
        live.append(request)
        try:
            await asyncio.sleep(60)
        finally:
            live.remove(request)
        return response

    async def socket(request):
        ws = web.WebSocketResponse(max_msg_size=0)
        await ws.prepare(request)
        async for message in ws:
            if message.data == "bye":
                await ws.close(code=4001)
            else:
                await ws.send_str(str(len(message.data)))
        return ws

    async def ok(request):
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_get("/events", events)
    app.router.add_get("/ws", socket)
    app.router.add_get("/ok", ok)
    return app


def _with_streams(check):
    async def run():
        live = []
        runner = web.AppRunner(
            _streams(live), handler_cancellation=True, shutdown_timeout=1
        )
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        relay = ViewRelay(f"http://127.0.0.1:{port}", (0,), "notes", RequestOrigins())
        await relay.start()
        try:
            async with aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=0)
            ) as session:
                await check(relay, session, f"http://127.0.0.1:{relay.bound}", live)
        finally:
            await relay.stop()
            await runner.cleanup()

    asyncio.run(run())


def test_stopping_a_relay_ends_its_open_streams():
    async def check(relay, session, address, live):
        events = await session.get(address + "/events")
        await events.content.readline()
        socket = await session.ws_connect(address + "/ws", headers={"Origin": address})
        listening = asyncio.create_task(socket.receive())
        # It used to wait minutes for these to end by themselves.
        await asyncio.wait_for(relay.stop(), 5)
        assert (await asyncio.wait_for(listening, 5)).type is aiohttp.WSMsgType.CLOSE

    _with_streams(check)


def test_streams_the_browser_left_end_and_hold_nothing_up():
    async def check(relay, session, address, live):
        opened = [await session.get(address + "/events") for _ in range(110)]
        # More open streams than a client's usual limit of 100 connections.
        async with session.get(address + "/ok") as response:
            assert await asyncio.wait_for(response.text(), 5) == "ok"
        for response in opened:
            response.close()
        for _ in range(100):
            if not live:
                break
            await asyncio.sleep(0.05)
        assert live == []

    _with_streams(check)


def test_a_websocket_carries_large_messages_and_the_apps_close_code():
    async def check(relay, session, address, live):
        async with session.ws_connect(
            address + "/ws", headers={"Origin": address}
        ) as socket:
            await socket.send_str("x" * (5 * 1024 * 1024))
            assert await socket.receive_str(timeout=10) == str(5 * 1024 * 1024)
            await socket.send_str("bye")
            await socket.receive(timeout=5)
            assert socket.close_code == 4001

    _with_streams(check)


# --- One relay per app, at one address for good -------------------------------------


class _Store:
    def __init__(self):
        self.rows = {}

    def get(self, kind, key):
        return self.rows.get((kind, key))

    def put(self, kind, key, value):
        self.rows[(kind, key)] = value

    def all(self, kind):
        return [value for (row, _), value in self.rows.items() if row == kind]


LOCAL = {"path": "C:/apps/notes", "id": "notes", "status": "running", "port": 59001}
HOSTED = {
    "path": "https://notes.example",
    "id": "hosted",
    "status": "running",
    "url": "https://notes.example",
    "connection": {"origin": "https://notes.example"},
}


def test_which_apps_have_a_page_to_show():
    assert app_address(LOCAL) == "http://127.0.0.1:59001"
    assert (
        app_address({**LOCAL, "url": "http://localhost:59002"})
        == "http://127.0.0.1:59002"
    )
    assert app_address({**LOCAL, "status": "unreachable"}) == "http://127.0.0.1:59001"
    assert app_address(HOSTED) == "https://notes.example"
    for row in (
        {**LOCAL, "status": "stopped"},
        {**LOCAL, "status": "missing"},
        {**LOCAL, "separateView": True},
        {**LOCAL, "port": None},
        {**LOCAL, "url": "http://192.168.1.5:59001"},
    ):
        assert app_address(row) is None


def test_each_app_keeps_one_relay_address(monkeypatch, tmp_path):
    monkeypatch.setattr(
        framework_view_relay.framework,
        "configured_cli",
        lambda: SimpleNamespace(home=tmp_path),
    )
    store = _Store()

    async def run():
        views = FrameworkViews(SimpleNamespace(store=store, origins=None))
        first = await views.sync(
            [LOCAL, HOSTED, {**LOCAL, "id": "off", "status": "stopped"}]
        )
        assert set(first) == {
            ("C:/apps/notes", "notes"),
            ("https://notes.example", "hosted"),
        }

        # The app moved to another port: same relay, same address, new target.
        again = await views.sync([{**LOCAL, "port": 59009}, HOSTED])
        assert again == first
        assert (
            views.relays[("C:/apps/notes", "notes")].upstream
            == "http://127.0.0.1:59009"
        )

        # A stopped app's relay is retired; the others stay.
        left = await views.sync([{**LOCAL, "status": "stopped"}, HOSTED])
        assert set(left) == {("https://notes.example", "hosted")}
        await views.close()

        # After a restart each app is at the address it had.
        restarted = FrameworkViews(SimpleNamespace(store=store, origins=None))
        assert await restarted.sync([LOCAL, HOSTED]) == first
        await restarted.close()
        # Nothing starts again once CraftBot is closing.
        assert await restarted.sync([LOCAL]) == {}

    asyncio.run(run())


def test_an_app_returns_to_its_port_after_something_else_held_it(monkeypatch, tmp_path):
    monkeypatch.setattr(
        framework_view_relay.framework,
        "configured_cli",
        lambda: SimpleNamespace(home=tmp_path),
    )
    host = SimpleNamespace(store=_Store(), origins=None)

    async def shown():
        views = FrameworkViews(host)
        try:
            return (await views.sync([LOCAL]))[("C:/apps/notes", "notes")]
        finally:
            await views.close()

    usual = asyncio.run(shown())
    with socket.socket() as held:
        held.bind(("127.0.0.1", int(usual.rsplit(":", 1)[1])))
        held.listen()
        meanwhile = asyncio.run(shown())
    assert meanwhile != usual
    assert 27100 <= int(meanwhile.rsplit(":", 1)[1]) < 27900
    assert asyncio.run(shown()) == usual


def test_an_app_is_not_given_another_apps_port():
    first, second, *_ = relay_ports("notes", None, set())

    assert relay_ports("notes", None, {first})[0] == second
    assert relay_ports("notes", first, {first})[:2] == [first, second]


# --- The app list tells the UI where to frame each app -----------------------------


def _published(monkeypatch, sync):
    """The app list the browser receives for [LOCAL, a stopped app]."""
    from unittest.mock import AsyncMock

    from app.agent_app import thumbnails
    from app.ui_layer.adapters.browser_adapter import BrowserAdapter

    monkeypatch.setattr(thumbnails, "keep_current", lambda apps, republish: None)

    async def snapshot():
        return {"attachments": []}

    browser = BrowserAdapter.__new__(BrowserAdapter)
    browser._broadcast = AsyncMock()
    browser._framework_host = SimpleNamespace(
        snapshot=snapshot,
        store=SimpleNamespace(all=lambda kind: []),
        views=SimpleNamespace(sync=sync),
    )
    stopped = {**LOCAL, "id": "off", "status": "stopped"}
    result = {"status": "success", "data": {"apps": [LOCAL, stopped], "connected": []}}
    asyncio.run(browser._publish_framework_app_list(result, 1))
    return browser._broadcast.call_args.args[0]["data"]["data"]["apps"]


def test_the_app_list_names_the_relay_of_each_app_that_has_one(monkeypatch):
    async def sync(rows):
        return {(LOCAL["path"], LOCAL["id"]): "http://127.0.0.1:27150"}

    shown, stopped = _published(monkeypatch, sync)

    assert shown["viewUrl"] == "http://127.0.0.1:27150"
    assert shown["port"] == LOCAL["port"]  # its own address stays in the list
    assert stopped["viewUrl"] is None


def test_the_terminal_edition_starts_no_relays(monkeypatch):
    from app import edition

    monkeypatch.setattr(edition, "is_terminal", lambda: True)

    async def sync(rows):
        raise AssertionError("nothing there frames an app")

    assert all(app["viewUrl"] is None for app in _published(monkeypatch, sync))


def test_the_app_list_still_arrives_when_relays_cannot_start(monkeypatch):
    async def sync(rows):
        raise OSError("no ports")

    apps = _published(monkeypatch, sync)

    assert [app["id"] for app in apps] == ["notes", "off"]
    assert all(app["viewUrl"] is None for app in apps)
