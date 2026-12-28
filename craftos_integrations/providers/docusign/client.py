"""Docusign client: envelopes, recipients, documents, templates, PowerForms.

One account = one Docusign user in one Docusign account. An envelope holds the
documents, the people who sign or get a copy, and the fields they fill in.
Docusign takes and gives every value as text, also numbers and true/false.
"""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._rest import (
    FILE_TIMEOUT,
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

SERVERS = {"production": "account.docusign.com", "demo": "account-d.docusign.com"}
SCOPES = ("signature", "extended")
STATUSES = (
    "created",
    "sent",
    "delivered",
    "signed",
    "completed",
    "declined",
    "voided",
    "timedout",
    "processing",
    "deleted",
)
# What users call a field, and Docusign's name of the list it belongs to.
FIELDS = {
    "signature": "signHereTabs",
    "initials": "initialHereTabs",
    "date_signed": "dateSignedTabs",
    "name": "fullNameTabs",
    "company": "companyTabs",
    "title": "titleTabs",
    "text": "textTabs",
    "checkbox": "checkboxTabs",
    "dropdown": "listTabs",
    "attachment": "signerAttachmentTabs",
}
# The kinds of recipients people ask for; the others are shown as they come.
SIGNERS, COPIES = "signers", "carbonCopies"
_GUID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)


@dataclass
class DocusignCredential(RestCredential):
    environment: str = "production"
    base_uri: str = ""
    account_id: str = ""
    account_name: str = ""


DOCUSIGN = IntegrationSpec(
    name="docusign",
    platform_id="docusign",
    cred_class=DocusignCredential,
    cred_file="docusign.json",
)


def sign_in_for(environment: str, app_id: str = "") -> SignIn:
    """The page of the real or the developer environment. Without ``app_id``
    CraftBot's own app is taken."""
    server = f"https://{SERVERS[environment]}/oauth"
    return SignIn(
        authorize_url=f"{server}/auth",
        token_url=f"{server}/token",
        scopes=SCOPES,
        id_key="" if app_id else "DOCUSIGN_SHARED_CLIENT_ID",
        app_id=app_id,
        # Show the page also when somebody is signed in, for a second account.
        extra={"prompt": "login"},
    )


# ── values ──────────────────────────────────────────────────────────────


def moment(value: str, end: bool = False) -> str:
    """ISO time in UTC for a date or a date and time. ``end`` of a day."""
    given = str(value).strip()
    try:
        when = datetime.fromisoformat(given.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"'{given}' is not a date such as 2027-01-15.") from None
    if end and len(given) == 10:
        when += timedelta(days=1)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def flag(value: Any) -> str:
    return "true" if value else "false"


def tabs_of(fields: Optional[List[Dict[str, Any]]]) -> Dict[str, List[Dict[str, Any]]]:
    """Docusign's tabs for a list of fields.

    A field has a ``type`` and a place: ``at_text`` (words in the document,
    with ``dx`` and ``dy`` in pixels), or ``page``, ``x`` and ``y`` (72 to an
    inch, from the top left) in document number ``document``.
    """
    tabs: Dict[str, List[Dict[str, Any]]] = {}
    for one in fields or []:
        kind = one.get("type")
        if kind not in FIELDS:
            raise ValueError(f"A field's type is {', '.join(FIELDS)}, not {kind!r}.")
        tab: Dict[str, Any] = {"tabLabel": one.get("label")}
        if one.get("at_text"):
            tab.update(
                anchorString=one["at_text"],
                anchorUnits="pixels",
                anchorXOffset=str(int(one.get("dx") or 0)),
                anchorYOffset=str(int(one.get("dy") or 0)),
            )
        elif one.get("x") is not None and one.get("y") is not None:
            tab.update(
                documentId=str(one.get("document") or 1),
                pageNumber=str(one.get("page") or 1),
                xPosition=str(int(one["x"])),
                yPosition=str(int(one["y"])),
            )
        else:
            raise ValueError(
                f"The {kind} field needs a place: at_text, or page, x and y."
            )
        required = one.get("required", True)
        if kind in ("signature", "initials", "attachment"):
            tab["optional"] = flag(not required)
        elif kind in ("text", "dropdown"):
            tab["required"] = flag(required)
        if kind == "checkbox":
            tab["selected"] = flag(one.get("value"))
        elif kind == "dropdown":
            chosen = text(one.get("value"))
            tab["listItems"] = [
                {"text": str(o), "value": str(o), "selected": flag(str(o) == chosen)}
                for o in one.get("options") or []
            ]
        elif kind in ("text", "name", "company", "title"):
            tab["value"] = text(one.get("value"))
        if kind == "text":
            tab.update(
                width=text(one.get("width")),
                height=text(one.get("height")),
                locked=flag(one.get("locked")),
            )
        tabs.setdefault(FIELDS[kind], []).append(clean(tab))
    return tabs


