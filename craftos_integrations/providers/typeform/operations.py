"""Typeform operations: schemas over TypeformClient.

No operation declares an ``account`` input: the host injects it.

Left out on purpose:

- Contacts, automations, pages and research studies: they are not in
  Typeform's public API for apps.
- Video and audio files of video questions: made on request, for editors.
- Embedding: a script for web pages, not a request.
- Billing, seats and roles: administration a person does.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._rest import param as _p
from .._shared import client_op

_FORM = _p("string", "Form title, link or id.", "Customer survey", True)
_QUESTION = _p("string", "Its text, id or ref.", "What is your email?", True)
_QUESTIONS = (
    "Each has question, type (short_text, long_text, multiple_choice, dropdown, "
    "yes_no, email, number, date, phone_number, website, rating, opinion_scale, nps, "
    "ranking, picture_choice, file_upload, contact_info, statement, group...), and "
    "where needed choices, required, description, or any Typeform property: steps, "
    "labels, allow_multiple_selection, allow_other_choice, randomize. A group has "
    "questions."
)
_QUESTION_LIST = [
    {"question": "What is your email?", "type": "email", "required": True},
    {
        "question": "What do you like most?",
        "type": "multiple_choice",
        "choices": ["Speed", "Price", "Support"],
        "allow_multiple_selection": True,
    },
    {"question": "Would you recommend us?", "type": "nps"},
]
_SPACE = _p("string", "Workspace name or id.", "Marketing", True)
_THEME = _p("string", "Theme name or id.", "Acme blue", True)
_LANGUAGE = _p("string", "Language code.", "ja", True)
_SINCE = _p("string", "Date or time.", "2027-01-01")
_UNTIL = _p("string", "Date (included) or time.", "2027-01-31")
_BEFORE = _p("string", "next from the previous answer.", "")
_LIMIT = _p("integer", "Results to return.", 25)
_COLORS = {
    "background": "#FFFFFF",
    "question": "#1A1A1A",
    "answer": "#0057FF",
    "button": "#0057FF",
}
_FONT = _p(
    "string", "Font, such as Karla, Lato, Montserrat, Open Sans or Raleway.", "Lato"
)
_CORNERS = _p("string", "none, small or large.", "small")
_IMAGE = _p(
    "string", "src from upload_typeform_image.", "https://images.typeform.com/images/x"
)

FORMS = "typeform_forms"
RESPONSES = "typeform_responses"
TRANSLATIONS = "typeform_translations"
WEBHOOKS = "typeform_webhooks"
WORKSPACES = "typeform_workspaces"
LOOKS = "typeform_looks"
MAIN = "typeform"


def _forms() -> List[Operation]:
    return [
        client_op(
            "list_typeforms",
            "list_forms",
            description="List or find forms by title or workspace, with their links.",
            tags=(FORMS, MAIN),
            input_schema={
                "words": _p("string", "Part of the title.", "survey"),
                "workspace": _p("string", "Workspace name or id.", "Marketing"),
                "limit": _LIMIT,
                "page": _p("integer", "next_page from the previous answer.", 1),
            },
        ),
        client_op(
            "get_typeform",
            "get_form",
            description="Get a form: link, questions, choices and screens.",
            tags=(FORMS, MAIN),
            input_schema={
                "form": _FORM,
                "whole": _p(
                    "boolean", "The full definition, with logic and layout.", False
                ),
            },
        ),
        client_op(
            "create_typeform",
            "create_form",
            description="Create a form and return its link. It is live at once.",
            tags=(FORMS, MAIN),
            parallelizable=False,
            input_schema={
                "title": _p("string", "Title.", "Customer survey", True),
                "questions": _p("array", _QUESTIONS, _QUESTION_LIST, True, "object"),
                "workspace": _p("string", "Workspace name or id.", "Marketing"),
                "theme": _p("string", "Theme name or id.", "Acme blue"),
                "welcome": _p(
                    "object",
                    "First screen: title, description, button_text.",
                    {"title": "Hello!", "button_text": "Start"},
                ),
                "ending": _p(
                    "object",
                    "Last screen: title, description, button_text, redirect_url.",
                    {"title": "Thank you!"},
                ),
                "hidden": _p("array", "Values that come in with the link.", ["source"]),
                "logic": _p(
                    "array",
                    "Typeform logic rules; they name questions by ref.",
                    [],
                    items="object",
                ),
                "language": _p("string", "Of buttons and hints: en, ja, de...", "en"),
                "public": _p("boolean", "false: the link does not work yet.", True),
            },
        ),
        client_op(
            "update_typeform",
            "update_form",
            description="Rename a form, open or close it, move it or change its look.",
            tags=(FORMS, MAIN),
            parallelizable=False,
            input_schema={
                "form": _FORM,
                "title": _p("string", "New title.", "Customer survey 2027"),
                "public": _p("boolean", "false closes the form.", True),
                "workspace": _p("string", "Workspace to move it to.", "Archive"),
                "theme": _p("string", "Theme name or id.", "Acme blue"),
                "share_title": _p("string", "Title when it is shared.", "Tell us"),
                "share_text": _p("string", "Text when it is shared.", "2 minutes"),
            },
        ),
        client_op(
            "add_typeform_questions",
            "add_questions",
            description="Add questions to a form.",
            tags=(FORMS, MAIN),
            parallelizable=False,
            input_schema={
                "form": _FORM,
                "questions": _p("array", _QUESTIONS, _QUESTION_LIST, True, "object"),
                "before": _p("string", "Put them before this question.", "Your name?"),
            },
        ),
        client_op(
            "update_typeform_question",
            "update_question",
            description="Change a question's text, choices or rules.",
            tags=(FORMS, MAIN),
            parallelizable=False,
            input_schema={
                "form": _FORM,
                "question": _QUESTION,
                "change": _p(
                    "object",
                    "The parts to change, as for a new question. choices is the whole "
                    "list.",
                    {"question": "Your work email?", "required": True},
                    True,
                ),
            },
        ),
        client_op(
            "delete_typeform_question",
            "delete_question",
            description="Delete a question with all answers to it.",
            tags=(FORMS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"form": _FORM, "question": _QUESTION},
        ),
        client_op(
            "replace_typeform_definition",
            "replace_definition",
            description=(
                "Replace a form's full definition, for logic, scores and layout. "
                "Questions left out are deleted with their answers."
            ),
            tags=(FORMS,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "form": _FORM,
                "definition": _p(
                    "object",
                    "All of it, from get_typeform with whole, changed.",
                    {
                        "title": "Customer survey",
                        "fields": [{"id": "a1", "type": "nps", "title": "Recommend?"}],
                    },
                    True,
                ),
            },
        ),
        client_op(
            "copy_typeform",
            "copy_form",
            description="Copy a form without its responses.",
            tags=(FORMS, MAIN),
            parallelizable=False,
            input_schema={
                "form": _FORM,
                "title": _p("string", "Title of the copy.", "Customer survey B", True),
                "workspace": _p("string", "Workspace name or id.", "Marketing"),
            },
        ),
        client_op(
            "delete_typeform",
            "delete_form",
            description="Delete a form with all its responses for good.",
            tags=(FORMS, MAIN),
            parallelizable=False,
            destructive=True,
            input_schema={"form": _FORM},
        ),
        client_op(
            "get_typeform_messages",
            "get_messages",
            description="Get the texts of a form's buttons, hints and errors.",
            tags=(FORMS,),
            input_schema={"form": _FORM},
        ),
        client_op(
            "update_typeform_messages",
            "update_messages",
            description="Change texts of a form's buttons, hints and errors.",
            tags=(FORMS,),
            parallelizable=False,
            input_schema={
                "form": _FORM,
                "messages": _p(
                    "object",
                    "Names from get_typeform_messages and new texts.",
                    {"label.button.submit": "Send"},
                    True,
                ),
            },
        ),
    ]


def _responses() -> List[Operation]:
    return [
        client_op(
            "list_typeform_responses",
            "list_responses",
            description=(
                "Read the responses of a form, newest first, or save all of them as CSV."
            ),
            tags=(RESPONSES, MAIN),
            local_paths=("save_to",),
            input_schema={
                "form": _FORM,
                "words": _p("string", "Words in the answers.", "refund"),
                "since": _SINCE,
                "until": _UNTIL,
                "kind": _p(
                    "string", "completed (default), partial or started.", "completed"
                ),
                "limit": _LIMIT,
                "before": _BEFORE,
                "save_to": _p(
                    "string", "Folder: saves all as CSV.", "C:/Users/me/Downloads"
                ),
            },
        ),
        client_op(
            "find_typeform_responses",
            "find_responses",
            description="Find responses by their answers, hidden values or tags.",
            tags=(RESPONSES, MAIN),
            input_schema={
                "form": _FORM,
                "answers": _p(
                    "object",
                    "Question and answer. A list means any of them.",
                    {"What do you like most?": ["Speed", "Price"]},
                ),
                "hidden": _p("object", "Hidden value.", {"source": "newsletter"}),
                "tags": _p("array", "Any of these tags.", ["follow-up"]),
                "since": _SINCE,
                "until": _UNTIL,
                "words": _p("string", "An exact phrase.", "too slow"),
                "limit": _LIMIT,
                "before": _BEFORE,
            },
        ),
        client_op(
            "summarize_typeform_responses",
            "summarize_responses",
            description=(
                "Count the answers of a form: choices, averages, NPS, and examples of "
                "texts."
            ),
            tags=(RESPONSES, MAIN),
            input_schema={"form": _FORM, "since": _SINCE, "until": _UNTIL},
        ),
        client_op(
            "delete_typeform_responses",
            "delete_responses",
            description="Delete responses for good.",
            tags=(RESPONSES,),
            parallelizable=False,
            destructive=True,
            input_schema={
                "form": _FORM,
                "response_ids": _p(
                    "array", "Up to 1,000.", ["21085286190ffad1248d17c4135ee56f"], True
                ),
            },
        ),
        client_op(
            "download_typeform_files",
            "download_files",
            description="Save the files people uploaded: all as a zip, or one.",
            tags=(RESPONSES, MAIN),
            local_paths=("folder",),
            input_schema={
                "form": _FORM,
                "folder": _p("string", "Folder.", "C:/Users/me/Downloads", True),
                "file_url": _p(
                    "string",
                    "Only this file: the address in the answer.",
                    "https://api.typeform.com/forms/u6nXL7/responses/r1/fields/f1/files/cv.pdf",
                ),
            },
        ),
    ]


def _translations() -> List[Operation]:
    return [
        client_op(
            "list_typeform_translations",
            "list_translations",
            description="List the languages of a form and what is translated.",
            tags=(TRANSLATIONS,),
            input_schema={"form": _FORM},
        ),
        client_op(
            "get_typeform_translation",
            "get_translation",
            description="Get a form's texts in one language, or those to translate.",
            tags=(TRANSLATIONS,),
            input_schema={
                "form": _FORM,
                "language": _p("string", "Language code. main: the original.", "main"),
            },
        ),
        client_op(
            "translate_typeform",
            "translate_form",
            description="Let Typeform translate a form into a language.",
            tags=(TRANSLATIONS, MAIN),
            parallelizable=False,
            input_schema={"form": _FORM, "language": _LANGUAGE},
        ),
        client_op(
            "update_typeform_translation",
            "update_translation",
            description="Set a form's texts in one language. Send all of them.",
            tags=(TRANSLATIONS,),
            parallelizable=False,
            input_schema={
                "form": _FORM,
                "language": _LANGUAGE,
                "translation": _p(
                    "object",
                    "From get_typeform_translation, with the new texts.",
                    {"fields": [{"id": "a1", "title": "メールアドレス"}]},
                    True,
                ),
            },
        ),
        client_op(
            "delete_typeform_translation",
            "delete_translation",
            description="Delete a language of a form.",
            tags=(TRANSLATIONS,),
            parallelizable=False,
            destructive=True,
            input_schema={"form": _FORM, "language": _LANGUAGE},
        ),
    ]


def _webhooks() -> List[Operation]:
    tag = _p("string", "Its name.", "crm", True)
    return [
        client_op(
            "list_typeform_webhooks",
            "list_webhooks",
            description="List the webhooks of a form.",
            tags=(WEBHOOKS,),
            input_schema={"form": _FORM},
        ),
        client_op(
            "set_typeform_webhook",
            "set_webhook",
            description="Create a webhook for a form's responses, or change it.",
            tags=(WEBHOOKS,),
            parallelizable=False,
            input_schema={
                "form": _FORM,
                "tag": tag,
                "url": _p("string", "Public https address.", "https://example.com/tf"),
                "enabled": _p("boolean", "false switches it off.", True),
                "secret": _p("string", "Signs what is sent.", "s3cret"),
                "partial_too": _p("boolean", "Also unfinished responses.", False),
            },
        ),
        client_op(
            "delete_typeform_webhook",
            "delete_webhook",
            description="Delete a webhook.",
            tags=(WEBHOOKS,),
            parallelizable=False,
            destructive=True,
            input_schema={"form": _FORM, "tag": tag},
        ),
    ]


def _workspaces() -> List[Operation]:
    return [
        client_op(
            "get_typeform_account",
            "get_account",
            description="Show the signed-in user and their workspaces.",
            tags=(WORKSPACES, MAIN),
            input_schema={},
        ),
        client_op(
            "list_typeform_workspaces",
            "list_workspaces",
            description="List workspaces and how many forms they hold.",
            tags=(WORKSPACES, MAIN),
            input_schema={},
        ),
        client_op(
            "create_typeform_workspace",
            "create_workspace",
            description="Create a workspace.",
            tags=(WORKSPACES,),
            parallelizable=False,
            input_schema={"name": _p("string", "Name.", "Marketing", True)},
        ),
        client_op(
            "rename_typeform_workspace",
            "rename_workspace",
            description="Rename a workspace.",
            tags=(WORKSPACES,),
            parallelizable=False,
            input_schema={
                "workspace": _SPACE,
                "name": _p("string", "New name.", "Marketing 2027", True),
            },
        ),
        client_op(
            "set_typeform_workspace_member",
            "set_workspace_member",
            description="Share a workspace with a person, or stop sharing it.",
            tags=(WORKSPACES,),
            parallelizable=False,
            input_schema={
                "workspace": _SPACE,
                "email": _p("string", "Email.", "ada@acme.com", True),
                "role": _p("string", "owner, member (default) or viewer.", "member"),
                "member": _p("boolean", "false takes the person out.", True),
            },
        ),
        client_op(
            "delete_typeform_workspace",
            "delete_workspace",
            description="Delete a workspace with all forms and responses in it.",
            tags=(WORKSPACES,),
            parallelizable=False,
            destructive=True,
            input_schema={"workspace": _SPACE},
        ),
    ]


def _looks() -> List[Operation]:
    return [
        client_op(
            "list_typeform_themes",
            "list_themes",
            description="List themes with their colors and fonts.",
            tags=(LOOKS, MAIN),
            input_schema={},
        ),
        client_op(
            "create_typeform_theme",
            "create_theme",
            description="Create a theme for forms.",
            tags=(LOOKS,),
            parallelizable=False,
            input_schema={
                "name": _p("string", "Name.", "Acme blue", True),
                "colors": _p(
                    "object", "background, question, answer, button.", _COLORS, True
                ),
                "font": _FONT,
                "rounded_corners": _CORNERS,
                "background_image": _IMAGE,
            },
        ),
        client_op(
            "update_typeform_theme",
            "update_theme",
            description="Change a theme. All forms with it change too.",
            tags=(LOOKS,),
            parallelizable=False,
            input_schema={
                "theme": _THEME,
                "name": _p("string", "New name.", "Acme dark"),
                "colors": _p(
                    "object", "Only the ones to change.", {"button": "#111111"}
                ),
                "font": _FONT,
                "rounded_corners": _CORNERS,
                "background_image": _IMAGE,
            },
        ),
        client_op(
            "delete_typeform_theme",
            "delete_theme",
            description="Delete a theme.",
            tags=(LOOKS,),
            parallelizable=False,
            destructive=True,
            input_schema={"theme": _THEME},
        ),
        client_op(
            "list_typeform_images",
            "list_images",
            description="List the uploaded pictures.",
            tags=(LOOKS,),
            input_schema={},
        ),
        client_op(
            "upload_typeform_image",
            "upload_image",
            description="Upload a picture for questions, screens or themes.",
            tags=(LOOKS,),
            parallelizable=False,
            local_paths=("file",),
            input_schema={"file": _p("string", "Path.", "C:/Users/me/logo.png", True)},
        ),
        client_op(
            "delete_typeform_image",
            "delete_image",
            description="Delete an uploaded picture.",
            tags=(LOOKS,),
            parallelizable=False,
            destructive=True,
            input_schema={"image_id": _p("string", "Image id.", "MJbqWbZLbWqK", True)},
        ),
    ]


def build_operations() -> List[Operation]:
    return [
        *_forms(),
        *_responses(),
        *_translations(),
        *_webhooks(),
        *_workspaces(),
        *_looks(),
    ]
