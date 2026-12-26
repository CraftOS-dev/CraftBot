"""Apollo.io client: prospect search, enrichment, CRM records and outreach.

One account = one Apollo API key, which acts as the workspace's longest
standing admin. Every method returns ``{ok, result}`` or ``{error, details}``.

Stages, users, lists, sequences, mailboxes and custom fields may be given by
name; the client looks up the id once per account.

Phone numbers and waterfall results arrive later. The client asks for them
with ``poll_only`` and polls, so no public address is needed.
"""

from __future__ import annotations

import json as jsonlib
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

from ... import BasePlatformClient, IntegrationSpec, register_client
from ...helpers import Result
from ...logger import get_logger
from . import _shapes as shape
from ._shapes import ID, clean, compact, domain_of, listed, moment, pick, word

logger = get_logger(__name__)

API = "https://api.apollo.io/api/v1"
TIMEOUT = 60.0
_ATTEMPTS = 4
_BATCH = 100  # records per request
_ENRICH_BATCH = 10  # people or companies per enrichment request
_PATIENCE = 60.0  # the longest rate-limit wait worth sitting through
_WAIT_ENRICH = 90.0
_WAIT_SEND = 45.0

_STAGES = {
    "contact": ("/contact_stages", "contact_stages"),
    "account": ("/account_stages", "account_stages"),
    "deal": ("/opportunity_stages", "opportunity_stages"),
}
_MODALITY = {"contact": "contact", "account": "account", "deal": "opportunity"}
_LISTS = {"contacts": "contacts", "accounts": "accounts"}
_CONTACT_SORT = {
    "last_activity": "contact_last_activity_date",
    "last_opened": "contact_email_last_opened_at",
    "last_clicked": "contact_email_last_clicked_at",
    "created": "contact_created_at",
    "updated": "contact_updated_at",
}
_ACCOUNT_SORT = {
    "last_activity": "account_last_activity_date",
    "created": "account_created_at",
    "updated": "account_updated_at",
}
_DEAL_SORT = {
    "amount": "amount",
    "close_date": "opportunity_close_date",
    "created": "opportunity_created_at",
    "updated": "opportunity_updated_at",
}
_STOP = {"finished": "mark_as_finished", "stop": "stop", "remove": "remove"}
_CALL_STATUS = {
    "completed": "completed",
    "no_answer": "no_answer",
    "busy": "busy",
    "failed": "failed",
}


@dataclass
class ApolloCredential:
    api_key: str = ""
    user_id: str = ""
    team_id: str = ""
    name: str = ""
    email: str = ""


APOLLO = IntegrationSpec(
    name="apollo",
    platform_id="apollo",
    cred_class=ApolloCredential,
    cred_file="apollo.json",
)


# ── helpers ─────────────────────────────────────────────────────────────


def ok(result: Any) -> Result:
    return {"ok": True, "result": result}


def fail(message: str, details: Any = None) -> Result:
    return {"error": message, "details": details}


def seg(value: Any) -> str:
    return quote(str(value).strip(), safe="")


