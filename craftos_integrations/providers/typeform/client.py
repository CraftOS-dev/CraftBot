"""Typeform client: forms, responses, translations, webhooks and looks.

One account = one Typeform user. Forms, workspaces and themes are given by
name, link or id. Responses are kept in the data center of the account, which
may be another server than the one for forms: every form says which.
"""

from __future__ import annotations

import base64
import csv
import io
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._rest import (
    FILE_TIMEOUT,
    ApiError,
    RestClient,
    RestCredential,
    SignIn,
    clean,
    compact,
    ok,
    pick,
    read_file,
    save_file,
    seg,
    text,
    within,
)

# Accounts of the newer European data center know only their own server.
SERVERS = ("https://api.typeform.com", "https://api.typeform.eu")
KEEP_FORM = 300.0  # seconds
PAGE = 1000  # responses in one request, the most there can be
MOST_RESPONSES = 50_000  # that go into one file or one summary
KINDS = (
    "short_text",
    "long_text",
    "multiple_choice",
    "dropdown",
    "yes_no",
    "email",
    "number",
    "date",
    "phone_number",
    "website",
    "rating",
    "opinion_scale",
    "nps",
    "ranking",
    "picture_choice",
    "checkbox",
    "legal",
    "file_upload",
    "contact_info",
    "matrix",
    "signature",
    "payment",
    "calendly",
    "google_calendar",
    "multi_format",
    "statement",
    "group",
)
VALIDATIONS = (
    "required",
    "max_length",
    "min_value",
    "max_value",
    "min_selection",
    "max_selection",
)
# What Typeform adds to a form and does not take back.
READ_ONLY = ("id", "_links", "self", "created_at", "last_updated_at", "published_at")


@dataclass
class TypeformCredential(RestCredential):
    server: str = SERVERS[0]


TYPEFORM = IntegrationSpec(
    name="typeform",
    platform_id="typeform",
    cred_class=TypeformCredential,
    cred_file="typeform.json",
)


# ── values ──────────────────────────────────────────────────────────────


def moment(value: Optional[str], end: bool = False) -> Optional[str]:
    """ISO time in UTC for a date or a date and time. ``end`` of a day."""
    if not value:
        return None
    given = str(value).strip()
    try:
        when = datetime.fromisoformat(given.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"'{given}' is not a date such as 2027-01-15.") from None
    if end and len(given) == 10:
        when += timedelta(days=1)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def field_of(question: Dict[str, Any]) -> Dict[str, Any]:
    """Typeform's field for a question.

    ``question``, ``type`` and what the type needs: ``choices`` (texts),
    ``questions`` of a group, a rule such as ``required``. Anything else goes
    to Typeform as a property of the field: steps, labels, randomize...
    """
    given = dict(question)
    kind = given.pop("type", "short_text")
    if kind not in KINDS:
        raise ValueError(f"A question's type is one of {', '.join(KINDS)}.")
    title = given.pop("question", None) or given.pop("title", None)
    if not title:
        raise ValueError(f"The {kind} question has no text in question.")
    out: Dict[str, Any] = {"type": kind, "title": title}
    for key in ("id", "ref", "attachment", "layout"):
        value = given.pop(key, None)
        if value:
            out[key] = value
    rules = {k: given.pop(k) for k in VALIDATIONS if k in given}
    if rules:
        out["validations"] = rules
    properties = dict(given.pop("properties", None) or {})
    choices = given.pop("choices", None)
    if choices:
        properties["choices"] = [
            c if isinstance(c, dict) else {"label": str(c)} for c in choices
        ]
    inside = given.pop("questions", None)
    if inside:
        properties["fields"] = [field_of(q) for q in inside]
    properties.update(given)
    if properties:
        out["properties"] = properties
    return out


def questions_in(fields: Any, above: str = "") -> Iterator[Dict[str, Any]]:
    """Every field of a form, also those inside groups."""
    for one in fields or []:
        yield {**one, "above": above}
        yield from questions_in(
            (one.get("properties") or {}).get("fields"), one.get("title") or ""
        )


def lean_question(one: Dict[str, Any]) -> Dict[str, Any]:
    properties = one.get("properties") or {}
    return compact(
        {
            "id": one.get("id"),
            "ref": one.get("ref"),
            "type": one.get("type"),
            "question": one.get("title"),
            "in_group": one.get("above"),
            "description": properties.get("description"),
            "required": (one.get("validations") or {}).get("required") or None,
            "choices": [c.get("label") for c in properties.get("choices") or []],
            "steps": properties.get("steps"),
        }
    )


def value_of(answer: Dict[str, Any]) -> Any:
    """An answer as people read it."""
    kind = answer.get("type") or ""
    value = answer.get(kind)
    if kind == "choice" and isinstance(value, dict):
        return value.get("label") or value.get("other")
    if kind == "choices" and isinstance(value, dict):
        other = [value["other"]] if value.get("other") else []
        return [*(value.get("labels") or []), *other]
    return value


