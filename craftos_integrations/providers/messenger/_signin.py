"""Sign in to Facebook in a real browser window and keep its cookies.

Connect opens Chromium (the Playwright build CraftBot already installs) at
facebook.com. The person signs in exactly as they always do, including
two-factor codes, "Was this you?" checks and saved passwords, and the window
closes by itself once Facebook has set the session cookies. CraftBot never
sees the password: it keeps only the cookies (``c_user``, ``xs``, ``datr``,
``fr``...) and checks them against Facebook before storing the account.

The host drives this through the provider's QR-login methods (the generic
interactive-login contract): ``start`` returns status ``signing_in`` instead
of a QR image, ``status`` polls, ``cancel`` closes the window. Each sign-in
uses a fresh, throwaway browser profile so a second account never picks up
the first one's session.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, Optional

from ...logger import get_logger
from ._session import NOT_INSTALLED_MESSAGE, run_coro

logger = get_logger(__name__)

LOGIN_URL = "https://www.facebook.com/login"
SIGNIN_TIMEOUT = 600.0
# After c_user/xs appear, give Facebook a moment to set the rest (fr, datr).
SETTLE_SECONDS = 8.0
REQUIRED = ("c_user", "xs")
WANTED = ("c_user", "xs", "datr", "fr", "sb", "wd", "presence")

SIGNING_IN_MESSAGE = (
    "Sign in to Facebook in the window CraftBot opened. It closes by itself "
    "once you are signed in."
)
NO_WINDOW_MESSAGE = (
    "CraftBot could not open a sign-in window on this computer. Facebook "
    "Messenger needs a desktop session on the computer running CraftBot to "
    "sign in."
)


class _SignIn:
    def __init__(self) -> None:
        self.id = uuid.uuid4().hex
        self.status = "starting"
        self.message = "Opening a Facebook sign-in window..."
        self.identity = ""
        self.credential: Optional[Dict[str, Any]] = None
        self.cancelled = threading.Event()
        self.launched = threading.Event()
        self.started_at = time.monotonic()
        self.finished_at = 0.0

    def finish(self, status: str, message: str) -> None:
        self.status = status
        self.message = message
        self.finished_at = time.monotonic()
        self.launched.set()

    def view(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "success": self.status not in ("error",),
            "session_id": self.id,
            "status": self.status,
            "message": self.message,
        }
        if self.status == "connected":
            out.update(
                connected=True, identity=self.identity, credential=self.credential
            )
        return out


_SIGNINS: Dict[str, _SignIn] = {}
_LOCK = threading.Lock()


def _cookie_header(cookies: Dict[str, str]) -> str:
    keep = [k for k in WANTED if cookies.get(k)]
    return "; ".join(f"{k}={cookies[k]}" for k in keep)


def verify_cookies(cookie_header: str) -> Dict[str, Any]:
    """Check the cookies against Facebook; return the account they open."""
    from fbchat_v2._core._session import dataGetHome
    from fbchat_v2._features._facebook import _get_user_info

    data = run_coro(dataGetHome(cookie_header))
    if not data or not str(data.get("FacebookID") or "").isdigit():
        raise RuntimeError(
            "Facebook did not accept this sign-in. Try connecting again."
        )
    user_id = str(data["FacebookID"])
    name = ""
    try:
        info = run_coro(_get_user_info.func(data, user_id))
        if isinstance(info, dict) and not info.get("error"):
            name = str(info.get("nameUser") or "")
    except Exception as e:  # noqa: BLE001 - the name is a nicety
        logger.info(f"[MESSENGER] could not read the account name: {e}")
    return {"user_id": user_id, "name": name, "cookies": cookie_header}


def _browser_cookies(context: Any) -> Dict[str, str]:
    out = {}
    for cookie in context.cookies("https://www.facebook.com"):
        domain = str(cookie.get("domain") or "")
        if domain.endswith("facebook.com") and cookie.get("value"):
            out[str(cookie["name"])] = str(cookie["value"])
    return out


def _wait_for_sign_in(signin: _SignIn, context: Any) -> Optional[Dict[str, str]]:
    deadline = signin.started_at + SIGNIN_TIMEOUT
    seen_at: Optional[float] = None
    while not signin.cancelled.is_set():
        if not context.pages:
            signin.finish("cancelled", "The sign-in window was closed.")
            return None
        try:
            cookies = _browser_cookies(context)
        except Exception:  # noqa: BLE001 - the browser itself was closed
            signin.finish("cancelled", "The sign-in window was closed.")
            return None
        if all(cookies.get(k) for k in REQUIRED):
            seen_at = seen_at or time.monotonic()
            settled = all(cookies.get(k) for k in ("datr", "fr"))
            if settled or time.monotonic() - seen_at >= SETTLE_SECONDS:
                return cookies
        if time.monotonic() >= deadline:
            signin.finish("timeout", "The sign-in took too long. Start again.")
            return None
        pages = context.pages
        if not pages:
            continue  # closed while we looked: reported on the next pass
        try:
            pages[0].wait_for_timeout(1000)
        except Exception:  # noqa: BLE001 - the page closed during the wait
            time.sleep(0.2)
    signin.finish("cancelled", "Sign-in cancelled.")
    return None


def _run(signin: _SignIn, launcher: Optional[Callable[..., Any]]) -> None:
    profile = tempfile.mkdtemp(prefix="craftbot-messenger-signin-")
    try:
        if launcher is not None:
            cookies = launcher(signin, profile)
        else:
            cookies = _run_browser(signin, profile)
        if cookies is None:
            if not signin.finished_at:
                if signin.cancelled.is_set():
                    signin.finish("cancelled", "Sign-in cancelled.")
                else:
                    signin.finish("error", "The sign-in window stopped unexpectedly.")
            return
        signin.status = "promoting"
        signin.message = "Signed in. Connecting to Messenger..."
        credential = verify_cookies(_cookie_header(cookies))
        signin.identity = credential["user_id"]
        signin.credential = credential
        who = credential["name"] or credential["user_id"]
        signin.finish("connected", f"Connected Messenger for {who}.")
    except ImportError as e:
        logger.warning(f"[MESSENGER] sign-in unavailable: {e}")
        signin.finish("error", NOT_INSTALLED_MESSAGE)
    except Exception as e:  # noqa: BLE001 - shown to the person
        logger.warning(f"[MESSENGER] sign-in failed: {type(e).__name__}: {e}")
        signin.finish("error", str(e) or "Sign-in failed.")
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def _run_browser(signin: _SignIn, profile: str) -> Optional[Dict[str, str]]:
    # Before the window opens: a sign-in is useless without the library, and
    # signing in only to be told so afterwards wastes the person's effort.
    import fbchat_v2  # noqa: F401
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        try:
            context = pw.chromium.launch_persistent_context(
                profile,
                headless=False,
                no_viewport=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[MESSENGER] sign-in window failed to open: {e}")
            signin.finish("error", NO_WINDOW_MESSAGE)
            return None
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(LOGIN_URL, wait_until="domcontentloaded")
            page.bring_to_front()
            signin.status = "signing_in"
            signin.message = SIGNING_IN_MESSAGE
            signin.launched.set()
            return _wait_for_sign_in(signin, context)
        finally:
            try:
                context.close()
            except Exception:  # noqa: BLE001 - already closed by the person
                pass


def start(launcher: Optional[Callable[..., Any]] = None) -> Dict[str, Any]:
    """Open the sign-in window. Blocks until it is open (or failed)."""
    _prune()
    with _LOCK:
        for other in _SIGNINS.values():
            if other.status in ("starting", "signing_in"):
                other.cancelled.set()
        signin = _SignIn()
        _SIGNINS[signin.id] = signin
    threading.Thread(
        target=_run, args=(signin, launcher), name="messenger-signin", daemon=True
    ).start()
    # Hosts call this under a 60-second ceiling; Chromium opens in seconds.
    signin.launched.wait(40)
    return signin.view()


def status(session_id: str) -> Dict[str, Any]:
    signin = _SIGNINS.get(session_id)
    if signin is None:
        return {
            "success": False,
            "session_id": session_id,
            "status": "error",
            "message": "This sign-in is no longer running. Start again.",
        }
    _prune()
    return signin.view()


def _prune() -> None:
    """Forget finished sign-ins a while after they end (late pollers still
    get the final answer)."""
    now = time.monotonic()
    with _LOCK:
        for key, signin in list(_SIGNINS.items()):
            if signin.finished_at and now - signin.finished_at > 300:
                _SIGNINS.pop(key, None)


def cancel(session_id: str) -> Dict[str, Any]:
    signin = _SIGNINS.get(session_id)
    if signin is not None:
        signin.cancelled.set()
    return {"success": True, "message": "Sign-in cancelled."}