def filled(values: Optional[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Tabs that fill in the fields of a template by their labels."""
    tabs: Dict[str, List[Dict[str, Any]]] = {}
    for label, value in (values or {}).items():
        if isinstance(value, bool):
            tab = {"tabLabel": label, "selected": flag(value)}
            tabs.setdefault("checkboxTabs", []).append(tab)
        else:
            tab = {"tabLabel": label, "value": text(value)}
            tabs.setdefault("textTabs", []).append(tab)
    return tabs


def documents_of(files: List[str], first: int = 1) -> List[Dict[str, str]]:
    found = []
    for number, file in enumerate(files, first):
        name, data, _kind = read_file(file, most_mb=25)
        found.append(
            {
                "documentId": str(number),
                "name": name,
                "fileExtension": Path(name).suffix.lstrip(".").lower() or "txt",
                "documentBase64": base64.b64encode(data).decode("ascii"),
            }
        )
    return found


def person_of(one: Dict[str, Any], number: int, order: int) -> Dict[str, Any]:
    """A recipient from {name, email, order, note, access_code, fields}, or a
    role of a template from {role, order, fields}."""
    if not one.get("role") and not (one.get("name") and one.get("email")):
        raise ValueError("Each person needs a name and an email.")
    return clean(
        {
            "recipientId": str(one.get("recipient_id") or number),
            "routingOrder": str(one.get("order") or order),
            "roleName": one.get("role"),
            "name": one.get("name"),
            "email": one.get("email"),
            "note": one.get("note"),
            "accessCode": one.get("access_code"),
            "tabs": tabs_of(one.get("fields")) or None,
        }
    )


def people_of(
    signers: Optional[List[Dict[str, Any]]],
    copies: Optional[List[Dict[str, Any]]],
    first: int = 1,
) -> Dict[str, List[Dict[str, Any]]]:
    """Signers sign at the same time unless they have an order. Those who get a
    copy come after all signers."""
    signers, copies = signers or [], copies or []
    last = max([int(s.get("order") or 1) for s in signers] or [0]) + 1
    out = {
        SIGNERS: [person_of(s, first + n, 1) for n, s in enumerate(signers)],
        COPIES: [
            person_of(c, first + len(signers) + n, last) for n, c in enumerate(copies)
        ],
    }
    return {k: v for k, v in out.items() if v}


def lean_person(row: Dict[str, Any], kind: str) -> Dict[str, Any]:
    return compact(
        {
            "recipient_id": row.get("recipientId"),
            "name": row.get("name"),
            "email": row.get("email"),
            "role": row.get("roleName"),
            "does": {SIGNERS: "signs", COPIES: "gets a copy"}.get(kind, kind),
            "order": row.get("routingOrder"),
            "status": row.get("status"),
            "signed": row.get("signedDateTime"),
            "opened": row.get("deliveredDateTime"),
            "declined_because": row.get("declinedReason"),
        }
    )


def persons(recipients: Any) -> List[Dict[str, Any]]:
    """Every recipient of an envelope, in the order they are asked."""
    if not isinstance(recipients, dict):
        return []
    rows = [
        lean_person(row, kind)
        for kind, found in recipients.items()
        if isinstance(found, list)
        for row in found
        if isinstance(row, dict)
    ]
    return sorted(rows, key=lambda r: int(r.get("order") or 0))


def lean_envelope(row: Dict[str, Any]) -> Dict[str, Any]:
    return compact(
        {
            "envelope_id": row.get("envelopeId"),
            "subject": row.get("emailSubject"),
            "status": row.get("status"),
            "from": (row.get("sender") or {}).get("email"),
            "sent": row.get("sentDateTime"),
            "changed": row.get("statusChangedDateTime"),
            "completed": row.get("completedDateTime"),
            "expires": row.get("expireDateTime"),
            "voided_because": row.get("voidedReason"),
            "people": persons(row.get("recipients")),
        }
    )


def fields_in(tabs: Any) -> List[Dict[str, Any]]:
    """The fields of one recipient, in our words."""
    names = {there: here for here, there in FIELDS.items()}
    return [
        compact(
            {
                "type": names.get(kind, kind.removesuffix("Tabs")),
                "label": tab.get("tabLabel"),
                "value": tab.get("value") or tab.get("selected"),
                "document": tab.get("documentId"),
                "page": tab.get("pageNumber"),
                "field_id": tab.get("tabId"),
            }
        )
        for kind, found in (tabs or {}).items()
        if isinstance(found, list)
        for tab in found
        if isinstance(tab, dict)
    ]


@register_client
class DocusignClient(RestClient):
    spec = DOCUSIGN
    PLATFORM_ID = DOCUSIGN.platform_id
    SERVICE = "Docusign"
    CREDENTIAL = DocusignCredential
    LONGEST_PAUSE = 35.0
    HINTS = {404: "Check the id."}

    def _base(self) -> str:
        cred = self._load()
        return f"{cred.base_uri}/restapi/v2.1/accounts/{seg(cred.account_id)}"

    @property
    def SIGN_IN(self) -> Optional[SignIn]:  # type: ignore[override]
        if self._cred is None:
            return None
        return sign_in_for(self._cred.environment, self._cred.client_id)

    @staticmethod
    def _limited(response: httpx.Response) -> bool:
        """Too many requests also comes as 400 with a code."""
        return response.status_code == 429 or (
            response.status_code == 400
            and "INVOCATION_LIMIT_EXCEEDED" in response.text.upper()
        )

    def _busy(self, response: httpx.Response, safe: bool) -> bool:
        return self._limited(response) or super()._busy(response, safe)

    def _pause(self, response: httpx.Response, attempt: int) -> float:
        """The hourly limit ends at a time Docusign names, the short one after
        half a minute."""
        if not self._limited(response):
            return super()._pause(response, attempt)
        if "BURST" in response.text.upper():
            return 30.0
        try:
            left = float(response.headers.get("x-ratelimit-reset") or 0) - time.time()
        except ValueError:
            left = 0.0
        return max(super()._pause(response, attempt), left)

    @staticmethod
    def _checked(rows: Any) -> None:
        """Docusign answers 200 also when a single row failed."""
        for row in rows or []:
            wrong = row.get("errorDetails") or {}
            if wrong.get("errorCode") not in (None, "", "SUCCESS"):
                raise ValueError(wrong.get("message") or wrong["errorCode"])

    @staticmethod
    def _next(body: Dict[str, Any], count: int, start: Any) -> Optional[int]:
        return int(start or 0) + count if body.get("nextUri") and count else None

    # ── who ──────────────────────────────────────────────────────────

    def userinfo(self) -> Dict[str, Any]:
        server = SERVERS[self._load().environment]
        return self._call("GET", f"https://{server}/oauth/userinfo")

    def get_account(self) -> Result:
        cred = self._load()
        found = self._call("GET", "")
        return ok(
            compact(
                {
                    "user": {"name": cred.name, "email": cred.email},
                    "account": found.get("accountName") or cred.account_name,
                    "account_id": cred.account_id,
                    "environment": cred.environment,
                    "plan": found.get("planName"),
                    "envelopes_sent": found.get("billingPeriodEnvelopesSent"),
                    "envelopes_allowed": found.get("billingPeriodEnvelopesAllowed"),
                    "period_ends": found.get("billingPeriodEndDate"),
                }
            )
        )

    def list_users(
        self, words: Optional[str] = None, limit: int = 50, page: int = 0
    ) -> Result:
        given = text(words)
        key = "email_substring" if "@" in given else "user_name_substring"
        params = {
            key: given,
            "status": "Active",
            "count": within(limit),
            "start_position": page or None,
        }
        body = self._call("GET", "/users", params=params)
        rows = body.get("users") or []
        found = [pick(u, "userId", "userName", "email", "jobTitle") for u in rows]
        return ok(
            clean({"users": found, "next_page": self._next(body, len(rows), page)})
        )

    # ── envelopes ────────────────────────────────────────────────────

    def list_envelopes(
        self,
        words: Optional[str] = None,
        status: Optional[str] = None,
        waiting_for_me: bool = False,
        since: Optional[str] = None,
        until: Optional[str] = None,
        folder: Optional[str] = None,
        limit: int = 25,
        page: int = 0,
    ) -> Result:
        """The last year by default, last changed first."""
        wanted = text(status).lower()
        if wanted and wanted not in STATUSES:
            raise ValueError(f"status is one of: {', '.join(STATUSES)}.")
        a_year_ago = (datetime.now(timezone.utc) - timedelta(days=365)).isoformat()
        folders = "awaiting_my_signature" if waiting_for_me else None
        if folder:
            folders = self._folder(folder)
        params = {
            "from_date": moment(since or a_year_ago),
            "to_date": moment(until, end=True) if until else None,
            "search_text": words,
            "status": wanted,
            "folder_ids": folders,
            "include": "recipients",
            "order_by": "last_modified",
            "order": "desc",
            "count": within(limit),
            "start_position": page or None,
        }
        body = self._call("GET", "/envelopes", params=params)
        rows = body.get("envelopes") or []
        found = [lean_envelope(e) for e in rows]
        out = {
            "envelopes": found,
            "total": body.get("totalSetSize"),
            "next_page": self._next(body, len(rows), page),
        }
        return ok(clean(out))

    def get_envelope(self, envelope_id: str) -> Result:
        path = f"/envelopes/{seg(envelope_id)}"
        params = {"include": "recipients,documents,custom_fields"}
        found = self._call("GET", path, params=params)
        reminders = self._call("GET", f"{path}/notification")
        documents = found.get("envelopeDocuments") or found.get("documents") or []
        custom = found.get("customFields") or {}
        return ok(
            compact(
                {
                    **lean_envelope(found),
                    "message": found.get("emailBlurb"),
                    "documents": [pick(d, "documentId", "name") for d in documents],
                    "custom_fields": {
                        f.get("name"): f.get("value")
                        for f in custom.get("textCustomFields") or []
                    },
                    "reminders": pick(
                        reminders.get("reminders"),
                        "reminderEnabled",
                        "reminderDelay",
                        "reminderFrequency",
                    ),
                }
            )
        )

    @staticmethod
    def _reminders(
        expires_in_days: Optional[int],
        remind_after_days: Optional[int],
        remind_every_days: Optional[int],
    ) -> Optional[Dict[str, Any]]:
        if not (expires_in_days or remind_after_days or remind_every_days):
            return None
        out: Dict[str, Any] = {"useAccountDefaults": "false"}
        if remind_after_days or remind_every_days:
            out["reminders"] = {
                "reminderEnabled": "true",
                "reminderDelay": str(remind_after_days or remind_every_days),
                "reminderFrequency": str(remind_every_days or 0),
            }
        if expires_in_days:
            out["expirations"] = {
                "expireEnabled": "true",
                "expireAfter": str(expires_in_days),
                "expireWarn": "3" if int(expires_in_days) > 3 else "0",
            }
        return out

    def _send(
        self, body: Dict[str, Any], draft: bool, send_at: Optional[str]
    ) -> Result:
        body["status"] = "created" if draft else "sent"
        if send_at:
            when = {"resumeDate": moment(send_at)}
            body["workflow"] = {"scheduledSending": {"rules": [when]}}
        made = self._call("POST", "/envelopes", json=clean(body), timeout=FILE_TIMEOUT)
        out = {"envelope_id": made.get("envelopeId"), "status": made.get("status")}
        if draft:
            out["note"] = "Nothing was sent. Send it with send_docusign_draft."
        return ok(out)

    def send_envelope(
        self,
        subject: str,
        files: List[str],
        signers: List[Dict[str, Any]],
        message: Optional[str] = None,
        copies: Optional[List[Dict[str, Any]]] = None,
        draft: bool = False,
        send_at: Optional[str] = None,
        expires_in_days: Optional[int] = None,
        remind_after_days: Optional[int] = None,
        remind_every_days: Optional[int] = None,
    ) -> Result:
        if not files or not (signers or copies):
            raise ValueError("An envelope needs a file and a person.")
        return self._send(
            {
                "emailSubject": subject[:100],
                "emailBlurb": message,
                "documents": documents_of(files),
                "recipients": people_of(signers, copies),
                "notification": self._reminders(
                    expires_in_days, remind_after_days, remind_every_days
                ),
            },
            draft,
            send_at,
        )

    def send_template(
        self,
        template: str,
        people: List[Dict[str, Any]],
        subject: Optional[str] = None,
        message: Optional[str] = None,
        draft: bool = False,
        send_at: Optional[str] = None,
        expires_in_days: Optional[int] = None,
        remind_after_days: Optional[int] = None,
        remind_every_days: Optional[int] = None,
    ) -> Result:
        """``people``: role, name, email, and values for the fields by label."""
        found = self._template(template)
        roles = []
        for one in people:
            if not (one.get("role") and one.get("name") and one.get("email")):
                raise ValueError(
                    "Each person needs a role, a name and an email. "
                    "get_docusign_template shows the roles."
                )
            roles.append(
                clean(
                    {
                        "roleName": one["role"],
                        "name": one["name"],
                        "email": one["email"],
                        "accessCode": one.get("access_code"),
                        "tabs": filled(one.get("values")) or None,
                    }
                )
            )
        return self._send(
            {
                "templateId": found,
                "templateRoles": roles,
                "emailSubject": subject[:100] if subject else None,
                "emailBlurb": message,
                "notification": self._reminders(
                    expires_in_days, remind_after_days, remind_every_days
                ),
            },
            draft,
            send_at,
        )

    def _change(self, envelope_id: str, body: Dict[str, Any], **params: Any) -> None:
        done = self._call(
            "PUT", f"/envelopes/{seg(envelope_id)}", params=params, json=body
        )
        self._checked([done])

    def send_draft(self, envelope_id: str) -> Result:
        self._change(envelope_id, {"status": "sent"})
        return ok({"envelope_id": envelope_id, "status": "sent"})

    def update_envelope(
        self,
        envelope_id: str,
        subject: Optional[str] = None,
        message: Optional[str] = None,
        expires_in_days: Optional[int] = None,
        remind_after_days: Optional[int] = None,
        remind_every_days: Optional[int] = None,
    ) -> Result:
        words = clean({"emailSubject": subject, "emailBlurb": message})
        reminders = self._reminders(
            expires_in_days, remind_after_days, remind_every_days
        )
        if not words and not reminders:
            raise ValueError("Give at least one thing to change.")
        if words:
            self._change(envelope_id, words, advanced_update="true")
        if reminders:
            path = f"/envelopes/{seg(envelope_id)}/notification"
            # What is not sent is switched off, so keep the other half.
            now = self._call("GET", path)
            for half in ("reminders", "expirations"):
                if half not in reminders and now.get(half):
                    reminders[half] = now[half]
            self._call("PUT", path, json=reminders)
        return ok({"envelope_id": envelope_id, "changed": True})

    def resend_envelope(self, envelope_id: str) -> Result:
        """The email again, to those whose turn it is."""
        self._change(envelope_id, {}, resend_envelope="true")
        return ok({"envelope_id": envelope_id, "sent_again": True})

    def cancel_envelope(self, envelope_id: str, reason: str) -> Result:
        self._change(envelope_id, {"status": "voided", "voidedReason": reason[:200]})
        return ok({"canceled": envelope_id})

    def delete_envelopes(self, envelope_ids: List[str]) -> Result:
        """Into the Deleted folder. One that is under way is voided."""
        self._into("recyclebin", envelope_ids)
        return ok({"deleted": envelope_ids})

    def get_envelope_link(self, envelope_id: Optional[str] = None) -> Result:
        """Docusign in the browser, signed in, at this envelope."""
        body = clean({"envelopeId": envelope_id})
        found = self._call("POST", "/views/console", json=body)
        note = "It works for a few minutes, and opens Docusign as this user."
        return ok({"link": found.get("url"), "note": note})

    def get_history(self, envelope_id: str) -> Result:
        """Who opened, signed or changed it, and when."""
        path = f"/envelopes/{seg(envelope_id)}/audit_events"
        names = {
            "logTime": "at",
            "UserName": "who",
            "Action": "action",
            "Message": "message",
            "EnvelopeStatus": "status",
            "ClientIPAddress": "ip",
        }
        rows = []
        for event in self._call("GET", path).get("auditEvents") or []:
            values = {f.get("name"): f.get("value") for f in event["eventFields"]}
            rows.append(compact({ours: values.get(k) for k, ours in names.items()}))
        return ok({"events": rows})

    def get_answers(self, envelope_id: str) -> Result:
        """What the people typed into the fields."""
        found = self._call("GET", f"/envelopes/{seg(envelope_id)}/form_data")
        people = [
            {
                **pick(r, "name", "email"),
                "answers": {
                    f.get("name"): f.get("value") for f in r.get("formData") or []
                },
            }
            for r in found.get("recipientFormData") or []
        ]
        return ok({"status": found.get("status"), "people": people})

    # ── documents ────────────────────────────────────────────────────

    def list_documents(self, envelope_id: str) -> Result:
        path = f"/envelopes/{seg(envelope_id)}/documents"
        rows = self._call("GET", path).get("envelopeDocuments") or []
        keep = ("documentId", "name", "type", "order", "sizeBytes")
        return ok({"documents": [pick(d, *keep) for d in rows]})

    def download_documents(
        self,
        envelope_id: str,
        folder: str,
        document: str = "combined",
        with_certificate: bool = True,
        name: Optional[str] = None,
    ) -> Result:
        """``document``: combined (one PDF), archive (zip), certificate, or the
        id of one document."""
        return self._download(
            f"/envelopes/{seg(envelope_id)}",
            folder,
            document,
            name,
            {"certificate": flag(with_certificate)} if document == "combined" else {},
        )

    def _download(
        self,
        path: str,
        folder: str,
        document: str,
        name: Optional[str],
        params: Dict[str, Any],
    ) -> Result:
        response = self._call(
            "GET",
            f"{path}/documents/{seg(document)}",
            params=params,
            headers={"Accept": "*/*"},
            timeout=FILE_TIMEOUT,
            raw=True,
        )
        kind = response.headers.get("content-type", "")
        suffix = ".zip" if "zip" in kind or document == "archive" else ".pdf"
        if not name:
            about = self._call("GET", path)
            name = about.get("emailSubject") or about.get("name") or "document"
            if document == "certificate":
                name = f"{name} (certificate)"
            elif document not in ("combined", "archive"):
                name = f"{name} ({document})"
        if not name.lower().endswith(suffix):
            name += suffix
        return ok({"file": save_file(folder, name, response.content)})

    def add_documents(self, envelope_id: str, files: List[str]) -> Result:
        path = f"/envelopes/{seg(envelope_id)}/documents"
        rows = self._call("GET", path).get("envelopeDocuments") or []
        used = [int(d["documentId"]) for d in rows if str(d["documentId"]).isdigit()]
        body = {"documents": documents_of(files, max(used or [0]) + 1)}
        done = self._call("PUT", path, json=body, timeout=FILE_TIMEOUT)
        self._checked(done.get("envelopeDocuments"))
        added = [pick(d, "documentId", "name") for d in body["documents"]]
        return ok({"envelope_id": envelope_id, "added": added})

    def delete_documents(self, envelope_id: str, document_ids: List[str]) -> Result:
        path = f"/envelopes/{seg(envelope_id)}/documents"
        body = {"documents": [{"documentId": str(d)} for d in document_ids]}
        done = self._call("DELETE", path, json=body)
        self._checked(done.get("envelopeDocuments"))
        return ok({"envelope_id": envelope_id, "deleted": document_ids})

    # ── recipients and fields ────────────────────────────────────────

    def list_recipients(self, envelope_id: str) -> Result:
        """With the fields of each."""
        path = f"/envelopes/{seg(envelope_id)}/recipients"
        found = self._call("GET", path, params={"include_tabs": "true"})
        rows = []
        for kind, people in found.items():
            for person in people if isinstance(people, list) else []:
                fields = fields_in(person.get("tabs"))
                rows.append(compact({**lean_person(person, kind), "fields": fields}))
        return ok({"recipients": rows})

    def add_recipients(
        self,
        envelope_id: str,
        signers: Optional[List[Dict[str, Any]]] = None,
        copies: Optional[List[Dict[str, Any]]] = None,
    ) -> Result:
        if not signers and not copies:
            raise ValueError("Give signers or copies.")
        path = f"/envelopes/{seg(envelope_id)}/recipients"
        now = persons(self._call("GET", path))
        used = [int(p["recipient_id"]) for p in now if str(p["recipient_id"]).isdigit()]
        body = people_of(signers, copies, max(used or [0]) + 1)
        done = self._call("POST", path, json=body)
        for kind in body:
            self._checked(done.get(kind))
        added = [pick(p, "recipientId", "name") for rows in body.values() for p in rows]
        return ok({"envelope_id": envelope_id, "added": added})

    def update_recipient(
        self,
        envelope_id: str,
        recipient_id: str,
        name: Optional[str] = None,
        email: Optional[str] = None,
        order: Optional[int] = None,
        note: Optional[str] = None,
        access_code: Optional[str] = None,
    ) -> Result:
        """A changed name or email is also sent again to the person."""
        change = clean(
            {
                "name": name,
                "email": email,
                "routingOrder": str(order) if order else None,
                "note": note,
                "accessCode": access_code,
            }
        )
        if not change:
            raise ValueError("Give at least one thing to change.")
        path = f"/envelopes/{seg(envelope_id)}/recipients"
        found = self._call("GET", path)
        for kind, rows in found.items():
            for row in rows if isinstance(rows, list) else []:
                if str(row.get("recipientId")) == str(recipient_id):
                    # Name and email belong together for Docusign.
                    keep = pick(row, "recipientId", "name", "email")
                    done = self._call(
                        "PUT",
                        path,
                        params={"resend_envelope": "true"} if name or email else None,
                        json={kind: [{**keep, **change}]},
                    )
                    self._checked(done.get("recipientUpdateResults"))
                    return ok({"recipient_id": recipient_id, "changed": True})
        raise ValueError(f"The envelope has no recipient {recipient_id}.")

    def delete_recipient(self, envelope_id: str, recipient_id: str) -> Result:
        path = f"/envelopes/{seg(envelope_id)}/recipients/{seg(recipient_id)}"
        self._call("DELETE", path)
        return ok({"envelope_id": envelope_id, "deleted": recipient_id})

    def add_fields(
        self, envelope_id: str, recipient_id: str, fields: List[Dict[str, Any]]
    ) -> Result:
        path = f"/envelopes/{seg(envelope_id)}/recipients/{seg(recipient_id)}/tabs"
        done = self._call("POST", path, json=tabs_of(fields))
        for rows in done.values():
            self._checked(rows if isinstance(rows, list) else None)
        return ok({"added": fields_in(done)})

    # ── templates ────────────────────────────────────────────────────

    def _template(self, template: str) -> str:
        """The id behind a name."""
        given = str(template).strip()
        if _GUID.fullmatch(given):
            return given
        params = {"search_text": given[:48], "count": 100}
        rows = self._call("GET", "/templates", params=params)
        rows = rows.get("envelopeTemplates") or []
        hits = [r for r in rows if str(r.get("name")).strip().lower() == given.lower()]
        if len(hits) == 1:
            return hits[0]["templateId"]
        if hits:
            ids = ", ".join(r["templateId"] for r in hits)
            raise ValueError(f"Several templates are named '{given}': {ids}.")
        seen = ", ".join(str(r.get("name")) for r in rows[:20])
        more = f" Similar ones: {seen}." if seen else ""
        raise ValueError(f"There is no template '{given}'.{more}")

    def list_templates(
        self,
        words: Optional[str] = None,
        folder: Optional[str] = None,
        limit: int = 50,
        page: int = 0,
    ) -> Result:
        params = {
            "search_text": words[:48] if words else None,
            "folder_ids": self._folder(folder, templates=True) if folder else None,
            "order_by": "modified",
            "order": "desc",
            "count": within(limit),
            "start_position": page or None,
        }
        body = self._call("GET", "/templates", params=params)
        rows = body.get("envelopeTemplates") or []
        keep = ("templateId", "name", "description", "emailSubject", "lastModified")
        out = {
            "templates": [pick(t, *keep) for t in rows],
            "total": body.get("totalSetSize"),
            "next_page": self._next(body, len(rows), page),
        }
        return ok(clean(out))

    def get_template(self, template: str) -> Result:
        """With its roles and the labels of the fields to fill in."""
        path = f"/templates/{self._template(template)}"
        params = {"include": "recipients,tabs,documents"}
        found = self._call("GET", path, params=params)
        roles = []
        for kind, people in (found.get("recipients") or {}).items():
            for person in people if isinstance(people, list) else []:
                fields = fields_in(person.get("tabs"))
                roles.append(
                    compact(
                        {
                            **lean_person(person, kind),
                            "fields": [
                                pick(f, "type", "label", "value") for f in fields
                            ],
                        }
                    )
                )
        keep = ("templateId", "name", "description", "emailSubject", "emailBlurb")
        documents = [
            pick(d, "documentId", "name") for d in found.get("documents") or []
        ]
        return ok({**pick(found, *keep), "documents": documents, "roles": roles})

    def create_template(
        self,
        name: str,
        files: List[str],
        roles: List[Dict[str, Any]],
        subject: Optional[str] = None,
        message: Optional[str] = None,
        description: Optional[str] = None,
        copies: Optional[List[Dict[str, Any]]] = None,
    ) -> Result:
        """``roles`` sign, ``copies`` get a copy: role, and fields for
        ``roles``."""
        if not files or not roles or not all(r.get("role") for r in roles):
            raise ValueError("A template needs a file, and roles with a name in role.")
        body = {
            "name": name,
            "description": description,
            "emailSubject": (subject or name)[:100],
            "emailBlurb": message,
            "documents": documents_of(files),
            "recipients": people_of(roles, copies),
            "status": "created",
        }
        made = self._call("POST", "/templates", json=clean(body), timeout=FILE_TIMEOUT)
        return ok(pick(made, "templateId", "name"))

    def update_template(
        self,
        template: str,
        name: Optional[str] = None,
        subject: Optional[str] = None,
        message: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Result:
        body = clean(
            {
                "name": name,
                "emailSubject": subject,
                "emailBlurb": message,
                "description": description,
            }
        )
        if not body:
            raise ValueError("Give at least one thing to change.")
        found = self._template(template)
        self._checked([self._call("PUT", f"/templates/{found}", json=body)])
        return ok({"template_id": found, "changed": True})

    def delete_template(self, template: str) -> Result:
        found = self._template(template)
        self._into("recyclebin", [found])
        return ok({"deleted": found})

    def download_template(self, template: str, folder: str) -> Result:
        return self._download(
            f"/templates/{self._template(template)}", folder, "combined", None, {}
        )

    # ── folders ──────────────────────────────────────────────────────

    def _folders(self, templates: bool = False) -> List[Dict[str, Any]]:
        """All folders, flat, each with its path."""
        params = {
            "include": "template_folders" if templates else "envelope_folders",
            "sub_folder_depth": "-1",
            "count": 1000,
        }
        rows: List[Dict[str, Any]] = []

        def walk(folders: List[Dict[str, Any]], above: str) -> None:
            for one in folders:
                name = f"{above} / {one.get('name')}" if above else str(one.get("name"))
                rows.append(
                    {
                        "folder_id": one.get("folderId"),
                        "name": name,
                        "type": one.get("type"),
                        "items": one.get("itemCount"),
                    }
                )
                walk(one.get("folders") or [], name)

        walk(self._call("GET", "/folders", params=params).get("folders") or [], "")
        return rows

    def _folder(self, folder: str, templates: bool = False) -> str:
        given = str(folder).strip()
        if _GUID.fullmatch(given):
            return given
        rows = self._folders(templates)
        wanted = re.sub(r"\s*/\s*", " / ", given).lower()
        hits = [r for r in rows if r["name"].lower() == wanted]
        hits = hits or [r for r in rows if r["name"].lower().endswith(f" / {wanted}")]
        if len(hits) == 1:
            return hits[0]["folder_id"]
        seen = ", ".join(r["name"] for r in hits or rows[:30]) or "none"
        what = "Several folders match" if hits else "There is no folder"
        raise ValueError(f"{what} '{given}': {seen}.")

    def _into(self, folder_id: str, ids: List[str]) -> None:
        body = {"envelopeIds": ids}
        done = self._call("PUT", f"/folders/{seg(folder_id)}", json=body)
        self._checked(done.get("envelopes"))

    def list_folders(self, templates: bool = False) -> Result:
        return ok({"folders": [compact(f) for f in self._folders(templates)]})

    def move_envelopes(self, envelope_ids: List[str], folder: str) -> Result:
        found = self._folder(folder)
        self._into(found, envelope_ids)
        return ok({"moved": envelope_ids, "folder_id": found})

    # ── PowerForms: a link that anybody can sign from ─────────────────

    def list_powerforms(
        self, words: Optional[str] = None, limit: int = 50, page: int = 0
    ) -> Result:
        params = {
            "search_text": words,
            "count": within(limit),
            "start_position": page or None,
        }
        body = self._call("GET", "/powerforms", params=params)
        rows = body.get("powerForms") or []
        out = {
            "powerforms": [self._lean_form(f) for f in rows],
            "next_page": self._next(body, len(rows), page),
        }
        return ok(clean(out))

    @staticmethod
    def _lean_form(form: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "powerform_id": form.get("powerFormId"),
                "name": form.get("name"),
                "link": form.get("powerFormUrl"),
                "template": form.get("templateName"),
                "active": text(form.get("isActive")).lower() == "true",
                "times_used": form.get("timesUsed"),
            }
        )

    def create_powerform(
        self,
        name: str,
        template: str,
        instructions: Optional[str] = None,
        subject: Optional[str] = None,
        check_email: bool = True,
    ) -> Result:
        """``check_email``: the person gets a code by email before signing."""
        body = {
            "name": name,
            "templateId": self._template(template),
            "instructions": instructions,
            "emailSubject": subject or name,
            "signingMode": "email" if check_email else "direct",
            "isActive": "true",
        }
        return ok(self._lean_form(self._call("POST", "/powerforms", json=clean(body))))

    def set_powerform_active(self, powerform_id: str, active: bool = True) -> Result:
        path = f"/powerforms/{seg(powerform_id)}"
        self._call("PUT", path, json={"isActive": flag(active)})
        return ok({"powerform_id": powerform_id, "active": active})

    def delete_powerform(self, powerform_id: str) -> Result:
        self._call("DELETE", f"/powerforms/{seg(powerform_id)}")
        return ok({"deleted": powerform_id})

    def get_powerform_answers(
        self,
        powerform_id: str,
        since: Optional[str] = None,
        until: Optional[str] = None,
    ) -> Result:
        params = {
            "from_date": moment(since) if since else None,
            "to_date": moment(until, end=True) if until else None,
        }
        path = f"/powerforms/{seg(powerform_id)}/form_data"
        found = self._call(
            "GET", path, params=params, headers={"Accept": "application/json"}
        )
        rows = []
        for envelope in found.get("envelopes") or []:
            for person in envelope.get("recipients") or []:
                answers = {
                    f.get("name"): f.get("value") for f in person.get("formData") or []
                }
                rows.append(
                    {
                        "envelope_id": envelope.get("envelopeId"),
                        **pick(person, "name", "email"),
                        "answers": answers,
                    }
                )
        return ok({"answers": rows})

    # ── one template to many people ──────────────────────────────────

    def bulk_send(
        self,
        template: str,
        people: List[Dict[str, Any]],
        name: str,
        role: Optional[str] = None,
        also: Optional[List[Dict[str, Any]]] = None,
    ) -> Result:
        """One envelope for each person. ``also``: role, name and email of those
        who are in every envelope."""
        found = self._template(template)
        copies = []
        usual = role
        if not usual and any(not one.get("role") for one in people):
            usual = self._only_role(found)
        for one in people:
            rows = [{**one, "role": one.get("role") or usual}, *(also or [])]
            copies.append({"recipients": [self._bulk_person(r) for r in rows]})
        if not copies:
            raise ValueError("people is empty.")
        made = self._call(
            "POST", "/bulk_send_lists", json={"name": name, "bulkCopies": copies}
        )
        lists = f"/bulk_send_lists/{seg(made['listId'])}"
        order = {"envelopeOrTemplateId": found, "batchName": name}
        check = self._call("POST", f"{lists}/test", json=order)
        if not check.get("canBeSent"):
            self._call("DELETE", lists)
            wrong = check.get("validationErrorDetails") or ["no reason given"]
            raise ValueError(f"Nothing was sent. {'; '.join(map(str, wrong[:5]))}")
        done = self._call("POST", f"{lists}/send", json=order)
        if done.get("errors") and not done.get("batchId"):
            raise ValueError(f"Nothing was sent. {done.get('errorDetails')}")
        return ok(
            {
                "batch_id": done.get("batchId"),
                "envelopes": len(copies),
                "note": "Docusign sends them one after another. See "
                "get_docusign_bulk_send.",
            }
        )

    @staticmethod
    def _bulk_person(one: Dict[str, Any]) -> Dict[str, Any]:
        if not one.get("name") or not one.get("email"):
            raise ValueError("Each person needs a name and an email.")
        values = one.get("values") or {}
        return clean(
            {
                "roleName": one["role"],
                "name": one["name"],
                "email": one["email"],
                "accessCode": one.get("access_code"),
                "tabs": [
                    {
                        "tabLabel": label,
                        "initialValue": flag(v) if isinstance(v, bool) else text(v),
                    }
                    for label, v in values.items()
                ]
                or None,
            }
        )

    def _only_role(self, template_id: str) -> str:
        path = f"/templates/{template_id}/recipients"
        roles = [p.get("role") for p in persons(self._call("GET", path))]
        named = [r for r in dict.fromkeys(roles) if r]
        if len(named) != 1:
            seen = ", ".join(named) or "none"
            raise ValueError(f"Say which role the people take. There are: {seen}.")
        return named[0]

    def list_bulk_sends(self, limit: int = 25, page: int = 0) -> Result:
        since = datetime.now(timezone.utc) - timedelta(days=365)
        params = {
            "from_date": moment(since.isoformat()),
            "count": within(limit),
            "start_position": page or None,
        }
        body = self._call("GET", "/bulk_send_batch", params=params)
        rows = body.get("bulkBatchSummaries") or []
        found = [self._lean_batch(b) for b in rows]
        return ok(
            clean({"batches": found, "next_page": self._next(body, len(rows), page)})
        )

    @staticmethod
    def _lean_batch(batch: Dict[str, Any]) -> Dict[str, Any]:
        keep = ("batchId", "batchName", "batchSize", "sent", "queued", "failed")
        return pick(batch, *keep, "submittedDate")

    def get_bulk_send(self, batch_id: str) -> Result:
        """With what became of the envelopes, and those that failed."""
        found = self._call("GET", f"/bulk_send_batch/{seg(batch_id)}")
        errors: List[Tuple[Any, Any]] = [
            (e.get("recipientEmails"), e.get("errorMessage"))
            for e in found.get("bulkErrors") or []
        ]
        states = {
            k: v for k, v in (found.get("envelopesInfo") or {}).items() if v != "0"
        }
        return ok(
            compact(
                {
                    **self._lean_batch(found),
                    "envelopes": states,
                    "errors": [{"people": p, "message": m} for p, m in errors[:50]],
                }
            )
        )
