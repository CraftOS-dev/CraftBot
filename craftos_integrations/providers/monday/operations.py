"""monday.com operations: the agent-facing surface of the platform API.

Sets: ``monday_boards`` (boards, groups, columns, activity),
``monday_items`` (items and subitems), ``monday_updates`` (updates, replies,
notifications), ``monday_files``, ``monday_docs`` and ``monday_workspace``
(account, people, workspaces, folders, raw GraphQL). The ``monday``
umbrella holds the everyday set.

Values: item values are given by column title (or id) with plain values,
for example ``{"Status": "Done", "Due date": "2026-12-10", "Owner":
"ada@example.com"}``; the client turns them into monday's per-type JSON.
A dict value is taken as monday's own format.

Intentionally NOT exposed:
- Webhooks: need a public URL; the listener polls instead.
- Automations, dashboards, forms, views, time tracking and account
  administration (users, teams, permissions): rarely agent work and
  reachable through run_monday_graphql when needed.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._shared import client_op

_BOARD_ID = {
    "type": "string",
    "required": True,
    "description": "Board id (from list_monday_boards, or the number in a board link).",
    "example": "1234567890",
}
_ITEM_ID = {
    "type": "string",
    "required": True,
    "description": "Item id (from list_monday_items or search_monday_items).",
    "example": "9876543210",
}
_GROUP_ID = {
    "type": "string",
    "required": True,
    "description": "Group id (from get_monday_board), e.g. 'topics' or 'new_group12345'.",
    "example": "topics",
}
_UPDATE_ID = {
    "type": "string",
    "required": True,
    "description": "Update id (from list_monday_updates).",
    "example": "3456789012",
}
_WORKSPACE_ID = {
    "type": "string",
    "required": True,
    "description": "Workspace id (from list_monday_workspaces).",
    "example": "1122334",
}
_VALUES = {
    "type": "object",
    "required": False,
    "description": (
        "Column values keyed by column title (or id) with plain values: text, "
        "numbers, status or dropdown labels, dates (YYYY-MM-DD, optional HH:MM), "
        "people (emails, names, ids or 'me'), true/false for checkboxes, "
        "'start to end' for timelines, tags by name. null clears a column."
    ),
    "example": {"Status": "Working on it", "Due date": "2026-12-10", "Owner": "me"},
}
_CREATE_LABELS = {
    "type": "boolean",
    "required": False,
    "description": "Add status or dropdown labels that do not exist yet.",
    "example": False,
}
_LIMIT = {
    "type": "integer",
    "required": False,
    "description": "Most results to return.",
    "example": 50,
}
_LOCAL_FILE = {
    "type": "string",
    "required": True,
    "description": "Local file to upload (up to 500 MB).",
    "example": "C:/Users/me/Documents/brief.pdf",
}
_TEXT = {
    "type": "string",
    "required": True,
    "description": "The text. Blank lines start new paragraphs.",
    "example": "Draft is ready for review.",
}


def build_operations() -> List[Operation]:
    return [
        # ── monday_boards ───────────────────────────────────────────────
        client_op(
            "list_monday_boards",
            "list_boards",
            description=(
                "List boards, most recently used first: id, name, item count, "
                "workspace, link. Optionally one workspace, or archived boards."
            ),
            tags=("monday_boards", "monday"),
            input_schema={
                "workspace_id": {**_WORKSPACE_ID, "required": False},
                "limit": _LIMIT,
                "page": {
                    "type": "integer",
                    "required": False,
                    "description": "Page number (starts at 1).",
                    "example": 1,
                },
                "archived": {
                    "type": "boolean",
                    "required": False,
                    "description": "List archived boards instead.",
                    "example": False,
                },
            },
            display_param="workspace_id",
        ),
        client_op(
            "get_monday_board",
            "get_board",
            description=(
                "Get a board's structure: groups (ids and titles), columns (id, "
                "title, type, status and dropdown labels), owners and item count. "
                "Read this before creating or filtering items."
            ),
            tags=("monday_boards", "monday"),
            input_schema={"board_id": _BOARD_ID},
            display_param="board_id",
        ),
        client_op(
            "create_monday_board",
            "create_board",
            description="Create a board, optionally in a workspace or folder or from a template. Returns its id.",
            parallelizable=False,
            tags=("monday_boards", "monday"),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Board name.",
                    "example": "Q1 launch",
                },
                "kind": {
                    "type": "string",
                    "required": False,
                    "description": "public (default, everyone in the account), private, or share (with guests).",
                    "example": "public",
                },
                "workspace_id": {**_WORKSPACE_ID, "required": False},
                "folder_id": {
                    "type": "string",
                    "required": False,
                    "description": "Folder id (from list_monday_folders).",
                    "example": "",
                },
                "template_id": {
                    "type": "string",
                    "required": False,
                    "description": "Board or template id to start from.",
                    "example": "",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Board description.",
                    "example": "",
                },
            },
            display_param="name",
        ),
        client_op(
            "update_monday_board",
            "update_board",
            description="Rename a board and/or change its description.",
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={
                "board_id": _BOARD_ID,
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "New name.",
                    "example": "",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "New description.",
                    "example": "",
                },
            },
            display_param="board_id",
        ),
        client_op(
            "duplicate_monday_board",
            "duplicate_board",
            description="Copy a board: structure only, with items, or with items and updates.",
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={
                "board_id": _BOARD_ID,
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "Name of the copy.",
                    "example": "Q2 launch",
                },
                "with_items": {
                    "type": "boolean",
                    "required": False,
                    "description": "Copy the items too (default true).",
                    "example": True,
                },
                "with_updates": {
                    "type": "boolean",
                    "required": False,
                    "description": "Copy the items' updates too.",
                    "example": False,
                },
                "workspace_id": {**_WORKSPACE_ID, "required": False},
                "folder_id": {
                    "type": "string",
                    "required": False,
                    "description": "Folder for the copy.",
                    "example": "",
                },
            },
            display_param="board_id",
        ),
        client_op(
            "archive_monday_board",
            "archive_board",
            description="Archive a board (it can be restored in monday.com).",
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={"board_id": _BOARD_ID},
            display_param="board_id",
        ),
        client_op(
            "delete_monday_board",
            "delete_board",
            description="Delete a board and everything on it (recoverable from monday.com's trash for 30 days).",
            destructive=True,
            parallelizable=False,
            tags=("monday_boards", "monday"),
            input_schema={"board_id": _BOARD_ID},
            display_param="board_id",
        ),
        client_op(
            "create_monday_group",
            "create_group",
            description="Add a group (section of items) to a board. Returns its id.",
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={
                "board_id": _BOARD_ID,
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Group title.",
                    "example": "This week",
                },
                "color": {
                    "type": "string",
                    "required": False,
                    "description": "Hex color, e.g. #00c875.",
                    "example": "",
                },
            },
            display_param="name",
        ),
        client_op(
            "update_monday_group",
            "update_group",
            description="Rename a group and/or change its color.",
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={
                "board_id": _BOARD_ID,
                "group_id": _GROUP_ID,
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "New title.",
                    "example": "",
                },
                "color": {
                    "type": "string",
                    "required": False,
                    "description": "New hex color.",
                    "example": "",
                },
            },
            display_param="group_id",
        ),
        client_op(
            "archive_monday_group",
            "archive_group",
            description="Archive a group and its items (restorable in monday.com).",
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={"board_id": _BOARD_ID, "group_id": _GROUP_ID},
            display_param="group_id",
        ),
        client_op(
            "delete_monday_group",
            "delete_group",
            description="Delete a group and every item in it.",
            destructive=True,
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={"board_id": _BOARD_ID, "group_id": _GROUP_ID},
            display_param="group_id",
        ),
        client_op(
            "create_monday_column",
            "create_column",
            description=(
                "Add a column to a board. For status or dropdown columns, give "
                "labels to set them up in one step. Returns the column id."
            ),
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={
                "board_id": _BOARD_ID,
                "title": {
                    "type": "string",
                    "required": True,
                    "description": "Column title.",
                    "example": "Priority",
                },
                "column_type": {
                    "type": "string",
                    "required": True,
                    "description": (
                        "status, text, long_text, numbers, date, timeline, people, "
                        "dropdown, checkbox, email, phone, link, file, tags, rating, "
                        "hour, country, location, board_relation, dependency."
                    ),
                    "example": "status",
                },
                "labels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Labels for a status or dropdown column, in order.",
                    "example": ["High", "Medium", "Low"],
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Column description.",
                    "example": "",
                },
                "after_column_id": {
                    "type": "string",
                    "required": False,
                    "description": "Place it after this column.",
                    "example": "",
                },
            },
            display_param="title",
        ),
        client_op(
            "rename_monday_column",
            "rename_column",
            description="Change a column's title.",
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={
                "board_id": _BOARD_ID,
                "column_id": {
                    "type": "string",
                    "required": True,
                    "description": "Column id (from get_monday_board).",
                    "example": "status",
                },
                "title": {
                    "type": "string",
                    "required": True,
                    "description": "New title.",
                    "example": "Stage",
                },
            },
            display_param="title",
        ),
        client_op(
            "delete_monday_column",
            "delete_column",
            description="Delete a column and its values on every item.",
            destructive=True,
            parallelizable=False,
            tags=("monday_boards",),
            input_schema={
                "board_id": _BOARD_ID,
                "column_id": {
                    "type": "string",
                    "required": True,
                    "description": "Column id (from get_monday_board).",
                    "example": "text9",
                },
            },
            display_param="column_id",
        ),
        client_op(
            "get_monday_board_activity",
            "board_activity",
            description=(
                "What changed on a board and who changed it: items created, moved, "
                "renamed, values changed (default: the last 7 days)."
            ),
            tags=("monday_boards", "monday"),
            input_schema={
                "board_id": _BOARD_ID,
                "since": {
                    "type": "string",
                    "required": False,
                    "description": "From this time, ISO 8601 UTC.",
                    "example": "2026-12-01T00:00:00Z",
                },
                "limit": _LIMIT,
            },
            display_param="board_id",
        ),
        # ── monday_items ────────────────────────────────────────────────
        client_op(
            "list_monday_items",
            "list_items",
            description=(
                "List a board's items with their values by column title. Narrow by "
                "group, name, items assigned to the user, or 'where' (column title "
                "-> exact value, e.g. {'Status': 'Stuck'}). Pass the returned "
                "cursor to get more."
            ),
            tags=("monday_items", "monday"),
            input_schema={
                "board_id": _BOARD_ID,
                "group_id": {**_GROUP_ID, "required": False},
                "name_contains": {
                    "type": "string",
                    "required": False,
                    "description": "Words in the item name.",
                    "example": "invoice",
                },
                "assigned_to_me": {
                    "type": "boolean",
                    "required": False,
                    "description": "Only items assigned to the connected user.",
                    "example": False,
                },
                "where": {
                    "type": "object",
                    "required": False,
                    "description": "Column title (or id) -> value or list of values, matched exactly (case ignored).",
                    "example": {"Status": ["Stuck", "Working on it"]},
                },
                "rules": {
                    "type": "array",
                    "items": {"type": "object"},
                    "required": False,
                    "description": "monday query rules ({column_id, compare_value, operator}) for advanced filters.",
                    "example": [],
                },
                "limit": _LIMIT,
                "cursor": {
                    "type": "string",
                    "required": False,
                    "description": "Cursor from the previous page.",
                    "example": "",
                },
            },
            display_param="board_id",
        ),
        client_op(
            "search_monday_items",
            "search_items",
            description=(
                "Find items by name across boards: the given boards, or the 10 "
                "boards the user used most recently. Returns item, board and group."
            ),
            tags=("monday_items", "monday"),
            input_schema={
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "Words in the item name.",
                    "example": "Acme contract",
                },
                "board_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Boards to search.",
                    "example": [],
                },
                "limit": _LIMIT,
            },
            display_param="text",
        ),
        client_op(
            "get_monday_item",
            "get_item",
            description=(
                "Get an item in full: every column (id, title, type, value), "
                "subitems, files, board, group and link."
            ),
            tags=("monday_items", "monday"),
            input_schema={"item_id": _ITEM_ID},
            display_param="item_id",
        ),
        client_op(
            "create_monday_item",
            "create_item",
            description=(
                "Create an item with its values in one step, e.g. values "
                "{'Status': 'Working on it', 'Owner': 'me', 'Due date': "
                "'2026-12-10'}. Goes to the top group unless group_id is given."
            ),
            parallelizable=False,
            tags=("monday_items", "monday"),
            input_schema={
                "board_id": _BOARD_ID,
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Item name.",
                    "example": "Send proposal to Acme",
                },
                "group_id": {**_GROUP_ID, "required": False},
                "values": _VALUES,
                "create_labels": _CREATE_LABELS,
            },
            display_param="name",
        ),
        client_op(
            "update_monday_item",
            "update_item",
            description=(
                "Change an item's values (and name, with key 'name') in one step, "
                "keyed by column title or id."
            ),
            parallelizable=False,
            tags=("monday_items", "monday"),
            input_schema={
                "item_id": _ITEM_ID,
                "values": {**_VALUES, "required": True},
                "board_id": {
                    **_BOARD_ID,
                    "required": False,
                    "description": "The item's board, if known (saves a lookup).",
                },
                "create_labels": _CREATE_LABELS,
            },
            display_param="item_id",
        ),
        client_op(
            "clear_monday_item_values",
            "clear_item_values",
            description="Empty some of an item's columns (by title or id).",
            destructive=True,
            parallelizable=False,
            tags=("monday_items",),
            input_schema={
                "item_id": _ITEM_ID,
                "columns": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "Column titles or ids to clear.",
                    "example": ["Due date"],
                },
            },
            display_param="item_id",
        ),
        client_op(
            "set_monday_item_description",
            "set_item_description",
            description="Set an item's description (Markdown), replacing the current one.",
            parallelizable=False,
            tags=("monday_items",),
            input_schema={
                "item_id": _ITEM_ID,
                "markdown": {
                    "type": "string",
                    "required": True,
                    "description": "Description in Markdown.",
                    "example": "## Scope\n- Landing page\n- Pricing",
                },
            },
            display_param="item_id",
        ),
        client_op(
            "move_monday_item_to_group",
            "move_item_to_group",
            description="Move an item to another group on the same board.",
            parallelizable=False,
            tags=("monday_items", "monday"),
            input_schema={"item_id": _ITEM_ID, "group_id": _GROUP_ID},
            display_param="item_id",
        ),
        client_op(
            "move_monday_item_to_board",
            "move_item_to_board",
            description="Move an item to another board (its top group unless group_id is given).",
            parallelizable=False,
            tags=("monday_items",),
            input_schema={
                "item_id": _ITEM_ID,
                "board_id": {**_BOARD_ID, "description": "Destination board id."},
                "group_id": {
                    **_GROUP_ID,
                    "required": False,
                    "description": "Destination group id.",
                },
            },
            display_param="item_id",
        ),
        client_op(
            "duplicate_monday_item",
            "duplicate_item",
            description="Copy an item (optionally with its updates). Returns the new item id.",
            parallelizable=False,
            tags=("monday_items",),
            input_schema={
                "item_id": _ITEM_ID,
                "with_updates": {
                    "type": "boolean",
                    "required": False,
                    "description": "Copy its updates too.",
                    "example": False,
                },
            },
            display_param="item_id",
        ),
        client_op(
            "archive_monday_item",
            "archive_item",
            description="Archive an item (restorable in monday.com).",
            parallelizable=False,
            tags=("monday_items", "monday"),
            input_schema={"item_id": _ITEM_ID},
            display_param="item_id",
        ),
        client_op(
            "delete_monday_item",
            "delete_item",
            description="Delete an item (recoverable from monday.com's trash for 30 days).",
            destructive=True,
            parallelizable=False,
            tags=("monday_items", "monday"),
            input_schema={"item_id": _ITEM_ID},
            display_param="item_id",
        ),
        client_op(
            "create_monday_subitem",
            "create_subitem",
            description="Add a subitem under an item, optionally with values by column title.",
            parallelizable=False,
            tags=("monday_items", "monday"),
            input_schema={
                "parent_item_id": {**_ITEM_ID, "description": "The parent item's id."},
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Subitem name.",
                    "example": "Draft copy",
                },
                "values": _VALUES,
                "create_labels": _CREATE_LABELS,
            },
            display_param="name",
        ),
        # ── monday_updates ──────────────────────────────────────────────
        client_op(
            "list_monday_updates",
            "list_updates",
            description="Read the updates (comments) on an item or a board, newest first, with replies.",
            tags=("monday_updates", "monday"),
            input_schema={
                "item_id": {**_ITEM_ID, "required": False},
                "board_id": {**_BOARD_ID, "required": False},
                "limit": {**_LIMIT, "example": 20},
            },
            display_param="item_id",
        ),
        client_op(
            "post_monday_update",
            "post_update",
            description=(
                "Post an update (comment) on an item, or a reply to an update "
                "with reply_to. Can mention users by id."
            ),
            parallelizable=False,
            tags=("monday_updates", "monday"),
            input_schema={
                "item_id": _ITEM_ID,
                "text": _TEXT,
                "reply_to": {
                    **_UPDATE_ID,
                    "required": False,
                    "description": "Update id to reply to.",
                },
                "mention_user_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "User ids to mention (from list_monday_users).",
                    "example": [],
                },
            },
            display_param="item_id",
        ),
        client_op(
            "edit_monday_update",
            "edit_update",
            description="Replace the text of an update the user wrote.",
            parallelizable=False,
            tags=("monday_updates",),
            input_schema={"update_id": _UPDATE_ID, "text": _TEXT},
            display_param="update_id",
        ),
        client_op(
            "delete_monday_update",
            "delete_update",
            description="Delete an update.",
            destructive=True,
            parallelizable=False,
            tags=("monday_updates",),
            input_schema={"update_id": _UPDATE_ID},
            display_param="update_id",
        ),
        client_op(
            "like_monday_update",
            "like_update",
            description="Like an update.",
            parallelizable=False,
            tags=("monday_updates",),
            input_schema={"update_id": _UPDATE_ID},
            display_param="update_id",
        ),
        client_op(
            "send_monday_notification",
            "send_notification",
            description="Send someone a monday.com notification (bell, and email per their settings) about an item.",
            parallelizable=False,
            tags=("monday_updates", "monday"),
            input_schema={
                "user": {
                    "type": "string",
                    "required": True,
                    "description": "The person: email, name or user id.",
                    "example": "ada@example.com",
                },
                "text": _TEXT,
                "item_id": {
                    **_ITEM_ID,
                    "description": "The item (or board) it is about.",
                },
            },
            display_param="user",
        ),
        # ── monday_files ────────────────────────────────────────────────
        client_op(
            "upload_file_to_monday_item",
            "upload_file",
            description="Upload a local file into an item's Files column (the first one unless column_id is given).",
            parallelizable=False,
            tags=("monday_files", "monday"),
            input_schema={
                "item_id": _ITEM_ID,
                "file_path": _LOCAL_FILE,
                "column_id": {
                    "type": "string",
                    "required": False,
                    "description": "Files column id.",
                    "example": "files",
                },
            },
            display_param="file_path",
        ),
        client_op(
            "attach_file_to_monday_update",
            "attach_file_to_update",
            description="Attach a local file to an update or reply.",
            parallelizable=False,
            tags=("monday_files",),
            input_schema={"update_id": _UPDATE_ID, "file_path": _LOCAL_FILE},
            display_param="file_path",
        ),
        client_op(
            "list_monday_item_files",
            "list_item_files",
            description="List the files on an item: id, name, type and size.",
            tags=("monday_files",),
            input_schema={"item_id": _ITEM_ID},
            display_param="item_id",
        ),
        client_op(
            "download_monday_file",
            "download_file",
            description="Save a monday.com file to a local file or folder.",
            tags=("monday_files",),
            input_schema={
                "asset_id": {
                    "type": "string",
                    "required": True,
                    "description": "File id (from list_monday_item_files or get_monday_item).",
                    "example": "123456789",
                },
                "dest_path": {
                    "type": "string",
                    "required": True,
                    "description": "Local file path, or an existing folder (the name is kept).",
                    "example": "C:/Users/me/Downloads/",
                },
            },
            display_param="dest_path",
        ),
        # ── monday_docs ─────────────────────────────────────────────────
        client_op(
            "list_monday_docs",
            "list_docs",
            description="List monday docs, most recently used first, optionally in one workspace.",
            tags=("monday_docs",),
            input_schema={
                "workspace_id": {**_WORKSPACE_ID, "required": False},
                "limit": _LIMIT,
            },
            display_param="workspace_id",
        ),
        client_op(
            "read_monday_doc",
            "read_doc",
            description="Read a monday doc as text (headings, lists and checkboxes kept).",
            tags=("monday_docs", "monday"),
            input_schema={
                "doc_id": {
                    "type": "string",
                    "required": True,
                    "description": "Doc id, or the number in the doc's link.",
                    "example": "5566778899",
                }
            },
            display_param="doc_id",
        ),
        client_op(
            "create_monday_doc",
            "create_doc",
            description="Create a monday doc in a workspace with its content written from Markdown.",
            parallelizable=False,
            tags=("monday_docs", "monday"),
            input_schema={
                "workspace_id": _WORKSPACE_ID,
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Doc title.",
                    "example": "Launch plan",
                },
                "markdown": {
                    "type": "string",
                    "required": False,
                    "description": "Content in Markdown.",
                    "example": "# Goals\n- Ship v2",
                },
                "kind": {
                    "type": "string",
                    "required": False,
                    "description": "private (default), public, or share.",
                    "example": "private",
                },
            },
            display_param="name",
        ),
        client_op(
            "append_to_monday_doc",
            "append_to_doc",
            description="Add Markdown content to the end of a monday doc.",
            parallelizable=False,
            tags=("monday_docs",),
            input_schema={
                "doc_id": {
                    "type": "string",
                    "required": True,
                    "description": "Doc id (from list_monday_docs or create_monday_doc).",
                    "example": "5566778899",
                },
                "markdown": {
                    "type": "string",
                    "required": True,
                    "description": "Content in Markdown.",
                    "example": "## Update\nPricing approved.",
                },
            },
            display_param="doc_id",
        ),
        # ── monday_workspace ────────────────────────────────────────────
        client_op(
            "get_monday_account",
            "get_account",
            description="The connected user and account: name, email, user kind (admin, member, guest), plan.",
            tags=("monday_workspace", "monday"),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "list_monday_users",
            "list_users",
            description="Find people in the account by name or email: id, name, email, title.",
            tags=("monday_workspace", "monday"),
            input_schema={
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "Part of the name.",
                    "example": "Ada",
                },
                "emails": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "Exact emails.",
                    "example": [],
                },
                "kind": {
                    "type": "string",
                    "required": False,
                    "description": "all (default), non_guests, guests or non_pending.",
                    "example": "non_guests",
                },
                "limit": {**_LIMIT, "example": 100},
            },
            display_param="name",
        ),
        client_op(
            "list_monday_teams",
            "list_teams",
            description="List teams and their members.",
            tags=("monday_workspace",),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "list_monday_workspaces",
            "list_workspaces",
            description="List workspaces: id, name, kind (open or closed).",
            tags=("monday_workspace",),
            input_schema={"limit": _LIMIT},
            display_param=None,
        ),
        client_op(
            "create_monday_workspace",
            "create_workspace",
            description="Create a workspace. Returns its id.",
            parallelizable=False,
            tags=("monday_workspace",),
            input_schema={
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Workspace name.",
                    "example": "Marketing",
                },
                "kind": {
                    "type": "string",
                    "required": False,
                    "description": "open (default, everyone can join) or closed.",
                    "example": "open",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Workspace description.",
                    "example": "",
                },
            },
            display_param="name",
        ),
        client_op(
            "list_monday_folders",
            "list_folders",
            description="List a workspace's folders and the boards in each.",
            tags=("monday_workspace",),
            input_schema={"workspace_id": _WORKSPACE_ID},
            display_param="workspace_id",
        ),
        client_op(
            "create_monday_folder",
            "create_folder",
            description="Create a folder in a workspace (optionally inside another folder).",
            parallelizable=False,
            tags=("monday_workspace",),
            input_schema={
                "workspace_id": _WORKSPACE_ID,
                "name": {
                    "type": "string",
                    "required": True,
                    "description": "Folder name.",
                    "example": "Campaigns",
                },
                "parent_folder_id": {
                    "type": "string",
                    "required": False,
                    "description": "Nest inside this folder.",
                    "example": "",
                },
            },
            display_param="name",
        ),
        client_op(
            "run_monday_graphql",
            "run_graphql",
            description=(
                "Run any monday.com GraphQL query or mutation (API version "
                "2026-10), for what the other actions do not cover. Returns the "
                "data, or monday's error message."
            ),
            parallelizable=False,
            tags=("monday_workspace",),
            input_schema={
                "query": {
                    "type": "string",
                    "required": True,
                    "description": "GraphQL document.",
                    "example": "query { boards(limit: 5) { id name } }",
                },
                "variables": {
                    "type": "object",
                    "required": False,
                    "description": "GraphQL variables.",
                    "example": {},
                },
            },
            display_param="query",
        ),
    ]
