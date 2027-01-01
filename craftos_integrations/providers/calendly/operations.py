"""Calendly operations: schemas over CalendlyClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Moving a meeting: Calendly has no call for it. The invitee's
  ``reschedule_link`` does it.
- Deleting event types: Calendly has no call for it. ``active: false`` hides
  one.
- Removing members, groups, teams, the activity log and sent messages:
  administration a person does.
- Deleting invitee data for privacy requests: it cannot be undone and belongs
  to a legal process.
- Webhooks: they need a public address.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_MEETING = _p("string", "Meeting id.", "GBGBDCAADAEDCRZ2", True)
_TYPE = _p("string", "Event type: name, booking link or id.", "30 minute meeting", True)
_LINK_ID = _p("string", "Id from list_calendly_custom_links.", "SHAREABC123", True)
_CONTACT = _p("string", "Contact id.", "CONTACTABC123", True)
_RECAP = _p("string", "Recap id.", "RECAPABC123", True)
_FORM = _p("string", "Form id.", "FORMABC123", True)
_LIMIT = _p("integer", "Results to return (max 100).", 20)
_PAGE = _p("string", "next from the previous page.", "")
_HOURS = _p(
    "object",
    "Hours per weekday or date. An empty list means not available.",
    {
        "monday": ["09:00-12:00", "13:00-17:00"],
        "friday": [],
        "2027-01-15": ["10:00-12:00"],
    },
)
_PLACES = _p(
    "array",
    "Where to meet: google_meet, zoom, teams, webex, gotomeeting, ask_invitee, or an "
    "object such as {kind: in_person, location: address} (also phone_invitee_calls "
    "with phone_number, phone_host_calls, custom).",
    ["google_meet"],
    items="object",
)
_ZONE = _p("string", "Time zone. Default: the user's.", "Asia/Tokyo")

MEETINGS = "calendly_meetings"
TYPES = "calendly_event_types"
LINKS = "calendly_links"
AVAILABILITY = "calendly_availability"
CONTACTS = "calendly_contacts"
FORMS = "calendly_forms"
RECAPS = "calendly_recaps"
ACCOUNT = "calendly_account"
MAIN = "calendly"


def _meetings() -> List[Operation]:
    return [
        client_op(
            "list_calendly_meetings",
            "list_meetings",
            description=(
                "List booked meetings: the coming ones, or those of any days, by "
                "status or invitee."
            ),
            tags=(MEETINGS, MAIN),
            input_schema={
                "start": _p("string", "From this date or time.", "2027-01-04"),
                "end": _p(
                    "string", "Until this date (included) or time.", "2027-01-10"
                ),
                "status": _p("string", "active (default), canceled or all.", "active"),
                "invitee_email": _p("string", "Only with this person.", "ada@acme.com"),
                "everyone": _p(
                    "boolean", "The whole organization. Owners and admins only.", False
                ),
                "newest_first": _p("boolean", "Default false.", False),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_calendly_meeting",
            "get_meeting",
            description=(
                "Get a meeting with its invitees, their answers, and their links to "
                "reschedule or cancel."
            ),
            tags=(MEETINGS, MAIN),
            input_schema={"meeting": _MEETING},
        ),
        client_op(
            "book_calendly_meeting",
            "book_meeting",
            description=(
                "Book a meeting for someone at a free time. Calendly sends the "
                "invitation. Needs a paid Calendly plan for more than a few a day."
            ),
            tags=(MEETINGS, MAIN),
            parallelizable=False,
            input_schema={
                "event_type": _TYPE,
                "start": _p(
                    "string",
                    "A time from list_calendly_free_times.",
                    "2027-01-15T14:00",
                    True,
                ),
                "name": _p("string", "Invitee's name.", "Ada Lovelace", True),
                "email": _p("string", "Invitee's email.", "ada@acme.com", True),
                "timezone": _p(
                    "string",
                    "Invitee's time zone. Default: the user's.",
                    "Europe/London",
                ),
                "place": _p(
                    "object",
                    "Needed when the event type offers several places.",
                    {"kind": "google_meet"},
                ),
                "answers": _p(
                    "object",
                    "Answers to the questions of the event type.",
                    {"What is it about?": "The launch"},
                ),
                "guests": _p("array", "Emails of more guests.", ["bob@acme.com"]),
                "phone": _p("string", "For text reminders.", "+81312345678"),
            },
        ),
        client_op(
            "cancel_calendly_meeting",
            "cancel_meeting",
            description="Cancel a meeting. Calendly tells the invitees.",
            tags=(MEETINGS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "meeting": _MEETING,
                "reason": _p("string", "Reason the invitees see.", "I am ill today."),
            },
        ),
        client_op(
            "set_calendly_no_show",
            "set_no_show",
            description="Mark an invitee as not shown up, or undo it.",
            tags=(MEETINGS,),
            parallelizable=False,
            input_schema={
                "invitee_uri": _p(
                    "string",
                    "invitee_uri from get_calendly_meeting; to undo, no_show_id.",
                    "https://api.calendly.com/scheduled_events/GBG/invitees/AAA",
                    True,
                ),
                "no_show": _p("boolean", "false undoes it.", True),
            },
        ),
    ]


_TYPE_FIELDS = {
    "minute_options": _p(
        "array", "Lengths the invitee may choose from.", [15, 30], items="integer"
    ),
    "description": _p("string", "What it is about.", "A first talk."),
    "places": _PLACES,
    "before_buffer": _p("integer", "Free minutes before.", 0),
    "after_buffer": _p("integer", "Free minutes after.", 15),
    "color": _p("string", "Hex color.", "#0088cc"),
}


def _types() -> List[Operation]:
    return [
        client_op(
            "list_calendly_event_types",
            "list_event_types",
            description="List event types with their booking links.",
            tags=(TYPES, MAIN),
            input_schema={
                "active_only": _p("boolean", "Default true.", True),
                "everyone": _p("boolean", "The whole organization.", False),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_calendly_event_type",
            "get_event_type",
            description="Get an event type with its questions, places and buffers.",
            tags=(TYPES, MAIN),
            input_schema={"event_type": _TYPE},
        ),
        client_op(
            "create_calendly_event_type",
            "create_event_type",
            description="Create an event type that people can book.",
            tags=(TYPES,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Intro call", True),
                "minutes": _p("integer", "Length. Default 30.", 30),
                **_TYPE_FIELDS,
                "active": _p("boolean", "Default true.", True),
            },
        ),
        client_op(
            "update_calendly_event_type",
            "update_event_type",
            description="Change an event type, or turn it off and on.",
            tags=(TYPES,),
            parallelizable=False,
            input_schema={
                "event_type": _TYPE,
                "name": _p("string", "New name.", "First call"),
                "minutes": _p("integer", "Length.", 45),
                **_TYPE_FIELDS,
                "active": _p("boolean", "false hides it.", True),
            },
        ),
        client_op(
            "list_calendly_free_times",
            "list_free_times",
            description=(
                "List the times people can still book for an event type: the next 7 "
                "days, or up to 31 days."
            ),
            tags=(TYPES, MAIN),
            input_schema={
                "event_type": _TYPE,
                "start": _p("string", "First day.", "2027-01-11"),
                "end": _p("string", "Last day.", "2027-01-15"),
            },
        ),
        client_op(
            "create_calendly_one_off_meeting",
            "create_one_off",
            description="Create a booking link for one occasion between two dates.",
            tags=(TYPES,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Contract talk", True),
                "minutes": _p("integer", "Length.", 60, True),
                "start_date": _p("string", "First day.", "2027-01-11", True),
                "end_date": _p("string", "Last day.", "2027-01-15", True),
                "place": _p("object", "Where to meet.", {"kind": "google_meet"}),
            },
        ),
        client_op(
            "get_calendly_notifications",
            "get_notifications",
            description="See the emails and reminders of an event type.",
            tags=(TYPES,),
            input_schema={"event_type": _TYPE},
        ),
        client_op(
            "update_calendly_notifications",
            "update_notifications",
            description=(
                "Change the emails and reminders of an event type. Read them first and "
                "send only what changes, in the same shape."
            ),
            tags=(TYPES,),
            parallelizable=False,
            input_schema={
                "event_type": _TYPE,
                "settings": _p(
                    "object",
                    "Settings to change.",
                    {
                        "email_reminder": {
                            "enabled": True,
                            "timings": [{"interval": 1, "unit": "days"}],
                        }
                    },
                    True,
                ),
            },
        ),
    ]


_LINK_FIELDS = {
    "name": _p("string", "Name the invitee sees.", "Talk with Ada"),
    "minutes": _p("integer", "Length.", 45),
    "start_date": _p("string", "First day, with end_date.", "2027-01-11"),
    "end_date": _p("string", "Last day.", "2027-01-15"),
    "hours": _HOURS,
    "places": _PLACES,
}


def _links() -> List[Operation]:
    return [
        client_op(
            "create_calendly_single_use_link",
            "create_single_link",
            description="Create a booking link that works once.",
            tags=(LINKS, MAIN),
            parallelizable=False,
            input_schema={"event_type": _TYPE},
        ),
        client_op(
            "create_calendly_custom_link",
            "create_custom_link",
            description=(
                "Create a booking link that works once, with its own name, length, days "
                "or hours. The event type does not change."
            ),
            tags=(LINKS, MAIN),
            parallelizable=False,
            input_schema={"event_type": _TYPE, **_LINK_FIELDS},
        ),
        client_op(
            "list_calendly_custom_links",
            "list_custom_links",
            description="List the custom links with their state.",
            tags=(LINKS,),
            input_schema={
                "event_type": {**_TYPE, "required": False},
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "update_calendly_custom_link",
            "update_custom_link",
            description="Change a custom link that nobody has booked yet.",
            tags=(LINKS,),
            parallelizable=False,
            input_schema={"link_id": _LINK_ID, **_LINK_FIELDS},
        ),
        client_op(
            "delete_calendly_custom_link",
            "delete_custom_link",
            description="Delete a custom link. It stops working at once.",
            tags=(LINKS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"link_id": _LINK_ID},
        ),
    ]


def _availability() -> List[Operation]:
    schedule = _p("string", "Schedule name or id.", "Working hours", True)
    return [
        client_op(
            "list_calendly_schedules",
            "list_schedules",
            description="List the user's availability schedules with their hours.",
            tags=(AVAILABILITY, MAIN),
            input_schema={},
        ),
        client_op(
            "create_calendly_schedule",
            "create_schedule",
            description="Create an availability schedule.",
            tags=(AVAILABILITY,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Summer hours", True),
                "hours": {**_HOURS, "required": True},
                "timezone": _ZONE,
            },
        ),
        client_op(
            "update_calendly_schedule",
            "update_schedule",
            description=(
                "Change the hours of some days or dates, the name or the time zone of a "
                "schedule. Other days stay as they are."
            ),
            tags=(AVAILABILITY, MAIN),
            parallelizable=False,
            input_schema={
                "schedule": schedule,
                "hours": _HOURS,
                "name": _p("string", "New name.", "Office hours"),
                "timezone": _ZONE,
                "default": _p("boolean", "true makes it the default.", True),
            },
        ),
        client_op(
            "get_calendly_event_type_hours",
            "get_event_type_hours",
            description="See the hours in which an event type can be booked.",
            tags=(AVAILABILITY,),
            input_schema={"event_type": _TYPE},
        ),
        client_op(
            "set_calendly_event_type_hours",
            "set_event_type_hours",
            description="Give an event type a schedule, or hours of its own.",
            tags=(AVAILABILITY,),
            parallelizable=False,
            input_schema={
                "event_type": _TYPE,
                "schedule": {**schedule, "required": False},
                "hours": _HOURS,
            },
        ),
        client_op(
            "list_calendly_busy_times",
            "list_busy_times",
            description=(
                "List when the user is busy, from Calendly and the connected calendars, "
                "for at most 7 days."
            ),
            tags=(AVAILABILITY, MAIN),
            input_schema={
                "start": _p("string", "First day.", "2027-01-11", True),
                "end": _p("string", "Last day.", "2027-01-15", True),
                "person": _p("string", "Someone else: email.", "bob@acme.com"),
            },
        ),
        client_op(
            "list_calendly_holidays",
            "list_holidays",
            description="List public holidays and whether the user takes them off.",
            tags=(AVAILABILITY,),
            input_schema={},
        ),
        client_op(
            "set_calendly_holiday",
            "set_holiday",
            description="Take a public holiday off, or work on it.",
            tags=(AVAILABILITY,),
            parallelizable=False,
            input_schema={
                "key": _p("string", "key from the list.", "new_years_day", True),
                "day_off": _p("boolean", "false means work.", True),
            },
        ),
        client_op(
            "set_calendly_meeting_limits",
            "set_meeting_limits",
            description=(
                "Limit how many meetings can be booked a day, week or month, for the "
                "user or for one event type. 0 removes a limit."
            ),
            tags=(AVAILABILITY,),
            parallelizable=False,
            input_schema={
                "per_day": _p("integer", "Most in a day.", 4),
                "per_week": _p("integer", "Most in a week.", 15),
                "per_month": _p("integer", "Most in a month.", 50),
                "event_type": {**_TYPE, "required": False},
            },
        ),
    ]


_CONTACT_FIELDS = {
    "phones": _p("array", "Phone numbers with country code.", ["+81312345678"]),
    "company": _p("string", "Company.", "Acme"),
    "job_title": _p("string", "Job title.", "Engineer"),
    "timezone": _p("string", "Time zone.", "Europe/London"),
    "country": _p("string", "Two-letter code.", "GB"),
    "state": _p("string", "State or region.", "England"),
    "city": _p("string", "City.", "London"),
    "linkedin": _p("string", "Profile address.", "https://linkedin.com/in/ada"),
    "fields": _p("object", "Custom fields by name.", {"Plan": "Pro"}),
}


def _contacts() -> List[Operation]:
    return [
        client_op(
            "list_calendly_contacts",
            "list_contacts",
            description="List or find contacts, with their last and next meeting.",
            tags=(CONTACTS, MAIN),
            input_schema={
                "name": _p("string", "Part of the name.", "ada"),
                "email": _p("string", "Exact email.", "ada@acme.com"),
                "company": _p("string", "Part of the company.", "acme"),
                "contact_list": _p("string", "List name or id.", "Investors"),
                "met_before": _p("string", "Last met before this date.", "2026-10-01"),
                "met_after": _p("string", "Last met after this date.", "2026-12-01"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_calendly_contact",
            "get_contact",
            description="Get a contact with its notes.",
            tags=(CONTACTS,),
            input_schema={"contact_id": _CONTACT},
        ),
        client_op(
            "create_calendly_contact",
            "create_contact",
            description="Create a contact.",
            tags=(CONTACTS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Ada Lovelace", True),
                "emails": _p(
                    "array", "The first is the main one.", ["ada@acme.com"], True
                ),
                **_CONTACT_FIELDS,
            },
        ),
        client_op(
            "update_calendly_contact",
            "update_contact",
            description="Change a contact. Emails and phones replace the old ones.",
            tags=(CONTACTS,),
            parallelizable=False,
            input_schema={
                "contact_id": _CONTACT,
                "name": _p("string", "New name.", "Ada King"),
                "emails": _p("array", "All emails.", ["ada@acme.com"]),
                **_CONTACT_FIELDS,
            },
        ),
        client_op(
            "delete_calendly_contact",
            "delete_contact",
            description="Delete a contact for good.",
            tags=(CONTACTS,),
            parallelizable=False,
            destructive=True,
            input_schema={"contact_id": _CONTACT},
        ),
        client_op(
            "add_calendly_contact_note",
            "add_contact_note",
            description="Write a note about a contact, with a reminder if wanted.",
            tags=(CONTACTS,),
            parallelizable=False,
            input_schema={
                "contact_id": _CONTACT,
                "body": _p("string", "Text.", "Wants a demo in January.", True),
                "title": _p("string", "Title.", "Demo"),
                "remind_at": _p("string", "Date or time.", "2027-01-08T09:00"),
            },
        ),
        client_op(
            "list_calendly_contact_fields",
            "list_contact_fields",
            description="List the custom fields of contacts.",
            tags=(CONTACTS,),
            input_schema={},
        ),
        client_op(
            "list_calendly_contact_lists",
            "list_contact_lists",
            description="List the saved contact lists and views.",
            tags=(CONTACTS,),
            input_schema={},
        ),
        client_op(
            "create_calendly_contact_list",
            "create_contact_list",
            description="Create a contact list.",
            tags=(CONTACTS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Investors", True),
                "contact_ids": _p("array", "Contacts to add.", ["CONTACTABC123"]),
            },
        ),
        client_op(
            "set_calendly_contacts_in_list",
            "set_contacts_in_list",
            description="Add contacts to a list, or take them off.",
            tags=(CONTACTS,),
            parallelizable=False,
            input_schema={
                "contact_list": _p("string", "List name or id.", "Investors", True),
                "contact_ids": _p("array", "Contact ids.", ["CONTACTABC123"], True),
                "included": _p("boolean", "false takes them off.", True),
            },
        ),
    ]


def _forms() -> List[Operation]:
    return [
        client_op(
            "list_calendly_forms",
            "list_forms",
            description="List routing forms.",
            tags=(FORMS,),
            input_schema={"limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "get_calendly_form",
            "get_form",
            description="Get a routing form with its questions.",
            tags=(FORMS,),
            input_schema={"form_id": _FORM},
        ),
        client_op(
            "list_calendly_form_answers",
            "list_form_answers",
            description="List what people answered in a routing form, newest first.",
            tags=(FORMS, MAIN),
            input_schema={"form_id": _FORM, "limit": _LIMIT, "page": _PAGE},
        ),
    ]


def _recaps() -> List[Operation]:
    return [
        client_op(
            "list_calendly_recaps",
            "list_recaps",
            description="List meeting recaps written by Calendly's notetaker.",
            tags=(RECAPS, MAIN),
            input_schema={
                "start": _p("string", "First day.", "2026-12-01"),
                "end": _p("string", "Last day.", "2026-12-31"),
                "attendee": _p("string", "Email of an attendee.", "ada@acme.com"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "get_calendly_recap",
            "get_recap",
            description=(
                "Read a recap: summary, action items and discussion, with the "
                "transcript if wanted."
            ),
            tags=(RECAPS, MAIN),
            input_schema={
                "recap_id": _RECAP,
                "transcript": _p("boolean", "Also what was said.", False),
            },
        ),
        client_op(
            "update_calendly_recap",
            "update_recap",
            description="Correct the text of a recap.",
            tags=(RECAPS,),
            parallelizable=False,
            input_schema={
                "recap_id": _RECAP,
                "summary": _p("string", "Markdown.", "We agreed on March."),
                "action_items": _p("string", "Markdown.", "- Send the offer"),
                "discussion": _p("string", "Markdown.", "## Price"),
            },
        ),
        client_op(
            "delete_calendly_recap",
            "delete_recap",
            description="Delete a recap with its transcript.",
            tags=(RECAPS,),
            parallelizable=False,
            destructive=True,
            input_schema={"recap_id": _RECAP},
        ),
    ]


def _account() -> List[Operation]:
    return [
        client_op(
            "get_calendly_account",
            "get_account",
            description="Who is connected, with booking page, time zone and places.",
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "list_calendly_members",
            "list_members",
            description="List the people of the organization.",
            tags=(ACCOUNT,),
            input_schema={
                "email": _p("string", "Only this person.", "bob@acme.com"),
                "limit": _LIMIT,
                "page": _PAGE,
            },
        ),
        client_op(
            "list_calendly_invitations",
            "list_invitations",
            description="List invitations to the organization.",
            tags=(ACCOUNT,),
            input_schema={"limit": _LIMIT, "page": _PAGE},
        ),
        client_op(
            "invite_calendly_member",
            "invite_member",
            description="Invite someone to the organization. It may cost a seat.",
            tags=(ACCOUNT,),
            parallelizable=False,
            input_schema={"email": _p("string", "Email.", "bob@acme.com", True)},
        ),
        client_op(
            "revoke_calendly_invitation",
            "revoke_invitation",
            description="Take an invitation back.",
            tags=(ACCOUNT,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "invitation_id": _p("string", "Invitation id.", "INVABC123", True)
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_meetings(),
        *_types(),
        *_links(),
        *_availability(),
        *_contacts(),
        *_forms(),
        *_recaps(),
        *_account(),
    ]
