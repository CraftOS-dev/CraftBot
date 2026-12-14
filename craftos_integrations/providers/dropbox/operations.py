"""Dropbox operations: the agent-facing surface of the Dropbox API v2.

Sets: ``dropbox_files`` (browse, read, write, organize, history, account),
``dropbox_batch`` (many items at once and async job status),
``dropbox_tags``, ``dropbox_sharing`` (links, shared folders, members) and
``dropbox_file_requests``. The ``dropbox`` umbrella holds the everyday set.

Paths: "/" or "" is the root; every other path starts with "/"
("/Projects/plan.pdf"). Paths are case-insensitive. ``id:…`` file ids work
anywhere a path does.

Intentionally NOT exposed:
- Team and business admin endpoints (team/*, team_log/*): admin consoles,
  not personal file work.
- files/permanently_delete: needs a separate scope and is irreversible;
  delete_dropbox_item keeps files recoverable.
- Paper (paper/*, files/paper/*): the legacy API is being retired and the
  new one is in preview; export_dropbox_file reads Paper docs.
- File locking, temporary upload links, mount/unmount of shared folders,
  received-files listing: rarely needed in agent work.
- Contacts (contacts/*): only deletes manually added contacts.
"""

from __future__ import annotations

from typing import List

from ...contracts import Operation
from .._shared import client_op

_PATH = {
    "type": "string",
    "required": True,
    "description": "Dropbox path starting with '/' (case-insensitive), or an 'id:…' file id.",
    "example": "/Projects/plan.pdf",
}
_FOLDER = {
    "type": "string",
    "required": True,
    "description": "Dropbox folder path starting with '/'.",
    "example": "/Projects",
}
_LOCAL_DEST = {
    "type": "string",
    "required": True,
    "description": "Local file path to save to, or an existing local folder (the Dropbox name is kept).",
    "example": "C:/Users/me/Downloads/",
}
_MODE = {
    "type": "string",
    "required": False,
    "description": "'add' (default: never overwrite; with autorename, a name clash gets ' (1)') or 'overwrite'.",
    "example": "add",
}
_AUTORENAME = {
    "type": "boolean",
    "required": False,
    "description": "On a name clash, rename instead of failing (default true for uploads).",
    "example": True,
}
_CURSOR = {
    "type": "string",
    "required": False,
    "description": "Cursor from a previous call's result, to fetch the next page.",
    "example": "",
}
_SHARED_FOLDER = {
    "type": "string",
    "required": True,
    "description": "Shared folder path (or its numeric shared_folder_id).",
    "example": "/Team Projects",
}
_EMAILS = {
    "type": "array",
    "items": {"type": "string"},
    "required": True,
    "description": "Email addresses to invite.",
    "example": ["alex@example.com"],
}
_LINK_SETTINGS = {
    "audience": {
        "type": "string",
        "required": False,
        "description": "'public' (anyone with the link), 'team' or 'no_one'. Some options need a paid plan.",
        "example": "public",
    },
    "access": {
        "type": "string",
        "required": False,
        "description": "'viewer' (default) or 'editor'.",
        "example": "viewer",
    },
    "expires": {
        "type": "string",
        "required": False,
        "description": "Expiry as UTC ISO time, e.g. '2026-12-31T00:00:00Z' (paid plans).",
        "example": "",
    },
    "password": {
        "type": "string",
        "required": False,
        "description": "Require this password to open the link (paid plans).",
        "example": "",
    },
    "allow_download": {
        "type": "boolean",
        "required": False,
        "description": "Whether people with the link may download the file.",
        "example": True,
    },
}


