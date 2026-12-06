"""Evernote operations: the agent-facing surface of Evernote's hosted API.

Sets: ``evernote_notes`` (write, read, edit, organize, trash),
``evernote_search``, ``evernote_notebooks``, ``evernote_spaces``,
``evernote_tags``, ``evernote_tasks`` and ``evernote_attachments``. The
``evernote`` umbrella holds the everyday set.

Ids: notes, notebooks, Spaces, tags and tasks are addressed by GUID. Search
first (``search_evernote_notes``, ``list_evernote_notebooks``,
``list_evernote_tags``) instead of guessing. A pasted note link
(``evernote:///view/…``) opens with ``get_evernote_note``, whose result
carries the note's GUID.

Composite operations do in one step what Evernote's tools split in two:
``create_evernote_note`` creates the note and writes its body,
``create_evernote_task`` creates the task and sets its due date and
priority, ``create_evernote_tag`` creates and nests a tag, and
``attach_file_to_evernote_note`` runs the whole upload flow.

Intentionally NOT exposed:
- Permanent deletion (expunge) and notebook or tag deletion: Evernote's
  hosted API does not offer them; delete moves a note to the trash.
- Sharing, reminders, note history and Space membership: not in the API.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._shared import client_op

_NOTE_ID = {
    "type": "string",
    "required": True,
    "description": "Note GUID from a search result.",
    "example": "8a1b5c2d-3e4f-5a6b-7c8d-9e0f1a2b3c4d",
}
_NOTE_IDS = {
    "type": "array",
    "items": {"type": "string"},
    "required": True,
    "description": "Note GUIDs.",
    "example": ["8a1b5c2d-3e4f-5a6b-7c8d-9e0f1a2b3c4d"],
}
_NOTEBOOK_ID = {
    "type": "string",
    "required": True,
    "description": "Notebook GUID from list_evernote_notebooks.",
    "example": "3c9e7f10-5b2a-4d8e-9f61-7a0c2b4d6e8f",
}
_SPACE_ID = {
    "type": "string",
    "required": True,
    "description": "Space GUID from list_evernote_spaces (or a notebook's workspaceId).",
    "example": "f2d4b6a8-1c3e-4a5b-8d7f-9e1a3c5b7d9f",
}
_TAG_ID = {
    "type": "string",
    "required": True,
    "description": "Tag GUID from list_evernote_tags.",
    "example": "5e7a9c1b-2d4f-4b6a-8c0e-1f3a5b7d9c2e",
}
_TASK_ID = {
    "type": "string",
    "required": True,
    "description": "Task GUID from search_evernote_tasks or a note's tasks list.",
    "example": "a4c6e8f0-2b4d-4f6a-9c1e-3d5f7b9a1c3e",
}
_TAG_IDS = {
    "type": "array",
    "items": {"type": "string"},
    "required": False,
    "description": "Tag GUIDs.",
    "example": ["5e7a9c1b-2d4f-4b6a-8c0e-1f3a5b7d9c2e"],
}
_TEXT = {
    "type": "string",
    "required": False,
    "description": (
        "Body as plain text or Markdown (headings, lists, - [ ] checkboxes, "
        "**bold**, *italic*, links, code)."
    ),
    "example": "## Agenda\n- Budget\n- [ ] Send the deck",
}
_ENML = {
    "type": "string",
    "required": False,
    "description": "Body as an ENML fragment instead of text (Evernote's XHTML; escape & and <).",
    "example": "<p>See you tomorrow.</p>",
}
_QUERY = {
    "type": "string",
    "required": False,
    "description": "Name filter (case-insensitive part of the name). Empty lists all.",
    "example": "",
}
_LIMIT = {
    "type": "integer",
    "required": False,
    "description": "Most results to return.",
    "example": 20,
}
_EXTRA = {
    "type": "object",
    "required": False,
    "description": (
        "More Evernote fields by their exact Evernote names, for options not "
        "listed here (a failed call lists the accepted names)."
    ),
    "example": {},
}
_DUE_DATE = {
    "type": "string",
    "required": False,
    "description": "Due date and time, ISO 8601 with an offset.",
    "example": "2026-12-10T17:00:00+09:00",
}
_PRIORITY = {
    "type": "string",
    "required": False,
    "description": "high, medium, low or none.",
    "example": "high",
}
_TASK_FILTERS = {
    "status": {
        "type": "string",
        "required": False,
        "description": "open (default) or completed (completed covers the last 30 days unless dated).",
        "example": "open",
    },
    "due_from": {
        "type": "string",
        "required": False,
        "description": "Due on or after (completion date for completed tasks), ISO 8601 with offset.",
        "example": "2026-12-01T00:00:00+09:00",
    },
    "due_to": {
        "type": "string",
        "required": False,
        "description": "Due on or before, ISO 8601 with offset.",
        "example": "2026-12-31T23:59:59+09:00",
    },
    "priority": {
        **_PRIORITY,
        "description": "Only this priority: high, medium, low or none.",
    },
    "flagged": {
        "type": "boolean",
        "required": False,
        "description": "Only flagged (true) or unflagged (false) tasks.",
        "example": True,
    },
    "text": {
        "type": "string",
        "required": False,
        "description": "Words in the task label.",
        "example": "invoice",
    },
    "note_id": {
        **_NOTE_ID,
        "required": False,
        "description": "Only tasks in this note.",
    },
    "cursor": {
        "type": "string",
        "required": False,
        "description": "nextCursor from the previous page (50 tasks per page).",
        "example": "",
    },
}


def build_operations() -> List[Operation]:
    return [
        # ── evernote_notes ──────────────────────────────────────────────
        client_op(
            "create_evernote_note",
            "create_note",
            description=(
                "Create a note with its title and body in one step. Goes to the "
                "default notebook unless notebook_id or space_id is given. "
                "Returns the noteId."
            ),
            destructive=False,
            parallelizable=False,
            tags=("evernote_notes", "evernote"),
            input_schema={
                "title": {
                    "type": "string",
                    "required": True,
                    "description": "Note title.",
                    "example": "Meeting notes 6 Dec",
                },
                "text": _TEXT,
                "enml": _ENML,
                "notebook_id": {**_NOTEBOOK_ID, "required": False},
                "space_id": {
                    **_SPACE_ID,
                    "required": False,
                    "description": "Put the note directly in this Space instead of a notebook.",
                },
                "tag_ids": _TAG_IDS,
            },
            display_param="title",
        ),
        client_op(
            "get_evernote_note",
            "get_note",
            description=(
                "Get a note in full: title, body as ENML, notebook, tags, tasks, "
                "attachments and dates. Use read_evernote_note_text for plain text."
            ),
            tags=("evernote_notes", "evernote"),
            input_schema={
                "note_id": {
                    **_NOTE_ID,
                    "description": "Note GUID, or a note link the user pasted.",
                }
            },
            display_param="note_id",
        ),
        client_op(
            "read_evernote_note_text",
            "read_note_text",
            description=(
                "Read a note as plain text (lists, checkboxes and links kept), "
                "with its title, tags, tasks and attachments."
            ),
            tags=("evernote_notes", "evernote"),
            input_schema={"note_id": _NOTE_ID},
            display_param="note_id",
        ),
        client_op(
            "append_to_evernote_note",
            "append_to_note",
            description=(
                "Add text or Markdown to the end of a note (or the start with "
                "at_start). The rest of the note is left untouched."
            ),
            parallelizable=False,
            tags=("evernote_notes", "evernote"),
            input_schema={
                "note_id": _NOTE_ID,
                "text": _TEXT,
                "enml": _ENML,
                "at_start": {
                    "type": "boolean",
                    "required": False,
                    "description": "Add at the start of the note instead of the end.",
                    "example": False,
                },
            },
            display_param="note_id",
        ),
        client_op(
            "edit_evernote_note",
            "edit_note",
            description=(
                "Change part of a note's body in ENML: mode append, prepend, or "
                "replace (swaps one exact unique 'find' snippet copied from "
                "get_evernote_note; empty content removes it). Can also set the title."
            ),
            parallelizable=False,
            tags=("evernote_notes", "evernote"),
            input_schema={
                "note_id": _NOTE_ID,
                "mode": {
                    "type": "string",
                    "required": False,
                    "description": "append, prepend or replace.",
                    "example": "replace",
                },
                "content": {
                    "type": "string",
                    "required": False,
                    "description": "ENML fragment to add, or the replacement for find.",
                    "example": "<li>Buy oat milk</li>",
                },
                "find": {
                    "type": "string",
                    "required": False,
                    "description": "For replace: the exact ENML to replace, copied byte for byte from the note.",
                    "example": "<li>Buy milk</li>",
                },
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "New title.",
                    "example": "",
                },
            },
            display_param="note_id",
        ),
        client_op(
            "rename_evernote_note",
            "rename_note",
            description="Change a note's title.",
            parallelizable=False,
            tags=("evernote_notes",),
            input_schema={
                "note_id": _NOTE_ID,
                "title": {
                    "type": "string",
                    "required": True,
                    "description": "New title.",
                    "example": "Q1 plan (final)",
                },
            },
            display_param="title",
        ),
        client_op(
            "delete_evernote_note",
            "delete_note",
            description=(
                "Move a note to the trash. restore_evernote_note brings it back; "
                "permanent deletion is not possible here."
            ),
            destructive=True,
            parallelizable=False,
            tags=("evernote_notes", "evernote"),
            input_schema={"note_id": _NOTE_ID},
            display_param="note_id",
        ),
        client_op(
            "restore_evernote_note",
            "restore_note",
            description="Restore a note from the trash to its notebook (find it with list_evernote_trash).",
            parallelizable=False,
            tags=("evernote_notes",),
            input_schema={"note_id": _NOTE_ID},
            display_param="note_id",
        ),
        client_op(
            "move_evernote_notes",
            "move_notes",
            description=(
                "Move notes into a notebook (notebook_id) or loose into a Space "
                "(space_id), exactly one. Only within the same account."
            ),
            parallelizable=False,
            tags=("evernote_notes", "evernote"),
            input_schema={
                "note_ids": _NOTE_IDS,
                "notebook_id": {**_NOTEBOOK_ID, "required": False},
                "space_id": {**_SPACE_ID, "required": False},
            },
            display_param="note_ids",
        ),
        client_op(
            "update_evernote_note_tags",
            "update_note_tags",
            description=(
                "Add and/or remove tags on one or more notes. Tag ids come from "
                "list_evernote_tags (create_evernote_tag for new ones)."
            ),
            parallelizable=False,
            tags=("evernote_notes", "evernote"),
            input_schema={
                "note_ids": _NOTE_IDS,
                "add_tag_ids": {**_TAG_IDS, "description": "Tag GUIDs to add."},
                "remove_tag_ids": {**_TAG_IDS, "description": "Tag GUIDs to remove."},
            },
            display_param="note_ids",
        ),
        client_op(
            "get_evernote_formatting_guide",
            "formatting_guide",
            description=(
                "Evernote's ENML formatting guide: allowed tags and attributes. "
                "Read it when an edit fails with an ENML error."
            ),
            tags=("evernote_notes",),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "get_evernote_account",
            "account_info",
            description="The connected Evernote account: name, email and user id.",
            tags=("evernote_notes", "evernote"),
            input_schema={},
            display_param=None,
        ),
        # ── evernote_search ─────────────────────────────────────────────
        client_op(
            "search_evernote_notes",
            "search_notes",
            description=(
                "Search notes with Evernote's search grammar: words, "
                'tag:work, notebook:"My Notebook", intitle:meeting, '
                "created:day-7, updated:day-1, todo:false. Empty query lists "
                "all notes. Returns note ids, titles, snippets and dates."
            ),
            tags=("evernote_search", "evernote"),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Evernote search (multi-word values in quotes).",
                    "example": 'tag:"to read" intitle:budget',
                },
                "limit": _LIMIT,
                "offset": {
                    "type": "integer",
                    "required": False,
                    "description": "Results to skip, for the next page.",
                    "example": 0,
                },
                "any_term": {
                    "type": "boolean",
                    "required": False,
                    "description": "Allow OR between terms in the query.",
                    "example": False,
                },
                "extra_fields": _EXTRA,
            },
            display_param="query",
        ),
        client_op(
            "semantic_search_evernote",
            "semantic_search",
            description=(
                "Find notes by meaning, for questions in the user's own words "
                "('what did I write about Berlin'). Returns note ids, scores and "
                "matching passages."
            ),
            tags=("evernote_search", "evernote"),
            input_schema={
                "query": {
                    "type": "string",
                    "required": True,
                    "description": "What to look for, in plain words.",
                    "example": "notes about the new pricing model",
                },
                "limit": _LIMIT,
                "extra_fields": _EXTRA,
            },
            display_param="query",
        ),
        client_op(
            "list_evernote_trash",
            "list_trash",
            description="List notes in the trash, optionally filtered by a search.",
            tags=("evernote_search",),
            input_schema={
                "query": {
                    "type": "string",
                    "required": False,
                    "description": "Evernote search within the trash.",
                    "example": "",
                },
                "limit": _LIMIT,
            },
            display_param="query",
        ),
        client_op(
            "list_recent_evernote_notes",
            "recent_notes",
            description="List notes changed in the last N days (default 7).",
            tags=("evernote_search",),
            input_schema={
                "days": {
                    "type": "integer",
                    "required": False,
                    "description": "How many days back.",
                    "example": 7,
                },
                "limit": _LIMIT,
            },
            display_param="days",
        ),
        # ── evernote_notebooks ──────────────────────────────────────────
        client_op(
            "list_evernote_notebooks",
            "list_notebooks",
            description=(
                "List notebooks (or find them by name): id, name, stack, access "
                "and the Space each belongs to."
            ),
            tags=("evernote_notebooks", "evernote"),
            input_schema={"query": _QUERY, "limit": _LIMIT},
            display_param="query",
        ),
        client_op(
            "get_default_evernote_notebook",
            "default_notebook",
            description="The default notebook new notes go to.",
            tags=("evernote_notebooks",),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "create_evernote_notebook",
            "create_notebook",
            description="Create a notebook, personal or inside a Space. Returns its id.",
            parallelizable=False,
            tags=("evernote_notebooks", "evernote"),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Notebook name.",
                    "example": "Recipes",
                },
                "space_id": {
                    **_SPACE_ID,
                    "required": False,
                    "description": "Create inside this Space (omit for a personal notebook).",
                },
                "extra_fields": _EXTRA,
            },
            display_param="name",
        ),
        client_op(
            "rename_evernote_notebook",
            "rename_notebook",
            description="Rename a notebook (shared notebooks: owner only).",
            parallelizable=False,
            tags=("evernote_notebooks",),
            input_schema={
                "notebook_id": _NOTEBOOK_ID,
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "New name.",
                    "example": "Recipes 2026",
                },
            },
            display_param="name",
        ),
        client_op(
            "move_evernote_notebook",
            "move_notebook",
            description=(
                "Move a notebook into a Space (space_id) or out of its Space "
                "(out_of_space true). Its notes move with it."
            ),
            parallelizable=False,
            tags=("evernote_notebooks",),
            input_schema={
                "notebook_id": _NOTEBOOK_ID,
                "space_id": {**_SPACE_ID, "required": False},
                "out_of_space": {
                    "type": "boolean",
                    "required": False,
                    "description": "Take the notebook out of its Space.",
                    "example": False,
                },
            },
            display_param="notebook_id",
        ),
        # ── evernote_spaces ─────────────────────────────────────────────
        client_op(
            "list_evernote_spaces",
            "list_spaces",
            description="List the Spaces the user owns or belongs to, with their access level.",
            tags=("evernote_spaces",),
            input_schema={"query": _QUERY},
            display_param="query",
        ),
        client_op(
            "get_evernote_space",
            "get_space",
            description="Get a Space's details: name, description, type, members and dates.",
            tags=("evernote_spaces",),
            input_schema={"space_id": _SPACE_ID},
            display_param="space_id",
        ),
        client_op(
            "create_evernote_space",
            "create_space",
            description="Create a Space (a shared container for notebooks). Returns its id.",
            parallelizable=False,
            tags=("evernote_spaces",),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Space name.",
                    "example": "Product team",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "What the Space is for.",
                    "example": "",
                },
                "space_type": {
                    "type": "string",
                    "required": False,
                    "description": "INVITE_ONLY (default), DISCOVERABLE or OPEN.",
                    "example": "INVITE_ONLY",
                },
                "default_privilege": {
                    "type": "string",
                    "required": False,
                    "description": "Needed for OPEN Spaces: READ, EDIT or EDIT_AND_MANAGE.",
                    "example": "",
                },
            },
            display_param="name",
        ),
        # ── evernote_tags ───────────────────────────────────────────────
        client_op(
            "list_evernote_tags",
            "list_tags",
            description="List tags (or find them by name) with their ids.",
            tags=("evernote_tags", "evernote"),
            input_schema={"query": _QUERY},
            display_param="query",
        ),
        client_op(
            "create_evernote_tag",
            "create_tag",
            description="Create a tag, optionally nested under another tag. Returns its id.",
            parallelizable=False,
            tags=("evernote_tags", "evernote"),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Tag name.",
                    "example": "to read",
                },
                "parent_id": {
                    **_TAG_ID,
                    "required": False,
                    "description": "Nest under this tag.",
                },
            },
            display_param="name",
        ),
        client_op(
            "edit_evernote_tag",
            "edit_tag",
            description="Rename a tag and/or move it under another tag (or to the top level).",
            parallelizable=False,
            tags=("evernote_tags",),
            input_schema={
                "tag_id": _TAG_ID,
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "New name.",
                    "example": "",
                },
                "parent_id": {
                    **_TAG_ID,
                    "required": False,
                    "description": "New parent tag.",
                },
                "move_to_top": {
                    "type": "boolean",
                    "required": False,
                    "description": "Move the tag to the top level.",
                    "example": False,
                },
            },
            display_param="tag_id",
        ),
        # ── evernote_tasks ──────────────────────────────────────────────
        client_op(
            "search_evernote_tasks",
            "search_tasks",
            description=(
                "Find the user's tasks (Evernote personal plans): open or "
                "completed, by due date, priority, flag or words. Covers tasks "
                "the user owns or is assigned. Business accounts use "
                "search_evernote_assigned_tasks."
            ),
            tags=("evernote_tasks", "evernote"),
            input_schema={
                **_TASK_FILTERS,
                "assignee": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "me_or_unassigned (default), me, unassigned, "
                        "assigned_to_others, not_me or all."
                    ),
                    "example": "me_or_unassigned",
                },
                "recurring": {
                    "type": "boolean",
                    "required": False,
                    "description": "Only recurring tasks.",
                    "example": False,
                },
            },
            display_param="text",
        ),
        client_op(
            "search_evernote_assigned_tasks",
            "search_assigned_tasks",
            description="Find tasks assigned to the user (Evernote business accounts).",
            tags=("evernote_tasks",),
            input_schema=dict(_TASK_FILTERS),
            display_param="text",
        ),
        client_op(
            "create_evernote_task",
            "create_task",
            description=(
                "Create a task with its due date, priority, flag and description "
                "in one step. Without note_id it goes to the user's default task "
                "note. With note_id: group_id adds it to an existing task list "
                "in that note; otherwise a new list is placed by position."
            ),
            parallelizable=False,
            tags=("evernote_tasks", "evernote"),
            input_schema={
                "label": {
                    "type": "string",
                    "required": True,
                    "description": "What the task says.",
                    "example": "Send the signed contract",
                },
                "note_id": {
                    **_NOTE_ID,
                    "required": False,
                    "description": "Put the task in this note.",
                },
                "group_id": {
                    "type": "string",
                    "required": False,
                    "description": "Existing task list in the note (taskGroupNoteLevelId from the note's tasks).",
                    "example": "",
                },
                "position": {
                    "type": "string",
                    "required": False,
                    "description": "For a new task list: append (default), prepend, after or before (with anchor).",
                    "example": "append",
                },
                "anchor": {
                    "type": "string",
                    "required": False,
                    "description": "For after/before: exact unique ENML from the note.",
                    "example": "",
                },
                "due_date": _DUE_DATE,
                "priority": _PRIORITY,
                "flagged": {
                    "type": "boolean",
                    "required": False,
                    "description": "Flag the task.",
                    "example": False,
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Task details.",
                    "example": "",
                },
            },
            display_param="label",
        ),
        client_op(
            "get_evernote_task",
            "get_task",
            description="Get a task in full: label, status, due date, priority, flag, description, assignee, note.",
            tags=("evernote_tasks",),
            input_schema={"task_id": _TASK_ID},
            display_param="task_id",
        ),
        client_op(
            "update_evernote_task",
            "update_task",
            description=(
                "Change a task's label, due date, priority, flag or description. "
                "To mark it done use complete_evernote_task."
            ),
            parallelizable=False,
            tags=("evernote_tasks", "evernote"),
            input_schema={
                "task_id": _TASK_ID,
                "label": {
                    "type": "string",
                    "required": False,
                    "description": "New label.",
                    "example": "",
                },
                "due_date": _DUE_DATE,
                "clear_due_date": {
                    "type": "boolean",
                    "required": False,
                    "description": "Remove the due date.",
                    "example": False,
                },
                "priority": _PRIORITY,
                "flagged": {
                    "type": "boolean",
                    "required": False,
                    "description": "Flag (true) or unflag (false).",
                    "example": True,
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "New details.",
                    "example": "",
                },
                "extra_fields": _EXTRA,
            },
            display_param="task_id",
        ),
        client_op(
            "complete_evernote_task",
            "complete_task",
            description=(
                "Mark a task done (or reopen it). For a recurring task this "
                "completes the current occurrence and moves the due date to the next."
            ),
            parallelizable=False,
            tags=("evernote_tasks", "evernote"),
            input_schema={
                "task_id": _TASK_ID,
                "reopen": {
                    "type": "boolean",
                    "required": False,
                    "description": "Reopen a completed task instead.",
                    "example": False,
                },
            },
            display_param="task_id",
        ),
        client_op(
            "delete_evernote_task",
            "delete_task",
            description="Delete a task.",
            destructive=True,
            parallelizable=False,
            tags=("evernote_tasks", "evernote"),
            input_schema={"task_id": _TASK_ID},
            display_param="task_id",
        ),
        # ── evernote_attachments ────────────────────────────────────────
        client_op(
            "list_evernote_attachments",
            "list_attachments",
            description="List a note's attached files: name, type, size and hash.",
            tags=("evernote_attachments",),
            input_schema={"note_id": _NOTE_ID},
            display_param="note_id",
        ),
        client_op(
            "get_evernote_attachment_link",
            "attachment_link",
            description="A short-lived direct download link for one attachment.",
            tags=("evernote_attachments",),
            input_schema={
                "note_id": _NOTE_ID,
                "hash": {
                    "type": "string",
                    "required": True,
                    "description": "The attachment's hash from list_evernote_attachments.",
                    "example": "5d41402abc4b2a76b9719d911017c592",
                },
            },
            display_param="hash",
        ),
        client_op(
            "download_evernote_attachment",
            "download_attachment",
            description="Save a note's attachment to a local file or folder.",
            tags=("evernote_attachments", "evernote"),
            input_schema={
                "note_id": _NOTE_ID,
                "hash": {
                    "type": "string",
                    "required": True,
                    "description": "The attachment's hash from list_evernote_attachments.",
                    "example": "5d41402abc4b2a76b9719d911017c592",
                },
                "dest_path": {
                    "type": "string",
                    "required": True,
                    "description": "Local file path, or an existing folder (the file name is kept).",
                    "example": "C:/Users/me/Downloads/",
                },
            },
            display_param="dest_path",
        ),
        client_op(
            "attach_file_to_evernote_note",
            "attach_file",
            description=(
                "Attach a local file (PDF, image, audio, any type) to a note and "
                "show it in the note body. Handles the whole upload."
            ),
            parallelizable=False,
            tags=("evernote_attachments", "evernote"),
            input_schema={
                "note_id": _NOTE_ID,
                "file_path": {
                    "type": "string",
                    "required": True,
                    "description": "Local file to attach.",
                    "example": "C:/Users/me/Documents/contract.pdf",
                },
                "mime_type": {
                    "type": "string",
                    "required": False,
                    "description": "File type (guessed from the name when omitted).",
                    "example": "application/pdf",
                },
                "filename": {
                    "type": "string",
                    "required": False,
                    "description": "Name shown in Evernote (default: the file's name).",
                    "example": "",
                },
                "position": {
                    "type": "string",
                    "required": False,
                    "description": "Where it appears in the note: append (default), prepend or none.",
                    "example": "append",
                },
            },
            display_param="file_path",
        ),
    ]
