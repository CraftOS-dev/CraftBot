"""CraftBot shows every Agent App through its own relay.

The relay stands between CraftBot's frame and an unchanged app. The app sees
its own page calling it at its own address, exactly as the share gateway
presents it. As the app's page passes through, CraftBot adds one script of its
own to it: the script tells CraftBot's frame what the person has open (the
page's address, title and heading), and a chat message carries that to the
agent. No app, and nothing in the framework, carries any of this: it works for
an app on this machine and for one connected by URL, signed in or not.

The person's browser keeps an app's sign-in and saved state per address, so
each app keeps one relay port for good (the host store remembers it). Cookies
are the exception: a browser shares them between every port of this machine.
So the relay keeps each app's cookies under a name of that app's own, and
neither the app nor its page sees that name.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import zlib
from urllib.parse import urlsplit

from app.agent_app import framework
from app.agent_app.framework_connections import csp_policies, is_connection
from app.agent_app.framework_store import app_key
from app.agent_app.sharing import LanRelay, ShareError, _relocated, logger

REPORTER_PATH = "/__craftbot/view.js"
# On what the person does in the page: the CraftBot window it is shown in and,
# after a space, the session beside it. The relay keeps it from the app.
BESIDE_HEADER = "X-CraftBot-Beside"

# CraftBot's own script, added to the app's page by the relay, before any of
# the app's. First it lets the page read and set its cookies by their own
# names. Then, inside a frame, it reports what is open: on load and whenever
# the address, title or visible heading changes (a burst of changes becomes
# one message), and an empty report when the person leaves the page. CraftBot's
# frame tells it which session is beside the page; it marks the calls the
# person's own actions make with that, so a request the app then sends to
# CraftBot is worked in that session (framework_origins.py).
REPORTER = """(() => {
  if (window.__craftbotView) return;
  window.__craftbotView = true;
  const prefix = __PREFIX__, flags = __FLAGS__;
  const jar = Object.getOwnPropertyDescriptor(Document.prototype, 'cookie');
  Object.defineProperty(document, 'cookie', {
    configurable: true,
    get: () => jar.get.call(document).split('; ')
      .filter(pair => pair.startsWith(prefix)).map(pair => pair.slice(prefix.length)).join('; '),
    set: value => {
      const [pair, ...attributes] = String(value).split(';').map(part => part.trim());
      const kept = attributes.filter(part => !/^(domain|secure|partitioned)\\b/i.test(part));
      jar.set.call(document, [prefix + pair, ...(flags
        ? [...kept.filter(part => !/^samesite\\b/i.test(part)), flags]
        : kept.map(part => /^samesite\\s*=\\s*none$/i.test(part) ? 'SameSite=Lax' : part))].join('; '));
    },
  });
  if (window.parent === window) return;
  const host = (window.location.ancestorOrigins && window.location.ancestorOrigins[0]) || '*';
  let timer = null, last = '';
  const post = view => {
    const key = JSON.stringify(view);
    if (key === last) return;
    last = key;
    window.parent.postMessage({ type: 'craftbot-view', ...view }, host);
  };
  const shown = element => element.checkVisibility
    ? element.checkVisibility({ visibilityProperty: true }) : element.getClientRects().length > 0;
  const report = () => {
    timer = null;
    const { pathname, search, hash } = window.location;
    const heading = [...document.querySelectorAll('h1')].find(shown);
    post({
      route: (pathname === '/' ? '' : pathname) + search + hash,
      title: document.title,
      heading: ((heading && heading.textContent) || '').trim(),
    });
  };
  const schedule = () => { if (timer === null) timer = setTimeout(report, 150); };
  for (const name of ['pushState', 'replaceState']) {
    const change = history[name];
    history[name] = function (...args) {
      const result = change.apply(this, args);
      schedule();
      return result;
    };
  }
  window.addEventListener('hashchange', schedule);
  window.addEventListener('popstate', schedule);
  window.addEventListener('pageshow', schedule);
  window.addEventListener('pagehide', () => {
    clearTimeout(timer);
    timer = null;
    post({ route: '', title: '', heading: '' });
  });
  let beside = '', acted = -Infinity;
  for (const name of ['pointerdown', 'pointerup', 'keydown', 'drop'])
    window.addEventListener(name, event => { if (event.isTrusted) acted = performance.now(); }, true);
  window.addEventListener('message', event => {
    if (event.source === window.parent && (host === '*' || event.origin === host)
        && event.data && event.data.type === 'craftbot-beside') beside = String(event.data.beside || '');
  });
  const marked = (method, url) => {
    if (!beside || /^(get|head|options)$/i.test(method || 'GET')) return false;
    if (performance.now() - acted > 5000) return false;
    try { return new URL(url, document.baseURI).origin === window.location.origin; } catch { return false; }
  };
  const call = window.fetch;
  window.fetch = function (input, init) {
    const request = input instanceof Request ? input : null;
    if (init instanceof Request || !marked((init && init.method) || (request && request.method), request ? request.url : input))
      return call.apply(this, arguments);
    const headers = new Headers((init && init.headers) || (request && request.headers) || undefined);
    headers.set(__BESIDE__, beside);
    return call.call(this, input, { ...init, headers });
  };
  const { open, send } = XMLHttpRequest.prototype;
  const calls = new WeakMap();
  XMLHttpRequest.prototype.open = function (method, url) {
    calls.set(this, [method, url]);
    return open.apply(this, arguments);
  };
  XMLHttpRequest.prototype.send = function () {
    if (marked(...(calls.get(this) || []))) this.setRequestHeader(__BESIDE__, beside);
    return send.apply(this, arguments);
  };
  new MutationObserver(schedule).observe(document.documentElement, {
    subtree: true, childList: true, characterData: true,
    attributes: true, attributeFilter: ['class', 'style', 'hidden', 'open'],
  });
  schedule();
})();
"""

# Who may frame a relayed page: CraftBot's own pages on this machine (the
# framework's default for an app, whatever the app's own address allows).
FRAME_ANCESTORS = "frame-ancestors 'self' http://127.0.0.1:* http://localhost:*"
_HEAD = re.compile(rb"<head[^>]*>", re.IGNORECASE)
_HTML = re.compile(rb"<html[^>]*>|<!doctype[^>]*>", re.IGNORECASE)
_NONCE = re.compile(r"'nonce-([A-Za-z0-9+/_=-]+)'")
# The ports relays listen on, below every system's range for short-lived
# ports so an app's port is still free at the next start.
_FIRST_PORT, _PORTS = 27100, 800


def with_reporter(page: bytes, nonce: str = "") -> bytes:
    """The app's page with CraftBot's reporter as its first script."""
    attribute = f' nonce="{nonce}"' if nonce else ""
    tag = f'<script src="{REPORTER_PATH}"{attribute}></script>'.encode()
    head = _HEAD.search(page)
    if head:
        at = head.end()
    else:
        # No <head>: after the doctype and <html>, which must stay first.
        at = max((m.end() for m in _HTML.finditer(page[:2048])), default=0)
    return page[:at] + tag + page[at:]


def _opens_page(request) -> bool:
    """Whether the browser asked for a page to show, not data for a script."""
    if request.method != "GET":
        return False
    destination = request.headers.get("Sec-Fetch-Dest", "").lower()
    if destination:
        return destination in {"document", "iframe", "frame"}
    return "text/html" in request.headers.get("Accept", "").lower()


class ViewRelay(LanRelay):
    """One app, shown in CraftBot's frame at http://<loopback>:<port>."""

    #: Who may frame its pages; None says nothing about it.
    frame_ancestors: str | None = FRAME_ANCESTORS
    #: What every cookie needs at this address, in place of what the app said.
    cookie_flags = ""

    def __init__(self, address, ports, key, origins):
        # The address the app knows itself by, and is reached at.
        super().__init__("127.0.0.1", ports, address)
        self.key = key
        self.origins = origins
        # What this app's cookies are named after in the browser.
        self.prefix = f"cb_{hashlib.sha256(key.encode()).hexdigest()[:12]}_"

    def _address(self, request) -> str | None:
        """This relay's own address, as the caller used it; None for another
        name that leads here."""
        host = request.host.lower()
        if host in {f"127.0.0.1:{self.bound}", f"localhost:{self.bound}"}:
            return f"http://{host}"
        return None

    def _refusal(self, request):
        """Only this relay's own page may call it, as the app would insist.

        The app refuses a foreign page's requests by their Origin. The relay
        replaces that header with the app's own, so the same check happens
        here, before anything is forwarded.
        """
        from aiohttp import web

        origin = request.headers.get("Origin")
        site = request.headers.get("Sec-Fetch-Site", "").lower()
        # A page that sends no referrer posts its forms with the origin
        # "null"; the browser still says that they come from the page itself.
        own = self._address(request)
        if (
            origin is not None
            and origin.lower() != own
            and not (origin == "null" and site == "same-origin")
        ):
            return web.Response(status=403, text="Refused: not this app's own page.")
        # CraftBot's frame loading the page is a navigation from another
        # origin; every other request must come from the page itself.
        navigation = (
            request.method == "GET"
            and request.headers.get("Sec-Fetch-Mode", "").lower() == "navigate"
        )
        if site not in {"", "same-origin", "none"} and not navigation:
            return web.Response(status=403, text="Refused: not this app's own page.")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin is None:
            return web.Response(status=403, text="A same-origin request is required.")
        return None

    async def _handle(self, request):
        from aiohttp import web

        if self._address(request) is None:
            return web.Response(
                status=403, text="This address shows an app in CraftBot."
            )
        # Before the refusal: CraftBot's page asks for the script to find out
        # whether this browser can reach the relay at all.
        if request.path == REPORTER_PATH:
            return web.Response(
                text=REPORTER.replace("__PREFIX__", json.dumps(self.prefix))
                .replace("__FLAGS__", json.dumps(self.cookie_flags))
                .replace("__BESIDE__", json.dumps(BESIDE_HEADER)),
                content_type="text/javascript",
                headers={"Cache-Control": "no-cache"},
            )
        refusal = self._refusal(request)
        if refusal is not None:
            return refusal
        window, _, session_id = request.headers.get(BESIDE_HEADER, "").partition(" ")
        if not window:
            return await super()._handle(request)
        with self.origins.during(self.key, session_id or None, window=window):
            return await super()._handle(request)

    def _upstream_cookie(self, name):
        return name[len(self.prefix) :] if name.startswith(self.prefix) else None

    def _forward_headers(self, request, drop=()):
        headers = super()._forward_headers(request, (*drop, BESIDE_HEADER.lower()))
        if _opens_page(request):
            # Asked for uncompressed, so the reporter can be added.
            for key in [k for k in headers if k.lower() == "accept-encoding"]:
                del headers[key]
            headers["Accept-Encoding"] = "identity"
        return headers

    def _cookie(self, value: str) -> str:
        """A cookie the app set for its own address, kept at this one."""
        pair, *attributes = [part.strip() for part in value.split(";")]
        kept = [self.prefix + pair]
        for part in attributes:
            attribute, _, setting = part.partition("=")
            attribute = attribute.strip().lower()
            if attribute in {"", "domain", "partitioned", "secure"}:
                continue
            if attribute == "samesite":
                if self.cookie_flags:
                    continue
                if setting.strip().lower() == "none":
                    part = "SameSite=Lax"
            kept.append(part)
        if self.cookie_flags:
            kept.append(self.cookie_flags)
        return "; ".join(kept)

    def _response_headers(self, request, headers):
        for key, value in super()._response_headers(request, headers):
            low = key.lower()
            if low == "x-frame-options":
                continue
            if low in {"location", "content-location"}:
                value = _relocated(
                    value, self.upstream, self._address(request) or self.upstream
                )
            elif low == "set-cookie":
                value = self._cookie(value)
            elif low == "content-security-policy":
                value = ", ".join(
                    "; ".join(
                        [
                            *(
                                directive
                                for directive in policy
                                if directive.split()[0].lower() != "frame-ancestors"
                            ),
                            *([self.frame_ancestors] if self.frame_ancestors else []),
                        ]
                    )
                    for policy in csp_policies(value)
                )
            yield key, value

    async def _respond(self, request, up):
        from aiohttp import web

        encoding = up.headers.get("Content-Encoding", "identity").lower()
        if not (
            _opens_page(request)
            and "text/html" in up.headers.get("Content-Type", "").lower()
            and "attachment" not in up.headers.get("Content-Disposition", "").lower()
            # Some apps compress whatever was asked for.
            and encoding in {"identity", "gzip"}
        ):
            return await super()._respond(request, up)
        body = await up.read()
        if body and encoding == "gzip":
            body = zlib.decompress(body, 16 + zlib.MAX_WBITS)
        if body:
            nonce = _NONCE.search(up.headers.get("Content-Security-Policy", ""))
            body = with_reporter(body, nonce.group(1) if nonce else "")
        resp = web.Response(status=up.status, body=body)
        for key, value in self._response_headers(request, up.headers):
            if key.lower() not in {"content-length", "content-encoding"}:
                resp.headers.add(key, value)
        return resp


