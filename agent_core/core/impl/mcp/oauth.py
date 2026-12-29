# -*- coding: utf-8 -*-
"""Browser sign-in for remote MCP servers (MCP authorization, OAuth 2.1).

A server that answers 401 names where its users sign in: protected resource
metadata (RFC 9728) leads to the authorization server and its metadata (RFC
8414 or OpenID Connect). CraftBot registers itself there (RFC 7591), sends
the user to the sign-in page with PKCE, and keeps the tokens. Requests then
carry the access token, which is renewed with the refresh token before it
runs out, or when the server refuses it.

A token is bound to the server it was issued for: it is stored under the
server's name and URL, requested for that URL only (``resource``, RFC 8707),
and never sent anywhere else.

The host injects where grants are kept and how a page is opened (``configure``).
Error texts never contain tokens or secrets.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import socket
import time
from dataclasses import asdict, dataclass, fields
from typing import (
    Any,
    Awaitable,
    Callable,
    Dict,
    List,
    Optional,
    Protocol,
    Set,
    Tuple,
)
from urllib.parse import quote_plus, urlencode, urlsplit, urlunsplit

from agent_core.utils.logger import logger

#: Env keys of a server entry for an app the user registered by hand, for
#: providers that do not let clients register themselves.
CLIENT_ID_ENV = "MCP_OAUTH_CLIENT_ID"
CLIENT_SECRET_ENV = "MCP_OAUTH_CLIENT_SECRET"

#: The redirect address of an app registered by hand.
MANUAL_REDIRECT_URI = "http://localhost:8765/callback"

_TIMEOUT_S = 15.0
_MAX_BYTES = 256 * 1024
# Renewed this long before it runs out, so it does not end on the way.
_RENEW_BEFORE_S = 60


class OAuthError(Exception):
    """Sign-in failed. The message says why, without tokens or secrets."""


class SignInSetupNeeded(OAuthError):
    """Trying again does not help: the user has to do something first. The
    message says what, and is shown to the user."""


class GrantStore(Protocol):
    def load(self, key: str) -> Optional[Dict[str, Any]]: ...

    def save(self, key: str, grant: Dict[str, Any]) -> None: ...

    def delete(self, key: str) -> None: ...


#: (authorization URL, port, callback path) -> (code, error)
OpenPage = Callable[[str, int, str], Awaitable[Tuple[Optional[str], Optional[str]]]]

_store: Optional[GrantStore] = None
_open_page: Optional[OpenPage] = None
_client_name = "CraftBot"


def configure(store: GrantStore, open_page: OpenPage, client_name: str) -> None:
    """Called once by the host. Without it, servers are used without sign-in."""
    global _store, _open_page, _client_name
    _store, _open_page, _client_name = store, open_page, client_name


@dataclass
class Grant:
    """What signing in to one server gave: the client that was registered and
    its tokens."""

    resource: str
    issuer: str
    token_endpoint: str
    client_id: str
    redirect_uri: str
    client_secret: str = ""
    auth_method: str = "none"
    access_token: str = ""
    refresh_token: str = ""
    expires_at: float = 0.0  # 0: the server did not say
    scope: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Optional["Grant"]:
        known = {f.name for f in fields(cls)}
        try:
            return cls(**{k: v for k, v in data.items() if k in known})
        except TypeError:
            return None


@dataclass
class _Provider:
    """Where one MCP server's users sign in."""

    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str
    token_auth_methods: List[str]
    scope: str


# ── URLs ────────────────────────────────────────────────────────────────


def _is_loopback(host: Optional[str]) -> bool:
    return host in ("localhost", "127.0.0.1", "::1")


def _origin(url: str) -> Tuple[str, Optional[str], Optional[int]]:
    parts = urlsplit(url)
    port = parts.port or {"https": 443, "http": 80}.get(parts.scheme)
    return parts.scheme, parts.hostname, port


def _secure(url: Any) -> bool:
    """An address tokens may be sent to: HTTPS, or this computer."""
    if not isinstance(url, str):
        return False
    try:
        scheme, host, _port = _origin(url)
    except ValueError:
        return False
    return bool(host) and (
        scheme == "https" or (scheme == "http" and _is_loopback(host))
    )


