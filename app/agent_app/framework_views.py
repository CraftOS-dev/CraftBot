"""CraftBot shows every Agent App through its own relay.

The relay stands between CraftBot's frame and an unchanged app. The app sees
its own page calling it at its own address, exactly as the share gateway
presents it. As the app's page passes through, CraftBot adds one script of its
own to it: the script tells CraftBot's frame what the person has open (the
page's address, title and heading), and a chat message carries that to the
agent. No app, and nothing in the framework, carries any of this: it works for
an app on this machine and for one connected by URL, signed in or not.

The person's browser keeps an app's sign-in and saved state per address, so
each app keeps one relay port for good (the host store remembers it).
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import zlib
from urllib.parse import urlsplit

from app.agent_app import framework
from app.agent_app.framework_connections import is_connection
from app.agent_app.framework_store import app_key
from app.agent_app.sharing import HOP_HEADERS, LanRelay, ShareError, logger

REPORTER_PATH = "/__craftbot/view.js"

# CraftBot's own script, added to the app's page by the relay. It reports on
# load and whenever the address, title or heading changes; a burst of changes
# becomes one message. Outside a frame it does nothing.
REPORTER = """(() => {
  if (window.parent === window || window.__craftbotView) return;
  window.__craftbotView = true;
  const host = (window.location.ancestorOrigins && window.location.ancestorOrigins[0]) || '*';
  let timer = null, last = '';
  const report = () => {
    timer = null;
    const { pathname, search, hash } = window.location;
    const heading = document.querySelector('h1');
    const message = {
      type: 'craftbot-view',
      route: (pathname === '/' ? '' : pathname) + search + hash,
      title: document.title,
      heading: ((heading && heading.textContent) || '').trim(),
    };
    const key = JSON.stringify(message);
    if (key === last) return;
    last = key;
    window.parent.postMessage(message, host);
  };
  const schedule = () => { if (timer === null) timer = setTimeout(report, 150); };
  window.addEventListener('hashchange', schedule);
  window.addEventListener('popstate', schedule);
  new MutationObserver(schedule).observe(document.documentElement, { subtree: true, childList: true, characterData: true });
  schedule();
})();
"""

# Who may frame a relayed page: CraftBot's own pages on this machine (the
# framework's default for an app, whatever the app's own address allows).
FRAME_ANCESTORS = "frame-ancestors 'self' http://127.0.0.1:* http://localhost:*"
_HEAD = re.compile(rb"<head[^>]*>", re.IGNORECASE)
_HTML = re.compile(rb"<html[^>]*>|<!doctype[^>]*>", re.IGNORECASE)
_NONCE = re.compile(r"'nonce-([A-Za-z0-9+/_=-]+)'")
# The first port tried for an app with none yet, below every system's range
# for short-lived ports so it is still free at the next start.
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


class ViewRelay(LanRelay):
    """One app, shown in CraftBot's frame at http://<loopback>:<port>."""

    def __init__(self, address, port, *, remote, cookies=(), remember=None):
        super().__init__("127.0.0.1", port, 0)
        # The address the app knows itself by, and is reached at.
        self.upstream = address
        self.remote = remote
        self.bound = 0
        # The cookies a connected app set through this relay: it gets those
        # back and none of the others the browser holds for this machine.
        self.cookies = set(cookies)
        self._remember = remember

    async def start(self) -> int:
        self.bound = await super().start()
        return self.bound

    def _refusal(self, request):
        """Only this relay's own page may call it, as the app would insist.

        The app refuses a foreign page's requests by their Origin. The relay
        replaces that header with the app's own, so the same check happens
        here, before anything is forwarded.
        """
        from aiohttp import web

        host = request.host.lower()
        if host not in {f"127.0.0.1:{self.bound}", f"localhost:{self.bound}"}:
            return web.Response(
                status=403, text="This address shows an app in CraftBot."
            )
        origin = request.headers.get("Origin")
        if origin is not None and origin.lower() != f"http://{host}":
            return web.Response(status=403, text="Refused: not this app's own page.")
        # CraftBot's frame loading the page is a navigation from another
        # origin; every other request must come from the page itself.
        navigation = (
            request.method == "GET"
            and request.headers.get("Sec-Fetch-Mode", "").lower() == "navigate"
        )
        site = request.headers.get("Sec-Fetch-Site", "").lower()
        if site not in {"", "same-origin", "none"} and not navigation:
            return web.Response(status=403, text="Refused: not this app's own page.")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin is None:
            return web.Response(status=403, text="A same-origin request is required.")
        return None

    def _forward_headers(self, request, drop=()):
        headers = super()._forward_headers(request, drop)
        # Present the app's own page calling it at its own address.
        for key in list(headers):
            low = key.lower()
            if low.startswith(("x-forwarded-", "sec-fetch-")) or low in {
                "forwarded",
                "host",
                "origin",
                "referer",
                "cookie",
            }:
                del headers[key]
        headers["Host"] = urlsplit(self.upstream).netloc
        headers["Origin"] = self.upstream
        kept = [
            pair.strip()
            for pair in request.headers.get("Cookie", "").split(";")
            if pair.strip() and self._forwards(pair.split("=", 1)[0].strip())
        ]
        if kept:
            headers["Cookie"] = "; ".join(kept)
        return headers

    def _forwards(self, name: str) -> bool:
        if name.startswith("craftbot_share_"):
            return False
        return not self.remote or name in self.cookies

    def _cookie(self, value: str) -> str:
        """A cookie the app set for its own address, kept at this one."""
        parts = [part.strip() for part in value.split(";") if part.strip()]
        name = parts[0].split("=", 1)[0].strip()
        if self.remote and name not in self.cookies:
            self.cookies.add(name)
            if self._remember:
                self._remember(sorted(self.cookies))
        prefixed = name.startswith(("__Secure-", "__Host-"))
        kept = [parts[0]]
        for part in parts[1:]:
            attribute, _, setting = part.partition("=")
            attribute = attribute.strip().lower()
            if attribute in {"domain", "partitioned"}:
                continue
            if attribute == "secure" and not prefixed:
                continue
            if attribute == "samesite" and setting.strip().lower() == "none":
                part = "SameSite=Lax"
            kept.append(part)
        return "; ".join(kept)

    def _response_headers(self, headers, origin=""):
        for key, value in headers.items():
            low = key.lower()
            if low in HOP_HEADERS or low == "x-frame-options":
                continue
            if low in {"location", "content-location"}:
                value = value.replace(self.upstream, origin)
            elif low == "set-cookie":
                value = self._cookie(value)
            elif low == "content-security-policy":
                kept = [
                    directive.strip()
                    for directive in value.split(";")
                    if directive.strip()
                    and not directive.strip().lower().startswith("frame-ancestors")
                ]
                value = "; ".join([*kept, FRAME_ANCESTORS])
            yield key, value

    async def _handle(self, request):
        from aiohttp import web

        refusal = self._refusal(request)
        if refusal is not None:
            return refusal
        if request.path == REPORTER_PATH:
            return web.Response(
                text=REPORTER,
                content_type="text/javascript",
                headers={"Cache-Control": "no-cache"},
            )
        if request.headers.get("Upgrade", "").lower() == "websocket":
            return await self._relay_ws(request)
        # A page is asked for uncompressed, so the reporter can be added.
        page = (
            request.method == "GET"
            and "text/html" in request.headers.get("Accept", "").lower()
        )
        headers = self._forward_headers(request)
        if page:
            headers["Accept-Encoding"] = "identity"
        try:
            async with self._session.request(
                request.method,
                self.upstream + str(request.rel_url),
                headers=headers,
                data=request.content if request.body_exists else None,
                allow_redirects=False,
            ) as up:
                answer = list(
                    self._response_headers(up.headers, f"http://{request.host}")
                )
                encoding = up.headers.get("Content-Encoding", "identity").lower()
                if (
                    page
                    and "text/html" in up.headers.get("Content-Type", "").lower()
                    and encoding in {"identity", "gzip", "deflate"}
                ):
                    body = await up.read()
                    if encoding == "gzip":
                        body = zlib.decompress(body, 16 + zlib.MAX_WBITS)
                    elif encoding == "deflate":
                        body = zlib.decompress(body)
                    nonce = _NONCE.search(up.headers.get("Content-Security-Policy", ""))
                    resp = web.Response(
                        status=up.status,
                        body=with_reporter(body, nonce.group(1) if nonce else ""),
                    )
                    for key, value in answer:
                        if key.lower() not in {"content-length", "content-encoding"}:
                            resp.headers.add(key, value)
                    return resp
                resp = web.StreamResponse(status=up.status)
                for key, value in answer:
                    resp.headers.add(key, value)  # add: several Set-Cookie
                await resp.prepare(request)
                async for chunk in up.content.iter_chunked(64 * 1024):
                    await resp.write(chunk)
                await resp.write_eof()
                return resp
        except (ConnectionResetError, ConnectionAbortedError):
            raise
        except Exception:
            return web.Response(status=502, text="The app is not running.")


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