def batches(items: List[Any], size: int) -> List[List[Any]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def error_code(body: Any) -> str:
    details = body.get("error_details") if isinstance(body, dict) else None
    return str((details or {}).get("code") or "")


def describe_error(status: int, body: Any) -> str:
    """Apollo's own words, with the step that fixes the common refusals."""
    source = body if isinstance(body, dict) else {}
    details = source.get("error_details") or {}
    text = details.get("message") or source.get("error") or source.get("message")
    if isinstance(text, (dict, list)):
        text = str(text)
    message = str(text or (body if isinstance(body, str) else "") or "").strip()
    message = message[:400].rstrip(".")
    if status == 401:
        return (
            "Apollo does not accept the API key any more. Create a new one and "
            "reconnect Apollo.io in Settings."
        )
    if status == 403:
        return (
            f"{message or 'Apollo refused this'}. Either the key is not a master key "
            "(in Apollo: Settings, Integrations, API Keys, create a key with Set as "
            "master key on), or the Apollo plan does not include this."
        )
    if status == 429:
        window = ((details.get("context") or {}).get("window") or {}).get("value")
        return f"Apollo's request limit for this {window or 'period'} is used up"
    message = message or f"Apollo returned HTTP {status}"
    hints = [
        str(s.get("label") or "")
        for s in listed(details.get("suggestions"))
        if isinstance(s, dict) and s.get("label")
    ]
    return ". ".join([message, *hints[:2]])


@register_client
class ApolloClient(BasePlatformClient):
    spec = APOLLO
    PLATFORM_ID = APOLLO.platform_id

    def __init__(self) -> None:
        super().__init__()
        self._cred: Optional[ApolloCredential] = None
        self._known: Dict[str, List[Dict[str, Any]]] = {}

    # ── credential plumbing ──────────────────────────────────────────

    def bind_credential(
        self, credential: Dict[str, Any], persist: Callable[[Dict[str, Any]], None]
    ) -> None:
        known = ApolloCredential.__dataclass_fields__
        self._cred = ApolloCredential(
            **{k: v for k, v in credential.items() if k in known}
        )
        self._persist = persist
        self._known = {}

    def has_credentials(self) -> bool:
        return self._cred is not None and bool(self._cred.api_key)

    def _load(self) -> ApolloCredential:
        if self._cred is None:
            raise RuntimeError("client used before bind_credential()")
        return self._cred

    async def connect(self) -> None:
        self._load()
        self._connected = True

    async def send_message(self, recipient: str, text: str, **kwargs) -> Result:
        return fail("Use send_apollo_email: an email needs a subject.")

    # ── transport ────────────────────────────────────────────────────

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json: Any = None,
        read: bool = False,
    ) -> Result:
        """One API call. ``read`` marks a POST that changes nothing, which may
        be repeated after a server error."""
        safe = read or method == "GET"
        for attempt in range(_ATTEMPTS):
            last = attempt == _ATTEMPTS - 1
            try:
                response = httpx.request(
                    method,
                    f"{API}{path}",
                    params=clean(params or {}),
                    json=json,
                    headers={"x-api-key": self._load().api_key},
                    timeout=TIMEOUT,
                )
            except httpx.TimeoutException:
                return fail("Apollo did not answer in time.")
            except httpx.HTTPError as e:
                return fail(f"Could not reach Apollo: {e}")
            status = response.status_code
            try:
                body: Any = response.json() if response.content else {}
            except ValueError:
                body = response.text
            if status < 400:
                return ok(body)
            if status == 429:
                wait = self._retry_after(response, body)
                if last or wait > _PATIENCE:
                    minutes = max(int(wait // 60), 1)
                    return fail(
                        f"{describe_error(status, body)}. "
                        f"Try again in {minutes} minute{'s' if minutes > 1 else ''}.",
                        body,
                    )
                time.sleep(max(wait, 1.0))
                continue
            if status >= 500 and safe and not last:
                time.sleep(1.0 * 2**attempt)
                continue
            return fail(describe_error(status, body), {"status": status, "body": body})
        return fail("Apollo is busy. Try again in a minute.")

    @staticmethod
    def _retry_after(response: httpx.Response, body: Any) -> float:
        """Seconds until the limit resets: the header, else the body's hint."""
        details = body.get("error_details") if isinstance(body, dict) else None
        hints = [
            s.get("retry_after_seconds")
            for s in listed((details or {}).get("suggestions"))
            if isinstance(s, dict) and s.get("retry_after_seconds")
        ]
        try:
            return float(response.headers.get("retry-after") or (hints + [5])[0])
        except ValueError:
            return 5.0

    @staticmethod
    def _limit(limit: int, most: int = 100) -> int:
        return min(max(int(limit), 1), most)

    def _page(
        self,
        result: Result,
        key: str,
        lean: Callable[[Dict[str, Any]], Dict[str, Any]],
        page: int,
        limit: int,
        name: Optional[str] = None,
    ) -> Result:
        """One page of records with the total and the next page's number."""
        if "error" in result:
            return result
        body = result["result"]
        paging = body.get("pagination") or {}
        total = paging.get("total_entries", body.get("total_entries"))
        rows = [lean(r) for r in body.get(key) or [] if isinstance(r, dict)]
        out: Dict[str, Any] = {name or key: rows, "total": total}
        if isinstance(total, int) and page * limit < total:
            out["next_page"] = page + 1
        return ok(compact(out) or {name or key: []})

    # ── names to ids ─────────────────────────────────────────────────

    def _remember(self, key: str, fetch: Callable[[], Result]) -> List[Dict[str, Any]]:
        """A short list Apollo keeps (stages, users...), fetched once."""
        if key not in self._known:
            result = fetch()
            if "error" in result:
                raise ValueError(result["error"])
            self._known[key] = [r for r in result["result"] or [] if r.get("id")]
        return self._known[key]

    @staticmethod
    def _match(
        value: Any, rows: List[Dict[str, Any]], what: str, *keys: str
    ) -> Dict[str, Any]:
        wanted = str(value).strip().lower()
        for row in rows:
            if wanted in [str(row.get(k) or "").strip().lower() for k in keys]:
                return row
        names = [str(r.get(keys[0]) or "") for r in rows][:40]
        raise ValueError(
            f"There is no {what} '{value}'. Known: {', '.join(names) or 'none'}."
        )

    def _stage_rows(self, kind: str) -> List[Dict[str, Any]]:
        path, key = _STAGES[kind]

        def fetch() -> Result:
            result = self._call("GET", path)
            return result if "error" in result else ok(result["result"].get(key))

        return self._remember(f"stages:{kind}", fetch)

    def _stage(self, kind: str, value: Any) -> Optional[str]:
        if not value or ID.match(str(value)):
            return value or None
        rows = self._stage_rows(kind)
        return self._match(value, rows, f"{kind} stage", "name", "display_name")["id"]

    def _stage_names(self, kind: str) -> Dict[str, str]:
        """For reading: a key that may not list stages still gets the records."""
        try:
            return {s["id"]: s.get("name") for s in self._stage_rows(kind)}
        except ValueError:
            return {}

    def _user_rows(self) -> List[Dict[str, Any]]:
        def fetch() -> Result:
            result = self._call("GET", "/users/search", params={"per_page": 100})
            if "error" in result:
                return result
            rows = result["result"].get("users") or []
            for row in rows:
                full = f"{row.get('first_name') or ''} {row.get('last_name') or ''}"
                row["name"] = row.get("name") or full.strip()
            return ok(rows)

        return self._remember("users", fetch)

    def _user(self, value: Any) -> Optional[str]:
        """An id, an email address, a name, or ``me``."""
        text = str(value or "").strip()
        if not text or ID.match(text):
            return text or None
        if text.lower() == "me":
            return self._load().user_id
        return self._match(text, self._user_rows(), "user", "email", "name")["id"]

    def _label_rows(self) -> List[Dict[str, Any]]:
        return self._remember("lists", lambda: self._call("GET", "/labels"))

    def _label_ids(self, values: Any, kind: str) -> List[str]:
        rows = [r for r in self._label_rows() if r.get("modality") == kind]
        return [
            v if ID.match(str(v)) else self._match(v, rows, "list", "name")["id"]
            for v in listed(values)
        ]

    def _custom(
        self, values: Optional[Dict[str, Any]], kind: str
    ) -> Optional[Dict[str, Any]]:
        """Custom fields by label as Apollo's ``{field id: value}``."""
        if not values:
            return None

        def fetch() -> Result:
            result = self._call("GET", "/fields", params={"source": "custom"})
            return result if "error" in result else ok(result["result"].get("fields"))

        rows = [
            f
            for f in self._remember("fields", fetch)
            if f.get("modality") == _MODALITY[kind]
        ]
        out: Dict[str, Any] = {}
        for name, value in values.items():
            bare = str(name).rsplit(".", 1)[-1]
            field = next(
                (f for f in rows if str(f["id"]).rsplit(".", 1)[-1] == bare), None
            ) or self._match(name, rows, "custom field", "label")
            choices = (field.get("meta") or {}).get("picklist_values") or []
            ids = {str(c.get("name")).lower(): c.get("id") for c in choices}
            if isinstance(value, list):
                value = [ids.get(str(v).lower(), v) for v in value]
            elif ids:
                value = ids.get(str(value).lower(), value)
            out[str(field["id"]).rsplit(".", 1)[-1]] = value
        return out

    def _contact(self, value: Any) -> str:
        """A contact id, or the email address of a saved contact."""
        text = str(value or "").strip()
        if ID.match(text):
            return text
        if "@" not in text:
            raise ValueError(
                f"'{value}' is not a contact id or an email address. "
                "search_apollo_contacts finds contacts."
            )
        found = self._call(
            "POST",
            "/contacts/search",
            json={"q_keywords": text, "per_page": 10},
            read=True,
        )
        if "error" in found:
            raise ValueError(found["error"])
        for row in found["result"].get("contacts") or []:
            mails = [row.get("email")] + [
                e.get("email") for e in listed(row.get("contact_emails"))
            ]
            if text.lower() in [str(m or "").lower() for m in mails]:
                return row["id"]
        raise ValueError(
            f"No saved contact has the address {text}. Save the person with "
            "create_apollo_contact first."
        )

    def _contacts(self, values: Any) -> List[str]:
        ids = [self._contact(v) for v in listed(values)]
        if not ids:
            raise ValueError("Give at least one contact.")
        return list(dict.fromkeys(ids))

    def _account(self, value: Any) -> Optional[str]:
        """An account id, or the name or domain of a saved account."""
        text = str(value or "").strip()
        if not text or ID.match(text):
            return text or None
        found = self._call(
            "POST",
            "/accounts/search",
            json={"q_organization_name": text, "per_page": 25},
            read=True,
        )
        if "error" in found:
            raise ValueError(found["error"])
        rows = found["result"].get("accounts") or []
        return self._match(text, rows, "saved account", "name", "domain")["id"]

    def _sequence(self, value: Any) -> str:
        text = str(value or "").strip()
        if ID.match(text):
            return text
        found = self._call(
            "POST",
            "/emailer_campaigns/search",
            params={"q_name": text, "per_page": 25},
            read=True,
        )
        if "error" in found:
            raise ValueError(found["error"])
        rows = found["result"].get("emailer_campaigns") or []
        return self._match(text, rows, "sequence", "name")["id"]

    def _mailbox(self, value: Any = None) -> str:
        """The email account to send from: the one named, else the default."""
        text = str(value or "").strip()
        if ID.match(text):
            return text

        def fetch() -> Result:
            result = self._call("GET", "/email_accounts")
            if "error" in result:
                return result
            return ok(result["result"].get("email_accounts"))

        rows = [r for r in self._remember("mailboxes", fetch) if r.get("active")]
        if text:
            return self._match(text, rows, "active mailbox", "email")["id"]
        mine = [r for r in rows if r.get("user_id") == self._load().user_id] or rows
        chosen = [r for r in mine if r.get("default")] or mine
        if not chosen:
            raise ValueError(
                "No mailbox is linked in Apollo. The user links one in Apollo under "
                "Settings, Mailboxes."
            )
        return chosen[0]["id"]

    # ── people ───────────────────────────────────────────────────────

    @staticmethod
    def _company_filters(
        locations: Any = None,
        employees: Any = None,
        industries: Any = None,
        technologies: Any = None,
        hiring_for: Any = None,
        revenue_min: Optional[int] = None,
        revenue_max: Optional[int] = None,
        similar_to: Any = None,
        domains: Any = None,
        company_ids: Any = None,
    ) -> Dict[str, Any]:
        return {
            "organization_locations[]": listed(locations),
            "organization_num_employees_ranges[]": [
                shape.head_count(v) for v in listed(employees)
            ],
            "organization_industries[]": [
                str(v).strip().lower() for v in listed(industries)
            ],
            "currently_using_any_of_technology_uids[]": [
                shape.technology(v) for v in listed(technologies)
            ],
            "q_organization_job_titles[]": listed(hiring_for),
            "revenue_range[min]": revenue_min,
            "revenue_range[max]": revenue_max,
            "lookalike_organization_ids[]": listed(similar_to),
            "q_organization_domains_list[]": [domain_of(v) for v in listed(domains)],
            "organization_ids[]": listed(company_ids),
        }

    def search_people(
        self,
        titles: Optional[List[str]] = None,
        exact_titles: bool = False,
        seniorities: Optional[List[str]] = None,
        locations: Optional[List[str]] = None,
        keywords: Optional[str] = None,
        name: Optional[str] = None,
        company_domains: Optional[List[str]] = None,
        company_ids: Optional[List[str]] = None,
        company_locations: Optional[List[str]] = None,
        employees: Optional[List[str]] = None,
        industries: Optional[List[str]] = None,
        technologies: Optional[List[str]] = None,
        hiring_for: Optional[List[str]] = None,
        revenue_min: Optional[int] = None,
        revenue_max: Optional[int] = None,
        similar_to_companies: Optional[List[str]] = None,
        email_status: Optional[List[str]] = None,
        exclude_titles: Optional[List[str]] = None,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        params = {
            **self._company_filters(
                company_locations,
                employees,
                industries,
                technologies,
                hiring_for,
                revenue_min,
                revenue_max,
                similar_to_companies,
                company_domains,
                company_ids,
            ),
            "person_titles[]": listed(titles),
            "include_similar_titles": False if titles and exact_titles else None,
            "person_not_titles[]": listed(exclude_titles),
            "person_seniorities[]": [
                str(s).strip().lower().replace("-", "_").replace(" ", "_")
                for s in listed(seniorities)
            ],
            "person_locations[]": listed(locations),
            "q_keywords": keywords,
            "q_person_name": name,
            "contact_email_status[]": listed(email_status),
        }
        if not clean(params):
            raise ValueError("Give at least one filter, such as titles or locations.")
        found = self._call(
            "POST",
            "/mixed_people/api_search",
            params={**params, "page": page, "per_page": limit},
            read=True,
        )
        return self._page(found, "people", shape.lean_found_person, page, limit)

    @staticmethod
    def _who(person: Any) -> Dict[str, Any]:
        """How Apollo should find one person: an id, or what is known."""
        if isinstance(person, str):
            person = {"email": person} if "@" in person else {"id": person}
        if not isinstance(person, dict):
            raise ValueError("Each person is an Apollo id, an email or an object.")
        out = clean(
            {
                "id": person.get("id"),
                "name": person.get("name"),
                "first_name": person.get("first_name"),
                "last_name": person.get("last_name"),
                "email": person.get("email"),
                "organization_name": person.get("company"),
                "domain": domain_of(person.get("domain")),
                "linkedin_url": person.get("linkedin_url"),
            }
        )
        named = out.get("name") or out.get("last_name")
        employer = out.get("domain") or out.get("organization_name")
        if not (
            out.get("id")
            or out.get("email")
            or out.get("linkedin_url")
            or (named and employer)
        ):
            raise ValueError(
                "Give an Apollo id, an email, a LinkedIn address, or a name with the "
                "company."
            )
        return out

    @staticmethod
    def _wanted(personal_email: bool, phone: bool, waterfall: bool) -> Dict[str, Any]:
        return {
            "reveal_personal_emails": True if personal_email else None,
            "reveal_phone_number": True if phone else None,
            "run_waterfall_email": True if waterfall else None,
            "run_waterfall_phone": True if waterfall and phone else None,
            "poll_only": True if phone or waterfall else None,
        }

    @staticmethod
    def _pending(body: Dict[str, Any]) -> Optional[str]:
        """The request to poll when Apollo still works on phones or waterfall."""
        phone = (body.get("phone_enrichment") or {}).get("status")
        fall = (body.get("waterfall") or {}).get("status")
        if phone == "pending" or fall == "accepted":
            return str(body.get("request_id_str") or body.get("request_id") or "")
        return None

    def _poll(self, request_id: str, deadline: float) -> Tuple[str, Any]:
        """``done`` with the result, ``pending`` when time is up, or ``failed``."""
        while True:
            found = self._call("GET", f"/webhook_result/{seg(request_id)}")
            if "error" not in found:
                return "done", found["result"].get("webhook_result") or {}
            details = found.get("details") or {}
            body = details.get("body") if isinstance(details, dict) else None
            if not error_code(body).endswith("RESULT_PENDING"):
                return "failed", found["error"]
            wait = 10.0
            for hint in listed((body or {})["error_details"].get("suggestions")):
                wait = float(hint.get("retry_after_seconds") or wait)
            if time.monotonic() + wait > deadline:
                return "pending", request_id
            time.sleep(wait)

    @staticmethod
    def _late(result: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """Phones and emails that arrived later, by person id."""
        return {
            str(p.get("id")): compact(
                {
                    "phone_numbers": [
                        shape.lean_phone(n) for n in listed(p.get("phone_numbers"))
                    ],
                    "emails": [
                        {"email": e.get("email"), "status": e.get("email_status_cd")}
                        for e in listed(p.get("emails"))
                        if isinstance(e, dict)
                    ],
                }
            )
            for p in listed(result.get("people"))
            if isinstance(p, dict)
        }

    def _collect(
        self, people: List[Dict[str, Any]], requests: List[str]
    ) -> Dict[str, Any]:
        """Wait for the later results and join them to the people."""
        out: Dict[str, Any] = {}
        waiting: List[str] = []
        deadline = time.monotonic() + _WAIT_ENRICH
        for request_id in requests:
            state, data = self._poll(request_id, deadline)
            if state == "pending":
                waiting.append(request_id)
            elif state == "failed":
                out["note"] = data
            else:
                late = self._late(data)
                for person in people:
                    person.update(late.get(str(person.get("id")), {}))
        if waiting:
            out["request_ids"] = waiting
            out["note"] = (
                "Apollo still looks for the phone numbers or emails. Ask "
                "get_apollo_enrichment for them in a few minutes; it costs nothing."
            )
        return out

    def enrich_person(
        self,
        person_id: Optional[str] = None,
        name: Optional[str] = None,
        company: Optional[str] = None,
        domain: Optional[str] = None,
        email: Optional[str] = None,
        linkedin_url: Optional[str] = None,
        phone: bool = False,
        personal_email: bool = False,
        waterfall: bool = False,
    ) -> Result:
        who = self._who(
            {
                "id": person_id,
                "name": name,
                "company": company,
                "domain": domain,
                "email": email,
                "linkedin_url": linkedin_url,
            }
        )
        found = self._call(
            "POST",
            "/people/match",
            params={**who, **self._wanted(personal_email, phone, waterfall)},
        )
        if "error" in found:
            return found
        body = found["result"]
        person = shape.lean_person(body.get("person"))
        if not person:
            return ok({"found": False, "note": "Apollo has no match for this person."})
        pending = self._pending(body)
        extra = self._collect([person], [pending]) if pending else {}
        return ok({"person": person, **extra})

    def enrich_people(
        self,
        people: List[Any],
        phone: bool = False,
        personal_email: bool = False,
        waterfall: bool = False,
    ) -> Result:
        details = [self._who(p) for p in listed(people)]
        if not details or len(details) > _BATCH:
            raise ValueError(f"Give 1 to {_BATCH} people.")
        matches: List[Dict[str, Any]] = []
        requests: List[str] = []
        credits = 0
        problem = None
        for batch in batches(details, _ENRICH_BATCH):
            found = self._call(
                "POST",
                "/people/bulk_match",
                params=self._wanted(personal_email, phone, waterfall),
                json={"details": batch},
            )
            if "error" in found:
                if not matches:
                    return found
                problem = found["error"]
                break
            body = found["result"]
            matches += [shape.lean_person(m) for m in body.get("matches") or [] if m]
            credits += body.get("credits_consumed") or 0
            pending = self._pending(body)
            if pending:
                requests.append(pending)
        out: Dict[str, Any] = {
            "people": matches,
            "not_found": len(details) - len(matches),
            "credits_used": credits,
            **(self._collect(matches, requests) if requests else {}),
        }
        if problem:
            out["note"] = f"Stopped early: {problem}"
        return ok(out)

    def get_enrichment(self, request_id: str) -> Result:
        state, data = self._poll(str(request_id).strip(), time.monotonic() + 30.0)
        if state == "failed":
            return fail(data)
        if state == "pending":
            return ok({"status": "pending", "request_id": request_id})
        people = self._late(data)
        if not people:
            return ok({"status": "done", "result": compact(data)})
        return ok(
            {
                "status": "done",
                "people": [{"id": k, **v} for k, v in people.items()],
                "credits_used": data.get("credits_consumed"),
            }
        )

    def get_person(self, person_id: str) -> Result:
        found = self._call("GET", f"/people/{seg(person_id)}")
        if "error" in found:
            return found
        return ok(shape.lean_person(found["result"].get("person")))

    def validate(
        self,
        emails: Optional[List[str]] = None,
        phone_numbers: Optional[List[str]] = None,
    ) -> Result:
        if bool(listed(emails)) == bool(listed(phone_numbers)):
            raise ValueError("Give emails or phone_numbers, one of the two.")
        kind = "email" if listed(emails) else "phone_number"
        values = listed(emails) or listed(phone_numbers)
        if len(values) > _ENRICH_BATCH:
            raise ValueError(f"Check at most {_ENRICH_BATCH} at a time.")
        started = self._call(
            "POST",
            "/enrich",
            json={
                "action": "email_verifier" if kind == "email" else "phone_verifier",
                "action_type": "tool",
                "input_attributes": [{kind: v} for v in values],
                "poll_only": True,
            },
        )
        if "error" in started:
            return started
        request_id = str(started["result"].get("request_id") or "")
        state, data = self._poll(request_id, time.monotonic() + _WAIT_ENRICH)
        if state == "failed":
            return fail(data)
        if state == "pending":
            return ok({"status": "pending", "request_id": request_id})
        return ok({"status": "done", "result": compact(data)})

    # ── companies ────────────────────────────────────────────────────

    def search_companies(
        self,
        name: Optional[str] = None,
        keywords: Optional[List[str]] = None,
        locations: Optional[List[str]] = None,
        employees: Optional[List[str]] = None,
        industries: Optional[List[str]] = None,
        technologies: Optional[List[str]] = None,
        hiring_for: Optional[List[str]] = None,
        revenue_min: Optional[int] = None,
        revenue_max: Optional[int] = None,
        funded_since: Optional[str] = None,
        total_funding_min: Optional[int] = None,
        growth_min: Optional[int] = None,
        similar_to_companies: Optional[List[str]] = None,
        domains: Optional[List[str]] = None,
        exclude_locations: Optional[List[str]] = None,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        params = {
            **self._company_filters(
                locations,
                employees,
                industries,
                technologies,
                hiring_for,
                revenue_min,
                revenue_max,
                similar_to_companies,
                domains,
            ),
            "q_organization_name": name,
            "q_organization_keyword_tags[]": listed(keywords),
            "organization_not_locations[]": listed(exclude_locations),
            "latest_funding_date_range[min]": funded_since,
            "total_funding_range[min]": total_funding_min,
            "organization_headcount_growth_past_n_months": 12
            if growth_min is not None
            else None,
            "organization_headcount_growth_range[min]": growth_min,
        }
        if not clean(params):
            raise ValueError("Give at least one filter, such as keywords or locations.")
        found = self._call(
            "POST",
            "/mixed_companies/search",
            params={**params, "page": page, "per_page": limit},
            read=True,
        )
        if "error" not in found:
            # Companies the team saved come as accounts, the rest as organizations.
            body = found["result"]
            saved = [
                {**a, "id": a.get("organization_id"), "account_id": a.get("id")}
                for a in body.get("accounts") or []
            ]
            body["companies"] = saved + (body.get("organizations") or [])
        return self._page(found, "companies", shape.lean_company, page, limit)

    def enrich_company(
        self,
        domain: Optional[str] = None,
        name: Optional[str] = None,
        linkedin_url: Optional[str] = None,
    ) -> Result:
        params = clean(
            {"domain": domain_of(domain), "name": name, "linkedin_url": linkedin_url}
        )
        if not params:
            raise ValueError("Give a domain, a name or a LinkedIn address.")
        found = self._call("GET", "/organizations/enrich", params=params)
        if "error" in found:
            return found
        company = shape.lean_company(found["result"].get("organization"), full=True)
        if not company:
            return ok({"found": False, "note": "Apollo has no match for this company."})
        return ok(company)

    def enrich_companies(self, domains: List[str]) -> Result:
        names = [domain_of(d) for d in listed(domains)]
        if not names or len(names) > _BATCH:
            raise ValueError(f"Give 1 to {_BATCH} domains.")
        rows: List[Dict[str, Any]] = []
        for batch in batches(names, _ENRICH_BATCH):
            found = self._call(
                "POST", "/organizations/bulk_enrich", params={"domains[]": batch}
            )
            if "error" in found:
                if not rows:
                    return found
                return ok({"companies": rows, "note": f"Stopped: {found['error']}"})
            rows += [
                shape.lean_company(o, full=True)
                for o in found["result"].get("organizations") or []
                if o
            ]
        return ok({"companies": rows, "not_found": len(names) - len(rows)})

    def get_company(self, company_id: str) -> Result:
        found = self._call("GET", f"/organizations/{seg(company_id)}")
        if "error" in found:
            return found
        return ok(shape.lean_company(found["result"].get("organization"), full=True))

    def list_job_postings(
        self, company_id: str, limit: int = 25, page: int = 1
    ) -> Result:
        limit = self._limit(limit)
        found = self._call(
            "GET",
            f"/organizations/{seg(company_id)}/job_postings",
            params={"page": page, "per_page": limit},
        )
        return self._page(
            found,
            "organization_job_postings",
            lambda j: pick(j, "title", "url", "city", "state", "country", "posted_at"),
            page,
            limit,
            name="jobs",
        )

    def search_news(
        self,
        company_ids: List[str],
        categories: Optional[List[str]] = None,
        since: Optional[str] = None,
        until: Optional[str] = None,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        found = self._call(
            "POST",
            "/news_articles/search",
            params={
                "organization_ids[]": listed(company_ids),
                "categories[]": listed(categories),
                "published_at[min]": since,
                "published_at[max]": until,
                "page": page,
                "per_page": limit,
            },
            read=True,
        )
        return self._page(
            found,
            "news_articles",
            lambda a: pick(
                a, "title", "url", "snippet", "published_at", "event_categories"
            ),
            page,
            limit,
            name="articles",
        )

    def get_website_visits(
        self,
        company_id: str,
        website: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> Result:
        def day(value: Optional[str]) -> Optional[int]:
            return int(str(value).replace("-", "")) if value else None

        found = self._call(
            "GET",
            "/website_visitors/domain_aggregates",
            params={
                "organization_id": company_id,
                "domain": domain_of(website),
                "from": day(start_date),
                "to": day(end_date),
            },
        )
        if "error" in found:
            return found
        body = found["result"]
        return ok(
            compact(
                {
                    "websites": body.get("domain_aggregates"),
                    "intent": body.get("intent"),
                    "last_visited_at": body.get("last_visited_at"),
                }
            )
        )

    # ── contacts ─────────────────────────────────────────────────────

    def search_contacts(
        self,
        query: Optional[str] = None,
        stages: Optional[List[str]] = None,
        lists: Optional[List[str]] = None,
        sort: Optional[str] = None,
        oldest_first: bool = False,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        found = self._call(
            "POST",
            "/contacts/search",
            json=clean(
                {
                    "q_keywords": query,
                    "contact_stage_ids": [
                        self._stage("contact", s) for s in listed(stages)
                    ],
                    "contact_label_ids": self._label_ids(lists, "contacts")
                    if listed(lists)
                    else None,
                    **self._order(sort, _CONTACT_SORT, oldest_first),
                    "page": page,
                    "per_page": limit,
                }
            ),
            read=True,
        )
        names = {} if "error" in found else self._stage_names("contact")
        return self._page(
            found, "contacts", lambda c: shape.lean_contact(c, names), page, limit
        )

    @staticmethod
    def _order(
        sort: Optional[str], fields: Dict[str, str], ascending: bool
    ) -> Dict[str, Any]:
        """Apollo ignores the direction without a field, so one is always sent."""
        if not sort and not ascending:
            return {}
        field = word(sort or "created", fields, "sort")
        return {"sort_by_field": field, "sort_ascending": bool(ascending)}

    def get_contact(self, contact: str) -> Result:
        found = self._call("GET", f"/contacts/{seg(self._contact(contact))}")
        if "error" in found:
            return found
        return ok(
            shape.lean_contact(
                found["result"].get("contact") or {}, self._stage_names("contact")
            )
        )

    def _contact_fields(
        self,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        title: Optional[str] = None,
        company: Optional[str] = None,
        website: Optional[str] = None,
        phone: Optional[str] = None,
        mobile: Optional[str] = None,
        location: Optional[str] = None,
        stage: Optional[str] = None,
        saved_account: Optional[str] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return clean(
            {
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "title": title,
                "organization_name": company,
                "website_url": website,
                "corporate_phone": phone,
                "mobile_phone": mobile,
                "present_raw_address": location,
                "contact_stage_id": self._stage("contact", stage),
                "account_id": self._account(saved_account),
                "typed_custom_fields": self._custom(custom_fields, "contact"),
            }
        )

    def create_contact(
        self,
        first_name: str,
        last_name: str,
        email: Optional[str] = None,
        title: Optional[str] = None,
        company: Optional[str] = None,
        website: Optional[str] = None,
        phone: Optional[str] = None,
        mobile: Optional[str] = None,
        location: Optional[str] = None,
        stage: Optional[str] = None,
        saved_account: Optional[str] = None,
        lists: Optional[List[str]] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
        allow_duplicate: bool = False,
    ) -> Result:
        fields = self._contact_fields(
            first_name,
            last_name,
            email,
            title,
            company,
            website,
            phone,
            mobile,
            location,
            stage,
            saved_account,
            custom_fields,
        )
        fields.update(clean({"label_names": listed(lists)}))
        fields["run_dedupe"] = not allow_duplicate
        found = self._call("POST", "/contacts", json=fields)
        if "error" in found:
            return found
        contact = found["result"].get("contact") or {}
        out = shape.lean_contact(contact, self._stage_names("contact"))
        if self._is_old(contact):
            out["note"] = "This person was saved already; the contact was updated."
        return ok(out)

    @staticmethod
    def _is_old(record: Dict[str, Any]) -> bool:
        """Whether the record existed before this call (deduplication hit)."""
        try:
            made, changed = (
                datetime.fromisoformat(str(record[k]).replace("Z", "+00:00"))
                for k in ("created_at", "updated_at")
            )
        except (KeyError, ValueError):
            return False
        return changed - made > timedelta(minutes=2)

    def create_contacts(
        self,
        contacts: List[Dict[str, Any]],
        lists: Optional[List[str]] = None,
        owner: Optional[str] = None,
    ) -> Result:
        rows: List[Dict[str, Any]] = []
        for item in listed(contacts):
            first, _, last = str(item.get("name") or "").strip().partition(" ")
            rows.append(
                clean(
                    {
                        "first_name": item.get("first_name") or first,
                        "last_name": item.get("last_name") or last,
                        "email": item.get("email"),
                        "title": item.get("title"),
                        "organization_name": item.get("company"),
                        "phone": item.get("phone"),
                        "present_raw_address": item.get("location"),
                        "linkedin_url": item.get("linkedin_url"),
                        "account_id": self._account(item.get("account")),
                        "contact_stage_id": self._stage("contact", item.get("stage")),
                        "typed_custom_fields": self._custom(
                            item.get("custom_fields"), "contact"
                        ),
                    }
                )
            )
        if not rows:
            raise ValueError("Give at least one contact.")
        out: Dict[str, Any] = {"created": [], "already_saved": []}
        for batch in batches(rows, _BATCH):
            found = self._call(
                "POST",
                "/contacts/bulk_create",
                json=clean(
                    {
                        "contacts": batch,
                        "append_label_names": listed(lists),
                        "owner_id": self._user(owner),
                        "run_dedupe": True,
                    }
                ),
            )
            if "error" in found:
                if not (out["created"] or out["already_saved"]):
                    return found
                out["note"] = f"Stopped early: {found['error']}"
                break
            body = found["result"]
            for key, name in (
                ("created_contacts", "created"),
                ("existing_contacts", "already_saved"),
            ):
                out[name] += [
                    pick(c, "id", "first_name", "last_name", "email")
                    for c in body.get(key) or []
                ]
        return ok(out)

    def update_contact(
        self,
        contact: str,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
        email: Optional[str] = None,
        title: Optional[str] = None,
        company: Optional[str] = None,
        website: Optional[str] = None,
        phone: Optional[str] = None,
        mobile: Optional[str] = None,
        location: Optional[str] = None,
        stage: Optional[str] = None,
        saved_account: Optional[str] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        fields = self._contact_fields(
            first_name,
            last_name,
            email,
            title,
            company,
            website,
            phone,
            mobile,
            location,
            stage,
            saved_account,
            custom_fields,
        )
        if not fields:
            raise ValueError("Give at least one field to change.")
        found = self._call(
            "PATCH", f"/contacts/{seg(self._contact(contact))}", json=fields
        )
        if "error" in found:
            return found
        return ok(
            shape.lean_contact(
                found["result"].get("contact") or {}, self._stage_names("contact")
            )
        )

    def update_contacts(
        self,
        contacts: List[str],
        stage: Optional[str] = None,
        owner: Optional[str] = None,
        company: Optional[str] = None,
        title: Optional[str] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        ids = self._contacts(contacts)
        stage_id, owner_id = self._stage("contact", stage), self._user(owner)
        fields = clean(
            {
                "organization_name": company,
                "title": title,
                "typed_custom_fields": self._custom(custom_fields, "contact"),
            }
        )
        if not (stage_id or owner_id or fields):
            raise ValueError("Give a stage, an owner or a field to change.")
        for batch in batches(ids, _BATCH):
            steps: List[Tuple[str, Dict[str, Any]]] = []
            if stage_id:
                steps.append(
                    (
                        "/contacts/update_stages",
                        {
                            "params": {
                                "contact_ids[]": batch,
                                "contact_stage_id": stage_id,
                            }
                        },
                    )
                )
            if owner_id:
                steps.append(
                    (
                        "/contacts/update_owners",
                        {"params": {"contact_ids[]": batch, "owner_id": owner_id}},
                    )
                )
            if fields:
                steps.append(
                    (
                        "/contacts/bulk_update",
                        {"json": {"contact_ids": batch, **fields}},
                    )
                )
            for path, sent in steps:
                done = self._call("POST", path, **sent)
                if "error" in done:
                    return done
        return ok({"updated": len(ids)})

    def find_duplicate(self, contact: str) -> Result:
        contact_id = self._contact(contact)
        found = self._call(
            "GET", f"/contacts/{seg(contact_id)}/find_potential_duplicate"
        )
        if "error" in found:
            return found
        names = self._stage_names("contact")
        others = [
            shape.lean_contact(c, names)
            for c in found["result"].get("contacts") or []
            if c.get("id") != contact_id
        ]
        return ok({"duplicates": others})

    def merge_contacts(self, keep: str, duplicates: List[str]) -> Result:
        keep_id = self._contact(keep)
        others = [i for i in self._contacts(duplicates) if i != keep_id]
        if not 1 <= len(others) <= 10:
            raise ValueError("Give 1 to 10 other contacts to merge.")
        started = self._call(
            "POST",
            "/duplicate_contacts/merge",
            json={
                "contacts": [
                    {"master_contact_id": keep_id, "duplicate_contact_ids": others}
                ]
            },
        )
        if "error" in started:
            return started
        job = started["result"].get("deduplication_job_id")
        out = {"message": started["result"].get("message"), "kept": keep_id}
        if job:
            state = self._call("GET", f"/duplicate_contacts/merge_jobs/{seg(job)}")
            if "error" not in state:
                out["job"] = compact(state["result"])
        return ok(out)

    def list_notes(
        self,
        contact: Optional[str] = None,
        saved_account: Optional[str] = None,
        deal_id: Optional[str] = None,
        since: Optional[str] = None,
        limit: int = 25,
        skip: int = 0,
    ) -> Result:
        found = self._call(
            "GET",
            "/notes",
            params={
                "contact_id": self._contact(contact) if contact else None,
                "account_id": self._account(saved_account),
                "opportunity_id": deal_id,
                "start_date": since,
                "limit": self._limit(limit),
                "skip": skip or None,
            },
        )
        if "error" in found:
            return found
        return ok(
            {
                "notes": [
                    pick(
                        n,
                        "id",
                        "title",
                        "content",
                        "created_at",
                        "user_id",
                        "contact_ids",
                        "account_ids",
                        "opportunity_id",
                    )
                    for n in found["result"].get("notes") or []
                ]
            }
        )

    def list_stages(self, kind: str = "contact") -> Result:
        name = str(kind).strip().lower()
        if name not in _STAGES:
            raise ValueError("kind is contact, account or deal.")
        return ok(
            {
                "stages": [
                    pick(s, "id", "name", "category", "probability", "is_won")
                    for s in self._stage_rows(name)
                ]
            }
        )

    # ── accounts ─────────────────────────────────────────────────────

    def search_accounts(
        self,
        query: Optional[str] = None,
        stages: Optional[List[str]] = None,
        lists: Optional[List[str]] = None,
        sort: Optional[str] = None,
        oldest_first: bool = False,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        found = self._call(
            "POST",
            "/accounts/search",
            json=clean(
                {
                    "q_organization_name": query,
                    "account_stage_ids": [
                        self._stage("account", s) for s in listed(stages)
                    ],
                    "account_label_ids": self._label_ids(lists, "accounts")
                    if listed(lists)
                    else None,
                    **self._order(sort, _ACCOUNT_SORT, oldest_first),
                    "page": page,
                    "per_page": limit,
                }
            ),
            read=True,
        )
        names = {} if "error" in found else self._stage_names("account")
        return self._page(
            found, "accounts", lambda a: shape.lean_account(a, names), page, limit
        )

    def get_account(self, saved_account: str) -> Result:
        found = self._call("GET", f"/accounts/{seg(self._account(saved_account))}")
        if "error" in found:
            return found
        return ok(
            shape.lean_account(
                found["result"].get("account") or {}, self._stage_names("account")
            )
        )

    def _account_fields(
        self,
        name: Optional[str],
        domain: Optional[str],
        phone: Optional[str],
        location: Optional[str],
        stage: Optional[str],
        owner: Optional[str],
        custom_fields: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        return clean(
            {
                "name": name,
                "domain": domain_of(domain),
                "phone": phone,
                "raw_address": location,
                "account_stage_id": self._stage("account", stage),
                "owner_id": self._user(owner),
                "typed_custom_fields": self._custom(custom_fields, "account"),
            }
        )

    def create_account(
        self,
        name: str,
        domain: Optional[str] = None,
        phone: Optional[str] = None,
        location: Optional[str] = None,
        stage: Optional[str] = None,
        owner: Optional[str] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        found = self._call(
            "POST",
            "/accounts",
            json=self._account_fields(
                name, domain, phone, location, stage, owner, custom_fields
            ),
        )
        if "error" in found:
            return found
        return ok(
            shape.lean_account(
                found["result"].get("account") or {}, self._stage_names("account")
            )
        )

    def create_accounts(
        self, accounts: List[Dict[str, Any]], lists: Optional[List[str]] = None
    ) -> Result:
        rows = [
            {
                **self._account_fields(
                    a.get("name"),
                    a.get("domain"),
                    a.get("phone"),
                    a.get("location"),
                    a.get("stage"),
                    a.get("owner"),
                    a.get("custom_fields"),
                ),
                **clean(
                    {
                        "linkedin_url": a.get("linkedin_url"),
                        "organization_id": a.get("company_id"),
                    }
                ),
            }
            for a in listed(accounts)
        ]
        if not rows:
            raise ValueError("Give at least one account.")
        out: Dict[str, Any] = {"created": [], "already_saved": []}
        for batch in batches(rows, _BATCH):
            found = self._call(
                "POST",
                "/accounts/bulk_create",
                json=clean(
                    {
                        "accounts": batch,
                        "append_label_names": listed(lists),
                        "run_dedupe": True,
                    }
                ),
            )
            if "error" in found:
                if not (out["created"] or out["already_saved"]):
                    return found
                out["note"] = f"Stopped early: {found['error']}"
                break
            for key, name in (
                ("created_accounts", "created"),
                ("existing_accounts", "already_saved"),
            ):
                out[name] += [
                    pick(a, "id", "name", "domain")
                    for a in found["result"].get(key) or []
                ]
        return ok(out)

    def update_account(
        self,
        saved_account: str,
        name: Optional[str] = None,
        domain: Optional[str] = None,
        phone: Optional[str] = None,
        location: Optional[str] = None,
        stage: Optional[str] = None,
        owner: Optional[str] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        fields = self._account_fields(
            name, domain, phone, location, stage, owner, custom_fields
        )
        if not fields:
            raise ValueError("Give at least one field to change.")
        found = self._call(
            "PATCH", f"/accounts/{seg(self._account(saved_account))}", json=fields
        )
        if "error" in found:
            return found
        return ok(
            shape.lean_account(
                found["result"].get("account") or {}, self._stage_names("account")
            )
        )

    def update_accounts(
        self,
        account_ids: List[str],
        stage: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> Result:
        ids = [self._account(a) for a in listed(account_ids)]
        fields = clean(
            {
                "account_stage_id": self._stage("account", stage),
                "owner_id": self._user(owner),
            }
        )
        if not ids or not fields:
            raise ValueError("Give the accounts, and a stage or an owner.")
        for batch in batches(ids, _BATCH):
            done = self._call(
                "POST", "/accounts/bulk_update", json={"account_ids": batch, **fields}
            )
            if "error" in done:
                return done
        return ok({"updated": len(ids)})

    # ── deals ────────────────────────────────────────────────────────

    def search_deals(
        self,
        query: Optional[str] = None,
        stages: Optional[List[str]] = None,
        owner: Optional[str] = None,
        saved_account: Optional[str] = None,
        state: Optional[str] = None,
        amount_min: Optional[float] = None,
        amount_max: Optional[float] = None,
        close_from: Optional[str] = None,
        close_to: Optional[str] = None,
        not_updated_since: Optional[str] = None,
        sort: Optional[str] = None,
        smallest_first: bool = False,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        if state and state not in ("open", "closed"):
            raise ValueError("state is open or closed.")
        order = {}
        if sort or smallest_first:
            order = {
                "sort_by_field": word(sort or "created", _DEAL_SORT, "sort"),
                "sort_ascending": bool(smallest_first),
            }
        found = self._call(
            "GET",
            "/opportunities/search",
            params={
                "q_opportunity_name": query,
                "opportunity_stage_ids[]": [
                    self._stage("deal", s) for s in listed(stages)
                ],
                "opportunity_owner_ids[]": listed(self._user(owner)),
                "account_ids[]": listed(self._account(saved_account)),
                "opportunity_is_closed": None if not state else state == "closed",
                "opportunity_amount_range[min]": amount_min,
                "opportunity_amount_range[max]": amount_max,
                "opportunity_close_date_range[min]": close_from,
                "opportunity_close_date_range[max]": close_to,
                "opportunity_updated_at[max]": not_updated_since,
                **order,
                "page": page,
                "per_page": limit,
            },
        )
        names = {} if "error" in found else self._stage_names("deal")
        return self._page(
            found,
            "opportunities",
            lambda d: shape.lean_deal(d, names),
            page,
            limit,
            name="deals",
        )

    def get_deal(self, deal_id: str) -> Result:
        found = self._call("GET", f"/opportunities/{seg(deal_id)}")
        if "error" in found:
            return found
        return ok(
            shape.lean_deal(
                found["result"].get("opportunity") or {}, self._stage_names("deal")
            )
        )

    def list_contact_deals(self, contact: str) -> Result:
        found = self._call(
            "POST",
            f"/contacts/{seg(self._contact(contact))}/opportunities",
            json={},
            read=True,
        )
        if "error" in found:
            return found
        names = self._stage_names("deal")
        rows = found["result"].get("opportunities") or []
        return ok({"deals": [shape.lean_deal(d, names) for d in rows]})

    def _save_deal(self, method: str, path: str, fields: Dict[str, Any]) -> Result:
        found = self._call(method, path, json=fields)
        if "error" in found:
            return found
        return ok(
            shape.lean_deal(
                found["result"].get("opportunity") or {}, self._stage_names("deal")
            )
        )

    def _deal_fields(
        self,
        name: Optional[str],
        amount: Optional[float],
        stage: Optional[str],
        close_date: Optional[str],
        owner: Optional[str],
        custom_fields: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        value = None if amount is None else f"{float(amount):.2f}".rstrip("0")
        return clean(
            {
                "name": name,
                "amount": value.rstrip(".") if value else None,
                "opportunity_stage_id": self._stage("deal", stage),
                "closed_date": close_date,
                "owner_id": self._user(owner),
                "typed_custom_fields": self._custom(custom_fields, "deal"),
            }
        )

    def create_deal(
        self,
        name: str,
        saved_account: Optional[str] = None,
        amount: Optional[float] = None,
        stage: Optional[str] = None,
        close_date: Optional[str] = None,
        owner: Optional[str] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        fields = self._deal_fields(
            name, amount, stage, close_date, owner, custom_fields
        )
        fields.update(clean({"account_id": self._account(saved_account)}))
        return self._save_deal("POST", "/opportunities", fields)

    def update_deal(
        self,
        deal_id: str,
        name: Optional[str] = None,
        amount: Optional[float] = None,
        stage: Optional[str] = None,
        close_date: Optional[str] = None,
        owner: Optional[str] = None,
        custom_fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        fields = self._deal_fields(
            name, amount, stage, close_date, owner, custom_fields
        )
        if not fields:
            raise ValueError("Give at least one field to change.")
        return self._save_deal("PATCH", f"/opportunities/{seg(deal_id)}", fields)

    # ── lists ────────────────────────────────────────────────────────

    def list_lists(self, kind: Optional[str] = None) -> Result:
        self._known.pop("lists", None)  # counts change; read them fresh
        wanted = word(kind, _LISTS, "kind") if kind else None
        return ok(
            {
                "lists": [
                    compact(
                        {
                            "id": row.get("id"),
                            "name": row.get("name"),
                            "kind": row.get("modality"),
                            "records": row.get("cached_count"),
                            "updated_at": row.get("updated_at"),
                        }
                    )
                    for row in self._label_rows()
                    if not wanted or row.get("modality") == wanted
                ]
            }
        )

    def create_list(self, name: str, kind: str = "contacts") -> Result:
        self._known.pop("lists", None)
        made = self._call(
            "POST",
            "/labels",
            json={"name": name, "modality": word(kind, _LISTS, "kind")},
        )
        if "error" in made:
            return made
        return ok(pick(made["result"].get("label") or {}, "id", "name", "modality"))

    def rename_list(self, name: str, new_name: str, kind: str = "contacts") -> Result:
        found = self._label_ids(name, word(kind, _LISTS, "kind"))
        self._known.pop("lists", None)
        done = self._call("PATCH", f"/labels/{seg(found[0])}", json={"name": new_name})
        if "error" in done:
            return done
        return ok(pick(done["result"].get("label") or {}, "id", "name", "modality"))

    def _list_change(self, path: str, lists: Any, records: Any, kind: str) -> Result:
        modality = word(kind, _LISTS, "kind")
        ids = (
            self._contacts(records)
            if modality == "contacts"
            else [self._account(a) for a in listed(records)]
        )
        if not ids or not listed(lists):
            raise ValueError("Give the list and at least one record.")
        self._known.pop("lists", None)
        for batch in batches(ids, _BATCH):
            done = self._call(
                "POST",
                path,
                json={
                    "entity_ids": batch,
                    "label_names": [str(x) for x in listed(lists)],
                    "modality": modality,
                },
            )
            if "error" in done:
                return done
        return ok({"records": len(ids), "lists": listed(lists)})

    def add_to_list(
        self, lists: List[str], records: List[str], kind: str = "contacts"
    ) -> Result:
        return self._list_change(
            "/labels/add_entity_ids_to_label_names", lists, records, kind
        )

    def remove_from_list(
        self, lists: List[str], records: List[str], kind: str = "contacts"
    ) -> Result:
        return self._list_change(
            "/labels/remove_entity_ids_from_label_names", lists, records, kind
        )

    # ── sequences ────────────────────────────────────────────────────

    def search_sequences(
        self, query: Optional[str] = None, limit: int = 25, page: int = 1
    ) -> Result:
        limit = self._limit(limit)
        found = self._call(
            "POST",
            "/emailer_campaigns/search",
            params={"q_name": query, "page": str(page), "per_page": str(limit)},
            read=True,
        )
        return self._page(
            found,
            "emailer_campaigns",
            shape.lean_sequence,
            page,
            limit,
            name="sequences",
        )

    @staticmethod
    def _sequence_result(result: Result) -> Result:
        if "error" in result:
            return result
        body = result["result"]
        steps = [shape.lean_step(s) for s in listed(body.get("emailer_steps"))]
        sequence = shape.lean_sequence(body.get("emailer_campaign") or {})
        if steps:
            sequence["steps"] = steps
        return ok(sequence)

    def _schedule(self, value: Any) -> Optional[str]:
        text = str(value or "").strip()
        if not text or ID.match(text):
            return text or None

        def fetch() -> Result:
            result = self._call("GET", "/emailer_schedules")
            if "error" in result:
                return result
            return ok(result["result"].get("emailer_schedules"))

        return self._match(
            text, self._remember("schedules", fetch), "schedule", "name"
        )["id"]

    def create_sequence(
        self,
        name: str,
        steps: List[Dict[str, Any]],
        schedule: Optional[str] = None,
        max_emails_per_day: Optional[int] = None,
        finish_on_reply: bool = True,
        lists: Optional[List[str]] = None,
        activate: bool = False,
    ) -> Result:
        planned = shape.sequence_steps(steps)
        if not planned:
            raise ValueError("Give at least one step.")
        made = self._call(
            "POST",
            "/sequences",
            json=clean(
                {
                    "name": name,
                    "active": bool(activate),
                    "emailer_schedule_id": self._schedule(schedule),
                    "max_emails_per_day": max_emails_per_day,
                    "mark_finished_if_reply": bool(finish_on_reply),
                    "mark_paused_if_ooo": True,
                    "label_names": listed(lists),
                    "emailer_steps": planned,
                }
            ),
        )
        return self._sequence_result(made)

    def update_sequence(
        self,
        sequence: str,
        name: Optional[str] = None,
        schedule: Optional[str] = None,
        max_emails_per_day: Optional[int] = None,
        owner: Optional[str] = None,
        cc: Optional[List[str]] = None,
        bcc: Optional[List[str]] = None,
    ) -> Result:
        fields = clean(
            {
                "name": name,
                "emailer_schedule_id": self._schedule(schedule),
                "max_emails_per_day": max_emails_per_day,
                "user_id": self._user(owner),
                "cc_emails": ",".join(listed(cc)),
                "bcc_emails": ",".join(listed(bcc)),
            }
        )
        if not fields:
            raise ValueError("Give at least one setting to change.")
        done = self._call(
            "PUT", f"/sequences/{seg(self._sequence(sequence))}", json=fields
        )
        return self._sequence_result(done)

    def add_to_sequence(
        self,
        sequence: str,
        contacts: Optional[List[str]] = None,
        lists: Optional[List[str]] = None,
        mailboxes: Optional[List[str]] = None,
        start_at: Optional[str] = None,
        allow_unverified_email: bool = False,
        allow_no_email: bool = False,
        allow_in_other_sequences: bool = False,
        allow_same_company: bool = False,
        allow_job_change: bool = False,
    ) -> Result:
        sequence_id = self._sequence(sequence)
        ids = self._contacts(contacts) if listed(contacts) else []
        if not ids and not listed(lists):
            raise ValueError("Give contacts or lists.")
        senders = [self._mailbox(m) for m in listed(mailboxes)] or [self._mailbox()]
        flags = {
            "sequence_unverified_email": allow_unverified_email,
            "sequence_no_email": allow_no_email,
            "sequence_active_in_other_campaigns": allow_in_other_sequences,
            "sequence_finished_in_other_campaigns": allow_in_other_sequences,
            "sequence_same_company_in_same_campaign": allow_same_company,
            "sequence_job_change": allow_job_change,
        }
        params = {
            "emailer_campaign_id": sequence_id,
            "send_email_from_email_account_id": senders[0]
            if len(senders) == 1
            else None,
            "send_email_from_email_account_id[]": senders if len(senders) > 1 else None,
            "status": "paused" if start_at else None,
            "auto_unpause_at": moment(start_at),
            **{k: True for k, v in flags.items() if v},
        }
        targets = [{"contact_ids[]": b} for b in batches(ids, _BATCH)]
        if listed(lists):
            targets.append({"label_names[]": listed(lists)})
        added: List[Dict[str, Any]] = []
        skipped: Dict[str, Any] = {}
        campaign: Dict[str, Any] = {}
        for target in targets:
            done = self._call(
                "POST",
                f"/emailer_campaigns/{seg(sequence_id)}/add_contact_ids",
                params={**params, **target},
            )
            if "error" in done:
                if not added:
                    return done
                return ok({"added": added, "note": f"Stopped: {done['error']}"})
            body = done["result"]
            campaign = body.get("emailer_campaign") or campaign
            added += [
                pick(c, "id", "name", "email") for c in body.get("contacts") or []
            ]
            reasons = body.get("skipped_contact_ids") or {}
            if isinstance(reasons, dict):
                skipped.update(reasons)
            else:
                skipped.update({str(i): "skipped" for i in reasons})
        out: Dict[str, Any] = {
            "sequence": campaign.get("name") or sequence_id,
            "added": added,
        }
        if skipped:
            out["skipped"] = skipped
        if campaign.get("active") is False:
            out["note"] = (
                "The sequence is not active, so nothing is sent until "
                "activate_apollo_sequence."
            )
        return ok(out)

    def stop_sequence_contacts(
        self, sequences: List[str], contacts: List[str], how: str = "finished"
    ) -> Result:
        ids = self._contacts(contacts)
        campaigns = [self._sequence(s) for s in listed(sequences)]
        if not campaigns:
            raise ValueError("Give at least one sequence.")
        mode = word(how, _STOP, "way")
        for batch in batches(ids, _BATCH):
            done = self._call(
                "POST",
                "/emailer_campaigns/remove_or_stop_contact_ids",
                params={
                    "emailer_campaign_ids[]": campaigns,
                    "contact_ids[]": batch,
                    "mode": mode,
                },
            )
            if "error" in done:
                return done
        return ok({"contacts": len(ids), "result": mode})

    def _sequence_switch(self, sequence: str, action: str) -> Result:
        return self._sequence_result(
            self._call(
                "POST", f"/emailer_campaigns/{seg(self._sequence(sequence))}/{action}"
            )
        )

    def activate_sequence(self, sequence: str) -> Result:
        return self._sequence_switch(sequence, "approve")

    def pause_sequence(self, sequence: str) -> Result:
        return self._sequence_switch(sequence, "abort")

    def archive_sequence(self, sequence: str) -> Result:
        return self._sequence_switch(sequence, "archive")

    def list_sequence_activity(
        self, contact: str, sequence: Optional[str] = None, limit: int = 50
    ) -> Result:
        found = self._call(
            "POST",
            "/emailer_campaigns/activity_feed",
            json=clean(
                {
                    "contact_id": self._contact(contact),
                    "sequence_id": self._sequence(sequence) if sequence else None,
                    "per_page": self._limit(limit, 50),
                }
            ),
            read=True,
        )
        if "error" in found:
            return found
        return ok({"events": compact(found["result"].get("events") or [])})

    def list_schedules(self) -> Result:
        found = self._call("GET", "/emailer_schedules")
        if "error" in found:
            return found
        return ok(
            {
                "schedules": [
                    pick(
                        s,
                        "id",
                        "name",
                        "default",
                        "time_zone",
                        "use_contacts_time_zone",
                        "schedule_hash",
                    )
                    for s in found["result"].get("emailer_schedules") or []
                ]
            }
        )

    # ── emails ───────────────────────────────────────────────────────

    def draft_email(
        self,
        contact: Optional[str] = None,
        subject: Optional[str] = None,
        body: Optional[str] = None,
        cc: Optional[List[str]] = None,
        bcc: Optional[List[str]] = None,
        reply_to_email_id: Optional[str] = None,
        track_opens: Optional[bool] = None,
    ) -> Result:
        if not contact and not reply_to_email_id:
            raise ValueError("Give a contact, or the email to reply to.")
        if not body or (not subject and not reply_to_email_id):
            raise ValueError("An email needs a subject and a body.")
        copies = [
            {"email": a, "recipient_type_cd": kind}
            for kind, addresses in (("cc", cc), ("bcc", bcc))
            for a in listed(addresses)
        ]
        made = self._call(
            "POST",
            "/emailer_messages",
            json=clean(
                {
                    "contact_id": self._contact(contact) if contact else None,
                    "subject": subject,
                    "body_html": shape.to_html(body),
                    "recipients": copies,
                    "in_response_to_emailer_message_id": reply_to_email_id,
                    "enable_tracking": track_opens,
                }
            ),
        )
        if "error" in made:
            return made
        return ok(shape.lean_email(made["result"].get("emailer_message") or {}))

    def send_email(
        self,
        contact: Optional[str] = None,
        subject: Optional[str] = None,
        body: Optional[str] = None,
        cc: Optional[List[str]] = None,
        bcc: Optional[List[str]] = None,
        reply_to_email_id: Optional[str] = None,
        track_opens: Optional[bool] = None,
        draft_id: Optional[str] = None,
    ) -> Result:
        """Send a draft, or write one and send it, and wait for the outcome."""
        if not draft_id:
            draft = self.draft_email(
                contact, subject, body, cc, bcc, reply_to_email_id, track_opens
            )
            if "error" in draft:
                return draft
            draft_id = draft["result"].get("id")
        queued = self._call(
            "POST", f"/emailer_messages/{seg(draft_id)}/send_now", json={}
        )
        if "error" in queued:
            return fail(
                f"{queued['error']} The email is saved as draft {draft_id}.",
                queued.get("details"),
            )
        deadline = time.monotonic() + _WAIT_SEND
        while True:
            state = self._call(
                "POST",
                "/emailer_messages/email_send_status",
                json={"id": draft_id},
                read=True,
            )
            if "error" in state:
                return ok({"id": draft_id, "status": "queued"})
            body_ = state["result"]
            if body_.get("status") == "failed":
                reason = body_.get("failure_reason") or body_.get("message")
                return fail(f"Apollo could not send the email: {reason}", body_)
            wait = float(body_.get("retry_after_seconds") or 5)
            settled = body_.get("status") == "completed"
            if settled or time.monotonic() + wait > deadline:
                return ok(pick(body_, "id", "status", "message", "completed_at"))
            time.sleep(wait)

    def search_emails(
        self,
        query: Optional[str] = None,
        status: Optional[List[str]] = None,
        reply: Optional[List[str]] = None,
        sequences: Optional[List[str]] = None,
        users: Optional[List[str]] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        dated = bool(start_date or end_date)
        waiting = set(listed(status)) & {"scheduled", "drafted"}
        found = self._call(
            "GET",
            "/emailer_messages/search",
            params={
                "q_keywords": query,
                "emailer_message_stats[]": listed(status),
                "emailer_message_reply_classes[]": listed(reply),
                "emailer_campaign_ids[]": [
                    self._sequence(s) for s in listed(sequences)
                ],
                "user_ids[]": [self._user(u) for u in listed(users)],
                "emailer_message_date_range_mode": None
                if not dated
                else "due_at"
                if waiting
                else "completed_at",
                "emailer_message_date_range[min]": start_date,
                "emailer_message_date_range[max]": end_date,
                "page": page,
                "per_page": limit,
            },
        )
        return self._page(
            found, "emailer_messages", shape.lean_email, page, limit, name="emails"
        )

    def get_emails(self, email_ids: List[str]) -> Result:
        ids = listed(email_ids)
        if not ids:
            raise ValueError("Give at least one email id.")
        rows: List[Dict[str, Any]] = []
        for batch in batches(ids, 10):
            found = self._call(
                "POST",
                "/emailer_messages/get_content",
                json={"ids": batch, "body_format": "plain"},
                read=True,
            )
            if "error" in found:
                return found
            rows += [
                shape.lean_email(m, body=True)
                for m in found["result"].get("emailer_messages") or []
            ]
        return ok({"emails": rows})

    def get_email_activity(self, email_id: str) -> Result:
        found = self._call("GET", f"/emailer_messages/{seg(email_id)}/activities")
        if "error" in found:
            return found
        body = found["result"]
        message = body.get("emailer_message") or {}
        if not message:
            message = next(
                (
                    a["emailer_message"]
                    for a in listed(body.get("activities"))
                    if a.get("emailer_message")
                ),
                {},
            )
        return ok(
            compact(
                {
                    **shape.lean_email(message),
                    "opens": message.get("num_opens"),
                    "clicks": message.get("num_clicks"),
                    "events": [
                        pick(e, "type", "created_at", "occurred_at", "url", "location")
                        for e in listed(message.get("emailer_message_events"))
                    ],
                }
            )
        )

    def list_mailboxes(self) -> Result:
        found = self._call("GET", "/email_accounts")
        if "error" in found:
            return found
        return ok(
            {
                "mailboxes": [
                    pick(
                        m,
                        "id",
                        "email",
                        "aliases",
                        "type",
                        "active",
                        "default",
                        "user_id",
                        "last_synced_at",
                    )
                    for m in found["result"].get("email_accounts") or []
                ]
            }
        )

    # ── tasks ────────────────────────────────────────────────────────

    def search_tasks(self, sort: str = "due", limit: int = 25, page: int = 1) -> Result:
        limit = self._limit(limit)
        found = self._call(
            "POST",
            "/tasks/search",
            params={
                "sort_by_field": word(
                    sort, {"due": "task_due_at", "priority": "task_priority"}, "sort"
                ),
                "page": page,
                "per_page": limit,
            },
            read=True,
        )
        return self._page(found, "tasks", shape.lean_task, page, limit)

    def create_tasks(
        self,
        contacts: List[str],
        type: str,
        due: str,
        note: Optional[str] = None,
        title: Optional[str] = None,
        priority: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> Result:
        ids = self._contacts(contacts)
        common = clean(
            {
                "user_id": self._user(owner) or self._load().user_id,
                "type": word(type, shape.TASK_TYPES, "task type"),
                "status": "scheduled",
                "due_at": moment(due),
                "note": note,
                "priority": priority,
            }
        )
        if len(ids) == 1:
            made = self._call(
                "POST",
                "/tasks",
                json={"contact_id": ids[0], **common, **clean({"title": title})},
            )
            if "error" in made:
                return made
            return ok({"tasks": [shape.lean_task(made["result"].get("task") or {})]})
        if title:  # bulk creation has no title field
            common["note"] = f"{title}\n{note}" if note else title
        rows: List[Dict[str, Any]] = []
        for batch in batches(ids, _BATCH):
            made = self._call(
                "POST", "/tasks/bulk_create", json={"contact_ids": batch, **common}
            )
            if "error" in made:
                return made
            rows += [shape.lean_task(t) for t in made["result"].get("tasks") or []]
        return ok({"tasks": rows})

    def _task(self, result: Result) -> Result:
        if "error" in result:
            return result
        return ok(shape.lean_task(result["result"].get("task") or {}))

    def get_task(self, task_id: str) -> Result:
        return self._task(self._call("GET", f"/tasks/{seg(task_id)}"))

    def update_task(
        self,
        task_id: str,
        due: Optional[str] = None,
        note: Optional[str] = None,
        title: Optional[str] = None,
        priority: Optional[str] = None,
        type: Optional[str] = None,
        owner: Optional[str] = None,
    ) -> Result:
        fields = clean(
            {
                "due_at": moment(due),
                "note": note,
                "title": title,
                "priority": priority,
                "type": word(type, shape.TASK_TYPES, "task type") if type else None,
                "user_id": self._user(owner),
            }
        )
        if not fields:
            raise ValueError("Give at least one field to change.")
        return self._task(self._call("PATCH", f"/tasks/{seg(task_id)}", json=fields))

    def complete_task(
        self, task_id: str, note: Optional[str] = None, skip: bool = False
    ) -> Result:
        return self._task(
            self._call(
                "POST",
                f"/tasks/{seg(task_id)}/{'skip' if skip else 'complete'}",
                json=clean({"note": note}),
            )
        )

    # ── calls and meetings ───────────────────────────────────────────

    def search_calls(
        self,
        query: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        direction: Optional[str] = None,
        min_seconds: Optional[int] = None,
        users: Optional[List[str]] = None,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        if direction and direction not in ("incoming", "outgoing"):
            raise ValueError("direction is incoming or outgoing.")
        found = self._call(
            "GET",
            "/phone_calls/search",
            params={
                "q_keywords": query,
                "date_range[min]": start_date,
                "date_range[max]": end_date,
                "inbound": direction,
                "duration[min]": min_seconds,
                "user_ids[]": [self._user(u) for u in listed(users)],
                "page": str(page),
                "per_page": str(limit),
            },
        )
        return self._page(
            found, "phone_calls", shape.lean_call, page, limit, name="calls"
        )

    def _call_fields(
        self,
        status: Optional[str],
        start_time: Optional[str],
        seconds: Optional[int],
        note: Optional[str],
    ) -> Dict[str, Any]:
        start = moment(start_time)
        end = None
        if start and seconds is not None:
            begun = datetime.fromisoformat(start.replace("Z", "+00:00"))
            end = (begun + timedelta(seconds=int(seconds))).isoformat()
        return {
            "status": word(status, _CALL_STATUS, "status") if status else None,
            "start_time": start,
            "end_time": end,
            "duration": None if seconds is None else int(seconds),
            "note": note,
        }

    def log_call(
        self,
        contact: str,
        start_time: str,
        status: str = "completed",
        seconds: Optional[int] = None,
        note: Optional[str] = None,
        to_number: Optional[str] = None,
        from_number: Optional[str] = None,
        caller: Optional[str] = None,
    ) -> Result:
        made = self._call(
            "POST",
            "/phone_calls",
            params={
                "logged": True,
                "contact_id": self._contact(contact),
                "user_id[]": [self._user(caller) or self._load().user_id],
                "to_number": to_number,
                "from_number": from_number,
                **self._call_fields(status, start_time, seconds, note),
            },
        )
        if "error" in made:
            return made
        return ok(shape.lean_call(made["result"].get("phone_call") or {}))

    def update_call(
        self,
        call_id: str,
        note: Optional[str] = None,
        status: Optional[str] = None,
        start_time: Optional[str] = None,
        seconds: Optional[int] = None,
    ) -> Result:
        fields = clean(self._call_fields(status, start_time, seconds, note))
        if not fields:
            raise ValueError("Give at least one field to change.")
        done = self._call("PUT", f"/phone_calls/{seg(call_id)}", params=fields)
        if "error" in done:
            return done
        return ok(shape.lean_call(done["result"].get("phone_call") or {}))

    def search_conversations(
        self,
        contact: Optional[str] = None,
        saved_account: Optional[str] = None,
        kind: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: int = 25,
        page: int = 1,
    ) -> Result:
        limit = self._limit(limit)
        kinds = {"meeting": "video_conference", "call": "phone_call"}
        found = self._call(
            "POST",
            "/conversations/search",
            json=clean(
                {
                    "contact_ids": [self._contact(contact)] if contact else None,
                    "account_id": self._account(saved_account),
                    "conversation_type": word(kind, kinds, "kind") if kind else None,
                    "date_range": clean({"start": start_date, "end": end_date}) or None,
                    "page": page,
                    "num_fetch_result": limit,
                }
            ),
            read=True,
        )
        return self._page(found, "conversations", shape.lean_conversation, page, limit)

    def get_conversation(
        self, conversation_id: str, with_transcript: bool = True
    ) -> Result:
        found = self._call("GET", f"/conversations/{seg(conversation_id)}")
        if "error" in found:
            return found
        talk = found["result"]
        out = {
            **shape.lean_conversation(talk),
            "summary": talk.get("call_summary"),
            "recording_url": (talk.get("video_recording") or {}).get("url"),
        }
        if with_transcript:
            out["transcript"] = shape.transcript(talk.get("transcript"))
        return ok(compact(out))

    # ── account ──────────────────────────────────────────────────────

    def get_usage(self, rate_limits: bool = False) -> Result:
        """Credits of the user, or of the whole team with a master key."""
        me = self._call(
            "GET", "/users/api_profile", params={"include_credit_usage": True}
        )
        if "error" in me:
            return me
        profile = me["result"]
        out: Dict[str, Any] = {
            "user": profile.get("email"),
            "credits_left": profile.get("num_credits_remaining"),
            "credits_used": profile.get("total_unified_credits_used"),
        }
        team = self._call("POST", "/usage_stats/credit_usage_stats", read=True)
        if "error" not in team:
            stats = team["result"].get("credit_usage_stats") or {}
            out["team_credits"] = {
                k: {
                    "limit": v.get("limit"),
                    "used": v.get("consumed"),
                    "left": v.get("left_over"),
                }
                for k, v in stats.items()
                if isinstance(v, dict) and v.get("limit")
            }
            out["period"] = team["result"].get("current_credit_cycle")
        if rate_limits:
            limits = self._call("POST", "/usage_stats/api_usage_stats", read=True)
            if "error" in limits:
                return limits
            out["rate_limits"] = {
                "/".join(jsonlib.loads(k)) if k.startswith("[") else k: v
                for k, v in limits["result"].items()
                if any((w or {}).get("consumed") for w in v.values())
            }
        return ok(compact(out))

    def list_users(self) -> Result:
        self._known.pop("users", None)
        return ok(
            {
                "users": [
                    pick(u, "id", "name", "email", "title") for u in self._user_rows()
                ]
            }
        )

    def list_fields(
        self, kind: Optional[str] = None, include_system: bool = False
    ) -> Result:
        if kind and kind not in _MODALITY:
            raise ValueError("kind is contact, account or deal.")
        found = self._call(
            "GET",
            "/fields",
            params={"source": None if include_system else "custom"},
        )
        if "error" in found:
            return found
        return ok(
            {
                "fields": [
                    compact(
                        {
                            "id": f.get("id"),
                            "label": f.get("label"),
                            "kind": f.get("modality"),
                            "type": f.get("type"),
                            "choices": [
                                c.get("name")
                                for c in listed(
                                    (f.get("meta") or {}).get("picklist_values")
                                )
                            ],
                        }
                    )
                    for f in found["result"].get("fields") or []
                    if not kind or f.get("modality") == _MODALITY[kind]
                ]
            }
        )

    def create_field(self, label: str, kind: str, type: str = "string") -> Result:
        if kind not in _MODALITY:
            raise ValueError("kind is contact, account or deal.")
        types = ("string", "textarea", "number", "date", "datetime", "boolean")
        if type not in types:
            raise ValueError(f"type is one of: {', '.join(types)}.")
        self._known.pop("fields", None)
        made = self._call(
            "POST",
            "/fields",
            json={"label": label, "modality": _MODALITY[kind], "type": type},
        )
        if "error" in made:
            return made
        return ok(compact(made["result"]))

    def run_report(
        self,
        metrics: List[str],
        by: Optional[str] = None,
        split_by: Optional[str] = None,
        period: str = "last_30_days",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        users: Optional[List[str]] = None,
        sequences: Optional[List[str]] = None,
        sort_by: Optional[str] = None,
        limit: int = 50,
    ) -> Result:
        wanted = [shape.report_metric(m) for m in listed(metrics)]
        if not wanted:
            raise ValueError("Give at least one metric.")

        def dimension(name: Optional[str]) -> List[Dict[str, Any]]:
            if not name:
                return []
            text = str(name).strip()
            return [
                {
                    "name": shape.DIMENSIONS.get(text.lower(), text),
                    "limit": self._limit(limit, 1000),
                }
            ]

        rows, columns = dimension(by), dimension(split_by)
        filters: Dict[str, Any] = clean(
            {
                "smart_user_id": [self._user(u) for u in listed(users)],
                "emailer_campaign_ids": [self._sequence(s) for s in listed(sequences)],
            }
        )
        if start_date or end_date:
            period = "custom_range"
            filters["smart_datetime_range"] = {
                "min": start_date or "2015-01-01",
                "max": end_date or time.strftime("%Y-%m-%d", time.gmtime()),
            }
        dated = bool(rows) and rows[0]["name"].startswith("smart_datetime")
        order = sort_by or (listed(metrics)[0] if rows and not dated else None)
        found = self._call(
            "POST",
            "/reports/sync_report",
            json={
                "metrics": wanted,
                "group_by": rows,
                "pivot_group_by": columns,
                "sorts": [{"metric": shape.report_metric(order), "asc": False}]
                if order
                else [],
                "filters": filters,
                "group_by_totals_selected": bool(rows),
                "pivot_group_by_totals_selected": False,
                "date_ranges": [{"modality": period}],
            },
            read=True,
        )
        if "error" in found:
            return found
        body = found["result"]
        answer = body.get("response") or {}
        out: Dict[str, Any] = {
            "period": period,
            "rows": shape.report_rows(answer.get("table_response")),
        }
        totals = shape.report_rows(answer.get("group_by_total_response"))
        if totals:
            out["total"] = totals[0] if len(totals) == 1 else totals
        if body.get("incompatible_filters"):
            out["ignored_filters"] = body["incompatible_filters"]
        return ok(out)
