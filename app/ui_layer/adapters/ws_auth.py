"""Request guards for the browser UI backend: the /ws handshake and /api/*.

Browsers apply no CORS to WebSocket handshakes, so without a check any page
the user opens could drive the agent through /ws. Two independent checks:

1. Origin (and Host) — the handshake must come from CraftBot's own UI origin,
   addressed by a loopback name. The Host check defeats DNS rebinding.
2. Session token — a random secret generated at startup. The browser UI
   reads it from GET /api/session-token and sends it in
   Sec-WebSocket-Protocol, which keeps it out of URLs and access logs. The
   endpoint has no CORS headers, so another website cannot read it, and a
   browser that labels a request cross-site is refused. A program on this
   machine can still ask for it (any program can send any header), so the
   token stops other websites, not local programs. The terminal client reads
   the owner-only token file instead (token_file).

/api/* gets the Host check plus an Origin check on writes (check_api_request):
the same cross-site threat over plain HTTP, where multipart/text-plain POSTs
need no preflight.

Legitimate UI origins: the frontend port (Vite dev server, or run.py's static
server) and the backend port (aiohttp serving the built UI itself), each as
localhost / 127.0.0.1 / [::1]. No tunnel or LAN URL is allowed here: shared
Agent Apps have ports of their own, and the user's phones come in through
app/phone/relay.py, which checks each phone's key and asks from this computer.
"""

from __future__ import annotations

import hmac
import os
import secrets
from typing import Mapping, Optional, Set

# Subprotocol the server echoes back; the token rides alongside it as
# "craftbot-auth.<token>" in the client's protocol list.
WS_PROTOCOL = "craftbot"
WS_TOKEN_PROTOCOL_PREFIX = "craftbot-auth."

_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "[::1]")
_DEFAULT_FRONTEND_PORT = 7925
_MUTATING = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _ui_ports(backend_port: int) -> Set[int]:
    ports = {int(backend_port)}
    try:
        ports.add(int(os.environ.get("VITE_PORT", _DEFAULT_FRONTEND_PORT)))
    except ValueError:
        ports.add(_DEFAULT_FRONTEND_PORT)
    return ports


class WsAuth:
    """Origin/Host allowlist plus the per-process session token."""

    def __init__(self, backend_port: int, token: Optional[str] = None) -> None:
        ports = _ui_ports(backend_port)
        self.allowed_hosts: Set[str] = {
            f"{h}:{p}" for h in _LOOPBACK_HOSTS for p in ports
        }
        self.allowed_origins: Set[str] = {f"http://{hp}" for hp in self.allowed_hosts}
        self.token: str = token or secrets.token_hex(32)

    # -- individual checks -------------------------------------------------

    def host_ok(self, host: Optional[str]) -> bool:
        return bool(host) and host.lower() in self.allowed_hosts

    def origin_ok(self, origin: Optional[str]) -> bool:
        return bool(origin) and origin.lower().rstrip("/") in self.allowed_origins

    def token_ok(self, presented: Optional[str]) -> bool:
        if not presented:
            return False
        return hmac.compare_digest(presented.encode(), self.token.encode())

    @staticmethod
    def token_from_protocols(header: Optional[str]) -> Optional[str]:
        """Pull the token out of a Sec-WebSocket-Protocol header value."""
        for proto in (header or "").split(","):
            proto = proto.strip()
            if proto.startswith(WS_TOKEN_PROTOCOL_PREFIX):
                return proto[len(WS_TOKEN_PROTOCOL_PREFIX) :]
        return None

    # -- request-level decisions ------------------------------------------

    def check_ws_handshake(self, headers: Mapping[str, str]) -> Optional[str]:
        """Return None if the handshake may proceed, else the rejection reason."""
        if not self.host_ok(headers.get("Host")):
            return "host"
        if not self.origin_ok(headers.get("Origin")):
            return "origin"
        if not self.token_ok(
            self.token_from_protocols(headers.get("Sec-WebSocket-Protocol"))
        ):
            return "token"
        return None

    def check_api_request(
        self, method: str, headers: Mapping[str, str]
    ) -> Optional[str]:
        """Return None if an /api/* request may proceed, else the reason.

        The same threat as /ws, over plain HTTP: a multipart or text/plain
        POST is a CORS "simple" request, so any page can SEND one with no
        preflight — the side effect happens even though the response is
        unreadable. So: every request must be addressed by a loopback Host
        (defeats DNS rebinding, which would also make responses readable),
        and a write carrying a foreign Origin is refused. Browsers always
        send Origin on a cross-origin write; no Origin means a non-browser
        caller (the agent-app bridge, scripts), which CSRF cannot forge.
        """
        if not self.host_ok(headers.get("Host")):
            return "host"
        if method.upper() in _MUTATING:
            origin = headers.get("Origin")
            if origin is not None and not self.origin_ok(origin):
                return "origin"
        return None

    def check_token_request(self, headers: Mapping[str, str]) -> Optional[str]:
        """Return None if GET /api/session-token may be served, else the reason.

        Another website cannot read the response (no CORS headers). On top of
        that, a rebinding Host, a foreign Origin and a request the browser
        labels cross-site or same-site are refused. A missing Sec-Fetch-Site
        is allowed: browsers and webviews without Fetch Metadata (Safari
        before 16.4, older WebKitGTK) must still connect, and a program that
        is not a browser can set the header to anything anyway.
        """
        if not self.host_ok(headers.get("Host")):
            return "host"
        origin = headers.get("Origin")
        if origin is not None and not self.origin_ok(origin):
            return "origin"
        site = headers.get("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):
            return "fetch-site"
        return None


def token_file(state_root, backend_port: int):
    """Where the session token is kept for local programs of the same user
    (the terminal client): an owner-only file under the state directory."""
    from pathlib import Path

    return Path(state_root) / "run" / f"session-{int(backend_port)}.token"


def publish_token(state_root, backend_port: int, token: str):
    """Write the token file (0600 in a 0700 directory) and return its path."""
    from app.security.files import ensure_private_dir, write_private_bytes

    path = token_file(state_root, backend_port)
    ensure_private_dir(path.parent)
    write_private_bytes(path, token.encode("ascii"))
    return path
