"""A share link presents an unchanged app to its visitor and nobody else."""

import asyncio
import json

import aiohttp
from aiohttp import web

from app.agent_app.framework_sharing import ShareGateway


def _app():
    async def identity(request):
        return web.json_response({"a2app": True, "app": {"id": "notes"}})

    async def echo(request):
        names = ("Host", "Origin", "Cookie", "Referer", "X-Forwarded-For")
        return web.json_response({name: request.headers.get(name) for name in names})

    async def go(request):
        raise web.HTTPFound(location=f"http://{request.host}/next")

    async def socket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for message in ws:
            await ws.send_str(message.data)
        return ws

    app = web.Application()
    app.router.add_get("/api/_a2app", identity)
    app.router.add_get("/echo", echo)
    app.router.add_get("/go", go)
    app.router.add_get("/ws", socket)
    return app


def test_a_visitor_with_the_link_reaches_the_app_until_it_is_closed():
    async def run():
        runner = web.AppRunner(_app(), shutdown_timeout=1)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        gateway = ShareGateway(port, "notes")
        origin = f"http://127.0.0.1:{await gateway.start()}"
        async with aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar()
        ) as session:

            async def get(path, **headers):
                async with session.get(
                    origin + path, headers=headers, allow_redirects=False
                ) as response:
                    return response, await response.read()

            assert (await get("/echo"))[0].status == 403  # not open yet
            gateway.origin = origin
            assert (await get("/echo"))[0].status == 401
            opened, _ = await get(f"/echo?a2app_share={gateway.secret}")
            assert opened.status == 303
            visit = f"{gateway.cookie}={opened.cookies[gateway.cookie].value}"

            _, body = await get(
                "/echo",
                Cookie=visit + '; filter={"a":1}',
                Referer=origin + "/",
                **{"X-Forwarded-For": "203.0.113.9"},
            )
            assert json.loads(body) == {
                "Host": f"127.0.0.1:{port}",
                "Origin": f"http://127.0.0.1:{port}",
                "Cookie": 'filter={"a":1}',
                "Referer": None,
                "X-Forwarded-For": None,
            }
            response, _ = await get("/go", Cookie=visit)
            assert response.headers["Location"] == origin + "/next"
            assert response.headers["Referrer-Policy"] == "no-referrer"

            socket = await session.ws_connect(
                origin + "/ws", headers={"Cookie": visit, "Origin": origin}
            )
            await socket.send_str("hi")
            assert await socket.receive_str(timeout=5) == "hi"
            listening = asyncio.create_task(socket.receive())
            await asyncio.wait_for(gateway.stop(), 5)
            assert (await listening).type is aiohttp.WSMsgType.CLOSE
        await runner.cleanup()

    asyncio.run(run())