def _well_known(url: str, name: str, *, insert: bool) -> str:
    """``url``'s metadata address: the well-known part goes between host and
    path (``insert``), or after the path."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    known = f"/.well-known/{name}"
    return urlunsplit(
        (parts.scheme, parts.netloc, known + path if insert else path + known, "", "")
    )


def canonical_resource(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def parse_challenge(header: str) -> Dict[str, str]:
    """The parameters of a ``WWW-Authenticate: Bearer`` header."""
    match = re.search(r"\bBearer\b(.*)", header or "", re.IGNORECASE | re.DOTALL)
    if match is None:
        return {}
    pairs = re.findall(r'([\w-]+)\s*=\s*(?:"([^"]*)"|([^\s,]+))', match.group(1))
    return {name.lower(): quoted or bare for name, quoted, bare in pairs}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _port_is_free(port: int) -> bool:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


# ── One server ──────────────────────────────────────────────────────────


class MCPAuth:
    """Sign-in state of one MCP server. Every request asks it for a token."""

    # Renewal replaces the refresh token on many servers, so two requests
    # must not renew at once, whichever connection they come from.
    _locks: Dict[str, asyncio.Lock] = {}
    # Renewals under way; the event loop itself keeps no strong reference.
    _renewals: Set["asyncio.Task[Optional[str]]"] = set()

    def __init__(
        self,
        server_name: str,
        url: str,
        env: Optional[Dict[str, str]] = None,
        *,
        _http_transport: Any = None,
    ) -> None:
        self.url = url
        self.server_name = server_name
        self._env = env or {}
        self._http_transport = _http_transport
        self._key = hashlib.sha256(f"{server_name}\n{url}".encode()).hexdigest()[:16]
        #: Set while the server refuses requests until the user signs in.
        self.sign_in_required = False
        self._challenge: Dict[str, str] = {}
        # The last sign-in did not come back: its page may have refused the
        # client, so the next one registers a new client.
        self._register_again = False

    @staticmethod
    def available() -> bool:
        return _store is not None

    # ── Grant ───────────────────────────────────────────────────────────

    def _grant(self) -> Optional[Grant]:
        data = _store.load(self._key) if _store else None
        grant = Grant.from_dict(data) if data else None
        return grant if grant and grant.client_id else None

    @property
    def signed_in(self) -> bool:
        grant = self._grant()
        return bool(grant and grant.access_token)

    def sign_out(self) -> None:
        if _store:
            _store.delete(self._key)

    # ── Requests ────────────────────────────────────────────────────────

    async def access_token(self) -> Optional[str]:
        """The token to send, renewed when it is about to run out."""
        grant = self._grant()
        if grant is None or not grant.access_token:
            return None
        if grant.expires_at and grant.expires_at - time.time() < _RENEW_BEFORE_S:
            return await self._renew(grant.access_token) or grant.access_token
        return grant.access_token

    async def after_refusal(self, token: Optional[str], header: str) -> Optional[str]:
        """The server refused ``token`` (HTTP 401). Returns a new one to try
        once more, or None. ``sign_in_required`` then says whether signing in
        can help."""
        if token:
            renewed = await self._renew(token)
            if renewed:
                return renewed
        self._challenge = parse_challenge(header)
        try:
            await self._discover()
            self.sign_in_required = True
        except OAuthError as exc:
            # Not a server users sign in to: it wants a key in a header.
            logger.debug(f"[MCP:{self.server_name}] No browser sign-in: {exc}")
        return None

    def needs_scope(self, header: str) -> bool:
        """Whether HTTP 403 means that the sign-in lacks a permission; the
        next sign-in then asks for it."""
        challenge = parse_challenge(header)
        if challenge.get("error") != "insufficient_scope":
            return False
        self._challenge = challenge
        self.sign_in_required = True
        return True

    async def _renew(self, refused: str) -> Optional[str]:
        """A token other than ``refused``, from the refresh token.

        It is finished even when the request that wanted it is cancelled or
        times out: the server may already have replaced the refresh token,
        and the old one is of no use any more."""
        task = asyncio.ensure_future(self._renew_now(refused))
        self._renewals.add(task)
        task.add_done_callback(self._renewals.discard)
        return await asyncio.shield(task)

    async def _renew_now(self, refused: str) -> Optional[str]:
        async with self._locks.setdefault(self._key, asyncio.Lock()):
            grant = self._grant()
            if grant is None:
                return None
            if grant.access_token != refused:
                return grant.access_token  # renewed by another request
            if not grant.refresh_token:
                return None
            try:
                await self._request_tokens(
                    grant,
                    {
                        "grant_type": "refresh_token",
                        "refresh_token": grant.refresh_token,
                    },
                )
            except OAuthError as exc:
                logger.warning(f"[MCP:{self.server_name}] Token not renewed: {exc}")
                return None
            # The user may have signed out, or in again, in the meantime.
            stored = self._grant()
            if stored is None or stored.access_token != refused:
                return stored.access_token if stored else None
            self._save(grant)
            if self._challenge.get("error") != "insufficient_scope":
                self.sign_in_required = False
            return grant.access_token

    # ── Sign-in ─────────────────────────────────────────────────────────

    async def sign_in(self) -> None:
        """Send the user to the server's sign-in page and keep the tokens.
        Raises OAuthError with the reason when it does not work out."""
        if _store is None or _open_page is None:
            raise OAuthError("Sign-in is not available here.")
        if "resource_metadata" not in self._challenge and _secure(self.url):
            # No refused request named the sign-in yet: ask the server.
            asked = parse_challenge(await self._refusal_header())
            self._challenge = {**asked, **self._challenge}
        provider = await self._discover()
        grant, port = await self._register(provider)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).rstrip(b"=")
        params = {
            "response_type": "code",
            "client_id": grant.client_id,
            "redirect_uri": grant.redirect_uri,
            "state": secrets.token_urlsafe(24),
            "code_challenge": challenge.decode("ascii"),
            "code_challenge_method": "S256",
            "resource": provider.resource,
        }
        if provider.scope:
            params["scope"] = provider.scope
        separator = "&" if urlsplit(provider.authorization_endpoint).query else "?"
        page = provider.authorization_endpoint + separator + urlencode(params)
        code, error = await _open_page(page, port, "/callback")
        if not code:
            self._register_again = True
            raise OAuthError(error or "The sign-in did not finish.")
        # A service that grants all of it may leave the scope out.
        grant.scope = provider.scope
        await self._request_tokens(
            grant,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": grant.redirect_uri,
                "code_verifier": verifier,
            },
        )
        self._save(grant)
        self.sign_in_required = self._register_again = False
        logger.info(f"[MCP:{self.server_name}] Signed in at {provider.issuer}")

    def _may_call(self, url: Any) -> bool:
        """Whether an address that the server named may be used. Only a server
        on this computer may name an address on this computer: a remote one
        could otherwise send requests to the user's local services."""
        return _secure(url) and (
            _is_loopback(urlsplit(self.url).hostname)
            or not _is_loopback(urlsplit(url).hostname)
        )

    async def _discover(self) -> _Provider:
        if not _secure(self.url):
            raise OAuthError("Sign-in needs a server address that starts with https.")
        resource, issuer, scopes = await self._resource_metadata()
        metadata = await self._issuer_metadata(issuer)
        endpoints = {
            name: metadata.get(name)
            for name in ("authorization_endpoint", "token_endpoint")
        }
        if not all(self._may_call(url) for url in endpoints.values()):
            raise OAuthError(f"{issuer} does not describe a usable sign-in.")
        if "S256" not in (metadata.get("code_challenge_methods_supported") or []):
            raise OAuthError(f"{issuer} does not support a safe sign-in (PKCE).")
        registration = metadata.get("registration_endpoint")
        asked = self._challenge.get("scope") or " ".join(scopes)
        # A server may name only the permission that is missing. Asking for
        # that one alone would give up those the user granted before.
        known = self._grant()
        had = known.scope if known and known.issuer == issuer else ""
        scope = " ".join(dict.fromkeys(f"{asked} {had}".split()))
        # Without it, some servers give no refresh token and the user would
        # have to sign in again every hour.
        offered = metadata.get("scopes_supported") or []
        if "offline_access" in offered and "offline_access" not in scope.split():
            scope = f"{scope} offline_access".strip()
        return _Provider(
            resource=resource,
            issuer=issuer,
            registration_endpoint=registration if self._may_call(registration) else "",
            token_auth_methods=metadata.get("token_endpoint_auth_methods_supported")
            or ["client_secret_basic"],
            scope=scope,
            **endpoints,
        )

    async def _resource_metadata(self) -> Tuple[str, str, List[str]]:
        """(resource, authorization server, scopes) of this MCP server."""
        named = self._challenge.get("resource_metadata")
        candidates = [named] if named else []
        candidates += [
            _well_known(self.url, "oauth-protected-resource", insert=True),
            _well_known(
                urlunsplit((*urlsplit(self.url)[:2], "", "", "")),
                "oauth-protected-resource",
                insert=True,
            ),
        ]
        for address in dict.fromkeys(candidates):
            data = await self._get_json(address) if self._may_call(address) else None
            if data is None:
                continue
            resource = data.get("resource")
            if not isinstance(resource, str) or not self._covers(resource):
                # Tokens for another server must never be asked for here.
                raise OAuthError("The server's sign-in names a different server.")
            servers = data.get("authorization_servers") or []
            issuer = next((s for s in servers if self._may_call(s)), None)
            if issuer is None:
                raise OAuthError("The server names no authorization server.")
            scopes = data.get("scopes_supported") or []
            return resource, issuer, [s for s in scopes if isinstance(s, str)]
        # Servers of the 2025-03-26 protocol are their own authorization server.
        scheme, netloc, *_rest = urlsplit(self.url)
        return canonical_resource(self.url), f"{scheme}://{netloc}", []

    def _covers(self, resource: str) -> bool:
        if _origin(resource) != _origin(self.url):
            return False
        path = urlsplit(resource).path.rstrip("/")
        own = urlsplit(self.url).path
        return own == path or own.startswith(path + "/") or not path

    async def _issuer_metadata(self, issuer: str) -> Dict[str, Any]:
        candidates = [
            _well_known(issuer, "oauth-authorization-server", insert=True),
            _well_known(issuer, "openid-configuration", insert=True),
            _well_known(issuer, "openid-configuration", insert=False),
        ]
        for address in dict.fromkeys(candidates):
            data = await self._get_json(address)
            if data is None:
                continue
            if str(data.get("issuer", "")).rstrip("/") != issuer.rstrip("/"):
                raise OAuthError(f"{issuer} describes a different sign-in service.")
            return data
        raise OAuthError("The server offers no browser sign-in.")

    async def _register(self, provider: _Provider) -> Tuple[Grant, int]:
        """The client to sign in with, and the port its redirect needs."""

        def grant(client_id: str, redirect_uri: str, **values: Any) -> Grant:
            return Grant(
                resource=provider.resource,
                issuer=provider.issuer,
                token_endpoint=provider.token_endpoint,
                client_id=client_id,
                redirect_uri=redirect_uri,
                **values,
            )

        client_id = self._env.get(CLIENT_ID_ENV, "")
        if client_id:
            secret = self._env.get(CLIENT_SECRET_ENV, "")
            method = "none"
            if secret:
                basic = "client_secret_basic" in provider.token_auth_methods
                method = "client_secret_basic" if basic else "client_secret_post"
            return (
                grant(
                    client_id,
                    MANUAL_REDIRECT_URI,
                    client_secret=secret,
                    auth_method=method,
                ),
                urlsplit(MANUAL_REDIRECT_URI).port,
            )
        known = None if self._register_again else self._grant()
        if known is not None and known.issuer == provider.issuer:
            port = urlsplit(known.redirect_uri).port
            if port and _port_is_free(port):
                return (
                    grant(
                        known.client_id,
                        known.redirect_uri,
                        client_secret=known.client_secret,
                        auth_method=known.auth_method,
                    ),
                    port,
                )
        if not provider.registration_endpoint:
            raise SignInSetupNeeded(
                "This server does not let apps register themselves. Create an "
                f"OAuth app at the provider with the redirect address "
                f"{MANUAL_REDIRECT_URI}, then add {CLIENT_ID_ENV} (and "
                f"{CLIENT_SECRET_ENV}, if it has one) to this server's "
                "environment variables."
            )
        port = _free_port()
        redirect_uri = f"http://localhost:{port}/callback"
        # A program on the user's computer keeps no secret, so it asks for
        # none unless the service insists.
        method = next(
            (
                m
                for m in ("none", "client_secret_basic", "client_secret_post")
                if m in provider.token_auth_methods
            ),
            "none",
        )
        status, data = await self._send(
            "POST",
            provider.registration_endpoint,
            json={
                "client_name": _client_name,
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": method,
            },
        )
        client_id = data.get("client_id") if data else None
        if status not in (200, 201) or not isinstance(client_id, str):
            raise OAuthError(
                f"The server did not register CraftBot (HTTP {status})"
                + self._reason(data)
            )
        secret = data.get("client_secret") or ""
        method = data.get("token_endpoint_auth_method") or (
            method if secret else "none"
        )
        return (
            grant(client_id, redirect_uri, client_secret=secret, auth_method=method),
            port,
        )

    async def _request_tokens(self, grant: Grant, form: Dict[str, str]) -> None:
        """Get tokens and put them into ``grant``."""
        form = {**form, "resource": grant.resource}
        headers = {}
        if grant.auth_method == "client_secret_basic" and grant.client_secret:
            pair = f"{quote_plus(grant.client_id)}:{quote_plus(grant.client_secret)}"
            encoded = base64.b64encode(pair.encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {encoded}"
        else:
            form["client_id"] = grant.client_id
            if grant.client_secret:
                form["client_secret"] = grant.client_secret
        status, data = await self._send(
            "POST", grant.token_endpoint, data=form, headers=headers
        )
        token = data.get("access_token") if data else None
        if status != 200 or not isinstance(token, str) or not token:
            if data and data.get("error") == "invalid_client":
                # The service forgot this registration. Used again it would
                # fail again, so the next sign-in registers a new client.
                self.sign_out()
            raise OAuthError(
                f"The sign-in service gave no access (HTTP {status})"
                + self._reason(data)
            )
        grant.access_token = token
        # A renewal may keep the refresh token by leaving it out.
        grant.refresh_token = data.get("refresh_token") or grant.refresh_token
        lifetime = data.get("expires_in")
        try:
            grant.expires_at = time.time() + float(lifetime) if lifetime else 0.0
        except (TypeError, ValueError):
            grant.expires_at = 0.0
        scope = data.get("scope")
        if isinstance(scope, str) and scope:
            grant.scope = scope

    def _save(self, grant: Grant) -> None:
        if _store is not None:
            _store.save(self._key, asdict(grant))

    # ── HTTP ────────────────────────────────────────────────────────────

    @staticmethod
    def _reason(data: Optional[Dict[str, Any]]) -> str:
        """The error a sign-in service reports, as plain text."""
        if not data:
            return ""
        text = data.get("error_description") or data.get("error")
        if not isinstance(text, str):
            return ""
        return ": " + re.sub(r"[^\x20-\x7e]+", " ", text)[:200]

    async def _refusal_header(self) -> str:
        """The WWW-Authenticate header of a request without a token."""
        request = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        _status, _data, headers = await self._exchange("POST", self.url, json=request)
        return headers.get("www-authenticate", "")

    async def _get_json(self, url: str) -> Optional[Dict[str, Any]]:
        status, data = await self._send("GET", url)
        return data if status == 200 else None

    async def _send(
        self, method: str, url: str, **kwargs: Any
    ) -> Tuple[int, Optional[Dict[str, Any]]]:
        status, data, _headers = await self._exchange(method, url, **kwargs)
        return status, data

    async def _exchange(
        self, method: str, url: str, **kwargs: Any
    ) -> Tuple[int, Optional[Dict[str, Any]], Any]:
        """One request. Redirects are not followed: a code, a secret or a
        refresh token goes to the address it is meant for or nowhere."""
        import httpx

        headers = {
            "Accept": "application/json, text/event-stream",
            **kwargs.pop("headers", {}),
        }
        try:
            async with httpx.AsyncClient(
                timeout=_TIMEOUT_S,
                follow_redirects=False,
                transport=self._http_transport,
            ) as client:
                async with client.stream(
                    method, url, headers=headers, **kwargs
                ) as response:
                    body = b""
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > _MAX_BYTES:
                            return response.status_code, None, response.headers
        except httpx.HTTPError as exc:
            host = urlsplit(url).hostname
            raise OAuthError(
                f"Could not reach {host} ({type(exc).__name__})."
            ) from None
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            data = None
        return response.status_code, data, response.headers
