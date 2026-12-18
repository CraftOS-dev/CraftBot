"""Entry point of the ``mini_browser_*`` action stubs: validate, route, answer.

``validate(op, input_data)`` turns the LLM's raw input into clean operation
params (types checked, numbers clamped, URLs resolved) or raises
``MiniBrowserError(MINI_BROWSER_INVALID_INPUT)``. ``run_action(op,
input_data)`` answers ``simulated_mode`` without touching the browser,
works out which agent is calling (its own tab), and runs the operation on
the Mini Browser host loop. It never raises: every failure comes back as a
standard action error dict.

Addresses (navigate, tabs new) are resolved on the host loop with the
running core's own settings (search engine, local files) and UI origins,
so the URL check here and the browser's own checks always agree, also
right after settings.json changes.
"""

from __future__ import annotations

import collections
import functools
import itertools
import math
import re
import secrets
import sys
from typing import Any, Awaitable, Callable, Dict, FrozenSet, List, Optional, Tuple

from app.logger import logger
from app.mini_browser import DEFAULT_OWNER, config, observe
from app.mini_browser.errors import (
    MiniBrowserError,
    action_error,
    first_line,
    from_exception,
)

OPS = (
    "navigate",
    "read",
    "click",
    "hover",
    "type",
    "press_key",
    "select_option",
    "scroll",
    "wait",
    "upload_file",
    "login",
    "screenshot",
    "tabs",
    "extract",
    "script",
)
URL_OPS = frozenset({"navigate", "tabs", "script"})

TIMEOUT_MS = (1000, 60000)
NAVIGATE_TIMEOUT_MS = 30000
WAIT_TIMEOUT_MS = 10000
# mini_browser_wait(for_user=true): until the user took control and handed
# it back; 5 minutes by default, at most 15.
FOR_USER_TIMEOUT_MS = (1000, 900000)
FOR_USER_DEFAULT_MS = 300000
TEXT_CHARS = (500, 8000)
READ_TEXT_CHARS = 4000
READ_ELEMENTS = (1, 500)
READ_DEFAULT_ELEMENTS = 150
MAX_TEXT_OFFSET = 2**31 - 1
SCROLL_AMOUNT = (50, 5000)
WAIT_SECONDS = (0.0, 60.0)
MAX_TYPE_CHARS = 20000
MAX_KEYS_CHARS = 64
MAX_WAIT_TEXT_CHARS = 1000
MAX_VALUE_CHARS = 1000
MAX_USERNAME_CHARS = 256
MAX_LOGIN_NAME_CHARS = 100
MAX_URL_CHARS = 8192
MAX_PATHS = 10
MAX_PATH_CHARS = 1024
MAX_ELEMENT_ID = 10**7
MAX_TAB_INDEX = 1000
MAX_OWNER_CHARS = 200

DEFAULT_SEARCH_URL = "https://duckduckgo.com/?q={query}"

# The ContextVar holding the running action's input. Importing its module
# pulls in all of agent_core (seconds), so it is only read when the module
# is already loaded; if it is not, nothing can have set the variable.
_CONTEXT_MODULE = "agent_core.core.impl.action.context"

_MISSING = object()

UrlContext = Dict[str, Any]


# ── value helpers ───────────────────────────────────────────────────────────


def _invalid(detail: str) -> MiniBrowserError:
    return MiniBrowserError("MINI_BROWSER_INVALID_INPUT", detail=detail)


def _get(data: Dict[str, Any], names: Tuple[str, ...]) -> Any:
    for name in names:
        if data.get(name) is not None:
            return data[name]
    return _MISSING


def _blank(value: Any) -> bool:
    return value is _MISSING or (isinstance(value, str) and not value.strip())


def _number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise _invalid(f"{name} must be a number, not true/false.")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            raise _invalid(f"{name} must be a number.") from None
    else:
        raise _invalid(f"{name} must be a number.")
    if not math.isfinite(number):
        raise _invalid(f"{name} must be a finite number.")
    return number


