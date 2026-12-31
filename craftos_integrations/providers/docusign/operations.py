"""Docusign operations: schemas over DocusignClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Signing for the user: a signature is the person's own act. The agent gives
  the link to the page.
- Users, groups, permissions, brands, billing, password rules, ID checks,
  signing groups and seals: administration a person does.
- Connect (events): it needs a public address.
- Embedded signing pages, HTML documents, comments, locks, workflow steps and
  purging: for apps that build Docusign into their own pages.
- The address book: Docusign has no request that lists it.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_ENVELOPE = _p("string", "Envelope id.", "93be49ab-1f2c-4d5e-8a7b-f752070d71ec", True)
_ENVELOPES = _p(
    "array", "Envelope ids.", ["93be49ab-1f2c-4d5e-8a7b-f752070d71ec"], True
)
_TEMPLATE = _p("string", "Template name or id.", "NDA", True)
_RECIPIENT = _p("string", "recipient_id from list_docusign_recipients.", "1", True)
_POWERFORM = _p("string", "PowerForm id.", "26bbc6f4-8d3a-4c5b-9e1f-2a3b4c5d6e7f", True)
_LIMIT = _p("integer", "Results to return (max 100).", 25)
_NEXT = _p("integer", "next_page from the previous answer.", 0)
_FILES = _p("array", "Paths: PDF, Word, images...", ["C:/Users/me/contract.pdf"], True)
_FOLDER = _p("string", "Local folder.", "C:/Users/me/Downloads", True)
_MESSAGE = _p("string", "Text of the email.", "Please sign by Friday.")
_FIELD_HELP = (
    "fields: type (signature, initials, date_signed, name, company, title, text, "
    "checkbox, dropdown, attachment) and a place: at_text (words in the document, with "
    "dx, dy in pixels) or document, page, x, y (72 to an inch, from the top left). "
    "Also label, value, required, options, width"
)
_FIELD_LIST = [
    {"type": "signature", "at_text": "Signature:", "dx": 70},
    {"type": "date_signed", "at_text": "Date:", "dx": 40},
]
_SIGNER_LIST = [
    {"name": "Ada Lovelace", "email": "ada@acme.com", "fields": _FIELD_LIST}
]
_SIGNERS = (
    "name, email, and optionally order (1 signs before 2), note, access_code and "
    f"{_FIELD_HELP}. Without fields the person places the signature."
)
_COPIES = _p(
    "array",
    "People who get a copy: name, email.",
    [{"name": "Bob Stone", "email": "bob@acme.com"}],
    items="object",
)
_TIMES = {
    "expires_in_days": _p("integer", "Then it can no longer be signed.", 30),
    "remind_after_days": _p("integer", "First reminder.", 3),
    "remind_every_days": _p("integer", "Then again.", 5),
}
_SENDING = {
    "draft": _p("boolean", "Only save it, send nothing.", False),
    "send_at": _p("string", "Send later: date and time.", "2027-01-15T09:00"),
    **_TIMES,
}

ENVELOPES = "docusign_envelopes"
DOCUMENTS = "docusign_documents"
RECIPIENTS = "docusign_recipients"
TEMPLATES = "docusign_templates"
FOLDERS = "docusign_folders"
POWERFORMS = "docusign_powerforms"
BULK = "docusign_bulk_send"
ACCOUNT = "docusign_account"
MAIN = "docusign"


def _envelopes() -> List[Operation]:
    return [
        client_op(
            "list_docusign_envelopes",
            "list_envelopes",
            description=(
                "List or find envelopes by words, status, date or folder, or those that "
                "wait for the user's own signature. Shows who has signed."
            ),
            tags=(ENVELOPES, MAIN),
            input_schema={
                "words": _p("string", "Subject, name or email.", "Acme"),
                "status": _p(
                    "string",
                    "created (draft), sent, delivered (opened), completed, declined, "
                    "voided...",
                    "sent",
                ),
                "waiting_for_me": _p("boolean", "Only what the user must sign.", False),
                "since": _p("string", "Date. Default: a year ago.", "2027-01-01"),
                "until": _p("string", "Date, included.", "2027-01-31"),
                "folder": _p("string", "Folder name or id.", "Contracts"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "get_docusign_envelope",
            "get_envelope",
            description="Get an envelope: people and their status, documents, dates.",
            tags=(ENVELOPES, MAIN),
            input_schema={"envelope_id": _ENVELOPE},
        ),
        client_op(
            "send_docusign_envelope",
            "send_envelope",
            description="Send files for signature, or save them as a draft.",
            tags=(ENVELOPES, MAIN),
            parallelizable=False,
            local_paths=("files",),
            input_schema={
                "subject": _p("string", "Subject (max 100).", "Contract Acme", True),
                "files": _FILES,
                "signers": _p("array", _SIGNERS, _SIGNER_LIST, True, "object"),
                "message": _MESSAGE,
                "copies": _COPIES,
                **_SENDING,
            },
        ),
        client_op(
            "send_docusign_template",
            "send_template",
            description="Send a template for signature, with its fields filled in.",
            tags=(ENVELOPES, TEMPLATES, MAIN),
            parallelizable=False,
            input_schema={
                "template": _TEMPLATE,
                "people": _p(
                    "array",
                    "role (from get_docusign_template), name, email, and values by "
                    "field label.",
                    [
                        {
                            "role": "Client",
                            "name": "Ada Lovelace",
                            "email": "ada@acme.com",
                            "values": {"Company": "Acme"},
                        }
                    ],
                    True,
                    "object",
                ),
                "subject": _p("string", "Instead of the template's.", "NDA with Acme"),
                "message": _MESSAGE,
                **_SENDING,
            },
        ),
        client_op(
            "send_docusign_draft",
            "send_draft",
            description="Send a draft envelope.",
            tags=(ENVELOPES, MAIN),
            parallelizable=False,
            input_schema={"envelope_id": _ENVELOPE},
        ),
        client_op(
            "update_docusign_envelope",
            "update_envelope",
            description="Change an envelope's subject, text, expiry or reminders.",
            tags=(ENVELOPES,),
            parallelizable=False,
            input_schema={
                "envelope_id": _ENVELOPE,
                "subject": _p("string", "New subject.", "Contract Acme, new version"),
                "message": _MESSAGE,
                **_TIMES,
            },
        ),
        client_op(
            "resend_docusign_envelope",
            "resend_envelope",
            description="Send the signing email again to those who have not signed.",
            tags=(ENVELOPES, MAIN),
            parallelizable=False,
            input_schema={"envelope_id": _ENVELOPE},
        ),
        client_op(
            "cancel_docusign_envelope",
            "cancel_envelope",
            description="Void an envelope that is under way. All people are told why.",
            tags=(ENVELOPES, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={
                "envelope_id": _ENVELOPE,
                "reason": _p(
                    "string", "Reason, sent to all.", "The price changed", True
                ),
            },
        ),
        client_op(
            "delete_docusign_envelopes",
            "delete_envelopes",
            description=(
                "Move envelopes to the Deleted folder. Those under way are voided."
            ),
            tags=(ENVELOPES, FOLDERS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"envelope_ids": _ENVELOPES},
        ),
        client_op(
            "get_docusign_link",
            "get_envelope_link",
            description=(
                "Get a link that opens an envelope in Docusign for the user, to sign, "
                "finish or read it. Only for the user: it signs them in."
            ),
            tags=(ENVELOPES, ACCOUNT, MAIN),
            input_schema={
                "envelope_id": _p(
                    "string",
                    "Envelope; the start page when left out.",
                    "93be49ab-1f2c-4d5e-8a7b-f752070d71ec",
                )
            },
        ),
        client_op(
            "get_docusign_history",
            "get_history",
            description="Show who opened, signed or changed an envelope, and when.",
            tags=(ENVELOPES,),
            input_schema={"envelope_id": _ENVELOPE},
        ),
        client_op(
            "get_docusign_answers",
            "get_answers",
            description="Get what the people typed into an envelope's fields.",
            tags=(ENVELOPES, MAIN),
            input_schema={"envelope_id": _ENVELOPE},
        ),
    ]


def _documents() -> List[Operation]:
    return [
        client_op(
            "list_docusign_documents",
            "list_documents",
            description="List the documents of an envelope.",
            tags=(DOCUMENTS,),
            input_schema={"envelope_id": _ENVELOPE},
        ),
        client_op(
            "download_docusign_documents",
            "download_documents",
            description="Save an envelope's documents to a local folder.",
            tags=(DOCUMENTS, MAIN),
            local_paths=("folder",),
            input_schema={
                "envelope_id": _ENVELOPE,
                "folder": _FOLDER,
                "document": _p(
                    "string",
                    "combined (one PDF, default), archive (zip), certificate, or a "
                    "document id.",
                    "combined",
                ),
                "with_certificate": _p(
                    "boolean", "Add the certificate to the combined PDF.", True
                ),
                "name": _p("string", "File name.", "Contract Acme signed"),
            },
        ),
        client_op(
            "add_docusign_documents",
            "add_documents",
            description="Add files to a draft envelope.",
            tags=(DOCUMENTS,),
            parallelizable=False,
            local_paths=("files",),
            input_schema={"envelope_id": _ENVELOPE, "files": _FILES},
        ),
        client_op(
            "delete_docusign_documents",
            "delete_documents",
            description="Delete documents from a draft envelope.",
            tags=(DOCUMENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "envelope_id": _ENVELOPE,
                "document_ids": _p("array", "Document ids.", ["2"], True),
            },
        ),
    ]


def _recipients() -> List[Operation]:
    return [
        client_op(
            "list_docusign_recipients",
            "list_recipients",
            description="List an envelope's people with their fields and status.",
            tags=(RECIPIENTS,),
            input_schema={"envelope_id": _ENVELOPE},
        ),
        client_op(
            "add_docusign_recipients",
            "add_recipients",
            description="Add people to an envelope.",
            tags=(RECIPIENTS,),
            parallelizable=False,
            input_schema={
                "envelope_id": _ENVELOPE,
                "signers": _p("array", _SIGNERS, _SIGNER_LIST, items="object"),
                "copies": _COPIES,
            },
        ),
        client_op(
            "update_docusign_recipient",
            "update_recipient",
            description=(
                "Correct a person's name, email, order or note. A new name or email is "
                "sent to them at once."
            ),
            tags=(RECIPIENTS, MAIN),
            parallelizable=False,
            input_schema={
                "envelope_id": _ENVELOPE,
                "recipient_id": _RECIPIENT,
                "name": _p("string", "New name.", "Ada King"),
                "email": _p("string", "New email.", "ada.king@acme.com"),
                "order": _p("integer", "New place in the order.", 2),
                "note": _p("string", "Note only this person sees.", "See page 3"),
                "access_code": _p("string", "Code they must type first.", "4711"),
            },
        ),
        client_op(
            "delete_docusign_recipient",
            "delete_recipient",
            description="Take a person off an envelope.",
            tags=(RECIPIENTS,),
            parallelizable=False,
            destructive=True,
            input_schema={"envelope_id": _ENVELOPE, "recipient_id": _RECIPIENT},
        ),
        client_op(
            "add_docusign_fields",
            "add_fields",
            description="Add fields for a person of an envelope.",
            tags=(RECIPIENTS,),
            parallelizable=False,
            input_schema={
                "envelope_id": _ENVELOPE,
                "recipient_id": _RECIPIENT,
                "fields": _p("array", f"{_FIELD_HELP}.", _FIELD_LIST, True, "object"),
            },
        ),
    ]


def _templates() -> List[Operation]:
    return [
        client_op(
            "list_docusign_templates",
            "list_templates",
            description="List or find templates by name.",
            tags=(TEMPLATES, MAIN),
            input_schema={
                "words": _p("string", "Part of the name.", "NDA"),
                "folder": _p("string", "Template folder name or id.", "Sales"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "get_docusign_template",
            "get_template",
            description="Get a template: roles, fields to fill in, and documents.",
            tags=(TEMPLATES, MAIN),
            input_schema={"template": _TEMPLATE},
        ),
        client_op(
            "create_docusign_template",
            "create_template",
            description="Create a template from files, with roles instead of people.",
            tags=(TEMPLATES,),
            parallelizable=False,
            local_paths=("files",),
            input_schema={
                "name": _p("string", "Name.", "NDA", True),
                "files": _FILES,
                "roles": _p(
                    "array",
                    f"Who signs: role (a name for the part), order and {_FIELD_HELP}.",
                    [{"role": "Client", "fields": _FIELD_LIST}],
                    True,
                    "object",
                ),
                "subject": _p("string", "Subject of the email.", "Please sign the NDA"),
                "message": _MESSAGE,
                "description": _p("string", "What it is for.", "For new clients"),
                "copies": _p(
                    "array",
                    "Roles that get a copy: role.",
                    [{"role": "Manager"}],
                    items="object",
                ),
            },
        ),
        client_op(
            "update_docusign_template",
            "update_template",
            description="Change a template's name, subject, text or description.",
            tags=(TEMPLATES,),
            parallelizable=False,
            input_schema={
                "template": _TEMPLATE,
                "name": _p("string", "New name.", "NDA 2027"),
                "subject": _p("string", "New subject.", "Please sign the NDA"),
                "message": _MESSAGE,
                "description": _p("string", "New description.", "For new clients"),
            },
        ),
        client_op(
            "delete_docusign_template",
            "delete_template",
            description="Move a template to the Deleted folder.",
            tags=(TEMPLATES,),
            parallelizable=False,
            destructive=True,
            input_schema={"template": _TEMPLATE},
        ),
        client_op(
            "download_docusign_template",
            "download_template",
            description="Save a template's documents as one PDF.",
            tags=(TEMPLATES,),
            local_paths=("folder",),
            input_schema={"template": _TEMPLATE, "folder": _FOLDER},
        ),
    ]


def _folders() -> List[Operation]:
    return [
        client_op(
            "list_docusign_folders",
            "list_folders",
            description="List the folders for envelopes, or for templates.",
            tags=(FOLDERS,),
            input_schema={
                "templates": _p("boolean", "Folders for templates instead.", False)
            },
        ),
        client_op(
            "move_docusign_envelopes",
            "move_envelopes",
            description="Move envelopes into a folder.",
            tags=(FOLDERS,),
            parallelizable=False,
            input_schema={
                "envelope_ids": _ENVELOPES,
                "folder": _p("string", "Folder name, path or id.", "Contracts", True),
            },
        ),
    ]


def _powerforms() -> List[Operation]:
    return [
        client_op(
            "list_docusign_powerforms",
            "list_powerforms",
            description="List PowerForms: links from which anybody can sign a template.",
            tags=(POWERFORMS,),
            input_schema={
                "words": _p("string", "Part of the name.", "Waiver"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
        client_op(
            "create_docusign_powerform",
            "create_powerform",
            description="Create a link from which anybody can sign a template.",
            tags=(POWERFORMS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Visitor waiver", True),
                "template": _TEMPLATE,
                "instructions": _p("string", "Text on the page.", "Fill in and sign."),
                "subject": _p("string", "Subject of the email.", "Your waiver"),
                "check_email": _p(
                    "boolean", "Check the person's email before they sign.", True
                ),
            },
        ),
        client_op(
            "set_docusign_powerform_active",
            "set_powerform_active",
            description="Switch a PowerForm on or off.",
            tags=(POWERFORMS,),
            parallelizable=False,
            input_schema={
                "powerform_id": _POWERFORM,
                "active": _p("boolean", "false switches it off.", True),
            },
        ),
        client_op(
            "delete_docusign_powerform",
            "delete_powerform",
            description="Delete a PowerForm. Its link stops working.",
            tags=(POWERFORMS,),
            parallelizable=False,
            destructive=True,
            input_schema={"powerform_id": _POWERFORM},
        ),
        client_op(
            "get_docusign_powerform_answers",
            "get_powerform_answers",
            description="Get what people typed into a PowerForm.",
            tags=(POWERFORMS,),
            input_schema={
                "powerform_id": _POWERFORM,
                "since": _p("string", "Date.", "2027-01-01"),
                "until": _p("string", "Date, included.", "2027-01-31"),
            },
        ),
    ]


def _bulk() -> List[Operation]:
    return [
        client_op(
            "bulk_send_docusign_template",
            "bulk_send",
            description="Send a template to many people, each in their own envelope.",
            tags=(BULK,),
            parallelizable=False,
            input_schema={
                "template": _TEMPLATE,
                "people": _p(
                    "array",
                    "name, email, and values by field label.",
                    [{"name": "Ada", "email": "ada@acme.com", "values": {"Desk": "4"}}],
                    True,
                    "object",
                ),
                "name": _p("string", "Name of the batch.", "Policy 2027", True),
                "role": _p("string", "Role the people take.", "Employee"),
                "also": _p(
                    "array",
                    "In every envelope: role, name, email.",
                    [{"role": "HR", "name": "Bob Stone", "email": "bob@acme.com"}],
                    items="object",
                ),
            },
        ),
        client_op(
            "list_docusign_bulk_sends",
            "list_bulk_sends",
            description="List the bulk sends of the last year.",
            tags=(BULK,),
            input_schema={"limit": _LIMIT, "page": _NEXT},
        ),
        client_op(
            "get_docusign_bulk_send",
            "get_bulk_send",
            description="Get a bulk send: sent, waiting, signed and failed envelopes.",
            tags=(BULK,),
            input_schema={
                "batch_id": _p(
                    "string", "Batch id.", "5e2a1b3c-4d5e-6f70-8192-a3b4c5d6e7f8", True
                )
            },
        ),
    ]


def _account() -> List[Operation]:
    return [
        client_op(
            "get_docusign_account",
            "get_account",
            description="Show the user, the account and how many envelopes are left.",
            tags=(ACCOUNT, MAIN),
            input_schema={},
        ),
        client_op(
            "list_docusign_users",
            "list_users",
            description="List or find the users of the Docusign account.",
            tags=(ACCOUNT,),
            input_schema={
                "words": _p("string", "Part of a name or email.", "ada"),
                "limit": _LIMIT,
                "page": _NEXT,
            },
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_envelopes(),
        *_documents(),
        *_recipients(),
        *_templates(),
        *_folders(),
        *_powerforms(),
        *_bulk(),
        *_account(),
    ]