def app_address(row: dict) -> str | None:
    """The address an app's page is served at, while it has one to show."""
    if row.get("status") not in {"running", "unreachable"} or row.get("separateView"):
        return None
    if row.get("connection"):
        return row.get("url") if is_connection(row.get("url") or "") else None
    url = row.get("url") or (
        f"http://127.0.0.1:{row['port']}" if row.get("port") else None
    )
    if not url:
        return None
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        return None
    return f"http://127.0.0.1:{parsed.port}" if parsed.port else None


def relay_ports(key: str, saved: int | None, taken: set[int]) -> list[int]:
    """The ports to try for an app: the one it has, then the others from a
    place of its own, leaving out those that belong to other apps."""
    first = int(hashlib.sha256(key.encode()).hexdigest(), 16) % _PORTS
    ports = [_FIRST_PORT + (first + step) % _PORTS for step in range(_PORTS)]
    free = [port for port in ports if port not in taken and port != saved]
    return [saved, *free] if saved else free


class FrameworkViews:
    """The relay each app is framed through, kept in step with the app list."""

    def __init__(self, host):
        self.host = host
        self.relays: dict[tuple[str, str], ViewRelay] = {}
        self._lock = asyncio.Lock()
        self._closed = False

    async def sync(self, rows: list[dict]) -> dict[tuple[str, str], str]:
        """Start and stop relays to match the app list. Returns where CraftBot
        frames each app, by (path, id).

        An app whose relay cannot start is absent, and is framed at its own
        address.
        """
        async with self._lock:
            if self._closed:
                return {}
            wanted = {
                (row["path"], row["id"]): address
                for row in rows
                if (address := app_address(row))
            }
            gone = [key for key in self.relays if key not in wanted]
            await asyncio.gather(*(self.relays.pop(key).stop() for key in gone))
            if not wanted:
                return {}
            cli = await asyncio.to_thread(framework.configured_cli)
            for key, address in wanted.items():
                relay = self.relays.get(key)
                if relay is not None:
                    relay.upstream = address  # the app may have moved ports
                    continue
                try:
                    self.relays[key] = await self._start(
                        app_key(cli.home, *key), address
                    )
                except ShareError as error:
                    logger.warning(f"[AGENT_APP:VIEW] No relay for {key[0]}: {error}")
            return {
                key: f"http://127.0.0.1:{relay.bound}"
                for key, relay in self.relays.items()
            }

    async def _start(self, key: str, address: str) -> ViewRelay:
        store = self.host.store
        saved = (store.get("view", key) or {}).get("port")
        taken = {row.get("port") for row in store.all("view")}
        relay = ViewRelay(
            address, relay_ports(key, saved, taken), key, self.host.origins
        )
        await relay.start()
        if not saved:
            store.put("view", key, {"port": relay.bound})
        elif relay.bound != saved:
            # Something else holds the app's port for now. It keeps its claim
            # to it: the browser holds the app's saved state at that address.
            logger.warning(
                f"[AGENT_APP:VIEW] Port {saved} is in use; showing {address} "
                f"at {relay.bound} until CraftBot restarts"
            )
        return relay

    async def close(self) -> None:
        async with self._lock:
            self._closed = True
            relays, self.relays = list(self.relays.values()), {}
            await asyncio.gather(*(relay.stop() for relay in relays))