def _clamped_int(
    data: Dict[str, Any],
    name: str,
    default: Optional[int],
    low: int,
    high: int,
    *,
    aliases: Tuple[str, ...] = (),
) -> Optional[int]:
    raw = _get(data, (name,) + aliases)
    if _blank(raw):
        return default
    number = int(round(_number(raw, name)))
    return max(low, min(high, number))


def _clamped_float(
    data: Dict[str, Any], name: str, default: Optional[float], low: float, high: float
) -> Optional[float]:
    raw = _get(data, (name,))
    if _blank(raw):
        return default
    return max(low, min(high, _number(raw, name)))


def _flag(data: Dict[str, Any], name: str, default: bool) -> bool:
    raw = _get(data, (name,))
    if raw is _MISSING:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str):
        text = raw.strip().lower()
        if not text:
            return default
        if text in ("true", "yes", "y", "on", "1"):
            return True
        if text in ("false", "no", "n", "off", "0"):
            return False
    raise _invalid(f"{name} must be true or false.")


def _text(
    data: Dict[str, Any],
    name: str,
    *,
    max_chars: int,
    required: bool = False,
    strip: bool = True,
    allow_empty: bool = False,
    aliases: Tuple[str, ...] = (),
) -> Optional[str]:
    raw = _get(data, (name,) + aliases)
    if raw is _MISSING:
        if required:
            raise _invalid(f"{name} is required.")
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        raw = str(raw)
    if not isinstance(raw, str):
        raise _invalid(f"{name} must be text.")
    value = raw.strip() if strip else raw
    if not value.strip() and not allow_empty:
        if required:
            raise _invalid(f"{name} must not be empty.")
        return None
    if len(value) > max_chars:
        raise _invalid(f"{name} is too long (at most {max_chars} characters).")
    return value


def _choice(
    data: Dict[str, Any], name: str, allowed: Tuple[str, ...], default: str
) -> str:
    raw = _get(data, (name,))
    if _blank(raw):
        return default
    value = str(raw).strip().lower() if isinstance(raw, str) else None
    if value not in allowed:
        raise _invalid(f"{name} must be one of: {', '.join(allowed)}.")
    return value


_ELEMENT_ID_RE = re.compile(r"\s*[\[#]?\s*(\d{1,8})\s*\]?\s*")


def _element_id(data: Dict[str, Any], *, required: bool = True) -> Optional[int]:
    raw = _get(data, ("element_id",))
    if _blank(raw):
        if required:
            raise _invalid(
                "element_id is required: the number in brackets in the latest "
                "page observation, e.g. 3 for [3]."
            )
        return None
    value: Optional[int] = None
    if isinstance(raw, bool):
        value = None
    elif isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str):
        match = _ELEMENT_ID_RE.fullmatch(raw)
        value = int(match.group(1)) if match else None
    if value is None or not 0 <= value <= MAX_ELEMENT_ID:
        raise _invalid(
            "element_id must be a whole number from the latest page observation, "
            "e.g. 3 for [3]."
        )
    return value


def _tab_index(data: Dict[str, Any]) -> Optional[int]:
    raw = _get(data, ("tab", "index"))
    if _blank(raw):
        return None
    value: Optional[int] = None
    if isinstance(raw, bool):
        value = None
    elif isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str) and raw.strip().isdigit():
        value = int(raw.strip())
    if value is None or not 0 <= value <= MAX_TAB_INDEX:
        raise _invalid("tab must be the tab's index from the tabs list, e.g. 1.")
    return value


