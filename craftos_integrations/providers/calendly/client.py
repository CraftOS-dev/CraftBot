"""Calendly client: meetings, booking links, availability, contacts, recaps.

One account = one Calendly user. Calendly names everything by an address
(``https://api.calendly.com/event_types/ABC``); callers may use a name, a
booking link or the last part of that address. Times come and go in the
user's own time zone.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Any, Dict, List, Optional

import httpx

from ... import IntegrationSpec, register_client
from ...helpers import Result
from .._mcp import McpTools
from .._rest import RestClient, RestCredential, SignIn, clean, compact, ok, seg, within
from ._hosted import HOSTED, lay_out, tool_for

BASE = "https://api.calendly.com"
DAYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]
PLACES = {
    "google_meet": "google_conference",
    "zoom": "zoom_conference",
    "teams": "microsoft_teams_conference",
    "webex": "webex_conference",
    "gotomeeting": "gotomeeting_conference",
    "in_person": "physical",
    "phone_invitee_calls": "inbound_call",
    "phone_host_calls": "outbound_call",
    "ask_invitee": "ask_invitee",
    "custom": "custom",
}


@dataclass
class CalendlyCredential(RestCredential):
    user_uri: str = ""
    organization: str = ""
    timezone: str = ""
    booking_page: str = ""


CALENDLY = IntegrationSpec(
    name="calendly",
    platform_id="calendly",
    cred_class=CalendlyCredential,
    cred_file="calendly.json",
)
SIGN_IN = SignIn(
    authorize_url="https://calendly.com/oauth/authorize",
    token_url="https://calendly.com/oauth/token",
    scopes=(
        "mcp:scheduling:read",
        "mcp:scheduling:write",
        "mcp:contacts:read",
        "mcp:contacts:write",
        "mcp:notetaker:read",
    ),
    register_url="https://calendly.com/oauth/register",
    registration_file="calendly_app.json",
    resource=HOSTED,
)


# ── values ──────────────────────────────────────────────────────────────


def zone_of(name: str) -> Optional[tzinfo]:
    """A time zone by its name; None (this computer's) when it is unknown."""
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name) if name else None
    except Exception:  # Windows may lack the time zone data
        return None


def rules_of(hours: Dict[str, Any]) -> List[Dict[str, Any]]:
    """``{"monday": ["09:00-17:00"], "2027-01-15": []}`` as Calendly's rules.
    A day without hours is not available."""
    rules = []
    for day, spans in hours.items():
        key = str(day).strip().lower()
        full = next((d for d in DAYS if len(key) >= 3 and d.startswith(key)), None)
        dated = re.fullmatch(r"\d{4}-\d{2}-\d{2}", key)
        if not full and not dated:
            raise ValueError(f"'{day}' is no weekday or date (2027-01-15).")
        intervals = []
        for span in [spans] if isinstance(spans, str) else spans or []:
            found = re.fullmatch(
                r"\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*", str(span)
            )
            if not found:
                raise ValueError(f"'{span}' is no time span. Use 09:00-17:00.")
            begin, end = (t.zfill(5) for t in found.groups())
            intervals.append({"from": begin, "to": end})
        rule = (
            {"type": "date", "date": key} if dated else {"type": "wday", "wday": full}
        )
        rules.append({**rule, "intervals": intervals})
    if not rules:
        raise ValueError("Give the hours of at least one day.")
    return rules


def hours_of(rules: Any) -> Dict[str, List[str]]:
    return {
        str(r.get("wday") or r.get("date")): [
            f"{i.get('from')}-{i.get('to')}" for i in r.get("intervals") or []
        ]
        for r in rules or []
    }


def places_of(places: Optional[List[Any]]) -> Optional[List[Dict[str, Any]]]:
    """``["google_meet", {"kind": "in_person", "location": "..."}]``."""
    if not places:
        return None
    out = []
    for place in places:
        row = dict(place) if isinstance(place, dict) else {"kind": place}
        kind = str(row.get("kind") or "")
        row["kind"] = PLACES.get(kind, kind)
        if row["kind"] not in PLACES.values():
            raise ValueError(f"'{kind}' is no place. There are: {', '.join(PLACES)}.")
        out.append(row)
    return out


def tail(uri: Any) -> str:
    return str(uri or "").rstrip("/").rsplit("/", 1)[-1]


