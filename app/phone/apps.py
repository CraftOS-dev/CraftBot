"""Agent Apps on a phone: each one at an https address of its own.

An app runs on this computer and has its own port, which a phone cannot
reach. When the user opens one on a phone, a relay for it and a cloudflared
tunnel to that relay are started. CraftBot on the phone then frames the app at
that address, as it does on the computer.

Only a connected phone gets in: CraftBot gives it a key for the app, and the
relay turns the key into a cookie. For the phone the app is another site inside
CraftBot's page, so the cookies are partitioned, the only kind a browser keeps
there. A browser that keeps none shows the app in a window of its own.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from app.agent_app import framework
from app.agent_app.framework_connections import is_connection
from app.agent_app.framework_store import app_key
from app.agent_app.framework_view_relay import ViewRelay, app_address
from app.agent_app.sharing import TunnelChannel
from app.logger import logger

COOKIE = "__Host-craftbot_app"
ENTER_PATH = "/__craftbot/enter"
#: Answers only a phone that is in: how the page finds out that it is.
_INSIDE_PATH = "/__craftbot/inside"
_FLAGS = "SameSite=None; Secure; Partitioned"

# The cookie is set by now. Go on to the app, or tell CraftBot's page that this
# browser keeps no cookie here.
_ENTER_SCRIPT = """
const refused = () => parent.postMessage({ type: 'craftbot-app-refused' }, '*')
fetch('%s', { cache: 'no-store' }).then(reply => reply.ok ? location.replace('/') : refused(), refused)
"""


class PhoneAppRelay(ViewRelay):
    """One app, for connected phones, at the address of its tunnel."""

    # Its cookies exist only under CraftBot's page, so no other site can use
    # the app by framing it, and CraftBot's address is not known here.
    frame_ancestors = None
    cookie_flags = _FLAGS

    def __init__(self, address: str, key: str, origins: Any) -> None:
        super().__init__(address, (0,), key, origins)
        self.origin = ""
        self._keys: Dict[str, str] = {}  # phone -> its key
        self._by_device: Dict[str, Set[asyncio.Task]] = {}

    def entry(self, device_id: str) -> str:
        """The address that lets one phone in."""
        key = self._keys.setdefault(device_id, secrets.token_urlsafe(32))
        return f"{self.origin}{ENTER_PATH}?k={key}"

    def forget(self, device_id: str) -> None:
        """A phone was removed: end what it has open here."""
        self._keys.pop(device_id, None)
        loop = self._loop

        def cancel() -> None:
            for task in list(self._by_device.get(device_id, ())):
                task.cancel()

        if loop is not None:
            loop.call_soon_threadsafe(cancel)

    def _device(self, key: str) -> Optional[str]:
        for device_id, known in list(self._keys.items()):
            if key and secrets.compare_digest(known.encode(), key.encode()):
                return device_id
        return None

    def _address(self, request) -> Optional[str]:
        host = urlsplit(self.origin).netloc
        return self.origin if host and request.host.lower() == host else None

    async def _handle(self, request):
        from aiohttp import web

        if self._address(request) is None:
            return web.Response(status=403, text="This address shows an app.")
        if request.path == ENTER_PATH:
            return self._enter(request)
        device_id = self._device(request.cookies.get(COOKIE, ""))
        if device_id is None:
            return web.Response(status=401, text="Open this app in CraftBot.")
        if request.path == _INSIDE_PATH:
            return web.Response(status=204)
        if not self.upstream:
            return web.Response(status=502, text="The app is not running.")
        task = asyncio.current_task()
        tasks = self._by_device.setdefault(device_id, set())
        tasks.add(task)
        try:
            return await super()._handle(request)
        finally:
            tasks.discard(task)

    def _enter(self, request):
        from aiohttp import web

        key = request.query.get("k", "")
        if self._device(key) is None:
            return web.Response(status=401, text="Open this app in CraftBot.")
        nonce = secrets.token_urlsafe(16)
        page = (
            '<!DOCTYPE html><meta charset="utf-8">'
            '<meta name="color-scheme" content="light dark">'
            f"<title>{html.escape('CraftBot')}</title>"
            f'<script nonce="{nonce}">{_ENTER_SCRIPT % _INSIDE_PATH}</script>'
        )
        return web.Response(
            text=page,
            content_type="text/html",
            headers={
                "Set-Cookie": f"{COOKIE}={key}; Path=/; HttpOnly; {_FLAGS}",
                "Content-Security-Policy": (
                    f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'"
                ),
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
            },
        )

    def _response_headers(self, request, headers):
        yield from super()._response_headers(request, headers)
        yield "X-Robots-Tag", "noindex"


@dataclass
class _Open:
    relay: PhoneAppRelay
    project: SimpleNamespace  # what the tunnel class knows it by


class PhoneApps:
    def __init__(self, tunnel: TunnelChannel) -> None:
        self._tunnel = tunnel
        self._apps: Dict[Tuple[str, str], _Open] = {}
        self._locks: Dict[Tuple[str, str], asyncio.Lock] = {}
        # Counts how often everything was closed, for an app that was opening.
        self._closed = 0

    async def address(
        self, host: Any, path: str, app_id: str, device_id: str, *, open_it: bool
    ) -> Optional[str]:
        """Where ``device_id`` opens the app. None while it is not open to
        phones; ``open_it`` starts the app and its tunnel when needed."""
        if is_connection(path):
            raise ValueError("An app connected by URL has its own address.")
        key = (path, app_id)
        async with self._locks.setdefault(key, asyncio.Lock()):
            app = self._apps.get(key)
            if app is not None and not await self._tunnel.connected(app.project):
                await self._close(key)  # lost, as after the computer slept
                app = None
            if open_it:
                closed = self._closed
                address = await self._running(host, path, app_id)
                if app is None:
                    app = await self._start(host, key, address)
                    if closed != self._closed:
                        await self._close(key)
                        raise ValueError("Phone access was turned off.")
                app.relay.upstream = address
            return app.relay.entry(device_id) if app else None

    async def _running(self, host: Any, path: str, app_id: str) -> str:
        """The app's own address here, started when it is stopped."""
        row = await host.selected(path, app_id)
        if row["status"] == "stopped":
            started = await framework.change_app_state(
                path, app_id, "start", reason="to open on a phone"
            )
            if started["status"] != "success":
                raise ValueError(started.get("message") or "The app did not start.")
            await host.changed()
            row = await host.selected(path, app_id)
        address = app_address(row)
        if not address:
            raise ValueError("The app has no page to show.")
        return address

    async def _start(self, host: Any, key: Tuple[str, str], address: str) -> _Open:
        cli = await asyncio.to_thread(framework.configured_cli)
        relay = PhoneAppRelay(address, app_key(cli.home, *key), host.origins)
        name = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]
        project = SimpleNamespace(
            id=f"phone-app-{name}",
            path=str(Path(host.store.path).parent / "phone" / name),
        )
        try:
            port = await relay.start()
            origin = await self._tunnel._connect(project, port)
            relay.origin = origin
            if not await self._tunnel.answers(f"{origin}{ENTER_PATH}"):
                logger.warning(f"[PHONE] The address of {key[1]} does not answer yet")
        except BaseException:
            await self._tunnel._disconnect(project)
            await relay.stop()
            raise
        app = self._apps[key] = _Open(relay, project)
        logger.info(f"[PHONE] {key[1]} is open to connected phones: {key[0]}")
        return app

    async def _close(self, key: Tuple[str, str]) -> None:
        app = self._apps.pop(key, None)
        if app is not None:
            await self._tunnel._disconnect(app.project)
            app.relay.origin = ""
            await app.relay.stop()

    async def sync(self, rows: List[Dict[str, Any]]) -> None:
        """Follow the app list: an app can stop, move to another port, or go."""
        listed = {(row["path"], row["id"]): row for row in rows}
        for key, app in list(self._apps.items()):
            row = listed.get(key)
            if row is None:
                async with self._locks.setdefault(key, asyncio.Lock()):
                    await self._close(key)
            else:
                app.relay.upstream = app_address(row) or ""

    def forget(self, device_id: str) -> None:
        for app in self._apps.values():
            app.relay.forget(device_id)

    async def close(self) -> None:
        self._closed += 1
        for key in list(self._apps):
            await self._close(key)