def _paths(data: Dict[str, Any]) -> List[str]:
    raw = _get(data, ("paths", "path"))
    if isinstance(raw, str):
        raw = [raw]
    if raw is _MISSING or not isinstance(raw, (list, tuple)) or not raw:
        raise _invalid(
            "paths is required: a list of file paths in the agent workspace."
        )
    if len(raw) > MAX_PATHS:
        raise _invalid(f"At most {MAX_PATHS} files can be uploaded at once.")
    cleaned: List[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise _invalid("Every entry of paths must be a file path.")
        path = item.strip()
        if len(path) > MAX_PATH_CHARS or "\x00" in path:
            raise _invalid("A file path is too long or contains invalid characters.")
        cleaned.append(path)
    return cleaned


def _resolve_url(
    text: str, context: Optional[UrlContext], *, allow_history: bool
) -> str:
    """Resolve agent text into a URL, or "back" / "forward" / "reload"."""
    from app.mini_browser import urls

    context = context or {}
    target = urls.resolve(
        text,
        allow_history=allow_history,
        allow_search=True,
        search_url=str(context.get("search_url") or DEFAULT_SEARCH_URL),
        allow_file=bool(context.get("allow_file", False)),
        ui_origins=frozenset(context.get("ui_origins") or ()),
    )
    kind = getattr(target, "kind", "")
    url = getattr(target, "url", "")
    if kind in ("back", "forward", "reload"):
        return kind
    if kind == "url" and isinstance(url, str) and url:
        return url
    raise _invalid("Could not understand that address.")


# ── per-operation validators ────────────────────────────────────────────────


def _v_navigate(data: Dict[str, Any], context: Optional[UrlContext]) -> Dict[str, Any]:
    raw = _text(data, "url", max_chars=MAX_URL_CHARS, required=True)
    return {
        "url": _resolve_url(raw, context, allow_history=True),
        "timeout_ms": _clamped_int(
            data, "timeout_ms", NAVIGATE_TIMEOUT_MS, *TIMEOUT_MS, aliases=("timeout",)
        ),
    }


def _v_read(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {
        "max_text_chars": _clamped_int(
            data, "max_text_chars", READ_TEXT_CHARS, *TEXT_CHARS
        ),
        "max_elements": _clamped_int(
            data, "max_elements", READ_DEFAULT_ELEMENTS, *READ_ELEMENTS
        ),
        "text_offset": _clamped_int(data, "text_offset", 0, 0, MAX_TEXT_OFFSET),
    }


def _v_click(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {
        "element_id": _element_id(data),
        "button": _choice(data, "button", ("left", "right", "middle"), "left"),
        "double": _flag(data, "double", False),
    }


def _v_hover(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {"element_id": _element_id(data)}


def _v_type(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {
        "element_id": _element_id(data),
        "text": _text(
            data,
            "text",
            max_chars=MAX_TYPE_CHARS,
            required=True,
            strip=False,
            allow_empty=True,
        ),
        "submit": _flag(data, "submit", False),
        "clear": _flag(data, "clear", True),
    }


def _v_press_key(
    data: Dict[str, Any], _context: Optional[UrlContext]
) -> Dict[str, Any]:
    from app.mini_browser.ops import parse_keys

    keys = _text(
        data, "keys", max_chars=MAX_KEYS_CHARS, required=True, aliases=("key",)
    )
    return {
        "keys": " ".join(parse_keys(keys)),
        "element_id": _element_id(data, required=False),
    }


def _v_select_option(
    data: Dict[str, Any], _context: Optional[UrlContext]
) -> Dict[str, Any]:
    return {
        "element_id": _element_id(data),
        "value": _text(
            data,
            "value",
            max_chars=MAX_VALUE_CHARS,
            required=True,
            strip=False,
            allow_empty=True,
        ),
    }


def _v_scroll(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {
        "direction": _choice(
            data, "direction", ("down", "up", "top", "bottom"), "down"
        ),
        "amount": _clamped_int(data, "amount", None, *SCROLL_AMOUNT),
    }


def _v_wait(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    for_user = _flag(data, "for_user", False)
    if for_user:
        timeout = _clamped_int(
            data, "timeout_ms", FOR_USER_DEFAULT_MS, *FOR_USER_TIMEOUT_MS
        )
    else:
        timeout = _clamped_int(data, "timeout_ms", WAIT_TIMEOUT_MS, *TIMEOUT_MS)
    return {
        "seconds": _clamped_float(data, "seconds", None, *WAIT_SECONDS),
        "text": _text(data, "text", max_chars=MAX_WAIT_TEXT_CHARS),
        "for_user": for_user,
        "timeout_ms": timeout,
    }


def _v_upload_file(
    data: Dict[str, Any], _context: Optional[UrlContext]
) -> Dict[str, Any]:
    return {"element_id": _element_id(data), "paths": _paths(data)}


def _v_login(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {
        "login_name": _text(data, "login_name", max_chars=MAX_LOGIN_NAME_CHARS),
        "username": _text(data, "username", max_chars=MAX_USERNAME_CHARS),
        "submit": _flag(data, "submit", True),
    }


def _v_screenshot(
    data: Dict[str, Any], _context: Optional[UrlContext]
) -> Dict[str, Any]:
    return {"full_page": _flag(data, "full_page", False)}


def _v_tabs(data: Dict[str, Any], context: Optional[UrlContext]) -> Dict[str, Any]:
    action = _choice(data, "action", ("list", "new", "switch", "close"), "list")
    tab = _tab_index(data)
    if action == "switch" and tab is None:
        raise _invalid(
            "tab is required for action='switch': the tab's index from the tabs list."
        )
    url = None
    if action == "new":
        raw = _text(data, "url", max_chars=MAX_URL_CHARS)
        if raw:
            url = _resolve_url(raw, context, allow_history=False)
    return {"action": action, "tab": tab, "url": url}


MAX_SELECTOR_CHARS = 300
MAX_FIELDS = 20
EXTRACT_LIMIT = (1, 200)
EXTRACT_DEFAULT_LIMIT = 50
SCRIPT_MAX_STEPS = 25
FOR_EACH_LIMIT = (1, 20)
SCRIPT_WAIT_MAX_MS = 10000
_FIELD_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_ -]{0,39}")
_TAKES = ("text", "href", "value")
#: What a script step may do. Not login, uploads, tabs or screenshots.
SCRIPT_STEP_OPS = (
    "navigate",
    "back",
    "click",
    "type",
    "press_key",
    "select_option",
    "hover",
    "scroll",
    "wait",
    "extract",
    "for_each",
)


def _selector(data: Dict[str, Any], name: str, default: Optional[str]) -> Optional[str]:
    value = _text(data, name, max_chars=MAX_SELECTOR_CHARS)
    return default if value is None else value


def _fields(data: Dict[str, Any]) -> Optional[Dict[str, Dict[str, str]]]:
    """``{name: {selector?, take}}``; a bare string is the take (text, href,
    value or attr:<name>). None: the default fields (text and link)."""
    raw = data.get("fields")
    if raw is None or _blank(raw):
        return None
    if not isinstance(raw, dict) or not raw:
        raise _invalid("fields must be an object: {name: {selector, take}}.")
    if len(raw) > MAX_FIELDS:
        raise _invalid(f"fields: at most {MAX_FIELDS}.")
    cleaned: Dict[str, Dict[str, str]] = {}
    for name, spec in raw.items():
        if not isinstance(name, str) or not _FIELD_NAME_RE.fullmatch(name):
            raise _invalid(f"fields: {str(name)[:40]!r} is not a usable field name.")
        if isinstance(spec, str):
            spec = {"take": spec}
        if not isinstance(spec, dict):
            raise _invalid(f"fields.{name} must be an object with selector and take.")
        take = str(spec.get("take") or "text").strip()
        if take not in _TAKES and not re.fullmatch(r"attr:[A-Za-z][\w:-]{0,40}", take):
            raise _invalid(
                f"fields.{name}.take must be text, href, value or attr:<name>."
            )
        if take.lower().startswith("attr:on"):
            raise _invalid(f"fields.{name}: event-handler attributes are not read.")
        entry = {"take": take}
        selector = spec.get("selector")
        if selector is not None and not _blank(selector):
            if not isinstance(selector, str) or len(selector) > MAX_SELECTOR_CHARS:
                raise _invalid(f"fields.{name}.selector must be a CSS selector.")
            entry["selector"] = selector.strip()
        cleaned[name] = entry
    return cleaned


def _v_extract(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {
        "items": _selector(data, "items", "auto"),
        "fields": _fields(data),
        "limit": _clamped_int(data, "limit", EXTRACT_DEFAULT_LIMIT, *EXTRACT_LIMIT),
        "within": _selector(data, "within", None),
    }


def _v_for_each(data: Dict[str, Any], _context: Optional[UrlContext]) -> Dict[str, Any]:
    return {
        "links": _selector(data, "links", "auto"),
        "max": _clamped_int(data, "max", 10, *FOR_EACH_LIMIT),
        "fields": _fields(data),
        "within": _selector(data, "within", None),
    }


def _v_script_wait(
    data: Dict[str, Any], context: Optional[UrlContext]
) -> Dict[str, Any]:
    if _flag(data, "for_user", False):
        raise _invalid("A script cannot wait for the user: use mini_browser_wait.")
    params = _v_wait(data, context)
    params["timeout_ms"] = min(params["timeout_ms"], SCRIPT_WAIT_MAX_MS)
    if params["seconds"] is not None:
        params["seconds"] = min(params["seconds"], SCRIPT_WAIT_MAX_MS / 1000)
    return params


def _v_script(data: Dict[str, Any], context: Optional[UrlContext]) -> Dict[str, Any]:
    raw = data.get("steps")
    if not isinstance(raw, list) or not raw:
        raise _invalid("steps must be a non-empty list of {op, ...} steps.")
    if len(raw) > SCRIPT_MAX_STEPS:
        raise _invalid(f"steps: at most {SCRIPT_MAX_STEPS}.")
    steps: List[Dict[str, Any]] = []
    for index, step in enumerate(raw, start=1):
        if not isinstance(step, dict):
            raise _invalid(f"step {index} must be an object with an op.")
        op = str(step.get("op") or "").strip().lower()
        if op not in SCRIPT_STEP_OPS:
            raise _invalid(
                f"step {index}: op must be one of {', '.join(SCRIPT_STEP_OPS)}."
            )
        fields = {k: v for k, v in step.items() if k != "op"}
        try:
            if op == "back":
                params: Dict[str, Any] = {}
            elif op == "extract":
                params = _v_extract(fields, context)
            elif op == "for_each":
                params = _v_for_each(fields, context)
            elif op == "wait":
                params = _v_script_wait(fields, context)
            else:
                params = _VALIDATORS[op](fields, context)
        except MiniBrowserError as exc:
            detail = (
                str(exc.fields.get("detail") or "invalid")
                if hasattr(exc, "fields")
                else "invalid"
            )
            raise _invalid(f"step {index} ({op}): {detail}") from None
        steps.append({"op": op, "params": params})
    return {
        "steps": steps,
        "allow_cross_origin": _flag(data, "allow_cross_origin", False),
    }


_VALIDATORS: Dict[
    str, Callable[[Dict[str, Any], Optional[UrlContext]], Dict[str, Any]]
] = {
    "navigate": _v_navigate,
    "read": _v_read,
    "click": _v_click,
    "hover": _v_hover,
    "type": _v_type,
    "press_key": _v_press_key,
    "select_option": _v_select_option,
    "scroll": _v_scroll,
    "wait": _v_wait,
    "upload_file": _v_upload_file,
    "login": _v_login,
    "screenshot": _v_screenshot,
    "tabs": _v_tabs,
    "extract": _v_extract,
    "script": _v_script,
}


def validate(
    op: str, input_data: dict, url_context: Optional[UrlContext] = None
) -> dict:
    """Clean params for ``op`` (pure; raises MINI_BROWSER_INVALID_INPUT).

    ``url_context`` (``{search_url, allow_file, ui_origins}``) feeds URL
    resolution for navigate / tabs(new); without it the defaults apply
    (DuckDuckGo search, no file: URLs, no UI origins known). Numbers are
    clamped to their ranges; wrong types and over-long text are refused.
    """
    validator = _VALIDATORS.get(op)
    if validator is None:
        raise _invalid(f"Unknown Mini Browser operation: {str(op)[:40]!r}.")
    data = input_data if isinstance(input_data, dict) else {}
    return validator(data, url_context)


# ── running ─────────────────────────────────────────────────────────────────


def _clean_owner(value: Any) -> Optional[str]:
    if isinstance(value, str):
        value = value.strip()
        if 0 < len(value) <= MAX_OWNER_CHARS:
            return value
    return None


def resolve_owner(input_data: Dict[str, Any]) -> str:
    """The calling agent's session id (its tab owner)."""
    owner = _clean_owner(input_data.get("_session_id"))
    if owner:
        return owner
    module = sys.modules.get(_CONTEXT_MODULE)
    if module is not None:
        try:
            current = module.current_input_data.get()
        except Exception:
            current = None
        if isinstance(current, dict):
            owner = _clean_owner(current.get("_session_id"))
            if owner:
                return owner
    return DEFAULT_OWNER


def core_url_context(core: Any) -> UrlContext:
    """URL resolution context from the running core: the same settings object
    (search engine, local files) and UI origins its own checks use."""
    settings = getattr(core, "settings", None)
    search_url = str(getattr(settings, "search_url", "") or DEFAULT_SEARCH_URL)
    allow_file = bool(getattr(settings, "allow_file_urls", False))
    origins: FrozenSet[str] = frozenset()
    try:
        origins = frozenset(core.ui_origins())
    except Exception as exc:
        logger.debug(f"[MiniBrowser] UI origins unavailable: {type(exc).__name__}")
    return {"search_url": search_url, "allow_file": allow_file, "ui_origins": origins}


_PAGE_STUB: Dict[str, Any] = {
    "url": "about:blank",
    "title": "",
    "elements": [],
    "element_count": 0,
    "elements_truncated": False,
    "text": "",
    "text_offset": 0,
    "text_total": 0,
    "scroll": {"y": 0, "height": 0, "at_bottom": True},
    "tabs": [],
}


def simulated_result(op: str) -> Dict[str, Any]:
    """Canned success for simulated_mode (never touches the browser)."""
    page = {
        **_PAGE_STUB,
        "scroll": dict(_PAGE_STUB["scroll"]),
        "elements": [],
        "tabs": [],
    }
    message = f"Simulated mini_browser {op}."
    if op == "read":
        return {"status": "success", "message": message, **page, "note": "Simulated."}
    if op == "tabs":
        return {"status": "success", "message": message, "tabs": []}
    result: Dict[str, Any] = {"status": "success", "message": message}
    if op == "screenshot":
        result["file_path"] = ""
    if op == "login":
        result.update({"username": "", "site": "", "outcome": "filled"})
    result["page"] = page
    return result


#: Page views get refs p1, p2, ... (unique in this process) plus a nonce.
_PAGE_VIEW_SEQ = itertools.count(1)
#: Per (browser, agent): the url and element keys of its last page view, so
#: the next view of the same page can mark what is new. Bounded (sub-agents
#: come and go).
_LAST_VIEWS: "collections.OrderedDict[Tuple[str, str], Tuple[str, frozenset]]" = (
    collections.OrderedDict()
)
_LAST_VIEWS_MAX = 512


def _new_element_keys(
    core: Any, owner: Optional[str], page: Dict[str, Any]
) -> frozenset:
    """Keys of the elements in ``page`` that the agent's previous view of
    the same page did not show (none on a different page, or when
    everything is new: marking all of it says nothing)."""
    key = (str(getattr(core, "key", "")), str(owner or ""))
    url = str(page.get("url") or "")
    keys = frozenset(
        observe.element_key(e)
        for e in (page.get("elements") or [])
        if isinstance(e, str)
    )
    previous = _LAST_VIEWS.pop(key, None)
    _LAST_VIEWS[key] = (url, keys)
    while len(_LAST_VIEWS) > _LAST_VIEWS_MAX:
        _LAST_VIEWS.popitem(last=False)
    if previous is None or previous[0] != url:
        return frozenset()
    new = keys - previous[1]
    return new if new != keys else frozenset()


def with_page_view(op: str, result: Any, core: Any, owner: Optional[str] = None) -> Any:
    """Tag ``result``'s page view (if it carries one) as an observation the
    agent's context keeps only while it is the newest (``_observation``; see
    agent_core.core.impl.llm.redaction). The page view is rendered as a
    plain-text block; the result's own JSON keeps everything else.

    Off when the core's ``latest_page_view_only`` setting is off.
    """
    if not isinstance(result, dict) or "_observation" in result:
        return result
    settings = getattr(core, "settings", None)
    if not bool(getattr(settings, "latest_page_view_only", True)):
        return result
    if isinstance(result.get("page"), dict):
        page, replaces, kind = result["page"], ["page"], "compact"
    elif op == "read" and isinstance(result.get("elements"), list):
        # A read's observation is the result itself (see ops.read).
        page = {k: result[k] for k in observe.OBSERVATION_KEYS if k in result}
        replaces, kind = sorted(page), "read"
    else:
        return result
    ref = f"p{next(_PAGE_VIEW_SEQ)}:{secrets.token_hex(3)}"
    try:
        new_keys = _new_element_keys(core, owner, page)
        text, stub = observe.render_observation(page, ref, kind=kind, new_keys=new_keys)
        signature = observe.page_signature(page)
    except Exception as exc:  # a malformed view stays JSON, as before
        logger.debug(f"[MiniBrowser] page view not rendered: {type(exc).__name__}")
        return result
    result["_observation"] = {
        "channel": "mini_browser",
        "ref": ref,
        "kind": kind,
        "text": text,
        "stub": stub,
        "replaces": replaces,
        # The event stream shows only this line when the view is identical
        # to the one still in full in the agent's context.
        "signature": signature,
        "same": f'<page ref="{ref}" unchanged: same as page view {{previous}}/>',
    }
    return result


def chain_step_follows() -> bool:
    """Whether the calling action is a chain step that another step follows
    (agent_core's ``current_chain_position``): its result can skip the page
    view, which would renumber the elements the next step acts on."""
    module = sys.modules.get(_CONTEXT_MODULE)
    position = None
    if module is not None:
        try:
            position = module.current_chain_position.get()
        except Exception:
            position = None
    if not (isinstance(position, tuple) and len(position) == 2):
        return False
    index, steps = position
    return isinstance(index, int) and isinstance(steps, int) and index < steps - 1


async def _agent_op(
    core: Any, owner: str, op: str, params: Dict[str, Any], observe: bool
) -> Any:
    if observe:
        return await core.agent_op(owner, op, params)
    return await core.agent_op(owner, op, params, observe=False)


async def _run_validated(
    op: str, params: Dict[str, Any], owner: str, observe: bool, core: Any
) -> Any:
    result = await _agent_op(core, owner, op, params, observe)
    return with_page_view(op, result, core, owner)


async def _run_with_url(
    op: str, data: Dict[str, Any], owner: str, observe: bool, core: Any
) -> Any:
    params = validate(op, data, core_url_context(core))
    result = await _agent_op(core, owner, op, params, observe)
    return with_page_view(op, result, core, owner)


async def run_action(op: str, input_data: dict) -> dict:
    """Run one Mini Browser operation for the calling agent. Never raises.

    Cancellation (the user pressed Stop) still propagates, so the action
    framework can record it.
    """
    data = input_data if isinstance(input_data, dict) else {}
    if data.get("simulated_mode"):
        return simulated_result(op)
    try:
        owner = resolve_owner(data)
        # The browser of the caller's session (a sub-agent's parent session).
        key = config.browser_key(owner)
        if key is None:
            # A sub-agent whose session is unknown never gets a guessed
            # browser (it would see another session's signed-in sites).
            return action_error("MINI_BROWSER_SESSION_GONE")
        # A chain step another step follows leaves out its page view.
        observe = (
            op in ("read", "tabs", "login", "screenshot") or not chain_step_follows()
        )
        if op in URL_OPS:
            # The address is resolved on the host loop, with the core's own
            # settings (see core_url_context).
            runner: Callable[[Any], Awaitable[Any]] = functools.partial(
                _run_with_url, op, dict(data), owner, observe
            )
        else:
            params = validate(op, data)
            runner = functools.partial(_run_validated, op, params, owner, observe)

        from app.mini_browser.host import get_host

        host = get_host()
        logger.debug(f"[MiniBrowser] {op} for {owner} in the browser of {key}")
        result = await host.call(key, runner)
    except MiniBrowserError as exc:
        return from_exception(exc)
    except Exception as exc:
        logger.warning(f"[MiniBrowser] {op} failed unexpectedly: {type(exc).__name__}")
        return action_error("MINI_BROWSER_INTERNAL", detail=first_line(exc))
    if not isinstance(result, dict):
        return action_error(
            "MINI_BROWSER_INTERNAL", detail="the browser returned no result"
        )
    return result
