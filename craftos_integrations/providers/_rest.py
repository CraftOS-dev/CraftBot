"""Shared base for integrations over a plain HTTPS API.

Underscore prefix: the autoloader skips this module. An integration describes
its service and gets sign-in, token refresh, retries, readable errors and
file transfer from here::

    class AcmeClient(RestClient):
        SERVICE = "Acme"
        BASE = "https://api.acme.com/v1"

        def list_things(self, limit: int = 20):
            return ok(self._call("GET", "/things", params={"limit": limit}))

    class AcmeProvider(RestProvider):
        id = "acme"
        client_cls = AcmeClient

        def _who(self, client, credential):
            me = client._call("GET", "/me")
            credential.update(user_id=text(me["id"]), email=text(me["email"]))

A refused request raises ``ApiError`` with a message for the user;
``client_op`` turns it into the operation's error answer.
"""

from __future__ import annotations

import asyncio
import base64
import mimetypes
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote, urlparse

import httpx

from .. import BasePlatformClient
from ..config import ConfigStore
from ..contracts import OAuthSpec
from ..credentials_store import load_credential, remove_credential, save_credential
from ..helpers import Result
from ..logger import get_logger
from ..oauth_flow import OAuthFlow
from ._shared import read_guidance

logger = get_logger(__name__)