def build_operations() -> List[Operation]:
    return [
        # ── dropbox_files: browse ───────────────────────────────────────
        client_op(
            "list_dropbox_folder",
            "list_folder",
            description=(
                "List the files and folders in a Dropbox folder ('/' for the "
                "root): name, path, size, modified time. Set recursive for "
                "everything below. Pass the returned cursor to get more."
            ),
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "path": {**_FOLDER, "required": False, "example": "/"},
                "recursive": {
                    "type": "boolean",
                    "required": False,
                    "description": "Include every subfolder.",
                    "example": False,
                },
                "limit": {
                    "type": "integer",
                    "required": False,
                    "description": "Max entries per page (default 100).",
                    "example": 100,
                },
                "include_deleted": {
                    "type": "boolean",
                    "required": False,
                    "description": "Also list deleted entries.",
                    "example": False,
                },
                "cursor": _CURSOR,
            },
            display_param="path",
        ),
        client_op(
            "get_dropbox_metadata",
            "get_metadata",
            description="Get one file's or folder's details: type, size, modified time, revision, id, sharing.",
            tags=("dropbox_files", "dropbox"),
            input_schema={"path": _PATH},
            display_param="path",
        ),
        client_op(
            "search_dropbox",
            "search",
            description=(
                "Search Dropbox by file name and content. Optionally limit to a "
                "folder or file extensions. Returns matching files and folders."
            ),
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "query": {
                    "type": "string",
                    "required": True,
                    "description": "Words to find.",
                    "example": "invoice 2026",
                },
                "path": {
                    **_FOLDER,
                    "required": False,
                    "description": "Only search inside this folder.",
                    "example": "",
                },
                "max_results": {
                    "type": "integer",
                    "required": False,
                    "description": "Default 50.",
                    "example": 50,
                },
                "file_extensions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": False,
                    "description": "e.g. ['pdf', 'docx'].",
                    "example": ["pdf"],
                },
                "filename_only": {
                    "type": "boolean",
                    "required": False,
                    "description": "Match names only, not content.",
                    "example": False,
                },
                "cursor": _CURSOR,
            },
            display_param="query",
        ),
        # ── dropbox_files: read and write content ───────────────────────
        client_op(
            "download_dropbox_file",
            "download_file",
            description="Download a Dropbox file to the local machine. Returns where it was saved.",
            tags=("dropbox_files", "dropbox"),
            input_schema={"path": _PATH, "dest_path": _LOCAL_DEST},
            display_param="path",
        ),
        client_op(
            "read_dropbox_text_file",
            "read_text_file",
            description=(
                "Read a text file in Dropbox (txt, md, csv, json, code, …) and "
                "return its content, up to 10 MB. For binary files use "
                "download_dropbox_file."
            ),
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "path": _PATH,
                "max_chars": {
                    "type": "integer",
                    "required": False,
                    "description": "Max characters returned (default 100000).",
                    "example": 100000,
                },
            },
            display_param="path",
        ),
        client_op(
            "upload_dropbox_file",
            "upload_file",
            description=(
                "Upload a local file to Dropbox. dropbox_path is the full "
                "target path, or a folder ending in '/' to keep the file name. "
                "Any size (large files upload in parts)."
            ),
            parallelizable=False,
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "local_path": {
                    "type": "string",
                    "required": True,
                    "description": "Path of the local file.",
                    "example": "C:/Users/me/report.pdf",
                },
                "dropbox_path": {
                    "type": "string",
                    "required": True,
                    "description": "Target path, or a folder ending in '/'.",
                    "example": "/Reports/",
                },
                "mode": _MODE,
                "autorename": _AUTORENAME,
            },
            display_param="local_path",
        ),
        client_op(
            "write_dropbox_text_file",
            "write_text_file",
            description=(
                "Create a text file in Dropbox from the given content (notes, "
                "markdown, csv, json). Use mode 'overwrite' to replace an "
                "existing file."
            ),
            parallelizable=False,
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "path": {**_PATH, "example": "/Notes/meeting.md"},
                "content": {
                    "type": "string",
                    "required": True,
                    "description": "Text to write (UTF-8).",
                    "example": "# Meeting notes",
                },
                "mode": _MODE,
                "autorename": _AUTORENAME,
            },
            display_param="path",
        ),
        client_op(
            "download_dropbox_folder_zip",
            "download_folder_zip",
            description="Download a whole Dropbox folder as one zip (folder under 20 GB and 10,000 files).",
            tags=("dropbox_files",),
            input_schema={"path": _FOLDER, "dest_path": _LOCAL_DEST},
            display_param="path",
        ),
        client_op(
            "export_dropbox_file",
            "export_file",
            description=(
                "Export a file Dropbox cannot download as-is (Dropbox Paper "
                "docs, Google Docs/Sheets/Slides stored in Dropbox) to a local "
                "file. Metadata shows 'downloadable: false' and the export format."
            ),
            tags=("dropbox_files",),
            input_schema={
                "path": _PATH,
                "dest_path": _LOCAL_DEST,
                "export_format": {
                    "type": "string",
                    "required": False,
                    "description": "Optional format from the file's export options, e.g. 'markdown'.",
                    "example": "",
                },
            },
            display_param="path",
        ),
        client_op(
            "get_dropbox_temporary_link",
            "get_temporary_link",
            description="Get a direct download link for a file that works for 4 hours, without sharing it.",
            tags=("dropbox_files", "dropbox"),
            input_schema={"path": _PATH},
            display_param="path",
        ),
        client_op(
            "get_dropbox_thumbnail",
            "get_thumbnail",
            description="Save a thumbnail of an image or video file to a local path.",
            tags=("dropbox_files",),
            input_schema={
                "path": _PATH,
                "dest_path": _LOCAL_DEST,
                "size": {
                    "type": "string",
                    "required": False,
                    "description": "w32h32, w64h64, w128h128, w256h256 (default), w480h320, w640h480, w960h640, w1024h768 or w2048h1536.",
                    "example": "w256h256",
                },
                "image_format": {
                    "type": "string",
                    "required": False,
                    "description": "'jpeg' (default) or 'png'.",
                    "example": "jpeg",
                },
            },
            display_param="path",
        ),
        client_op(
            "save_url_to_dropbox",
            "save_url",
            description="Have Dropbox download a file from a public URL straight into Dropbox at the given path.",
            parallelizable=False,
            tags=("dropbox_files",),
            input_schema={
                "path": {
                    **_PATH,
                    "description": "Dropbox path to save the file as.",
                    "example": "/Downloads/paper.pdf",
                },
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "Public URL of the file.",
                    "example": "https://example.com/paper.pdf",
                },
            },
            display_param="url",
        ),
        # ── dropbox_files: organize ─────────────────────────────────────
        client_op(
            "create_dropbox_folder",
            "create_folder",
            description="Create a folder (parent folders are created as needed).",
            parallelizable=False,
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "path": {**_FOLDER, "example": "/Projects/2026"},
                "autorename": {
                    **_AUTORENAME,
                    "description": "If the name exists, create 'name (1)' instead of failing.",
                    "example": False,
                },
            },
            display_param="path",
        ),
        client_op(
            "move_dropbox_item",
            "move",
            description="Move or rename a file or folder. to_path is the full new path.",
            parallelizable=False,
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "from_path": _PATH,
                "to_path": {**_PATH, "example": "/Archive/plan.pdf"},
                "autorename": {**_AUTORENAME, "example": False},
            },
            display_param="from_path",
        ),
        client_op(
            "copy_dropbox_item",
            "copy",
            description="Copy a file or folder. to_path is the full path of the copy.",
            parallelizable=False,
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "from_path": _PATH,
                "to_path": {**_PATH, "example": "/Backup/plan.pdf"},
                "autorename": {**_AUTORENAME, "example": False},
            },
            display_param="from_path",
        ),
        client_op(
            "delete_dropbox_item",
            "delete",
            description=(
                "Delete a file or folder (and everything in it). It stays "
                "recoverable from Dropbox's deleted files for the plan's "
                "retention period."
            ),
            destructive=True,
            parallelizable=False,
            tags=("dropbox_files", "dropbox"),
            input_schema={"path": _PATH},
            display_param="path",
        ),
        # ── dropbox_files: history ──────────────────────────────────────
        client_op(
            "list_dropbox_revisions",
            "list_revisions",
            description="List a file's previous versions (revision id, time, size), newest first.",
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "path": _PATH,
                "limit": {
                    "type": "integer",
                    "required": False,
                    "description": "Default 10, max 100.",
                    "example": 10,
                },
            },
            display_param="path",
        ),
        client_op(
            "restore_dropbox_file",
            "restore",
            description="Restore a file to an earlier revision (from list_dropbox_revisions). Also undeletes a deleted file.",
            parallelizable=False,
            tags=("dropbox_files", "dropbox"),
            input_schema={
                "path": _PATH,
                "rev": {
                    "type": "string",
                    "required": True,
                    "description": "Revision id to restore.",
                    "example": "a1c10ce0dd78",
                },
            },
            display_param="path",
        ),
        # ── dropbox_files: account ──────────────────────────────────────
        client_op(
            "get_dropbox_account",
            "get_account",
            description="Get the connected Dropbox account: name, email, plan type and team.",
            tags=("dropbox_files", "dropbox"),
            input_schema={},
            display_param=None,
        ),
        client_op(
            "get_dropbox_space_usage",
            "get_space_usage",
            description="Get how much Dropbox storage is used and free.",
            tags=("dropbox_files", "dropbox"),
            input_schema={},
            display_param=None,
        ),
        # ── dropbox_batch ───────────────────────────────────────────────
        client_op(
            "delete_dropbox_items",
            "delete_many",
            description="Delete many files or folders in one go (recoverable like delete_dropbox_item).",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_batch",),
            input_schema={
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "Paths to delete.",
                    "example": ["/Old/a.txt", "/Old/b.txt"],
                },
            },
            display_param="paths",
        ),
        client_op(
            "move_dropbox_items",
            "move_many",
            description="Move or rename many items in one go. Each entry has from_path and to_path.",
            parallelizable=False,
            tags=("dropbox_batch",),
            input_schema={
                "entries": {
                    "type": "array",
                    "items": {"type": "object"},
                    "required": True,
                    "description": "List of {from_path, to_path}.",
                    "example": [
                        {"from_path": "/Inbox/a.pdf", "to_path": "/Invoices/a.pdf"}
                    ],
                },
                "autorename": {**_AUTORENAME, "example": False},
            },
            display_param="entries",
        ),
        client_op(
            "copy_dropbox_items",
            "copy_many",
            description="Copy many items in one go. Each entry has from_path and to_path.",
            parallelizable=False,
            tags=("dropbox_batch",),
            input_schema={
                "entries": {
                    "type": "array",
                    "items": {"type": "object"},
                    "required": True,
                    "description": "List of {from_path, to_path}.",
                    "example": [
                        {
                            "from_path": "/Templates/a.docx",
                            "to_path": "/Projects/a.docx",
                        }
                    ],
                },
                "autorename": {**_AUTORENAME, "example": False},
            },
            display_param="entries",
        ),
        client_op(
            "check_dropbox_job_status",
            "check_job_status",
            description=(
                "Check a long Dropbox job that was still running when an action "
                "returned (it returns async_job_id and the job type)."
            ),
            tags=("dropbox_batch",),
            input_schema={
                "async_job_id": {
                    "type": "string",
                    "required": True,
                    "description": "Job id from the earlier result.",
                    "example": "dbjid:AAB...",
                },
                "job_type": {
                    "type": "string",
                    "required": True,
                    "description": "delete_batch, move_batch, copy_batch, save_url, share_folder or sharing.",
                    "example": "move_batch",
                },
            },
            display_param="job_type",
        ),
        # ── dropbox_tags ────────────────────────────────────────────────
        client_op(
            "add_dropbox_tag",
            "add_tag",
            description="Tag a file or folder (lowercase letters, digits and underscores; up to 20 tags per item).",
            parallelizable=False,
            tags=("dropbox_tags",),
            input_schema={
                "path": _PATH,
                "tag": {
                    "type": "string",
                    "required": True,
                    "description": "Tag text.",
                    "example": "invoice",
                },
            },
            display_param="tag",
        ),
        client_op(
            "get_dropbox_tags",
            "get_tags",
            description="Get the tags on one or more files or folders.",
            tags=("dropbox_tags",),
            input_schema={
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "Paths to look up.",
                    "example": ["/Invoices/a.pdf"],
                }
            },
            display_param="paths",
        ),
        client_op(
            "remove_dropbox_tag",
            "remove_tag",
            description="Remove a tag from a file or folder.",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_tags",),
            input_schema={
                "path": _PATH,
                "tag": {
                    "type": "string",
                    "required": True,
                    "description": "Tag text.",
                    "example": "invoice",
                },
            },
            display_param="tag",
        ),
        # ── dropbox_sharing: links ──────────────────────────────────────
        client_op(
            "create_dropbox_shared_link",
            "create_shared_link",
            description=(
                "Create a shareable link to a file or folder (returns the "
                "existing link if there already is one). Optional audience, "
                "access, expiry, password and download settings."
            ),
            parallelizable=False,
            tags=("dropbox_sharing", "dropbox"),
            input_schema={"path": _PATH, **_LINK_SETTINGS},
            display_param="path",
        ),
        client_op(
            "list_dropbox_shared_links",
            "list_shared_links",
            description="List shared links: all of the account's links, or those for one path.",
            tags=("dropbox_sharing", "dropbox"),
            input_schema={
                "path": {**_PATH, "required": False, "example": ""},
                "direct_only": {
                    "type": "boolean",
                    "required": False,
                    "description": "With path: only links to that exact item, not its parent folders.",
                    "example": True,
                },
                "cursor": _CURSOR,
            },
            display_param="path",
        ),
        client_op(
            "update_dropbox_shared_link",
            "update_shared_link",
            description="Change a shared link's audience, access, expiry, password or download setting.",
            parallelizable=False,
            tags=("dropbox_sharing",),
            input_schema={
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "The shared link URL.",
                    "example": "https://www.dropbox.com/scl/fi/...",
                },
                **_LINK_SETTINGS,
                "remove_expiration": {
                    "type": "boolean",
                    "required": False,
                    "description": "Remove the link's expiry.",
                    "example": False,
                },
            },
            display_param="url",
        ),
        client_op(
            "revoke_dropbox_shared_link",
            "revoke_shared_link",
            description="Turn off a shared link so it stops working.",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_sharing", "dropbox"),
            input_schema={
                "url": {
                    "type": "string",
                    "required": True,
                    "description": "The shared link URL.",
                    "example": "https://www.dropbox.com/scl/fi/...",
                }
            },
            display_param="url",
        ),
        # ── dropbox_sharing: folders and members ────────────────────────
        client_op(
            "share_dropbox_folder",
            "share_folder",
            description="Turn a folder into a shared folder, so members can be added to it.",
            parallelizable=False,
            tags=("dropbox_sharing", "dropbox"),
            input_schema={
                "path": _FOLDER,
                "member_policy": {
                    "type": "string",
                    "required": False,
                    "description": "'anyone' (default) or 'team' (team accounts).",
                    "example": "anyone",
                },
                "acl_update_policy": {
                    "type": "string",
                    "required": False,
                    "description": "Who can add members: 'editors' (default) or 'owner'.",
                    "example": "editors",
                },
                "shared_link_policy": {
                    "type": "string",
                    "required": False,
                    "description": "'anyone' (default) or 'members'.",
                    "example": "anyone",
                },
            },
            display_param="path",
        ),
        client_op(
            "list_dropbox_shared_folders",
            "list_shared_folders",
            description="List the shared folders the account belongs to, with each one's id, path and access.",
            tags=("dropbox_sharing",),
            input_schema={
                "limit": {
                    "type": "integer",
                    "required": False,
                    "description": "Default 100.",
                    "example": 100,
                },
                "cursor": _CURSOR,
            },
            display_param=None,
        ),
        client_op(
            "list_dropbox_folder_members",
            "list_folder_members",
            description="List who has access to a shared folder, with their access level (including pending invites).",
            tags=("dropbox_sharing",),
            input_schema={"folder": _SHARED_FOLDER},
            display_param="folder",
        ),
        client_op(
            "add_dropbox_folder_member",
            "add_folder_member",
            description="Invite people by email to a shared folder as editors or viewers.",
            parallelizable=False,
            tags=("dropbox_sharing", "dropbox"),
            input_schema={
                "folder": _SHARED_FOLDER,
                "emails": _EMAILS,
                "access_level": {
                    "type": "string",
                    "required": False,
                    "description": "'editor' (default) or 'viewer'.",
                    "example": "editor",
                },
                "message": {
                    "type": "string",
                    "required": False,
                    "description": "Note in the invitation email.",
                    "example": "",
                },
                "quiet": {
                    "type": "boolean",
                    "required": False,
                    "description": "Don't email the invitees.",
                    "example": False,
                },
            },
            display_param="emails",
        ),
        client_op(
            "update_dropbox_folder_member",
            "update_folder_member",
            description="Change a shared folder member's access level.",
            parallelizable=False,
            tags=("dropbox_sharing",),
            input_schema={
                "folder": _SHARED_FOLDER,
                "email": {
                    "type": "string",
                    "required": True,
                    "description": "Member's email.",
                    "example": "alex@example.com",
                },
                "access_level": {
                    "type": "string",
                    "required": True,
                    "description": "'editor' or 'viewer'.",
                    "example": "viewer",
                },
            },
            display_param="email",
        ),
        client_op(
            "remove_dropbox_folder_member",
            "remove_folder_member",
            description="Remove someone from a shared folder.",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_sharing",),
            input_schema={
                "folder": _SHARED_FOLDER,
                "email": {
                    "type": "string",
                    "required": True,
                    "description": "Member's email.",
                    "example": "alex@example.com",
                },
                "leave_a_copy": {
                    "type": "boolean",
                    "required": False,
                    "description": "Leave them a copy of the folder's files.",
                    "example": False,
                },
            },
            display_param="email",
        ),
        client_op(
            "unshare_dropbox_folder",
            "unshare_folder",
            description="Stop sharing a folder: every member loses access.",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_sharing",),
            input_schema={
                "folder": _SHARED_FOLDER,
                "leave_a_copy": {
                    "type": "boolean",
                    "required": False,
                    "description": "Leave members a copy of the files.",
                    "example": False,
                },
            },
            display_param="folder",
        ),
        client_op(
            "add_dropbox_file_member",
            "add_file_member",
            description="Share a single file with people by email (viewer or editor).",
            parallelizable=False,
            tags=("dropbox_sharing",),
            input_schema={
                "path": _PATH,
                "emails": _EMAILS,
                "access_level": {
                    "type": "string",
                    "required": False,
                    "description": "'viewer' (default) or 'editor'.",
                    "example": "viewer",
                },
                "message": {
                    "type": "string",
                    "required": False,
                    "description": "Note in the invitation email.",
                    "example": "",
                },
                "quiet": {
                    "type": "boolean",
                    "required": False,
                    "description": "Don't email the invitees.",
                    "example": False,
                },
            },
            display_param="emails",
        ),
        client_op(
            "list_dropbox_file_members",
            "list_file_members",
            description="List who a single file is shared with.",
            tags=("dropbox_sharing",),
            input_schema={"path": _PATH},
            display_param="path",
        ),
        client_op(
            "remove_dropbox_file_member",
            "remove_file_member",
            description="Stop sharing a single file with someone.",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_sharing",),
            input_schema={
                "path": _PATH,
                "email": {
                    "type": "string",
                    "required": True,
                    "description": "Member's email.",
                    "example": "alex@example.com",
                },
            },
            display_param="email",
        ),
        # ── dropbox_file_requests ───────────────────────────────────────
        client_op(
            "create_dropbox_file_request",
            "create_file_request",
            description=(
                "Create a file request: a link anyone can use to upload files "
                "into one of your folders, even without a Dropbox account."
            ),
            parallelizable=False,
            tags=("dropbox_file_requests", "dropbox"),
            input_schema={
                "title": {
                    "type": "string",
                    "required": True,
                    "description": "Title shown to uploaders.",
                    "example": "Upload your receipts",
                },
                "destination": {
                    **_FOLDER,
                    "description": "Folder the uploads go into.",
                    "example": "/File requests/Receipts",
                },
                "deadline": {
                    "type": "string",
                    "required": False,
                    "description": "UTC ISO time, e.g. '2026-12-31T23:59:00Z' (paid plans).",
                    "example": "",
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "Instructions shown to uploaders.",
                    "example": "",
                },
                "open": {
                    "type": "boolean",
                    "required": False,
                    "description": "Accept uploads right away (default true).",
                    "example": True,
                },
            },
            display_param="title",
        ),
        client_op(
            "list_dropbox_file_requests",
            "list_file_requests",
            description="List file requests: title, link, destination folder, open or closed, number of files received.",
            tags=("dropbox_file_requests", "dropbox"),
            input_schema={
                "limit": {
                    "type": "integer",
                    "required": False,
                    "description": "Default 100.",
                    "example": 100,
                },
                "cursor": _CURSOR,
            },
            display_param=None,
        ),
        client_op(
            "get_dropbox_file_request",
            "get_file_request",
            description="Get one file request by id.",
            tags=("dropbox_file_requests",),
            input_schema={
                "id": {
                    "type": "string",
                    "required": True,
                    "description": "File request id.",
                    "example": "oaCAVmEyrqYnkZX9955Y",
                }
            },
            display_param="id",
        ),
        client_op(
            "update_dropbox_file_request",
            "update_file_request",
            description="Change a file request's title, folder, deadline or description, or open or close it.",
            parallelizable=False,
            tags=("dropbox_file_requests",),
            input_schema={
                "id": {
                    "type": "string",
                    "required": True,
                    "description": "File request id.",
                    "example": "oaCAVmEyrqYnkZX9955Y",
                },
                "title": {
                    "type": "string",
                    "required": False,
                    "description": "New title.",
                    "example": "",
                },
                "destination": {
                    **_FOLDER,
                    "required": False,
                    "description": "New destination folder.",
                    "example": "",
                },
                "deadline": {
                    "type": "string",
                    "required": False,
                    "description": "New UTC ISO deadline.",
                    "example": "",
                },
                "remove_deadline": {
                    "type": "boolean",
                    "required": False,
                    "description": "Clear the deadline.",
                    "example": False,
                },
                "description": {
                    "type": "string",
                    "required": False,
                    "description": "New description.",
                    "example": "",
                },
                "open": {
                    "type": "boolean",
                    "required": False,
                    "description": "true to accept uploads, false to close.",
                    "example": False,
                },
            },
            display_param="id",
        ),
        client_op(
            "delete_dropbox_file_requests",
            "delete_file_requests",
            description="Delete file requests by id. Only closed requests can be deleted: close them first with update_dropbox_file_request.",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_file_requests",),
            input_schema={
                "ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "required": True,
                    "description": "File request ids.",
                    "example": ["oaCAVmEyrqYnkZX9955Y"],
                }
            },
            display_param="ids",
        ),
        client_op(
            "delete_closed_dropbox_file_requests",
            "delete_closed_file_requests",
            description="Delete every closed file request at once.",
            destructive=True,
            parallelizable=False,
            tags=("dropbox_file_requests",),
            input_schema={},
            display_param=None,
        ),
    ]
