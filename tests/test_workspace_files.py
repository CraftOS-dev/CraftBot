"""A file that CraftBot gives out can be a web page somebody else wrote. Opened
by its address, it must not run as a page of CraftBot."""

import asyncio

import aiohttp
import pytest
from aiohttp import web

from app.ui_layer.adapters.browser_adapter import _without_rights


@pytest.mark.parametrize(
    "name, fenced",
    [
        ("report.html", True),
        ("drawing.svg", True),
        ("data.xml", True),
        ("notes.txt", True),
        ("photo.png", True),
        ("paper.pdf", False),  # a browser's PDF viewer does not open in a sandbox
    ],
)
def test_a_file_runs_without_craftbots_rights(tmp_path, name, fenced):
    (tmp_path / name).write_bytes(b"x")

    async def give(request):
        return web.FileResponse(tmp_path / request.match_info["name"])

    async def page(request):
        return web.Response(text="<html></html>", content_type="text/html")

    async def run():
        app = web.Application()
        app.on_response_prepare.append(_without_rights)
        app.router.add_get("/api/workspace/{name}", give)
        app.router.add_get("/", page)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            async with aiohttp.ClientSession(f"http://127.0.0.1:{port}") as http:
                policy = (await http.get(f"/api/workspace/{name}")).headers.get(
                    "Content-Security-Policy", ""
                )
                assert policy.startswith("sandbox ") is fenced
                assert "allow-same-origin" not in policy
                # CraftBot's own page keeps everything.
                own = await http.get("/")
                assert "Content-Security-Policy" not in own.headers
        finally:
            await runner.cleanup()

    asyncio.run(run())