TIMEOUT = 60.0
FILE_TIMEOUT = 300.0
_ATTEMPTS = 4
_REFRESH_MARGIN = 120.0
_UNSAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class ApiError(ValueError):
    """A request that failed, worded for the user."""

    def __init__(self, message: str, status: int = 0, body: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


# ── values ──────────────────────────────────────────────────────────────


def ok(result: Any) -> Result:
    return {"ok": True, "result": result}


def text(value: Any) -> str:
    return (
        "" if value is None or isinstance(value, (dict, list)) else str(value).strip()
    )


def clean(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Without the fields nobody gave."""
    return {k: v for k, v in payload.items() if v is not None and v != ""}


def compact(value: Any) -> Any:
    """Without empty fields, all the way down."""
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v not in (None, "", {}, [])}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def pick(source: Any, *keys: str) -> Dict[str, Any]:
    source = source if isinstance(source, dict) else {}
    return compact({k: source.get(k) for k in keys})


def seg(value: Any) -> str:
    """One path segment."""
    return quote(str(value).strip(), safe="")


def within(limit: Any, most: int = 100) -> int:
    return min(max(int(limit), 1), most)


def param(
    kind: str,
    description: str,
    example: Any,
    required: bool = False,
    items: str = "string",
) -> Dict[str, Any]:
    """One input of an operation."""
    schema: Dict[str, Any] = {
        "type": kind,
        "required": required,
        "description": description,
        "example": example,
    }
    if kind == "array":
        schema["items"] = {"type": items}
    return schema


# ── files ───────────────────────────────────────────────────────────────


def save_file(folder: str, name: str, data: bytes) -> str:
    """Save under a name that is still free; returns the full path."""
    safe = _UNSAFE_NAME.sub("_", Path(name or "").name).strip(" .") or "file"
    target = Path(folder).expanduser() / safe
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        for n in range(1, 1000):
            try:
                with target.open("xb") as handle:
                    handle.write(data)
                return str(target.resolve())
            except FileExistsError:
                stem, suffix = Path(safe).stem, Path(safe).suffix
                target = target.with_name(f"{stem} ({n}){suffix}")
    except OSError as e:
        raise ValueError(f"Could not write {target}: {e.strerror or e}") from None
    raise ValueError(f"Too many files named {safe} in {folder}.")


def read_file(file: str, most_mb: int = 100) -> Tuple[str, bytes, str]:
    """Name, bytes and media type of a local file."""
    source = Path(file).expanduser()
    try:
        if source.stat().st_size > most_mb * 1024 * 1024:
            raise ValueError(f"{source} is larger than {most_mb} MB, the limit.")
        data = source.read_bytes()
    except OSError as e:
        raise ValueError(f"Could not read {source}: {e.strerror or e}") from None
    kind = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
    return source.name, data, kind


# ── sign-in ─────────────────────────────────────────────────────────────


@dataclass
class RestCredential:
    kind: str = "token"  # "token" (pasted by the user) or "oauth"
    access_token: str = ""
    refresh_token: str = ""
    token_expiry: float = 0.0  # epoch seconds; 0 = does not expire
    client_id: str = ""  # the OAuth app this sign-in belongs to
    user_id: str = ""
    name: str = ""
    email: str = ""


@dataclass
class Registration:
    client_id: str = ""
    redirect_uri: str = ""
    registered_at: float = 0.0


@dataclass(frozen=True)
class SignIn:
    """A service's OAuth sign-in.

    The OAuth app is one of three: ``register_url`` lets every install
    register its own (dynamic client registration); ``id_key`` and
    ``secret_key`` name the settings that hold CraftBot's app; ``app_id`` is
    the id itself, such as one the user typed.
    """

    authorize_url: str
    token_url: str
    scopes: Tuple[str, ...] = ()
    separator: str = " "
    register_url: str = ""
    registration_file: str = ""
    id_key: str = ""
    secret_key: str = ""
    app_id: str = ""
    pkce: bool = True
    # Send the app's id and secret in the Authorization header.
    basic: bool = False
    resource: str = ""
    extra: Mapping[str, str] = field(default_factory=dict)
    port: int = 8765
    path: str = ""
    has_chooser: bool = False

    def ready(self) -> bool:
        if self.register_url or self.app_id:
            return True
        keys = [k for k in (self.id_key, self.secret_key) if k]
        return bool(keys) and all(ConfigStore.get_oauth(k) for k in keys)

    def flow(self, client_id: str = "") -> OAuthFlow:
        target = {"resource": self.resource} if self.resource else {}
        return OAuthFlow(
            client_id_literal=client_id or None,
            client_id_key=self.id_key or None,
            client_secret_key=self.secret_key or None,
            auth_url=self.authorize_url,
            token_url=self.token_url,
            scopes=self.separator.join(self.scopes),
            use_pkce=self.pkce,
            token_auth_basic=self.basic,
            extra_auth_params={**self.extra, **target},
            token_extra_params=target,
            callback_port=self.port,
            callback_path=self.path,
        )

    def client_id(self) -> str:
        """The app to sign in with, registering this install when needed."""
        if not self.register_url:
            return self.app_id or ConfigStore.get_oauth(self.id_key)
        redirect = self.flow().redirect_uri
        saved = load_credential(self.registration_file, Registration)
        if saved and saved.client_id and saved.redirect_uri == redirect:
            return saved.client_id
        response = httpx.request(
            "POST",
            self.register_url,
            json={
                "client_name": "CraftBot",
                "redirect_uris": [redirect],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
                **({"scope": " ".join(self.scopes)} if self.scopes else {}),
            },
            timeout=30.0,
        )
        data = response.json() if response.status_code in (200, 201) else {}
        if not data.get("client_id"):
            raise RuntimeError(f"registration failed ({response.status_code})")
        save_credential(
            self.registration_file,
            Registration(data["client_id"], redirect, time.time()),
        )
        return data["client_id"]

    def forget(self) -> None:
        if self.register_url:
            remove_credential(self.registration_file)

    def renew(self, refresh_token: str, client_id: str) -> Dict[str, Any]:
        """New tokens for a refresh token; {} when the service refuses."""
        data = {"grant_type": "refresh_token", "refresh_token": refresh_token}
        headers: Dict[str, str] = {}
        app = client_id or ConfigStore.get_oauth(self.id_key)
        secret = ConfigStore.get_oauth(self.secret_key) if self.secret_key else ""
        if self.basic and secret:
            pair = base64.b64encode(f"{app}:{secret}".encode()).decode()
            headers["Authorization"] = f"Basic {pair}"
        else:
            data["client_id"] = app
            if secret:
                data["client_secret"] = secret
        if self.resource:
            data["resource"] = self.resource
        response = httpx.request(
            "POST", self.token_url, data=data, headers=headers, timeout=30.0
        )
        body = response.json() if response.status_code == 200 else {}
        return body if body.get("access_token") else {}


# ── client ──────────────────────────────────────────────────────────────


class RestClient(BasePlatformClient):
    """One connected account. Subclasses add ``spec`` and the methods."""

    SERVICE = ""  # the name users read
    BASE = ""
    CREDENTIAL: type = RestCredential
    SIGN_IN: Optional[SignIn] = None
    HEADERS: Mapping[str, str] = {}
    # Seconds worth waiting for a rate limit; a longer one is reported.
    LONGEST_PAUSE = 30.0
    # Added to the service's own message: what to do about this status.
    HINTS: Mapping[int, str] = {}

    def __init__(self) -> None:
        super().__init__()
        self._cred: Any = None
        self._persist: Callable[[Dict[str, Any]], None] = lambda _c: None
        self._refreshing = threading.Lock()

    # credential

    def bind_credential(
        self, credential: Dict[str, Any], persist: Callable[[Dict[str, Any]], None]
    ) -> None:
        known = self.CREDENTIAL.__dataclass_fields__  # type: ignore[attr-defined]
        self._cred = self.CREDENTIAL(
            **{k: v for k, v in credential.items() if k in known}
        )
        self._persist = persist

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.access_token)

    def _load(self) -> Any:
        if self._cred is None:
            raise RuntimeError("client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return {"error": f"{self.SERVICE} has no messages.", "details": None}

    def _refresh_sync(self, seen: str = "") -> bool:
        """New tokens. ``seen`` is the token a request just failed with: when
        another thread renewed it meanwhile, there is nothing to do."""
        cred = self._load()
        with self._refreshing:
            if seen and cred.access_token != seen:
                return True
            if cred.kind != "oauth" or not cred.refresh_token or not self.SIGN_IN:
                return False
            try:
                new = self.SIGN_IN.renew(cred.refresh_token, cred.client_id)
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"[{self.SERVICE}] sign-in refresh failed: {e}")
                return False
            if not new:
                logger.warning(f"[{self.SERVICE}] sign-in refresh was refused")
                return False
            cred.access_token = new["access_token"]
            # Refresh tokens may be single use: keep the new one at once.
            cred.refresh_token = new.get("refresh_token") or cred.refresh_token
            lifetime = float(new.get("expires_in") or 0)
            cred.token_expiry = time.time() + lifetime if lifetime else 0.0
            self._persist(asdict(cred))
            return True

    def _token(self) -> str:
        cred = self._load()
        if cred.token_expiry and time.time() > cred.token_expiry - _REFRESH_MARGIN:
            self._refresh_sync(cred.access_token)
        return cred.access_token

    # what differs between services

    def _base(self) -> str:
        return self.BASE

    def _auth(self, token: str) -> Dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def _message(self, body: Any) -> str:
        """The service's own words in an error answer."""
        if isinstance(body, list):
            body = body[0] if body else {}
        if not isinstance(body, dict):
            return ""
        for key in ("message", "error_description", "detail", "error", "errors"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
            if value and isinstance(value, (dict, list)):
                found = self._message(value)
                if found:
                    return found
        return text(body.get("title"))

    def _problem(self, response: httpx.Response, body: Any) -> str:
        """Why this answer is a failure; '' when it is not."""
        status = response.status_code
        if status < 400:
            return ""
        if status == 401:
            return (
                f"{self.SERVICE} does not accept this sign-in any more. Reconnect "
                f"{self.SERVICE} in Settings."
            )
        message = self._message(body).rstrip(".")
        message = message or f"{self.SERVICE} returned HTTP {status}"
        hint = self.HINTS.get(status, "")
        return f"{message}. {hint}" if hint else message

    def _pause(self, response: httpx.Response, attempt: int) -> float:
        """Seconds to wait before the next try."""
        try:
            wanted = float(response.headers.get("retry-after") or 0)
        except ValueError:
            wanted = 0.0
        return max(wanted, 1.0 * 2**attempt)

    def _busy(self, response: httpx.Response, safe: bool) -> bool:
        """Worth another try: refused for its rate, or a fault on a read."""
        status = response.status_code
        return status == 429 or (status >= 500 and safe)

    # requests

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
        data: Optional[Dict[str, Any]] = None,
        files: Any = None,
        content: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = TIMEOUT,
        auth: bool = True,
        safe: Optional[bool] = None,
        raw: bool = False,
    ) -> Any:
        """The parsed body of one request; ``raw`` gives the response itself.

        ``path`` may be a full address. ``safe`` says that a repeat changes
        nothing (the default for GET). Leave ``auth`` off for other hosts.
        """
        url = path if "://" in path else f"{self._base()}{path}"
        safe = method == "GET" if safe is None else safe
        refreshed = False
        attempt = 0
        while True:
            token = self._token() if auth else ""
            sent = {**self.HEADERS, **(self._auth(token) if auth else {})}
            sent.update(headers or {})
            try:
                response = httpx.request(
                    method,
                    url,
                    params=clean(params or {}) or None,
                    json=json,
                    data=data,
                    files=files,
                    content=content,
                    headers=sent,
                    timeout=timeout,
                    follow_redirects=raw,
                )
            except httpx.TimeoutException:
                more = "" if safe else " The change may still have been made: check."
                raise ApiError(f"{self.SERVICE} did not answer in time.{more}")
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                host = urlparse(url).hostname or self.SERVICE
                raise ApiError(f"Could not reach {host}: {e}")
            if response.status_code == 401 and auth and not refreshed:
                refreshed = True
                if self._refresh_sync(token):
                    continue
            attempt += 1
            if attempt < _ATTEMPTS and self._busy(response, safe):
                wait = self._pause(response, attempt - 1)
                if wait > self.LONGEST_PAUSE:
                    raise ApiError(
                        f"{self.SERVICE} allows no more requests now. Try again in "
                        f"{max(1, round(wait / 60))} min.",
                        response.status_code,
                    )
                time.sleep(wait)
                continue
            if raw and response.status_code < 400:
                return response
            try:
                body: Any = response.json() if response.content else {}
            except ValueError:
                body = response.text
            problem = self._problem(response, body)
            if problem:
                raise ApiError(problem, response.status_code, body)
            return body


# ── provider ────────────────────────────────────────────────────────────


class RestProvider:
    """The parts of a provider that do not depend on the service."""

    id = ""
    family = None  # standalone: no cross-provider alias sharing
    display_name = ""
    description = ""
    icon = ""
    fields: List[Dict[str, Any]] = []
    connect_help: List[str] = []
    supports_listening = False
    client_cls: Any = None

    # The form field with the pasted token, and what users call it.
    token_field = "api_key"
    token_name = "API key"
    # The credential fields that together name one account.
    identity_fields: Tuple[str, ...] = ("user_id",)
    alias_fields: Tuple[str, ...] = ("email", "name")

    # what the service says

    def _who(self, client: Any, credential: Dict[str, Any]) -> None:
        """Ask who signed in, and fill in ``credential``."""
        raise NotImplementedError

    def _connected(self, credential: Dict[str, Any]) -> str:
        who = self.default_alias(credential) or "your account"
        return f"{self.display_name} connected: {who}"

    def _from_form(self, form: Dict[str, str]) -> Dict[str, Any]:
        """The credential behind the connect form."""
        token = form.get(self.token_field, "")
        if token.lower().startswith("bearer "):
            token = token[7:].strip()
        if not token:
            raise ValueError(f"Paste your {self.display_name} {self.token_name}.")
        return asdict(self.client_cls.CREDENTIAL(access_token=token))

    # accounts

    @property
    def sign_in(self) -> Optional[SignIn]:
        return self.client_cls.SIGN_IN

    @property
    def auth_type(self) -> str:
        """Never offers a sign-in page that cannot open."""
        if self.sign_in is None or not self.sign_in.ready():
            return "token"
        return "both" if self.fields else "oauth"

    def identity_of(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        parts = [text(credential.get(k)) for k in self.identity_fields]
        if not parts[-1]:
            return None
        return ":".join(p for p in parts if p).lower()

    def default_alias(self, credential: Dict[str, Any]) -> Optional[str]:
        if not isinstance(credential, dict):
            return None
        found = (text(credential.get(k)) for k in self.alias_fields)
        return next((value[:60] for value in found if value), None)

    def oauth_spec(self) -> OAuthSpec:
        how = self.sign_in
        if how is None:
            raise NotImplementedError(f"{self.display_name} has no sign-in page")
        return OAuthSpec(
            authorize_url=how.authorize_url,
            token_url=how.token_url,
            scopes=how.scopes,
            extra_authorize_params=dict(how.extra),
            has_chooser=how.has_chooser,
        )

    def build_client(
        self,
        credential: Dict[str, Any],
        persist: Callable[[Dict[str, Any]], None],
    ) -> Any:
        client = self.client_cls()
        client.bind_credential(credential, persist)
        return client

    async def refresh(self, credential: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        holder: Dict[str, Any] = {}
        client = self.build_client(credential, holder.update)
        done = await asyncio.to_thread(client._refresh_sync)
        return holder or None if done else None

    # connect

    def verify_token(
        self, credentials: Dict[str, str]
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        try:
            form = {k: text(v) for k, v in credentials.items()}
            credential = self._from_form(form)
            self._who(self.build_client(credential, credential.update), credential)
        except ApiError as e:
            if e.status == 401:
                return (
                    False,
                    f"{self.display_name} did not accept the {self.token_name}. "
                    "Check that you copied all of it.",
                    None,
                )
            return False, f"{self.display_name} sign-in failed: {e}", None
        except ValueError as e:
            return False, str(e), None
        return True, self._connected(credential), credential

    async def run_login(self) -> Tuple[Optional[str], Optional[Dict[str, Any]], str]:
        name, how = self.display_name, self.sign_in
        if how is None or not how.ready():
            return None, None, f"Connect {name} with your {self.token_name} instead."
        return await self._sign_in_with(how)

    def _sign_in_now(
        self, how: SignIn, **known: Any
    ) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """The sign-in page from ``verify_token``, for a service whose page
        depends on what the user typed. The host runs that on a worker
        thread, so the sign-in gets its own event loop."""
        _identity, credential, message = asyncio.run(self._sign_in_with(how, **known))
        return credential is not None, message, credential

    async def _sign_in_with(
        self, how: SignIn, **known: Any
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]], str]:
        """Open the page, and keep the sign-in with the fields ``known``."""
        name = self.display_name
        try:
            client_id = await asyncio.to_thread(how.client_id)
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            return None, None, f"Could not reach the {name} sign-in: {e}"
        result = await how.flow(client_id).run()
        token = result.get("access_token") or ""
        if not token:
            # The service may have forgotten this registration: make a new one
            # on the next try.
            await asyncio.to_thread(how.forget)
            reason = result.get("error") or "no token returned"
            return None, None, f"{name} sign-in failed: {reason}"
        lifetime = float(result.get("expires_in") or 0)
        credential = asdict(
            self.client_cls.CREDENTIAL(
                kind="oauth",
                access_token=token,
                refresh_token=result.get("refresh_token") or "",
                token_expiry=time.time() + lifetime if lifetime else 0.0,
                client_id=client_id,
                **known,
            )
        )
        client = self.build_client(credential, credential.update)
        try:
            await asyncio.to_thread(self._who, client, credential)
        except ValueError as e:
            return None, None, f"{name} sign-in failed: {e}"
        return self.identity_of(credential), credential, self._connected(credential)

    # agent surface

    def guidance(self) -> str:
        import inspect

        return read_guidance(inspect.getfile(type(self)))

    def make_listener(
        self,
        client: Any,
        cursor: Optional[Dict[str, Any]],
        emit: Callable[[Dict[str, Any]], Awaitable[None]],
    ) -> None:
        return None