def cell(value: Any) -> Any:
    if isinstance(value, list):
        return "; ".join(str(v) for v in value)
    if isinstance(value, dict):
        return "; ".join(f"{k}: {v}" for k, v in value.items())
    if isinstance(value, bool):
        return "yes" if value else "no"
    return "" if value is None else value


@register_client
class TypeformClient(RestClient):
    spec = TYPEFORM
    PLATFORM_ID = TYPEFORM.platform_id
    SERVICE = "Typeform"
    CREDENTIAL = TypeformCredential
    HINTS = {404: "Check the name or id."}
    SIGN_IN = SignIn(
        authorize_url=f"{SERVERS[0]}/oauth/authorize",
        token_url=f"{SERVERS[0]}/oauth/token",
        scopes=(
            "offline_access",
            "accounts:read",
            "forms:read",
            "forms:write",
            "responses:read",
            "responses:write",
            "webhooks:read",
            "webhooks:write",
            "workspaces:read",
            "workspaces:write",
            "themes:read",
            "themes:write",
            "images:read",
            "images:write",
        ),
        id_key="TYPEFORM_SHARED_CLIENT_ID",
    )

    def __init__(self) -> None:
        super().__init__()
        self._forms: Dict[str, Tuple[float, Dict[str, Any]]] = {}

    def _base(self) -> str:
        return self._load().server

    def _message(self, body: Any) -> str:
        if not isinstance(body, dict):
            return ""
        said = text(body.get("description")) or text(body.get("code"))
        details = [
            f"{text(d.get('field'))} {text(d.get('description') or d.get('code'))}".strip()
            for d in body.get("details") or []
            if isinstance(d, dict)
        ]
        return "; ".join([said, *details[:6]]) if details else said

    def _problem(self, response: httpx.Response, body: Any) -> str:
        """A dead token comes as 403, like a missing right."""
        said = super()._problem(response, body)
        if response.status_code == 403:
            if isinstance(body, dict) and body.get("code") == "AUTHENTICATION_FAILED":
                return (
                    "Typeform does not accept this sign-in any more. Reconnect "
                    "Typeform in Settings."
                )
            return (
                f"{said}. The token has no scope for this, or the plan leaves it out."
            )
        return said

    # ── who ──────────────────────────────────────────────────────────

    def find_server(self) -> Dict[str, Any]:
        """The user, from the server that knows the token."""
        for server in SERVERS:
            self._load().server = server
            try:
                return self._call("GET", "/me")
            except ApiError as e:
                refused = e.status == 401 or (
                    e.status == 403 and "not accept" in str(e)
                )
                if not refused:
                    raise
        raise ApiError("Typeform does not know this token.", 401)

    def get_account(self) -> Result:
        me = self._call("GET", "/me")
        keep = ("alias", "email", "language")
        spaces = [pick(w, "id", "name") for w in self._workspaces()]
        return ok({"user": pick(me, *keep), "workspaces": spaces})

    # ── names to ids ─────────────────────────────────────────────────

    def _all(self, path: str, **params: Any) -> List[Dict[str, Any]]:
        """Up to 1,000 rows of a list."""
        rows: List[Dict[str, Any]] = []
        for page in range(1, 6):
            query = {**params, "page": page, "page_size": 200}
            body = self._call("GET", path, params=query)
            rows += body.get("items") or []
            if page >= int(body.get("page_count") or 1):
                break
        return rows

    @staticmethod
    def _one(rows: List[Dict[str, Any]], given: str, name: str, kind: str) -> Any:
        wanted = given.lower()
        hits = [r for r in rows if str(r.get("id")) == given]
        hits = hits or [r for r in rows if str(r.get(name)).strip().lower() == wanted]
        if len(hits) == 1:
            return hits[0]
        if hits:
            ids = ", ".join(str(r["id"]) for r in hits)
            raise ValueError(f"Several are named '{given}': {ids}. Give the id.")
        seen = ", ".join(str(r.get(name)) for r in rows[:30]) or "none"
        raise ValueError(f"There is no {kind} '{given}'. There are: {seen}.")

    def _workspaces(self) -> List[Dict[str, Any]]:
        return self._all("/workspaces")

    def _workspace(self, workspace: str) -> str:
        return self._one(self._workspaces(), text(workspace), "name", "workspace")["id"]

    def _theme(self, theme: str) -> str:
        return self._one(self._all("/themes"), text(theme), "name", "theme")["id"]

    def _link(self, kind: str, found: str) -> Dict[str, str]:
        return {"href": f"{self._base()}/{kind}/{found}"}

    def _read(self, form_id: str) -> Dict[str, Any]:
        found = self._call("GET", f"/forms/{seg(form_id)}")
        self._forms[found.get("id") or form_id] = (time.monotonic(), found)
        return found

    def _form(self, form: str, fresh: bool = False) -> Dict[str, Any]:
        """A form with its questions, by link, id or title."""
        given = text(form)
        link = re.search(r"/(?:to|form|forms)/([A-Za-z0-9]+)", given)
        found = link.group(1) if link else given
        at, kept = self._forms.get(found, (0.0, {}))
        if kept and not fresh and time.monotonic() - at < KEEP_FORM:
            return kept
        if re.fullmatch(r"[A-Za-z0-9]{5,14}", found):
            try:
                return self._read(found)
            except ApiError as e:
                if e.status != 404 or link:
                    raise  # else it may be a title of one word
        rows = self._all("/forms", search=given)
        return self._read(self._one(rows, given, "title", "form")["id"])

    def _data(self, form: Dict[str, Any]) -> str:
        """Where the responses and webhooks of a form are."""
        link = text((form.get("_links") or {}).get("responses"))
        host = urlparse(link).hostname or ""
        known = host.endswith((".typeform.com", ".typeform.eu"))
        base = f"https://{host}" if known else self._base()
        return f"{base}/forms/{seg(form['id'])}"

    # ── forms ────────────────────────────────────────────────────────

    def list_forms(
        self,
        words: Optional[str] = None,
        workspace: Optional[str] = None,
        limit: int = 50,
        page: int = 1,
    ) -> Result:
        params = {
            "search": words,
            "workspace_id": self._workspace(workspace) if workspace else None,
            "sort_by": "last_updated_at",
            "order_by": "desc",
            "page": int(page or 1),
            "page_size": within(limit, 200),
        }
        body = self._call("GET", "/forms", params=params)
        rows = [
            compact(
                {
                    **pick(f, "id", "title", "last_updated_at"),
                    "link": (f.get("_links") or {}).get("display"),
                    "public": (f.get("settings") or {}).get("is_public"),
                }
            )
            for f in body.get("items") or []
        ]
        more = (
            int(page or 1) + 1
            if int(page or 1) < int(body.get("page_count") or 0)
            else None
        )
        return ok(
            clean({"forms": rows, "total": body.get("total_items"), "next_page": more})
        )

    @staticmethod
    def _lean_form(form: Dict[str, Any]) -> Dict[str, Any]:
        settings = form.get("settings") or {}
        return compact(
            {
                "id": form.get("id"),
                "title": form.get("title"),
                "link": (form.get("_links") or {}).get("display"),
                "public": settings.get("is_public"),
                "language": settings.get("language"),
                "questions": [
                    lean_question(q) for q in questions_in(form.get("fields"))
                ],
                "hidden": form.get("hidden"),
            }
        )

    def get_form(self, form: str, whole: bool = False) -> Result:
        """``whole``: all of it as Typeform keeps it, for replace_definition."""
        found = self._form(form, fresh=True)
        if whole:
            return ok({"definition": found})
        out = self._lean_form(found)
        screens = {
            "welcome": found.get("welcome_screens"),
            "endings": found.get("thankyou_screens"),
        }
        for name, rows in screens.items():
            out[name] = [s.get("title") for s in rows or []]
        out["has_logic"] = bool(found.get("logic"))
        return ok(compact(out))

    def create_form(
        self,
        title: str,
        questions: List[Dict[str, Any]],
        workspace: Optional[str] = None,
        theme: Optional[str] = None,
        welcome: Optional[Dict[str, Any]] = None,
        ending: Optional[Dict[str, Any]] = None,
        hidden: Optional[List[str]] = None,
        logic: Optional[List[Dict[str, Any]]] = None,
        language: Optional[str] = None,
        public: bool = True,
    ) -> Result:
        if workspace:
            place = self._workspace(workspace)
        else:
            rows = self._workspaces()
            if not rows:
                raise ValueError("The user has no workspace for the form.")
            place = next((r for r in rows if r.get("default")), rows[0])["id"]
        body = {
            "title": title,
            "fields": [field_of(q) for q in questions],
            "workspace": self._link("workspaces", place),
            "theme": self._link("themes", self._theme(theme)) if theme else None,
            "welcome_screens": [self._screen(welcome)] if welcome else None,
            "thankyou_screens": [self._screen(ending, True)] if ending else None,
            "hidden": hidden or None,
            "logic": logic or None,
            "settings": clean({"language": language, "is_public": public}),
        }
        return ok(self._lean_form(self._call("POST", "/forms", json=clean(body))))

    @staticmethod
    def _screen(screen: Dict[str, Any], last: bool = False) -> Dict[str, Any]:
        """title, description, button_text, and redirect_url for the end."""
        given = dict(screen)
        title = given.pop("title", None)
        if not title:
            raise ValueError("A welcome or ending screen needs a title.")
        properties = dict(given)
        if last:
            # The end has no text of its own below the title.
            more = properties.pop("description", None)
            title = f"{title}\n{more}" if more else title
        properties["show_button"] = bool(
            not last or given.get("button_text") or given.get("redirect_url")
        )
        if given.get("redirect_url"):
            properties["button_mode"] = "redirect"
        return {"title": title, "properties": properties}

    def update_form(
        self,
        form: str,
        title: Optional[str] = None,
        public: Optional[bool] = None,
        workspace: Optional[str] = None,
        theme: Optional[str] = None,
        share_title: Optional[str] = None,
        share_text: Optional[str] = None,
    ) -> Result:
        """The things around the questions. Answers and questions stay."""
        found = self._form(form, fresh=True)
        changes: List[Tuple[str, Any]] = []
        if title:
            changes.append(("/title", title))
        if public is not None:
            changes.append(("/settings/is_public", bool(public)))
        if workspace:
            place = self._link("workspaces", self._workspace(workspace))
            changes.append(("/workspace", place))
        if theme:
            changes.append(("/theme", self._link("themes", self._theme(theme))))
        if share_title or share_text:
            meta = dict((found.get("settings") or {}).get("meta") or {})
            meta.update(clean({"title": share_title, "description": share_text}))
            changes.append(("/settings/meta", meta))
        if not changes:
            raise ValueError("Give at least one thing to change.")
        body = [{"op": "replace", "path": p, "value": v} for p, v in changes]
        self._call("PATCH", f"/forms/{found['id']}", json=body)
        self._forms.pop(found["id"], None)
        return ok({"id": found["id"], "changed": [p.strip("/") for p, _v in changes]})

    def _put(self, form_id: str, definition: Dict[str, Any]) -> Dict[str, Any]:
        body = {k: v for k, v in definition.items() if k not in READ_ONLY}
        done = self._call("PUT", f"/forms/{seg(form_id)}", json=body)
        self._forms.pop(form_id, None)
        return done

    def replace_definition(self, form: str, definition: Dict[str, Any]) -> Result:
        """For logic, scores and layout. A question that is left out goes, with
        its answers."""
        if not definition.get("title") or not definition.get("fields"):
            raise ValueError(
                "definition is the whole form: title, fields and the rest."
            )
        found = self._form(form)
        return ok(self._lean_form(self._put(found["id"], definition)))

    def add_questions(
        self,
        form: str,
        questions: List[Dict[str, Any]],
        before: Optional[str] = None,
    ) -> Result:
        """At the end, or before another question."""
        found = self._form(form, fresh=True)
        fields = list(found.get("fields") or [])
        place = len(fields)
        if before:
            target = self._question(found, before)
            place = next(
                (n for n, f in enumerate(fields) if f.get("id") == target["id"]), place
            )
        fields[place:place] = [field_of(q) for q in questions]
        return ok(self._lean_form(self._put(found["id"], {**found, "fields": fields})))

    def _question(self, form: Dict[str, Any], question: str) -> Dict[str, Any]:
        """By id, ref or text."""
        rows = list(questions_in(form.get("fields")))
        given = text(question)
        for key in ("id", "ref"):
            for row in rows:
                if row.get(key) == given:
                    return row
        return self._one(rows, given, "title", "question")

    def _edit(self, fields: List[Dict[str, Any]], target: str, change: Any) -> bool:
        """Change one field in place, also in a group. None deletes it."""
        for n, one in enumerate(fields):
            if one.get("id") == target:
                if change is None:
                    del fields[n]
                else:
                    fields[n] = change(one)
                return True
            inside = (one.get("properties") or {}).get("fields")
            if inside and self._edit(inside, target, change):
                return True
        return False

    def update_question(
        self, form: str, question: str, change: Dict[str, Any]
    ) -> Result:
        """``change`` has the parts to change, written as for a new question."""
        found = self._form(form, fresh=True)
        target = self._question(found, question)
        if change.get("type", target["type"]) != target["type"]:
            raise ValueError(
                "A question keeps its type. Add a new one and delete this one."
            )

        def merged(old: Dict[str, Any]) -> Dict[str, Any]:
            title = change.get("question") or change.get("title") or old.get("title")
            new = field_of({**change, "type": old["type"], "question": title})
            out = {**old, **new}
            for part in ("properties", "validations"):
                both = {**(old.get(part) or {}), **(new.get(part) or {})}
                if both:
                    out[part] = both
            labels = {
                c.get("label"): c
                for c in (old.get("properties") or {}).get("choices") or []
            }
            if "choices" in change:
                # A choice that stays keeps its id, and so its answers.
                out["properties"]["choices"] = [
                    {**labels.get(c.get("label"), {}), **c}
                    for c in out["properties"]["choices"]
                ]
            return out

        self._edit(found["fields"], target["id"], merged)
        return ok(self._lean_form(self._put(found["id"], found)))

    def delete_question(self, form: str, question: str) -> Result:
        found = self._form(form, fresh=True)
        target = self._question(found, question)
        self._edit(found["fields"], target["id"], None)
        # Rules that belong to the question cannot stay without it.
        rules = [
            r for r in found.get("logic") or [] if r.get("ref") != target.get("ref")
        ]
        if "logic" in found:
            found["logic"] = rules
        self._put(found["id"], found)
        return ok({"deleted": target.get("title"), "form": found["id"]})

    def copy_form(
        self, form: str, title: str, workspace: Optional[str] = None
    ) -> Result:
        """Questions, logic and look; no responses."""
        found = self._form(form, fresh=True)
        body = {k: v for k, v in found.items() if k not in READ_ONLY}

        def without_ids(value: Any) -> Any:
            if isinstance(value, dict):
                return {k: without_ids(v) for k, v in value.items() if k != "id"}
            return [without_ids(v) for v in value] if isinstance(value, list) else value

        for part in ("fields", "welcome_screens", "thankyou_screens"):
            body[part] = without_ids(body.get(part) or [])
        # Typeform makes its own standard ending again.
        body["thankyou_screens"] = [
            s for s in body["thankyou_screens"] if s.get("ref") != "default_tys"
        ]
        body["title"] = title
        if workspace:
            body["workspace"] = self._link("workspaces", self._workspace(workspace))
        return ok(self._lean_form(self._call("POST", "/forms", json=clean(body))))

    def delete_form(self, form: str) -> Result:
        found = self._form(form)
        self._call("DELETE", f"/forms/{found['id']}")
        self._forms.pop(found["id"], None)
        return ok({"deleted": found["id"], "title": found.get("title")})

    def get_messages(self, form: str) -> Result:
        """Buttons, hints and error texts."""
        found = self._form(form)
        return ok({"messages": self._call("GET", f"/forms/{found['id']}/messages")})

    def update_messages(self, form: str, messages: Dict[str, str]) -> Result:
        found = self._form(form)
        path = f"/forms/{found['id']}/messages"
        now = self._call("GET", path)
        wrong = [k for k in messages if k not in now]
        if wrong and now:
            raise ValueError(
                f"There is no message '{wrong[0]}'. get_typeform_messages lists them."
            )
        self._call("PUT", path, json={**now, **messages})
        return ok({"form": found["id"], "changed": list(messages)})

    # ── responses ────────────────────────────────────────────────────

    @staticmethod
    def _titles(form: Dict[str, Any]) -> Dict[str, str]:
        """Field ids to texts. Two questions with one text stay apart."""
        out: Dict[str, str] = {}
        used: Counter = Counter()
        for one in questions_in(form.get("fields")):
            title = " ".join(str(one.get("title") or one.get("ref")).split())
            used[title] += 1
            out[one["id"]] = title if used[title] == 1 else f"{title} ({used[title]})"
        return out

    @staticmethod
    def _lean_response(row: Dict[str, Any], titles: Dict[str, str]) -> Dict[str, Any]:
        answers = {}
        for answer in row.get("answers") or []:
            if answer:
                key = (answer.get("field") or {}).get("id")
                answers[titles.get(key, key)] = value_of(answer)
        return {
            "response_id": row.get("response_id") or row.get("token"),
            **pick(row, "submitted_at", "hidden"),
            "answers": answers,
            **(
                {"score": (row.get("calculated") or {}).get("score")}
                if row.get("calculated")
                else {}
            ),
        }

    def _type(self, kind: Optional[str]) -> Optional[str]:
        if kind and kind not in ("completed", "partial", "started"):
            raise ValueError("kind is completed, partial or started.")
        return kind or None

    def list_responses(
        self,
        form: str,
        words: Optional[str] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        kind: str = "completed",
        limit: int = 25,
        before: Optional[str] = None,
        save_to: Optional[str] = None,
    ) -> Result:
        """Newest first. ``save_to`` writes all of them into a CSV file."""
        found = self._form(form)
        titles = self._titles(found)
        params = {
            "query": words,
            "since": moment(since),
            "until": moment(until, end=True),
            "response_type": self._type(kind),
            "page_size": within(limit, PAGE),
            "before": before,
        }
        path = f"{self._data(found)}/responses"
        if save_to:
            rows = self._every(path, params)
            return ok(self._sheet(found, titles, rows, save_to))
        body = self._call("GET", path, params=params)
        rows = [self._lean_response(r, titles) for r in body.get("items") or []]
        more = rows[-1]["response_id"] if len(rows) >= within(limit, PAGE) else None
        out = {"responses": rows, "total": body.get("total_items"), "next": more}
        return ok(clean(out))

    def _every(self, path: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        query = {**params, "page_size": PAGE}
        while len(rows) < MOST_RESPONSES:
            part = self._call("GET", path, params=query, timeout=FILE_TIMEOUT)
            items = part.get("items") or []
            rows += items
            if len(items) < PAGE:
                break
            query["before"] = items[-1].get("token") or items[-1].get("response_id")
        return rows

    def _sheet(
        self,
        form: Dict[str, Any],
        titles: Dict[str, str],
        rows: List[Dict[str, Any]],
        folder: str,
    ) -> Dict[str, Any]:
        lean = [self._lean_response(r, titles) for r in rows]
        # A group has no answer of its own.
        groups = {
            q["id"]
            for q in questions_in(form.get("fields"))
            if q.get("type") == "group"
        }
        asked = [t for key, t in titles.items() if key not in groups]
        # Answers to questions that are gone by now keep their column too.
        asked += [
            k
            for k in dict.fromkeys(k for r in lean for k in r["answers"])
            if k not in asked
        ]
        hidden = list(dict.fromkeys(k for r in lean for k in r.get("hidden") or {}))
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(["Response", "Submitted", *asked, *hidden])
        for row in lean:
            writer.writerow(
                [
                    row["response_id"],
                    row.get("submitted_at", ""),
                    *(cell(row["answers"].get(k)) for k in asked),
                    *(cell((row.get("hidden") or {}).get(k)) for k in hidden),
                ]
            )
        name = f"{form.get('title') or form['id']} responses.csv"
        data = out.getvalue().encode("utf-8-sig")
        return {"file": save_file(folder, name, data), "saved": len(lean)}

    def find_responses(
        self,
        form: str,
        answers: Optional[Dict[str, Any]] = None,
        hidden: Optional[Dict[str, str]] = None,
        tags: Optional[List[str]] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        words: Optional[str] = None,
        limit: int = 25,
        before: Optional[str] = None,
    ) -> Result:
        """Those that match everything. ``answers`` is question to answer."""
        found = self._form(form)
        filters: List[Dict[str, Any]] = []
        for question, value in (answers or {}).items():
            key = f"answers.{self._question(found, question)['id']}"
            filters.append(self._filter(key, value))
        for name, value in (hidden or {}).items():
            filters.append(self._filter(f"hidden.{name}", value))
        if tags:
            filters.append(self._filter("tags", tags))
        span = {
            "start": self._seconds(moment(since)),
            "end": self._seconds(moment(until, end=True)),
        }
        if clean(span):
            value = {"interval": clean(span)}
            filters.append(
                {"field": "timestamp", "operator": "interval", "value": value}
            )
        if not filters and not words:
            raise ValueError("Give at least one thing to look for.")
        body = {
            "filter_group": {"filters": filters} if filters else None,
            "query": words,
            "response_type": ["completed"],
            "size": within(limit, PAGE),
            "before_response_id": before,
        }
        path = f"{self._data(found)}/responses/search"
        got = self._call("POST", path, json=clean(body), safe=True)
        titles = self._titles(found)
        rows = [self._lean_response(r, titles) for r in got.get("items") or []]
        more = rows[-1]["response_id"] if len(rows) >= within(limit, PAGE) else None
        out = {"responses": rows, "total": got.get("total_items"), "next": more}
        return ok(clean(out))

    @staticmethod
    def _seconds(when: Optional[str]) -> Optional[int]:
        if not when:
            return None
        return int(datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp())

    @staticmethod
    def _filter(field: str, value: Any) -> Dict[str, Any]:
        if isinstance(value, list):
            found = {"text_list": [str(v) for v in value]}
            return {"field": field, "operator": "any_of", "value": found}
        if isinstance(value, bool):
            found = {"boolean": value}
        elif isinstance(value, (int, float)):
            found = {"number": value}
        else:
            found = {"text": str(value)}
        return {"field": field, "operator": "equals", "value": found}

    def summarize_responses(
        self, form: str, since: Optional[str] = None, until: Optional[str] = None
    ) -> Result:
        """Counted here from the responses: choices, averages, NPS."""
        found = self._form(form)
        params = {
            "since": moment(since),
            "until": moment(until, end=True),
            "response_type": "completed",
        }
        rows = self._every(f"{self._data(found)}/responses", params)
        given: Dict[str, List[Any]] = {}
        for row in rows:
            for answer in row.get("answers") or []:
                if answer:
                    key = (answer.get("field") or {}).get("id")
                    given.setdefault(key, []).append(value_of(answer))
        titles, out = self._titles(found), []
        for one in questions_in(found.get("fields")):
            values = given.get(one["id"]) or []
            if values:
                about = self._count(one.get("type") or "", values)
                out.append(
                    {"question": titles[one["id"]], "answers": len(values), **about}
                )
        return ok(
            {"form": found.get("title"), "responses": len(rows), "questions": out}
        )

    @staticmethod
    def _count(kind: str, values: List[Any]) -> Dict[str, Any]:
        numbers = [
            v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)
        ]
        if numbers and len(numbers) == len(values):
            out: Dict[str, Any] = {
                "average": round(sum(numbers) / len(numbers), 2),
                "lowest": min(numbers),
                "highest": max(numbers),
            }
            if kind == "nps":
                good = sum(n >= 9 for n in numbers)
                bad = sum(n <= 6 for n in numbers)
                out["nps"] = round(100 * (good - bad) / len(numbers))
            return out
        if kind in ("multiple_choice", "dropdown", "picture_choice", "yes_no", "legal"):
            flat = [
                v for one in values for v in (one if isinstance(one, list) else [one])
            ]
            counts = Counter(str(cell(v)) for v in flat).most_common(30)
            return {"counts": dict(counts)}
        if kind == "ranking":
            places: Dict[str, List[int]] = {}
            for order in values:
                for n, label in enumerate(order if isinstance(order, list) else []):
                    places.setdefault(str(label), []).append(n + 1)
            means = {k: round(sum(v) / len(v), 2) for k, v in places.items()}
            return {"average_place": dict(sorted(means.items(), key=lambda p: p[1]))}
        return {"examples": [cell(v) for v in values[:5]]}

    def delete_responses(self, form: str, response_ids: List[str]) -> Result:
        """For good. Typeform needs some time for it."""
        found = self._form(form)
        if not response_ids:
            raise ValueError("response_ids is empty.")
        body = {"included_response_ids": response_ids}
        self._call("DELETE", f"{self._data(found)}/responses", json=body)
        return ok({"deleted": len(response_ids), "form": found["id"]})

    def download_files(
        self, form: str, folder: str, file_url: Optional[str] = None
    ) -> Result:
        """All files that people uploaded, as one zip, or one of them."""
        found = self._form(form)
        base = self._data(found)
        if file_url:
            given = urlparse(file_url)
            path = f"/forms/{found['id']}/responses/"
            if not given.path.startswith(path):
                raise ValueError("This file does not belong to the form.")
            # Only the path is taken over, so the token stays with Typeform.
            url = f"{base}/responses/{given.path[len(path) :]}"
            name = unquote(given.path.rsplit("/", 1)[-1])
        else:
            url, name = f"{base}/responses/files", f"{found.get('title')} files.zip"
        response = self._call("GET", url, raw=True, timeout=3 * FILE_TIMEOUT)
        if response.status_code == 204 or not response.content:
            return ok({"file": None, "note": "Nobody has uploaded a file yet."})
        return ok({"file": save_file(folder, name, response.content)})

    # ── translations ─────────────────────────────────────────────────

    def list_translations(self, form: str) -> Result:
        found = self._form(form)
        body = self._call("GET", f"/forms/{found['id']}/translations/status")
        return ok({"languages": body.get("languages") or []})

    def get_translation(self, form: str, language: str = "main") -> Result:
        """``main`` is the text to translate."""
        found = self._form(form)
        path = f"/forms/{found['id']}/translations/{seg(language)}"
        return ok(self._call("GET", path))

    def translate_form(self, form: str, language: str) -> Result:
        """By Typeform's own translation."""
        found = self._form(form)
        path = f"/forms/{found['id']}/translations/{seg(language)}/auto"
        done = self._call("POST", path, timeout=FILE_TIMEOUT)
        shown = [pick(f, "id", "title") for f in done.get("fields") or []]
        return ok({"language": language, "questions": shown})

    def update_translation(
        self, form: str, language: str, translation: Dict[str, Any]
    ) -> Result:
        """The whole text of one language: fields, screens and messages."""
        if not translation.get("fields"):
            raise ValueError(
                "translation needs fields, as get_typeform_translation shows."
            )
        found = self._form(form)
        path = f"/forms/{found['id']}/translations/{seg(language)}"
        self._call("PUT", path, json=translation)
        return ok({"form": found["id"], "language": language, "changed": True})

    def delete_translation(self, form: str, language: str) -> Result:
        found = self._form(form)
        self._call("DELETE", f"/forms/{found['id']}/translations/{seg(language)}")
        return ok({"form": found["id"], "deleted": language})

    # ── webhooks ─────────────────────────────────────────────────────

    def list_webhooks(self, form: str) -> Result:
        found = self._form(form)
        rows = self._call("GET", f"{self._data(found)}/webhooks").get("items") or []
        # The secret stays where it is.
        keep = ("tag", "url", "enabled", "verify_ssl", "event_types", "updated_at")
        return ok({"webhooks": [pick(w, *keep) for w in rows]})

    def set_webhook(
        self,
        form: str,
        tag: str,
        url: Optional[str] = None,
        enabled: Optional[bool] = None,
        secret: Optional[str] = None,
        partial_too: Optional[bool] = None,
    ) -> Result:
        """Makes the webhook with this tag, or changes the given parts."""
        found = self._form(form)
        path = f"{self._data(found)}/webhooks/{seg(tag)}"
        try:
            old = self._call("GET", path)
        except ApiError as e:
            if e.status != 404:
                raise
            old = {}
        if not url and not old.get("url"):
            raise ValueError("A new webhook needs a url.")
        events = dict(old.get("event_types") or {"form_response": True})
        if partial_too is not None:
            events["form_response_partial"] = partial_too
        on = old.get("enabled", True) if enabled is None else enabled
        body = {
            "url": url or old.get("url"),
            "enabled": on,
            "secret": secret or old.get("secret"),
            "verify_ssl": old.get("verify_ssl", True),
            "event_types": events,
        }
        done = self._call("PUT", path, json=clean(body))
        return ok(pick(done, "tag", "url", "enabled"))

    def delete_webhook(self, form: str, tag: str) -> Result:
        found = self._form(form)
        self._call("DELETE", f"{self._data(found)}/webhooks/{seg(tag)}")
        return ok({"deleted": tag, "form": found["id"]})

    # ── workspaces ───────────────────────────────────────────────────

    def list_workspaces(self) -> Result:
        rows = []
        for w in self._workspaces():
            forms = w.get("forms") or {}
            if isinstance(forms, list):  # Typeform documents both shapes
                forms = forms[0]
            rows.append(
                compact(
                    {**pick(w, "id", "name", "shared"), "forms": forms.get("count")}
                )
            )
        return ok({"workspaces": rows})

    def create_workspace(self, name: str) -> Result:
        made = self._call("POST", "/workspaces", json={"name": name})
        return ok(pick(made, "id", "name"))

    def _change_workspace(self, workspace: str, change: Dict[str, Any]) -> str:
        found = self._workspace(workspace)
        self._call("PATCH", f"/workspaces/{seg(found)}", json=[change])
        return found

    def rename_workspace(self, workspace: str, name: str) -> Result:
        change = {"op": "replace", "path": "/name", "value": name}
        return ok({"id": self._change_workspace(workspace, change), "name": name})

    def set_workspace_member(
        self, workspace: str, email: str, role: str = "member", member: bool = True
    ) -> Result:
        """``member`` false takes the person out."""
        if role not in ("owner", "member", "viewer"):
            raise ValueError("role is owner, member or viewer.")
        value = {"email": email, "role": role} if member else {"email": email}
        change = {
            "op": "add" if member else "remove",
            "path": "/members",
            "value": value,
        }
        found = self._change_workspace(workspace, change)
        return ok({"id": found, "email": email, "member": member})

    def delete_workspace(self, workspace: str) -> Result:
        found = self._workspace(workspace)
        self._call("DELETE", f"/workspaces/{seg(found)}")
        return ok({"deleted": found})

    # ── themes and images ────────────────────────────────────────────

    def list_themes(self) -> Result:
        keep = ("id", "name", "visibility", "font", "colors")
        return ok({"themes": [pick(t, *keep) for t in self._all("/themes")]})

    @staticmethod
    def _look(
        colors: Optional[Dict[str, str]],
        font: Optional[str],
        rounded_corners: Optional[str],
        background_image: Optional[str],
    ) -> Dict[str, Any]:
        image = {"href": background_image, "layout": "fullscreen"}
        return clean(
            {
                "colors": colors,
                "font": font,
                "rounded_corners": rounded_corners,
                "background": image if background_image else None,
            }
        )

    def create_theme(
        self,
        name: str,
        colors: Dict[str, str],
        font: str = "Source Sans Pro",
        rounded_corners: str = "small",
        background_image: Optional[str] = None,
    ) -> Result:
        """``colors``: background, question, answer and button."""
        missing = {"background", "question", "answer", "button"} - set(colors)
        if missing:
            raise ValueError(f"colors needs {', '.join(sorted(missing))} too.")
        plain = {"alignment": "left", "font_size": "medium"}
        body = {
            "name": name,
            **self._look(colors, font, rounded_corners, background_image),
            "fields": plain,
            "screens": {**plain, "alignment": "center"},
            "has_transparent_button": False,
        }
        return ok(pick(self._call("POST", "/themes", json=body), "id", "name"))

    def update_theme(
        self,
        theme: str,
        name: Optional[str] = None,
        colors: Optional[Dict[str, str]] = None,
        font: Optional[str] = None,
        rounded_corners: Optional[str] = None,
        background_image: Optional[str] = None,
    ) -> Result:
        found = self._theme(theme)
        path = f"/themes/{seg(found)}"
        if colors:
            now = self._call("GET", path).get("colors") or {}
            colors = {**now, **colors}
        body = self._look(colors, font, rounded_corners, background_image)
        body.update(clean({"name": name}))
        if not body:
            raise ValueError("Give at least one thing to change.")
        self._call("PATCH", path, json=body)
        return ok({"id": found, "changed": list(body)})

    def delete_theme(self, theme: str) -> Result:
        found = self._theme(theme)
        self._call("DELETE", f"/themes/{seg(found)}")
        return ok({"deleted": found})

    def list_images(self) -> Result:
        rows = self._call("GET", "/images")
        return ok({"images": [pick(i, "id", "file_name", "src") for i in rows or []]})

    def upload_image(self, file: str) -> Result:
        """For questions, screens and themes: they take its address."""
        name, data, kind = read_file(file, most_mb=4)
        if not kind.startswith("image/"):
            raise ValueError(f"{name} is no picture.")
        body = {"file_name": name, "image": base64.b64encode(data).decode("ascii")}
        done = self._call("POST", "/images", json=body, timeout=FILE_TIMEOUT)
        return ok(pick(done, "id", "file_name", "src"))

    def delete_image(self, image_id: str) -> Result:
        self._call("DELETE", f"/images/{seg(image_id)}")
        return ok({"deleted": image_id})