def first_port(key: str) -> int:
    """Where an app's relay first tries to listen: the same place every time."""
    return _FIRST_PORT + int(hashlib.sha256(key.encode()).hexdigest(), 16) % _PORTS


class FrameworkViews:
    """The relay each app is framed through, kept in step with the app list."""

    def __init__(self, host):
        self.host = host
        self.relays: dict[tuple[str, str], ViewRelay] = {}
        self._lock = asyncio.Lock()

    async def addresses(self, rows: list[dict]) -> dict[tuple[str, str], str]:
        """Where CraftBot frames each of these apps, by (path, id).

        Starts a relay for an app that has a page to show and none yet, and
        retires the relay of one that stopped or left the list. An app whose
        relay cannot start is absent, and is framed at its own address.
        """
        async with self._lock:
            wanted = {
                (row["path"], row["id"]): (address, bool(row.get("connection")))
                for row in rows
                if (address := app_address(row))
            }
            for key in [key for key in self.relays if key not in wanted]:
                await self.relays.pop(key).stop()
            if not wanted:
                return {}
            cli = await asyncio.to_thread(framework.configured_cli)
            for key, (address, remote) in wanted.items():
                relay = self.relays.get(key)
                if relay is not None:
                    relay.upstream = address  # the app may have moved ports
                    continue
                stored = app_key(cli.home, *key)
                saved = self.host.store.get("view", stored) or {}
                relay = ViewRelay(
                    address,
                    saved.get("port") or first_port(stored),
                    remote=remote,
                    cookies=saved.get("cookies") or (),
                    remember=lambda names, stored=stored: self._remember(stored, names),
                )
                try:
                    bound = await relay.start()
                except ShareError as error:
                    logger.warning(f"[AGENT_APP:VIEW] No relay for {key[0]}: {error}")
                    continue
                self.relays[key] = relay
                if bound != saved.get("port"):
                    self.host.store.put("view", stored, {**saved, "port": bound})
            return {
                key: f"http://127.0.0.1:{relay.bound}"
                for key, relay in self.relays.items()
            }

    def _remember(self, stored: str, names: list[str]) -> None:
        # Called on the relay's own thread; each store call is its own connection.
        saved = self.host.store.get("view", stored) or {}
        self.host.store.put("view", stored, {**saved, "cookies": names})

    async def close(self) -> None:
        async with self._lock:
            relays, self.relays = list(self.relays.values()), {}
        for relay in relays:
            await relay.stop()
