"""Calendly's API through its hosted server, for accounts that signed in.

Calendly lets every install register its own app, but the sign-in it gives
opens only the hosted server (mcp.calendly.com). Each of its tools stands for
one API call, as Calendly documents, so the client asks for the API call and
this module finds the tool and lays out its inputs. The layout is read from
the tool itself, because Calendly publishes the names but not the inputs.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

HOSTED = "https://mcp.calendly.com/"
_TOOLS = {
    "GET /users/me": "users-get_current_user",
    "GET /users/{uuid}": "users-get_user",
    "GET /event_types": "event_types-list_event_types",
    "POST /event_types": "event_types-create_event_type",
    "GET /event_types/{uuid}": "event_types-get_event_type",
    "PATCH /event_types/{uuid}": "event_types-update_event_type",
    "GET /event_type_available_times": "event_types-list_event_type_available_times",
    "GET /event_type_availability_schedules": (
        "event_types-list_event_type_availability_schedule"
    ),
    "PATCH /event_type_availability_schedules": (
        "event_types-update_event_type_availability_schedule"
    ),
    "GET /locations": "locations-list_user_meeting_locations",
    "GET /scheduled_events": "meetings-list_events",
    "GET /scheduled_events/{uuid}": "meetings-get_event",
    "POST /scheduled_events/{uuid}/cancellation": "meetings-cancel_event",
    "GET /scheduled_events/{uuid}/invitees": "meetings-list_event_invitees",
    "POST /invitees": "meetings-create_invitee",
    "POST /invitee_no_shows": "meetings-create_invitee_no_show",
    "DELETE /invitee_no_shows/{uuid}": "meetings-delete_invitee_no_show",
    "POST /scheduling_links": "scheduling_links-create_single_use_scheduling_link",
    "POST /shares": "shares-create_share",
    "GET /user_availability_schedules": "availability-list_user_availability_schedules",
    "GET /user_busy_times": "availability-list_user_busy_times",
    "GET /routing_forms": "routing_forms-list_routing_forms",
    "GET /routing_forms/{uuid}": "routing_forms-get_routing_form",
    "GET /routing_form_submissions": "routing_forms-list_routing_form_submissions",
    "GET /organization_memberships": "organizations-list_organization_memberships",
    "GET /organizations/{uuid}/invitations": (
        "organizations-list_organization_invitations"
    ),
    "POST /organizations/{uuid}/invitations": (
        "organizations-create_organization_invitation"
    ),
    "DELETE /organizations/{org_uuid}/invitations/{uuid}": (
        "organizations-revoke_organization_invitation"
    ),
    "GET /meeting_recaps": "notetaker-list_recaps",
    "GET /meeting_recaps/{uuid}": "notetaker-get_recap",
    "GET /meeting_recaps/{uuid}/transcript": "notetaker-get_recap_transcript",
    "GET /contacts": "contacts-list_contacts",
    "POST /contacts": "contacts-create_contact",
    "GET /contacts/custom_field_definitions": "contacts-list_custom_fields",
    "GET /contacts/{uuid}": "contacts-get_contact",
    "PATCH /contacts/{uuid}": "contacts-update_contact",
    "DELETE /contacts/{uuid}": "contacts-delete_contact",
    "GET /contact_lists": "contact_lists-get_contact_lists",
    "POST /contact_lists": "contact_lists-create_contact_list",
    "POST /contact_lists/{uuid}/memberships": "contact_lists-add_contacts_to_list",
    "POST /contact_lists/{uuid}/memberships/removal": (
        "contact_lists-remove_contacts_from_list"
    ),
    "GET /notes": "notes-get_notes",
    "POST /notes": "notes-create_note",
}
_ROUTES = [
    (method, re.compile(re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path) + "$"), tool)
    for call, tool in _TOOLS.items()
    for method, path in [call.split(" ")]
]
_BODIES = ("body", "request_body", "requestBody", "payload", "data")


def tool_for(method: str, path: str) -> Optional[Tuple[str, Dict[str, str]]]:
    """The tool for an API call, and the ids in its path."""
    for verb, pattern, tool in _ROUTES:
        found = pattern.match(path) if verb == method else None
        if found:
            return tool, found.groupdict()
    return None


def lay_out(
    schema: Dict[str, Any],
    ids: Dict[str, str],
    query: Dict[str, Any],
    body: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """The inputs of one tool, where its schema wants them."""
    fields = schema.get("properties") or {}
    out: Dict[str, Any] = {}
    for name, value in {**ids, **query}.items():
        # The same thing may be asked for as a link or as its id.
        names = [name, f"{name}_uri", f"{name}_uuid", "uuid"]
        if name in ids:
            tails = [f for f in fields if f.endswith("uuid") and f not in out]
            names = [name, *tails]
        place = next((n for n in names if n in fields and n not in out), name)
        if place.endswith("uuid"):
            value = str(value).rstrip("/").rsplit("/", 1)[-1]
        out[place] = value
    if body:
        inside = next((b for b in _BODIES if b in fields and b not in body), None)
        if inside:
            out[inside] = body
        else:
            out.update(body)
    return out
