"""The door a phone comes in through.

CraftBot's interface answers this computer only (app/ui_layer/adapters/
ws_auth.py). This relay listens on this computer too; the phone's address, a
tunnel or the user's own, leads to it. It lets a request through when it
comes from a phone that signed in with its key (keys.py), and tells the
interface which phone it is. Everyone else gets the page that asks for a code, and nothing more.

A phone keeps CraftBot at the address it started with. When the computer has a
new one, the phone's own page asks here from the old one (sw.js), so its
session comes in a header and not in a cookie.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from typing import TYPE_CHECKING, Any, Dict, Optional, Set, Tuple
from urllib.parse import urlsplit

from yarl import URL

from app.agent_app.sharing import LanRelay
from app.phone import pages, push
from app.phone.devices import SESSION_LIFETIME_S, Device
from app.phone.keys import Challenges, is_public_key, is_signed

if TYPE_CHECKING:
    from app.phone.access import PhoneAccess

#: Tells the interface which phone a request comes from. Only the relay sets
#: it: one that a caller sends is dropped.
DEVICE_HEADER = "X-CraftBot-Phone"

# __Host-: another site under the tunnel's domain cannot set it.
COOKIE = "__Host-craftbot_phone"
#: Carries the session of a phone whose page is at an earlier address. Only
#: that page has it, so what comes with it is the phone's own.
SESSION_HEADER = "X-CraftBot-Session"
#: The same for a WebSocket, which has no headers of its own: a ticket in its
#: address, which works once.
SOCKET_TICKET = "phone_ticket"
_SOCKET_TICKET_S = 30
#: On an answer that asks the phone to sign in.
SIGN_IN_HEADER = "X-CraftBot-Sign-In"
# Any page may ask these: the answer is a question, or needs the phone's key.
_OPEN_PATHS = frozenset({"/phone/challenge", "/phone/session"})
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
        self._challenges = Challenges()
        # Ticket of a WebSocket -> its phone, and when it ends.
        self._socket_tickets: Dict[str, Tuple[str, float]] = {}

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
            # session. It may: without a valid one the answer is no.
            return web.Response(status=204)
        away = request.headers.get(SESSION_HEADER)
        ticket = request.query.get(SOCKET_TICKET) if request.path == "/ws" else None
        if ticket is not None:
            device = self._ticket_device(ticket)
        elif away is not None:
            device = self._store.authenticate(away)
        else:
            device = self._store.authenticate(
                _cookie_value(request.headers.get("Cookie", ""))
            )
        request["away"] = device is not None and (away or ticket) is not None
        if request.path == "/phone" or request.path.startswith("/phone/"):
            return await self._own_page(request, device)
        if device is None:
            if away is not None:
                return self._removed()
            if "text/html" in request.headers.get("Accept", ""):
                raise web.HTTPSeeOther(
                    URL("/phone/pair").with_query(to=str(request.rel_url))
                )
            return self._sign_in_first()
        websocket = request.headers.get("Upgrade", "").lower() == "websocket"
        if (
            websocket or request.method not in ("GET", "HEAD")
        ) and not self._own_origin(request):
            return web.Response(status=403, text="Not allowed from another site.")
        request["device"] = device
        task = asyncio.current_task()
        tasks = self._by_device.setdefault(device.id, set())
        tasks.add(task)
        try:
            return await super()._handle(request)
        finally:
            tasks.discard(task)

    def _sign_in_first(self):
        from aiohttp import web

        return web.Response(
            status=401,
            text="This phone is not signed in.",
            headers={SIGN_IN_HEADER: "1"},
        )

    def _removed(self):
        """For a page at an earlier address, where no code can be entered. Its
        worker signs in first, and shows this when it cannot."""
        text, headers = pages.removed_page()
        return self._html(text, {**headers, SIGN_IN_HEADER: "1"}, status=401)

    def _new_socket_ticket(self, device: Device) -> str:
        now = time.monotonic()
        ticket = secrets.token_urlsafe(32)
        self._socket_tickets = {
            k: t for k, t in self._socket_tickets.items() if t[1] > now
        }
        self._socket_tickets[ticket] = (device.id, now + _SOCKET_TICKET_S)
        return ticket

    def _ticket_device(self, ticket: str) -> Optional[Device]:
        device_id, until = self._socket_tickets.pop(ticket, ("", 0.0))
        return self._store.get(device_id) if until > time.monotonic() else None

    def _own_origin(self, request) -> bool:
        if request.get("away"):
            return True
        return bool(self.origin) and request.headers.get("Origin") == self.origin

    async def _prepare(self, request, response) -> None:
        origin = request.headers.get("Origin")
        if not origin or not (
            _is_preflight(request)
            or SESSION_HEADER in request.headers
            or request.path in _OPEN_PATHS
        ):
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
            request, drop=(*drop, DEVICE_HEADER.lower(), SESSION_HEADER.lower())
        )
        headers[DEVICE_HEADER] = request["device"].id
        return headers

    def _response_headers(self, request, headers):
        yield from super()._response_headers(request, headers)
        yield "X-CraftBot", "1"  # the service worker: this is still the place
        yield "Referrer-Policy", "same-origin"
        yield "X-Robots-Tag", "noindex"

    # ── The relay's own pages ───────────────────────────────────────────

    async def _own_page(self, request, device: Optional[Device]):
        from aiohttp import web

        name = request.path[len("/phone/") :]
        if request.method == "GET":
            if name == "enter":
                if device is None:
                    return self._html(*pages.enter_page())
                raise web.HTTPSeeOther(local_path(request.query.get("to")))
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
            if device is None and SESSION_HEADER in request.headers:
                return self._removed()
            if name in ("pair", "") and device is None:
                return self._html(*pages.pair_page())
            if device is None:
                raise web.HTTPSeeOther("/phone/pair")
            if name == "app.webmanifest":
                return web.json_response(
                    pages.manifest(self._store.new_ticket(device.id)),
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
        data = await self._json(request)
        if name == "challenge":
            return web.json_response({"challenge": self._challenges.new()})
        if name == "session":
            return self._sign_in(request, data)
        if not self._own_origin(request):
            return web.Response(status=403)
        if name in ("pair", "join"):
            return self._connect(request, name, data)
        if device is None:
            return self._sign_in_first()
        if name == "socket":
            url = None
            if request["away"]:
                ticket = self._new_socket_ticket(device)
                scheme = "wss" if self.origin.startswith("https:") else "ws"
                url = (
                    f"{scheme}://{urlsplit(self.origin).netloc}/ws"
                    f"?{SOCKET_TICKET}={ticket}"
                )
            return web.json_response({"url": url})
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

    def _connect(self, request, how: str, data: Dict[str, Any]):
        """Take in a phone with a code, or the page behind its icon with the
        icon's ticket."""
        from aiohttp import web

        public_key = data.get("publicKey")
        if not is_public_key(public_key):
            return web.Response(status=400)
        if how == "pair":
            device = self._store.pair(
                str(data.get("code") or ""),
                device_name(request.headers.get("User-Agent", "")),
                str(public_key),
            )
        else:
            device = self._store.join(str(data.get("ticket") or ""), str(public_key))
        if device is None:
            return web.Response(status=403)
        if how == "pair":
            self._access.paired()
        return self._signed_in(
            request,
            device.id,
            {"device": device.id, "notifications": device.subscription is not None},
        )

    def _sign_in(self, request, data: Dict[str, Any]):
        """A phone proves with its key that it is the one (keys.py)."""
        from aiohttp import web

        device = self._store.get(str(data.get("device") or ""))
        challenge = str(data.get("challenge") or "")
        signature = str(data.get("signature") or "")
        if not self._challenges.is_open(challenge):
            return web.Response(status=400)
        if (
            device is None
            or not any(
                is_signed(key, signature, self.origin, challenge)
                for key in device.public_keys
            )
            or not self._challenges.answer(challenge)
        ):
            return web.Response(status=403)
        return self._signed_in(request, device.id, {})

    def _signed_in(self, request, device_id: str, answer: Dict[str, Any]):
        """Give the phone its session: a cookie, which no script sees, or in
        the answer when its page is at an earlier address."""
        from aiohttp import web

        session = self._store.new_session(device_id)
        answer = {**answer, "seconds": SESSION_LIFETIME_S}
        headers = {"Cache-Control": "no-store"}
        if request.headers.get("Origin") == self.origin:
            headers["Set-Cookie"] = (
                f"{COOKIE}={session}; Path=/; Max-Age={SESSION_LIFETIME_S}; "
                "Secure; HttpOnly; SameSite=Lax"
            )
        else:
            answer["session"] = session
        return web.json_response(answer, headers=headers)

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
