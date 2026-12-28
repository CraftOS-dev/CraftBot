"""The door a phone comes in through.

CraftBot's interface answers this computer only (app/ui_layer/adapters/
ws_auth.py). This relay listens on this computer too; the phone's address, a
tunnel or the user's own, leads to it. It lets a request through when it
carries the key of a connected phone, and tells the interface which phone it
is. Everyone else gets the page that asks for a code, and nothing more.

A phone keeps CraftBot at the address it started with. When the computer has a
new one, the phone's own page asks here from the old one (sw.js), so its key
comes in a header and not in a cookie.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any, Dict, Optional, Set, Tuple
from urllib.parse import urlsplit

from app.agent_app.sharing import LanRelay
from app.phone import pages, push
from app.phone.devices import Device

if TYPE_CHECKING:
    from app.phone.access import PhoneAccess

#: Tells the interface which phone a request comes from. Only the relay sets
#: it: one that a caller sends is dropped.
DEVICE_HEADER = "X-CraftBot-Phone"

# __Host-: another site under the tunnel's domain cannot set it.
COOKIE = "__Host-craftbot_phone"
#: Carries the key of a phone whose page is at an earlier address. Only that
#: page knows the key, so what comes with it is the phone's own.
KEY_HEADER = "X-CraftBot-Key"
#: The same for a WebSocket, which has no headers of its own.
KEY_PROTOCOL = "craftbot-key."
# 400 days, the longest a browser keeps one. Every visit starts it again.
_COOKIE_AGE_S = 400 * 24 * 3600
_MAX_BODY = 16 * 1024


def device_name(user_agent: str) -> str:
    """What to call a phone in the list, from what its browser says."""
    for mark, name in (
        ("iPhone", "iPhone"),
        ("iPad", "iPad"),
        ("Android", "Android"),
        ("Macintosh", "Mac"),
        ("Windows", "Windows"),
        ("Linux", "Linux"),
    ):
        if mark in user_agent:
            return name
    return "Phone"


def _cookie_value(header: str) -> str:
    """The phone's key in a Cookie header. Read by hand: one odd cookie of
    another page makes a strict parser drop them all."""
    for pair in header.split(";"):
        name, _, value = pair.strip().partition("=")
        if name == COOKIE:
            return value
    return ""


def _carried_key(request) -> str:
    """The key a page at an earlier address sent along."""
    key = request.headers.get(KEY_HEADER, "")
    offered = request.headers.get("Sec-WebSocket-Protocol", "").split(",")
    for protocol in offered:
        if protocol.strip().startswith(KEY_PROTOCOL):
            key = protocol.strip()[len(KEY_PROTOCOL) :]
    return key


def _is_preflight(request) -> bool:
    return (
        request.method == "OPTIONS"
        and "Access-Control-Request-Method" in request.headers
    )


def local_path(value: Optional[str]) -> str:
    """``value`` when it is a page of this site, else the start page."""
    value = value or "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or not value.startswith("/"):
        return "/"
    # "//host" and "/\host" lead to another site in a browser.
    return "/" if value[1:2] in ("/", "\\") else value


class PhoneRelay(LanRelay):
    def __init__(self, access: "PhoneAccess", ports, upstream: str) -> None:
        super().__init__("127.0.0.1", ports, upstream)
        self._access = access
        self._store = access.store
        #: The address phones use; requests that change something must come
        #: from a page of it.
        self.origin = ""
        # Requests being answered, by phone.
        self._by_device: Dict[str, Set[asyncio.Task]] = {}

    def disconnect(self, device_id: str) -> None:
        """End everything a phone has open. Safe from any thread."""
        loop = self._loop

        def cancel() -> None:
            for task in list(self._by_device.get(device_id, ())):
                task.cancel()

        if loop is not None:
            loop.call_soon_threadsafe(cancel)

    # ── Who may pass ────────────────────────────────────────────────────

    async def _handle(self, request):
        from aiohttp import web

        if _is_preflight(request):
            # A browser asks whether a page of another address may send its
            # key. It may: without a valid one the answer is no.
            return web.Response(status=204)
        away = _carried_key(request)
        key = away or _cookie_value(request.headers.get("Cookie", ""))
        device = self._store.authenticate(key)
        request["away"] = bool(away and device)
        if away and device is None and not request.path.startswith("/phone/icon-"):
            return self._html(*pages.removed_page(), status=401)
        if request.path == "/phone" or request.path.startswith("/phone/"):
            return await self._own_page(request, device, key)
        if device is None:
            if "text/html" in request.headers.get("Accept", ""):
                raise web.HTTPSeeOther("/phone/pair")
            return web.Response(status=401, text="This phone is not connected.")
        websocket = request.headers.get("Upgrade", "").lower() == "websocket"
        if (
            websocket or request.method not in ("GET", "HEAD")
        ) and not self._own_origin(request):
            return web.Response(status=403, text="Not allowed from another site.")
        request["device"], request["key"] = device, key
        task = asyncio.current_task()
        tasks = self._by_device.setdefault(device.id, set())
        tasks.add(task)
        try:
            return await super()._handle(request)
        finally:
            tasks.discard(task)

    def _own_origin(self, request) -> bool:
        if request.get("away"):
            return True
        return bool(self.origin) and request.headers.get("Origin") == self.origin

    async def _prepare(self, request, response) -> None:
        origin = request.headers.get("Origin")
        if not origin or not (_is_preflight(request) or _carried_key(request)):
            return
        headers = response.headers
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Expose-Headers"] = "*"
        headers["Vary"] = ", ".join(filter(None, (headers.get("Vary"), "Origin")))
        if _is_preflight(request):
            asked = request.headers
            headers["Access-Control-Allow-Methods"] = asked[
                "Access-Control-Request-Method"
            ]
            headers["Access-Control-Allow-Headers"] = asked.get(
                "Access-Control-Request-Headers", ""
            )
            headers["Access-Control-Max-Age"] = "86400"

    # ── What is passed on ───────────────────────────────────────────────

    def _upstream_cookie(self, name: str) -> Optional[str]:
        return None if name == COOKIE else name

    def _forward_headers(self, request, drop=()) -> Dict[str, str]:
        headers = super()._forward_headers(
            request, drop=(*drop, DEVICE_HEADER.lower(), KEY_HEADER.lower())
        )
        headers[DEVICE_HEADER] = request["device"].id
        return headers

    def _protocols(self, request) -> Tuple[str, ...]:
        offered = super()._protocols(request)
        return tuple(p for p in offered if not p.startswith(KEY_PROTOCOL))

    def _response_headers(self, request, headers):
        yield from super()._response_headers(request, headers)
        yield "X-CraftBot", "1"  # the service worker: this is still the place
        yield "Referrer-Policy", "same-origin"
        yield "X-Robots-Tag", "noindex"
        if not request["away"] and headers.get("Content-Type", "").startswith(
            "text/html"
        ):
            yield "Set-Cookie", self._cookie(request["key"])

    @staticmethod
    def _cookie(key: str) -> str:
        return (
            f"{COOKIE}={key}; Path=/; Max-Age={_COOKIE_AGE_S}; "
            "Secure; HttpOnly; SameSite=Lax"
        )

    # ── The relay's own pages ───────────────────────────────────────────

    async def _own_page(self, request, device: Optional[Device], key: str):
        from aiohttp import web

        name = request.path[len("/phone/") :]
        if request.method == "GET":
            if name == "enter":
                return self._enter(request)
            if name == "sw.js":
                return web.Response(
                    text=pages.service_worker(),
                    content_type="text/javascript",
                    headers={
                        "Service-Worker-Allowed": "/",
                        "Cache-Control": "no-cache",
                    },
                )
            if name in {f"icon-{size}.png" for size in pages.ICON_SIZES}:
                return self._file(f"assets/{name}", {"Cache-Control": "max-age=86400"})
            if name in ("pair", "") and device is None:
                return self._html(*pages.pair_page())
            if device is None:
                raise web.HTTPSeeOther("/phone/pair")
            if name == "app.webmanifest":
                return web.json_response(
                    pages.manifest(key),
                    content_type="application/manifest+json",
                    headers={"Cache-Control": "no-store"},
                )
            if name == "welcome":
                return self._html(
                    *pages.welcome_page(push.public_key(self._store.sender_key))
                )
            raise web.HTTPSeeOther("/phone/welcome")
        if request.method != "POST":
            return web.Response(status=405)
        if not self._own_origin(request):
            return web.Response(status=403)
        data = await self._json(request)
        if name == "pair":
            return self._pair(request, data)
        if device is None:
            return web.Response(status=401)
        if name == "subscription":
            subscription = push.Subscription.from_dict(data)
            if subscription is None:
                return web.Response(status=400)
            self._access.subscribed(device.id, subscription)
            return web.json_response({})
        if name == "test":
            self._access.send_test(device.id)
            return web.json_response({})
        return web.Response(status=404)

    async def _json(self, request) -> Dict[str, Any]:
        if (request.content_length or 0) > _MAX_BODY:
            return {}
        try:
            data = json.loads(await request.content.read(_MAX_BODY))
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _pair(self, request, data: Dict[str, Any]):
        from aiohttp import web

        code = data.get("code")
        key = self._store.pair(
            code if isinstance(code, str) else "",
            device_name(request.headers.get("User-Agent", "")),
        )
        if key is None:
            return web.Response(status=403)
        self._access.paired()
        return web.json_response({}, headers={"Set-Cookie": self._cookie(key)})

    def _enter(self, request):
        """Let a phone in with the key in the address: from its home screen,
        or from a notification that names a new address of this computer."""
        from aiohttp import web

        key = request.query.get("k", "")
        device = self._store.authenticate(key)
        if device is None:
            raise web.HTTPSeeOther("/phone/pair")
        to = local_path(request.query.get("to"))
        if request.query.get("home") and device.subscription is None:
            # The first start from an iPhone's home screen: only there can it
            # be asked for notifications.
            to = "/phone/welcome?auto=1"
        raise web.HTTPSeeOther(
            to,
            headers={
                "Set-Cookie": self._cookie(key),
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
            },
        )

    @staticmethod
    def _html(text: str, headers: Dict[str, str], status: int = 200):
        from aiohttp import web

        return web.Response(
            status=status,
            text=text,
            content_type="text/html",
            headers={**headers, "X-CraftBot": "1", "Referrer-Policy": "no-referrer"},
        )

    @staticmethod
    def _file(name: str, headers: Dict[str, str]):
        from aiohttp import web

        return web.FileResponse(pages.ASSETS.parent / name, headers=headers)


def entry_url(origin: str, key: str) -> str:
    """An address that lets one phone in. With ``&to=`` it opens that page."""
    return f"{origin}/phone/enter?k={key}"