@register_client
class CalendlyClient(RestClient):
    spec = CALENDLY
    PLATFORM_ID = CALENDLY.platform_id
    SERVICE = "Calendly"
    BASE = BASE
    CREDENTIAL = CalendlyCredential
    SIGN_IN = SIGN_IN
    LONGEST_PAUSE = 60.0  # the limit is per minute
    HINTS = {
        403: "The user's role or Calendly plan does not allow it.",
        404: "Check the id.",
    }

    def __init__(self) -> None:
        super().__init__()
        self._hosted = McpTools(self, HOSTED)

    # ── transport ────────────────────────────────────────────────────

    def _api(
        self,
        method: str,
        path: str,
        json: Optional[Dict[str, Any]] = None,
        **params: Any,
    ) -> Dict[str, Any]:
        """One API call, by the way the account connected."""
        query = clean(params)
        if self._load().kind != "oauth":
            return self._call(method, path, params=query, json=json)
        found = tool_for(method, path)
        if found is None:
            raise ValueError(
                "Calendly allows this only with an access token. Connect Calendly in "
                "Settings with a personal access token to use it."
            )
        tool, ids = found
        schema = (self._hosted.known().get(tool) or {}).get("inputSchema") or {}
        answer = self._hosted.call(
            tool, lay_out(schema, ids, query, json), safe=method == "GET"
        )
        return answer if isinstance(answer, dict) else {"text": answer}

    def _pause(self, response: httpx.Response, attempt: int) -> float:
        """``x-ratelimit-reset`` is a number of seconds here."""
        reset = response.headers.get("x-ratelimit-reset") or ""
        if "retry-after" not in response.headers and reset.isdigit():
            return max(float(reset), 1.0)
        return super()._pause(response, attempt)

    def _one(self, path: str, **params: Any) -> Dict[str, Any]:
        body = self._api("GET", path, **params)
        return body.get("resource") or body

    def _list(self, path: str, limit: int, page: Optional[str], **params: Any):
        """One page of rows, and what gives the next one."""
        body = self._api("GET", path, count=within(limit), page_token=page, **params)
        more = (body.get("pagination") or {}).get("next_page_token")
        return body.get("collection") or [], more

    # ── who, when, which ─────────────────────────────────────────────

    def _me(self) -> str:
        cred = self._load()
        if not cred.user_uri:
            me = self._one("/users/me")
            cred.user_uri = me["uri"]
            cred.organization = me.get("current_organization") or ""
            cred.timezone = me.get("timezone") or ""
        return cred.user_uri

    def _org(self) -> str:
        self._me()
        return self._load().organization

    def _utc(self, value: Any, end: bool = False) -> str:
        """A day or time of the user as UTC. ``end``: a day means its end."""
        given = str(value).strip()
        try:
            moment = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", given))
        except ValueError:
            raise ValueError(
                f"'{given}' is not a date. Use 2027-01-15 or 2027-01-15T14:00."
            ) from None
        if end and len(given) <= 10:
            moment += timedelta(days=1)
        if moment.tzinfo is None:
            zone = zone_of(self._load().timezone)
            moment = moment.replace(tzinfo=zone) if zone else moment.astimezone()
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _local(self, value: Any) -> Optional[str]:
        """A time from Calendly in the user's time zone."""
        if not value:
            return None
        try:
            moment = datetime.fromisoformat(re.sub(r"[zZ]$", "+00:00", str(value)))
        except ValueError:
            return str(value)
        return moment.astimezone(zone_of(self._load().timezone)).isoformat(
            timespec="minutes"
        )

    @staticmethod
    def _uri(kind: str, value: Any) -> str:
        """The address of a thing from its address or its id."""
        given = str(value or "").strip()
        if not given:
            raise ValueError("Say which one: its id.")
        return given if given.startswith(BASE) else f"{BASE}/{kind}/{seg(given)}"

    def _event_type(self, value: Any) -> str:
        """The address of an event type from its name, booking link or id."""
        given = str(value or "").strip()
        if given.startswith(BASE):
            return given
        rows, _more = self._list("/event_types", 100, None, user=self._me())
        low = given.lower().rstrip("/")
        slug = low.rsplit("/", 1)[-1] if "calendly.com/" in low else low
        for test in (
            lambda r: str(r.get("scheduling_url")).lower().rstrip("/") == low,
            lambda r: tail(r.get("uri")).lower() == low,
            lambda r: str(r.get("name")).lower() == low,
            lambda r: str(r.get("slug")).lower() == slug,
        ):
            fit = [r for r in rows if test(r)]
            if len(fit) == 1:
                return fit[0]["uri"]
        seen = ", ".join(f"{r.get('name')} (id {tail(r.get('uri'))})" for r in rows)
        raise ValueError(f"There is no event type '{given}'. There are: {seen}.")

    def get_account(self) -> Result:
        me = self._one("/users/me")
        places = self._api("GET", "/locations", user=me["uri"]).get("collection") or []
        return ok(
            compact(
                {
                    "id": tail(me.get("uri")),
                    "name": me.get("name"),
                    "email": me.get("email"),
                    "booking_page": me.get("scheduling_url"),
                    "timezone": me.get("timezone"),
                    "connected_places": [
                        p.get("kind") for p in places if p.get("connected") is not False
                    ],
                }
            )
        )

    # ── meetings ─────────────────────────────────────────────────────

    def _lean_meeting(self, row: Dict[str, Any]) -> Dict[str, Any]:
        place = row.get("location") or {}
        gone = row.get("cancellation") or {}
        return compact(
            {
                "id": tail(row.get("uri")),
                "name": row.get("name"),
                "status": row.get("status"),
                "start": self._local(row.get("start_time")),
                "end": self._local(row.get("end_time")),
                "place": place.get("join_url") or place.get("location"),
                "place_kind": place.get("type"),
                "hosts": [
                    m.get("user_name") or m.get("user_email")
                    for m in row.get("event_memberships") or []
                ],
                "guests": [g.get("email") for g in row.get("event_guests") or []],
                "invitees": (row.get("invitees_counter") or {}).get("active"),
                "canceled_by": gone.get("canceled_by"),
                "cancel_reason": gone.get("reason"),
                "notes": row.get("meeting_notes_plain"),
            }
        )

    def _lean_invitee(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "id": tail(row.get("uri")),
                "invitee_uri": row.get("uri"),
                "name": row.get("name"),
                "email": row.get("email"),
                "status": row.get("status"),
                "timezone": row.get("timezone"),
                "answers": {
                    q.get("question"): q.get("answer")
                    for q in row.get("questions_and_answers") or []
                },
                "no_show_id": tail((row.get("no_show") or {}).get("uri")) or None,
                "paid": (row.get("payment") or {}).get("amount"),
                "reschedule_link": row.get("reschedule_url"),
                "cancel_link": row.get("cancel_url"),
            }
        )

    def list_meetings(
        self,
        start: Optional[str] = None,
        end: Optional[str] = None,
        status: str = "active",
        invitee_email: Optional[str] = None,
        everyone: bool = False,
        newest_first: bool = False,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        """From now on, unless ``start`` or ``end`` says otherwise."""
        since = self._utc(start) if start else None
        if not start and not end:
            since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        mine = {"organization": self._org()} if everyone else {"user": self._me()}
        rows, more = self._list(
            "/scheduled_events",
            limit,
            page,
            min_start_time=since,
            max_start_time=self._utc(end, end=True) if end else None,
            status=None if status == "all" else status,
            invitee_email=invitee_email,
            sort=f"start_time:{'desc' if newest_first else 'asc'}",
            **mine,
        )
        found = [self._lean_meeting(r) for r in rows]
        return ok(clean({"meetings": found, "next": more}))

    def get_meeting(self, meeting: str) -> Result:
        found = seg(tail(meeting))
        row = self._one(f"/scheduled_events/{found}")
        people, _more = self._list(f"/scheduled_events/{found}/invitees", 100, None)
        out = {**self._lean_meeting(row), "event_type": tail(row.get("event_type"))}
        out["invitees"] = [self._lean_invitee(p) for p in people]
        return ok(out)

    def book_meeting(
        self,
        event_type: str,
        start: str,
        name: str,
        email: str,
        timezone: Optional[str] = None,
        place: Optional[Dict[str, Any]] = None,
        answers: Optional[Dict[str, str]] = None,
        guests: Optional[List[str]] = None,
        phone: Optional[str] = None,
    ) -> Result:
        """Book for an invitee. Calendly sends both sides the invitation."""
        target = self._event_type(event_type)
        body: Dict[str, Any] = {
            "event_type": target,
            "start_time": self._utc(start),
            "invitee": clean(
                {
                    "name": name,
                    "email": email,
                    "timezone": timezone or self._load().timezone or "UTC",
                    "text_reminder_number": phone,
                }
            ),
            "location": (places_of([place] if place else None) or [None])[0],
            "event_guests": guests or None,
        }
        if answers:
            asked = self._one(f"/event_types/{seg(tail(target))}").get(
                "custom_questions"
            )
            known = {str(q.get("name")).lower(): q for q in asked or []}
            rows = []
            for question, answer in answers.items():
                match = known.get(str(question).strip().lower())
                if match is None:
                    seen = "; ".join(q["name"] for q in known.values()) or "none"
                    raise ValueError(f"It does not ask '{question}'. It asks: {seen}.")
                row = {"question": match["name"], "answer": str(answer)}
                rows.append({**row, "position": match.get("position", 0)})
            body["questions_and_answers"] = rows
        done = self._api("POST", "/invitees", json=clean(body))
        made = done.get("resource") or done
        out = self._lean_invitee(made)
        out["meeting_id"] = tail(made.get("event"))
        return ok(compact(out))

    def cancel_meeting(self, meeting: str, reason: Optional[str] = None) -> Result:
        found = tail(meeting)
        self._api(
            "POST",
            f"/scheduled_events/{seg(found)}/cancellation",
            json=clean({"reason": reason}),
        )
        return ok({"canceled": found, "note": "Calendly told the invitees."})

    def set_no_show(self, invitee_uri: str, no_show: bool = True) -> Result:
        """``invitee_uri`` from the meeting; to undo, its ``no_show_id``."""
        if no_show:
            done = self._api("POST", "/invitee_no_shows", json={"invitee": invitee_uri})
            made = done.get("resource") or done
            return ok({"no_show_id": tail(made.get("uri")), "no_show": True})
        self._api("DELETE", f"/invitee_no_shows/{seg(tail(invitee_uri))}")
        return ok({"no_show": False})

    # ── event types ──────────────────────────────────────────────────

    @staticmethod
    def _lean_type(row: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "id": tail(row.get("uri")),
                "name": row.get("name"),
                "active": row.get("active"),
                "minutes": row.get("duration"),
                "minute_options": row.get("duration_options"),
                "link": row.get("scheduling_url"),
                "owner": (row.get("profile") or {}).get("name"),
                "places": [p.get("kind") for p in row.get("locations") or []],
                "description": row.get("description_plain"),
            }
        )

    def list_event_types(
        self,
        active_only: bool = True,
        everyone: bool = False,
        limit: int = 50,
        page: Optional[str] = None,
    ) -> Result:
        mine = {"organization": self._org()} if everyone else {"user": self._me()}
        rows, more = self._list(
            "/event_types", limit, page, active=active_only or None, **mine
        )
        found = [self._lean_type(r) for r in rows]
        return ok(clean({"event_types": found, "next": more}))

    def get_event_type(self, event_type: str) -> Result:
        row = self._one(f"/event_types/{seg(tail(self._event_type(event_type)))}")
        more = {
            "questions": [
                compact(
                    {
                        "question": q.get("name"),
                        "type": q.get("type"),
                        "required": q.get("required") or None,
                        "choices": q.get("answer_choices"),
                    }
                )
                for q in row.get("custom_questions") or []
                if q.get("enabled")
            ],
            "before_buffer": row.get("before_buffer") or None,
            "after_buffer": row.get("after_buffer") or None,
            "days_ahead": row.get("max_booking_time"),
            "color": row.get("color"),
        }
        return ok({**self._lean_type(row), **compact(more)})

    def _type_body(self, given: Dict[str, Any]) -> Dict[str, Any]:
        return clean(
            {
                "name": given.get("name"),
                "duration": given.get("minutes"),
                "duration_options": given.get("minute_options"),
                "description": given.get("description"),
                "locations": places_of(given.get("places")),
                "before_buffer": given.get("before_buffer"),
                "after_buffer": given.get("after_buffer"),
                "color": given.get("color"),
                "active": given.get("active"),
            }
        )

    def create_event_type(
        self,
        name: str,
        minutes: int = 30,
        minute_options: Optional[List[int]] = None,
        description: Optional[str] = None,
        places: Optional[List[Any]] = None,
        before_buffer: Optional[int] = None,
        after_buffer: Optional[int] = None,
        color: Optional[str] = None,
        active: bool = True,
    ) -> Result:
        body = {**self._type_body(dict(locals())), "owner": self._me()}
        done = self._api("POST", "/event_types", json=body)
        return ok(self._lean_type(done.get("resource") or done))

    def update_event_type(
        self,
        event_type: str,
        name: Optional[str] = None,
        minutes: Optional[int] = None,
        minute_options: Optional[List[int]] = None,
        description: Optional[str] = None,
        places: Optional[List[Any]] = None,
        before_buffer: Optional[int] = None,
        after_buffer: Optional[int] = None,
        color: Optional[str] = None,
        active: Optional[bool] = None,
    ) -> Result:
        body = self._type_body(dict(locals()))
        if not body:
            raise ValueError("Give at least one thing to change.")
        found = seg(tail(self._event_type(event_type)))
        done = self._api("PATCH", f"/event_types/{found}", json=body)
        return ok(self._lean_type(done.get("resource") or done))

    def list_free_times(
        self, event_type: str, start: Optional[str] = None, end: Optional[str] = None
    ) -> Result:
        """Times people can book, for up to 31 days. Calendly answers for a
        week at a time and refuses a start in the past."""
        target = self._event_type(event_type)
        form = "%Y-%m-%dT%H:%M:%SZ"
        soon = datetime.now(timezone.utc) + timedelta(minutes=1)

        def moment(value: str) -> datetime:
            return datetime.strptime(value, form).replace(tzinfo=timezone.utc)

        begin = max(moment(self._utc(start)), soon) if start else soon
        stop = moment(self._utc(end, end=True)) if end else begin + timedelta(days=7)
        if stop <= begin:
            raise ValueError("The end must be after the start and in the future.")
        stop = min(stop, begin + timedelta(days=31))
        times: List[Any] = []
        while begin < stop:
            step = min(begin + timedelta(days=7), stop)
            body = self._api(
                "GET",
                "/event_type_available_times",
                event_type=target,
                start_time=begin.strftime(form),
                end_time=step.strftime(form),
            )
            times += body.get("collection") or []
            begin = step
        return ok(
            {
                "free_times": [
                    self._local(t.get("start_time"))
                    for t in times
                    if t.get("status") in (None, "available")
                ],
                "until": self._local(stop.strftime(form)),
            }
        )

    def create_one_off(
        self,
        name: str,
        minutes: int,
        start_date: str,
        end_date: str,
        place: Optional[Any] = None,
    ) -> Result:
        """A meeting type for one occasion, outside the usual list."""
        body = {
            "name": name,
            "host": self._me(),
            "duration": minutes,
            "timezone": self._load().timezone,
            "date_setting": {
                "type": "date_range",
                "start_date": start_date,
                "end_date": end_date,
            },
            "location": (places_of([place] if place else None) or [None])[0],
        }
        done = self._api("POST", "/one_off_event_types", json=clean(body))
        return ok(self._lean_type(done.get("resource") or done))

    def get_notifications(self, event_type: str) -> Result:
        body = self._api(
            "GET",
            "/event_type_notification_settings",
            event_type=self._event_type(event_type),
        )
        return ok((body.get("collection") or [{}])[0])

    def update_notifications(self, event_type: str, settings: Dict[str, Any]) -> Result:
        if not settings:
            raise ValueError("Give at least one thing to change.")
        done = self._api(
            "PATCH",
            "/event_type_notification_settings",
            json=settings,
            event_type=self._event_type(event_type),
        )
        return ok(done.get("resource") or done)

    # ── links for one booking ────────────────────────────────────────

    def create_single_link(self, event_type: str) -> Result:
        """A link that works for one booking."""
        done = self._api(
            "POST",
            "/scheduling_links",
            json={
                "max_event_count": 1,
                "owner": self._event_type(event_type),
                "owner_type": "EventType",
            },
        )
        return ok({"link": (done.get("resource") or done).get("booking_url")})

    @staticmethod
    def _lean_share(row: Dict[str, Any]) -> Dict[str, Any]:
        own = row.get("share_override") or {}
        links = row.get("scheduling_links") or [{}]
        return compact(
            {
                "id": tail(row.get("uri")),
                "link": links[0].get("booking_url"),
                "status": row.get("status"),
                "name": own.get("name"),
                "minutes": own.get("duration"),
                "start_date": own.get("start_date"),
                "end_date": own.get("end_date"),
                "hours": hours_of((own.get("availability_rule") or {}).get("rules")),
            }
        )

    def _share_body(self, given: Dict[str, Any]) -> Dict[str, Any]:
        start, end = given.get("start_date"), given.get("end_date")
        if bool(start) != bool(end):
            raise ValueError("Give start_date and end_date together.")
        body = {
            "name": given.get("name"),
            "duration": given.get("minutes"),
            "period_type": "fixed" if start else None,
            "start_date": start,
            "end_date": end,
            "location_configurations": places_of(given.get("places")),
        }
        for n, place in enumerate(body["location_configurations"] or []):
            place.setdefault("position", n)
        if given.get("hours"):
            body["availability_rule"] = {
                "rules": rules_of(given["hours"]),
                "timezone": self._load().timezone or "UTC",
            }
        return clean(body)

    def create_custom_link(
        self,
        event_type: str,
        name: Optional[str] = None,
        minutes: Optional[int] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        hours: Optional[Dict[str, Any]] = None,
        places: Optional[List[Any]] = None,
    ) -> Result:
        """A single-use link with its own name, length, days or hours. The
        event type itself does not change."""
        body = self._share_body(dict(locals()))
        body["event_type"] = self._event_type(event_type)
        done = self._api("POST", "/shares", json=body)
        return ok(self._lean_share(done.get("resource") or done))

    def list_custom_links(
        self,
        event_type: Optional[str] = None,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        rows, more = self._list(
            "/shares",
            limit,
            page,
            user=self._me(),
            event_type=self._event_type(event_type) if event_type else None,
        )
        return ok(clean({"links": [self._lean_share(r) for r in rows], "next": more}))

    def update_custom_link(
        self,
        link_id: str,
        name: Optional[str] = None,
        minutes: Optional[int] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        hours: Optional[Dict[str, Any]] = None,
        places: Optional[List[Any]] = None,
    ) -> Result:
        body = self._share_body(dict(locals()))
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._api("PATCH", f"/shares/{seg(tail(link_id))}", json=body)
        return ok(self._lean_share(done.get("resource") or done))

    def delete_custom_link(self, link_id: str) -> Result:
        self._api("DELETE", f"/shares/{seg(tail(link_id))}")
        return ok({"deleted": tail(link_id)})

    # ── availability ─────────────────────────────────────────────────

    def _schedules(self) -> List[Dict[str, Any]]:
        body = self._api("GET", "/user_availability_schedules", user=self._me())
        return body.get("collection") or []

    @staticmethod
    def _lean_schedule(row: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "id": tail(row.get("uri")),
                "name": row.get("name"),
                "default": row.get("default") or None,
                "timezone": row.get("timezone"),
                "hours": hours_of(row.get("rules")),
            }
        )

    def list_schedules(self) -> Result:
        return ok({"schedules": [self._lean_schedule(s) for s in self._schedules()]})

    def _schedule(self, schedule: str) -> Dict[str, Any]:
        rows = self._schedules()
        low = str(schedule).strip().lower()
        for row in rows:
            if low in (str(row.get("name")).lower(), tail(row.get("uri")).lower()):
                return row
        seen = ", ".join(str(r.get("name")) for r in rows)
        raise ValueError(f"There is no schedule '{schedule}'. There are: {seen}.")

    def create_schedule(
        self, name: str, hours: Dict[str, Any], timezone: Optional[str] = None
    ) -> Result:
        self._me()
        body = {
            "name": name,
            "timezone": timezone or self._load().timezone or "UTC",
            "rules": rules_of(hours),
        }
        done = self._api("POST", "/user_availability_schedules", json=body)
        return ok(self._lean_schedule(done.get("resource") or done))

    def update_schedule(
        self,
        schedule: str,
        hours: Optional[Dict[str, Any]] = None,
        name: Optional[str] = None,
        timezone: Optional[str] = None,
        default: Optional[bool] = None,
    ) -> Result:
        """Days that are not named keep their hours."""
        if not any((hours, name, timezone, default)):
            raise ValueError("Give at least one thing to change.")
        row = self._schedule(schedule)
        body = clean({"name": name, "timezone": timezone, "default": default})
        if hours:  # Calendly takes all rules at once
            new = rules_of(hours)
            named = {r.get("wday") or r.get("date") for r in new}
            kept = [
                r
                for r in row.get("rules") or []
                if (r.get("wday") or r.get("date")) not in named
            ]
            body["rules"] = kept + new
        path = f"/user_availability_schedules/{seg(tail(row['uri']))}"
        done = self._api("PATCH", path, json=body)
        return ok(self._lean_schedule(done.get("resource") or done))

    def get_event_type_hours(self, event_type: str) -> Result:
        body = self._api(
            "GET",
            "/event_type_availability_schedules",
            event_type=self._event_type(event_type),
        )
        rows = [r.get("availability_rule") or {} for r in body.get("collection") or []]
        return ok({"schedules": [self._lean_schedule(r) for r in rows]})

    def set_event_type_hours(
        self,
        event_type: str,
        schedule: Optional[str] = None,
        hours: Optional[Dict[str, Any]] = None,
    ) -> Result:
        """A named schedule for an event type, or hours of its own."""
        if bool(schedule) == bool(hours):
            raise ValueError("Give schedule or hours.")
        target = self._event_type(event_type)
        if schedule:
            rule = {"user_availability_schedule": self._schedule(schedule)["uri"]}
        else:
            rule = {
                "timezone": self._load().timezone or "UTC",
                "rules": rules_of(hours or {}),
            }
        self._api(
            "PATCH",
            "/event_type_availability_schedules",
            json={"availability_rule": rule},
            event_type=target,
        )
        return ok({"event_type": tail(target), "changed": True})

    def list_busy_times(
        self, start: str, end: str, person: Optional[str] = None
    ) -> Result:
        """At most 7 days."""
        body = self._api(
            "GET",
            "/user_busy_times",
            user=self._person(person) if person else self._me(),
            start_time=self._utc(start),
            end_time=self._utc(end, end=True),
        )
        rows = [
            {
                "start": self._local(b.get("start_time")),
                "end": self._local(b.get("end_time")),
                "kind": b.get("type"),
            }
            for b in body.get("collection") or []
        ]
        return ok({"busy": rows})

    def list_holidays(self) -> Result:
        body = self._api("GET", "/user_holidays", user=self._me())
        rows = [
            {
                "key": h.get("key"),
                "name": h.get("name"),
                "date": h.get("next_date"),
                "day_off": bool(h.get("enabled")),
            }
            for h in body.get("collection") or []
        ]
        return ok({"holidays": rows})

    def set_holiday(self, key: str, day_off: bool = True) -> Result:
        self._api(
            "PATCH",
            f"/user_holidays/{seg(key)}",
            json={"enabled": day_off},
            user=self._me(),
        )
        return ok({"key": key, "day_off": day_off})

    def set_meeting_limits(
        self,
        per_day: Optional[int] = None,
        per_week: Optional[int] = None,
        per_month: Optional[int] = None,
        event_type: Optional[str] = None,
    ) -> Result:
        """For all meetings of the user, or one event type. 0 removes one."""
        body = {
            name: value or None
            for name, value in (
                ("daily_limit", per_day),
                ("weekly_limit", per_week),
                ("monthly_limit", per_month),
            )
            if value is not None
        }
        if not body:
            raise ValueError("Give at least one limit.")
        if event_type:
            self._api(
                "PATCH",
                "/event_type_meeting_limits",
                json=body,
                event_type=self._event_type(event_type),
            )
        else:
            self._api("PATCH", "/user_meeting_limits", json=body, user=self._me())
        return ok({"limits": body})

    # ── contacts ─────────────────────────────────────────────────────

    def _lean_contact(self, row: Dict[str, Any]) -> Dict[str, Any]:
        keep = (
            "name",
            "company",
            "job_title",
            "timezone",
            "country",
            "state",
            "city",
            "linkedin",
        )
        return compact(
            {
                "id": tail(row.get("uri")),
                **{k: row.get(k) for k in keep},
                "emails": [e.get("email") for e in row.get("emails") or []],
                "phones": [
                    p.get("phone_number") for p in row.get("phone_numbers") or []
                ],
                "last_meeting": self._local(row.get("last_meeting_date")),
                "next_meeting": self._local(row.get("next_meeting_date")),
                "fields": {
                    f.get("label"): f.get("value")
                    for f in row.get("custom_fields") or []
                    if f.get("value") is not None
                },
            }
        )

    def list_contacts(
        self,
        name: Optional[str] = None,
        email: Optional[str] = None,
        company: Optional[str] = None,
        contact_list: Optional[str] = None,
        met_before: Optional[str] = None,
        met_after: Optional[str] = None,
        limit: int = 30,
        page: Optional[str] = None,
    ) -> Result:
        rows, more = self._list(
            "/contacts",
            limit,
            page,
            name=name,
            email=email,
            company=company,
            contact_list=self._contact_list(contact_list) if contact_list else None,
            max_last_meeting_date=self._utc(met_before) if met_before else None,
            min_last_meeting_date=self._utc(met_after) if met_after else None,
        )
        found = [self._lean_contact(c) for c in rows]
        return ok(clean({"contacts": found, "next": more}))

    def get_contact(self, contact_id: str) -> Result:
        """The contact with its notes."""
        found = self._one(f"/contacts/{seg(tail(contact_id))}")
        notes, _more = self._list(
            "/notes", 50, None, contact=self._uri("contacts", contact_id)
        )
        rows = [self._lean_note(n) for n in notes]
        return ok({**self._lean_contact(found), "notes": rows})

    def _contact_body(self, given: Dict[str, Any]) -> Dict[str, Any]:
        keep = (
            "name",
            "company",
            "job_title",
            "timezone",
            "country",
            "state",
            "city",
            "linkedin",
        )
        body = clean({k: given.get(k) for k in keep})
        if given.get("emails"):
            body["emails"] = [
                {"email": e, "is_primary": n == 0}
                for n, e in enumerate(given["emails"])
            ]
        if given.get("phones"):
            body["phone_numbers"] = [{"phone_number": p} for p in given["phones"]]
        if given.get("fields"):
            known = self._custom_fields()
            rows = []
            for label, value in given["fields"].items():
                match = next(
                    (
                        f
                        for f in known
                        if str(f.get("label")).lower() == str(label).strip().lower()
                    ),
                    None,
                )
                if match is None:
                    seen = ", ".join(str(f.get("label")) for f in known) or "none"
                    raise ValueError(f"There is no field '{label}'. There are: {seen}.")
                rows.append({"uuid": tail(match.get("uri")), "value": value})
            body["custom_fields"] = rows
        return body

    def _custom_fields(self) -> List[Dict[str, Any]]:
        body = self._api("GET", "/contacts/custom_field_definitions")
        return body.get("collection") or []

    def list_contact_fields(self) -> Result:
        return ok({"fields": [compact(f) for f in self._custom_fields()]})

    def create_contact(
        self,
        name: str,
        emails: List[str],
        phones: Optional[List[str]] = None,
        company: Optional[str] = None,
        job_title: Optional[str] = None,
        timezone: Optional[str] = None,
        country: Optional[str] = None,
        state: Optional[str] = None,
        city: Optional[str] = None,
        linkedin: Optional[str] = None,
        fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        done = self._api("POST", "/contacts", json=self._contact_body(dict(locals())))
        return ok(self._lean_contact(done.get("resource") or done))

    def update_contact(
        self,
        contact_id: str,
        name: Optional[str] = None,
        emails: Optional[List[str]] = None,
        phones: Optional[List[str]] = None,
        company: Optional[str] = None,
        job_title: Optional[str] = None,
        timezone: Optional[str] = None,
        country: Optional[str] = None,
        state: Optional[str] = None,
        city: Optional[str] = None,
        linkedin: Optional[str] = None,
        fields: Optional[Dict[str, Any]] = None,
    ) -> Result:
        body = self._contact_body(dict(locals()))
        if not body:
            raise ValueError("Give at least one thing to change.")
        done = self._api("PATCH", f"/contacts/{seg(tail(contact_id))}", json=body)
        return ok(self._lean_contact(done.get("resource") or done))

    def delete_contact(self, contact_id: str) -> Result:
        self._api("DELETE", f"/contacts/{seg(tail(contact_id))}")
        return ok({"deleted": tail(contact_id)})

    def _lean_note(self, row: Dict[str, Any]) -> Dict[str, Any]:
        return compact(
            {
                "id": tail(row.get("uri")),
                "title": row.get("title"),
                "body": row.get("body"),
                "remind_at": self._local(row.get("remind_at")),
                "created": self._local(row.get("created_at")),
            }
        )

    def add_contact_note(
        self,
        contact_id: str,
        body: str,
        title: Optional[str] = None,
        remind_at: Optional[str] = None,
    ) -> Result:
        done = self._api(
            "POST",
            "/notes",
            json=clean(
                {
                    "contact": self._uri("contacts", contact_id),
                    "title": title,
                    "body": body,
                    "remind_at": self._utc(remind_at) if remind_at else None,
                }
            ),
        )
        return ok(self._lean_note(done.get("resource") or done))

    def _contact_lists(self) -> List[Dict[str, Any]]:
        return self._api("GET", "/contact_lists").get("collection") or []

    def _contact_list(self, value: str) -> str:
        rows = self._contact_lists()
        low = str(value).strip().lower()
        for row in rows:
            if low in (str(row.get("name")).lower(), tail(row.get("uri")).lower()):
                return row["uri"]
        seen = ", ".join(str(r.get("name")) for r in rows) or "none"
        raise ValueError(f"There is no contact list '{value}'. There are: {seen}.")

    def list_contact_lists(self) -> Result:
        rows = [
            compact(
                {"id": tail(r.get("uri")), "name": r.get("name"), "type": r.get("type")}
            )
            for r in self._contact_lists()
        ]
        return ok({"contact_lists": rows})

    def create_contact_list(
        self, name: str, contact_ids: Optional[List[str]] = None
    ) -> Result:
        people = [self._uri("contacts", c) for c in contact_ids or []]
        done = self._api(
            "POST",
            "/contact_lists",
            json=clean({"name": name, "contacts": people or None}),
        )
        made = done.get("resource") or done
        return ok({"id": tail(made.get("uri")), "name": made.get("name") or name})

    def set_contacts_in_list(
        self, contact_list: str, contact_ids: List[str], included: bool = True
    ) -> Result:
        found = seg(tail(self._contact_list(contact_list)))
        path = f"/contact_lists/{found}/memberships"
        self._api(
            "POST",
            path if included else f"{path}/removal",
            json={"contacts": [self._uri("contacts", c) for c in contact_ids]},
        )
        return ok(
            {"contact_list": found, "count": len(contact_ids), "included": included}
        )

    # ── routing forms ────────────────────────────────────────────────

    def list_forms(self, limit: int = 50, page: Optional[str] = None) -> Result:
        rows, more = self._list("/routing_forms", limit, page, organization=self._org())
        found = [
            compact(
                {
                    "id": tail(f.get("uri")),
                    "name": f.get("name"),
                    "status": f.get("status"),
                    "questions": [q.get("name") for q in f.get("questions") or []],
                }
            )
            for f in rows
        ]
        return ok(clean({"forms": found, "next": more}))

    def get_form(self, form_id: str) -> Result:
        return ok(compact(self._one(f"/routing_forms/{seg(tail(form_id))}")))

    def list_form_answers(
        self, form_id: str, limit: int = 30, page: Optional[str] = None
    ) -> Result:
        rows, more = self._list(
            "/routing_form_submissions",
            limit,
            page,
            form=self._uri("routing_forms", form_id),
            sort="created_at:desc",
        )
        found = [
            compact(
                {
                    "id": tail(s.get("uri")),
                    "at": self._local(s.get("created_at")),
                    "answers": {
                        q.get("question"): q.get("answer")
                        for q in s.get("questions_and_answers") or []
                    },
                    "sent_to": (s.get("result") or {}).get("value"),
                    "booked": bool(s.get("submitter")) or None,
                }
            )
            for s in rows
        ]
        return ok(clean({"answers": found, "next": more}))

    # ── recaps (Notetaker) ───────────────────────────────────────────

    def list_recaps(
        self,
        start: Optional[str] = None,
        end: Optional[str] = None,
        attendee: Optional[str] = None,
        limit: int = 20,
        page: Optional[str] = None,
    ) -> Result:
        rows, more = self._list(
            "/meeting_recaps",
            limit,
            page,
            start_time=self._utc(start) if start else None,
            end_time=self._utc(end, end=True) if end else None,
            attendee=attendee,
        )
        found = [
            compact(
                {
                    "id": tail(r.get("uri")),
                    "name": r.get("name"),
                    "status": r.get("status"),
                    "start": self._local(r.get("start_time")),
                    "url": r.get("app_url"),
                }
            )
            for r in rows
        ]
        return ok(clean({"recaps": found, "next": more}))

    def get_recap(self, recap_id: str, transcript: bool = False) -> Result:
        found = seg(tail(recap_id))
        row = self._one(f"/meeting_recaps/{found}")
        out = compact(
            {
                "id": tail(row.get("uri")),
                "name": row.get("name"),
                "status": row.get("status"),
                "start": self._local(row.get("start_time")),
                "summary": row.get("summary_md"),
                "action_items": row.get("action_items_md"),
                "discussion": row.get("discussion_md"),
                "url": row.get("app_url"),
            }
        )
        if transcript:
            words = self._one(f"/meeting_recaps/{found}/transcript")
            out["transcript"] = words.get("text")
        return ok(out)

    def update_recap(
        self,
        recap_id: str,
        summary: Optional[str] = None,
        action_items: Optional[str] = None,
        discussion: Optional[str] = None,
    ) -> Result:
        body = clean(
            {
                "summary_md": summary,
                "action_items_md": action_items,
                "discussion_md": discussion,
            }
        )
        if not body:
            raise ValueError("Give at least one thing to change.")
        self._api("PATCH", f"/meeting_recaps/{seg(tail(recap_id))}", json=body)
        return ok({"id": tail(recap_id), "changed": True})

    def delete_recap(self, recap_id: str) -> Result:
        self._api("DELETE", f"/meeting_recaps/{seg(tail(recap_id))}")
        return ok({"deleted": tail(recap_id)})

    # ── people of the organization ───────────────────────────────────

    def list_members(
        self,
        email: Optional[str] = None,
        limit: int = 50,
        page: Optional[str] = None,
    ) -> Result:
        rows, more = self._list(
            "/organization_memberships",
            limit,
            page,
            organization=self._org(),
            email=email,
        )
        found = [
            compact(
                {
                    "id": tail((m.get("user") or {}).get("uri")),
                    "name": (m.get("user") or {}).get("name"),
                    "email": (m.get("user") or {}).get("email"),
                    "role": m.get("role"),
                    "booking_page": (m.get("user") or {}).get("scheduling_url"),
                    "timezone": (m.get("user") or {}).get("timezone"),
                }
            )
            for m in rows
        ]
        return ok(clean({"members": found, "next": more}))

    def _person(self, person: str) -> str:
        """The address of a member from an email or id."""
        if "@" not in person:
            return self._uri("users", person)
        rows, _more = self._list(
            "/organization_memberships",
            10,
            None,
            organization=self._org(),
            email=person,
        )
        if not rows:
            raise ValueError(f"{person} is not in the user's Calendly organization.")
        return rows[0]["user"]["uri"]

    def list_invitations(self, limit: int = 50, page: Optional[str] = None) -> Result:
        rows, more = self._list(
            f"/organizations/{seg(tail(self._org()))}/invitations", limit, page
        )
        found = [
            compact(
                {
                    "id": tail(i.get("uri")),
                    "email": i.get("email"),
                    "status": i.get("status"),
                    "sent": self._local(i.get("last_sent_at") or i.get("created_at")),
                }
            )
            for i in rows
        ]
        return ok(clean({"invitations": found, "next": more}))

    def invite_member(self, email: str) -> Result:
        path = f"/organizations/{seg(tail(self._org()))}/invitations"
        done = self._api("POST", path, json={"email": email})
        made = done.get("resource") or done
        return ok({"id": tail(made.get("uri")), "email": email})

    def revoke_invitation(self, invitation_id: str) -> Result:
        found = seg(tail(invitation_id))
        self._api(
            "DELETE", f"/organizations/{seg(tail(self._org()))}/invitations/{found}"
        )
        return ok({"revoked": tail(invitation_id)})
