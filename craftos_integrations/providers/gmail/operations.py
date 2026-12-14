"""Gmail operations — schemas for gmail_actions.py.

NOTE: no operation declares an ``account`` input — the host adapter
injects it on every generated action and the core resolves it centrally
(conformance-enforced).

Complete port of app/data/action/integrations/google_workspace/
gmail_actions.py, minus the two backwards-compat aliases
(send_google_workspace_email / read_recent_google_workspace_emails):
they existed only to keep old skill/memory action names working in the
single-account system, and send_google_workspace_email's ``from_email``
input is account selection — handled centrally by the system.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Dict, List

from ...contracts import Operation
from .._shared import client_op
from .client import clean_snippet


# Body-format inputs shared by every op that composes a message
# (send / reply / create + update draft).
_HTML_INPUT = {
    "type": "boolean",
    "required": False,
    "description": "Treat body as HTML instead of plain text (default false).",
    "example": False,
}
_INLINE_IMAGES_INPUT = {
    "type": "array",
    "required": False,
    "description": (
        "Optional local image file paths shown INSIDE the email body (not as "
        'attachments). Place each in an HTML body with <img src="cid:<file '
        'name>">, e.g. <img src="cid:chart.png">; an <img src> holding a '
        "local path is embedded too. Images not placed in the body are shown "
        "below it, so a plain-text body works as well."
    ),
    "example": [],
}
# Copy-recipient inputs shared by every op that sends or drafts a message
# (send / reply / forward / create + update draft).
_CC_INPUT = {
    "type": "string",
    "required": False,
    "description": "Optional CC recipients, comma-separated.",
    "example": "",
}
_BCC_INPUT = {
    "type": "string",
    "required": False,
    "description": (
        "Optional BCC recipients, comma-separated. Hidden from the other recipients."
    ),
    "example": "",
}


def _get_gmail_thread_op() -> Operation:
    """get_gmail_thread with the lean-shaping of the raw thread."""
    base = client_op(
        "get_gmail_thread",
        "get_thread",
        description=(
            "Get a thread (conversation) and its messages. Default returns "
            "per-message {id, from, to, cc, subject, date, internalDate, "
            "labelIds, unread, snippet}; set "
            "include_metadata for the raw thread."
        ),
        tags=("gmail_threads", "gmail"),
        unwrap_envelope=True,
        fail_message="Failed to get thread.",
        input_schema={
            "thread_id": {
                "type": "string",
                "required": True,
                "description": "Thread ID.",
                "example": "",
            },
            "fmt": {
                "type": "string",
                "required": False,
                "description": "metadata | full | minimal.",
                "example": "metadata",
            },
            "include_metadata": {
                "type": "boolean",
                "required": False,
                "description": "Return the raw thread resource (default false = lean).",
                "example": False,
            },
        },
        arg_map=lambda d: {
            "thread_id": d["thread_id"],
            "fmt": d.get("fmt", "metadata"),
        },
        display_param="thread_id",
    )
    inner = base.fn

    async def fn(client: Any, input_data: Dict[str, Any]) -> Dict[str, Any]:
        res = await inner(client, input_data)
        if not input_data.get("include_metadata") and res.get("status") == "success":
            thread = res.get("result")
            if isinstance(thread, dict):
                lean_messages = []
                for msg in thread.get("messages", []) or []:
                    if not isinstance(msg, dict):
                        continue
                    headers = {
                        h.get("name", ""): h.get("value", "")
                        for h in msg.get("payload", {}).get("headers", [])
                    }
                    labels = msg.get("labelIds", []) or []
                    lean_messages.append(
                        {
                            "id": msg.get("id"),
                            "from": headers.get("From", ""),
                            "to": headers.get("To", ""),
                            "cc": headers.get("Cc", ""),
                            "subject": headers.get("Subject", ""),
                            "date": headers.get("Date", ""),
                            "internalDate": msg.get("internalDate"),
                            "labelIds": labels,
                            "unread": "UNREAD" in labels,
                            "snippet": clean_snippet(msg.get("snippet", "")),
                        }
                    )
                res = {
                    **res,
                    "result": {"id": thread.get("id"), "messages": lean_messages},
                }
        return res

    return replace(base, fn=fn)


def _get_gmail_draft_op() -> Operation:
    """get_gmail_draft with the lean-shaping of the raw draft."""
    base = client_op(
        "get_gmail_draft",
        "get_draft",
        description=(
            "Get a Gmail draft by ID. Default returns {id, message_id, to, "
            "subject, snippet}; set include_metadata for the raw draft."
        ),
        tags=("gmail_drafts",),
        unwrap_envelope=True,
        fail_message="Failed to get draft.",
        input_schema={
            "draft_id": {
                "type": "string",
                "required": True,
                "description": "Draft ID.",
                "example": "",
            },
            "fmt": {
                "type": "string",
                "required": False,
                "description": "metadata | full | minimal.",
                "example": "metadata",
            },
            "include_metadata": {
                "type": "boolean",
                "required": False,
                "description": "Return the raw draft resource (default false = lean).",
                "example": False,
            },
        },
        arg_map=lambda d: {
            "draft_id": d["draft_id"],
            "fmt": d.get("fmt", "metadata"),
        },
        display_param="draft_id",
    )
    inner = base.fn

    async def fn(client: Any, input_data: Dict[str, Any]) -> Dict[str, Any]:
        res = await inner(client, input_data)
        if not input_data.get("include_metadata") and res.get("status") == "success":
            draft = res.get("result")
            if isinstance(draft, dict):
                msg = draft.get("message") or {}
                headers = {
                    h.get("name", ""): h.get("value", "")
                    for h in msg.get("payload", {}).get("headers", [])
                }
                res = {
                    **res,
                    "result": {
                        "id": draft.get("id"),
                        "message_id": msg.get("id"),
                        "to": headers.get("To", ""),
                        "subject": headers.get("Subject", ""),
                        "snippet": clean_snippet(msg.get("snippet", "")),
                    },
                }
        return res

    return replace(base, fn=fn)


def build_operations() -> List[Operation]:
    return [
        # ── Mail — send / list / get / search / reply / forward / lifecycle ──
        client_op(
            "send_gmail",
            "send_email",
            description="Send an email via Gmail.",
            destructive=True,  # outward-facing send — hosts confirm/clarify
            # Batchable for outreach: the irreversible-action ledger dedups
            # identical sends by content hash, so distinct emails can fan out.
            parallelizable=True,
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            success_message="Email sent.",
            fail_message="Failed to send email.",
            input_schema={
                "to": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "Recipient email address. OMIT to send to the user's "
                        "own address (the connected account) — never store or "
                        "guess the user's email."
                    ),
                    "example": "user@example.com",
                },
                "subject": {
                    "type": "string",
                    "required": True,
                    "description": "Email subject.",
                    "example": "Meeting Follow-up",
                },
                "body": {
                    "type": "string",
                    "required": True,
                    "description": "Email body (plain text, or HTML with html=true).",
                    "example": "Hi, here are the notes...",
                },
                "cc": _CC_INPUT,
                "bcc": _BCC_INPUT,
                "html": _HTML_INPUT,
                "inline_images": _INLINE_IMAGES_INPUT,
                "attachments": {
                    "type": "array",
                    "required": False,
                    "description": "Optional list of file paths to attach.",
                    "example": [],
                },
            },
            arg_map=lambda d: {
                # Omitted/empty `to` → the client sends to the account owner.
                "to": d.get("to"),
                "subject": d["subject"],
                "body": d["body"],
                "cc": d.get("cc") or None,
                "bcc": d.get("bcc") or None,
                "attachments": d.get("attachments"),
                "html": bool(d.get("html", False)),
                "inline_images": d.get("inline_images"),
            },
            display_param="subject",
        ),
        client_op(
            "list_gmail",
            "list_emails",
            description="List recent emails from Gmail inbox.",
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to list emails.",
            input_schema={
                "count": {
                    "type": "integer",
                    "required": False,
                    "description": "Number of recent emails to list.",
                    "example": 5,
                },
                "unread_only": {
                    "type": "boolean",
                    "required": False,
                    "description": "Only unread emails.",
                    "example": True,
                },
            },
            arg_map=lambda d: {
                "n": d.get("count", 5),
                "unread_only": d.get("unread_only", True),
            },
            display_param=None,
        ),
        client_op(
            "get_gmail",
            "get_email",
            description=(
                "Get a single Gmail message by id. Returns {id, threadId, "
                "labelIds, unread, internalDate (epoch ms), sizeEstimate, "
                "snippet, headers (From/To/Cc/Reply-To/Subject/Date/"
                "Message-ID/...)}; with full_body also {body, body_format, "
                "attachments}."
            ),
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to get email.",
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Gmail message id (from list/search).",
                    "example": "18c2f...",
                },
                "full_body": {
                    "type": "boolean",
                    "required": False,
                    "description": (
                        "Also return the body text and attachments list. "
                        "HTML-only mail is converted to text "
                        "(body_format='html_converted')."
                    ),
                    "example": False,
                },
            },
            display_param="message_id",
        ),
        client_op(
            "read_top_emails",
            "read_top_emails",
            description=(
                "Read the top N recent inbox emails with details (same "
                "per-message shape as get_gmail, including unread/labelIds)."
            ),
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to read emails.",
            input_schema={
                "count": {
                    "type": "integer",
                    "required": False,
                    "description": "Number of emails to read.",
                    "example": 5,
                },
                "full_body": {
                    "type": "boolean",
                    "required": False,
                    "description": "Include full body text.",
                    "example": False,
                },
            },
            arg_map=lambda d: {
                "n": d.get("count", 5),
                "full_body": d.get("full_body", False),
            },
            display_param=None,
        ),
        client_op(
            "search_gmail",
            "search_messages",
            description="Search Gmail with a query (Gmail search syntax).",
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to search emails.",
            input_schema={
                "query": {
                    "type": "string",
                    "required": True,
                    "description": "Gmail search query.",
                    "example": "from:alice subject:invoice newer_than:7d",
                },
                "max_results": {
                    "type": "integer",
                    "required": False,
                    "description": "Maximum number of results.",
                    "example": 10,
                },
            },
            display_param="query",
        ),
        client_op(
            "reply_gmail",
            "reply_to_message",
            description=(
                "Reply to a Gmail message (keeps the thread). The reply goes to "
                "the message's Reply-To or From address; reply_all also "
                "includes its To and Cc recipients. Use cc/bcc to add people. "
                "Returns {id, threadId, replied_to, to, cc, bcc}: the "
                "recipients the reply was actually sent to."
            ),
            destructive=True,
            parallelizable=False,
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to send reply.",
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Id of the message being replied to.",
                    "example": "18c2f...",
                },
                "body": {
                    "type": "string",
                    "required": True,
                    "description": "Reply body (plain text, or HTML with html=true).",
                    "example": "Thanks — confirmed for Tuesday.",
                },
                "reply_all": {
                    "type": "boolean",
                    "required": False,
                    "description": "Reply to all recipients.",
                    "example": False,
                },
                "cc": _CC_INPUT,
                "bcc": _BCC_INPUT,
                "html": _HTML_INPUT,
                "inline_images": _INLINE_IMAGES_INPUT,
                "attachments": {
                    "type": "array",
                    "required": False,
                    "description": "Optional list of local file paths to attach.",
                    "example": [],
                },
            },
            display_param="body",
        ),
        client_op(
            "forward_gmail",
            "forward_message",
            description="Forward a Gmail message to another address. The original message's body and attachments are included automatically.",
            destructive=True,  # outward-facing send
            parallelizable=False,
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to forward.",
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Original message ID.",
                    "example": "",
                },
                "to": {
                    "type": "string",
                    "required": True,
                    "description": "Recipient email.",
                    "example": "bob@example.com",
                },
                "body": {
                    "type": "string",
                    "required": False,
                    "description": "Optional intro text, prepended above the forwarded content. The original body is always included — do not copy it here.",
                    "example": "",
                },
                "attachments": {
                    "type": "array",
                    "required": False,
                    "description": "Optional EXTRA local file paths to attach. The original message's attachments are forwarded automatically.",
                    "example": [],
                },
                "cc": _CC_INPUT,
                "bcc": _BCC_INPUT,
            },
            arg_map=lambda d: {
                "message_id": d["message_id"],
                "to": d["to"],
                "body": d.get("body", ""),
                "attachments": d.get("attachments"),
                "cc": d.get("cc") or None,
                "bcc": d.get("bcc") or None,
            },
            display_param="to",
        ),
        client_op(
            "modify_gmail_labels",
            "modify_message_labels",
            description=(
                "Add/remove labels on a Gmail message. Common label IDs: "
                "INBOX, UNREAD, STARRED, IMPORTANT, TRASH, SPAM, "
                "CATEGORY_PERSONAL."
            ),
            parallelizable=False,
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to modify labels.",
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Message ID.",
                    "example": "",
                },
                "add_label_ids": {
                    "type": "array",
                    "required": False,
                    "description": "Label IDs to add.",
                    "example": ["STARRED"],
                },
                "remove_label_ids": {
                    "type": "array",
                    "required": False,
                    "description": "Label IDs to remove.",
                    "example": ["UNREAD"],
                },
            },
            display_param="message_id",
        ),
        client_op(
            "trash_gmail",
            "trash_message",
            description="Move a Gmail message to Trash (reversible).",
            parallelizable=False,
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            success_message="Message moved to Trash.",
            fail_message="Failed to trash message.",
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Gmail message id.",
                    "example": "18c2f...",
                },
            },
            display_param="message_id",
        ),
        client_op(
            "untrash_gmail",
            "untrash_message",
            description="Recover a Gmail message from Trash.",
            parallelizable=False,
            tags=("gmail_mail",),
            unwrap_envelope=True,
            fail_message="Failed to untrash.",
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Message ID.",
                    "example": "",
                },
            },
            display_param="message_id",
        ),
        client_op(
            "batch_modify_gmail",
            "batch_modify_messages",
            description="Bulk add/remove labels across multiple messages in one call.",
            parallelizable=False,
            tags=("gmail_mail",),
            unwrap_envelope=True,
            fail_message="Failed to batch modify.",
            input_schema={
                "message_ids": {
                    "type": "array",
                    "required": True,
                    "description": "List of message IDs.",
                    "example": [],
                },
                "add_label_ids": {
                    "type": "array",
                    "required": False,
                    "description": "Label IDs to add.",
                    "example": [],
                },
                "remove_label_ids": {
                    "type": "array",
                    "required": False,
                    "description": "Label IDs to remove.",
                    "example": [],
                },
            },
            display_param="message_ids",
        ),
        # ── Threads ──────────────────────────────────────────────────────
        client_op(
            "list_gmail_threads",
            "list_threads",
            description="List Gmail conversation threads.",
            tags=("gmail_threads", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to list threads.",
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Optional Gmail q query.",
                    "example": "",
                },
                "label_ids": {
                    "type": "array",
                    "required": False,
                    "description": "Optional label filter.",
                    "example": ["INBOX"],
                },
                "max_results": {
                    "type": "integer",
                    "required": False,
                    "description": "Max threads.",
                    "example": 25,
                },
            },
            arg_map=lambda d: {
                "query": d.get("query") or None,
                "label_ids": d.get("label_ids"),
                "max_results": d.get("max_results", 25),
            },
            display_param="query",
        ),
        _get_gmail_thread_op(),
        client_op(
            "modify_gmail_thread_labels",
            "modify_thread_labels",
            description="Add/remove labels on every message in a thread.",
            parallelizable=False,
            tags=("gmail_threads",),
            unwrap_envelope=True,
            fail_message="Failed to modify thread labels.",
            input_schema={
                "thread_id": {
                    "type": "string",
                    "required": True,
                    "description": "Thread ID.",
                    "example": "",
                },
                "add_label_ids": {
                    "type": "array",
                    "required": False,
                    "description": "Labels to add.",
                    "example": [],
                },
                "remove_label_ids": {
                    "type": "array",
                    "required": False,
                    "description": "Labels to remove.",
                    "example": [],
                },
            },
            display_param="thread_id",
        ),
        client_op(
            "trash_gmail_thread",
            "trash_thread",
            description="Move an entire Gmail thread to Trash.",
            parallelizable=False,
            tags=("gmail_threads",),
            unwrap_envelope=True,
            fail_message="Failed to trash thread.",
            input_schema={
                "thread_id": {
                    "type": "string",
                    "required": True,
                    "description": "Thread ID.",
                    "example": "",
                },
            },
            display_param="thread_id",
        ),
        client_op(
            "untrash_gmail_thread",
            "untrash_thread",
            description="Recover a Gmail thread from Trash.",
            parallelizable=False,
            tags=("gmail_threads",),
            unwrap_envelope=True,
            fail_message="Failed to untrash thread.",
            input_schema={
                "thread_id": {
                    "type": "string",
                    "required": True,
                    "description": "Thread ID.",
                    "example": "",
                },
            },
            display_param="thread_id",
        ),
        # ── Drafts ───────────────────────────────────────────────────────
        client_op(
            "list_gmail_drafts",
            "list_drafts",
            description="List Gmail drafts.",
            tags=("gmail_drafts", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to list drafts.",
            input_schema={
                "max_results": {
                    "type": "integer",
                    "required": False,
                    "description": "Max drafts.",
                    "example": 25,
                },
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Optional q query.",
                    "example": "",
                },
            },
            arg_map=lambda d: {
                "max_results": d.get("max_results", 25),
                "query": d.get("query") or None,
            },
            display_param="query",
        ),
        _get_gmail_draft_op(),
        client_op(
            "create_gmail_draft",
            "create_draft",
            description="Create a Gmail draft (not sent).",
            tags=("gmail_drafts", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to create draft.",
            input_schema={
                "to": {
                    "type": "string",
                    "required": True,
                    "description": "Recipient email address.",
                    "example": "user@example.com",
                },
                "subject": {
                    "type": "string",
                    "required": True,
                    "description": "Draft subject.",
                    "example": "Q3 report",
                },
                "body": {
                    "type": "string",
                    "required": True,
                    "description": "Draft body (plain text, or HTML with html=true).",
                    "example": "Draft text...",
                },
                "cc": _CC_INPUT,
                "bcc": _BCC_INPUT,
                "html": _HTML_INPUT,
                "inline_images": _INLINE_IMAGES_INPUT,
            },
            display_param="subject",
        ),
        client_op(
            "update_gmail_draft",
            "update_draft",
            description="Replace a Gmail draft's content. All fields are required (PUT semantics).",
            parallelizable=False,
            tags=("gmail_drafts",),
            unwrap_envelope=True,
            fail_message="Failed to update draft.",
            input_schema={
                "draft_id": {
                    "type": "string",
                    "required": True,
                    "description": "Draft ID.",
                    "example": "",
                },
                "to": {
                    "type": "string",
                    "required": True,
                    "description": "Recipient.",
                    "example": "",
                },
                "subject": {
                    "type": "string",
                    "required": True,
                    "description": "Subject.",
                    "example": "",
                },
                "body": {
                    "type": "string",
                    "required": True,
                    "description": "Body (plain text, or HTML with html=true).",
                    "example": "",
                },
                "html": _HTML_INPUT,
                "inline_images": _INLINE_IMAGES_INPUT,
                "cc": _CC_INPUT,
                "bcc": _BCC_INPUT,
                "attachments": {
                    "type": "array",
                    "required": False,
                    "description": "Local file paths.",
                    "example": [],
                },
            },
            arg_map=lambda d: {
                "draft_id": d["draft_id"],
                "to": d["to"],
                "subject": d["subject"],
                "body": d["body"],
                "cc": d.get("cc") or None,
                "bcc": d.get("bcc") or None,
                "attachments": d.get("attachments"),
                "html": bool(d.get("html", False)),
                "inline_images": d.get("inline_images"),
            },
            display_param="subject",
        ),
        client_op(
            "send_gmail_draft",
            "send_draft",
            description="Send a previously-created Gmail draft.",
            destructive=True,  # outward-facing send
            parallelizable=True,  # batchable, same as send_gmail
            tags=("gmail_drafts", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to send draft.",
            input_schema={
                "draft_id": {
                    "type": "string",
                    "required": True,
                    "description": "Draft ID.",
                    "example": "",
                },
            },
            display_param="draft_id",
        ),
        client_op(
            "delete_gmail_draft",
            "delete_draft",
            description="Permanently delete a Gmail draft.",
            destructive=True,  # permanent delete (drafts have no trash)
            parallelizable=False,
            tags=("gmail_drafts",),
            unwrap_envelope=True,
            fail_message="Failed to delete draft.",
            input_schema={
                "draft_id": {
                    "type": "string",
                    "required": True,
                    "description": "Draft ID.",
                    "example": "",
                },
            },
            display_param="draft_id",
        ),
        # ── Labels ───────────────────────────────────────────────────────
        client_op(
            "list_gmail_labels",
            "list_labels",
            description="List all Gmail labels (system + user).",
            tags=("gmail_labels", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to list labels.",
            input_schema={},
            display_param=None,
        ),
        client_op(
            "get_gmail_label",
            "get_label",
            description="Get a single Gmail label by ID.",
            tags=("gmail_labels",),
            unwrap_envelope=True,
            fail_message="Failed to get label.",
            input_schema={
                "label_id": {
                    "type": "string",
                    "required": True,
                    "description": "Label ID.",
                    "example": "",
                },
            },
            display_param="label_id",
        ),
        client_op(
            "create_gmail_label",
            "create_label",
            description=(
                "Create a new user label. label_list_visibility: "
                "labelShow|labelShowIfUnread|labelHide. "
                "message_list_visibility: show|hide."
            ),
            parallelizable=False,
            tags=("gmail_labels", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to create label.",
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Label name (use '/' for nesting, e.g. 'Work/Clients').",
                    "example": "Receipts",
                },
                "label_list_visibility": {
                    "type": "string",
                    "required": False,
                    "description": "labelShow / labelShowIfUnread / labelHide.",
                    "example": "labelShow",
                },
                "message_list_visibility": {
                    "type": "string",
                    "required": False,
                    "description": "show / hide.",
                    "example": "show",
                },
                "background_color": {
                    "type": "string",
                    "required": False,
                    "description": "Hex color (optional, requires text_color).",
                    "example": "",
                },
                "text_color": {
                    "type": "string",
                    "required": False,
                    "description": "Hex color (optional, requires background_color).",
                    "example": "",
                },
            },
            arg_map=lambda d: {
                "name": d["name"],
                "label_list_visibility": d.get("label_list_visibility", "labelShow"),
                "message_list_visibility": d.get("message_list_visibility", "show"),
                "background_color": d.get("background_color") or None,
                "text_color": d.get("text_color") or None,
            },
            display_param="name",
        ),
        client_op(
            "update_gmail_label",
            "update_label",
            description="Update (rename / recolor) a Gmail label.",
            parallelizable=False,
            tags=("gmail_labels",),
            unwrap_envelope=True,
            fail_message="Failed to update label.",
            input_schema={
                "label_id": {
                    "type": "string",
                    "required": True,
                    "description": "Label ID.",
                    "example": "",
                },
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "New name (optional).",
                    "example": "",
                },
                "label_list_visibility": {
                    "type": "string",
                    "required": False,
                    "description": "labelShow / labelShowIfUnread / labelHide.",
                    "example": "",
                },
                "message_list_visibility": {
                    "type": "string",
                    "required": False,
                    "description": "show / hide.",
                    "example": "",
                },
                "background_color": {
                    "type": "string",
                    "required": False,
                    "description": "Hex color (optional).",
                    "example": "",
                },
                "text_color": {
                    "type": "string",
                    "required": False,
                    "description": "Hex color (optional).",
                    "example": "",
                },
            },
            arg_map=lambda d: {
                "label_id": d["label_id"],
                "name": d.get("name") or None,
                "label_list_visibility": d.get("label_list_visibility") or None,
                "message_list_visibility": d.get("message_list_visibility") or None,
                "background_color": d.get("background_color") or None,
                "text_color": d.get("text_color") or None,
            },
            display_param="name",
        ),
        client_op(
            "delete_gmail_label",
            "delete_label",
            description="Delete a Gmail label (also removes it from all messages/threads).",
            destructive=True,  # permanent delete
            parallelizable=False,
            tags=("gmail_labels",),
            unwrap_envelope=True,
            fail_message="Failed to delete label.",
            input_schema={
                "label_id": {
                    "type": "string",
                    "required": True,
                    "description": "Label ID.",
                    "example": "",
                },
            },
            display_param="label_id",
        ),
        # ── Attachments + profile ────────────────────────────────────────
        client_op(
            "download_gmail_attachment",
            "download_attachment",
            description=(
                "Download a Gmail attachment to a local path. "
                "First call get_gmail with full_body=true to get the attachments list — "
                "each entry has attachment_id and filename. "
                "Pass save_to as a directory path and filename separately, or as a full file path."
            ),
            parallelizable=False,
            tags=("gmail_attachments", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to download attachment.",
            input_schema={
                "message_id": {
                    "type": "string",
                    "required": True,
                    "description": "Message ID.",
                    "example": "",
                },
                "attachment_id": {
                    "type": "string",
                    "required": True,
                    "description": "Attachment ID from get_gmail(full_body=true).attachments[].attachment_id.",
                    "example": "",
                },
                "save_to": {
                    "type": "string",
                    "required": True,
                    "description": "Local path to save to. May be a directory; use filename to set the file name.",
                    "example": "C:/Users/me/downloads/",
                },
                "filename": {
                    "type": "string",
                    "required": False,
                    "description": "Filename to use when save_to is a directory. Use the filename from get_gmail attachments list.",
                    "example": "invoice.pdf",
                },
            },
            display_param="save_to",
        ),
        client_op(
            "get_gmail_profile",
            "get_profile",
            description=(
                "Get the authenticated user's Gmail profile: email address, "
                "message/thread totals, historyId."
            ),
            tags=("gmail_mail", "gmail"),
            unwrap_envelope=True,
            fail_message="Failed to get profile.",
            input_schema={},
            display_param=None,
        ),
    ]
