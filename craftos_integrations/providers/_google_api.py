"""Requests to Google APIs, shared by the newer Google integrations.

Underscore prefix: the autoloader skips this module. ``GoogleApi`` is mixed
into a client next to ``GoogleApiClientMixin``, which owns the token::

    class GoogleSheetsClient(GoogleApi, GoogleApiClientMixin, BasePlatformClient):
        API_NAME = "Google Sheets API"

A 401 refreshes the token once and sends the request again. A 429 is retried
for every method, since Google refused the request; a 5xx is retried only for
requests that change nothing.
"""

from __future__ import annotations

import random
import time
from typing import Any, Dict, Optional

import httpx

from ..helpers import Result
from ..logger import get_logger

logger = get_logger(__name__)

TIMEOUT = 60.0
_ATTEMPTS = 4
_LIMIT_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED"}


def ok(result: Any) -> Result:
    return {"ok": True, "result": result}


def fail(message: str, details: Any = None) -> Result:
    return {"error": message, "details": details}


def clean(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Drop what the caller did not set, so Google's defaults apply."""
    return {k: v for k, v in payload.items() if v is not None and v != ""}


def compact(value: Any) -> Any:
    """Response without null and empty members."""
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None and v != {} and v != []}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


def _error_of(body: Any) -> Dict[str, Any]:
    if isinstance(body, list) and body:  # some APIs wrap the error in a list
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    return error if isinstance(error, dict) else {}


def _reasons(error: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Machine-readable reasons with their metadata."""
    found: Dict[str, Dict[str, Any]] = {}
    for item in error.get("details") or []:
        if isinstance(item, dict) and item.get("reason"):
            found[str(item["reason"])] = item.get("metadata") or {}
    for item in error.get("errors") or []:
        if isinstance(item, dict) and item.get("reason"):
            found.setdefault(str(item["reason"]), {})
    return found


def describe_google_error(status: int, body: Any, api: str, name: str) -> str:
    """Google's message, with the step that fixes the common refusals.

    ``api`` is the API's name in Google Cloud, ``name`` the integration's."""
    error = _error_of(body)
    reasons = _reasons(error)
    message = str(error.get("message") or "").strip()
    if status == 401:
        return f"The Google sign-in has expired. Reconnect {name} in Settings."
    if reasons.keys() & {"SERVICE_DISABLED", "accessNotConfigured"}:
        link = reasons.get("SERVICE_DISABLED", {}).get("activationUrl") or ""
        return (
            f"The {api} is not turned on in the Google Cloud project behind "
            "CraftBot's Google sign-in. The owner of that project turns it on"
            + (f" at {link}." if link else " in the Google Cloud console.")
        )
    if reasons.keys() & {"ACCESS_TOKEN_SCOPE_INSUFFICIENT", "insufficientPermissions"}:
        return (
            f"{name} was connected without the permission for this. Reconnect it in "
            "Settings and tick every box on Google's page."
        )
    return message or f"Google returned HTTP {status}"


class GoogleApi:
    """Request plumbing for one Google API client."""

    API_NAME = "Google API"
    DISPLAY_NAME = "Google"

    def _google(
        self,
        method: str,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
        content: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        read: Optional[bool] = None,
        raw: bool = False,
        timeout: float = TIMEOUT,
    ) -> Result:
        """One request. ``read`` marks a POST that changes nothing (a report);
        ``raw`` returns the body as bytes."""
        safe = method == "GET" if read is None else read
        renewed = False
        for attempt in range(_ATTEMPTS):
            sent = {**self._auth_header(), **(headers or {})}  # type: ignore[attr-defined]
            try:
                response = httpx.request(
                    method,
                    url,
                    params=clean(params or {}),
                    json=json,
                    content=content,
                    headers=sent,
                    timeout=timeout,
                )
            except httpx.TimeoutException:
                return fail("Google did not answer in time.")
            except httpx.HTTPError as e:
                return fail(f"Could not reach Google: {e}")
            status = response.status_code
            if status == 401 and not renewed:
                renewed = True
                if self.refresh_access_token():  # type: ignore[attr-defined]
                    continue
            if status < 400 and raw:
                return ok(response.content)
            try:
                body: Any = response.json() if response.content else {}
            except ValueError:
                body = response.text
            if status < 400:
                return ok(body)
            limited = status == 429 or (
                status == 403 and _reasons(_error_of(body)).keys() & _LIMIT_REASONS
            )
            if attempt < _ATTEMPTS - 1 and (limited or (safe and status >= 500)):
                time.sleep(self._pause(response, attempt))
                continue
            return fail(
                describe_google_error(status, body, self.API_NAME, self.DISPLAY_NAME),
                {"status": status, "body": body},
            )
        return fail("Google is busy. Try again in a minute.")

    @staticmethod
    def _pause(response: httpx.Response, attempt: int) -> float:
        try:
            wanted = float(response.headers.get("retry-after") or 0)
        except ValueError:
            wanted = 0.0
        return min(max(wanted, 2.0 * 2**attempt + random.random()), 30.0)
