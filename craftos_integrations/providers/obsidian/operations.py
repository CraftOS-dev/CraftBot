"""Obsidian operations: the agent-facing surface of a vault.

Sets: ``obsidian_notes`` (read, write, edit, move, trash, templates),
``obsidian_search``, ``obsidian_links``, ``obsidian_properties``,
``obsidian_tags``, ``obsidian_tasks``, ``obsidian_periodic`` (daily,
weekly, monthly notes), ``obsidian_files`` (folders and attachments),
``obsidian_canvas``, ``obsidian_bases``, ``obsidian_app`` (the running
Obsidian app: open, commands, versions, Sync, Publish) and
``obsidian_vault``. The ``obsidian`` umbrella holds the everyday set.

Notes are named the way people name them: a path from the vault root
(``Projects/Plan.md``, ``.md`` optional), a note name (``Plan``), a
``[[link]]`` or an ``obsidian://`` URL. A name that matches several notes
is refused with the candidates, never guessed.

Intentionally NOT exposed:
- Plugin and theme installation, CSS snippets, hotkeys and developer
  commands (``eval``, ``dev:*``): app configuration, not note work, and
  ``eval`` runs code inside Obsidian.
- Workspaces and tab layout changes: UI state the user owns.
- Obsidian Headless (``ob``) sync setup: it needs the user's Obsidian
  password and a background sync process; the vault folder is already
  local.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._shared import client_op

_NOTE = {
    "type": "string",
    "required": True,
    "description": (
        "The note: a path from the vault root (.md optional), a note name, a "
        "[[link]] or an obsidian:// URL."
    ),
    "example": "Projects/Website relaunch",
}
_FILE = {
    **_NOTE,
    "description": (
        "The file: a path from the vault root, a name, a [[link]] or an "
        "obsidian:// URL. Notes need no .md; other files need their extension."
    ),
}
_FOLDER = {
    "type": "string",
    "required": False,
    "description": "Only this folder (and its subfolders), as a path from the vault root.",
    "example": "Projects",
}
_LIMIT = {
    "type": "integer",
    "required": False,
    "description": "Most results to return.",
    "example": 50,
}
_CONTENT = {
    "type": "string",
    "required": True,
    "description": (
        "Markdown. Link notes with [[Note name]], tag with #tag, tasks as '- [ ] task'."
    ),
    "example": "- [ ] Send the draft to [[Ada Lovelace]] #review",
}
_HEADING = {
    "type": "string",
    "required": False,
    "description": (
        "Work in this heading's section (text only, no #). Added at the end of "
        "the note when missing."
    ),
    "example": "Log",
}
_DATE = {
    "type": "string",
    "required": False,
    "description": "A date: YYYY-MM-DD, today, yesterday or tomorrow. Default today.",
    "example": "today",
}
_UPDATE_LINKS = {
    "type": "boolean",
    "required": False,
    "description": "Rewrite links in other notes to follow (default true).",
    "example": True,
}
_PERMANENT = {
    "type": "boolean",
    "required": False,
    "description": (
        "Delete for good instead of moving to the vault's .trash folder "
        "(default false). Only when the user asks for it."
    ),
    "example": False,
}
_PROPERTIES = {
    "type": "object",
    "required": False,
    "description": (
        "Properties (frontmatter) as name: value. Lists for multi-value "
        "properties, YYYY-MM-DD for dates, true/false for checkboxes, "
        '"[[Note]]" to link a note.'
    ),
    "example": {"status": "active", "due": "2026-12-20", "tags": ["project"]},
}
_TASK_REF = {
    "type": "string",
    "required": True,
    "description": "The task's ref from list_obsidian_tasks: path:line.",
    "example": "Projects/Website relaunch.md:14",
}
_TASK_MATCH = {
    "type": "string",
    "required": False,
    "description": (
        "Part of the task's text. Finds the task if lines moved since the ref "
        "was listed."
    ),
    "example": "Send the draft",
}
_CANVAS = {
    "type": "string",
    "required": True,
    "description": "The canvas: path or name of a .canvas file.",
    "example": "Maps/Launch plan.canvas",
}
_BASE = {
    "type": "string",
    "required": True,
    "description": "The base: path or name of a .base file.",
    "example": "Reading list.base",
}
_CARDS = {
    "type": "array",
    "required": False,
    "description": (
        "Cards: each has one of text (Markdown), note (a vault file), url, or "
        "group (a label; with contains: [card ids] it wraps those cards). "
        "Optional: id (your label to connect it), color (red, orange, yellow, "
        "green, cyan, purple), x, y, width, height. Cards without x/y are laid "
        "out in a grid."
    ),
    "example": [
        {"id": "goal", "text": "# Launch\nShip by March", "color": "green"},
        {"id": "plan", "note": "Projects/Website relaunch"},
    ],
}
_CONNECTIONS = {
    "type": "array",
    "required": False,
    "description": (
        "Arrows: {from, to} by card id (yours or the canvas's), with optional "
        "label, from_side/to_side (top, right, bottom, left), color, arrow "
        "(false for a plain line)."
    ),
    "example": [{"from": "goal", "to": "plan", "label": "drives"}],
}
_VIEWS = {
    "type": "array",
    "required": False,
    "description": (
        "Views in Bases syntax: {type: table|cards|list|map, name, filters, "
        "order: [properties], sort, limit, groupBy}."
    ),
    "example": [
        {"type": "table", "name": "Reading", "order": ["file.name", "author", "status"]}
    ],
}
_FILTERS = {
    "type": "object",
    "required": False,
    "description": (
        "Bases filters, e.g. {and: ['file.hasTag(\"book\")', 'status != \"done\"']}. "
        "A string is one filter expression."
    ),
    "example": {"and": ['file.hasTag("book")', 'file.inFolder("Reading")']},
}
_VERSION = {
    "type": "integer",
    "required": True,
    "description": "Version number from list_obsidian_note_versions (1 = newest).",
    "example": 1,
}
_SOURCE = {
    "type": "string",
    "required": False,
    "description": "local (File recovery, the default) or sync (Obsidian Sync).",
    "example": "local",
}


def build_operations() -> List[Operation]:
    return [
        # ── obsidian_notes ──────────────────────────────────────────────
        client_op(
            "list_obsidian_notes",
            "list_notes",
            description=(
                "List notes in the vault or a folder, newest first by default: "
                "path, name, folder, modified, created, size. Pages with offset."
            ),
            tags=("obsidian_notes", "obsidian"),
            display_param="folder",
            input_schema={
                "folder": _FOLDER,
                "recursive": {
                    "type": "boolean",
                    "required": False,
                    "description": "Include subfolders (default true).",
                    "example": True,
                },
                "sort": {
                    "type": "string",
                    "required": False,
                    "description": "modified (default), created, name, size or path.",
                    "example": "modified",
                },
                "descending": {
                    "type": "boolean",
                    "required": False,
                    "description": "Largest/newest first (default true).",
                    "example": True,
                },
                "limit": _LIMIT,
                "offset": {
                    "type": "integer",
                    "required": False,
                    "description": "Skip this many (next_offset from the last page).",
                    "example": 0,
                },
                "name_contains": {
                    "type": "string",
                    "required": False,
                    "description": "Only files whose name contains this.",
                    "example": "meeting",
                },
                "include_other_files": {
                    "type": "boolean",
                    "required": False,
                    "description": "Also list images, PDFs, canvases and other files.",
                    "example": False,
                },
            },
        ),
        client_op(
            "read_obsidian_note",
            "read_note",
            description=(
                "Read a note: its Markdown body, properties, tags, headings and "
                "links (with the file each link points to). Optionally one "
                "section or a line range."
            ),
            tags=("obsidian_notes", "obsidian"),
            display_param="note",
            input_schema={
                "note": _NOTE,
                "section": {
                    "type": "string",
                    "required": False,
                    "description": "Only this heading's section.",
                    "example": "Decisions",
                },
                "from_line": {
                    "type": "integer",
                    "required": False,
                    "description": "First line to return (1-based, whole file).",
                    "example": 1,
                },
                "to_line": {
                    "type": "integer",
                    "required": False,
                    "description": "Last line to return.",
                    "example": 200,
                },
                "max_chars": {
                    "type": "integer",
                    "required": False,
                    "description": "Cut the content after this many characters (default 40000).",
                    "example": 40000,
                },
            },
        ),
        client_op(
            "create_obsidian_note",
            "create_note",
            description=(
                "Create a note with its content and properties in one step, "
                "optionally from a template. Give a path, or a name (placed in "
                "folder, or the vault's default location for new notes)."
            ),
            tags=("obsidian_notes", "obsidian"),
            parallelizable=False,
            display_param="name",
            input_schema={
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "Note name (no .md). Use this or path.",
                    "example": "Website relaunch",
                },
                "folder": {
                    "type": "string",
                    "required": False,
                    "description": "Folder for a named note; created if missing.",
                    "example": "Projects",
                },
                "path": {
                    "type": "string",
                    "required": False,
                    "description": "Full path from the vault root instead of name + folder.",
                    "example": "Projects/Website relaunch.md",
                },
                "content": {**_CONTENT, "required": False},
                "properties": _PROPERTIES,
                "template": {
                    "type": "string",
                    "required": False,
                    "description": (
                        "Template name or path (list_obsidian_templates). Its "
                        "{{title}}, {{date}} and {{time}} are filled in; content "
                        "goes after it."
                    ),
                    "example": "Project",
                },
                "overwrite": {
                    "type": "boolean",
                    "required": False,
                    "description": "Replace a note that already exists at that path.",
                    "example": False,
                },
            },
        ),
        client_op(
            "update_obsidian_note",
            "update_note",
            description=(
                "Replace a note's whole body. Its properties are kept unless the "
                "content starts with its own --- properties block; properties "
                "given here are merged in."
            ),
            tags=("obsidian_notes", "obsidian"),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _NOTE,
                "content": _CONTENT,
                "properties": _PROPERTIES,
            },
        ),
        client_op(
            "append_to_obsidian_note",
            "append_to_note",
            description=(
                "Add Markdown at the end of a note, or at the end of one heading's "
                "section (the heading is added if missing). Lists continue without "
                "a blank line."
            ),
            tags=("obsidian_notes", "obsidian"),
            parallelizable=False,
            display_param="note",
            input_schema={"note": _NOTE, "content": _CONTENT, "heading": _HEADING},
        ),
        client_op(
            "prepend_to_obsidian_note",
            "prepend_to_note",
            description=(
                "Add Markdown at the top of a note (below its properties), or right "
                "under a heading."
            ),
            tags=("obsidian_notes",),
            parallelizable=False,
            display_param="note",
            input_schema={"note": _NOTE, "content": _CONTENT, "heading": _HEADING},
        ),
        client_op(
            "edit_obsidian_note",
            "edit_note",
            description=(
                "Replace exact text in a note (old_text must match once, or set "
                "replace_all). For precise edits without rewriting the note."
            ),
            tags=("obsidian_notes", "obsidian"),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _NOTE,
                "old_text": {
                    "type": "string",
                    "required": True,
                    "description": "Text to find, exactly as it is in the note.",
                    "example": "- [ ] Draft the brief",
                },
                "new_text": {
                    "type": "string",
                    "required": True,
                    "description": "Replacement text (empty to delete it).",
                    "example": "- [ ] Draft the brief with Ada",
                },
                "replace_all": {
                    "type": "boolean",
                    "required": False,
                    "description": "Replace every occurrence.",
                    "example": False,
                },
            },
        ),
        client_op(
            "replace_obsidian_note_section",
            "replace_section",
            description=(
                "Rewrite one heading's section (everything up to the next heading "
                "of the same level), keeping the heading unless keep_heading is false."
            ),
            tags=("obsidian_notes",),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _NOTE,
                "heading": {
                    **_HEADING,
                    "required": True,
                    "description": "The section's heading text.",
                },
                "content": {
                    **_CONTENT,
                    "description": "New section content (empty clears it).",
                },
                "keep_heading": {
                    "type": "boolean",
                    "required": False,
                    "description": "Keep the heading line (default true); false removes the section.",
                    "example": True,
                },
            },
        ),
        client_op(
            "rename_obsidian_note",
            "rename_note",
            description=(
                "Rename a note or file in its folder and update every link to it "
                "across the vault, as Obsidian does."
            ),
            tags=("obsidian_notes", "obsidian"),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _FILE,
                "new_name": {
                    "type": "string",
                    "required": True,
                    "description": "New name, without the folder.",
                    "example": "Website relaunch 2027",
                },
                "update_links": _UPDATE_LINKS,
            },
        ),
        client_op(
            "move_obsidian_note",
            "move_note",
            description=(
                "Move a note or file to another folder (created if missing), or to "
                "a full new path ending in .md to also rename it. Links to it are "
                "updated."
            ),
            tags=("obsidian_notes", "obsidian"),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _FILE,
                "to": {
                    "type": "string",
                    "required": True,
                    "description": "Destination folder, or a full path ending in .md.",
                    "example": "Archive/2026",
                },
                "update_links": _UPDATE_LINKS,
            },
        ),
        client_op(
            "delete_obsidian_note",
            "delete_note",
            description=(
                "Delete a note or file: moved to the vault's .trash folder so it "
                "can be restored. Reports notes whose links to it now go nowhere."
            ),
            tags=("obsidian_notes", "obsidian"),
            destructive=True,
            parallelizable=False,
            display_param="note",
            input_schema={"note": _FILE, "permanent": _PERMANENT},
        ),
        client_op(
            "list_obsidian_trash",
            "list_trash",
            description="List deleted files in the vault's .trash folder with their original paths.",
            tags=("obsidian_notes",),
            display_param=None,
            input_schema={"limit": _LIMIT},
        ),
        client_op(
            "restore_obsidian_note",
            "restore_note",
            description="Restore a file from the vault's trash to where it was (or to a new path).",
            tags=("obsidian_notes",),
            parallelizable=False,
            display_param="trash_path",
            input_schema={
                "trash_path": {
                    "type": "string",
                    "required": True,
                    "description": "trash_path from list_obsidian_trash.",
                    "example": ".trash/Projects/Old plan.md",
                },
                "to": {
                    "type": "string",
                    "required": False,
                    "description": "Restore to this path instead of the original.",
                    "example": "Projects/Old plan.md",
                },
            },
        ),
        client_op(
            "list_obsidian_templates",
            "list_templates",
            description="List the templates in the vault's template folder (Templates core plugin).",
            tags=("obsidian_notes",),
            display_param=None,
            input_schema={},
        ),
        client_op(
            "insert_obsidian_template",
            "insert_template",
            description=(
                "Insert a template into an existing note (end, or a heading's "
                "section), filling {{title}}, {{date}} and {{time}} and adding its "
                "missing properties."
            ),
            tags=("obsidian_notes",),
            parallelizable=False,
            display_param="template",
            input_schema={
                "note": _NOTE,
                "template": {
                    "type": "string",
                    "required": True,
                    "description": "Template name or path.",
                    "example": "Meeting",
                },
                "heading": _HEADING,
            },
        ),
        # ── obsidian_search ─────────────────────────────────────────────
        client_op(
            "search_obsidian_notes",
            "search_notes",
            description=(
                'Search notes with Obsidian\'s search syntax: words, "phrases", '
                "-exclude, OR, /regex/, path:, file:, tag:#x, line:(a b), "
                "task-todo:, [property:value]. Returns notes with matching lines."
            ),
            tags=("obsidian_search", "obsidian"),
            display_param="query",
            input_schema={
                "query": {
                    "type": "string",
                    "required": True,
                    "description": "The search, e.g. 'budget tag:#project -draft'.",
                    "example": "launch tag:#project path:Projects",
                },
                "folder": _FOLDER,
                "limit": {**_LIMIT, "example": 20},
                "match_case": {
                    "type": "boolean",
                    "required": False,
                    "description": "Case-sensitive (default false).",
                    "example": False,
                },
            },
        ),
        client_op(
            "find_obsidian_notes_by_properties",
            "find_notes_by_properties",
            description=(
                "Query notes by properties like a database: where "
                '{"status": "active", "due": {"lte": "2026-12-31"}}. Returns '
                "notes with their properties, sortable."
            ),
            tags=("obsidian_search", "obsidian"),
            display_param="folder",
            input_schema={
                "where": {
                    "type": "object",
                    "required": True,
                    "description": (
                        "Conditions by property name: a value (equals; matches a "
                        "list item), a list (any of), null (missing or empty), or "
                        "{exists, equals, not, in, contains, gt, gte, lt, lte}. "
                        "Dates compare as YYYY-MM-DD."
                    ),
                    "example": {"status": "active", "due": {"lte": "2026-12-31"}},
                },
                "folder": _FOLDER,
                "fields": {
                    "type": "array",
                    "required": False,
                    "description": "Only return these properties.",
                    "example": ["status", "due"],
                },
                "sort_by": {
                    "type": "string",
                    "required": False,
                    "description": "A property name, or modified, created, name.",
                    "example": "due",
                },
                "descending": {
                    "type": "boolean",
                    "required": False,
                    "description": "Sort high to low.",
                    "example": False,
                },
                "limit": _LIMIT,
            },
        ),
        client_op(
            "list_recent_obsidian_notes",
            "list_recent_notes",
            description="List the most recently modified notes, optionally since a date.",
            tags=("obsidian_search", "obsidian"),
            display_param="since",
            input_schema={
                "limit": {**_LIMIT, "example": 20},
                "since": {
                    **_DATE,
                    "description": "Only notes changed on or after this date.",
                },
                "folder": _FOLDER,
            },
        ),
        client_op(
            "get_obsidian_open_notes",
            "get_open_notes",
            description=(
                "What the user has open in Obsidian: the active note, open tabs "
                "and recently opened files (as Obsidian last saved its layout)."
            ),
            tags=("obsidian_search", "obsidian"),
            display_param=None,
            input_schema={},
        ),
        # ── obsidian_links ──────────────────────────────────────────────
        client_op(
            "get_obsidian_backlinks",
            "get_backlinks",
            description=(
                "Notes that link to a note or file, with the linking lines. "
                "Optionally unlinked mentions (its name or aliases in plain text)."
            ),
            tags=("obsidian_links", "obsidian"),
            display_param="note",
            input_schema={
                "note": _FILE,
                "include_unlinked": {
                    "type": "boolean",
                    "required": False,
                    "description": "Also find unlinked mentions.",
                    "example": False,
                },
                "limit": _LIMIT,
            },
        ),
        client_op(
            "get_obsidian_outgoing_links",
            "get_outgoing_links",
            description=(
                "Links in a note: resolved (with the file each points to), "
                "unresolved (notes that don't exist yet) and external URLs."
            ),
            tags=("obsidian_links",),
            display_param="note",
            input_schema={"note": _NOTE},
        ),
        client_op(
            "list_obsidian_unresolved_links",
            "list_unresolved_links",
            description="Links across the vault that point to notes that don't exist, most used first.",
            tags=("obsidian_links",),
            display_param="folder",
            input_schema={"folder": _FOLDER, "limit": _LIMIT},
        ),
        client_op(
            "list_obsidian_orphan_notes",
            "list_orphan_notes",
            description="Notes no other note or canvas links to.",
            tags=("obsidian_links",),
            display_param="folder",
            input_schema={
                "folder": _FOLDER,
                "limit": _LIMIT,
                "include_attachments": {
                    "type": "boolean",
                    "required": False,
                    "description": "Also list unlinked images, PDFs and other files.",
                    "example": False,
                },
            },
        ),
        # ── obsidian_properties ─────────────────────────────────────────
        client_op(
            "set_obsidian_properties",
            "set_properties",
            description=(
                "Set properties on a note (adds or replaces only those; the rest "
                "of its properties stay exactly as written). Values follow the "
                "vault's property types."
            ),
            tags=("obsidian_properties", "obsidian"),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _NOTE,
                "properties": {**_PROPERTIES, "required": True},
            },
        ),
        client_op(
            "remove_obsidian_properties",
            "remove_properties",
            description="Remove properties from a note by name.",
            tags=("obsidian_properties",),
            destructive=True,
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _NOTE,
                "names": {
                    "type": "array",
                    "required": True,
                    "description": "Property names to remove.",
                    "example": ["draft"],
                },
            },
        ),
        client_op(
            "list_obsidian_properties",
            "list_properties",
            description="Every property used in the vault: name, type, how many notes, example values.",
            tags=("obsidian_properties",),
            display_param="folder",
            input_schema={"folder": _FOLDER},
        ),
        client_op(
            "rename_obsidian_property",
            "rename_property",
            description="Rename a property in every note that has it (values kept).",
            tags=("obsidian_properties",),
            parallelizable=False,
            display_param="old_name",
            input_schema={
                "old_name": {
                    "type": "string",
                    "required": True,
                    "description": "Current property name.",
                    "example": "deadline",
                },
                "new_name": {
                    "type": "string",
                    "required": True,
                    "description": "New property name.",
                    "example": "due",
                },
                "folder": _FOLDER,
            },
        ),
        # ── obsidian_tags ───────────────────────────────────────────────
        client_op(
            "list_obsidian_tags",
            "list_tags",
            description="Tags in the vault (inline and in properties) with how many notes use each.",
            tags=("obsidian_tags",),
            display_param="prefix",
            input_schema={
                "folder": _FOLDER,
                "prefix": {
                    "type": "string",
                    "required": False,
                    "description": "Only this tag and its nested tags.",
                    "example": "project",
                },
                "sort": {
                    "type": "string",
                    "required": False,
                    "description": "count (default) or name.",
                    "example": "count",
                },
                "limit": _LIMIT,
            },
        ),
        client_op(
            "add_obsidian_tags",
            "add_tags",
            description="Add tags to a note's tags property (nested tags like area/work are fine).",
            tags=("obsidian_tags", "obsidian"),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _NOTE,
                "tags": {
                    "type": "array",
                    "required": True,
                    "description": "Tags, with or without #.",
                    "example": ["project", "area/work"],
                },
            },
        ),
        client_op(
            "remove_obsidian_tags",
            "remove_tags",
            description="Remove tags from a note, from its properties and from the text.",
            tags=("obsidian_tags",),
            destructive=True,
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": _NOTE,
                "tags": {
                    "type": "array",
                    "required": True,
                    "description": "Tags to remove.",
                    "example": ["draft"],
                },
            },
        ),
        client_op(
            "rename_obsidian_tag",
            "rename_tag",
            description="Rename a tag (and its nested tags) everywhere in the vault.",
            tags=("obsidian_tags",),
            parallelizable=False,
            display_param="old_tag",
            input_schema={
                "old_tag": {
                    "type": "string",
                    "required": True,
                    "description": "Tag to rename.",
                    "example": "proj",
                },
                "new_tag": {
                    "type": "string",
                    "required": True,
                    "description": "New tag.",
                    "example": "project",
                },
                "folder": _FOLDER,
            },
        ),
        # ── obsidian_tasks ──────────────────────────────────────────────
        client_op(
            "list_obsidian_tasks",
            "list_tasks",
            description=(
                "Tasks (- [ ] lines) across the vault or one note, with due, "
                "scheduled, priority and tags (Tasks plugin and Dataview formats). "
                "Sorted by due date; each has a ref."
            ),
            tags=("obsidian_tasks", "obsidian"),
            display_param="status",
            input_schema={
                "status": {
                    "type": "string",
                    "required": False,
                    "description": "open (default), done, cancelled, all, or one checkbox character.",
                    "example": "open",
                },
                "note": {**_NOTE, "required": False, "description": "Only this note."},
                "folder": _FOLDER,
                "tag": {
                    "type": "string",
                    "required": False,
                    "description": "Only tasks with this tag.",
                    "example": "work",
                },
                "text": {
                    "type": "string",
                    "required": False,
                    "description": "Only tasks containing this text.",
                    "example": "invoice",
                },
                "due_from": {**_DATE, "description": "Due on or after this date."},
                "due_to": {**_DATE, "description": "Due on or before this date."},
                "overdue": {
                    "type": "boolean",
                    "required": False,
                    "description": "Only open tasks due before today.",
                    "example": False,
                },
                "limit": _LIMIT,
            },
        ),
        client_op(
            "add_obsidian_task",
            "add_task",
            description=(
                "Add a task with due date, priority, tags and repeat in one step, "
                "to a note (optionally under a heading) or to today's daily note."
            ),
            tags=("obsidian_tasks", "obsidian"),
            parallelizable=False,
            display_param="text",
            input_schema={
                "text": {
                    "type": "string",
                    "required": True,
                    "description": "What to do. [[Links]] and #tags allowed.",
                    "example": "Send the brief to [[Ada Lovelace]]",
                },
                "note": {
                    **_NOTE,
                    "required": False,
                    "description": "Note to add it to (default: today's daily note).",
                },
                "heading": _HEADING,
                "due": {**_DATE, "description": "Due date."},
                "scheduled": {**_DATE, "description": "Scheduled date."},
                "start": {**_DATE, "description": "Start date."},
                "priority": {
                    "type": "string",
                    "required": False,
                    "description": "highest, high, medium, low or lowest.",
                    "example": "high",
                },
                "tags": {
                    "type": "array",
                    "required": False,
                    "description": "Tags to add.",
                    "example": ["work"],
                },
                "recurrence": {
                    "type": "string",
                    "required": False,
                    "description": "Repeat rule, e.g. 'every week' or 'every 2 months when done'.",
                    "example": "every week",
                },
            },
        ),
        client_op(
            "complete_obsidian_task",
            "complete_task",
            description=(
                "Check off a task (adds the done date when the Tasks plugin does, "
                "and creates the next one for repeating tasks), or reopen it."
            ),
            tags=("obsidian_tasks", "obsidian"),
            parallelizable=False,
            display_param="ref",
            input_schema={
                "ref": _TASK_REF,
                "done": {
                    "type": "boolean",
                    "required": False,
                    "description": "true to complete (default), false to reopen.",
                    "example": True,
                },
                "match": _TASK_MATCH,
            },
        ),
        client_op(
            "update_obsidian_task",
            "update_task",
            description=(
                "Change a task's text, due/scheduled/start date, priority or status, "
                "keeping its other fields. 'none' clears a date or priority."
            ),
            tags=("obsidian_tasks",),
            parallelizable=False,
            display_param="ref",
            input_schema={
                "ref": _TASK_REF,
                "match": _TASK_MATCH,
                "new_text": {
                    "type": "string",
                    "required": False,
                    "description": "New task text (fields stay).",
                    "example": "Send the final brief to [[Ada Lovelace]]",
                },
                "due": {**_DATE, "description": "New due date, or none."},
                "scheduled": {**_DATE, "description": "New scheduled date, or none."},
                "start": {**_DATE, "description": "New start date, or none."},
                "priority": {
                    "type": "string",
                    "required": False,
                    "description": "highest, high, medium, low, lowest or none.",
                    "example": "medium",
                },
                "status": {
                    "type": "string",
                    "required": False,
                    "description": "open, done, cancelled, in progress, or a checkbox character.",
                    "example": "in progress",
                },
            },
        ),
        client_op(
            "delete_obsidian_task",
            "delete_task",
            description="Delete a task's line from its note.",
            tags=("obsidian_tasks", "obsidian"),
            destructive=True,
            parallelizable=False,
            display_param="ref",
            input_schema={"ref": _TASK_REF, "match": _TASK_MATCH},
        ),
        # ── obsidian_periodic ───────────────────────────────────────────
        client_op(
            "get_obsidian_daily_note",
            "get_daily_note",
            description=(
                "Read a day's daily note, creating it from the vault's daily note "
                "template when missing (folder and name format from the vault's "
                "settings)."
            ),
            tags=("obsidian_periodic", "obsidian"),
            parallelizable=False,
            display_param="date",
            input_schema={
                "date": _DATE,
                "create": {
                    "type": "boolean",
                    "required": False,
                    "description": "Create it when missing (default true).",
                    "example": True,
                },
            },
        ),
        client_op(
            "append_to_obsidian_daily_note",
            "append_to_daily_note",
            description=(
                "Add Markdown to a day's daily note (created when missing), at the "
                "end or under a heading."
            ),
            tags=("obsidian_periodic", "obsidian"),
            parallelizable=False,
            display_param="content",
            input_schema={"content": _CONTENT, "heading": _HEADING, "date": _DATE},
        ),
        client_op(
            "list_obsidian_daily_notes",
            "list_daily_notes",
            description="Daily notes between two dates (default the last 7 days), optionally with their text.",
            tags=("obsidian_periodic",),
            display_param="start_date",
            input_schema={
                "start_date": {
                    **_DATE,
                    "description": "First day (default 6 days before end_date).",
                },
                "end_date": {**_DATE, "description": "Last day (default today)."},
                "include_content": {
                    "type": "boolean",
                    "required": False,
                    "description": "Include each note's text.",
                    "example": False,
                },
            },
        ),
        client_op(
            "get_obsidian_periodic_note",
            "get_periodic_note",
            description=(
                "Read the weekly, monthly, quarterly or yearly note for a date "
                "(Periodic Notes plugin settings), creating it when missing."
            ),
            tags=("obsidian_periodic",),
            parallelizable=False,
            display_param="period",
            input_schema={
                "period": {
                    "type": "string",
                    "required": True,
                    "description": "daily, weekly, monthly, quarterly or yearly.",
                    "example": "weekly",
                },
                "date": _DATE,
                "create": {
                    "type": "boolean",
                    "required": False,
                    "description": "Create it when missing (default true).",
                    "example": True,
                },
            },
        ),
        # ── obsidian_files ──────────────────────────────────────────────
        client_op(
            "list_obsidian_folders",
            "list_folders",
            description="Folders in the vault with how many notes and files each holds.",
            tags=("obsidian_files",),
            display_param="folder",
            input_schema={"folder": _FOLDER},
        ),
        client_op(
            "create_obsidian_folder",
            "create_folder",
            description="Create a folder (and any missing parents).",
            tags=("obsidian_files",),
            parallelizable=False,
            display_param="path",
            input_schema={
                "path": {
                    "type": "string",
                    "required": True,
                    "description": "Folder path from the vault root.",
                    "example": "Projects/2027",
                }
            },
        ),
        client_op(
            "move_obsidian_folder",
            "move_folder",
            description=(
                "Rename or move a folder with everything in it, updating links to "
                "the notes inside. If 'to' is an existing folder, it goes inside it."
            ),
            tags=("obsidian_files",),
            parallelizable=False,
            display_param="folder",
            input_schema={
                "folder": {
                    **_FOLDER,
                    "required": True,
                    "description": "The folder to move.",
                },
                "to": {
                    "type": "string",
                    "required": True,
                    "description": "New folder path.",
                    "example": "Archive/Projects",
                },
                "update_links": _UPDATE_LINKS,
            },
        ),
        client_op(
            "delete_obsidian_folder",
            "delete_folder",
            description="Delete a folder with everything in it (to the vault's .trash folder).",
            tags=("obsidian_files",),
            destructive=True,
            parallelizable=False,
            display_param="folder",
            input_schema={
                "folder": {
                    **_FOLDER,
                    "required": True,
                    "description": "The folder to delete.",
                },
                "permanent": _PERMANENT,
            },
        ),
        client_op(
            "list_obsidian_attachments",
            "list_attachments",
            description=(
                "Images, PDFs and other non-note files, with whether any note uses "
                "them and their path on disk (to read or send them)."
            ),
            tags=("obsidian_files",),
            display_param="folder",
            input_schema={
                "folder": _FOLDER,
                "unused_only": {
                    "type": "boolean",
                    "required": False,
                    "description": "Only files no note or canvas uses.",
                    "example": False,
                },
                "limit": _LIMIT,
            },
        ),
        client_op(
            "attach_file_to_obsidian_note",
            "attach_file",
            description=(
                "Copy a local file into the vault's attachment folder and embed it "
                "in a note (at the end or under a heading)."
            ),
            tags=("obsidian_files",),
            parallelizable=False,
            display_param="file_path",
            input_schema={
                "note": _NOTE,
                "file_path": {
                    "type": "string",
                    "required": True,
                    "description": "The local file to attach.",
                    "example": "C:/Users/me/Downloads/diagram.png",
                },
                "heading": _HEADING,
                "name": {
                    "type": "string",
                    "required": False,
                    "description": "File name in the vault (default: the original).",
                    "example": "relaunch-diagram.png",
                },
                "embed": {
                    "type": "boolean",
                    "required": False,
                    "description": "Embed it (default) or just link it.",
                    "example": True,
                },
            },
        ),
        # ── obsidian_canvas ─────────────────────────────────────────────
        client_op(
            "read_obsidian_canvas",
            "read_canvas",
            description="Read a canvas: its cards (text, notes, links, groups) and the arrows between them.",
            tags=("obsidian_canvas",),
            display_param="canvas",
            input_schema={"canvas": _CANVAS},
        ),
        client_op(
            "create_obsidian_canvas",
            "create_canvas",
            description=(
                "Create a canvas (mind map, flowchart, board) with cards and arrows "
                "in one step. Cards without positions are laid out in a grid."
            ),
            tags=("obsidian_canvas",),
            parallelizable=False,
            display_param="path",
            input_schema={
                "path": {
                    "type": "string",
                    "required": True,
                    "description": "Path for the new .canvas file.",
                    "example": "Maps/Launch plan.canvas",
                },
                "cards": _CARDS,
                "connections": _CONNECTIONS,
                "overwrite": {
                    "type": "boolean",
                    "required": False,
                    "description": "Replace a canvas that already exists there.",
                    "example": False,
                },
            },
        ),
        client_op(
            "add_to_obsidian_canvas",
            "add_to_canvas",
            description="Add cards and arrows to an existing canvas (placed beside what is there).",
            tags=("obsidian_canvas",),
            parallelizable=False,
            display_param="canvas",
            input_schema={
                "canvas": _CANVAS,
                "cards": _CARDS,
                "connections": _CONNECTIONS,
            },
        ),
        client_op(
            "update_obsidian_canvas",
            "update_canvas",
            description=(
                "Change cards on a canvas by id (text, note, url, label, color, "
                "position, size) and remove cards or arrows."
            ),
            tags=("obsidian_canvas",),
            parallelizable=False,
            display_param="canvas",
            input_schema={
                "canvas": _CANVAS,
                "cards": {
                    "type": "array",
                    "required": False,
                    "description": "Changes, each with the card's id and the fields to set.",
                    "example": [
                        {
                            "id": "6f0ad84f44ce9c17",
                            "text": "Ship by April",
                            "color": "red",
                        }
                    ],
                },
                "remove_cards": {
                    "type": "array",
                    "required": False,
                    "description": "Card ids to remove (their arrows go too).",
                    "example": ["a1b2c3d4e5f67890"],
                },
                "remove_connections": {
                    "type": "array",
                    "required": False,
                    "description": "Arrow ids to remove.",
                    "example": ["0123456789abcdef"],
                },
            },
        ),
        # ── obsidian_bases ──────────────────────────────────────────────
        client_op(
            "list_obsidian_bases",
            "list_bases",
            description="List the vault's Bases (.base files) with their views.",
            tags=("obsidian_bases",),
            display_param="folder",
            input_schema={"folder": _FOLDER},
        ),
        client_op(
            "read_obsidian_base",
            "read_base",
            description="Read a Base's definition: filters, formulas, properties and views.",
            tags=("obsidian_bases",),
            display_param="base",
            input_schema={"base": _BASE},
        ),
        client_op(
            "create_obsidian_base",
            "create_base",
            description=(
                "Create a Base (a database view of notes) with filters, formulas, "
                "property names and views, in Obsidian's Bases syntax."
            ),
            tags=("obsidian_bases",),
            parallelizable=False,
            display_param="path",
            input_schema={
                "path": {
                    "type": "string",
                    "required": True,
                    "description": "Path for the new .base file.",
                    "example": "Reading list.base",
                },
                "filters": _FILTERS,
                "formulas": {
                    "type": "object",
                    "required": False,
                    "description": "Formulas by name, as Bases expressions.",
                    "example": {"days_left": "(due - today()).days"},
                },
                "properties": {
                    "type": "object",
                    "required": False,
                    "description": "Display settings by property, e.g. {status: {displayName: Status}}.",
                    "example": {"author": {"displayName": "Author"}},
                },
                "views": _VIEWS,
                "overwrite": {
                    "type": "boolean",
                    "required": False,
                    "description": "Replace a base that already exists there.",
                    "example": False,
                },
            },
        ),
        client_op(
            "update_obsidian_base",
            "update_base",
            description=(
                "Change a Base: replace its filters, add or change formulas and "
                "properties (null removes one), add or replace views by name, "
                "remove views."
            ),
            tags=("obsidian_bases",),
            parallelizable=False,
            display_param="base",
            input_schema={
                "base": _BASE,
                "filters": _FILTERS,
                "formulas": {
                    "type": "object",
                    "required": False,
                    "description": "Formulas to add or change (null removes one).",
                    "example": {"overdue": "due < today()"},
                },
                "properties": {
                    "type": "object",
                    "required": False,
                    "description": "Property display settings to add or change.",
                    "example": {"status": {"displayName": "State"}},
                },
                "views": _VIEWS,
                "remove_views": {
                    "type": "array",
                    "required": False,
                    "description": "View names to remove.",
                    "example": ["Old view"],
                },
            },
        ),
        client_op(
            "query_obsidian_base",
            "query_base",
            description=(
                "Run a Base and get its rows as Obsidian computes them (filters and "
                "formulas). Needs the Obsidian app's command line interface."
            ),
            tags=("obsidian_bases",),
            display_param="base",
            input_schema={
                "base": _BASE,
                "view": {
                    "type": "string",
                    "required": False,
                    "description": "View name (default: the first view).",
                    "example": "Reading",
                },
                "limit": _LIMIT,
            },
        ),
        # ── obsidian_app ────────────────────────────────────────────────
        client_op(
            "open_obsidian_note",
            "open_in_obsidian",
            description=(
                "Open a note (optionally at a heading) in the Obsidian app on this "
                "computer, or open the vault."
            ),
            tags=("obsidian_app", "obsidian"),
            display_param="note",
            input_schema={
                "note": {
                    **_FILE,
                    "required": False,
                    "description": "The note or file to open (default: the vault).",
                },
                "heading": {
                    "type": "string",
                    "required": False,
                    "description": "Jump to this heading.",
                    "example": "Decisions",
                },
                "new_tab": {
                    "type": "boolean",
                    "required": False,
                    "description": "Open in a new tab.",
                    "example": False,
                },
            },
        ),
        client_op(
            "list_obsidian_commands",
            "list_commands",
            description=(
                "List command ids from Obsidian's command palette, including "
                "community plugins'. Needs the Obsidian app's command line interface."
            ),
            tags=("obsidian_app",),
            display_param="prefix",
            input_schema={
                "prefix": {
                    "type": "string",
                    "required": False,
                    "description": "Only ids starting with this, e.g. 'dataview' or 'editor:'.",
                    "example": "daily-notes",
                }
            },
        ),
        client_op(
            "run_obsidian_command",
            "run_command",
            description=(
                "Run an Obsidian command by id (any core or plugin command). Needs "
                "the Obsidian app's command line interface."
            ),
            tags=("obsidian_app",),
            parallelizable=False,
            display_param="command_id",
            input_schema={
                "command_id": {
                    "type": "string",
                    "required": True,
                    "description": "Command id from list_obsidian_commands.",
                    "example": "app:reload",
                }
            },
        ),
        client_op(
            "list_obsidian_note_versions",
            "list_note_versions",
            description=(
                "A note's saved versions from File recovery and Obsidian Sync, "
                "newest first. Needs the Obsidian app's command line interface."
            ),
            tags=("obsidian_app",),
            display_param="note",
            input_schema={"note": _FILE},
        ),
        client_op(
            "read_obsidian_note_version",
            "read_note_version",
            description="Read an earlier version of a note (File recovery or Sync).",
            tags=("obsidian_app",),
            display_param="note",
            input_schema={"note": _FILE, "version": _VERSION, "source": _SOURCE},
        ),
        client_op(
            "restore_obsidian_note_version",
            "restore_note_version",
            description="Restore a note to an earlier version (File recovery or Sync).",
            tags=("obsidian_app",),
            parallelizable=False,
            display_param="note",
            input_schema={"note": _FILE, "version": _VERSION, "source": _SOURCE},
        ),
        client_op(
            "get_obsidian_sync_status",
            "get_sync_status",
            description="Obsidian Sync status and storage use for this vault.",
            tags=("obsidian_app",),
            display_param=None,
            input_schema={},
        ),
        client_op(
            "publish_obsidian_notes",
            "publish_notes",
            description="Publish a note, or every changed note, to the vault's Obsidian Publish site.",
            tags=("obsidian_app",),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": {
                    **_FILE,
                    "required": False,
                    "description": "The note to publish.",
                },
                "all_changed": {
                    "type": "boolean",
                    "required": False,
                    "description": "Publish every new or changed note instead.",
                    "example": False,
                },
            },
        ),
        client_op(
            "get_obsidian_publish_status",
            "get_publish_status",
            description="The vault's Obsidian Publish site and which notes are new, changed or deleted.",
            tags=("obsidian_app",),
            display_param=None,
            input_schema={},
        ),
        # ── obsidian_vault ──────────────────────────────────────────────
        client_op(
            "get_obsidian_vault_info",
            "get_vault_info",
            description=(
                "The vault: name, path, counts, daily note and template settings, "
                "attachment and new note locations, link style, enabled plugins, "
                "and whether the Obsidian CLI is available."
            ),
            tags=("obsidian_vault", "obsidian"),
            display_param=None,
            input_schema={},
        ),
        client_op(
            "list_obsidian_vaults",
            "list_vaults",
            description="Every vault Obsidian knows on this computer, and which one this account is.",
            tags=("obsidian_vault",),
            display_param=None,
            input_schema={},
        ),
        client_op(
            "list_obsidian_bookmarks",
            "list_bookmarks",
            description="The vault's bookmarks (notes, folders, searches, links) with their groups.",
            tags=("obsidian_vault",),
            display_param=None,
            input_schema={},
        ),
        client_op(
            "add_obsidian_bookmark",
            "add_bookmark",
            description=(
                "Bookmark a note (or heading), folder, search or URL in Obsidian. "
                "Needs the Obsidian app's command line interface."
            ),
            tags=("obsidian_vault",),
            parallelizable=False,
            display_param="note",
            input_schema={
                "note": {
                    **_FILE,
                    "required": False,
                    "description": "Note or file to bookmark.",
                },
                "heading": {
                    "type": "string",
                    "required": False,
                    "description": "Bookmark this heading of the note.",
                    "example": "Decisions",
                },
                "folder": {**_FOLDER, "description": "Folder to bookmark."},
                "search": {
                    "type": "string",
                    "required": False,
                    "description": "Search query to bookmark.",
                    "example": "tag:#project task-todo:",
                },
                "url": {
                    "type": "string",
                    "required": False,
                    "description": "Web address to bookmark.",
                    "example": "https://obsidian.md",
                },
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "Bookmark title.",
                    "example": "Open projects",
                },
            },
        ),
    ]
